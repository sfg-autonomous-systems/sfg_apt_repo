#!/usr/bin/env python3
"""Verify that a submitted artifact was built from the code of a protected branch.

Only packages built from the code of a protected branch may reach the production releases. Whether
the branch also requires reviews isn't checked: GitHub reports a branch as protected for any rule,
e.g. only "Restrict deletions". Admins check this before granting a repository access to the
submitter secrets, see the README. The workflow run that uploaded the artifact must:

    - be started by "push" or "workflow_dispatch", so it ran the code of its head commit, unlike
      e.g. "pull_request", which runs a merge commit,
    - run in the submitting repository itself, not in a fork,
    - name a protected branch of that repository as its head branch,
    - have a head commit that is on that branch: its head or one of its ancestors.

The head branch name alone proves nothing. A tag or a branch in a fork can have the name of a
protected branch, and the API reads a name like "main#x" as "main", because "#" starts the URL
fragment. So the name is validated, the branch the API returns must have the same name, and the head
commit must be on it.

Usage:
    verify_artifact_origin.py --repository <owner/name> --run-id <run ID>

The GitHub CLI reads its token from GH_TOKEN.
"""

import argparse
import json
import re
import subprocess
import sys
from abc import ABC, abstractmethod
from typing import Any

ALLOWED_EVENTS = ("push", "workflow_dispatch")
# Statuses of the comparison "<branch head>...<run head>" if the run head is on the branch.
ON_BRANCH_STATUSES = ("identical", "behind")
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
RUN_ID_PATTERN = re.compile(r"^[0-9]+$")
# Stricter than git: no characters with a meaning in URLs, such as "#", "%" or "?".
BRANCH_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._/-]+$")
COMMIT_SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")


class ArtifactOriginError(Exception):
    """The artifact's origin is not trusted or could not be verified. The message is for the user."""


class GitHubApi(ABC):
    @abstractmethod
    def get(self, endpoint: str) -> dict[str, Any] | None:
        """Return the JSON object of a GET request, or None if the API answers 404."""


class GitHubCliApi(GitHubApi):
    def get(self, endpoint: str) -> dict[str, Any] | None:
        result = subprocess.run(
            ["gh", "api", endpoint], capture_output=True, text=True, check=False
        )
        if result.returncode == 0:
            return json.loads(result.stdout)
        if "HTTP 404" in result.stderr:
            return None
        raise ArtifactOriginError(
            f"'gh api {endpoint}' failed: {result.stderr.strip()}"
        )


def verify_artifact_origin(api: GitHubApi, repository: str, run_id: str) -> str:
    """Return the protected branch the run built from, or raise ArtifactOriginError."""
    if not REPOSITORY_PATTERN.match(repository):
        raise ArtifactOriginError(f"Invalid repository '{repository}'.")
    if not RUN_ID_PATTERN.match(run_id):
        raise ArtifactOriginError(f"Invalid run ID '{run_id}'.")

    run = api.get(f"repos/{repository}/actions/runs/{run_id}")
    if run is None:
        raise ArtifactOriginError(f"Run {run_id} of '{repository}' doesn't exist.")

    event = run.get("event") or ""
    if event not in ALLOWED_EVENTS:
        raise ArtifactOriginError(
            f"Run {run_id} was started by '{event}'. Only runs started by "
            f"{', '.join(repr(allowed) for allowed in ALLOWED_EVENTS)} may submit packages."
        )

    head_repository = (run.get("head_repository") or {}).get("full_name") or ""
    if head_repository.lower() != repository.lower():
        raise ArtifactOriginError(
            f"Run {run_id} built code of '{head_repository}', not of '{repository}'."
        )

    branch_name = run.get("head_branch") or ""
    if not BRANCH_NAME_PATTERN.match(branch_name):
        raise ArtifactOriginError(
            f"Run {run_id} has the invalid head branch '{branch_name}'. Allowed characters: "
            "A-Z, a-z, 0-9, '.', '_', '/', '-'."
        )

    head_sha = run.get("head_sha") or ""
    if not COMMIT_SHA_PATTERN.match(head_sha):
        raise ArtifactOriginError(
            f"Run {run_id} has the invalid head commit '{head_sha}'."
        )

    branch = api.get(f"repos/{repository}/branches/{branch_name}")
    if branch is None or branch.get("name") != branch_name:
        raise ArtifactOriginError(
            f"'{branch_name}' is not a branch of '{repository}'. Runs on tags can't submit "
            "packages."
        )
    if branch.get("protected") is not True:
        raise ArtifactOriginError(
            f"Branch '{branch_name}' of '{repository}' is not protected."
        )

    branch_sha = (branch.get("commit") or {}).get("sha") or ""
    if not COMMIT_SHA_PATTERN.match(branch_sha):
        raise ArtifactOriginError(
            f"Branch '{branch_name}' has the invalid head commit '{branch_sha}'."
        )

    comparison = api.get(f"repos/{repository}/compare/{branch_sha}...{head_sha}")
    status = (comparison or {}).get("status") or "unknown"
    if status not in ON_BRANCH_STATUSES:
        raise ArtifactOriginError(
            f"Commit {head_sha} of run {run_id} is not on branch '{branch_name}' "
            f"(comparison status '{status}')."
        )
    return branch_name


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify that a submitted artifact was built from a protected branch."
    )
    parser.add_argument(
        "--repository", required=True, help="submitting repository, e.g. owner/name"
    )
    parser.add_argument(
        "--run-id", required=True, help="ID of the run that uploaded the artifact"
    )
    arguments = parser.parse_args()

    try:
        branch_name = verify_artifact_origin(
            GitHubCliApi(), arguments.repository, arguments.run_id
        )
    except ArtifactOriginError as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
    print(
        f"Artifact origin verified: run {arguments.run_id} of '{arguments.repository}' built "
        f"protected branch '{branch_name}'."
    )


if __name__ == "__main__":
    main()
