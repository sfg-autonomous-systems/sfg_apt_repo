"""Tests for "scripts/build_internal_packages.py" with the real packages in "src" and a fake of the releases.

Building packages requires dpkg-deb, so run the tests on Ubuntu:
    python3 -m unittest discover -s tests
"""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPOSITORY_DIRECTORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPOSITORY_DIRECTORY / "scripts"))

import build_internal_packages
from debian_package import read_control_field
from package_storage import SHARED_RELEASE_NAME, PackageStore, upload_packages
from test_package_storage import TRUSTED_UPLOADER, FakeGitHubReleaseClient

DISTRIBUTIONS = ["jammy", "noble"]


def extract(filepath: Path, member: str) -> bytes:
    content = subprocess.run(
        ["dpkg-deb", "--fsys-tarfile", str(filepath)], capture_output=True, check=True
    ).stdout
    return subprocess.run(
        ["tar", "-xO", member], input=content, capture_output=True, check=True
    ).stdout


class BuildInternalPackagesTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory)

        original_build_directory = build_internal_packages.BUILD_DIRECTORY
        build_internal_packages.BUILD_DIRECTORY = directory / "build"
        self.addCleanup(
            setattr,
            build_internal_packages,
            "BUILD_DIRECTORY",
            original_build_directory,
        )

        self.api = FakeGitHubReleaseClient()
        for tag in ("test-shared", "test-jammy", "test-noble"):
            self.api.create_release(tag)
        self.store = PackageStore(self.api, "test-", TRUSTED_UPLOADER)

    def built_names(self, built: dict[str, list[Path]]) -> dict[str, list[str]]:
        return {
            release_name: sorted(path.name for path in paths)
            for release_name, paths in built.items()
        }

    def test_builds_distribution_specific_and_shared_packages(self) -> None:
        names = self.built_names(
            build_internal_packages.build_packages(self.store, DISTRIBUTIONS)
        )

        self.assertEqual(names["jammy"], ["sfg-apt-source_1.0.0~jammy_all.deb"])
        self.assertEqual(names["noble"], ["sfg-apt-source_1.0.0~noble_all.deb"])
        self.assertEqual(names[SHARED_RELEASE_NAME], ["sfg-rosdep-index_1.0.0_all.deb"])

    def test_placeholder_and_version_are_replaced(self) -> None:
        built = build_internal_packages.build_packages(self.store, DISTRIBUTIONS)
        package = built["noble"][0]

        self.assertEqual(read_control_field(package, "Version"), "1.0.0~noble")
        sources = extract(
            package, "./etc/apt/sources.list.d/sfg-apt-repo.sources"
        ).decode()
        self.assertIn("Suites: noble\n", sources)
        self.assertNotIn(build_internal_packages.DISTRIBUTION_PLACEHOLDER, sources)

    def test_preinst_checks_the_distribution(self) -> None:
        built = build_internal_packages.build_packages(self.store, DISTRIBUTIONS)
        package = built["jammy"][0]

        control_directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, control_directory)
        subprocess.run(
            ["dpkg-deb", "--control", str(package), str(control_directory)],
            check=True,
        )
        preinst = control_directory / "preinst"
        self.assertTrue(preinst.stat().st_mode & 0o111, "preinst must be executable")
        content = preinst.read_text()
        self.assertIn('"${UBUNTU_CODENAME}" != "jammy"', content)
        self.assertNotIn(build_internal_packages.DISTRIBUTION_PLACEHOLDER, content)

    def test_keyring_is_shipped_unchanged(self) -> None:
        built = build_internal_packages.build_packages(self.store, DISTRIBUTIONS)
        keyring = "usr/share/keyrings/sfg-apt-repo.gpg"
        self.assertEqual(
            extract(built["jammy"][0], f"./{keyring}"),
            (REPOSITORY_DIRECTORY / "src" / "sfg-apt-source" / keyring).read_bytes(),
        )

    def test_existing_versions_are_not_rebuilt(self) -> None:
        built = build_internal_packages.build_packages(self.store, DISTRIBUTIONS)
        for release_name, paths in built.items():
            upload_packages(self.store, release_name, paths)

        self.assertEqual(
            build_internal_packages.build_packages(self.store, DISTRIBUTIONS), {}
        )

    def test_new_distribution_only_gets_distribution_specific_packages(self) -> None:
        built = build_internal_packages.build_packages(self.store, DISTRIBUTIONS)
        for release_name, paths in built.items():
            upload_packages(self.store, release_name, paths)

        self.api.create_release("test-resolute")
        names = self.built_names(
            build_internal_packages.build_packages(
                self.store, [*DISTRIBUTIONS, "resolute"]
            )
        )
        self.assertEqual(names, {"resolute": ["sfg-apt-source_1.0.0~resolute_all.deb"]})

    def build_with_changed_sources(self, store: PackageStore) -> str:
        """Build as if every source changed in the commit range and return the output."""
        output = io.StringIO()
        with (
            mock.patch.object(
                build_internal_packages, "has_source_changed", return_value=True
            ),
            contextlib.redirect_stdout(output),
        ):
            build_internal_packages.build_packages(store, DISTRIBUTIONS, "base", "head")
        return output.getvalue()

    def test_warns_about_changed_sources_of_existing_versions(self) -> None:
        built = build_internal_packages.build_packages(self.store, DISTRIBUTIONS)
        for release_name, paths in built.items():
            upload_packages(self.store, release_name, paths)

        output = self.build_with_changed_sources(self.store)
        self.assertIn("Warning: 'src/sfg-apt-source' changed", output)
        self.assertIn("Warning: 'src/sfg-rosdep-index' changed", output)

    def test_new_distributions_are_the_ones_added_since_a_commit(self) -> None:
        repository = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repository)
        filepath = repository / "distributions.txt"

        def git(*arguments: str) -> str:
            identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
            return subprocess.run(
                ["git", *identity, *arguments],
                cwd=repository,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()

        git("init")
        git("commit", "--allow-empty", "--message", "Without the file")
        without_file = git("rev-parse", "HEAD")
        filepath.write_text("# Comment\njammy\n")
        git("add", ".")
        git("commit", "--message", "Add jammy")
        with_jammy = git("rev-parse", "HEAD")

        with (
            mock.patch.object(
                build_internal_packages, "REPOSITORY_DIRECTORY", repository
            ),
            mock.patch.object(
                build_internal_packages, "DISTRIBUTIONS_FILEPATH", filepath
            ),
        ):
            for diff_base, expected in (
                (without_file, ["jammy", "noble"]),
                (with_jammy, ["noble"]),
                ("", []),  # Manual run.
                ("0" * 40, []),  # First push of a branch.
            ):
                with self.subTest(diff_base=diff_base):
                    self.assertEqual(
                        build_internal_packages.list_new_distributions(
                            ["jammy", "noble"], diff_base
                        ),
                        expected,
                    )


if __name__ == "__main__":
    unittest.main()
