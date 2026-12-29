"""Reversible removal of inactive worlds without deleting their contents."""

import os
import re
import stat
import uuid
from contextlib import suppress

from . import file_manager as fm
from . import world_settings as ws

TRASH = ".bsm-world-trash"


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


def list_trash(root):
    try:
        with fm.directory(root, ("worlds", TRASH)) as trash:
            result = []
            for token in sorted(os.listdir(trash)):
                if not re.fullmatch(r"[0-9a-f]{32}", token):
                    continue
                try:
                    with fm.directory(root, ("worlds", TRASH, token)) as entry:
                        names = os.listdir(entry)
                        if len(names) != 1:
                            continue
                        name = ws.name_ok(names[0])
                        _valid_directory(root, ("worlds", TRASH, token, name))
                        result.append({"archive_id": token, "name": name})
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
    return {"archive_id": token, "name": name}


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
