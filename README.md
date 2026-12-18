# SFG APT Repo

This repository hosts the official APT packages for SFG Autonomous Systems. The packages contained in this repository are generated via GitHub Actions and hosted via GitHub Pages.

## For Users: Adding This Repository to Your System

### Add the APT Repository

The `sfg-apt-source` package configures the repository for you. It installs our GPG signing key and the APT source for your Ubuntu release. Download and install it, then update your package lists:

```bash
curl -fsSLo "/tmp/sfg-apt-source.deb" "https://sfg-autonomous-systems.github.io/sfg_apt_repo/sfg-apt-source_$(. /etc/os-release && echo "$UBUNTU_CODENAME").deb"
sudo apt install -y "/tmp/sfg-apt-source.deb" && sudo apt update
```

The public signing key is also published at [sfg-apt-repo-public.asc](https://sfg-autonomous-systems.github.io/sfg_apt_repo/sfg-apt-repo-public.asc).

### Configure rosdep

If your ROS packages depend on SFG packages, install `sfg-rosdep-index`, which adds our rosdep rules, and update the rosdep cache:

```bash
# Install the custom rosdep index.
sudo apt install -y sfg-rosdep-index
# Update rosdep so it fetches our custom rules.
rosdep update
```

Once completed, you can use `rosdep install` in your workspaces as usual, and it will automatically resolve our custom `ros-*` APT packages!

## For Developers: Publishing Packages

> [!important]
> This repository is completely automated. **Do not modify releases or their assets manually.**

Your repository builds the packages and submits them with this repository's GitHub Action.

### Prerequisites

Packages must be submitted from a push, a merge or a manual run on a protected branch of your repository. The branch must be the default branch or listed in [branches.txt](branches.txt), see [Allow Another Submitting Branch](#allow-another-submitting-branch). Runs on tags, pull requests and other events are rejected.

The submit action attests every package, and the processing workflow checks the attestations. The submitting job therefore needs `id-token: write` and `attestations: write`, see the example below. Your repository must be public, because attestations of private repositories need GitHub Enterprise Cloud and the uploader app can't read their artifacts.

Your repository must have access to the following organization-level secrets:

- `SFG_APT_REPO_SUBMITTER_APP_CLIENT_ID`
- `SFG_APT_REPO_SUBMITTER_APP_PRIVATE_KEY`

> [!note]
> Only repositories that publish packages get these secrets. Ask an organization owner for access, see [Grant a Repository Access to the Submitter Secrets](#grant-a-repository-access-to-the-submitter-secrets).

### Example GitHub Actions Workflow

Add the following structure to `.github/workflows/build_and_submit_packages.yaml` inside your own repository:

```yaml
name: Build and Submit Package(s)

on:
  push:
    branches: [main]

jobs:
  build:
    runs-on: ubuntu-24.04
    permissions:
      contents: read
      id-token: write # Sign the attestations of the packages.
      attestations: write # Store the attestations in this repository.
    steps:
      - uses: actions/checkout@v7

      # 1. Build your package(s)...
      # run: ...

      # 2. Submit the built package(s) to the SFG APT repository.
      - name: Submit Package(s)
        uses: sfg-autonomous-systems/sfg_apt_repo/.github/actions/submit_packages@main
        with:
          submitter_app_client_id: ${{ secrets.SFG_APT_REPO_SUBMITTER_APP_CLIENT_ID }}
          submitter_app_private_key: ${{ secrets.SFG_APT_REPO_SUBMITTER_APP_PRIVATE_KEY }}
          distribution: jammy
          path: ./*.deb
```

### Action Inputs

| Input                       | Required                                 | Description                                                                                                |
| --------------------------- | ---------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `submitter_app_client_id`   | yes                                      | Client ID of the submitter GitHub App.                                                                     |
| `submitter_app_private_key` | yes                                      | Private key of the submitter GitHub App.                                                                   |
| `distribution`              | yes                                      | Target Ubuntu distribution, or `shared` to store packages once for every distribution.                     |
| `path`                      | exactly one of `path` or `artifact_name` | Path to the packages to upload. The action uploads them as an artifact.                                    |
| `artifact_name`             | exactly one of `path` or `artifact_name` | Name of an artifact the current run already uploaded. Skips the upload and submits that artifact directly. |

### Artifact Layout

The `.deb` files must be at the **root** of the artifact, for either input. The processing workflow only looks for `*.deb` at the root and silently ignores anything in subdirectories. `upload-artifact` stores files relative to the common parent of the paths, so `path: dist/*.deb` gives a flat artifact, but `path: dist/` keeps the directory and the packages aren't found.

## For Admins: Setup and Maintenance

Two apps keep the roles apart. Submitting repositories can only request an upload, and only this repository can download, verify and store the packages.

### Set Up the App `sfg-apt-repo-submitter`

1. Navigate to the organization's **Settings** > **Developer settings** > **GitHub Apps**.
2. Click **New GitHub App** and configure the following properties:
    | Setting                                     | Value                                                    |
    | ------------------------------------------- | -------------------------------------------------------- |
    | **GitHub App name**                         | `sfg-apt-repo-submitter`                                 |
    | **Homepage URL**                            | `https://github.com/sfg-autonomous-systems/sfg_apt_repo` |
    | **Webhook > Active**                        | Unchecked                                                |
    | **Permissions > Repository permissions**    | Set **Actions** to **Read and write**.                   |
    | **Where can this GitHub App be installed?** | `Only on this account`                                   |
3. Click **Create GitHub App**.
4. Save the **Client ID**.
5. Go to **Credentials** > **Key pairs** and generate a new key (`.pem` file).
6. In the left sidebar, click **Install App** and install it **only** on this repository.
7. Navigate to the organization's **Settings** > **Secrets and variables** > **Actions** and add the following organization secrets:
    | Name                                     | Value                                                        | Repository access                                               |
    | ---------------------------------------- | ------------------------------------------------------------ | --------------------------------------------------------------- |
    | `SFG_APT_REPO_SUBMITTER_APP_CLIENT_ID`   | Paste the Client ID copied previously.                       | Selected repositories > only repositories that publish packages |
    | `SFG_APT_REPO_SUBMITTER_APP_PRIVATE_KEY` | Paste the **entire** contents of the downloaded `.pem` file. | Selected repositories > only repositories that publish packages |
8. Delete the downloaded `.pem` file.

### Grant a Repository Access to the Submitter Secrets

Do this when a repository starts publishing packages, and undo it when it stops.

1. Check the repository's rulesets, because the processing workflow only checks that the submitting branch is protected, not by which rules:
    - The branch it submits from, usually `main`, requires a pull request with at least one approval. "Restrict deletions" alone also counts as protected.
    - The bypass list is short, because people on it can push without review.
    - The organization ruleset "Restrict Protected Branch Creation" applies to the repository. Otherwise anyone with write access can create a branch listed in [branches.txt](branches.txt) and submit from it.
2. Navigate to the organization's **Settings** > **Secrets and variables** > **Actions**.
3. Open the edit page of `SFG_APT_REPO_SUBMITTER_APP_CLIENT_ID`.
4. Under **Repository access**, add the repository to (or remove it from) the **Selected repositories**.
5. Click **Save changes**. You don't need to enter a new value.
6. Repeat this for `SFG_APT_REPO_SUBMITTER_APP_PRIVATE_KEY`.

### Allow Another Submitting Branch

Besides their default branch, repositories can only submit from the branches listed in [branches.txt](branches.txt). Rulesets also protect branches that don't exist yet, so unless creating them is restricted, anyone with write access can create one at an unreviewed commit. Only list names that nobody with write access can create.

1. Add the name to the rule "Restrict creations" of the organization ruleset "Restrict Protected Branch Creation", whose bypass list is empty.
2. Check that the organization ruleset "PR Requirement for Core Branches" covers the name too, so changes on the branch need a review.
3. Add the name to `branches.txt` in a pull request.

To create a listed branch in a repository, switch off the rule "Restrict creations" briefly, create the branch, and switch the rule on again.

### Add a ROS Distribution

Do these steps in order. The process submitted package(s) workflow rejects `ros-<distro>-*` packages until the ROS distribution is in the rosdep source list of step 2. Without that check, a single such package would make every publish fail.

1. If the ROS distribution needs a new Ubuntu release, e.g. `lyrical` on Ubuntu 26.04, add the Ubuntu release first, see [Package Storage](#package-storage).
2. In one pull request:
    - Add `rosdep/<distro>.yaml` with the custom rosdep rules. It may contain only a comment.
    - Add `yaml https://sfg-autonomous-systems.github.io/sfg_apt_repo/rosdep/<distro>.yaml <distro>` to [10-sfg-rosdep-index.list](src/sfg-rosdep-index/etc/ros/rosdep/sources.list.d/10-sfg-rosdep-index.list), and bump the `Version` of `sfg-rosdep-index`.
3. Allow the branch `<distro>` in the submitting repositories, see [Allow Another Submitting Branch](#allow-another-submitting-branch), and create it there.
4. Submit `ros-<distro>-sfg-utils` soon. After every deployment, the publish package(s) workflow installs it for every ROS distribution in the rosdep source list, and the check fails until it exists.

### Set Up the App `sfg-apt-repo-uploader`

1. Navigate to the organization's **Settings** > **Developer settings** > **GitHub Apps**.
2. Click **New GitHub App** and configure the following properties:
    | Setting                                     | Value                                                                        |
    | ------------------------------------------- | ---------------------------------------------------------------------------- |
    | **GitHub App name**                         | `sfg-apt-repo-uploader`                                                      |
    | **Homepage URL**                            | `https://github.com/sfg-autonomous-systems/sfg_apt_repo`                     |
    | **Webhook > Active**                        | Unchecked                                                                    |
    | **Permissions > Repository permissions**    | Set **Contents** to **Read and write**.<br>Set **Actions** to **Read-only**. |
    | **Where can this GitHub App be installed?** | `Only on this account`                                                       |
3. Click **Create GitHub App**.
4. Save the **Client ID**.
5. Go to **Credentials** > **Key pairs** and generate a new key (`.pem` file).
6. In the left sidebar, click **Install App** and install it **only** on this repository.
7. Navigate to this repository's **Settings** > **Environments**, click **New environment**, name it `apt-repo-uploader`, and click **Configure environment**.
8. Under **Deployment branches and tags** select **Selected branches and tags**, click **Add deployment branch or tag rule**, and add the branch `main`.
9. Under **Environment secrets**, click **Add environment secret** and add the following secrets:
    | Name                                    | Value                                                        |
    | --------------------------------------- | ------------------------------------------------------------ |
    | `SFG_APT_REPO_UPLOADER_APP_CLIENT_ID`   | Paste the Client ID copied previously.                       |
    | `SFG_APT_REPO_UPLOADER_APP_PRIVATE_KEY` | Paste the **entire** contents of the downloaded `.pem` file. |
10. Delete the downloaded `.pem` file.

### Configure GPG Repository Signing

> [!important]
> Once the GPG key is generated and the secret is created, delete the private key from your local machine. If the key is ever lost or compromised, do not attempt to recover it; generate a new key and update the secret instead.

Aptly requires a passphrase-less GPG key to sign the repository automatically during the GitHub Actions deployment.

1. Run the following on a secure local machine to generate a GPG key:
    ```bash
    cat >"key-config" <<EOF
        %echo Generating a standard key
        Key-Type: default
        Subkey-Type: default
        Name-Real: SFG APT Repo
        Name-Email: projekt-sfg-autonomous-systems@hs-esslingen.de
        Expire-Date: 0
        %no-protection
        %commit
        %echo done
    EOF

    gpg --batch --generate-key "key-config"
    rm "key-config"
    ```
2. Run `gpg --list-secret-keys --keyid-format=long` and note down the 16-character key ID.
3. Run `gpg --armor --export-secret-keys <YOUR_KEY_ID>` and copy the GPG private key.
4. Navigate to this repository's **Settings** > **Secrets and variables** > **Actions** and add the following secrets:
    | Name              | Value                    |
    | ----------------- | ------------------------ |
    | `GPG_KEY_ID`      | The 16-character key ID. |
    | `GPG_PRIVATE_KEY` | The GPG private key.     |
5. Add the public key to the keyring shipped by `sfg-apt-source`, then bump the `Version` in [src/sfg-apt-source/DEBIAN/control](src/sfg-apt-source/DEBIAN/control):
    ```bash
    gpg --export <YOUR_KEY_ID> >"src/sfg-apt-source/usr/share/keyrings/sfg-apt-repo.gpg"
    ```
   The publish workflow fails if the signing key from `GPG_KEY_ID` isn't in the keyring of the newest `sfg-apt-source` package of every distribution.

> [!note]
> **Rotating the signing key**, e.g. if it was compromised. Clients only trust the keys in the keyring shipped by `sfg-apt-source`, so a new key must reach them before it signs the repository. The publish workflow fails if the signing key isn't in the keyring of the newest published `sfg-apt-source` package.
>
> 1. Generate a new key as described in steps 1 and 2 above.
> 2. Ship the old and the new public key. The old public key is taken from the committed keyring:
>     ```bash
>     gpg --import "src/sfg-apt-source/usr/share/keyrings/sfg-apt-repo.gpg"
>     gpg --export <OLD_KEY_ID> <NEW_KEY_ID> >"src/sfg-apt-source/usr/share/keyrings/sfg-apt-repo.gpg"
>     ```
> 3. Bump the `Version` in [src/sfg-apt-source/DEBIAN/control](src/sfg-apt-source/DEBIAN/control) and merge. Clients receive the new keyring with `apt upgrade`.
> 4. Give users time to upgrade, then replace the `GPG_KEY_ID` and `GPG_PRIVATE_KEY` secrets (steps 3 and 4 above) and run the [publish package(s) workflow](.github/workflows/publish_packages.yaml).
> 5. Later, remove the old key from the keyring in another version bump.

### Workflow Overview

On the default branch, packages reach the live site in two steps. Two workflows upload them to the releases, then one workflow rebuilds the whole site from the releases. For other branches and pull requests, see [When the Workflows Run](#when-the-workflows-run).

```mermaid
---
config:
  layout: elk
  elk:
    cycleBreakingStrategy: MODEL_ORDER
---
flowchart LR
    classDef component fill:transparent,stroke:#6e7681,stroke-width:2px;
    classDef external fill:transparent,stroke:#adb1b2,stroke-width:2px,stroke-dasharray: 5 5;
    classDef workflow fill:transparent,stroke:#ffd00b,stroke-width:2px;

    Developer(["<b>Developer's Pipeline</b><br/>submits packages"]):::external
    Push(["<b>Push to main</b><br/>changes #quot;src/#quot; or #quot;distributions.txt#quot;"]):::external
    Process[["<b>Process Submitted Package(s)</b><br/>checks and uploads the packages"]]:::workflow
    Build[["<b>Build Internal Packages</b><br/>uploads missing internal packages and<br/>creates releases of new distributions"]]:::workflow
    Releases[("<b>GitHub Releases</b><br/>shared, jammy, noble, ...")]:::component
    Publish[["<b>Publish Package(s)</b><br/>rebuilds and signs the APT repository"]]:::workflow
    Site(["<b>Live Site</b><br/>GitHub Pages"]):::component

    Developer --> Process
    Push --> Build
    Process -->|uploads| Releases
    Build -->|uploads| Releases
    Process -.->|starts on success| Publish
    Build -.->|starts on success| Publish
    Publish -->|downloads| Releases
    Publish --> Site

    linkStyle default stroke:#adb1b2,stroke-width:2px;
    linkStyle 4,5 stroke:#adb1b2,stroke-width:2px,stroke-dasharray: 5 5;
```

*Yellow: GitHub Actions workflow*

On the default branch, all three workflows check that the `shared` release and the release of every distribution in [distributions.txt](distributions.txt) exist:

```mermaid
---
config:
  layout: elk
---
flowchart LR
    classDef component fill:transparent,stroke:#6e7681,stroke-width:2px;
    classDef workflow fill:transparent,stroke:#ffd00b,stroke-width:2px;

    Check{"Does every<br/>release exist?"}:::component
    Reason{"Why is it missing?"}:::component
    Create[["<b>Build Internal Packages</b><br/>creates the release"]]:::workflow
    Continue(["<b>Continue</b>"]):::component
    Fail(["<b>Fail</b><br/>the live site stays unchanged"]):::component

    Check -->|yes| Continue
    Check -->|no| Reason
    Reason -->|"distribution was just added<br/>to distributions.txt"| Create
    Reason -->|release was deleted| Fail
    Create --> Continue

    linkStyle default stroke:#adb1b2,stroke-width:2px;
```

See [Package Storage](#package-storage) for the details and [Restore a Deleted Release](#restore-a-deleted-release) if a release was deleted.

#### When the Workflows Run

Only the default branch changes the production releases and the live site.

| Event                                                 | What runs                                                                                                                                                                                                                        |
| ----------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Push to another branch                                | Do nothing.                                                                                                                                                                                                                      |
| Pull request                                          | The run tests workflow, if `scripts/`, `tests/` or `distributions.txt` changed. The build internal packages workflow, if `src/`, its scripts or `distributions.txt` changed. It builds the missing versions and uploads nothing. |
| Push to the default branch, e.g. a merge              | The same, but the build internal packages workflow uploads to the production releases and creates the releases of new distributions. The publish package(s) workflow follows and deploys.                                        |
| Submission with `@main`                               | The process submitted package(s) workflow uploads to the production releases. The publish package(s) workflow follows and deploys.                                                                                               |
| Submission with `@<branch>`                           | The process submitted package(s) workflow uploads to the `test-` releases.                                                                                                                                                       |
| Build internal packages by hand on the default branch | Uploads the missing versions to the production releases, but creates no releases and doesn't warn. The publish package(s) workflow follows and deploys.                                                                          |
| Build internal packages by hand on another branch     | Uploads the missing versions to the `test-` releases.                                                                                                                                                                            |
| Publish package(s) by hand on the default branch      | Rebuilds and deploys the live site.                                                                                                                                                                                              |
| Publish package(s) by hand on another branch          | Rebuilds from the `test-` releases without deploying.                                                                                                                                                                            |

The [run tests workflow](.github/workflows/run_tests.yaml) can't be started by hand. The [process submitted package(s) workflow](.github/workflows/process_submitted_packages.yaml) can, but it is meant to be started by the [submit packages action](.github/actions/submit_packages/action.yaml), and it also builds missing internal packages.

Pushes to other branches do nothing, because all branches share the `test-` releases and automatic uploads would mix their packages. To check a change early, open a draft pull request.

### Package Storage

Debian packages are stored as assets of these GitHub releases:

| Release               | Contents                                                         | Published into         |
| --------------------- | ---------------------------------------------------------------- | ---------------------- |
| `shared`              | Packages that are installable on every distribution, stored once | every distribution     |
| `jammy`, `noble`, ... | Packages built for one Ubuntu distribution                       | that distribution only |

The distributions are listed in [distributions.txt](distributions.txt). Packages can only be submitted for these distributions or for `shared`. The [publish package(s) workflow](.github/workflows/publish_packages.yaml) downloads the releases of these distributions and of `shared`, and rebuilds the APT repository on GitHub Pages from them.

- **Add a distribution:** Add it to `distributions.txt` and merge. The [build internal packages workflow](.github/workflows/build_internal_packages.yaml) then creates its release with the internal packages, and it also gets every package of the `shared` release.
- **Remove a distribution:** Remove it from `distributions.txt` and merge. The next publish drops it. Its release is kept but no longer published. Delete it by hand once it is no longer needed.
- **Remove a package:** Delete its asset from the release by hand and run the publish package(s) workflow. Internal packages are built again if their current version is missing.

The `shared` release and the release of every listed distribution must exist. If one is missing, submitting, building on the default branch and publishing fail, and the live site stays unchanged. A deleted release is never recreated automatically, because the next publish would then silently drop its packages. Deleting a single asset is not detected, as this is how packages are removed on purpose.

Every upload is checked before anything is uploaded, see [scripts/package_storage.py](scripts/package_storage.py):

- A package version can only be uploaded once. Submitting identical content again, e.g. by re-running the processing workflow, is skipped. A rebuilt package is never identical, so different content under an existing version fails, increment the Debian package version instead.
- A package must be stored either in `shared` or in distribution releases, never both.
- Only assets uploaded by the `sfg-apt-repo-uploader` app are trusted. An asset uploaded by anyone else, e.g. by hand, blocks uploads of the same package and makes the publish package(s) workflow fail until it is deleted.
- GitHub replaces `~` and `:` in asset names with `.`. Each asset's label therefore holds the exact filename `<Package>_<Version>_<Architecture>.deb`. Two versions that only differ in these characters, e.g. `1.0.0~jammy1` and `1.0.0.jammy1`, can't both be stored.

> [!note]
> Workflow runs on branches other than the default branch use separate releases with the `test-` prefix, e.g. `test-jammy`, and never touch the production releases. Missing test releases are created automatically.

#### Protect the Package Releases

The releases are the only copy of the packages. Deleting a release deletes every package in it, and unlike git there is no history to recover from.

GitHub has no per-release permissions. Everyone with write access to this repository can upload and delete releases and their assets. Tag rulesets don't help, because they only protect the tag, not the release attached to it. The scripts therefore only publish assets uploaded by the uploader app. Keep write access to this repository limited to the people who maintain it. Developers submit packages through the action and only need read access.

Keep **Settings** > **General** > **Releases** > **Enable release immutability** disabled. The releases are updated with new assets over time.

#### Restore a Deleted Release

1. Create an empty, published release by hand with the same tag, e.g. `jammy`. Don't upload packages to it, because assets that were not uploaded by the app are rejected.
2. Run the [build internal packages workflow](.github/workflows/build_internal_packages.yaml) by hand on the default branch to add the internal packages. The publish that follows replaces the live site, so packages that are not resubmitted yet are missing from it until step 3 is done.
3. Submit the other packages again through their pipelines.

#### Test the Workflows on a Branch

Workflows on other branches use the `test-` releases and upload with the workflow's own token, because the uploader app's secrets are only available on the default branch.

1. Delete existing `test-` releases and their tags to start from scratch.
2. Run the build internal packages workflow by hand on the test branch. It creates the test releases.
3. Optionally, submit packages from another repository. Replace `@main` with `@<test branch>` where its pipeline uses the [submit packages action](.github/actions/submit_packages/action.yaml). The submitting branch doesn't have to be protected, but the repository must be public, because the workflow's own token can't read artifacts of private ones.
4. Run the publish package(s) workflow by hand on the test branch. It only starts automatically for the default branch.
5. Delete the `test-` releases and their tags.

### Internal Packages

Internal packages such as `sfg-apt-source` and `sfg-rosdep-index` are defined in `src/<package>` as raw `dpkg-deb` trees. The [build internal packages workflow](.github/workflows/build_internal_packages.yaml) uploads every version that isn't stored yet, so to release a change, bump `Version` in `DEBIAN/control`. To rebuild missing packages by hand, run that workflow manually. Submitted packages can't have the name of an internal package. The [process submitted package(s) workflow](.github/workflows/process_submitted_packages.yaml) rejects them, because `sfg-apt-source` sets up the sources and the keyring of every client. It also rejects ROS packages `ros-<distro>-*` of ROS distributions that aren't in the rosdep source list of `sfg-rosdep-index`, see [Add a ROS Distribution](#add-a-ros-distribution).

In pull requests and pushes to the default branch, the workflow warns if `src/<package>` changed but its version already exists, see [When the Workflows Run](#when-the-workflows-run). The run stays green, so check the log. Manual runs don't warn. To test a change on another branch, bump the version or delete the old package from the `test-` release, otherwise the old package is kept.

Files can contain the placeholder `@DISTRIBUTION@`, which is replaced with the Ubuntu codename, e.g. `jammy`. A package that uses it is built once per distribution with the version suffix `~<distribution>`, e.g. `sfg-apt-source_1.0.0~jammy_all.deb`, and stored in that distribution's release. A package without it is stored once in the `shared` release. A new distribution gets its packages when it is added to [distributions.txt](distributions.txt), see [Package Storage](#package-storage). The [publish package(s) workflow](.github/workflows/publish_packages.yaml) also serves the latest `sfg-apt-source` package of each distribution at the stable URL `sfg-apt-source_<distribution>.deb`.
