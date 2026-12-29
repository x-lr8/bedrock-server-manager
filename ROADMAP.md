# Fork product roadmap

This is an incremental roadmap; milestones are targets, not release guarantees.
Review upstream changes and existing BSM capabilities before starting each
milestone. Extend existing services and permissions instead of creating parallel
management systems. Develop and test on `dev` before promoting a tested release
to `main`.

| Target | Focus | Planned work |
| --- | --- | --- |
| custom.4 | Network & Ports; World settings | Fleet view, configured overlap checks, editable network properties, saved deployment port pools and hostname, declared slot allocation, full Docker mapping, and copyable connection details; follow up with verified host bindings and richer transport-specific validation. Also add a safe world selector, explicit creation, copy-and-switch rename, and backed-up experiment edits. |
| custom.5 | World Import & recovery | Improve existing content import with validation, previews, local-player association and safe recovery of player data; pre-change backup and achievement-eligibility warnings where verifiable. |
| custom.6 | Server copying & diagnostics | Streamline existing backup-based server copy workflow, unused-port selection, and actionable startup/configuration diagnostics; avoid duplicating backup or restore engines. |
| custom.7 | Player management | Extend global players and access/permission controls with activity summaries, safe per-player inventory/XP/position inspection and individual record recovery. No automatic modifications to live world databases. |
| custom.8 | File editor & configuration history | Build on the file manager, editor, logs and backups: validation, syntax highlighting, search, diffs, archive operations and reversible configuration changes. |
| custom.9 | Server profiles & notifications | Family-friendly vanilla presets, add-on compatibility guidance, achievement-impact warnings, and optional notifications for crashes, failed backups, updates and capacity. Reuse current add-on, settings and alert mechanisms. |

## Network & Ports — audit and development implementation

Existing BSM support:

- Server overview cards already display configured IPv4/IPv6 ports.
- The Properties editor and properties API already read and update
  `server.properties`; the backend validates port numbers, LAN visibility and
  transport values. Existing file locking and access permissions remain
  authoritative.
- The backup-based prepare-copy workflow already accepts destination ports and
  checks explicitly configured ports on registered servers.
- Application diagnostics collect application metadata and support history;
  they do not verify host socket availability.

The initial development page reuses `list_servers`, `get_properties`, and
`set_properties`; no new backend endpoint is needed. Fleet-wide admin access is
required. It conservatively checks configured IPv4/IPv6 ports, including default
LAN reservations, across registered servers; unreadable or invalid peer
configurations prevent a verified suggestion/save. Before saving, it re-reads
the fleet to check for changed configuration and stopped status. This is a UI
planning check, not an atomic fleet reservation or protection against concurrent
external edits. The existing Properties editor remains available.

Phase 2 saves an optional hostname and configurable port pools in the existing
global settings API. Each pool consists of sequential two-port container and host
slots. It validates pool boundaries and overlaps, restricts suggested allocations
to the declared slots, flags out-of-pool servers, and generates a deployment-wide
Docker mapping including unused slots. Saving the plan is independent of server
writes. Slot selection derives the external ports and updates only empty or
recognized numeric NetherNet mappings; other syntax is preserved for review.

The Docker/connection preview and copyable connection details are informational
only. It does not change Docker, host networking, DNS, or router/firewall rules.
Host availability, custom transport mappings, and actual client reachability
must be verified separately; no privileged Docker socket or external probe is
required. Future work may add verified host bindings and richer shareable cards.

## World settings — development implementation

The world settings panel distinguishes the advertised server name from the
active world directory, lists existing worlds, and separates explicit creation
from selection. The general Properties endpoint rejects changes to level-name.
All world changes require a stopped server and an existing managed backup
before mutation; missing active worlds receive a properties-only backup.
Safe rename copies the complete world and retains the source, so failure
cannot delete the original directory. The NBT editor modifies supported
experiment flags only, preserves unknown metadata and history, and checks the
metadata revision before writing. It does not attempt to restore achievements.

## Delivery and safety guidelines

- Preserve server IDs, world files, player records, permissions, schedules, and
  backups unless explicitly requesting a scoped and recoverable modification.
- Reuse existing APIs and backup/restore behavior. Destructive workflows need
  clear previews, backups, authorization, and tests.
- Never embed real deployments, access details, hostnames, addresses, credentials,
  or player information in public documentation or test fixtures.
- Test existing custom functionality, build the development image, and confirm
  behavior on an isolated deployment before releasing a versioned production image.
