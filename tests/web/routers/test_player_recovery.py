"""Authorization, stopped state, stale revision and backup gating of recovery."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bedrock_server_manager.core.server import player_recovery, world_settings


async def test_recovery_requires_verified_backup_and_keeps_active_world(
    admin_auth_client, real_bedrock_server, monkeypatch
):
    server = real_bedrock_server
    await server.properties.set_server_property("level-name", "Original")
    preview = {
        "revision": "a" * 64,
        "records": [
            {
                "key": "~local_player",
                "kind": "local",
                "accounts": [],
                "supported": True,
            },
            {
                "key": "player_server_synthetic",
                "kind": "server",
                "accounts": ["player_synthetic"],
                "supported": True,
            },
        ],
    }
    monkeypatch.setattr(player_recovery, "inspect", Mock(return_value=preview))
    monkeypatch.setattr(world_settings, "exists_name", Mock(return_value=False))
    recover = Mock()
    monkeypatch.setattr(player_recovery, "recover", recover)
    backup = AsyncMock(return_value=SimpleNamespace(backup_id="synthetic"))
    verify = AsyncMock(return_value=SimpleNamespace(status="failed"))
    monkeypatch.setattr(server.backups, "create_snapshot", backup)
    monkeypatch.setattr(server.backups, "verify_snapshot", verify)
    base = f"/api/server/{server.server_name}/world/player-recovery"
    result = await admin_auth_client.get(base)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    body = {
        "active": "Original",
        "destination": "Recovered",
        "target": "player_server_synthetic",
        "revision": "a" * 64,
        "confirmed": True,
    }
    result = await admin_auth_client.post(base, json={**body, "revision": "b" * 64})
    assert result.status_code == 409
    backup.assert_not_awaited()
    result = await admin_auth_client.post(base, json=body)
    assert result.status_code == 409
    recover.assert_not_called()
    verify.return_value = SimpleNamespace(status="verified")
    result = await admin_auth_client.post(base, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["active"] == "Original"
    assert await server.properties.get_server_property("level-name") == "Original"
    assert recover.call_count == 1
    assert backup.await_args.kwargs["components"] == ["world", "server.properties"]
    verify.assert_awaited_with("synthetic")
    monkeypatch.setattr(server, "is_running", AsyncMock(return_value=True))
    result = await admin_auth_client.get(base)
    assert result.status_code == 409
    result = await admin_auth_client.post(base, json=body)
    assert result.status_code == 409
    assert recover.call_count == 1


async def test_player_recovery_requires_admin(auth_client, real_bedrock_server):
    base = f"/api/server/{real_bedrock_server.server_name}/world/player-recovery"
    assert (await auth_client.get(base)).status_code == 403
