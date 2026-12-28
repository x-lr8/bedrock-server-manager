"""Server-local file operations using no-follow, descriptor-relative filesystem access."""

from contextlib import contextmanager
import hashlib
import os
import stat
import uuid
from pathlib import PurePosixPath
from typing import BinaryIO

TEXT_LIMIT = 1024 * 1024
TRANSFER_LIMIT = 512 * 1024 * 1024
CHUNK = 1024 * 1024


class FileManagerError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def protected_name(name):
    lower = name.casefold()
    return (
        name.startswith(".")
        or lower in {"keys", "db", "bedrock_server", "bedrock_server.exe"}
        or lower.endswith(
            (
                ".exe",
                ".dll",
                ".dylib",
                ".sh",
                ".bat",
                ".cmd",
                ".ps1",
                ".py",
                ".pem",
                ".key",
            )
        )
        or ".so" in lower
    )


def parts(path, *, root=False):
    if path == "" and root:
        return ()
    values = path.split("/")
    if (
        len(path) > 2048
        or len(values) > 32
        or any(
            not p
            or p in {".", ".."}
            or len(p.encode("utf-8")) > 255
            or "\\" in p
            or ":" in p
            or any(ord(c) < 32 or ord(c) == 127 for c in p)
            for p in values
        )
    ):
        raise FileManagerError("Use a relative path inside this server.")
    if any(protected_name(p) for p in values):
        raise FileManagerError("This path is protected.", 403)
    return tuple(values)


def _check_platform():
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise FileManagerError("File Manager requires a Linux/POSIX server.", 501)


@contextmanager
def directory(root, names):
    _check_platform()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for name in names:
            next_fd = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


def _info(fd, name):
    return os.stat(name, dir_fd=fd, follow_symlinks=False)


def _safe_file(info):
    return (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o111
    )


def _existing(fd, name):
    info = _info(fd, name)
    if not (stat.S_ISDIR(info.st_mode) or _safe_file(info)):
        raise FileManagerError(
            "Linked, executable and special files are protected.", 403
        )
    return info


def _read_file(fd, name):
    opened = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        info = os.fstat(opened)
        if not _safe_file(info):
            raise FileManagerError(
                "Linked, executable and special files are protected.", 403
            )
        return os.fdopen(opened, "rb")
    except BaseException:
        os.close(opened)
        raise


def listing(root, path):
    with directory(root, parts(path, root=True)) as fd:
        names = os.listdir(fd)
        if len(names) > 10000:
            raise FileManagerError("Directory is too large to display.", 413)
        result = []
        for name in names:
            info = _info(fd, name)
            is_dir = stat.S_ISDIR(info.st_mode)
            blocked = protected_name(name) or not (is_dir or _safe_file(info))
            result.append(
                {
                    "name": name,
                    "directory": is_dir,
                    "size": info.st_size if not is_dir else 0,
                    "modified": info.st_mtime,
                    "protected": blocked,
                }
            )
        return sorted(
            result, key=lambda item: (not item["directory"], item["name"].casefold())
        )


def _text(raw):
    if len(raw) > TEXT_LIMIT:
        raise FileManagerError("Text editor limit is 1 MiB.", 413)
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise FileManagerError("This file is not UTF-8 text.", 415) from error
    if any(ord(c) < 32 and c not in "\t\r\n" for c in content):
        raise FileManagerError("Binary files cannot be edited as text.", 415)
    return content


def read_text(root, path):
    names = parts(path)
    with directory(root, names[:-1]) as fd, _read_file(fd, names[-1]) as stream:
        raw = stream.read(TEXT_LIMIT + 1)
        return {"content": _text(raw), "revision": hashlib.sha256(raw).hexdigest()}


def _publish(
    fd,
    name,
    source: BinaryIO,
    limit,
    *,
    replace=False,
    mode=0o644,
    cancellation_event=None,
):
    temporary = f".bsm-file-{uuid.uuid4().hex}"
    handle = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        mode & 0o666,
        dir_fd=fd,
    )
    try:
        with os.fdopen(handle, "wb") as out:
            total = 0
            while chunk := source.read(CHUNK):
                if cancellation_event is not None and cancellation_event.is_set():
                    raise InterruptedError("Upload cancelled")
                total += len(chunk)
                if total > limit:
                    raise FileManagerError("File exceeds the upload size limit.", 413)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if replace:
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
        else:
            # Atomic no-overwrite publication, even if the destination appears mid-upload.
            os.link(
                temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False
            )
        os.fsync(fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass


def save_text(root, path, content, revision):
    import io

    names = parts(path)
    raw = content.encode("utf-8")
    _text(raw)
    with directory(root, names[:-1]) as fd:
        with _read_file(fd, names[-1]) as stream:
            old = stream.read(TEXT_LIMIT + 1)
            _text(old)
            info = os.fstat(stream.fileno())
        if hashlib.sha256(old).hexdigest() != revision:
            raise FileManagerError(
                "File changed since it was opened. Reload before saving.", 409
            )
        if names[-1].lower().endswith(".json"):
            import json

            try:
                json.loads(content)
            except ValueError as error:
                raise FileManagerError(f"Invalid JSON: {error}") from error
        _publish(
            fd, names[-1], io.BytesIO(raw), TEXT_LIMIT, replace=True, mode=info.st_mode
        )
    return {"content": content, "revision": hashlib.sha256(raw).hexdigest()}


def upload(root, path, stream, cancellation_event=None):
    names = parts(path)
    with directory(root, names[:-1]) as fd:
        _publish(
            fd, names[-1], stream, TRANSFER_LIMIT, cancellation_event=cancellation_event
        )


def create(root, path, is_directory):
    names = parts(path)
    with directory(root, names[:-1]) as fd:
        if is_directory:
            os.mkdir(names[-1], mode=0o755, dir_fd=fd)
        else:
            handle = os.open(
                names[-1],
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o644,
                dir_fd=fd,
            )
            os.close(handle)


def _removable(names):
    if len(names) == 1 and names[0].casefold() in {
        "server.properties",
        "allowlist.json",
        "permissions.json",
        "worlds",
        "behavior_packs",
        "resource_packs",
        "development_behavior_packs",
        "development_resource_packs",
    }:
        raise FileManagerError(
            "Use the existing BSM controls for this managed path.", 403
        )


def delete(root, path):
    names = parts(path)
    _removable(names)
    with directory(root, names[:-1]) as fd:
        info = _existing(fd, names[-1])
        if stat.S_ISDIR(info.st_mode):
            os.rmdir(names[-1], dir_fd=fd)  # Intentionally never recursive.
        else:
            os.unlink(names[-1], dir_fd=fd)


def _check_tree(root, names, remaining, depth=0):
    """Refuse protected descendants before moving a directory, never follow links."""
    if depth > 32:
        raise FileManagerError("Folder hierarchy is too deep to move.", 413)
    with directory(root, names) as fd:
        for name in os.listdir(fd):
            remaining[0] -= 1
            if remaining[0] < 0:
                raise FileManagerError(
                    "Folder contains too many files to move safely.", 413
                )
            parts("/".join((*names, name)))
            info = _existing(fd, name)
            if stat.S_ISDIR(info.st_mode):
                _check_tree(root, (*names, name), remaining, depth + 1)


def move(root, path, destination):
    names, target = parts(path), parts(destination)
    _removable(names)
    if target[: len(names)] == names:
        raise FileManagerError("Cannot move a path into itself.")
    with directory(root, names[:-1]) as src, directory(root, target[:-1]) as dst:
        info = _existing(src, names[-1])
        # Do not rename/move entire world folders or DB-containing ancestors.
        if stat.S_ISDIR(info.st_mode):
            if names[0].casefold() == "worlds" or target[0].casefold() == "worlds":
                raise FileManagerError(
                    "Use the world management page to move world folders.", 403
                )
            _check_tree(root, names, [10000])
        try:
            _info(dst, target[-1])
        except FileNotFoundError:
            pass
        else:
            raise FileManagerError("Destination already exists.", 409)
        os.rename(names[-1], target[-1], src_dir_fd=src, dst_dir_fd=dst)


def open_download(root, path):
    names = parts(path)
    with directory(root, names[:-1]) as fd:
        stream = _read_file(fd, names[-1])
        size = os.fstat(stream.fileno()).st_size
        if size > TRANSFER_LIMIT:
            stream.close()
            raise FileManagerError("File exceeds the download limit (512 MiB).", 413)
        return stream, size, PurePosixPath(path).name
