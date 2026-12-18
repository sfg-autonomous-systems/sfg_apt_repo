"""Tests for "scripts/package_storage.py" with an in-memory fake of the GitHub releases.

Like GitHub releases, the fake replaces "~" and ":" in asset names with ".", keeps labels as given,
gives every asset a SHA-256 digest, and fails when an asset name is uploaded twice.

Building test packages requires dpkg-deb, so run the tests on Ubuntu:
    python3 -m unittest discover -s tests
"""

import argparse
import contextlib
import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import package_storage
from debian_package import (
    InvalidPackageError,
    compute_sha256,
    read_tree_package_names,
)
from package_storage import (
    SHARED_RELEASE_NAME,
    GitHubReleaseAsset,
    PackageStatus,
    PackageStore,
    ReleaseApi,
    ReleaseError,
    add_repository_arguments,
    download_packages,
    ensure_releases_exist,
    get_github_release_asset_name,
    read_distributions,
    upload_packages,
    validate_release_name,
)

TRUSTED_UPLOADER = "uploader[bot]"


class FakeGitHubReleaseClient(ReleaseApi):
    def __init__(self) -> None:
        self.corrupted_assets: set[str] = set()
        # Assets uploaded by someone other than the uploader app, keyed by (tag, asset name).
        self.uploaders: dict[tuple[str, str], str] = {}
        self.releases: dict[
            str, dict[str, tuple[str, bytes]]
        ] = {}  # tag -> asset name -> (label, content)
        self.uploads = 0

    def list_release_tags(self) -> list[str]:
        return list(self.releases)

    def get_release_id(self, tag: str) -> int | None:
        return list(self.releases).index(tag) if tag in self.releases else None

    def list_assets(self, release_id: int) -> list[GitHubReleaseAsset]:
        tag = list(self.releases)[release_id]
        return [
            GitHubReleaseAsset(
                name=name,
                label=label,
                digest=f"sha256:{hashlib.sha256(content).hexdigest()}",
                uploader=self.uploaders.get((tag, name), TRUSTED_UPLOADER),
            )
            for name, (label, content) in self.releases[tag].items()
        ]

    def create_release(self, tag: str) -> None:
        self.releases[tag] = {}

    def upload(self, tag: str, files: list[tuple[Path, str]]) -> None:
        if tag not in self.releases:
            raise ReleaseError("release not found")
        for filepath, label in files:
            name = get_github_release_asset_name(filepath.name)
            if name in self.releases[tag]:
                raise ReleaseError(
                    f"asset under the same name already exists: [{name}]"
                )
            self.releases[tag][name] = (label, filepath.read_bytes())
        self.uploads += 1

    def download(self, tag: str, directory: Path) -> None:
        for name, (_, content) in self.releases[tag].items():
            if name in self.corrupted_assets:
                content = b"corrupted"
            (directory / name).write_bytes(content)


class PackageStorageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.directory)
        self.api = FakeGitHubReleaseClient()
        for tag in ("test-shared", "test-jammy", "test-noble"):
            self.api.create_release(tag)
        self.store = PackageStore(self.api, "test-", TRUSTED_UPLOADER)

    def build(self, package: str, version: str, description: str = "test") -> Path:
        tree = self.directory / "trees" / f"{package}_{version}_{description}"
        (tree / "DEBIAN").mkdir(parents=True)
        (tree / "DEBIAN" / "control").write_text(
            f"Package: {package}\nVersion: {version}\nArchitecture: all\n"
            f"Maintainer: Test <test@example.com>\nDescription: {description}\n"
        )
        output = self.directory / "debs" / description / f"{package}_{version}_all.deb"
        output.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["dpkg-deb", "--root-owner-group", "--build", str(tree), str(output)],
            check=True,
            capture_output=True,
        )
        return output

    def download(self) -> Path:
        packages_directory = self.directory / "packages"
        download_packages(self.store, packages_directory, frozenset({"jammy", "noble"}))
        return packages_directory

    def labels(self, tag: str) -> set[str]:
        return {label for label, _ in self.api.releases.get(tag, {}).values()}

    def test_test_runs_use_test_prefix_and_trust_the_workflow_token(self) -> None:
        production = PackageStore.for_run(self.api, True)
        self.assertEqual(production.get_release("jammy").tag, "jammy")
        self.assertEqual(production.trusted_uploader, "sfg-apt-repo-uploader[bot]")
        test = PackageStore.for_run(self.api, False)
        self.assertEqual(test.get_release("jammy").tag, "test-jammy")
        self.assertEqual(test.trusted_uploader, "github-actions[bot]")

    def test_repository_arguments_select_the_releases(self) -> None:
        parser = argparse.ArgumentParser()
        add_repository_arguments(parser)
        options = ["--repository=owner/name"]
        store = PackageStore.from_arguments(
            parser.parse_args([*options, "--production=true"])
        )
        self.assertEqual(store.get_release("jammy").tag, "jammy")
        self.assertEqual(store.trusted_uploader, "sfg-apt-repo-uploader[bot]")
        store = PackageStore.from_arguments(
            parser.parse_args([*options, "--production=false"])
        )
        self.assertEqual(store.get_release("jammy").tag, "test-jammy")
        # Anything else is refused, and the option is required.
        with contextlib.redirect_stderr(io.StringIO()):
            for arguments in ([*options, "--production=yes"], options):
                with self.assertRaises(SystemExit):
                    parser.parse_args(arguments)
        with self.assertRaisesRegex(ReleaseError, "--repository"):
            PackageStore.from_arguments(
                parser.parse_args(["--repository=", "--production=false"])
            )

    def test_distributions_exclude_shared_and_other_prefixes(self) -> None:
        for tag in (
            "shared",
            "jammy",
            "test-shared",
            "test-jammy",
            "test-noble",
            "v1.0",
        ):
            self.api.create_release(tag)
        self.assertEqual(self.store.list_distributions(), ["jammy", "noble"])
        self.assertEqual(
            PackageStore(self.api, "", TRUSTED_UPLOADER).list_distributions(), ["jammy"]
        )

    def test_upload_labels_with_canonical_name(self) -> None:
        package = self.build("demo", "1.0.0~jammy1")
        upload_packages(self.store, "jammy", [package])
        self.assertEqual(self.labels("test-jammy"), {"demo_1.0.0~jammy1_all.deb"})
        self.assertIn("demo_1.0.0.jammy1_all.deb", self.api.releases["test-jammy"])

    def test_upload_renames_to_canonical_name(self) -> None:
        package = self.build("demo", "1.0.0")
        renamed = package.with_name("whatever.deb")
        package.rename(renamed)
        upload_packages(self.store, "jammy", [renamed])
        self.assertEqual(self.labels("test-jammy"), {"demo_1.0.0_all.deb"})

    def test_identical_resubmission_is_skipped(self) -> None:
        package = self.build("demo", "1.0.0")
        upload_packages(self.store, "jammy", [package])
        upload_packages(self.store, "jammy", [package])
        self.assertEqual(self.api.uploads, 1)

    def test_same_version_with_different_content_fails(self) -> None:
        upload_packages(self.store, "jammy", [self.build("demo", "1.0.0", "first")])
        with self.assertRaises(ReleaseError):
            upload_packages(
                self.store, "jammy", [self.build("demo", "1.0.0", "rebuilt")]
            )

    def test_sanitized_name_collision_fails(self) -> None:
        upload_packages(self.store, "jammy", [self.build("demo", "1.0.0~jammy1")])
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "jammy", [self.build("demo", "1.0.0.jammy1")])
        self.assertEqual(self.api.uploads, 1)

    def test_unlabeled_asset_with_same_name_fails(self) -> None:
        self.api.create_release("test-jammy")
        self.api.releases["test-jammy"]["demo_1.0.0_all.deb"] = (
            "",
            b"manual upload",
        )
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "jammy", [self.build("demo", "1.0.0")])

    def test_package_in_shared_cannot_be_added_to_distribution(self) -> None:
        self.api.create_release("test-jammy")
        package = self.build("demo", "1.0.0")
        upload_packages(self.store, SHARED_RELEASE_NAME, [package])
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "jammy", [package])

    def test_package_in_distribution_cannot_be_added_to_shared(self) -> None:
        package = self.build("demo", "1.0.0")
        upload_packages(self.store, "noble", [package])
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, SHARED_RELEASE_NAME, [package])

    def test_one_invalid_package_blocks_the_whole_upload(self) -> None:
        broken = self.directory / "broken.deb"
        broken.write_text("not a package")
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "jammy", [self.build("demo", "1.0.0"), broken])
        self.assertEqual(self.api.uploads, 0)

    def test_duplicate_package_in_one_submission_fails(self) -> None:
        package = self.build("demo", "1.0.0")
        copy = self.directory / "copy.deb"
        shutil.copyfile(package, copy)
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "jammy", [package, copy])

    def test_reserved_package_name_blocks_the_whole_upload(self) -> None:
        # E.g. a submitted sfg-apt-source with a higher version would replace the bootstrap package.
        packages = [self.build("demo", "1.0.0"), self.build("sfg-apt-source", "99.0.0")]
        with self.assertRaisesRegex(ReleaseError, "internal package 'sfg-apt-source'"):
            upload_packages(
                self.store,
                "jammy",
                packages,
                reserved_package_names=frozenset(
                    {"sfg-apt-source", "sfg-rosdep-index"}
                ),
            )
        self.assertEqual(self.api.uploads, 0)

    def test_other_package_names_are_not_reserved(self) -> None:
        upload_packages(
            self.store,
            "jammy",
            [self.build("sfg-apt-source-extra", "1.0.0")],
            reserved_package_names=frozenset({"sfg-apt-source"}),
        )
        self.assertEqual(
            self.labels("test-jammy"), {"sfg-apt-source-extra_1.0.0_all.deb"}
        )

    def test_ros_package_of_unknown_ros_distribution_blocks_the_whole_upload(
        self,
    ) -> None:
        # Publishing fails for a ROS distribution without rosdep rules, so this would block every publish.
        packages = [
            self.build("ros-humble-demo", "1.0.0"),
            self.build("ros-foo-demo", "1.0.0"),
        ]
        with self.assertRaisesRegex(ReleaseError, "ROS distribution 'foo'"):
            upload_packages(
                self.store, "jammy", packages, ros_distributions=frozenset({"humble"})
            )
        self.assertEqual(self.api.uploads, 0)

    def test_ros_packages_of_listed_ros_distributions_and_other_packages_are_uploaded(
        self,
    ) -> None:
        upload_packages(
            self.store,
            "jammy",
            [self.build("ros-humble-demo", "1.0.0"), self.build("demo", "1.0.0")],
            ros_distributions=frozenset({"humble"}),
        )
        self.assertEqual(
            self.labels("test-jammy"),
            {"ros-humble-demo_1.0.0_all.deb", "demo_1.0.0_all.deb"},
        )

    def test_internal_packages_of_this_repository_are_found(self) -> None:
        source_directory = Path(__file__).resolve().parent.parent / "src"
        self.assertEqual(
            read_tree_package_names(source_directory),
            {"sfg-apt-source", "sfg-rosdep-index"},
        )

    def test_internal_packages_must_exist(self) -> None:
        with self.assertRaisesRegex(InvalidPackageError, "is not a directory"):
            read_tree_package_names(self.directory / "missing")
        (self.directory / "empty").mkdir()
        with self.assertRaisesRegex(InvalidPackageError, "has no package trees"):
            read_tree_package_names(self.directory / "empty")

    def test_asset_limit(self) -> None:
        self.api.create_release("test-jammy")
        for index in range(package_storage.ASSET_LIMIT):
            self.api.releases["test-jammy"][f"filler_{index}.deb"] = (
                f"filler_{index}.deb",
                b"",
            )
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "jammy", [self.build("demo", "1.0.0")])

    def test_invalid_release_name_fails(self) -> None:
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "Jammy-1", [self.build("demo", "1.0.0")])

    def test_release_names(self) -> None:
        for valid in (SHARED_RELEASE_NAME, "jammy"):
            validate_release_name(valid)
        for invalid in ("Jammy", "jammy-1", ""):
            with self.assertRaises(ReleaseError):
                validate_release_name(invalid)

    def test_download_restores_canonical_names_and_adds_shared_packages(self) -> None:
        upload_packages(self.store, "jammy", [self.build("demo", "1.0.0~jammy1")])
        upload_packages(self.store, "noble", [self.build("demo", "1.0.0~noble1")])
        shared = self.build("shared", "2.0.0")
        upload_packages(self.store, SHARED_RELEASE_NAME, [shared])

        packages_directory = self.download()

        self.assertEqual(
            sorted(
                str(path.relative_to(packages_directory))
                for path in packages_directory.rglob("*.deb")
            ),
            [
                "jammy/demo_1.0.0~jammy1_all.deb",
                "jammy/shared_2.0.0_all.deb",
                "noble/demo_1.0.0~noble1_all.deb",
                "noble/shared_2.0.0_all.deb",
            ],
        )
        self.assertEqual(
            compute_sha256(packages_directory / "noble" / "shared_2.0.0_all.deb"),
            compute_sha256(shared),
        )

    def test_download_fails_if_any_required_release_is_missing(self) -> None:
        for tag in ("test-shared", "test-jammy", "test-noble"):
            with self.subTest(tag=tag):
                assets = self.api.releases.pop(tag)
                with self.assertRaisesRegex(ReleaseError, f"Missing.*'{tag}'"):
                    self.download()
                self.api.releases[tag] = assets

    def test_download_skips_unlisted_distributions(self) -> None:
        self.api.create_release("test-focal")
        upload_packages(self.store, "focal", [self.build("old", "1.0.0")])
        packages_directory = self.download()
        self.assertEqual(
            sorted(path.name for path in packages_directory.iterdir()),
            ["jammy", "noble"],
        )

    def test_upload_does_not_create_the_release(self) -> None:
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "focal", [self.build("demo", "1.0.0")])
        self.assertNotIn("test-focal", self.api.releases)

    def test_only_releases_of_new_distributions_are_created(self) -> None:
        store = PackageStore(self.api, "", TRUSTED_UPLOADER)
        for tag in ("shared", "jammy"):
            self.api.create_release(tag)
        ensure_releases_exist(
            store, frozenset({"jammy", "noble"}), frozenset({"noble"})
        )
        self.assertIn("noble", self.api.releases)

        # "jammy" was deleted: nothing is created, not even the release of the new distribution.
        del self.api.releases["jammy"]
        with self.assertRaisesRegex(ReleaseError, r"Missing release\(s\): 'jammy'\."):
            ensure_releases_exist(
                store,
                frozenset({"jammy", "noble", "resolute"}),
                frozenset({"resolute"}),
            )
        self.assertNotIn("jammy", self.api.releases)
        self.assertNotIn("resolute", self.api.releases)

    def test_deleted_shared_release_is_not_recreated(self) -> None:
        store = PackageStore(self.api, "", TRUSTED_UPLOADER)
        with self.assertRaisesRegex(ReleaseError, r"Missing release\(s\): 'shared'\."):
            ensure_releases_exist(store, frozenset({"jammy"}), frozenset({"jammy"}))

    def test_missing_test_releases_are_always_created(self) -> None:
        self.api.releases.clear()
        ensure_releases_exist(self.store, frozenset({"jammy"}))
        self.assertEqual(set(self.api.releases), {"test-shared", "test-jammy"})

    def test_read_distributions(self) -> None:
        filepath = self.directory / "distributions.txt"
        filepath.write_text("# Comment\n\njammy\n  noble  \njammy\n")
        self.assertEqual(read_distributions(filepath), {"jammy", "noble"})
        for invalid in ("shared\n", "Jammy\n", "jammy noble\n", "# Comment\n"):
            filepath.write_text(invalid)
            with self.assertRaises(ReleaseError):
                read_distributions(filepath)

    def test_distributions_file_of_this_repository_is_valid(self) -> None:
        filepath = Path(__file__).resolve().parent.parent / "distributions.txt"
        self.assertIn("noble", read_distributions(filepath))

    def test_download_detects_corrupted_asset(self) -> None:
        upload_packages(self.store, "jammy", [self.build("demo", "1.0.0")])
        self.api.corrupted_assets.add("demo_1.0.0_all.deb")
        with self.assertRaisesRegex(ReleaseError, "digest"):
            self.download()

    def test_manually_uploaded_asset_blocks_upload(self) -> None:
        package = self.build("demo", "1.0.0")
        upload_packages(self.store, "jammy", [package])
        self.api.uploaders[("test-jammy", "demo_1.0.0_all.deb")] = "someone"

        check = self.store.get_release("jammy").check_package(
            "demo_1.0.0_all.deb", None
        )
        self.assertEqual(check.status, PackageStatus.UNTRUSTED)
        self.assertEqual(check.uploader, "someone")
        # Even identical content is refused, because the existing asset can't be trusted.
        with self.assertRaises(ReleaseError):
            upload_packages(self.store, "jammy", [package])

    def test_manually_uploaded_asset_with_sanitized_name_blocks_upload(self) -> None:
        self.api.create_release("test-jammy")
        self.api.releases["test-jammy"]["demo_1.0.0.jammy1_all.deb"] = (
            "demo_1.0.0.jammy1_all.deb",
            b"manual upload",
        )
        self.api.uploaders[("test-jammy", "demo_1.0.0.jammy1_all.deb")] = "someone"

        check = self.store.get_release("jammy").check_package(
            "demo_1.0.0~jammy1_all.deb", None
        )
        self.assertEqual(check.status, PackageStatus.UNTRUSTED)

    def test_download_refuses_manually_uploaded_asset(self) -> None:
        upload_packages(self.store, "jammy", [self.build("demo", "1.0.0")])
        self.api.uploaders[("test-jammy", "demo_1.0.0_all.deb")] = "someone"
        with self.assertRaisesRegex(ReleaseError, "not uploaded by"):
            self.download()

    def test_trusted_uploader_can_be_configured(self) -> None:
        store = PackageStore(self.api, "test-", "tester")
        self.api.create_release("test-jammy")
        self.api.releases["test-jammy"]["demo_1.0.0_all.deb"] = (
            "demo_1.0.0_all.deb",
            b"",
        )
        self.api.uploaders[("test-jammy", "demo_1.0.0_all.deb")] = "tester"
        check = store.get_release("jammy").check_package("demo_1.0.0_all.deb", None)
        self.assertEqual(check.status, PackageStatus.DIFFERENT)

    def test_check_package_without_digest_treats_existing_label_as_different(
        self,
    ) -> None:
        upload_packages(self.store, "jammy", [self.build("demo", "1.0.0")])
        self.assertEqual(
            self.store.get_release("jammy")
            .check_package("demo_1.0.0_all.deb", None)
            .status,
            PackageStatus.DIFFERENT,
        )
        self.assertEqual(
            self.store.get_release("jammy")
            .check_package("demo_2.0.0_all.deb", None)
            .status,
            PackageStatus.NEW,
        )


if __name__ == "__main__":
    unittest.main()
