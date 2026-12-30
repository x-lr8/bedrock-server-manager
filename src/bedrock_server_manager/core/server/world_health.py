"""On-demand, offline diagnostics. The native engine only opens a private copy."""

import json
import os
import re
import struct
from uuid import UUID

from ...utils.threads import check_cancellation
from . import file_manager as fm
from . import player_recovery as pr
from . import world_settings as ws

MAX_PACKS = 256
MAX_JSON = 256 * 1024


def _read(root, directories, filename, limit):
    with fm.directory(root, directories) as fd:
        with fm._read_file(fd, filename) as stream:
            data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Inspection limit exceeded")
    return data


def _json(root, directories, filename):
    try:
        return json.loads(_read(root, directories, filename, MAX_JSON))
    except RecursionError as error:
        raise ValueError("JSON nesting limit exceeded") from error


def _identity(value, id_field):
    if not isinstance(value, dict):
        raise ValueError("Invalid pack entry")
    version = value.get("version")
    if (
        not isinstance(version, list)
        or len(version) != 3
        or any(type(n) is not int or n < 0 or n > 2**31 - 1 for n in version)
    ):
        raise ValueError("Unsupported pack version")
    return str(UUID(str(value[id_field]))), tuple(version)


def _dependencies(entries):
    """Retain compact normalized data, not arbitrary manifest payloads."""
    results = []
    for dep in entries:
        if isinstance(dep, dict) and "uuid" in dep:
            try:
                results.append(("pack", _identity(dep, "uuid")))
            except (ValueError, KeyError, TypeError):
                results.append(("unsupported", None))
        elif isinstance(dep, dict) and isinstance(dep.get("module_name"), str):
            version = dep.get("version")
            if not isinstance(version, str):
                results.append(("unsupported", None))
            elif dep["module_name"] == "@minecraft/server" and "-beta" in version:
                results.append(("beta", None))
        else:
            results.append(("unsupported", None))
    return results


def _pack_checks(root, staged, flags, note, cancellation_event, missing_packs=None):
    """Check explicit UUID/version references, not runtime compatibility."""
    installed = {}
    references = []
    incomplete = False
    references_complete = True
    for kind in ("behavior", "resource"):
        folder = kind + "_packs"
        try:
            data = _json(staged, (), f"world_{folder}.json")
            if not isinstance(data, list) or len(data) > MAX_PACKS:
                raise ValueError("Invalid pack list")
            references.extend([(kind, _identity(entry, "pack_id")) for entry in data])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, fm.FileManagerError):
            note("warning", f"{kind} pack references could not be fully read.")
            references_complete = False
            incomplete = True
        # BDS supports world-local and server-level packs. Never follow links.
        for parent in (staged, root):
            try:
                with fm.directory(parent, (folder,)) as fd:
                    names = os.listdir(fd)
                if len(names) > MAX_PACKS:
                    raise ValueError("Too many pack entries")
                for name in names:
                    check_cancellation(cancellation_event)
                    try:
                        manifest = _json(parent, (folder, name), "manifest.json")
                        identity = _identity(manifest["header"], "uuid")
                        dependencies = manifest.get("dependencies", [])
                        if (
                            not isinstance(dependencies, list)
                            or len(dependencies) > MAX_PACKS
                        ):
                            raise ValueError("Invalid dependencies")
                        installed.setdefault((kind, identity), []).append(
                            _dependencies(dependencies)
                        )
                    except FileNotFoundError:
                        # Non-pack folders and files may be present.
                        incomplete = True
                    except (
                        OSError,
                        ValueError,
                        KeyError,
                        TypeError,
                        fm.FileManagerError,
                    ):
                        incomplete = True
            except FileNotFoundError:
                pass
            except (OSError, ValueError, fm.FileManagerError):
                incomplete = True
    if incomplete:
        note(
            "warning",
            "Some pack manifests or references were unreadable or unsupported; pack results may be incomplete.",
        )
    installed_ids = {identity for _, identity in installed}
    for kind, identity in references:
        check_cancellation(cancellation_event)
        label = f"{kind} pack {identity[0]} version {'.'.join(map(str, identity[1]))}"
        matches = installed.get((kind, identity), [])
        if not matches:
            note("warning", f"No matching local manifest found for {label}.")
            if missing_packs is not None and not incomplete:
                entry = {
                    "kind": kind,
                    "pack_id": identity[0],
                    "version": list(identity[1]),
                }
                if entry not in missing_packs:
                    missing_packs.append(entry)
            continue
        if len(matches) > 1:
            note(
                "warning",
                f"Multiple matching manifests found for {label}; dependencies are ambiguous.",
            )
            continue
        for category, required in matches[0]:
            if category == "unsupported":
                note("warning", f"Unsupported dependency entry in {label}.")
            elif category == "pack" and required not in installed_ids:
                note(
                    "warning",
                    f"No matching manifest for dependency {required[0]} of {label}.",
                )
            elif category == "beta" and not flags.get("gametest"):
                note(
                    "warning",
                    f"{label} requests beta scripting APIs but Beta APIs is not recorded as enabled.",
                )
    return len(references) if references_complete else None


def _player_checks(records, accounts, note):
    summaries = [
        pr._summary(
            key,
            value,
            [
                account.decode("ascii")
                for account, target in accounts.items()
                if target == key
            ],
        )
        for key, value in sorted(records.items())
    ]
    missing = sum(target not in records for target in accounts.values())
    if missing:
        note(
            "warning",
            f"{missing} recognized identity reference(s) point to missing server player records.",
        )
    local = next((r for r in summaries if r["kind"] == "local"), None)
    if local:
        note(
            "info",
            "A local-player record exists. This is normal in imported worlds and does not identify a multiplayer account.",
        )
    for record in summaries:
        label = record["key"]
        if record["kind"] == "server" and not record["accounts"]:
            note(
                "warning",
                f"{label}: no recognized identity reference points to this record.",
            )
        elif record["kind"] == "server" and len(record["accounts"]) > 1:
            note(
                "info",
                f"{label}: multiple identity references; verify the account before recovery.",
            )
        if not record["supported"]:
            note(
                "warning",
                f"{label}: unsupported or incomplete player data; values cannot be assessed.",
            )
            continue
        if (
            record["level"] is None
            or record["progress"] is None
            or record["position"] is None
        ):
            note("warning", f"{label}: some gameplay fields could not be interpreted.")
        if (
            local
            and local["supported"]
            and record["kind"] == "server"
            and record["accounts"]
            and record["level"] == 0
            and isinstance(local["level"], int)
            and local["level"] > 0
            and not record["inventory"]
            and local["inventory"]
        ):
            note(
                "info",
                f"{label}: empty recorded inventory and zero XP level differ from the local record. This may be normal; verify identity and gameplay before considering recovery.",
            )
    return summaries


def inspect(root, name, cancellation_event=None):
    """Read one stopped world; never write original files, backups or properties."""
    findings = []
    omitted = 0

    def note(severity, message):
        nonlocal omitted
        if len(findings) < 200:
            findings.append({"severity": severity, "message": message})
        else:
            omitted += 1

    metadata = "unavailable"
    database = "unavailable"
    flags = {}
    records = []
    references = None
    missing_packs = []
    with pr._stage(root, name, cancellation_event) as (original, staged, revision):
        try:
            raw = _read(staged, (), "level.dat", ws.LIMIT)
            tags = ws._parse(raw)
            flags = ws.experiment_state(raw)
            metadata = "readable"
            for field, label in (
                ("commandsEnabled", "Cheats enabled"),
                ("hasBeenLoadedInCreative", "Creative history"),
            ):
                tag = tags.get((field,))
                if tag and tag[0] == 1 and raw[tag[1]] == 1:
                    note(
                        "info",
                        f"{label} recorded; achievement eligibility is not guaranteed.",
                    )
            mode = tags.get(("GameType",))
            if mode and mode[0] == 3 and struct.unpack_from("<i", raw, mode[1])[0] == 1:
                note("info", "Creative game mode recorded.")
            if any(flags.values()):
                note(
                    "info",
                    "Experiment flags or history recorded; compatibility and achievements may be affected.",
                )
        except (OSError, ValueError, struct.error, fm.FileManagerError):
            note("warning", "level.dat could not be safely interpreted.")
        references = _pack_checks(
            root, staged, flags, note, cancellation_event, missing_packs
        )
        try:
            current = _read(staged, ("db",), "CURRENT", 256).decode("ascii").strip()
            if not re.fullmatch(r"MANIFEST-[0-9]+", current):
                raise ValueError("Invalid CURRENT")
            with fm.directory(staged, ("db",)) as fd:
                with fm._read_file(fd, current):
                    pass
        except (OSError, ValueError, fm.FileManagerError):
            note(
                "warning",
                "LevelDB CURRENT or its referenced manifest is missing or invalid. Database was not opened.",
            )
        else:
            try:
                with pr._database(staged / "db") as db:
                    values, accounts = pr._records(db, cancellation_event)
                    records = _player_checks(values, accounts, note)
                database = "player_records_readable"
            except fm.FileManagerError as error:
                note("warning", str(error))
        if pr._tree_revision(original, cancellation_event)[0] != revision:
            raise fm.FileManagerError(
                "Original world changed during diagnostics. Inspect again.", 409
            )
    return {
        "world": name,
        "revision": revision,
        "metadata": metadata,
        "database": database,
        "pack_references": references,
        "missing_packs": missing_packs,
        "records": records,
        "findings": findings,
        "omitted_findings": omitted,
    }


def copy_without_missing_packs(
    root, name, destination, revision, reviewed, cancellation_event=None
):
    """Stage an unchanged world and remove only explicitly reviewed missing references."""
    ws.name_ok(destination)
    if ws.exists_name(root, destination):
        raise fm.FileManagerError("A world folder with this name already exists.", 409)
    with pr._stage(root, name, cancellation_event, revision) as (
        original,
        staged,
        before,
    ):
        missing = []
        _pack_checks(root, staged, {}, lambda *_: None, cancellation_event, missing)
        if not missing or missing != reviewed:
            raise fm.FileManagerError(
                "Missing pack findings changed or are incomplete. Run diagnostics again.",
                409,
            )
        for kind in ("behavior", "resource"):
            selected = {
                (entry["pack_id"], tuple(entry["version"]))
                for entry in reviewed
                if entry["kind"] == kind
            }
            if not selected:
                continue
            filename = f"world_{kind}_packs.json"
            entries = _json(staged, (), filename)
            kept = [
                entry
                for entry in entries
                if _identity(entry, "pack_id") not in selected
            ]
            # Private staging only; the source world and all DB bytes remain untouched.
            (staged / filename).write_text(
                json.dumps(kept, indent=2) + "\n", encoding="utf-8"
            )
        if pr._tree_revision(original, cancellation_event)[0] != before:
            raise fm.FileManagerError("Original world changed during cleanup.", 409)
        check_cancellation(cancellation_event)
        with fm.directory(root, ("worlds",)) as fd:
            if ws.exists_name(root, destination):
                raise fm.FileManagerError("Destination appeared during cleanup.", 409)
            os.mkdir(destination, dir_fd=fd)
            try:
                os.rename(staged, destination, dst_dir_fd=fd)
            except BaseException:
                os.rmdir(destination, dir_fd=fd)
                raise
