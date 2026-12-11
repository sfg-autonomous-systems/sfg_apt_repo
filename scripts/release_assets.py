#!/usr/bin/env python3
"""Upload Debian packages to the package releases, or download them for publishing.

See "scripts/package_storage.py" for how packages are stored and validated.

Usage:
    release_assets.py <repository options> upload --distributions <file> <distribution|shared>
        <package.deb>...
    release_assets.py <repository options> download --distributions <file> <packages directory>
    release_assets.py <repository options> list-distributions

The repository options select the releases and are passed in by the workflow:
    --repository <owner/name> --branch <branch> --production-branch <branch>
    --trusted-uploader <login>
The production branch uses the production releases, every other branch the test releases. The
GitHub CLI reads its token from GH_TOKEN.

--distributions is the list of distributions, usually "distributions.txt". Both commands fail if the
release of a listed distribution or the shared release is missing. Only upload on a test branch
creates missing releases.
"""

import argparse
import io
import sys
from pathlib import Path

from debian_package import InvalidPackageError
from package_storage import (
    PackageStore,
    ReleaseError,
    add_repository_arguments,
    download_packages,
    ensure_releases_exist,
    read_distributions,
    upload_packages,
)


def main() -> None:
    # Keep log lines in order when stdout is a pipe, as in GitHub Actions.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_repository_arguments(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)
    upload_parser = subparsers.add_parser("upload", help="upload packages to a release")
    upload_parser.add_argument(
        "release_name",
        help="Ubuntu codename, or 'shared' for packages installable on every distribution",
    )
    upload_parser.add_argument("packages", nargs="+", type=Path)
    download_parser = subparsers.add_parser(
        "download", help="download all packages for publishing"
    )
    download_parser.add_argument("packages_directory", type=Path)
    for subparser in (upload_parser, download_parser):
        subparser.add_argument(
            "--distributions",
            required=True,
            type=Path,
            help="file listing the distributions, e.g. distributions.txt",
        )
    subparsers.add_parser(
        "list-distributions", help="print the distributions with a release"
    )
    arguments = parser.parse_args()

    try:
        store = PackageStore.from_arguments(arguments)
        if arguments.command == "upload":
            ensure_releases_exist(store, read_distributions(arguments.distributions))
            upload_packages(store, arguments.release_name, arguments.packages)
        elif arguments.command == "download":
            download_packages(
                store,
                arguments.packages_directory,
                read_distributions(arguments.distributions),
            )
        elif arguments.command == "list-distributions":
            print("\n".join(store.list_distributions()))
    except (ReleaseError, InvalidPackageError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
