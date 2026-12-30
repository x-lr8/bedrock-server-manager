import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest

from bedrock_server_manager.core.server import world_import as wi
from bedrock_server_manager.core.server.file_manager import FileManagerError
from bedrock_server_manager.error import BackupRestoreError

from .test_world_settings import create_world, metadata

pytestmark = pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"),
    reason="World import uses POSIX no-follow descriptors",
)


def make_archive(path, prefix="", extras=None):
    with ZipFile(path, "w") as archive:
        for name, data in {
            "level.dat": metadata(),
            "db/CURRENT": b"MANIFEST-000001\n",
            "db/MANIFEST-000001": b"synthetic manifest",
            "db/000002.ldb": b"synthetic player and world bytes",
            "behavior_packs/example/manifest.json": b"{}",
            "world_behavior_packs.json": b"[]",
            **(extras or {}),
        }.items():
            archive.writestr(prefix + name, data)
    return path


@pytest.mark.parametrize("prefix", ["", "Wrapped/"])
def test_import_preserves_archive_and_existing_world(tmp_path, prefix):
    original = create_world(tmp_path, "Original")
    path = make_archive(tmp_path / "archive.mcworld", prefix)
    before = path.read_bytes()
    preview = wi.inspect_archive(path)
    assert preview["world_name"] == "World"
    assert preview["game_mode"] == 1
    assert preview["behavior_packs"] == 1
    assert preview["revision"] == hashlib.sha256(before).hexdigest()
    wi.import_inactive(tmp_path, path, "Imported", preview["revision"])
    result = tmp_path / "worlds" / "Imported"
    expected = b"synthetic player and world bytes"
    assert (result / "db/000002.ldb").read_bytes() == expected
    assert (result / "level.dat").read_bytes() == metadata()
    assert (original / "db/test.ldb").read_bytes() == b"synthetic world"
    assert path.read_bytes() == before
    with pytest.raises(FileManagerError, match="already exists"):
        wi.import_inactive(tmp_path, path, "imported", preview["revision"])


@pytest.mark.parametrize(
    "extra",
    [
        {"../outside": b"x"},
        {"DB/other": b"x"},
        {"db/CURRENT": b"MANIFEST-999999\n"},
        {"level.dat": b"invalid"},
        {"Second/level.dat": metadata()},
    ],
)
def test_unsafe_archives_rejected(tmp_path, extra):
    path = make_archive(tmp_path / "archive.zip", extras=extra)
    with pytest.raises(FileManagerError):
        wi.inspect_archive(path)


def test_changed_archive_and_existing_empty_folder(tmp_path):
    path = make_archive(tmp_path / "archive.zip")
    preview = wi.inspect_archive(path)
    make_archive(path, extras={"db/new.ldb": b"changed"})
    with pytest.raises(FileManagerError, match="changed"):
        wi.import_inactive(tmp_path, path, "New", preview["revision"])
    assert not (tmp_path / "worlds/New").exists()
    target = tmp_path / "worlds/New"
    target.mkdir(parents=True)
    with pytest.raises(FileManagerError, match="already exists"):
        wi.import_inactive(tmp_path, path, "New", wi.inspect_archive(path)["revision"])
    assert target.is_dir() and not list(target.iterdir())


async def test_import_requires_backup_and_never_selects(
    admin_auth_client, real_bedrock_server, monkeypatch, tmp_path
):
    server = real_bedrock_server
    root = Path(server.paths.server_dir)
    original = create_world(root, "Original")
    await server.properties.set_server_property("level-name", "Original")
    archive = make_archive(tmp_path / "archive.zip")
    resolve = AsyncMock(return_value=archive)
    monkeypatch.setattr(
        "bedrock_server_manager.web.routers.files.resolve_content_file", resolve
    )
    backup = AsyncMock(return_value=SimpleNamespace(backup_id="synthetic"))
    monkeypatch.setattr(server.backups, "create_snapshot", backup)
    base = f"/api/server/{server.server_name}/world"
    response = await admin_auth_client.get(
        base + "/import-preview", params={"filename": archive.name}
    )
    assert response.status_code == 200, response.text
    body = {
        "filename": archive.name,
        "active": "Original",
        "world_name": "Imported",
        "revision": response.json()["revision"],
        "confirmed": True,
    }
    backup.assert_not_awaited()
    collision = await admin_auth_client.post(
        base + "/import-inactive", json={**body, "world_name": "original"}
    )
    assert collision.status_code == 409
    backup.assert_not_awaited()
    backup.side_effect = BackupRestoreError("Synthetic failure")
    failure = await admin_auth_client.post(base + "/import-inactive", json=body)
    assert failure.status_code != 200
    assert not (root / "worlds/Imported").exists()
    backup.side_effect = None
    result = await admin_auth_client.post(base + "/import-inactive", json=body)
    assert result.status_code == 200, result.text
    assert result.json()["active"] == "Original"
    assert await server.properties.get_server_property("level-name") == "Original"
    assert (original / "db/test.ldb").read_bytes() == b"synthetic world"
    expected = b"synthetic player and world bytes"
    assert (root / "worlds/Imported/db/000002.ldb").read_bytes() == expected
    assert backup.await_args.kwargs["components"] == ["world", "server.properties"]
    monkeypatch.setattr(server, "is_running", AsyncMock(return_value=True))
    blocked = await admin_auth_client.post(
        base + "/import-inactive", json={**body, "world_name": "Other"}
    )
    assert blocked.status_code == 409
    assert not (root / "worlds/Other").exists()


async def test_import_preview_not_available_to_non_admin(
    auth_client, real_bedrock_server
):
    base = f"/api/server/{real_bedrock_server.server_name}/world"
    result = await auth_client.get(
        base + "/import-preview", params={"filename": "archive.zip"}
    )
    assert result.status_code == 403


async def test_zip_upload_is_listed_and_cannot_replace_archive(
    admin_auth_client, app_context, real_bedrock_server, tmp_path
):
    path = make_archive(tmp_path / "example.zip")
    original = path.read_bytes()
    response = await admin_auth_client.post(
        "/api/content/upload",
        files={"file": (path.name, original, "application/zip")},
    )
    assert response.status_code == 200, response.text
    listed = await admin_auth_client.get("/api/content/worlds")
    assert path.name in listed.json()["files"]
    make_archive(path, extras={"db/new.ldb": b"changed"})
    duplicate = await admin_auth_client.post(
        "/api/content/upload",
        files={"file": (path.name, path.read_bytes(), "application/zip")},
    )
    assert duplicate.status_code == 409, duplicate.text
    stored = Path(app_context.settings.get("paths.content")) / "worlds" / path.name
    assert stored.read_bytes() == original
    legacy = await admin_auth_client.post(
        f"/api/server/{real_bedrock_server.server_name}/world/install",
        json={"filename": path.name},
    )
    assert legacy.status_code == 400


def test_preview_reports_missing_pack_versions_without_editing_archive(tmp_path):
    pack = "12345678-1234-1234-1234-123456789abc"
    reference = {"pack_id": pack, "version": [1, 1, 1]}
    path = make_archive(
        tmp_path / "pack.mcworld",
        extras={
            "world_behavior_packs.json": json.dumps([reference]),
            "behavior_packs/example/manifest.json": json.dumps(
                {"header": {"uuid": pack, "version": [1, 1, 0]}}
            ),
        },
    )
    before = path.read_bytes()
    warnings = wi.inspect_archive(path)["warnings"]
    assert any("without a matching inspected embedded manifest" in w for w in warnings)
    assert any(pack in w and "Marketplace" in w for w in warnings)
    assert path.read_bytes() == before


def test_preview_exact_match_and_empty_lists_are_not_missing_dependencies(tmp_path):
    pack = "12345678-1234-1234-1234-123456789abc"
    path = make_archive(
        tmp_path / "pack.mcworld",
        extras={
            "world_behavior_packs.json": json.dumps(
                [{"pack_id": pack, "version": [1, 1, 1]}]
            ),
            "world_resource_packs.json": "[]",
            "behavior_packs/example/manifest.json": json.dumps(
                {"header": {"uuid": pack, "version": [1, 1, 1]}}
            ),
        },
    )
    warnings = wi.inspect_archive(path)["warnings"]
    assert not any("without a matching" in w for w in warnings)
    assert not any(w.startswith("Resource pack references") for w in warnings)
