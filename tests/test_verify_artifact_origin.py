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
    verify_artifact_origin,
)

REPOSITORY = "sfg-autonomous-systems/worker"
RUN_ID = "42"
BRANCH_SHA = "a" * 40
OLD_SHA = "b" * 40
OTHER_SHA = "c" * 40


class FakeGitHubApi(GitHubApi):
    """Answers GET requests from a dict of endpoint -> JSON object; unknown endpoints are 404."""

    def __init__(self, responses: dict[str, dict[str, Any]]) -> None:
        self.responses = responses
        self.requests: list[str] = []

    def get(self, endpoint: str) -> dict[str, Any] | None:
        self.requests.append(endpoint)
        return self.responses.get(endpoint)


def make_run(**changes: Any) -> dict[str, Any]:
    run = {
        "event": "push",
        "head_branch": "main",
        "head_sha": BRANCH_SHA,
        "head_repository": {"full_name": REPOSITORY},
    }
    run.update(changes)
    return run


def make_api(
    run: dict[str, Any],
    branch_name: str = "main",
    protected: bool = True,
    comparisons: dict[str, str] | None = None,
) -> FakeGitHubApi:
    """A repository with one branch at BRANCH_SHA and OLD_SHA as its ancestor."""
    if comparisons is None:
        comparisons = {
            BRANCH_SHA: "identical",
            OLD_SHA: "behind",
            OTHER_SHA: "diverged",
        }
    responses: dict[str, dict[str, Any]] = {
        f"repos/{REPOSITORY}/actions/runs/{RUN_ID}": run,
        f"repos/{REPOSITORY}/branches/{branch_name}": {
            "name": branch_name,
            "protected": protected,
            "commit": {"sha": BRANCH_SHA},
        },
    }
    for sha, status in comparisons.items():
        responses[f"repos/{REPOSITORY}/compare/{BRANCH_SHA}...{sha}"] = {
            "status": status
        }
    return FakeGitHubApi(responses)


class VerifyArtifactOriginTest(unittest.TestCase):
    def assert_rejected(self, api: FakeGitHubApi, message: str) -> None:
        """Assert that the check rejects the run for the expected reason.

        message is a regular expression that the error message must include (re.search), so
        escape characters like "(". It proves the run was rejected by the intended check, not
        by an earlier one.
        """
        with self.assertRaisesRegex(ArtifactOriginError, message):
            verify_artifact_origin(api, REPOSITORY, RUN_ID)

    def test_accepts_head_of_protected_branch(self) -> None:
        self.assertEqual(
            verify_artifact_origin(make_api(make_run()), REPOSITORY, RUN_ID), "main"
        )

    def test_accepts_ancestor_of_protected_branch(self) -> None:
        # E.g. a re-run of an older push after the branch moved on.
        api = make_api(make_run(head_sha=OLD_SHA))
        self.assertEqual(verify_artifact_origin(api, REPOSITORY, RUN_ID), "main")

    def test_accepts_manual_runs(self) -> None:
        api = make_api(make_run(event="workflow_dispatch"))
        self.assertEqual(verify_artifact_origin(api, REPOSITORY, RUN_ID), "main")

    def test_accepts_repository_name_in_other_case(self) -> None:
        api = make_api(make_run(head_repository={"full_name": REPOSITORY.upper()}))
        self.assertEqual(verify_artifact_origin(api, REPOSITORY, RUN_ID), "main")

    def test_rejects_other_events(self) -> None:
        for event in (
            "pull_request",
            "pull_request_target",
            "schedule",
            "workflow_run",
            "",
        ):
            with self.subTest(event=event):
                self.assert_rejected(make_api(make_run(event=event)), "was started by")

    def test_rejects_runs_of_forks(self) -> None:
        api = make_api(make_run(head_repository={"full_name": "attacker/worker"}))
        self.assert_rejected(api, "built code of 'attacker/worker'")

    def test_rejects_missing_head_repository(self) -> None:
        self.assert_rejected(
            make_api(make_run(head_repository=None)), "built code of ''"
        )

    def test_rejects_branch_names_with_url_characters(self) -> None:
        # The API would read "main#x" as "main" and report the protected branch.
        for name in ("main#x", "ma%69n", "main?x", "main x", ""):
            with self.subTest(name=name):
                api = make_api(make_run(head_branch=name))
                self.assert_rejected(api, "invalid head branch")
                self.assertEqual(
                    api.requests, [f"repos/{REPOSITORY}/actions/runs/{RUN_ID}"]
                )

    def test_rejects_branch_with_other_name(self) -> None:
        api = make_api(make_run(head_branch="feature"))
        api.responses[f"repos/{REPOSITORY}/branches/feature"] = {
            "name": "main",
            "protected": True,
            "commit": {"sha": BRANCH_SHA},
        }
        self.assert_rejected(api, "'feature' is not a branch")

    def test_rejects_unknown_branch(self) -> None:
        # E.g. a run on a tag that has no branch with the same name.
        self.assert_rejected(
            make_api(make_run(head_branch="v1.0")), "'v1.0' is not a branch"
        )

    def test_rejects_unprotected_branch(self) -> None:
        self.assert_rejected(make_api(make_run(), protected=False), "is not protected")

    def test_rejects_commit_not_on_branch(self) -> None:
        # E.g. a run on a tag named "main", or on a branch that was force-pushed away.
        api = make_api(make_run(head_sha=OTHER_SHA))
        self.assert_rejected(
            api, "is not on branch 'main' \\(comparison status 'diverged'\\)"
        )

    def test_rejects_commit_ahead_of_branch(self) -> None:
        api = make_api(make_run(head_sha=OTHER_SHA), comparisons={OTHER_SHA: "ahead"})
        self.assert_rejected(api, "comparison status 'ahead'")

    def test_rejects_unknown_commit(self) -> None:
        api = make_api(make_run(head_sha=OTHER_SHA), comparisons={})
        self.assert_rejected(api, "comparison status 'unknown'")

    def test_rejects_invalid_head_commit(self) -> None:
        self.assert_rejected(make_api(make_run(head_sha="main")), "invalid head commit")

    def test_rejects_unknown_run(self) -> None:
        self.assert_rejected(FakeGitHubApi({}), "doesn't exist")

    def test_rejects_invalid_arguments(self) -> None:
        api = make_api(make_run())
        with self.assertRaisesRegex(ArtifactOriginError, "Invalid repository"):
            verify_artifact_origin(api, "worker", RUN_ID)
        with self.assertRaisesRegex(ArtifactOriginError, "Invalid run ID"):
            verify_artifact_origin(api, REPOSITORY, "42/../1")
        self.assertEqual(api.requests, [])


if __name__ == "__main__":
    unittest.main()
