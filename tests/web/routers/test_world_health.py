"""Diagnostics require an admin, stopped state and an unchanged server."""

from unittest.mock import AsyncMock, Mock

from bedrock_server_manager.core.server import world_health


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
