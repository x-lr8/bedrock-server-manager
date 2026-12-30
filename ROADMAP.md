# Fork product roadmap

This is an incremental roadmap; milestones are targets, not release guarantees.
Review upstream changes and existing BSM capabilities before starting each
milestone. Extend existing services and permissions instead of creating parallel
management systems. Develop and test on `dev` before promoting a tested release
to `main`.

| Target | Focus | Planned work | Implementation |
| --- | --- | --- | --- |
| custom.4 (released) | Network & Ports; World settings | Fleet view, configured overlap checks, editable network properties, saved deployment port pools and hostname, declared slot allocation, full Docker mapping, and copyable connection details; follow up with verified host bindings and richer transport-specific validation. Also add a safe world selector, explicit creation, copy-and-switch rename, and backed-up experiment edits. | Core for configuration and safety; optional future network diagnostics plugin. |
| custom.5 (released) | World Import & recovery | Improve existing content import with validation, previews, local-player association and safe recovery of player data; pre-change backup and achievement-eligibility warnings where verifiable. | Core import, identity association, recovery and World Trash; scheduled world health reporting deferred to custom.6+. |
| custom.6 (DEV validated; unreleased) | Separate frontend; World health & server diagnostics | Native UI migration into separate fork, on-demand offline world/player health checks, actionable startup/configuration and process diagnostics, fleet operation summaries and add-on dependency findings. | Core inspection and safety; optional scheduled diagnostic/advisory plugin. |
| custom.7 (in development) | Server copying & player management | Streamline existing backup-based server copy workflow, unused-port selection, global player activity, safe inventory/XP/position inspection and explicit individual recovery. | Core copy, port allocation, identity and recovery; optional activity analytics plugin. |
| custom.8 | Storage, file editor & maintenance | Disk usage, dry-run selective cleanup, validation, syntax highlighting, search, diffs, archive operations and reversible configuration changes; fleet maintenance center using existing scheduling, lifecycle and backup APIs. | Core authorized operations and restore; optional configuration drift/history reporting plugin. |
| custom.9 | Disaster recovery | Application-level backup inspection, recovery readiness and improved restore guidance; preserve offline recovery requirements and reuse backup engine. | Core backup/restore and permission checks; optional health reporting plugin. |
| custom.10 | Plugin management, profiles & notifications | Per-plugin reload, dependencies and diagnostics, family-friendly vanilla presets, expanded pre-install/update add-on compatibility guidance and optional notification channels. | Core plugin controls, preset capabilities and safety; optional advisory and external notification plugins. |

## Paired frontend development

The [frontend fork](https://github.com/x-lr8/bsm-frontend) maintains native
React source and the generated API client. Its
[roadmap](https://github.com/x-lr8/bsm-frontend/blob/dev/ROADMAP.md) mirrors
release targets here. The stable baseline preserves all eleven custom.5
patches, while DEV includes the twelfth patch (World Health & Player
Diagnostics). Earlier backend tags continue using their original build.
New builds pin the exact matching source via `frontend-revision.txt`,
test both components, and verify the HTTP contract. Update the frontend pin
only after frontend tests and API generation succeed; promote together only
after isolated DEV validation. No data migration or deployment changes are
needed. The backend owns authorization, persistence and world safety; the
frontend provides interactive workflows. Plugins remain optional automation,
reporting and integrations.

## Core versus plugin architecture

Prefer upstream-compatible plugins for optional automation, reporting, and
integrations. Keep canonical data management and mandatory integrity,
authorization, and backup checks in core. Do not migrate released functionality
into plugins merely to reduce the fork diff; preserve existing settings and
behavior unless a separately tested migration is justified.

### Existing BSM extension points

BSM already supplies `PluginBase`, typed scoped APIs, global and per-server
plugin settings, before/after operation events (including cancellable hooks),
periodic and scheduled tasks, diagnostic and WebSocket data providers, and
declarative authenticated FastAPI routes/static assets with plugin-specific HTTP
permissions. The Plugins UI manages installation, configuration and reload.
See [plugin author guide](docs/source/developer/plugins/introduction.md),
[API contracts](docs/source/plugins/plugin_apis.md),
[event contracts](docs/source/plugins/plugin_events.md), and
[bundled plugins](docs/source/features/default_plugins.md).

The existing bundled plugins handle autostart, backup on start, update before
start, lifecycle and world-operation notifications, and automatic reload of
access configuration. Reuse these rather than duplicating their features.
Existing player APIs manage BSM's known-player identities; they do not expose
Bedrock LevelDB inventory/XP/position recovery. Existing world APIs include
import, export and reset; use the new safe core workflow instead of invoking
legacy replacement from a plugin. Audit exact contracts at each milestone;
add a narrow typed core API/event only where an existing contract cannot
support the extension safely. A custom plugin route is supported, but a
native navigation/page integration must be verified separately.

### Planned plugin candidates

| Target | Proposed plugin | Scope and integration |
| --- | --- | --- |
| custom.6+ | World Health (optional) | On-demand or scheduled read-only world/backup health reports using supported core inspection APIs and diagnostic providers. Deeper integrity checks operate on a consistent offline/staged copy; remediation remains a separately confirmed core operation. Core import and association/recovery never depend on this plugin. |
| custom.6+ | Server Diagnostics | Interpret supported diagnostics, startup results and logs; report configuration/port conflicts, add-on issues and slow startup causes. Reuse diagnostic providers and lifecycle events; no automatic repair, restarts, Docker access or firewall changes. |
| custom.7 | Player Activity | Opt-in join/leave/session summaries from supported player/lifecycle events or bounded log inspection; aggregate locally, configurable retention, no live LevelDB editing or alteration of access records. |
| custom.8 | Configuration Audit | Optional change summaries and drift notifications using configuration events and read-only inspection. Core file editor and rollback remain authoritative; do not retain secrets or unrestricted file contents in reports. |
| custom.10 | Server Profiles & Add-on Advisor | Optional reusable presets and compatibility advice. Preview changes and submit them through authorized core operations; required safety checks and achievement-impact indicators remain core. No automatic changes to existing worlds. |
| custom.10 | External Notifications | Opt-in delivery of crash, failed-backup, update and capacity alerts via configurable channels. Reuse core events and diagnostics; do not duplicate existing in-game notifications or log credentials/payloads. |

Verified host-port/reachability reporting from custom.4 is also a candidate for
the Server Diagnostics plugin, subject to an explicitly configured observation
method. The deployment port plan, conflict validation and writes remain core.

### Plugin delivery rules

- Start optional new plugins disabled or explicitly opt-in, with independent
  versioning and documented configuration; do not change existing plugin
  defaults, IDs, settings, or availability when upgrading BSM.
- Declare the smallest capability set and enforce HTTP authentication and
  appropriate server/account permissions independently. Plugins run as trusted
  in-process Python code: capability declarations are not a sandbox.
- Use scoped typed APIs, plugin-owned settings/data, bounded work and explicit
  unload cleanup. Do not write directly to live worlds, access files, BSM's
  database or backup storage. Do not mount a privileged Docker socket.
- Read-only diagnostics must not perform implicit recovery. Mutating workflows
  go through core's stopped-state checks, operation locks, explicit confirmation,
  revision checks, verified safety backups and rollback or non-overwriting
  staging as appropriate. These protections cannot be disabled with a plugin.
- Test disabled/enabled behavior, authorization, failures, reload/unload and
  compatibility with existing plugins on development data. Verify that core
  workflows still work with the optional plugin disabled.
- Track plugin implementation status separately from roadmap intent; the
  candidates above are proposed, not yet implemented. Use generic examples
  and synthetic test records, never real infrastructure or player data.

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

## World Import & Recovery — upstream audit and Phase 1

Existing BSM already provides a content library, .mcworld upload and download,
active-world import/export/reset, lifecycle handling, operation locks, staged
archive extraction, rollback and managed backups. The legacy import replaces the
active world. World Settings already provides backed-up world selection and
lossless experiment editing. Global player management concerns authenticated
identities and access control, not Bedrock LevelDB player-record migration.

Phase 1 adds a non-overwriting World Import wizard in World Settings, using
the existing content library and backup engine. Compatible ZIP archives are
accepted alongside .mcworld archives; ZIP installation is restricted to the
new wizard. Archive previews check metadata, bounded extraction sizes, safe
paths, and required LevelDB files and display known experiment/cheat indicators
and pack counts. These checks are not a complete LevelDB integrity or
achievement-eligibility verifier. Seed values are returned as exact strings.
World template uploads cannot overwrite a same-named library archive.

Import requires an unrestricted administrator, stopped server, explicit
confirmation, current active-world identity, current archive SHA-256 and a
successful safety backup. The archive is revalidated, staged, and published only
to a previously unused world directory; the existing active world, properties,
source archive, and player database bytes remain unchanged. Activation is a
separate explicit World Settings operation. Current limits are 2 GiB compressed,
8 GiB expanded and 100,000 archive entries. The feature is POSIX-only, like
the existing World Settings file operations. The legacy .mcworld replacement
endpoint remains available with a clearer UI warning.

Phase 2 implements offline local-player recovery in core. The optional native
Bedrock-compatible engine is pinned to amulet-leveldb 1.1.1 in the Docker image
and is available as the player-recovery Python extra on supported platforms.
The current workflow uses POSIX file operations; a missing engine produces a
clear unavailable response rather than opening a world with a generic LevelDB.

The wizard inspects a private copy of the active stopped world's database;
it lists local and server player records and their verified ServerId references,
with XP, position, health and inventory previews. A record reference is not a
verified Gamertag or XUID. No automatic matching is performed: the intended
account must have joined the world, and the administrator explicitly selects
an existing linked destination. If identity is ambiguous, do not guess.

Recovery requires a fresh world-content revision, explicit confirmation, an
unrestricted admin, a stopped server and a successfully verified managed backup
of the active world and properties. It creates a separate, previously unused
inactive copy. Supported inventory, equipment, ender-chest, XP, position and
related fields are copied into the chosen destination's existing NBT compound.
The destination identity, permissions, game mode, health and unknown fields
remain unchanged; the source local record is retained. No achievement flags,
allowlists, world metadata or server properties are modified. Every other
visible database key/value is compared after reopening the staged copy, and
non-database files and the source tree are checked for unchanged content before
publication. These comparisons are not a full database integrity guarantee.
Recovery never activates the new world; test it through explicit World Settings
selection and switch back if needed. The import UI also explains duplicate
folder names rather than silently disabling the button.

Limits: 8 GiB source world, 100,000 files, 500 inspected player records,
5 million visible database keys, and at least twice the source size plus
64 MiB of free staging space. The workflow supports local-to-existing-linked
player recovery within one world; cross-world/advanced player editing, identity
resolution and World Health reporting remain future work. Phase 3 begins in custom.6 with guarded on-demand world health diagnostics. Optional scheduled World Health reporting remains a plugin candidate once a scoped inspection contract is available.

World Settings also supports reversible removal of inactive worlds. The trash
icon atomically moves the entire world directory into protected on-disk World
Trash; restore returns it as inactive without replacing any existing folder.
Permanent deletion and Empty World Trash require explicit confirmation and
recent interactive authentication. Only reviewed trash IDs can be purged;
changed trash contents, active-world names/paths, linked or mounted files, and
configured backup storage are rejected. The server must be stopped. No automatic
purge or backup retention changes are made. Trash retains disk usage until
purged and is not an independent backup. Size is logical file size, not a
guarantee of physically reclaimed storage (snapshots, compression and clones).

## Delivery and safety guidelines

- Preserve server IDs, world files, player records, permissions, schedules, and
  backups unless explicitly requesting a scoped and recoverable modification.
- Reuse existing APIs and backup/restore behavior. Destructive workflows need
  clear previews, backups, authorization, and tests.
- Never embed real deployments, access details, hostnames, addresses, credentials,
  or player information in public documentation or test fixtures.
- Test existing custom functionality, build the development image, and confirm
  behavior on an isolated deployment before releasing a versioned production image.

## World health & player diagnostics — custom.6 phase 1

Audit: BSM already lists player identities, world metadata, installed/active
and orphaned add-ons, operation and application diagnostics, and managed
backup inspection/verification. The custom player recovery engine already
opens a private offline copy with a Bedrock-compatible native library.
The add-on inventory reconciles UUIDs in the selected world's pack directory;
it does not establish exact version/dependency compatibility, server-level
pack resolution, or scripting experiment requirements. Backup verification
does not validate every chunk or player association.

Phase 1 adds an unrestricted-admin, on-demand read-only inspection in World
Settings for any existing active or inactive world. It uses the existing
operation lock, stopped-state checks, staging limits and source revision
checks; it only opens the copied LevelDB. The report includes level.dat
readability, CURRENT/manifest presence, recognized player NBT records and
identity links, XP/inventory/position/health previews and cautious discrepancy
hints, experiment/creative/cheat indicators, and bounded exact UUID/version
checks of explicit pack references and direct dependencies in world-local
and server-level pack directories. It reports unknown or unsupported results
rather than promising data integrity, achievement eligibility, identity
resolution or add-on runtime compatibility. No data or backups are edited,
no worlds are activated, and nothing is automatically recovered. Reports
are local to the requesting admin and not persisted by the feature.

Architecture decision: keep the guarded offline inspection engine and
interactive permission-checked report in core, sharing the player recovery
primitives. This is the foundation for an optional World Health reporting
plugin, not a plugin installation. A future opt-in plugin may schedule
bounded checks against consistent offline copies or verified backups and
publish aggregate findings through existing diagnostic providers; it must
never scan live LevelDB, persist personal inventories or trigger repairs.
Before enabling it, expose a scoped typed inspection contract and test
permissions, scheduling, unloading and report retention. Full logical
database/chunk validation, backup comparison, advanced identity matching
and automatic monitoring remain pending. Explicit recovery remains the
existing backed-up copy-only core workflow.

## Custom.6 phase 2 — server operation health

The latest [BSM diagnostics documentation](https://bedrock-server-manager.readthedocs.io/en/latest/extras/diagnostics.html)
and the current backend contract already provide global operation activity,
server filters, stage, purpose, outcome, timestamps and bounded history.
BSM also has process monitoring, lifecycle operations, logs and managed backup
verification. Phase 2 reuses the existing permission-checked activity endpoint:
the fleet overview shows the latest observed operation per server, and the
server monitor displays active work, observed stages, recent results and the
last observed pre-start backup outcome and duration. Conflicts suggest reviewing
activity/status before retrying, not automatically starting another operation.
No additional diagnostic API, automatic repair, plugin, persistent history, or
backup policy change is needed. Activity is bounded and may be unavailable or
partial; process launch is not a client-readiness check. The offline phase 1
inspection already advises on missing pack versions/dependencies and Beta APIs;
broader pre-install/update compatibility remains an optional advisor candidate.
Validate the paired immutable frontend and all existing custom workflows on DEV
before publishing custom.6; production promotion is a separate step.

## Fleet maintenance and future extensions

Custom.7 prioritizes guided copying and read-only player inspection before
explicit individual record recovery. Custom.8 includes a fleet maintenance
center (preview server selection, check players, announce maintenance, review
backup/update results); reuse the existing scheduler and lifecycle operations
rather than a second scheduler. Custom.9 focuses on recovery readiness and
restore guidance, not a replacement backup engine. Keep advisory automation,
activity history, add-on compatibility advice and external notifications opt-in
plugins when supported by scoped APIs. A separate future in-game world navigator
may use a Minecraft add-on with a BSM integration plugin; do not switch active
worlds underneath connected players or share data across worlds automatically.

## Custom.6 validation and deferred promotion

DEV validation completed for workspace navigation, existing custom features,
startup/backup diagnostics and offline world/player/pack reports on both small
and large worlds. Fixed duplicate React keys between the World Health and
Player Recovery panels and added a refresh/scan regression test. Both
frontend workflows and all three backend workflows passed (including a retry
of an intermittent Windows authentication throttle test). Validated pairing:
backend `b9402c94c10b579d3aa9fbd1112c4b4d0a6c64bd`, frontend
`ce3355e316037af60f05fa79482121fe05e5f369`. Keep main and production at
custom.5 for now; custom.6 remains unreleased and carries forward to custom.7.

## Custom.7 — guided copying and player management

Phase 1 extends the existing backup inspector's Restore as a new server
flow, as documented in the [BSM backup guide](https://bedrock-server-manager.readthedocs.io/en/latest/features/backups.html#restore-as-a-new-server).
Inspect the archive before preparing a copy; show why full-directory or
properties-less backups are ineligible, validate name/version/port inputs,
and offer a read-only unused-pair suggestion using the existing Network &
Ports deployment plan and registered server properties. Include the source
server's reservations; decline suggestions when fleet data cannot be read
or the declared pool is exhausted. The normal authorized prepare-copy API
installs a stopped destination with a pinned archive and hands off to
selective restore review, without automatic restoration or start. Suggestions
are not atomic reservations or host reachability checks. Review copied LAN,
custom transport mappings, names, access and script settings before starting.
No new backend API or plugin is required for this UI enhancement.

Follow-up core/UI work: strengthen backend allocation/concurrency and
copied network configuration validation; improve fleet player inspection,
identity resolution only when supported by verified evidence, slot-based
inventory/armor/ender chest display, formatted health, dimension names and
copyable coordinates. Plan comparison between worlds/backups and locally
exportable reports with optional identifier redaction. Any individual recovery
must be explicit, stopped-state, verified-backup-protected and non-overwriting;
never infer account ownership from inventory or UUID resemblance alone.
Optional Player Activity remains a separate opt-in plugin with configurable
local retention using existing lifecycle/player evidence, not a live LevelDB
editor or duplicate canonical player database. Scheduled health and external
notifications remain optional plugins. Test each phase in DEV before promotion.

## Custom.7 Phase 1 validation and Phase 2

Phase 1 passed isolated DEV testing: verified selected-component backup,
eligibility and input checks, pool-aware port suggestions, stopped destination
preparation, separate restore review, original player inventories/XP and world
preservation, independent concurrent gameplay, and clone removal with the port
slot available again. No production promotion.

Phase 2 addresses three issues found during that test: inherited duplicate
display/advertised names, old NetherNet UDP mappings, and independent network
editor selection. The destination server ID is now its initial display and
advertised name (either can be edited separately after preparation); only the
source display-label override is removed from the prepared settings export.
All other custom settings, source archive, player data and world data are
preserved. The prepared clone disables LAN visibility and autostart; simple
NetherNet mappings are derived from the declared host/container pool, while
unsupported mappings or ambiguous external translations are retained with a
review warning. No host or firewall configuration is changed.

The backend rejects duplicate requested ports, accounts for default IPv4/IPv6
and LAN discovery reservations, refuses unverifiable registered server network
configuration, validates saved pool ranges, and serializes clone preparations.
Newly installed stopped destinations persist the requested local ports before
restoration so subsequent clone preparations detect them. This is not an
atomic reservation against unrelated configuration edits, installs, host
sockets or external processes. Existing backup verification and explicit
selective restore remain authoritative; no restore or start occurs automatically.

Network & Ports now uses the shared workspace server ID in both directions
and the existing workspace draft guard. If that ID is absent from the fleet,
no different server is silently selected for editing. Add regression coverage
for selection changes, port reservation before restore, pool mapping, unknown
mapping preservation, unique initial naming, and source archive preservation.

Phase 2 is pending isolated DEV acceptance testing. Keep main and production
unchanged. Player management enhancements and optional activity plugin remain
future phases of custom.7.

### Phase 2 acceptance blocker: orphaned registration

DEV testing reproduced a deletion defect: the final process probe after deleting
server data could recreate a STOPPED/UNKNOWN registration, hidden from the fleet
but blocking reuse of its name. Core now uses a non-reconciling final probe and
requires an existing registration for background status persistence, including
when deletion commits while the status write is waiting. Duplicate clone names
and existing destination directories report actionable validation errors.
Existing orphaned records are not removed automatically; preview the existing
BSM offline `cleanup --servers --dry-run` workflow and review the results before
maintenance. Retest clone prepare, restore, delete and reuse of the same name
on DEV. No frontend change, schema migration, world or backup modification, or
production promotion is required by this patch.

## Custom.7 Phase 2 DEV acceptance

Validated the paired Phase 2 frontend and backend `c64e8f3f1820563fe16f69f93778b9479c43a9da`: workspace and network editor synchronize with unsaved-draft protection; the prepared clone keeps a distinct display/advertised name, receives its declared port pair and NetherNet mapping without manual edits, and remains stopped until explicit restore/start. Verified restored buildings, inventory and XP, simultaneous isolated gameplay, deletion, database deregistration, port release, and repeated preparation/deletion with the same name and ports. The orphan regression is resolved in DEV. No main/production promotion.

## Custom.7 Phase 3 — player directory and offline inspection

Audit: upstream already provides the global Gamertag/XUID directory, log scan and scheduling, current observed players through authorized fleet summaries, and per-server access/online player management. Reuse these instead of creating a parallel player database or log scanner. The frontend adds local directory filtering and an observed fleet-presence table; unavailable/offline/stopped presence is distinct from zero observed players. No new core activity persistence or transfer commands.

The existing offline World Health and Player Recovery endpoints gain an optional nullable `slot` on each supported item, read from the existing NBT compound only. Missing or invalid slot data remains unknown; no slot inferred from list order. No database migration, new permissions, write path, change to recovery fields, or change to stopped-server/copy/verified backup safeguards. Both views share an inspector with recorded slot labels, hotbar indication, dimension names, rounded health and copyable displayed coordinates. Identity references remain unverified; no automatic cross-world or Gamertag matching. Report comparison/export, offhand detail and broader explicit recovery are future work; historical join/leave/session analysis remains an opt-in scoped Player Activity plugin rather than core. DEV feature acceptance completed; see the dated acceptance record below. Main remains unchanged.

## Production acceptance and post-release migration improvements (DEV)

Custom.7 Phase 2 is now deployed and accepted in production (backend
`c64e8f3f1820563fe16f69f93778b9479c43a9da`, frontend
`ae06d7a761447c6eadc43feb3c82f354f55a103a`). The existing selected-component
clone, imported inactive world, reviewed player recovery copy, world cleanup
and verified final backup were exercised in production. All three servers
were reported working independently. This supersedes earlier notes about
no Phase 2 promotion. Phase 3 and the following improvements remain DEV-only.

### Migration usability and safety

- Implemented: settings-only and settings-plus-active-world backup presets
  in the existing Backups workflow, retaining explicit backup creation,
  verification, preparation and restore review. Script configuration/secrets
  are excluded from the presets; included server and development packs are
  selected explicitly by the preset. A direct fleet clone wizard remains
  planned.
- Implemented: world import/recovery preview and copy requests no longer use
  the short client request timeout. Show progress text and, if a request
  times out ambiguously, refresh world state before retrying. Persistent
  background tasks with progress, resumable observation and explicit
  cancellation semantics remain planned; reuse the existing BSM task system.
- Implemented: import preview compares referenced pack IDs and versions
  against embedded manifests. Missing matches are a warning, not proof of
  missing installed dependencies or Marketplace origin. Marketplace content
  may not be portable; do not bypass content licensing or infer provenance.
- Implemented: stopped-server World Health can prepare a separately named
  inactive copy with only the reviewed missing pack references removed.
  Require unrestricted admin authorization, complete diagnostics, exact
  revision and reference revalidation, verified safety backup, and a
  non-overwriting, verified staged copy. Never edit the original database,
  delete pack files, select/start the copy automatically, or rewrite player
  records. Content/items depending on removed packs may disappear on startup;
  keep original world and backups. Incomplete inspection blocks cleanup.
- Implemented: clarify identity verification in Player Recovery; compare
  offline before/after records when only the intended player joins, confirm
  ownership from gameplay evidence, and preserve other players. No automatic
  ownership inference or in-place recovery.

Architecture: migration, pack-reference cleanup and player recovery remain
core/API + frontend operations, not plugins, because they depend on shared
authorization, backup, revision and stopped-state safeguards. Scheduled
read-only health checks, optional alerting and historical player activity
remain opt-in plugin candidates; do not duplicate upstream logging or
scheduler capabilities. Consult [BSM upstream documentation](https://bedrock-server-manager.readthedocs.io/en/latest/)
and its API/backup guidance before adding new operations.

Acceptance gate: run both repos' builds/tests, test import/recovery and
pack-cleanup copies on DEV only, verify full original-world/player data
preservation, test rejected stale/duplicate/running requests and confirm
backup verification and Phase 3 regression coverage. No main update,
release or production deployment until separately approved.


## Private-server installation templates (planned, DEV)

Add a first-class install wizard preset for friends and family, with a safe
first startup rather than a post-install manual hardening checklist. Reuse
BSM's existing properties, known-player directory, allowlist, permissions,
server installation, task and port planning APIs; see the
[upstream configuration guide](https://bedrock-server-manager.readthedocs.io/en/latest/features/configuration.html).
This belongs in core plus frontend, not an optional plugin.

- Default the fork's new-server GUI to Private — Friends & Family:
  authenticated accounts (`online-mode=true`), `allow-list=true`,
  `default-player-permission-level=member`, LAN discovery disabled,
  autostart disabled, and no implicit operators or player-limit bypass.
  Offer Peaceful Survival, Survival and Creative gameplay variations;
  preserve the same access policy. Explicit opt-out to existing manual setup.
- Show known Gamertags from the existing player directory as unchecked choices;
  allow explicit entry of new friends using the existing validation and
  pending identity workflow. Never automatically allow every known player.
  Unselected accounts and empty allowlists admit no ordinary players;
  ensure administrator-selected exceptions are explicit. Do not infer identity.
- Review settings, chosen allowlist, operator choices (none by default),
  and proposed unique ports before installation. Keep secrets and access
  lists out of portable generic templates; copying access from another
  server must be deliberate. Do not treat display names as account proof.
- Apply and validate the template on the backend before the new server is
  eligible to start, including the first start and autostart. Use guarded
  stopped-state provisioning with clear failure reporting. Never apply a
  template implicitly to an existing/overwritten installation, clone,
  imported world, restore, or CLI/API client that did not request one.
  Preserve existing data and back up any explicitly requested changes to
  existing servers. No first-start window with unrestricted access.
- Test selected and unselected friends, authenticated joins, empty allowlist,
  failure/partial setup, unauthorized changes, server restart, existing
  server preservation, and port conflicts on DEV. Private access reduces
  griefing risk but does not protect against misuse by allowed players;
  retain scheduled verified backups and deliberate permission management.

## World settings layout refresh (DEV)

Move World settings below the complete Properties form, collapsed by default with the active world visible in the summary. Independently collapse world management, trash, import, diagnostics, recovery, and experiments. Use consistent theme-aware controls, compact action rows, responsive wrapping and aligned experiment toggles. Preserve drafts when collapsing, existing status/permission/confirmation checks, and every API operation; no backend or data migration is needed. DEV layout acceptance completed; see the dated acceptance record below.


## Player Activity & Playtime (planned DEV feature)

Implement the optional Player Activity plugin as the next historical player
management enhancement. BSM already provides live presence, the global
Gamertag/XUID directory, known-player log scans and recent console logs; see
[server management](https://bedrock-server-manager.readthedocs.io/en/latest/features/server_management.html)
and [configuration](https://bedrock-server-manager.readthedocs.io/en/latest/features/configuration.html).
Reuse the built-in `after_server_player_connected`,
`after_server_player_disconnected`, `after_server_players_change` and
runtime/lifecycle evidence rather than installing an add-on in every world.

- Per-server and fleet activity view: currently connected players, observed
  session start and elapsed connected time, first/last seen, last join/leave,
  total confirmed connected time, session count, average/longest completed
  session and filtering by player/server/date. Show a chronological timeline
  of joins, leaves, server stops/restarts and incomplete observations.
- Player detail: session table with local-time display, date, start/end,
  duration, explicit server identity and completion status; daily/weekly/monthly
  totals and trend charts; optional CSV export restricted to authorized servers.
  Avoid disclosing XUIDs in the default view. Connected time is not proof of
  active gameplay; no AFK, chat, movement, inventory, death or achievement
  tracking by default.
- Persist only minimal activity metadata in plugin-owned local storage,
  independent of Bedrock world/LevelDB, canonical player directory,
  permissions, backups and existing logs. Deduplicate by server/process
  generation, XUID and transition sequence; distinguish server scope and
  unresolved identities. Use UTC internally; timezone conversion in UI.
  Handle crashes, process restart, BSM downtime, plugin disable/reload,
  missed/duplicate/out-of-order events, and unavailable presence without
  inventing disconnect times. Mark uncertain sessions and exclude unknown
  durations from confirmed totals; do not double-count overlaps across servers.
- Optional, explicitly requested read-only backfill from retained timestamped
  logs, bounded and idempotent with preview/coverage warnings. Missing or
  rotated logs are not reconstructable. Default history begins when enabled;
  no historical activity inferred from inventory or allowlist.
- Per-server opt-in, configurable retention, scoped role/permission enforcement,
  explicit export/deletion with review, and clear collection/coverage state.
  Activity logging must not impair player connections or server start/stop if
  storage is unavailable. Do not capture chat or network addresses.
- DEV acceptance: connect/disconnect and reconnect, concurrent players on
  distinct servers, clean restart, crash/stale session, plugin reload,
  missing/duplicate events, date-range totals and timezones, scoped access,
  retention/export, and existing gameplay/player/world/backup preservation.

Architecture: plugin owns session storage and aggregation via documented events;
frontend exposes an integrated Player Activity page only when the plugin is
enabled and the account has access. No new parallel canonical player database
or invasive gameplay telemetry. Core contracts change only if a required
supported event or authorization capability is genuinely missing. Keep main
and production unchanged until approved.


### Player Activity phase 1 (implemented on DEV; acceptance pending)

Bundled optional plugin `player_activity` v0.1.0, disabled by default.
Explicit server selection (empty means none), configurable retention
(90 days by default), private SQLite session storage, typed connection and
snapshot observers, persistent per-generation/XUID/sequence deduplication,
and conservative incomplete sessions on server exit, lost presence,
storage gaps, deselection or plugin restart. Confirmed time is observation
time, including idle time; it does not imply active gameplay. The native
JSON dashboard is restricted to unrestricted administrator sessions, with
per-server and fleet summaries, retained first/last observations, average
and longest completed sessions, ongoing/recent session detail, 30-day chart
of completed server session hours by UTC end date and 30-second refresh.
Fleet confirmed time merges overlapping intervals per XUID. No changes to
world files, player records, access lists, backups, existing plugin defaults,
or frontend contracts; no raw XUID in dashboard responses. No automatic
historical backfill. Source is separate from the canonical player registry.
Manual DEV acceptance pending: verify enabled/disabled module, per-server
settings and page, connect/reconnect/disconnect, server restart, multiple
servers, reload, privacy, and unchanged existing data. Future additions:
local timezone and date/player filters, explicit lifecycle timeline,
CSV/export/delete controls, delegated server-scoped access and opt-in bounded
log backfill. Custom.7 Phase 3 and world layout/import feature acceptance is complete.
No main or production deployment.


## Custom.7 Phase 3 — DEV acceptance completed (2026-12-30)

Operator verified on backend `1e3cab5de38caea86287b788edfd0031332018a3`
(version `4.1.1+dev.1e3cab5de38c`) with the existing pinned frontend
`03e65a3156a140aeeb7748de977617f2d2b6be61`. All five corresponding
backend/frontend workflows completed successfully.

- Passed: collapsed World Settings layout and independent subpanels; global
  player directory filtering and correct observed fleet presence.
- Passed: read-only inventory/slot and player diagnostics on both DEV servers.
- Passed: settings-only and settings-plus-active-world backup creation and
  verification; world import completed and duplicate-name protection worked.
- Passed: archive preview and offline diagnostics detected both unavailable
  pack references. Cleanup created a separate inactive world and verified
  safety backup; the original retained both references, the cleaned copy had
  none, and existing player data remained unchanged before startup.
- Passed: controlled imported-player recovery into a new inactive copy;
  verified backup, diagnostic comparison and in-game inventory/XP restoration
  with other player data preserved.
- Passed: final operator regression and cleanup; both original DEV servers
  running, gameplay working and final backups verified. No production changes.

Phase 3 manual feature acceptance is complete. This is not a claim that an
actual timeout, stale concurrent request or crash was reproduced in the
manual session. Player Activity phase 1 manual acceptance is the next DEV
gate (enable/configure, observe joins/disconnects, multi-server isolation,
history persistence and permissions). Keep main and production unchanged;
private server installation templates and other future work remain planned.


## Player Activity — DEV phase 1 observations and phase 2 (2026-12-30)

- Operator confirmed phase 1 collection, independent multi-server sessions,
  reconnect/disconnect accounting, server restart, and history/settings
  persistence through BSM restart. Non-admin manual testing was skipped at
  the operator's request (no non-admin account); automated authorization
  coverage passed. Final manual regression of existing features remains open.
- Phase 2 implementation: default fleet-wide dashboard independent of the
  server workspace, with server, Gamertag and local date-range filters
  (all retained history, today, last 7 days, last 30 days). Combined player
  summaries identify accounts by XUID internally and merge overlapping
  confirmed intervals. Server display labels are resolved read-only from
  existing settings; stored server identifiers and settings values are
  unchanged. Timestamps use the browser's IANA timezone, with UTC fallback;
  the chart displays confirmed server session minutes by completion date,
  including zero-activity days over the visible range (up to 30 days).
- The existing plugin-private SQLite database and schema, UTC storage,
  collection semantics, retention, administrator restriction and
  incomplete-session handling are unchanged. No world/player-data writes,
  backup modifications, or history migration. No automatic log backfill,
  CSV export, or delegated permissions in this phase.
- Focused backend and frontend automated tests passed locally, including
  authorization, persistence, display labels, independent page filters
  and stable settings values. CI and DEV operator acceptance pending.
  No main or production deployment.

## CI/CD Performance Optimization — DEV implementation (2026-12-30)

**Gate satisfied:** Player Activity phases 1 and 2 are accepted on DEV, as
recorded below. Automated authorization tests remain mandatory; the operator
waived the separate non-admin manual test. No main/production promotion.

- [x] Record baseline job durations, dependency installs, test stages and
  Docker build/publish times (runner logs; queue time not available). Reference
  the current Player Activity code runs: backend `2d8aeae5a2074731c9bf63fdb80de0916b240605`
  (Build and Test 52831753217, Lint and Types 52831753684, DEV image
  52831753236); frontend `6c5680aa3bd3149c97cad974efae8a5590e931d1`
  (Build and Test 52831626099, Lint and Types 52831626050).
- [x] Add missing pip caches to DEV image test and frontend browser-test
  jobs with dependency-file keys. Retain existing npm/pip caches and
  cancel-superseded-run concurrency; measure cache hit/restore performance.
- [x] Configure persistent BuildKit layer caching isolated by DEV image
  scope; add a narrowly scoped .dockerignore and improve Dockerfile
  layering/cache mounts. Preserve base-image refresh, security updates,
  pinned frontend revision, API contract verification, regression tests,
  image smoke tests and verified SHA/rolling tags.
- [x] Avoid expensive push builds for proven roadmap/documentation-only
  changes, without blocking required checks or suppressing relevant source,
  dependency, contract, configuration, workflow or release validation.
  Retain manual dispatch and safe release workflows.
- [ ] Investigate artifact reuse between frontend packaging, browser
  integration and backend Docker builds. Reuse only verified artifacts
  from the exact immutable revision, with provenance/contract checks;
  fail closed on mismatches. Keep tests and publication gates intact.
- [ ] Evaluate running independent frontend jobs in parallel, browser
  test sharding and pytest parallelism using measured bottlenecks; preserve
  full Python/OS/browser compatibility and avoid shared-state test races.
- [ ] Use shallow checkout only where version generation, tag validation
  and history-dependent checks do not require full history.
- [ ] Compare cold and warm runs and record before/after timings and
  runner usage. Prefer existing GitHub-hosted runners; consider paid or
  third-party runners only if measured improvements remain insufficient
  and the operator approves.
- [ ] Validate on DEV, including unchanged world/player data, activity
  database, backups, existing GUI/CLI/API features, and Docker version/tag
  verification. No permission expansion, credential exposure, schema
  changes, production deployment or release-tag changes in this phase.

### Player Activity — DEV acceptance completed

Operator verified backend `85842df8df710a0d8f759a91e757e7c2d62c9fa8`
(version `4.1.1+dev.85842df8df71`) and frontend
`6c5680aa3bd3149c97cad974efae8a5590e931d1`. All five CI workflows,
including Windows Python 3.11/3.14 and three-browser E2E coverage, passed
after the timestamp fix and DEV registry retry.

- Passed: friendly names, settings/90-day retention and history preserved;
  All Servers independent of sidebar selection, correct combined playtime.
- Passed: server, Gamertag and period filters individually and combined;
  local Pacific timestamps, new session accounting and chart updates.
- Passed: final gameplay regression, both original DEV servers running,
  existing world/player/backup functionality intact and backups verified.
- The operator has no non-admin account; automated admin-only access
  coverage passed. No production or main changes.

### Baseline and implementation scope

Baseline (successful code runs, elapsed job-log times, seconds; excludes
queue time): backend lint 85; Ubuntu 3.11 265, Ubuntu 3.14 256,
Windows 3.11 470, Windows 3.14 406; DEV targeted tests 48, successful
publish retry 91 (build through image load approximately 82, pushes 5).
Backend baseline runs: 52843213300, 52843212384, 52843212440.
Frontend lint 47, build/unit/pack 131, E2E 218 (browser installation
59, browser tests 109), Python 3.11 9 and 3.14 16. Frontend baseline
runs: 52831626050 and 52831626099. Total measured execution, not billed
minutes: backend ~27.0 runner-minutes; frontend ~7.0 runner-minutes.
The earlier failed publishing attempt is excluded.

Implemented for DEV:
- Existing npm/pip caches and cancellation retained; add pip caches for
  missing DEV image-test and frontend browser jobs. Narrow push-only
  ROADMAP.md exclusion; PR, manual and reusable checks remain full.
- Browser integration already performs its own build, so run it in
  parallel with unit/packaging. The release coordinator still gates on
  the entire validation workflow. The measured duplicate build was only
  ~6 seconds; defer cross-run artifact reuse and sharding until measured
  results justify complexity. Keep full Python/OS/browser coverage.
- Buildx GitHub Actions layer cache (DEV scope only, bounded export timeout,
  cache export failure non-fatal); allowlist Docker context inputs and
  move stable frontend wheel and setup layers before backend source.
  In-build npm/pip cache mounts do not imply persistent cross-run mounts;
  the external layer cache is the cross-run optimization. Base image
  pull remains enabled and UTC-day build arg refreshes package/security
  layers daily. Add Player Activity unit tests to DEV image checks.
- Preserve exact existing frontend pin (workflow-only frontend changes do
  not change application assets), API contract check, image smoke checks,
  version/revision verification and SHA plus rolling DEV tags; bounded
  retries for registry operations and verify matching published digests.
  Main/release workflows untouched. No runtime schema, world files, player
  data, backup files or plugin settings changes.
- Static workflow/YAML and shell validation before publication; actual
  Docker build, cache hit rates, full CI and DEV operator regression
  pending. Measure cold/warm runs before marking optimization accepted.
  Do not add third-party runners or reduce test coverage.

### First optimized runs — preliminary results (2026-12-30)

Measured from job logs, excluding initial queue time: frontend build/browser
elapsed time 369s -> 222s (~40% lower) with all coverage preserved. Frontend
runner time 421s -> 376s; backend runner time 1621s -> 1489s (includes
failed jobs, not a clean acceptance baseline). DEV publish 91s -> 139s on
the first cache-populating run; cache export succeeded, with ~30s spent on
cache preparation/export. DEV image verification and equal tag digests
passed. Warm-cache reuse and a completely green matrix remain pending.

Backend pre-commit detected the extra trailing newline in this roadmap;
Windows Python 3.11 hit a transient sharing violation while removing a
stopped recovered process's PID generation record. Correct EOF and add
bounded retries for Windows sharing/lock violations, checking PID and
creation time again on each attempt and propagating persistent or unrelated
errors. Regression tests simulate both PID-file locks and a replaced
identity. The focused process tests passed locally (19); native Windows and
warm-cache verification remain CI gates. No world/player/backup changes.
