"""Tests for "scripts/verify_artifact_origin.py" with an in-memory fake of the GitHub API.

Run with:
    python3 -m unittest discover -s tests
"""

import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from verify_artifact_origin import (
    ArtifactOriginError,
    GitHubApi,
    parse_submitting_branches,
    verify_artifact_origin,
)

REPOSITORY = "sfg-autonomous-systems/worker"
RUN_ID = "42"
PACKAGE = Path("submitted_packages/demo_1.0.0_all.deb")
OTHER_PACKAGE = Path("submitted_packages/other_1.0.0_all.deb")
SUBMITTING_BRANCHES = frozenset({"lyrical"})
BRANCHES_FILE = Path(__file__).resolve().parent.parent / "branches.txt"


def make_certificate(**changes: Any) -> dict[str, Any]:
    """The certificate fields of an attestation, as "gh attestation verify" returns them."""
    certificate = {
        "sourceRepositoryURI": f"https://github.com/{REPOSITORY}",
        "sourceRepositoryRef": "refs/heads/main",
        "buildTrigger": "push",
        "runInvocationURI": f"https://github.com/{REPOSITORY}/actions/runs/{RUN_ID}/attempts/1",
    }
    certificate.update(changes)
    return certificate


class FakeGitHubApi(GitHubApi):
    """Answers GET requests from a dict of endpoint -> JSON object, unknown ones are 404.

    Packages without certificates have no valid attestation.
    """

    def __init__(
        self,
        responses: dict[str, dict[str, Any]],
        certificates: dict[Path, list[dict[str, Any]]],
    ) -> None:
        self.responses = responses
        self.certificates = certificates
        self.requests: list[str] = []

    def get(self, endpoint: str) -> dict[str, Any] | None:
        self.requests.append(endpoint)
        return self.responses.get(endpoint)

    def verify_attestations(
        self, package: Path, repository: str
    ) -> list[dict[str, Any]]:
        self.requests.append(f"verify {package.name} {repository}")
        if not self.certificates.get(package):
            raise ArtifactOriginError(f"'{package.name}' has no valid attestation.")
        return self.certificates[package]


def make_api(
    *certificates: dict[str, Any], branch_name: str = "main", protected: bool = True
) -> FakeGitHubApi:
    """A repository with the default branch "main" and a branch, and PACKAGE attested with the
    certificates."""
    return FakeGitHubApi(
        {
            f"repos/{REPOSITORY}": {"default_branch": "main"},
            f"repos/{REPOSITORY}/branches/{branch_name}": {
                "name": branch_name,
                "protected": protected,
            },
        },
        {PACKAGE: list(certificates) or [make_certificate()]},
    )


class VerifyArtifactOriginTest(unittest.TestCase):
    def verify(self, api: FakeGitHubApi, packages: list[Path] | None = None) -> str:
        return verify_artifact_origin(
            api,
            REPOSITORY,
            RUN_ID,
            [PACKAGE] if packages is None else packages,
            SUBMITTING_BRANCHES,
        )

    def assert_rejected(
        self, api: FakeGitHubApi, message: str, packages: list[Path] | None = None
    ) -> None:
        """Assert that the check rejects the packages for the expected reason.

        message is a regular expression that the error message must include (re.search), so
        escape characters like "(". It proves the packages were rejected by the intended check,
        not by an earlier one.
        """
        with self.assertRaisesRegex(ArtifactOriginError, message):
            self.verify(api, packages)

    def test_accepts_push_to_protected_branch(self) -> None:
        self.assertEqual(self.verify(make_api()), "main")

    def test_accepts_manual_runs(self) -> None:
        api = make_api(make_certificate(buildTrigger="workflow_dispatch"))
        self.assertEqual(self.verify(api), "main")

    def test_accepts_reruns_and_repository_name_in_other_case(self) -> None:
        url = f"https://github.com/{REPOSITORY.upper()}"
        api = make_api(
            make_certificate(
                sourceRepositoryURI=url,
                runInvocationURI=f"{url}/actions/runs/{RUN_ID}/attempts/3",
            )
        )
        self.assertEqual(self.verify(api), "main")

    def test_ignores_attestations_of_other_runs(self) -> None:
        # The same file can be attested by other runs, e.g. on an unprotected branch.
        api = make_api(
            make_certificate(
                sourceRepositoryRef="refs/heads/feature",
                runInvocationURI=f"https://github.com/{REPOSITORY}/actions/runs/7/attempts/1",
            ),
            make_certificate(),
        )
        self.assertEqual(self.verify(api), "main")

    def test_checks_every_package(self) -> None:
        api = make_api()
        api.certificates[OTHER_PACKAGE] = [make_certificate()]
        self.assertEqual(self.verify(api, [PACKAGE, OTHER_PACKAGE]), "main")
        api.certificates[OTHER_PACKAGE] = []
        self.assert_rejected(
            api,
            "'other_1.0.0_all.deb' has no valid attestation",
            [PACKAGE, OTHER_PACKAGE],
        )

    def test_rejects_package_without_attestation_of_the_run(self) -> None:
        for run in ("4", "421", "42/attempts/1/../../7"):
            with self.subTest(run=run):
                api = make_api(
                    make_certificate(
                        runInvocationURI=f"https://github.com/{REPOSITORY}/actions/runs/{run}/attempts/1"
                    )
                )
                self.assert_rejected(api, "has no attestation of run 42")

    def test_rejects_attestation_of_a_run_in_another_repository(self) -> None:
        api = make_api(
            make_certificate(
                runInvocationURI="https://github.com/attacker/worker/actions/runs/42/attempts/1"
            )
        )
        self.assert_rejected(api, "has no attestation of run 42")

    def test_rejects_code_of_forks(self) -> None:
        api = make_api(
            make_certificate(sourceRepositoryURI="https://github.com/attacker/worker")
        )
        self.assert_rejected(api, "built from 'https://github.com/attacker/worker'")

    def test_rejects_other_events(self) -> None:
        for event in (
            "pull_request",
            "pull_request_target",
            "schedule",
            "workflow_run",
            "",
        ):
            with self.subTest(event=event):
                api = make_api(make_certificate(buildTrigger=event))
                self.assert_rejected(api, "started by")

    def test_rejects_runs_on_tags(self) -> None:
        # The API reports "main" as the head branch of a run on a tag "main". The certificate has
        # the full ref.
        for ref in ("refs/tags/main", "refs/pull/1/merge", "main", ""):
            with self.subTest(ref=ref):
                api = make_api(make_certificate(sourceRepositoryRef=ref))
                self.assert_rejected(api, "which is not a branch")
                self.assertNotIn(f"repos/{REPOSITORY}/branches/main", api.requests)

    def test_rejects_branch_names_with_url_characters(self) -> None:
        # The API would read "main#x" as "main" and report the protected branch.
        for name in ("main#x", "ma%69n", "main?x", "main x", ""):
            with self.subTest(name=name):
                api = make_api(
                    make_certificate(sourceRepositoryRef=f"refs/heads/{name}")
                )
                self.assert_rejected(api, "invalid branch")
                self.assertEqual(api.requests, [f"verify {PACKAGE.name} {REPOSITORY}"])

    def test_accepts_listed_branch(self) -> None:
        api = make_api(
            make_certificate(sourceRepositoryRef="refs/heads/lyrical"),
            branch_name="lyrical",
        )
        self.assertEqual(self.verify(api), "lyrical")
        # The default branch is only looked up for branches that aren't listed.
        self.assertNotIn(f"repos/{REPOSITORY}", api.requests)

    def test_rejects_protected_branch_neither_default_nor_listed(self) -> None:
        # E.g. a new branch protected by a ruleset for "release/*" that doesn't restrict creations.
        api = make_api(
            make_certificate(sourceRepositoryRef="refs/heads/release/1"),
            branch_name="release/1",
        )
        self.assert_rejected(api, "neither the default branch nor listed")
        self.assertNotIn(f"repos/{REPOSITORY}/branches/release/1", api.requests)

    def test_rejects_default_branch_of_missing_repository(self) -> None:
        api = make_api()
        del api.responses[f"repos/{REPOSITORY}"]
        self.assert_rejected(api, "doesn't exist")

    def test_parses_submitting_branches(self) -> None:
        self.assertEqual(
            parse_submitting_branches("# comment\n\n humble \nrelease/1\n"),
            frozenset({"humble", "release/1"}),
        )
        for name in ("main#x", "ma%69n"):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ArtifactOriginError, "Invalid branch name"),
            ):
                parse_submitting_branches(name)

    def test_branches_file_is_valid(self) -> None:
        self.assertTrue(parse_submitting_branches(BRANCHES_FILE.read_text()))

    def test_rejects_branch_with_other_name(self) -> None:
        api = make_api(make_certificate(sourceRepositoryRef="refs/heads/feature"))
        api.responses[f"repos/{REPOSITORY}"] = {"default_branch": "feature"}
        api.responses[f"repos/{REPOSITORY}/branches/feature"] = {
            "name": "main",
            "protected": True,
        }
        self.assert_rejected(api, "'feature' is not a branch")

    def test_rejects_deleted_branch(self) -> None:
        api = make_api(make_certificate(sourceRepositoryRef="refs/heads/lyrical"))
        self.assert_rejected(api, "'lyrical' is not a branch")

    def test_rejects_unprotected_branch(self) -> None:
        self.assert_rejected(make_api(protected=False), "is not protected")

    def test_rejects_artifact_without_packages(self) -> None:
        self.assert_rejected(make_api(), "has no packages", [])

    def test_rejects_invalid_arguments(self) -> None:
        api = make_api()
        with self.assertRaisesRegex(ArtifactOriginError, "Invalid repository"):
            verify_artifact_origin(
                api, "worker", RUN_ID, [PACKAGE], SUBMITTING_BRANCHES
            )
        with self.assertRaisesRegex(ArtifactOriginError, "Invalid run ID"):
            verify_artifact_origin(
                api, REPOSITORY, "42/../1", [PACKAGE], SUBMITTING_BRANCHES
            )
        self.assertEqual(api.requests, [])


if __name__ == "__main__":
    unittest.main()
