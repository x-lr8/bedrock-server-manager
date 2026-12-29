"""Conservative world directory operations and lossless Bedrock level.dat edits."""

import hashlib
import io
import os
import re
import stat
import struct
import tempfile
from pathlib import Path

from ...backups.server import copy_source
from . import file_manager as fm

LIMIT = 1024 * 1024
FLAGS = {
    "gametest": "Beta APIs",
    "upcoming_creator_features": "Upcoming Creator Features",
    "experimental_creator_cameras": "Experimental Creator Camera Features",
}
HISTORY = ("experiments_ever_used", "saved_with_toggled_experiments")


def name_ok(name):
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9_ -]{1,80}", name)
        or name != name.strip()
        or name in {".", ".."}
        or name.upper().split(".")[0]
        in {
            "CON",
            "PRN",
            "AUX",
            "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }
        or fm.protected_name(name)
    ):
        raise fm.FileManagerError(
            "Use a safe world folder name (letters, numbers, spaces, hyphens, underscores)."
        )
    return name


def worlds_root(root):
    with fm.directory(root, ("worlds",)):
        pass
    return Path(root) / "worlds"


def exists_name(root, name):
    # Case-insensitive collision checks also protect a future move to Windows.
    try:
        return any(
            p.name.casefold() == name.casefold() for p in worlds_root(root).iterdir()
        )
    except FileNotFoundError:
        return False


def valid_world(root, name):
    try:
        name_ok(name)
        with fm.directory(root, ("worlds", name)) as fd:
            with fm._read_file(fd, "level.dat"):
                pass
            info = fm._info(fd, "db")
            return stat.S_ISDIR(info.st_mode)
    except (OSError, fm.FileManagerError):
        return False


def list_worlds(root):
    try:
        folder = worlds_root(root)
    except FileNotFoundError:
        return []
    results = []
    for p in sorted(folder.iterdir(), key=lambda x: x.name.casefold()):
        if not valid_world(root, p.name):
            continue
        size = 0
        for directory, dirs, files in os.walk(p, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(directory) / d).is_symlink()]
            for f in files:
                try:
                    info = (Path(directory) / f).lstat()
                    if stat.S_ISREG(info.st_mode):
                        size += info.st_size
                except FileNotFoundError:
                    continue
        results.append({"name": p.name, "size": size})
    return results


def copy_world(root, source, destination, cancellation_event=None):
    """Publish a complete copy before switching; never remove the original."""
    name_ok(destination)
    if not valid_world(root, source):
        raise fm.FileManagerError("Active world is missing or unsafe.", 409)
    if exists_name(root, destination):
        raise fm.FileManagerError("A world folder with this name already exists.", 409)
    parent = worlds_root(root)
    with tempfile.TemporaryDirectory(prefix=".bsm-world-", dir=parent) as temp:
        staged = Path(temp) / "world"
        copy_source(parent / source, staged, cancellation_event)
        if exists_name(root, destination):
            raise fm.FileManagerError("Destination appeared during copy.", 409)
        # Source remains intact; no mutation of level.dat or db.
        staged.rename(parent / destination)


def _parse(raw):
    """Bounded little-endian NBT scanner. Track offsets without re-encoding tags."""
    if len(raw) < 12 or len(raw) > LIMIT:
        raise ValueError("Invalid level.dat size")
    version, size = struct.unpack_from("<II", raw)
    if version not in range(1, 11) or size != len(raw) - 8:
        raise ValueError("Unsupported level.dat header")
    pos = 8
    tags = {}
    count = 0

    def take(n):
        nonlocal pos
        if n < 0 or n > len(raw) - pos:
            raise ValueError("Truncated NBT")
        start = pos
        pos += n
        return raw[start:pos]

    def number(fmt):
        return struct.unpack("<" + fmt, take(struct.calcsize("<" + fmt)))[0]

    def text():
        return take(number("H")).decode("utf-8")

    def payload(kind, path, depth):
        nonlocal count
        count += 1
        if depth > 64 or count > 100000:
            raise ValueError("NBT complexity limit")
        start = pos
        if kind in (1, 2, 3, 4, 5, 6):
            take({1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}[kind])
        elif kind == 8:
            take(number("H"))
        elif kind in (7, 11, 12):
            take(number("i") * {7: 1, 11: 4, 12: 8}[kind])
        elif kind == 9:
            child, n = number("B"), number("i")
            if n < 0 or n > 100000 or (n and child == 0):
                raise ValueError("Invalid list")
            for i in range(n):
                payload(child, path + (i,), depth + 1)
        elif kind == 10:
            seen = set()
            while child := number("B"):
                key = text()
                if key in seen:
                    raise ValueError("Duplicate NBT tag")
                seen.add(key)
                payload(child, path + (key,), depth + 1)
        else:
            raise ValueError("Unknown NBT tag")
        tags[path] = (kind, start, pos)

    if number("B") != 10:
        raise ValueError("Invalid root")
    text()
    payload(10, (), 0)
    if pos != len(raw):
        raise ValueError("Unexpected trailing NBT")
    if ("experiments",) in tags and tags[("experiments",)][0] != 10:
        raise ValueError("Invalid experiments compound")
    return tags


def experiment_state(raw):
    tags = _parse(raw)
    values = {}
    for path, (kind, start, _) in tags.items():
        if len(path) == 2 and path[0] == "experiments":
            if path[1] in (*FLAGS, *HISTORY) and (
                kind != 1 or raw[start] not in (0, 1)
            ):
                raise ValueError("Invalid known experiment flag")
            if kind == 1 and raw[start] in (0, 1):
                values[path[1]] = bool(raw[start])
    return values


def _byte_tag(key, value):
    name = key.encode("utf-8")
    return b"\x01" + struct.pack("<H", len(name)) + name + bytes([value])


def edit_experiments(raw, changes):
    tags = _parse(raw)
    if not changes or not set(changes) <= FLAGS.keys():
        raise ValueError("Unsupported experiment")
    values = experiment_state(raw)
    if all(values.get(k, False) == v for k, v in changes.items()):
        return raw
    updated = dict(changes)
    if any(changes.values()) or any(values.get(key, False) for key in FLAGS):
        updated.update({key: True for key in HISTORY})
    output = bytearray(raw)
    missing = b""
    for key, value in updated.items():
        tag = tags.get(("experiments", key))
        if tag is None:
            missing += _byte_tag(key, int(value))
        else:
            kind, start, _ = tag
            if kind != 1 or raw[start] not in (0, 1):
                raise ValueError("Unexpected experiment tag type")
            output[start] = int(value)
    if missing:
        compound = tags.get(("experiments",))
        if compound:
            at = compound[2] - 1
            output[at:at] = missing
        else:
            name = b"experiments"
            at = tags[()][2] - 1
            output[at:at] = (
                b"\x0a" + struct.pack("<H", len(name)) + name + missing + b"\x00"
            )
    struct.pack_into("<I", output, 4, len(output) - 8)
    result = bytes(output)
    verified = experiment_state(result)
    if any(verified.get(key) != value for key, value in updated.items()):
        raise ValueError("Experiment verification failed")
    return result


def read_experiments(root, name):
    name_ok(name)
    with (
        fm.directory(root, ("worlds", name)) as fd,
        fm._read_file(fd, "level.dat") as stream,
    ):
        raw = stream.read(LIMIT + 1)
    try:
        flags = experiment_state(raw)
    except (ValueError, UnicodeError, struct.error) as error:
        raise fm.FileManagerError(
            "Cannot safely parse this level.dat format.", 409
        ) from error
    return {
        "flags": flags,
        "supported": FLAGS,
        "revision": hashlib.sha256(raw).hexdigest(),
    }


def write_experiments(root, name, revision, changes):
    name_ok(name)
    with fm.directory(root, ("worlds", name)) as fd:
        with fm._read_file(fd, "level.dat") as stream:
            raw = stream.read(LIMIT + 1)
            mode = os.fstat(stream.fileno()).st_mode
        if hashlib.sha256(raw).hexdigest() != revision:
            raise fm.FileManagerError(
                "World metadata changed; refresh before saving.", 409
            )
        try:
            updated = edit_experiments(raw, changes)
        except (ValueError, UnicodeError, struct.error) as error:
            raise fm.FileManagerError(
                "Cannot safely edit this level.dat or experiment.", 409
            ) from error
        if raw != updated:
            fm._publish(
                fd, "level.dat", io.BytesIO(updated), LIMIT, replace=True, mode=mode
            )
        return {
            "flags": experiment_state(updated),
            "supported": FLAGS,
            "revision": hashlib.sha256(updated).hexdigest(),
        }
