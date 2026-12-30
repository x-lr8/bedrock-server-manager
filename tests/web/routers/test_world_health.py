"""Diagnostics require an admin, stopped state and an unchanged server."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bedrock_server_manager.core.server import world_health

from .test_world_settings import create_world


async def test_health_requires_stopped_admin_and_never_changes_world(
    admin_auth_client, auth_client, real_bedrock_server, monkeypatch
):
    server = real_bedrock_server
    await server.properties.set_server_property("level-name", "Original")
    inspect = Mock(
        return_value={
            "world": "Inactive",
            "revision": "a" * 64,
            "metadata": "readable",
            "database": "player_records_readable",
            "pack_references": 0,
            "records": [],
            "findings": [],
            "omitted_findings": 0,
        }
    )
    monkeypatch.setattr(world_health, "inspect", inspect)
    backup = AsyncMock()
    monkeypatch.setattr(server.backups, "create_snapshot", backup)
    url = f"/api/server/{server.server_name}/world/health?world=Inactive"
    assert (await auth_client.get(url)).status_code == 403
    result = await admin_auth_client.get(url)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["world"] == "Inactive"
    assert await server.properties.get_server_property("level-name") == "Original"
    backup.assert_not_awaited()
    assert inspect.call_count == 1
    monkeypatch.setattr(server, "is_running", AsyncMock(return_value=True))
    assert (await admin_auth_client.get(url)).status_code == 409
    assert inspect.call_count == 1
    monkeypatch.setattr(server, "is_running", AsyncMock(side_effect=[False, True]))
    assert (await admin_auth_client.get(url)).status_code == 409


async def test_pack_cleanup_requires_admin_stopped_and_verified_backup(
    admin_auth_client, auth_client, real_bedrock_server, monkeypatch
):
    server = real_bedrock_server
    await server.properties.set_server_property("level-name", "Original")
    root = Path(server.paths.server_dir)
    create_world(root, "Original")
    backup = AsyncMock(return_value=SimpleNamespace(backup_id="synthetic"))
    verify = AsyncMock(return_value=SimpleNamespace(status="failed"))
    copy = Mock()
    monkeypatch.setattr(server.backups, "create_snapshot", backup)
    monkeypatch.setattr(server.backups, "verify_snapshot", verify)
    monkeypatch.setattr(world_health, "copy_without_missing_packs", copy)
    url = f"/api/server/{server.server_name}/world/missing-pack-copy"
    body = {
        "active": "Original",
        "destination": "Clean",
        "revision": "a" * 64,
        "missing_packs": [
            {
                "kind": "behavior",
                "pack_id": "00000000-0000-4000-8000-000000000001",
                "version": [1, 0, 0],
            }
        ],
        "confirmed": True,
    }
    assert (await auth_client.post(url, json=body)).status_code == 403
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        response = await admin_auth_client.post(url, json=body)
        assert response.status_code == 501, response.text
        backup.assert_not_awaited()
        verify.assert_not_awaited()
        copy.assert_not_called()
        assert await server.properties.get_server_property("level-name") == "Original"
        return
    assert (await admin_auth_client.post(url, json=body)).status_code == 409
    copy.assert_not_called()
    verify.return_value = SimpleNamespace(status="verified")
    result = await admin_auth_client.post(url, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["active"] == "Original"
    copy.assert_called_once()
    assert await server.properties.get_server_property("level-name") == "Original"
    monkeypatch.setattr(server, "is_running", AsyncMock(return_value=True))
    assert (await admin_auth_client.post(url, json=body)).status_code == 409
    assert copy.call_count == 1
