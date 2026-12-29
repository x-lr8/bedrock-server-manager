import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from bedrock_server_manager.core.server import file_manager as fm
from bedrock_server_manager.core.server import world_settings as ws
from bedrock_server_manager.core.server import world_trash as wt

from .test_world_settings import create_world

pytestmark = pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"),
    reason="World trash uses POSIX no-follow descriptors",
)


def test_archive_and_restore_retain_entire_world(tmp_path):
    active = create_world(tmp_path, "Original")
    target = create_world(tmp_path, "Copy")
    (target / "world_resource_packs.json").write_bytes(b"[{}]")
    (target / "db/player.ldb").write_bytes(b"synthetic player")
    before = {
        p.relative_to(target): p.read_bytes() for p in target.rglob("*") if p.is_file()
    }
    inode = target.stat().st_ino
    entry = wt.archive_world(tmp_path, "Copy", "Original")
    assert not target.exists()
    assert wt.list_trash(tmp_path) == [entry]
    assert ws.list_worlds(tmp_path)[0]["name"] == "Original"
    assert (active / "db/test.ldb").read_bytes() == b"synthetic world"
    archived = tmp_path / "worlds" / wt.TRASH / entry["archive_id"] / "Copy"
    assert archived.stat().st_ino == inode
    assert {
        p.relative_to(archived): p.read_bytes()
        for p in archived.rglob("*")
        if p.is_file()
    } == before
    with pytest.raises(fm.FileManagerError):
        fm.parts(f"worlds/{wt.TRASH}")
    collision = create_world(tmp_path, "copy")
    with pytest.raises(fm.FileManagerError, match="already exists"):
        wt.restore_world(tmp_path, entry["archive_id"], "Copy", "Original")
    assert collision.exists() and archived.exists()
    collision.rename(collision.with_name("Different"))
    wt.restore_world(tmp_path, entry["archive_id"], "Copy", "Original")
    assert target.stat().st_ino == inode
    assert {
        p.relative_to(target): p.read_bytes() for p in target.rglob("*") if p.is_file()
    } == before
    assert wt.list_trash(tmp_path) == []


def test_active_paths_and_symlink_protected(tmp_path):
    original = create_world(tmp_path, "Original")
    inactive = create_world(tmp_path, "Other")
    with pytest.raises(fm.FileManagerError, match="active"):
        wt.archive_world(tmp_path, "original", "Original")
    with pytest.raises(fm.FileManagerError):
        wt.archive_world(tmp_path, "../outside", "Original")
    (original.parent / "Linked").symlink_to(inactive, target_is_directory=True)
    with pytest.raises(OSError):
        wt.archive_world(tmp_path, "Linked", "Original")
    outside = tmp_path / "outside"
    outside.mkdir()
    (original.parent / wt.TRASH).symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        wt.archive_world(tmp_path, "Other", "Original")
    assert original.exists() and inactive.exists() and not list(outside.iterdir())


def test_failed_move_does_not_remove_world(tmp_path, monkeypatch):
    target = create_world(tmp_path, "Copy")

    def fail(*args, **kwargs):
        raise OSError("synthetic move failure")

    monkeypatch.setattr(os, "rename", fail)
    with pytest.raises(OSError):
        wt.archive_world(tmp_path, "Copy", "Original")
    assert target.exists()
    assert wt.list_trash(tmp_path) == []


async def test_trash_api_requires_admin_stopped_and_confirmation(
    admin_auth_client, auth_client, real_bedrock_server, monkeypatch
):
    server = real_bedrock_server
    root = Path(server.paths.server_dir)
    original = create_world(root, "Original")
    target = create_world(root, "Copy")
    await server.properties.set_server_property("level-name", "Original")
    base = f"/api/server/{server.server_name}/world"
    body = {
        "action": "archive",
        "active": "Original",
        "world_name": "Copy",
        "confirmed": True,
    }
    backup = AsyncMock()
    monkeypatch.setattr(server.backups, "create_snapshot", backup)
    assert (await auth_client.post(base + "/trash", json=body)).status_code == 403
    assert (
        await admin_auth_client.post(base + "/trash", json={**body, "confirmed": False})
    ).status_code == 422
    assert (
        await admin_auth_client.post(base + "/trash", json={**body, "active": "Stale"})
    ).status_code == 409
    assert (
        await admin_auth_client.post(
            base + "/trash", json={**body, "world_name": "Original"}
        )
    ).status_code == 409
    running = AsyncMock(return_value=True)
    monkeypatch.setattr(server, "is_running", running)
    assert (await admin_auth_client.post(base + "/trash", json=body)).status_code == 409
    assert target.exists()
    running.return_value = False
    result = await admin_auth_client.post(base + "/trash", json=body)
    assert result.status_code == 200, result.text
    entry = result.json()["entry"]
    listed = await admin_auth_client.get(base + "/settings")
    assert listed.status_code == 200, listed.text
    assert entry in listed.json()["trash"]
    assert not target.exists()
    restore = {**body, "action": "restore", "archive_id": entry["archive_id"]}
    running.return_value = True
    assert (
        await admin_auth_client.post(base + "/trash", json=restore)
    ).status_code == 409
    running.return_value = False
    result = await admin_auth_client.post(base + "/trash", json=restore)
    assert result.status_code == 200, result.text
    assert target.exists() and original.exists()
    assert await server.properties.get_server_property("level-name") == "Original"
    backup.assert_not_awaited()
