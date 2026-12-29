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


def refs(*entries):
    return [(item["archive_id"], item["name"]) for item in entries]


def test_purge_preserves_active_backups_and_unreviewed_entries(tmp_path):
    original = create_world(tmp_path, "Original")
    backup = tmp_path / "backups"
    backup.mkdir()
    (backup / "existing.bsmbackup").write_bytes(b"synthetic archive")
    a = wt.archive_world(tmp_path, create_world(tmp_path, "One").name, "Original")
    b = wt.archive_world(tmp_path, create_world(tmp_path, "Two").name, "Original")
    with pytest.raises(fm.FileManagerError, match="changed"):
        wt.purge_worlds(tmp_path, refs(a), "Original", True, backup)
    assert len(wt.list_trash(tmp_path)) == 2
    assert wt.purge_worlds(tmp_path, refs(a), "Original", False, backup) == [
        a["archive_id"]
    ]
    assert wt.list_trash(tmp_path) == [b]
    assert wt.purge_worlds(tmp_path, refs(b), "Original", True, backup) == [
        b["archive_id"]
    ]
    assert wt.list_trash(tmp_path) == []
    assert (original / "db/test.ldb").read_bytes() == b"synthetic world"
    assert (backup / "existing.bsmbackup").read_bytes() == b"synthetic archive"


def test_purge_protects_active_and_linked_or_mounted_content(tmp_path, monkeypatch):
    create_world(tmp_path, "Original")
    target = create_world(tmp_path, "Other")
    entry = wt.archive_world(tmp_path, target.name, "Original")
    archived = tmp_path / "worlds" / wt.TRASH / entry["archive_id"] / "Other"
    with pytest.raises(fm.FileManagerError, match="active"):
        wt.purge_worlds(tmp_path, refs(entry), "other", False)
    with pytest.raises(fm.FileManagerError, match="active"):
        wt.purge_worlds(tmp_path, refs(entry), str(archived), False)
    with pytest.raises(fm.FileManagerError, match="backup"):
        wt.purge_worlds(tmp_path, refs(entry), "Original", False, archived / "backup")
    outside = tmp_path / "outside"
    outside.write_bytes(b"keep")
    (archived / "link").symlink_to(outside)
    with pytest.raises(fm.FileManagerError, match="Linked"):
        wt.purge_worlds(tmp_path, refs(entry), "Original", False)
    (archived / "link").unlink()
    monkeypatch.setattr(wt, "_mounted_paths", lambda: [archived / "db"])
    with pytest.raises(fm.FileManagerError, match="Mounted"):
        wt.purge_worlds(tmp_path, refs(entry), "Original", False)
    assert archived.exists() and outside.read_bytes() == b"keep"


def test_failed_purge_remains_visible_and_cannot_be_restored(tmp_path, monkeypatch):
    entry = wt.archive_world(tmp_path, create_world(tmp_path, "Other").name, "Original")
    original = wt.shutil.rmtree

    def fail(*args, **kwargs):
        raise OSError("synthetic failure")

    fail.avoids_symlink_attacks = True
    monkeypatch.setattr(wt.shutil, "rmtree", fail)
    with pytest.raises(fm.FileManagerError, match="did not complete"):
        wt.purge_worlds(tmp_path, refs(entry), "Original", False)
    assert wt.list_trash(tmp_path)[0]["restorable"] is False
    with pytest.raises(fm.FileManagerError, match="cannot be restored"):
        wt.restore_world(tmp_path, entry["archive_id"], "Other", "Original")
    monkeypatch.setattr(wt.shutil, "rmtree", original)
    wt.purge_worlds(tmp_path, refs(entry), "Original", False)
    assert wt.list_trash(tmp_path) == []


async def test_permanent_delete_requires_recent_auth_and_stopped_server(
    admin_auth_client, auth_client, real_bedrock_server, app_context, monkeypatch
):
    import time

    from sqlalchemy import update

    from bedrock_server_manager.db.models import LoginSession

    server = real_bedrock_server
    root = Path(server.paths.server_dir)
    original = create_world(root, "Original")
    await server.properties.set_server_property("level-name", "Original")
    entry = wt.archive_world(root, create_world(root, "Other").name, "Original")
    body = {
        "action": "delete",
        "active": "Original",
        "entries": [{"archive_id": entry["archive_id"], "name": "Other"}],
        "confirmed": True,
    }
    url = f"/api/server/{server.server_name}/world/trash/purge"
    assert (await auth_client.post(url, json=body)).status_code == 403
    assert (
        await admin_auth_client.post(url, json={**body, "confirmed": False})
    ).status_code == 422
    account = (await admin_auth_client.get("/api/account")).json()
    async with app_context.storage.transaction() as session:
        await session.execute(
            update(LoginSession)
            .where(LoginSession.id == account["session_id"])
            .values(verified_at=0)
        )
    blocked = await admin_auth_client.post(url, json=body)
    assert blocked.status_code == 403
    assert blocked.headers["X-BSM-Recent-Auth"] == "required"
    async with app_context.storage.transaction() as session:
        await session.execute(
            update(LoginSession)
            .where(LoginSession.id == account["session_id"])
            .values(verified_at=int(time.time()))
        )
    running = AsyncMock(return_value=True)
    monkeypatch.setattr(server, "is_running", running)
    assert (await admin_auth_client.post(url, json=body)).status_code == 409
    running.return_value = False
    assert (
        await admin_auth_client.post(url, json={**body, "active": "Stale"})
    ).status_code == 409
    assert wt.list_trash(root)
    backup = AsyncMock()
    monkeypatch.setattr(server.backups, "create_snapshot", backup)
    result = await admin_auth_client.post(url, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["deleted"] == [entry["archive_id"]]
    assert not wt.list_trash(root)
    assert original.exists()
    assert await server.properties.get_server_property("level-name") == "Original"
    backup.assert_not_awaited()
