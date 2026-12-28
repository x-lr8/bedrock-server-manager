import json
from pathlib import Path

import pytest


async def test_friend_invite_learns_xuid_and_complete_delete(
    admin_auth_client, app_context, real_bedrock_server
):
    name = real_bedrock_server.server_name
    response = await admin_auth_client.post(
        "/api/players/friends/add", json={"name": "New Friend", "server_names": [name]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["completed_servers"] == [name]
    assert {
        "name": "New Friend",
        "xuid": "",
    } in await app_context.storage.get_all_players()
    assert any(
        p["name"] == "New Friend"
        for p in await real_bedrock_server.allowlist.get_allowlist()
    )

    # The authenticated Bedrock connection supplies the canonical XUID later.
    await app_context.storage.save_players([{"name": "new friend", "xuid": "12345"}])
    assert {
        "name": "new friend",
        "xuid": "12345",
    } in await app_context.storage.get_all_players()
    assert not any(
        p["name"] == "New Friend" for p in await app_context.storage.get_all_players()
    )
    await real_bedrock_server.permissions.set_player_permission(
        "12345", "operator", "new friend"
    )
    await real_bedrock_server.permissions.set_player_permission(
        "999", "member", "Other"
    )
    response = await admin_auth_client.request(
        "DELETE",
        "/api/players/friends/delete",
        json={"name": "new friend", "xuid": "12345", "remove_access": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "success"
    assert not any(
        p["xuid"] == "12345" for p in await app_context.storage.get_all_players()
    )
    assert not any(
        p["name"].lower() == "new friend"
        for p in await real_bedrock_server.allowlist.get_allowlist()
    )
    perms = json.loads(
        Path(real_bedrock_server.paths.permissions_json_path).read_text()
    )
    assert [p["xuid"] for p in perms] == ["999"]

    # Historical scans cannot resurrect a deleted known XUID, but a new connection can.
    assert (
        await app_context.storage.save_players(
            [{"name": "new friend", "xuid": "12345"}], from_history=True
        )
        == 0
    )
    assert not any(
        p["xuid"] == "12345" for p in await app_context.storage.get_all_players()
    )
    assert (
        await app_context.storage.save_players(
            [{"name": "new friend", "xuid": "12345"}]
        )
        == 1
    )


async def test_delete_only_pending_record_preserves_allowlist(
    admin_auth_client, app_context, real_bedrock_server
):
    name = real_bedrock_server.server_name
    response = await admin_auth_client.post(
        "/api/players/friends/add", json={"name": "Pending", "server_names": [name]}
    )
    assert response.status_code == 200
    response = await admin_auth_client.request(
        "DELETE",
        "/api/players/friends/delete",
        json={"name": "Pending", "xuid": "", "remove_access": False},
    )
    assert response.status_code == 200
    assert not any(
        p["name"] == "Pending" for p in await app_context.storage.get_all_players()
    )
    assert any(
        p["name"] == "Pending"
        for p in await real_bedrock_server.allowlist.get_allowlist()
    )


@pytest.mark.parametrize("method,path", [("POST", "add"), ("DELETE", "delete")])
async def test_friend_mutations_require_authentication(unauth_client, method, path):
    response = await unauth_client.request(
        method, f"/api/players/friends/{path}", json={"name": "Pending", "xuid": ""}
    )
    assert response.status_code == 401
