"""Offline Bedrock player inspection and recovery into a new inactive world."""

import hashlib
import math
import os
import re
import shutil
import stat
import struct
import tempfile
from contextlib import contextmanager
from pathlib import Path

from ...backups.server import copy_source
from ...utils.threads import check_cancellation
from . import file_manager as fm
from . import world_settings as ws

LOCAL = b"~local_player"
SERVER_PREFIX = b"player_server_"
MAX_WORLD = 8 * 1024**3
MAX_FILES = 100_000
MAX_RECORDS = 500
MAX_KEYS = 5_000_000
# Deliberately exclude UniqueID, abilities, permissions, mode and unknown tags.
FIELDS = {
    "Inventory": 9,
    "Armor": 9,
    "Offhand": 9,
    "Mainhand": 9,
    "EnderChestInventory": 9,
    "SelectedInventorySlot": 3,
    "PlayerLevel": 3,
    "PlayerLevelProgress": 5,
    "EnchantmentSeed": 3,
    "Pos": 9,
    "Rotation": 9,
    "DimensionId": 3,
}
REQUIRED = {"Inventory", "PlayerLevel", "PlayerLevelProgress", "Pos", "DimensionId"}


@contextmanager
def _database(path):
    # Native engine is optional outside the supported Docker deployment.
    try:
        from leveldb import CompressionType, LevelDB
    except (ImportError, OSError) as error:
        raise fm.FileManagerError(
            "Bedrock player recovery engine is unavailable on this installation.", 503
        ) from error
    try:
        db = LevelDB(str(path), False, CompressionType.ZlibRawCompression)
        try:
            yield db
        finally:
            db.close()
    except RuntimeError as error:
        raise fm.FileManagerError(
            "The copied Bedrock database could not be opened or read safely.", 409
        ) from error


def _tags(value):
    # The world NBT scanner tracks byte offsets and never re-encodes unknown tags.
    # Player compounds have the same little-endian NBT format without a level.dat header.
    if len(value) > ws.LIMIT - 8:
        raise fm.FileManagerError("Player record exceeds the inspection limit.", 413)
    raw = struct.pack("<II", 10, len(value)) + value
    try:
        return raw, ws._parse(raw)
    except (ValueError, UnicodeError, struct.error) as error:
        raise fm.FileManagerError(
            "Unsupported player record NBT format.", 409
        ) from error


def _string(raw, tags, name):
    tag = tags.get((name,))
    if not tag or tag[0] != 8:
        return None
    return raw[slice(tag[1] + 2, tag[2])].decode("utf-8", errors="replace")


def _number(raw, tags, path):
    field = tags.get(path)
    formats = {1: "<b", 2: "<h", 3: "<i", 4: "<q", 5: "<f", 6: "<d"}
    if not field or field[0] not in formats:
        return None
    value = struct.unpack_from(formats[field[0]], raw, field[1])[0]
    return value if math.isfinite(value) else None


def _vector(raw, tags, name, count):
    field = tags.get((name,))
    if not field or field[0] != 9:
        return None
    size = struct.unpack_from("<i", raw, field[1] + 1)[0]
    if size != count:
        return None
    values = [_number(raw, tags, (name, i)) for i in range(count)]
    return values if all(value is not None for value in values) else None


def _items(raw, tags, name):
    items = []
    for path, field in tags.items():
        if len(path) != 3 or path[0] != name or path[2] != "Name" or field[0] != 8:
            continue
        item = raw[slice(field[1] + 2, field[2])].decode("utf-8", errors="replace")
        count = _number(raw, tags, (name, path[1], "Count"))
        if item and item != "minecraft:air" and isinstance(count, int) and count > 0:
            # Only expose a slot recorded by NBT; list order is not slot identity.
            slot = _number(raw, tags, (name, path[1], "Slot"))
            items.append(
                {
                    "name": item[:160],
                    "count": count,
                    "slot": (
                        slot if isinstance(slot, int) and 0 <= slot <= 255 else None
                    ),
                }
            )
    return items[:100]


def _summary(key, value, accounts):
    record = {
        "key": key.decode("ascii"),
        "kind": "local" if key == LOCAL else "server",
        "accounts": accounts,
        "supported": False,
    }
    try:
        raw, tags = _tags(value)
    except fm.FileManagerError:
        return record
    fields = {
        name for name, kind in FIELDS.items() if tags.get((name,), (0,))[0] == kind
    }
    health = None
    for path, field in tags.items():
        if len(path) == 3 and path[0] == "Attributes" and path[2] == "Name":
            if field[0] == 8:
                label = raw[slice(field[1] + 2, field[2])]
                if label == b"minecraft:health":
                    health = _number(raw, tags, (path[0], path[1], "Current"))
    if not REQUIRED <= fields:
        return record
    record.update(
        supported=True,
        level=_number(raw, tags, ("PlayerLevel",)),
        progress=_number(raw, tags, ("PlayerLevelProgress",)),
        position=_vector(raw, tags, "Pos", 3),
        dimension=_number(raw, tags, ("DimensionId",)),
        health=health,
        inventory=_items(raw, tags, "Inventory"),
        armor=_items(raw, tags, "Armor"),
        ender_chest=_items(raw, tags, "EnderChestInventory"),
    )
    return record


def _valid_key(key):
    return bool(re.fullmatch(rb"player_(?:server_)?[A-Za-z0-9_-]{1,100}", key))


def _records(db, cancellation_event):
    records = {}
    accounts = {}
    try:
        records[LOCAL] = db.get(LOCAL)
    except KeyError:
        pass
    for index, (key, value) in enumerate(db.iterate(b"player_", b"player`")):
        check_cancellation(cancellation_event)
        if index + int(LOCAL in records) >= MAX_RECORDS:
            raise fm.FileManagerError("Too many player records to inspect safely.", 413)
        if not _valid_key(key):
            continue
        if key.startswith(SERVER_PREFIX):
            records[key] = value
        else:
            try:
                raw, tags = _tags(value)
                linked = _string(raw, tags, "ServerId")
                if linked and linked.isascii():
                    linked_key = linked.encode("ascii")
                    if linked_key.startswith(SERVER_PREFIX) and _valid_key(linked_key):
                        accounts[key] = linked_key
            except fm.FileManagerError:
                continue
    return records, accounts


def _merge(source, destination):
    source_raw, source_tags = _tags(source)
    target_raw, target_tags = _tags(destination)
    edits = []
    for name, kind in FIELDS.items():
        src = source_tags.get((name,))
        dst = target_tags.get((name,))
        if src is None or dst is None or src[0] != kind or dst[0] != kind:
            if name in REQUIRED:
                raise fm.FileManagerError(
                    "Required player fields are unsupported.", 409
                )
            continue
        # Copy the payload only, retaining all of the destination's tag headers.
        edits.append((dst[1], dst[2], source_raw[slice(src[1], src[2])]))
    updated = bytearray(target_raw)
    for start, end, value in sorted(edits, reverse=True):
        updated[start:end] = value
    result = bytes(updated[8:])
    _tags(result)
    return result


def _tree_revision(path, cancellation_event, *, exclude_db=False):
    """Hash file names and bytes, reject special files, and bound the copy size."""
    digest = hashlib.sha256()
    count = size = 0

    def fail(error):
        raise error

    for directory, dirs, files in os.walk(path, followlinks=False, onerror=fail):
        dirs.sort()
        if exclude_db and Path(directory) == path and "db" in dirs:
            dirs.remove("db")
        for name in dirs:
            if not stat.S_ISDIR((Path(directory) / name).lstat().st_mode):
                raise fm.FileManagerError("World contains an unsafe directory.", 409)
        for name in sorted(files):
            check_cancellation(cancellation_event)
            item = Path(directory) / name
            info = item.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise fm.FileManagerError("World contains an unsafe file.", 409)
            count += 1
            size += info.st_size
            if count > MAX_FILES or size > MAX_WORLD:
                raise fm.FileManagerError("World exceeds recovery size limits.", 413)
            relative = item.relative_to(path).as_posix().encode("utf-8")
            digest.update(struct.pack("<IQ", len(relative), info.st_size))
            digest.update(relative)
            fd = os.open(item, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before != info:
                    raise fm.FileManagerError("World changed during inspection.", 409)
                while chunk := stream.read(1024 * 1024):
                    check_cancellation(cancellation_event)
                    digest.update(chunk)
                after = os.fstat(stream.fileno())
                if (before.st_size, before.st_mtime_ns) != (
                    after.st_size,
                    after.st_mtime_ns,
                ):
                    raise fm.FileManagerError("World changed during inspection.", 409)
    return digest.hexdigest(), size


def _logical_digest(db, excluded, cancellation_event):
    digest = hashlib.sha256()
    count = 0
    for key, value in db.iterate():
        check_cancellation(cancellation_event)
        count += 1
        if count > MAX_KEYS:
            raise fm.FileManagerError("World exceeds recovery database limits.", 413)
        if key != excluded:
            digest.update(struct.pack("<QQ", len(key), len(value)))
            digest.update(key)
            digest.update(value)
    return digest.hexdigest()


@contextmanager
def _stage(root, name, cancellation_event, revision=None):
    if not ws.valid_world(root, name):
        raise fm.FileManagerError("Active world is missing or unsafe.", 409)
    parent = ws.worlds_root(root)
    original = parent / name
    before, size = _tree_revision(original, cancellation_event)
    if revision is not None and before != revision:
        raise fm.FileManagerError("World changed since preview. Inspect again.", 409)
    if shutil.disk_usage(parent).free < size * 2 + 64 * 1024**2:
        raise fm.FileManagerError("Insufficient storage for a recovery copy.", 507)
    with tempfile.TemporaryDirectory(prefix=".bsm-player-", dir=parent) as temp:
        staged = Path(temp) / "world"
        copy_source(original, staged, cancellation_event)
        if _tree_revision(staged, cancellation_event)[0] != before:
            raise fm.FileManagerError("World changed during the copy.", 409)
        if _tree_revision(original, cancellation_event)[0] != before:
            raise fm.FileManagerError("Original world changed during the copy.", 409)
        yield original, staged, before


def inspect(root, name, cancellation_event=None):
    """Open only a private temporary copy; never open the original LevelDB."""
    with _stage(root, name, cancellation_event) as (_, staged, revision):
        with _database(staged / "db") as db:
            records, accounts = _records(db, cancellation_event)
            summaries = [
                _summary(
                    key,
                    value,
                    [
                        account.decode("ascii")
                        for account, dest in accounts.items()
                        if dest == key
                    ],
                )
                for key, value in sorted(
                    records.items(), key=lambda entry: (entry[0] != LOCAL, entry[0])
                )
            ]
        return {"revision": revision, "records": summaries}


def recover(root, name, destination, target, revision, cancellation_event=None):
    """Change exactly one existing player value in a new copy; never activate it."""
    ws.name_ok(destination)
    key = target.encode("ascii", errors="strict") if target.isascii() else b""
    if not key.startswith(SERVER_PREFIX) or not _valid_key(key):
        raise fm.FileManagerError("Choose an existing linked server player.", 409)
    if ws.exists_name(root, destination):
        raise fm.FileManagerError("A world folder with this name already exists.", 409)
    with _stage(root, name, cancellation_event, revision) as (original, staged, before):
        with _database(staged / "db") as db:
            records, accounts = _records(db, cancellation_event)
            if (
                LOCAL not in records
                or key not in records
                or key not in accounts.values()
            ):
                raise fm.FileManagerError(
                    "Local or linked destination record is unavailable.", 409
                )
            merged = _merge(records[LOCAL], records[key])
            other_keys = _logical_digest(db, key, cancellation_event)
            db.put(key, merged)
        # Reopen and prove that every other visible key/value is unchanged.
        with _database(staged / "db") as db:
            if (
                db.get(key) != merged
                or _logical_digest(db, key, cancellation_event) != other_keys
            ):
                raise fm.FileManagerError(
                    "Recovery verification failed; copy discarded.", 409
                )
        if _tree_revision(original, cancellation_event)[0] != before:
            raise fm.FileManagerError("Original world changed during recovery.", 409)
        # Check all non-database files as well, including level.dat and pack references.
        if _tree_revision(
            original, cancellation_event, exclude_db=True
        ) != _tree_revision(staged, cancellation_event, exclude_db=True):
            raise fm.FileManagerError("Non-database world files changed.", 409)
        check_cancellation(cancellation_event)
        with fm.directory(root, ("worlds",)) as fd:
            if ws.exists_name(root, destination):
                raise fm.FileManagerError("Destination appeared during recovery.", 409)
            os.mkdir(destination, dir_fd=fd)
            try:
                os.rename(staged, destination, dst_dir_fd=fd)
            except BaseException:
                os.rmdir(destination, dir_fd=fd)
                raise
