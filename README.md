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

The Docker build uses the separate [custom frontend fork](https://github.com/x-lr8/bsm-frontend)
at the exact commit recorded in `frontend-revision.txt`. It runs the frontend
regression tests, compiles and installs its wheel alongside the backend, and
verifies the generated HTTP contract against the installed backend. The normal
Python package install still uses the upstream frontend; use the fork's Docker
image for these enhancements. Earlier release tags retain the original
patch-based build, so existing production deployments are unchanged.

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

### Rename Server (display name)

On **Overview**, open the server card's three-dot menu and choose **Rename
Server**. Enter a friendly display name (up to 80 characters), or leave the
field blank to restore the original name. The display name appears in the
fleet, workspace dropdown and selected-server headings.

This uses the existing server-configuration permission and persists the
label in the server's custom BSM settings. The internal server ID, world
directory, backups, permissions, schedules, Minecraft server name and game
ports are unchanged; no game server restart or database migration is needed.
Existing instance IDs remain visible in the rename dialog and operational
references.

### Network & Ports (development)

Open **Fleet → Network & Ports** with fleet-wide administrator access to review
configured ports, LAN visibility, transport, and overlaps across registered
servers, including stopped instances.

In **Deployment port pools**, enter an optional connection hostname and one or
more ranges. Each range has a first container port, first external host port,
and number of consecutive two-port slots (up to 128 slots in total). For example,
three slots beginning at container port 19132 and host port 25100 reserve
container pairs 19132–19137 and host pairs 25100–25105. Save the plan to BSM's
existing global settings. Configure each deployment independently; no deployment
values are required, and an empty pool list retains manual planning.

Review assigned and available slots, copy the full Docker Compose port mapping
(including unused slots), and use matching host port ranges when configuring
router forwarding. Choose a stopped server and select an available declared
slot. BSM derives the host mapping and suggested connection details from the
plan. Selecting a slot disables default LAN visibility and updates empty or
recognized numeric NetherNet UDP mappings; custom syntax is preserved for manual
review. Server writes are blocked for configured overlaps, invalid or out-of-pool
pairs, mismatched recognized mappings, unreadable peers, and changed drafts.
No server restart is requested. Saving the deployment plan does not change
existing server properties.

The plan and copyable connection details are informational, not verified
reachability. BSM does not inspect live host sockets, publish Docker ports,
change DNS or router/firewall settings, or perform external connectivity tests.
These checks are not an atomic reservation against concurrent external edits.
Review mappings, router rules, and actual client connectivity separately.
Global settings write permission is required to change the plan.

See the [fork product roadmap](ROADMAP.md) and [frontend roadmap](https://github.com/x-lr8/bsm-frontend/blob/dev/ROADMAP.md) for planned enhancements.

### World settings and experiments (development)

On **Selected Server → Properties**, unrestricted administrators can inspect
existing world directories and their approximate file sizes. The normal
properties form treats `level-name` as read-only: `server-name` controls the
advertised name, while `level-name` selects the actual world folder.

Stop the Minecraft server before using the World settings panel. Select an
existing world, explicitly confirm generation of a new world, or use Safe
rename (copy & switch). Safe rename makes a complete copy under a new portable
folder name and selects it only after the copy succeeds. It retains the original
folder, requires extra storage, and does not change the internal world metadata
or BSM instance identity. No folders are automatically deleted.

Changes require confirmation and use the existing managed backup system to
capture the active world and server properties first (properties only if no
valid active world exists). Backup failure prevents changes. The server remains
stopped after the operation. Existing file manager permissions and verification
requirements apply. Direct filesystem edits remain an advanced operation.

For the active stopped world, the experiments editor supports Beta APIs,
Upcoming Creator Features and Experimental Creator Camera Features. Other
flags and NBT data are preserved. Known flags can be enabled or disabled;
experiment history cannot be cleared, and disabling may not reverse changes
to the world or restore achievement eligibility. Unsupported or malformed
metadata is not edited. Experimental features can affect compatibility and
should only be changed when necessary. These controls require POSIX
no-follow filesystem support, as does the file manager.

## Fork deployment and release workflow

Custom Docker release tags (`vX.Y.Z-custom.N`) are intentionally excluded from
Python package version discovery; the Docker workflows set explicit build
versions.

Use isolated production and development deployments when testing changes.
This guidance is generic; deployment names, hostnames, IP addresses, internal
storage paths, game worlds and network assignments belong in private operator
documentation, never in the public repository.

| Setting | Production | Development |
| --- | --- | --- |
| Git branch | `main` | `dev` |
| Container image | Tested release tag `vX.Y.Z-custom.N` or `sha-<full-commit>` | `dev` or `dev-sha-<full-commit>` |
| Persistent storage | Production-only volume | Separate test-only volume |
| Networking | Production port mappings | Non-overlapping test port mappings |

The GHCR image repository is `ghcr.io/x-lr8/bedrock-server-manager`.
Pin production to a tested image and use an independently backed-up volume.
A rolling registry tag does not automatically update an existing container.

### Safe isolation and testing

- Use separate persistent storage for each deployment. Never mount the same
  writable data into two running BSM containers.
- Stop game servers cleanly and take a consistent backup or filesystem snapshot
  before cloning to an isolated test dataset. Preserve the original backup.
- Prefer synthetic test worlds and accounts. If using a production clone,
  restrict access and review credentials, allowlists, network settings,
  scheduled tasks and autostart before launching it.
- Assign non-overlapping host ports; confirm the actual mounts and port
  mappings before starting both environments. Keep administrative interfaces
  on trusted networks or behind a VPN.
- Keep actual deployment settings, credentials, world files, logs, player
  records, and personal connection details out of Git.

### Build and publish images

| Workflow | Trigger | Published tags |
| --- | --- | --- |
| [Build and Publish Fork Image](.github/workflows/fork-image.yml) | Push to `main`, custom Git tag or published release, or manual run on `main` | `latest`, `sha-<full-commit>`, `vX.Y.Z-custom.N` |
| [Build and Publish Dev Image](.github/workflows/fork-image-dev.yml) | Push to `dev`, or manual run on `dev` | `dev`, `dev-sha-<full-commit>` |

Both workflows use separate concurrency groups and explicit repository/branch
guards. They run the targeted backend regression tests, build the Docker image
with the pinned custom frontend, smoke-test the installed application and the
Show All Fields, Add Friend, File Manager, and Rename Server UI assets, and publish to GHCR
only after those checks pass. The dev workflow never writes `latest`,
production's `sha-*` tags, or custom release tags. The production release
job promotes an existing tested SHA manifest to the matching Git release tag,
checks its digest and revision, and refuses to overwrite a release tag pointing
to a different image. It also reconciles older custom tags after successful
main builds. To backfill an existing release without building, run the
production workflow on `main` with the `release_tag` input set to its Git tag. Review all applicable CI checks as well; the
targeted image workflow does not replace the upstream full test and lint
workflows.

Enable GitHub Actions for the fork if prompted. GHCR packages may initially
be private; authenticate the registry client if required. When upgrading
upstream, update `BSM_BASE_VERSION` in both workflows and rebase/test the
frontend changes in the separate fork against the updated backend contract.

To build locally without publishing:

```sh
docker build -t bsm-custom:local --build-arg APP_VERSION=4.1.1+local .
```

### Development and release procedure

1. Start from an up-to-date `dev` branch. Develop a change on `dev` (or a
   feature branch merged into `dev`), commit it with tests and documentation,
   and push to GitHub.
2. Wait for **Build and Publish Dev Image** to succeed. Record the commit SHA;
   use the immutable-intended `dev-sha-<commit>` tag for a repeatable test.
3. Redeploy only the development app, using its existing dev
   dataset. Confirm the sidebar shows `<base-version>+dev.<short-commit>`.
4. Test the new feature and perform regression checks: login and permissions,
   server start/stop, concurrent worlds and ports, properties editor, friend
   add/delete, file operations and password confirmation, backup/restore,
   and joining a test survival world with inventory and XP intact.
   Test potentially destructive actions against dev data only.
5. When tests pass and the change is approved, merge `dev` into `main`.
   Wait for the production image workflow to succeed; confirm the
   `sha-<full-commit>` image is published before changing production.
6. Create a GitHub release/tag (e.g. `v4.1.1-custom.2`) pointing to that
   exact tested production commit. Record the corresponding Docker SHA tag.
   Wait for the release-tag publishing job to complete and verify the
   version tag points to the same SHA manifest. `latest` remains a moving tag.
7. Schedule a production maintenance window. Create BSM backups and a ZFS
   snapshot, gracefully stop servers, change the production app to the new
   verified version-tagged or SHA-pinned image, and redeploy. Verify the image version, mounts, ports,
   worlds, player progress and functionality.
8. If an upgrade fails, retain the affected data, reselect the previous
   known-good SHA image, and review any data migration before restoring
   backups. Do not blindly roll back a live ZFS dataset and lose newer
   player progress.
9. Fast-forward or merge `main` back into `dev` as needed, then begin the
   next development cycle. Never overwrite unmerged work.

Documentation-only commits may use `[skip ci]` to avoid unnecessary image
publication; do not use it for code changes that require testing.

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


## Paired frontend and backend development

Make React changes in `x-lr8/bsm-frontend` on DEV, and make Python, CLI, API
and plugin changes in this repository on DEV. From the backend checkout run
`python scripts/export_openapi.py --output <frontend>/packages/api-client/src/generated/openapi.json`;
then in the frontend checkout run `npm run api:generate`, `npm run api:check`,
the regression tests and the build. Commit the frontend source and generated
client, and update `frontend-revision.txt` to the tested full commit SHA on
backend DEV. The Docker build checks that schema against the installed backend.
No secrets or deployment-specific values are needed.

A frontend commit alone does not publish a BSM image. Only this backend's
development image workflow publishes `:dev`; production remains on the
existing versioned image until the tested matching frontend and backend are
explicitly promoted. Do not independently publish packages under upstream
PyPI/npm names. Older backend tags retain their original Docker recipes.
