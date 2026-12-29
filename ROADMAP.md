# Fork product roadmap

This is an incremental roadmap; milestones are targets, not release guarantees.
Review upstream changes and existing BSM capabilities before starting each
milestone. Extend existing services and permissions instead of creating parallel
management systems. Develop and test on `dev` before promoting a tested release
to `main`.

| Target | Focus | Planned work |
| --- | --- | --- |
| custom.4 | Network & Ports | Fleet view, configured port overlap checks, unused pair suggestions, network properties editor, host/container mapping preview; follow up with verified host bindings, deployment-wide mapping plans, shareable connection cards and documented transport-specific validation. |
| custom.5 | World Import & recovery | Improve existing content import with validation, previews, local-player association and safe recovery of player data; pre-change backup and achievement-eligibility warnings where verifiable. |
| custom.6 | Server copying & diagnostics | Streamline existing backup-based server copy workflow, unused-port selection, and actionable startup/configuration diagnostics; avoid duplicating backup or restore engines. |
| custom.7 | Player management | Extend global players and access/permission controls with activity summaries, safe per-player inventory/XP/position inspection and individual record recovery. No automatic modifications to live world databases. |
| custom.8 | File editor & configuration history | Build on the file manager, editor, logs and backups: validation, syntax highlighting, search, diffs, archive operations and reversible configuration changes. |
| custom.9 | Server profiles & notifications | Family-friendly vanilla presets, add-on compatibility guidance, achievement-impact warnings, and optional notifications for crashes, failed backups, updates and capacity. Reuse current add-on, settings and alert mechanisms. |

## Network & Ports — audit and initial implementation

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

The Docker/connection preview is informational only. Host ports and optional
hostname entered in the page are not persisted or published to an external
service. It does not change Docker, host network, DNS, or firewall configuration;
host availability, custom transport mappings, and actual client reachability
must be verified separately. A later phase can add richer deployment plans and
backend validation without requiring privileged host or Docker socket access
by default.

## Delivery and safety guidelines

- Preserve server IDs, world files, player records, permissions, schedules, and
  backups unless explicitly requesting a scoped and recoverable modification.
- Reuse existing APIs and backup/restore behavior. Destructive workflows need
  clear previews, backups, authorization, and tests.
- Never embed real deployments, access details, hostnames, addresses, credentials,
  or player information in public documentation or test fixtures.
- Test existing custom functionality, build the development image, and confirm
  behavior on an isolated deployment before releasing a versioned production image.
