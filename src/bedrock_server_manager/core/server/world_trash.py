"""Reversible world trash and confined, explicit permanent removal."""

import os
import re
import shutil
import stat
import uuid
from contextlib import suppress
from pathlib import Path

from . import file_manager as fm
from . import world_settings as ws

TRASH = ".bsm-world-trash"
PURGING = ".purging"


def _archive_id(value):
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise fm.FileManagerError("Invalid world trash entry.")
    return value


def _inactive(name, active):
    ws.name_ok(name)
    if name.casefold() == active.casefold():
        raise fm.FileManagerError("The active world is protected.", 409)


def _valid_directory(root, parts):
    with fm.directory(root, parts) as fd:
        with fm._read_file(fd, "level.dat"):
            pass
        if not stat.S_ISDIR(fm._info(fd, "db").st_mode):
            raise fm.FileManagerError("World database is missing or unsafe.", 409)


def _mounted_paths():
    """Linux mount table also identifies same-device bind mounts."""
    try:
        return [
            Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4]))
            for line in Path("/proc/self/mountinfo").read_text().splitlines()
        ]
    except (OSError, IndexError, ValueError) as error:
        raise fm.FileManagerError(
            "Cannot verify mounted filesystem boundaries.", 501
        ) from error


def _inspect_tree(root, token, name, mounts):
    path = Path(root).resolve() / "worlds" / TRASH / token / name
    if any(
        mount in {path, path.parent, path.parent.parent} or path in mount.parents
        for mount in mounts
    ):
        raise fm.FileManagerError(
            "Mounted filesystems cannot be permanently deleted.", 409
        )
    total = 0
    with fm.directory(root, ("worlds", TRASH, token, name)) as world:
        device = os.fstat(world).st_dev

        def fail(error):
            raise error

        for _, dirs, files, fd in os.fwalk(
            ".", dir_fd=world, follow_symlinks=False, onerror=fail
        ):
            for child in dirs + files:
                info = fm._info(fd, child)
                if info.st_dev != device or not (
                    stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)
                ):
                    raise fm.FileManagerError(
                        "Linked, mounted or special files prevent permanent deletion.",
                        409,
                    )
                if stat.S_ISREG(info.st_mode):
                    total += info.st_size
    return total


def _entry_view(root, token, name, mounts):
    with fm.directory(root, ("worlds", TRASH, token, name)):
        pass
    try:
        _valid_directory(root, ("worlds", TRASH, token, name))
        with fm.directory(root, ("worlds", TRASH, token)) as entry:
            restorable = PURGING not in os.listdir(entry)
    except (OSError, fm.FileManagerError):
        # Failed partial purges must remain visible and retryable.
        restorable = False
    try:
        size = _inspect_tree(root, token, name, mounts) if mounts is not None else None
    except (OSError, fm.FileManagerError):
        size = None
    return {
        "archive_id": token,
        "name": name,
        "size": size,
        "restorable": restorable,
        "purgeable": size is not None,
    }


def _mounts_or_none():
    try:
        return _mounted_paths()
    except fm.FileManagerError:
        return None


def list_trash(root):
    try:
        with fm.directory(root, ("worlds", TRASH)) as trash:
            result = []
            mounts = _mounts_or_none()
            for token in sorted(os.listdir(trash)):
                if not re.fullmatch(r"[0-9a-f]{32}", token):
                    continue
                try:
                    with fm.directory(root, ("worlds", TRASH, token)) as entry:
                        names = [name for name in os.listdir(entry) if name != PURGING]
                        if len(names) != 1:
                            continue
                        name = ws.name_ok(names[0])
                        result.append(_entry_view(root, token, name, mounts))
                except (OSError, fm.FileManagerError):
                    continue
            return result
    except FileNotFoundError:
        return []


def archive_world(root, name, active):
    _inactive(name, active)
    _valid_directory(root, ("worlds", name))
    with fm.directory(root, ("worlds",)) as worlds:
        try:
            os.mkdir(TRASH, mode=0o700, dir_fd=worlds)
        except FileExistsError:
            pass
        with fm.directory(root, ("worlds", TRASH)) as trash:
            token = uuid.uuid4().hex
            os.mkdir(token, mode=0o700, dir_fd=trash)
            try:
                with fm.directory(root, ("worlds", TRASH, token)) as entry:
                    # Same-filesystem atomic rename of the whole directory.
                    os.rename(name, name, src_dir_fd=worlds, dst_dir_fd=entry)
            except OSError:
                with suppress(OSError):
                    os.rmdir(token, dir_fd=trash)
                raise
    return _entry_view(root, token, name, _mounts_or_none())


def restore_world(root, token, name, active):
    _inactive(name, active)
    _archive_id(token)
    if ws.exists_name(root, name):
        raise fm.FileManagerError("A world folder with this name already exists.", 409)
    _valid_directory(root, ("worlds", TRASH, token, name))
    with (
        fm.directory(root, ("worlds",)) as worlds,
        fm.directory(root, ("worlds", TRASH)) as trash,
        fm.directory(root, ("worlds", TRASH, token)) as entry,
    ):
        if PURGING in os.listdir(entry):
            raise fm.FileManagerError(
                "Incomplete permanent deletion cannot be restored.", 409
            )
        # Reserve the destination exclusively; never replace an existing world.
        os.mkdir(name, dir_fd=worlds)
        try:
            os.rename(name, name, src_dir_fd=entry, dst_dir_fd=worlds)
        except OSError:
            with suppress(OSError):
                os.rmdir(name, dir_fd=worlds)
            raise
        # Only the now-empty identifier directory may be removed.
        with suppress(OSError):
            os.rmdir(token, dir_fd=trash)
    return {"archive_id": token, "name": name}


def purge_worlds(root, entries, active, empty, backup_root=None):
    """Delete reviewed archive IDs only, preflighting all entries before writes."""
    if not shutil.rmtree.avoids_symlink_attacks:
        raise fm.FileManagerError("Safe recursive deletion is unavailable.", 501)
    mounts = _mounted_paths()
    requested = {(_archive_id(token), ws.name_ok(name)) for token, name in entries}
    if (
        not requested
        or len(requested) != len(entries)
        or (not empty and len(entries) != 1)
    ):
        raise fm.FileManagerError("Select valid, unique world trash entries.")
    listed = {(entry["archive_id"], entry["name"]) for entry in list_trash(root)}
    if not requested <= listed or (empty and requested != listed):
        raise fm.FileManagerError(
            "World Trash changed. Refresh and review before deleting.", 409
        )
    backup = Path(backup_root).resolve() if backup_root else None
    active_path = (Path(root) / "worlds" / active).resolve()
    for token, name in sorted(requested):
        _inactive(name, active)
        path = Path(root).resolve() / "worlds" / TRASH / token / name
        if (
            active_path == path
            or path in active_path.parents
            or active_path in path.parents
        ):
            raise fm.FileManagerError("The active world is protected.", 409)
        original = Path(root).resolve() / "worlds" / name
        if backup and any(
            backup == candidate
            or candidate in backup.parents
            or backup in candidate.parents
            for candidate in (path, original)
        ):
            raise fm.FileManagerError("Configured backup storage is protected.", 409)
        _inspect_tree(root, token, name, mounts)
    result = []
    with fm.directory(root, ("worlds", TRASH)) as trash:
        for token, name in sorted(requested):
            try:
                with fm.directory(root, ("worlds", TRASH, token)) as entry:
                    if set(os.listdir(entry)) - {PURGING} != {name}:
                        raise fm.FileManagerError(
                            "Trash entry changed during deletion.", 409
                        )
                    _inspect_tree(root, token, name, _mounted_paths())
                    try:
                        marker = os.open(
                            PURGING,
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                            0o600,
                            dir_fd=entry,
                        )
                        os.close(marker)
                    except FileExistsError:
                        if not stat.S_ISREG(fm._info(entry, PURGING).st_mode):
                            raise fm.FileManagerError("Unsafe purge marker.", 409)
                    os.fsync(entry)
                    shutil.rmtree(name, dir_fd=entry)
                    os.unlink(PURGING, dir_fd=entry)
                with suppress(OSError):
                    os.rmdir(token, dir_fd=trash)
                result.append(token)
            except (OSError, fm.FileManagerError) as error:
                raise fm.FileManagerError(
                    "Permanent deletion did not complete. Some files may have been deleted; "
                    "refresh World Trash before retrying.",
                    409,
                ) from error
    return result
