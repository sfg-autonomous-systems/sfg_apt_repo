# SFG APT Repo

This repository hosts the official APT packages for SFG Autonomous Systems. The packages contained in this repository are generated via GitHub Actions and hosted via GitHub Pages.

## For Users: Adding This Repository to Your System

Follow below steps to install SFG packages on your Ubuntu machine.

### Add the APT Repository

To install software from this repository, you need to add our public GPG key and configure APT to pull from our GitHub Pages site:

```bash
# Install prerequisites.
sudo apt update && sudo apt install -y curl gpg
# Add the GPG signing key.
curl -fsSL "https://sfg-autonomous-systems.github.io/sfg_apt_repo/sfg-apt-repo-public.gpg" | sudo gpg --dearmor -o "/usr/share/keyrings/sfg-apt-repo.gpg"
# Add the APT repository.
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/sfg-apt-repo.gpg] https://sfg-autonomous-systems.github.io/sfg_apt_repo $(. /etc/os-release && echo "$VERSION_CODENAME") main" | sudo tee "/etc/apt/sources.list.d/sfg-apt-repo.list"
# Update package lists.
sudo apt update
```

### Configure `rosdep`

If you are developing ROS packages that depend on custom SFG packages, you need to tell `rosdep` where to find our custom dependency rules. We provide a helper package that automatically configures this for you. Run the following commands to install the index and update your local `rosdep` cache:

```bash
# Install the custom rosdep index.
sudo apt install -y sfg-rosdep-index
# Update rosdep so it fetches our custom rules.
rosdep update
```

Once completed, you can use `rosdep install` in your workspaces as usual, and it will automatically resolve our custom `ros-*` APT packages!

## For Developers: Publishing Packages

> [!important]
> This repository is completely automated. **Do not commit package files manually.**

To publish a package to this repository, your worker repository must build the package, and then call this repository's GitHub Action to securely submit it.

### Prerequisites

Your repository must have access to the following organization-level secrets:

- `SFG_APT_REPO_SUBMITTER_APP_CLIENT_ID`
- `SFG_APT_REPO_SUBMITTER_APP_PRIVATE_KEY`

> [!note]
> Only repositories that actually need to publish packages should have access to these secrets. If your repository needs to publish packages, ask an organization owner to grant it access to the secrets, see [Grant a Repository Access to the Submitter Secrets](#grant-a-repository-access-to-the-submitter-secrets).

### Example GitHub Actions Workflow

Add the following structure to `.github/workflows/build_and_submit_packages.yaml` inside your own repository:

```yaml
name: Build and Submit Package(s)

on:
  push:
    branches: [main]

jobs:
  build:
    runs-on: ubuntu-22.04
    steps:
      - uses: actions/checkout@v4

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
| `distribution`              | yes                                      | Target Ubuntu distribution.                                                                                |
| `path`                      | exactly one of `path` or `artifact_name` | Path to the packages to upload. The action uploads them as an artifact.                                    |
| `artifact_name`             | exactly one of `path` or `artifact_name` | Name of an artifact the current run already uploaded. Skips the upload and submits that artifact directly. |

### Artifact Layout

The `.deb` files must be at the **root** of the artifact, with no subdirectories, for either input. The processing workflow downloads the artifact into `./submitted_packages` and discovers packages with the non-recursive glob `"../submitted_packages/"*.deb`, so anything nested deeper is silently ignored. `upload-artifact` stores files relative to the least common ancestor of the search paths, so `path: dist/*.deb` yields a flat artifact (root = `dist`), whereas `path: dist/` would preserve the directory and break discovery.

## For Admins: Setup Instructions

This repository relies on a two-app architecture. This ensures worker repositories can request a package upload, but only the central repository has the cryptographic authority to download, verify, and commit the packages.

### Set Up the Submitter App `sfg-apt-repo-submitter`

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

1. Navigate to the organization's **Settings** > **Secrets and variables** > **Actions**.
2. Open the edit page of `SFG_APT_REPO_SUBMITTER_APP_CLIENT_ID`.
3. Under **Repository access**, add the repository to (or remove it from) the **Selected repositories**.
4. Click **Save changes**. You don't need to enter a new value.
5. Repeat this for `SFG_APT_REPO_SUBMITTER_APP_PRIVATE_KEY`.

### Set Up the Uploader App `sfg-apt-repo-uploader`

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

### Allow the Uploader App to Commit to Protected Branches

As outlined in our [access and security policy](https://github.com/sfg-autonomous-systems/sfg_admin/blob/main/docs/access_and_security_policy.md), certain branches cannot be pushed to directly. To allow the uploader app to push new packages, you must explicitly allow it to bypass this protection. Repeat the following steps for the rulesets **PR Requirement for Core Branches** and **PR Approval Requirement for Core Branches**:

1. Navigate to this organization's **Settings** > **Repository** > **Rulesets** and click on the ruleset.
2. Under **Bypass list** click **Add bypass** and select the `sfg-apt-repo-uploader` app.
3. Select **Save changes** to persist the bypass.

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
