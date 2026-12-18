#!/usr/bin/env python3
"""Build the internal Debian packages defined in "src/<package>" that are missing from the releases.

Internal packages are owned by this repository. Each "src/<package>" directory is a raw dpkg-deb
tree with a "DEBIAN/control" file. Files can use the @DISTRIBUTION@ placeholder, which is replaced
with the distribution codename (e.g. jammy):

  - A package that uses the placeholder is built once per distribution with the version suffix
    "~<distribution>" and belongs to that distribution's release.
  - A package without it is built once and belongs to the shared release, which is published into
    every distribution.

A package is only built if its canonical filename is missing from its release, see
"scripts/package_storage.py". Built packages are written to "build/<release name>". With --upload,
they are uploaded to their releases afterwards.

--distributions is the file listing the distributions, usually "distributions.txt". With --upload, the
releases of distributions that were added to it in the commit range are created. Any other missing release is an error, because it was
deleted.

Usage:
    build_internal_packages.py <repository options> --distributions <file> [--upload]
        [--diff-base <commit> --diff-head <commit>]

The repository options select the releases, see "scripts/release_assets.py". The optional commit
range is also used to warn when a package source changed without a version bump. The GitHub CLI
reads its token from GH_TOKEN.
"""

import argparse
import io
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from debian_package import (
    InvalidPackageError,
    build_package,
    get_package_filename,
    read_control_file,
)
from package_storage import (
    SHARED_RELEASE_NAME,
    PackageStore,
    ReleaseError,
    add_repository_arguments,
    ensure_releases_exist,
    parse_distributions,
    read_distributions,
    upload_packages,
)

DISTRIBUTION_PLACEHOLDER = "@DISTRIBUTION@"
REPOSITORY_DIRECTORY = Path(__file__).resolve().parent.parent
SOURCE_DIRECTORY = REPOSITORY_DIRECTORY / "src"
BUILD_DIRECTORY = REPOSITORY_DIRECTORY / "build"


def uses_placeholder(tree: Path) -> bool:
    return any(
        DISTRIBUTION_PLACEHOLDER.encode() in filepath.read_bytes()
        for filepath in tree.rglob("*")
        if filepath.is_file()
    )


def replace_placeholder(tree: Path, distribution: str, version: str) -> None:
    """Replace the placeholder in every file and set the distribution-specific version."""
    placeholder = DISTRIBUTION_PLACEHOLDER.encode()
    for filepath in tree.rglob("*"):
        if not filepath.is_file():
            continue

        content = filepath.read_bytes()
        if placeholder not in content:
            continue

        filepath.write_bytes(content.replace(placeholder, distribution.encode()))

    control_filepath = tree / "DEBIAN" / "control"
    lines = [
        f"Version: {version}" if line.startswith("Version:") else line
        for line in control_filepath.read_text().splitlines()
    ]
    control_filepath.write_text("\n".join(lines) + "\n")


def list_new_distributions(
    distributions: frozenset[str], filepath: Path, diff_base: str
) -> frozenset[str]:
    """Return the distributions that were not listed yet in the file at filepath in the commit diff_base.

    Returns none if the commit is unknown, e.g. for manual runs or after a force push.
    """

    def run_git(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=filepath.resolve().parent,
            capture_output=True,
            text=True,
            check=False,
        )

    if not diff_base or run_git("cat-file", "-e", f"{diff_base}^{{commit}}").returncode:
        return frozenset()

    # Paths in git commands are relative to the working directory, the file's directory.
    filename = filepath.name
    if not run_git("ls-tree", "--name-only", diff_base, "--", filename).stdout:
        return distributions  # The file itself is new.

    result = run_git("show", f"{diff_base}:./{filename}")
    if result.returncode != 0:
        raise ReleaseError(
            f"Could not read '{filename}' of commit '{diff_base}': {result.stderr.strip()}"
        )
    previous_distributions = parse_distributions(result.stdout)
    return distributions - previous_distributions


def has_source_changed(source_directory: Path, diff_base: str, diff_head: str) -> bool:
    if not diff_base or not diff_head:
        return False

    result = subprocess.run(
        ["git", "diff", "--quiet", diff_base, diff_head, "--", str(source_directory)],
        cwd=REPOSITORY_DIRECTORY,
        capture_output=True,
        check=False,
    )
    # Exit code 1 means there are differences; other codes (e.g. an unknown commit) are ignored.
    return result.returncode == 1


def build_packages(
    store: PackageStore,
    distributions: frozenset[str],
    diff_base: str = "",
    diff_head: str = "",
) -> dict[str, list[Path]]:
    """Build every missing package and return the built package files per release name.

    The optional commit range is only used to warn about source changes without a version bump.
    """
    print(f"Distributions: {', '.join(sorted(distributions))}")
    if BUILD_DIRECTORY.exists():
        shutil.rmtree(BUILD_DIRECTORY)

    built: dict[str, list[Path]] = {}
    with tempfile.TemporaryDirectory() as work_directory:
        for source_directory in sorted(
            path for path in SOURCE_DIRECTORY.iterdir() if path.is_dir()
        ):
            control = read_control_file(source_directory / "DEBIAN" / "control")
            distribution_specific = uses_placeholder(source_directory)
            release_names = (
                sorted(distributions)
                if distribution_specific
                else [SHARED_RELEASE_NAME]
            )

            all_packages_exist = True
            for release_name in release_names:
                release = store.get_release(release_name)
                version = control["Version"]
                if distribution_specific:
                    version = f"{version}~{release_name}"

                filename = get_package_filename(
                    control["Package"], version, control["Architecture"]
                )

                # The content is unknown before building, so any asset with this label counts
                # as existing.
                check = release.check_package(filename, None)
                if check.exists:
                    print(
                        f"Skipping '{filename}': it already exists in '{release.tag}'."
                    )
                    continue

                if message := check.get_blocking_error():
                    raise ReleaseError(message)

                all_packages_exist = False
                print(f"Building package '{filename}' for '{release.tag}'.")

                tree = source_directory
                if distribution_specific:
                    tree = Path(work_directory) / f"{control['Package']}_{release_name}"
                    shutil.copytree(source_directory, tree, symlinks=True)
                    replace_placeholder(tree, release_name, version)

                output_filepath = BUILD_DIRECTORY / release_name / filename
                build_package(tree, output_filepath)
                built.setdefault(release_name, []).append(output_filepath)

            if all_packages_exist and has_source_changed(
                source_directory, diff_base, diff_head
            ):
                print(
                    f"Warning: '{source_directory.relative_to(REPOSITORY_DIRECTORY)}' changed, "
                    f"but version '{control['Version']}' already exists. Bump the version to "
                    "release the changes."
                )

    print(f"Built {sum(map(len, built.values()))} package(s) into '{BUILD_DIRECTORY}'.")
    return built


def main() -> None:
    # Keep log lines in order when stdout is a pipe, as in GitHub Actions.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_repository_arguments(parser)
    parser.add_argument(
        "--distributions",
        required=True,
        type=Path,
        help="file listing the distributions, e.g. distributions.txt",
    )
    parser.add_argument(
        "--upload",
        action="store_true",
        help="upload the built packages to their releases",
    )
    parser.add_argument(
        "--diff-base", default="", help="start of the changed commit range"
    )
    parser.add_argument(
        "--diff-head", default="", help="end of the changed commit range"
    )
    arguments = parser.parse_args()

    try:
        store = PackageStore.from_arguments(arguments)
        distributions = read_distributions(arguments.distributions)
        if arguments.upload:
            ensure_releases_exist(
                store,
                distributions,
                list_new_distributions(
                    distributions, arguments.distributions, arguments.diff_base
                ),
            )
        built = build_packages(
            store, distributions, arguments.diff_base, arguments.diff_head
        )
        if arguments.upload:
            for release_name, filepaths in built.items():
                upload_packages(store, release_name, filepaths)
    except (ReleaseError, InvalidPackageError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
