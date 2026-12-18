#!/usr/bin/env python3
"""Verify that submitted packages were built by a run on a protected branch.

Only packages built from the code of a protected branch may reach the production releases. Whether
the branch also requires reviews isn't checked: GitHub reports a branch as protected for any rule,
e.g. only "Restrict deletions". Admins check this before granting a repository access to the
submitter secrets, see the README.

The submit action attests every package: GitHub signs a certificate for the package's SHA-256 with
the facts of the run, taken from the run's OIDC token, so the submitting workflow can't change
them. "gh attestation verify" checks the signature and that a workflow of the submitting repository's
owner signed it. That can also be a reusable workflow in another repository of the organization: the
certificate still describes the calling run. Each package must then have an attestation whose
certificate says that:

    - it was signed by the submitted run (any attempt),
    - the run built the code of the submitting repository itself, not of a fork,
    - the run was started by "push" or "workflow_dispatch", so it ran the code of its ref, unlike
      e.g. "pull_request", which runs a merge commit,
    - the run's ref is a branch ("refs/heads/..."), and that branch is protected.

The branch must also be the repository's default branch or listed in "branches.txt".
Rulesets also protect names that don't exist yet, e.g. "lyrical" or "release/*", and unless they
restrict creations, anyone with write access can create such a branch at an unreviewed commit. The
default branch already exists and can't be deleted, and the listed names are restricted by the
organization's rulesets.

The full ref matters: a run on a tag "main" reports "main" as its head branch in the API, and the
tag can point at any commit, e.g. one inside a merged pull request that was never reviewed on its
own. A run on a branch always runs the commit that a push or a merge made the branch's head, or
for a manual run the head at that time. The branch name is validated before it is used in a URL:
the API reads "main#x" as "main", because "#" starts the URL fragment.

Usage:
    verify_artifact_origin.py --repository <owner/name> --run-id <run ID>
        --branches <file> <package.deb>...

The GitHub CLI reads its token from GH_TOKEN.
"""

import argparse
import json
import re
import subprocess
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

ALLOWED_EVENTS = ("push", "workflow_dispatch")
BRANCH_REF_PREFIX = "refs/heads/"
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
RUN_ID_PATTERN = re.compile(r"^[0-9]+$")
# Stricter than git: no characters with a meaning in URLs, such as "#", "%" or "?".
BRANCH_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._/-]+$")


class ArtifactOriginError(Exception):
    """The artifact's origin is not trusted or could not be verified. The message is for the user."""


class GitHubApi(ABC):
    @abstractmethod
    def get(self, endpoint: str) -> dict[str, Any] | None:
        """Return the JSON object of a GET request, or None if the API answers 404."""

    @abstractmethod
    def verify_attestations(
        self, package: Path, repository: str
    ) -> list[dict[str, Any]]:
        """Return the certificates of the package's attestations of the repository.

        Only attestations signed by a workflow of the repository's owner are returned, which may be
        a reusable workflow in another repository.

        Raises ArtifactOriginError if the package has no attestation with a valid signature.
        """


class GitHubCliApi(GitHubApi):
    def get(self, endpoint: str) -> dict[str, Any] | None:
        result = subprocess.run(
            ["gh", "api", endpoint], capture_output=True, text=True, check=False
        )
        if result.returncode == 0:
            answer = json.loads(result.stdout)
            if not isinstance(answer, dict):
                raise ArtifactOriginError(
                    f"'gh api {endpoint}' didn't return a JSON object."
                )
            return answer
        if "HTTP 404" in result.stderr:
            return None
        raise ArtifactOriginError(
            f"'gh api {endpoint}' failed: {result.stderr.strip()}"
        )

    def verify_attestations(
        self, package: Path, repository: str
    ) -> list[dict[str, Any]]:
        result = subprocess.run(
            [
                "gh",
                "attestation",
                "verify",
                str(package),
                # "--repo" would require the signing workflow to be in the repository itself.
                "--owner",
                repository.split("/")[0],
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise ArtifactOriginError(
                f"'{package.name}' has no valid attestation of '{repository}': "
                f"{result.stderr.strip()}"
            )
        try:
            certificates = [
                entry["verificationResult"]["signature"]["certificate"]
                for entry in json.loads(result.stdout)
            ]
        except (TypeError, KeyError):
            certificates = None
        if not certificates or not all(isinstance(c, dict) for c in certificates):
            raise ArtifactOriginError(
                f"'gh attestation verify' returned unexpected JSON for '{package.name}'."
            )
        return certificates


def get_branch_name(
    certificate: dict[str, Any], package: Path, repository: str, run_id: str
) -> str:
    """Return the branch of an attestation of the submitted run, or raise ArtifactOriginError."""
    source = certificate.get("sourceRepositoryURI") or ""
    if source.lower() != f"https://github.com/{repository}".lower():
        raise ArtifactOriginError(
            f"'{package.name}' was built from '{source}', not from '{repository}'."
        )

    event = certificate.get("buildTrigger") or ""
    if event not in ALLOWED_EVENTS:
        raise ArtifactOriginError(
            f"'{package.name}' was built by run {run_id}, started by '{event}'. Only runs "
            f"started by {', '.join(repr(allowed) for allowed in ALLOWED_EVENTS)} may submit "
            "packages."
        )

    ref = certificate.get("sourceRepositoryRef") or ""
    if not ref.startswith(BRANCH_REF_PREFIX):
        raise ArtifactOriginError(
            f"'{package.name}' was built by run {run_id} on '{ref}', which is not a branch. "
            "Runs on tags can't submit packages."
        )
    branch_name = ref.removeprefix(BRANCH_REF_PREFIX)
    if not BRANCH_NAME_PATTERN.match(branch_name):
        raise ArtifactOriginError(
            f"'{package.name}' was built on the invalid branch '{branch_name}'. Allowed "
            "characters: A-Z, a-z, 0-9, '.', '_', '/', '-'."
        )
    return branch_name


def parse_submitting_branches(content: str) -> frozenset[str]:
    """Return the branch names in the content of a branches file.

    One name per line; empty lines and lines starting with "#" are ignored.
    """
    names = set()
    for line in content.splitlines():
        name = line.strip()
        if not name or name.startswith("#"):
            continue
        if not BRANCH_NAME_PATTERN.match(name):
            raise ArtifactOriginError(
                f"Invalid branch name '{name}' in the branches file."
            )
        names.add(name)
    return frozenset(names)


def verify_artifact_origin(
    api: GitHubApi,
    repository: str,
    run_id: str,
    packages: list[Path],
    submitting_branches: frozenset[str],
) -> str:
    """Return the protected branch the packages were built on, or raise ArtifactOriginError.

    The branch must be the repository's default branch or one of submitting_branches.
    """
    if not REPOSITORY_PATTERN.match(repository):
        raise ArtifactOriginError(f"Invalid repository '{repository}'.")
    if not RUN_ID_PATTERN.match(run_id):
        raise ArtifactOriginError(f"Invalid run ID '{run_id}'.")
    if not packages:
        raise ArtifactOriginError("The artifact has no packages.")

    # Every attempt of a run signs its own attestation, see "/attempts/<n>".
    run_pattern = re.compile(
        rf"^https://github\.com/{re.escape(repository)}/actions/runs/{run_id}/attempts/[0-9]+$",
        re.IGNORECASE,
    )
    branch_names = set()
    for package in packages:
        certificates = [
            certificate
            for certificate in api.verify_attestations(package, repository)
            if run_pattern.match(certificate.get("runInvocationURI") or "")
        ]
        if not certificates:
            raise ArtifactOriginError(
                f"'{package.name}' has no attestation of run {run_id}. Submit packages with "
                "the submit action of this repository."
            )
        branch_names.update(
            get_branch_name(certificate, package, repository, run_id)
            for certificate in certificates
        )

    # All attestations come from one run, so they have one ref.
    if len(branch_names) != 1:
        raise ArtifactOriginError(
            f"The attestations of run {run_id} name several branches: "
            f"{', '.join(sorted(branch_names))}."
        )
    branch_name = branch_names.pop()

    if branch_name not in submitting_branches:
        repository_info = api.get(f"repos/{repository}")
        if repository_info is None:
            raise ArtifactOriginError(f"Repository '{repository}' doesn't exist.")
        if branch_name != repository_info.get("default_branch"):
            raise ArtifactOriginError(
                f"Branch '{branch_name}' of '{repository}' is neither the default branch nor "
                "listed in 'branches.txt'. Submit from the default branch, or list "
                "the branch there and restrict its creation, see the README."
            )

    branch = api.get(f"repos/{repository}/branches/{branch_name}")
    if branch is None or branch.get("name") != branch_name:
        raise ArtifactOriginError(f"'{branch_name}' is not a branch of '{repository}'.")
    if branch.get("protected") is not True:
        raise ArtifactOriginError(
            f"Branch '{branch_name}' of '{repository}' is not protected."
        )
    return branch_name


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify that submitted packages were built by a run on a protected branch."
    )
    parser.add_argument(
        "--repository", required=True, help="submitting repository, e.g. owner/name"
    )
    parser.add_argument(
        "--run-id", required=True, help="ID of the run that uploaded the artifact"
    )
    parser.add_argument(
        "--branches",
        required=True,
        type=Path,
        help="file listing the branches besides the default branch that may submit, e.g. "
        "branches.txt",
    )
    parser.add_argument("packages", nargs="*", type=Path, help="submitted packages")
    arguments = parser.parse_args()

    try:
        branch_name = verify_artifact_origin(
            GitHubCliApi(),
            arguments.repository,
            arguments.run_id,
            arguments.packages,
            parse_submitting_branches(arguments.branches.read_text()),
        )
    except ArtifactOriginError as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
    print(
        f"Artifact origin verified: run {arguments.run_id} of '{arguments.repository}' built "
        f"{len(arguments.packages)} package(s) on protected branch '{branch_name}'."
    )


if __name__ == "__main__":
    main()
