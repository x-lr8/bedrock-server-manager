"""Read-only archive inspection and non-overwriting import of inactive worlds."""

import hashlib
import json
import os
import shutil
import stat
import struct
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from ...utils.threads import check_cancellation
from ..files import extract_archive, validate_archive
from . import file_manager as fm
from . import world_settings as ws
from .world_health import MAX_JSON, MAX_PACKS, _identity

MAX_ARCHIVE = 2 * 1024**3
MAX_EXPANDED = 8 * 1024**3
MAX_ENTRIES = 100_000


def _digest(stream, cancellation_event):
    stream.seek(0)
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(fm.CHUNK):
        check_cancellation(cancellation_event)
        size += len(chunk)
        if size > MAX_ARCHIVE:
            raise fm.FileManagerError("World archive exceeds 2 GiB.", 413)
        digest.update(chunk)
    stream.seek(0)
    return digest.hexdigest()


def _read_pack_json(archive, member):
    if member.file_size > MAX_JSON:
        raise ValueError("Pack JSON exceeds inspection limit")
    with archive.open(member) as stream:
        raw = stream.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON:
        raise ValueError("Pack JSON exceeds inspection limit")
    return json.loads(raw)


def _archive_pack_warnings(archive, files, prefix, kind, cancellation_event):
    """Check embedded manifest IDs/versions only; never infer licensing."""
    reference = files.get(prefix / f"world_{kind}_packs.json")
    if reference is None:
        return []
    try:
        entries = _read_pack_json(archive, reference)
        if not isinstance(entries, list) or len(entries) > MAX_PACKS:
            raise ValueError("Unsupported references")
        references = {_identity(entry, "pack_id") for entry in entries}
    except (ValueError, TypeError, KeyError, RecursionError, UnicodeError):
        return [f"{kind.title()} pack references could not be fully inspected."]
    if not references:
        return []
    manifests = [
        member
        for path, member in files.items()
        if path.is_relative_to(prefix / f"{kind}_packs")
        and path.name == "manifest.json"
    ]
    installed = set()
    incomplete = len(manifests) > MAX_PACKS
    for member in manifests[:MAX_PACKS]:
        check_cancellation(cancellation_event)
        try:
            installed.add(_identity(_read_pack_json(archive, member)["header"], "uuid"))
        except (ValueError, TypeError, KeyError, RecursionError, UnicodeError):
            incomplete = True
    warnings = []
    if incomplete:
        warnings.append(f"Some embedded {kind} manifests could not be inspected.")
    missing = sorted(references - installed)
    if missing:
        examples = ", ".join(
            f"{uuid} ({'.'.join(map(str, version))})" for uuid, version in missing[:5]
        )
        warnings.append(
            f"{kind.title()} pack references without a matching inspected embedded "
            f"manifest: {len(missing)} ({examples}"
            + (", additional references omitted" if len(missing) > 5 else "")
            + "). Check installed server packs before activating. Marketplace packs "
            "may be unavailable on self-hosted Bedrock Dedicated Server; "
            "missing manifests alone do not establish Marketplace origin."
        )
    warnings.append(
        f"{kind.title()} pack references present; target server dependencies "
        "and runtime compatibility are not verified."
    )
    return warnings


def _inspect(archive, cancellation_event):
    members = archive.infolist()
    total = sum(member.file_size for member in members)
    if len(members) > MAX_ENTRIES or total > MAX_EXPANDED:
        raise fm.FileManagerError("World archive exceeds the extraction limits.", 413)
    if any(
        len(member.filename) > 2048
        or len(PurePosixPath(member.filename.replace("\\", "/")).parts) > 32
        for member in members
    ):
        raise fm.FileManagerError("Archive paths exceed the supported limits.")
    validate_archive(archive)
    paths = {}
    folded = {}
    for member in members:
        check_cancellation(cancellation_event)
        path = PurePosixPath(member.filename.replace("\\", "/"))
        if not path.parts or any(
            part.endswith((" ", "."))
            or any(ord(c) < 32 or c in '<>"|?*' for c in part)
            or part.split(".")[0].upper()
            in {
                "CON",
                "PRN",
                "AUX",
                "NUL",
                *(f"COM{i}" for i in range(1, 10)),
                *(f"LPT{i}" for i in range(1, 10)),
            }
            for part in path.parts
        ):
            raise fm.FileManagerError("Unsupported archive path.")
        for parent in (path, *path.parents):
            key = str(parent).casefold()
            if folded.setdefault(key, str(parent)) != str(parent):
                raise fm.FileManagerError("Archive contains case-conflicting names.")
        kind = stat.S_IFMT(member.external_attr >> 16)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR) or member.flag_bits & 1:
            raise fm.FileManagerError("Linked, special or encrypted archive entry.")
        paths[path] = member
    files = {p: m for p, m in paths.items() if not m.is_dir()}
    candidates = [p.parent for p in files if p.name == "level.dat"]
    if len(candidates) != 1 or len(candidates[0].parts) > 1:
        raise fm.FileManagerError("Archive must contain exactly one Bedrock world.")
    prefix = candidates[0]
    if any(not p.is_relative_to(prefix) for p in paths):
        raise fm.FileManagerError("Archive contains files outside the world folder.")
    metadata = files[prefix / "level.dat"]
    if metadata.file_size > ws.LIMIT:
        raise fm.FileManagerError("World metadata is too large.")
    raw = archive.read(metadata)
    tags = ws._parse(raw)
    if prefix / "db/CURRENT" not in files or not any(
        p.parent == prefix / "db" and p.name.startswith("MANIFEST-") for p in files
    ):
        raise fm.FileManagerError("World is missing required LevelDB files.")
    current = files[prefix / "db/CURRENT"]
    if current.file_size > 256:
        raise fm.FileManagerError("Invalid LevelDB CURRENT file.")
    manifest = archive.read(current).decode("ascii").strip()
    if (
        not manifest.startswith("MANIFEST-")
        or not manifest[9:].isdigit()
        or prefix / "db" / manifest not in files
    ):
        raise fm.FileManagerError("LevelDB manifest referenced by CURRENT is missing.")

    def value(name, typ, fmt):
        field = tags.get((name,))
        if field is None or field[0] != typ:
            return None
        return struct.unpack_from(fmt, raw, field[1])[0]

    title = tags.get(("LevelName",))
    name = None
    if title and title[0] == 8:
        start = title[1] + 2
        end = title[2]
        name = raw[start:end].decode("utf-8", errors="replace")
    game_mode = value("GameType", 3, "<i")
    cheats = value("commandsEnabled", 1, "<B")
    creative_history = value("hasBeenLoadedInCreative", 1, "<B")
    flags = ws.experiment_state(raw)
    warnings = [
        "Archive structure checked; LevelDB integrity and player associations are not verified."
    ]
    if cheats or creative_history or game_mode == 1:
        warnings.append(
            "Creative mode or cheat history detected; achievements may be affected."
        )
    if any(flags.values()):
        warnings.append(
            "Experimental flags or history detected; achievements and compatibility may be affected."
        )
    packs = {}
    for kind in ("behavior", "resource"):
        packs[kind] = sum(
            p.is_relative_to(prefix / (kind + "_packs")) and p.name == "manifest.json"
            for p in files
        )
        warnings.extend(
            _archive_pack_warnings(archive, files, prefix, kind, cancellation_event)
        )
    seed = value("RandomSeed", 4, "<q")
    has_creative_history = None if creative_history is None else bool(creative_history)
    return prefix, {
        "world_name": name,
        "game_mode": game_mode,
        "difficulty": value("Difficulty", 3, "<i"),
        "seed": None if seed is None else str(seed),
        "expanded_size": total,
        "file_count": len(files),
        "experiments": flags,
        "cheats": None if cheats is None else bool(cheats),
        "creative_history": has_creative_history,
        "behavior_packs": packs["behavior"],
        "resource_packs": packs["resource"],
        "warnings": warnings,
    }


def _archive_error():
    return fm.FileManagerError("Invalid or unsupported Bedrock world archive.")


def inspect_archive(path, cancellation_event=None):
    path = Path(path)
    try:
        with (
            fm.directory(path.parent, ()) as fd,
            fm._read_file(fd, path.name) as stream,
        ):
            if os.fstat(stream.fileno()).st_size > MAX_ARCHIVE:
                raise fm.FileManagerError("World archive exceeds 2 GiB.", 413)
            revision = _digest(stream, cancellation_event)
            with ZipFile(stream) as archive:
                _, result = _inspect(archive, cancellation_event)
            if _digest(stream, cancellation_event) != revision:
                raise fm.FileManagerError("Archive changed during inspection.", 409)
            return {**result, "revision": revision}
    except (
        BadZipFile,
        ValueError,
        UnicodeError,
        struct.error,
        RuntimeError,
        NotImplementedError,
    ) as error:
        raise _archive_error() from error


def import_inactive(root, path, name, revision, cancellation_event=None):
    """Validate the same archive again, stage it, and publish a new directory."""
    ws.name_ok(name)
    folded_name = name.casefold()
    path = Path(path)
    try:
        with (
            fm.directory(path.parent, ()) as source_fd,
            fm._read_file(source_fd, path.name) as stream,
        ):
            if os.fstat(stream.fileno()).st_size > MAX_ARCHIVE:
                raise fm.FileManagerError("World archive exceeds 2 GiB.", 413)
            if _digest(stream, cancellation_event) != revision:
                raise fm.FileManagerError("Archive changed since preview.", 409)
            with ZipFile(stream) as archive:
                prefix, info = _inspect(archive, cancellation_event)
                with fm.directory(root, ()) as root_fd:
                    try:
                        os.mkdir("worlds", dir_fd=root_fd)
                    except FileExistsError:
                        pass
                parent = ws.worlds_root(root)
                with fm.directory(root, ("worlds",)) as worlds_fd:
                    existing = os.listdir(worlds_fd)
                    if any(item.casefold() == folded_name for item in existing):
                        raise fm.FileManagerError(
                            "A world folder with this name already exists.", 409
                        )
                    if shutil.disk_usage(parent).free < info["expanded_size"]:
                        raise fm.FileManagerError(
                            "Insufficient storage for world import.", 507
                        )
                    with tempfile.TemporaryDirectory(
                        prefix=".bsm-import-", dir=parent
                    ) as temp:
                        staging = Path(temp)
                        extract_archive(
                            archive, staging, cancellation_event=cancellation_event
                        )
                        if _digest(stream, cancellation_event) != revision:
                            raise fm.FileManagerError(
                                "Archive changed during import.", 409
                            )
                        check_cancellation(cancellation_event)
                        existing = os.listdir(worlds_fd)
                        if any(item.casefold() == folded_name for item in existing):
                            raise fm.FileManagerError(
                                "Destination appeared during import.", 409
                            )
                        # Exclusive reservation means an existing world is never replaced.
                        os.mkdir(name, dir_fd=worlds_fd)
                        try:
                            staged_world = staging.joinpath(*prefix.parts)
                            os.rename(staged_world, name, dst_dir_fd=worlds_fd)
                        except BaseException:
                            os.rmdir(name, dir_fd=worlds_fd)
                            raise
    except (
        BadZipFile,
        ValueError,
        UnicodeError,
        struct.error,
        RuntimeError,
        NotImplementedError,
    ) as error:
        raise _archive_error() from error
