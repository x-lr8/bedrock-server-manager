<div style="text-align: center;">
    <img src="https://raw.githubusercontent.com/DMedina559/bsm-frontend/main/frontend/public/image/icon/web-app-manifest-512x512.png" alt="ICON" width="200" height="200">
</div>

# Bedrock Server Manager

Bedrock Server Manager is a comprehensive python server designed for installing, managing, and maintaining Minecraft Bedrock Dedicated Servers with ease, compatible with Linux/Windows.

<p align="center">
  <a href="https://github.com/DMedina559/bedrock-server-manager/releases">
    <img alt="Stable" src="https://img.shields.io/github/v/release/DMedina559/bedrock-server-manager?label=Stable&color=blue">
  </a>
  <a href="https://github.com/DMedina559/bedrock-server-manager/releases">
    <img alt="Pre-Release" src="https://img.shields.io/github/v/release/DMedina559/bedrock-server-manager?include_prereleases&label=Pre-Release&color=red">
  </a>
  <a href="https://github.com/DMedina559/bsm-stats">
    <img alt="Downloads" src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/DMedina559/bsm-stats/main/downloads.json">
  </a>
  <a href="https://github.com/DMedina559/bedrock-server-manager/actions">
    <img alt="Tests (dev)" src="https://img.shields.io/github/actions/workflow/status/DMedina559/bedrock-server-manager/build-test.yml?label=Tests%20%28dev%29&branch=dev&event=push">
  </a>
</p>

See the [documentation](https://bedrock-server-manager.readthedocs.io/en/latest/) for more information.

Quick links:

- [Changelog](https://bedrock-server-manager.readthedocs.io/en/latest/changelog.html)
- [Installation](https://bedrock-server-manager.readthedocs.io/en/latest/extras/installation.html)
- [Docker Installation](https://bedrock-server-manager.readthedocs.io/en/latest/extras/docker.html)
- [CLI Commands](https://bedrock-server-manager.readthedocs.io/en/latest/cli/commands.html)
- [Web Interface](https://bedrock-server-manager.readthedocs.io/en/latest/web/general.html)
- [Plugins](https://bedrock-server-manager.readthedocs.io/en/latest/plugins/introduction.html)

## Fork enhancement: Show All Fields

On **Selected Server → Properties**, choose **Show All Fields** to reveal the
known Bedrock settings and commented-out assignments from that server's
`server.properties`. Use **Configure** on an unset property, edit its value,
then use **Save Changes**. Merely showing the fields never adds them to the
file. **Show Configured Only** hides unset fields without discarding edits.
For an unknown option not present in the file or catalog, use the existing
**Add Custom Property** controls.

### Friend management

Open **Global Player Database** and enter a friend's Xbox gamertag. Choose
the servers to allowlist them on, or register them without granting access.
Their XUID appears automatically after their first Bedrock connection. There
is no external identity lookup service. The original manual XUID form remains
under Advanced, and known gamertags automatically fill the XUID in Access Control.

Delete a player using the row's **Delete** button and confirmation dialog.
By default this also removes matching allowlist and explicit permission
entries on every installed server; uncheck that option for directory-only
deletion. Bans, historical logs, and Minecraft world/player files are not
deleted. A digest-only deletion marker prevents historical log scans from
recreating a known XUID; a new connection or deliberate manual XUID registration
can register it again. Restart running servers after removing access; deleting
an entry does not immediately disconnect an online player.

The Docker build applies the source patches in `patches/` to the pinned upstream
`bsm-frontend` 1.4.0 release, tests the properties page, compiles it, and installs
the resulting frontend wheel alongside the backend. The normal Python package
install still uses the upstream frontend; use the fork's Docker image for this
enhancement.

### Server File Manager

Open **File Manager** in the selected-server sidebar. Administrators can browse,
filter, upload (including drag and drop), download, create, rename/move and delete
server files, and open UTF-8 text files in an editor with a syntax-highlighted
preview for JSON and properties. Changes require the selected game server to be
stopped; the backend checks the live process under its operation lock. The
existing Backups page, including archive import/export, is unchanged.

- Linux/POSIX containers; unrestricted administrator sessions only. Mutations
  require recent interactive verification under the existing security policy.
- Transfers are limited to 512 MiB per file; text editing to 1 MiB. No automatic
  overwrite on uploads; text saves are atomic and check the opened revision.
- Private keys, executable files, links, hidden paths and LevelDB directories
  are protected. Managed top-level server files/folders cannot be moved or
  deleted here. Folder deletion is non-recursive; folders with protected
  contents cannot be moved. Use Content or Backups for world migration/recovery.
- Take a recovery point using the existing backup system before important edits.

To build the fork image locally from this repository:

```sh
docker build -t bsm-show-all-fields:local --build-arg APP_VERSION=4.1.1+showall.1 .
```

The fork's **Build and Publish Fork Image** workflow builds and smoke-tests the
Docker image on every push to `main` (or on manual dispatch), then publishes
`ghcr.io/x-lr8/bedrock-server-manager:latest` and a commit-specific
`sha-<commit>` tag. Enable GitHub Actions for the fork if prompted.
The GHCR package may initially be private; either authenticate your
container registry client or make the package public in its package settings.
Bump `BSM_BASE_VERSION` in the workflow when merging a newer upstream release.

When deploying the custom image, retain the original BSM data volume, UID/GID,
environment settings and port mappings. Back up the application data first.
The enhancement does not require changing server ports or world data. The
frontend patch is intentionally pinned to 1.4.0 and should be rebased when the
frontend dependency is upgraded.

# Project Images

<div style="text-align: center;">
    <img src="https://raw.githubusercontent.com/dmedina559/bedrock-server-manager/main/docs/images/cli_menu.png" alt="ICON" width="400" height="200">
</div>

<div style="text-align: center;">
    <img src="https://raw.githubusercontent.com/dmedina559/bedrock-server-manager/main/docs/images/main_index.png" alt="ICON" width="400" height="200">
</div>

<div style="text-align: center;">
    <img src="https://raw.githubusercontent.com/dmedina559/bedrock-server-manager/main/docs/images/cli_manage_server_menu.png" alt="ICON" width="400" height="200">
</div>

<div style="text-align: center;">
    <img src="https://raw.githubusercontent.com/dmedina559/bedrock-server-manager/main/docs/images/web_install_addons.png" alt="ICON" width="400" height="200">
</div>
