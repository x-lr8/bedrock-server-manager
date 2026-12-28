import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

HAS_SAFE_FILE_DESCRIPTORS = hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
requires_safe_file_descriptors = pytest.mark.skipif(
    not HAS_SAFE_FILE_DESCRIPTORS,
    reason="File Manager deliberately requires POSIX no-follow directory descriptors",
)


def route(server, suffix=""):
    return f"/api/server/{server.server_name}/files{suffix}"


@requires_safe_file_descriptors
async def test_file_manager_roundtrip(admin_auth_client, real_bedrock_server):
    client, server = admin_auth_client, real_bedrock_server
    root = Path(server.paths.server_dir)
    base = route(server)
    response = await client.get(base)
    assert response.status_code == 200, response.text
    assert not response.json()["running"]
    assert any(
        item["name"] == "server.properties" for item in response.json()["entries"]
    )
    assert (
        await client.post(
            base + "/create", json={"path": "my files", "directory": True}
        )
    ).status_code == 200
    result = await client.post(
        base + "/upload",
        data={"path": "my files/config.json"},
        files={"file": ("config.json", b'{"enabled":true}', "application/json")},
    )
    assert result.status_code == 200, result.text
    response = await client.get(base + "/text", params={"path": "my files/config.json"})
    assert response.status_code == 200, response.text
    data = response.json()
    result = await client.put(
        base + "/text",
        json={
            "path": "my files/config.json",
            "revision": data["revision"],
            "content": '{"enabled":false}',
        },
    )
    assert result.status_code == 200, result.text
    assert (root / "my files/config.json").read_text() == '{"enabled":false}'
    assert (
        await client.put(
            base + "/text",
            json={
                "path": "my files/config.json",
                "revision": data["revision"],
                "content": "{}",
            },
        )
    ).status_code == 409
    assert (
        await client.put(
            base + "/text",
            json={
                "path": "my files/config.json",
                "revision": result.json()["revision"],
                "content": "{oops",
            },
        )
    ).status_code == 400
    duplicate = await client.post(
        base + "/upload",
        data={"path": "my files/config.json"},
        files={"file": ("other.json", b"{}")},
    )
    assert duplicate.status_code == 409
    result = await client.post(
        base + "/move",
        json={"path": "my files/config.json", "destination": "config copy.json"},
    )
    assert result.status_code == 200
    result = await client.get(base + "/download", params={"path": "config copy.json"})
    assert result.status_code == 200
    assert result.content == b'{"enabled":false}'
    assert result.headers["content-type"] == "application/octet-stream"
    assert (
        await client.delete(base, params={"path": "config copy.json"})
    ).status_code == 200
    assert (await client.delete(base, params={"path": "my files"})).status_code == 200


@pytest.mark.parametrize(
    "path",
    [
        "../outside.txt",
        "/etc/passwd",
        "a/../../outside.txt",
        "keys/private.key",
        "worlds/test/db/000001.ldb",
        "bedrock_server",
        "test.so",
        ".ssh/config",
        "a\\b",
    ],
)
async def test_protected_paths(admin_auth_client, real_bedrock_server, path):
    response = await admin_auth_client.post(
        route(real_bedrock_server, "/create"), json={"path": path}
    )
    assert response.status_code in {400, 403}, response.text


@requires_safe_file_descriptors
async def test_symlinks_and_hardlinks_blocked(
    admin_auth_client, real_bedrock_server, tmp_path
):
    root = Path(real_bedrock_server.paths.server_dir)
    outside = tmp_path / "private.txt"
    outside.write_text("private")
    (root / "outside").symlink_to(tmp_path, target_is_directory=True)
    (root / "link.txt").symlink_to(outside)
    (root / "hard.txt").hardlink_to(outside)
    base = route(real_bedrock_server)
    for name in ["link.txt", "hard.txt", "outside/private.txt"]:
        result = await admin_auth_client.get(base + "/text", params={"path": name})
        assert result.status_code == 403, result.text
    assert (
        await admin_auth_client.post(base + "/create", json={"path": "outside/new.txt"})
    ).status_code == 403
    assert (
        await admin_auth_client.delete(base, params={"path": "link.txt"})
    ).status_code == 403
    assert outside.read_text() == "private"


@requires_safe_file_descriptors
async def test_running_server_and_non_admin_blocked(
    admin_auth_client, auth_client, unauth_client, real_bedrock_server, monkeypatch
):
    base = route(real_bedrock_server)
    assert (await unauth_client.get(base)).status_code == 401
    assert (await auth_client.get(base)).status_code == 403
    monkeypatch.setattr(real_bedrock_server, "is_running", AsyncMock(return_value=True))
    response = await admin_auth_client.get(base)
    assert response.status_code == 200
    assert response.json()["running"]
    assert (
        await admin_auth_client.post(base + "/create", json={"path": "no.txt"})
    ).status_code == 409
    assert not (Path(real_bedrock_server.paths.server_dir) / "no.txt").exists()


@requires_safe_file_descriptors
async def test_limits_and_empty_folder_delete(
    admin_auth_client, real_bedrock_server, monkeypatch
):
    from bedrock_server_manager.core.server import file_manager

    root = Path(real_bedrock_server.paths.server_dir)
    (root / "folder").mkdir()
    (root / "folder/file.txt").write_text("keep")
    base = route(real_bedrock_server)
    assert (
        await admin_auth_client.delete(base, params={"path": "folder"})
    ).status_code == 409
    assert (root / "folder/file.txt").read_text() == "keep"
    monkeypatch.setattr(file_manager, "TRANSFER_LIMIT", 4)
    response = await admin_auth_client.post(
        base + "/upload",
        data={"path": "huge.txt"},
        files={"file": ("huge.txt", b"12345")},
    )
    assert response.status_code == 413
    assert not (root / "huge.txt").exists()


@requires_safe_file_descriptors
async def test_move_folder_and_protect_contained_database(
    admin_auth_client, real_bedrock_server
):
    root = Path(real_bedrock_server.paths.server_dir)
    (root / "notes").mkdir()
    (root / "notes" / "readme.txt").write_text("Hello")
    base = route(real_bedrock_server)
    response = await admin_auth_client.post(
        base + "/move", json={"path": "notes", "destination": "notes copy"}
    )
    assert response.status_code == 200, response.text
    assert (root / "notes copy" / "readme.txt").read_text() == "Hello"
    (root / "notes copy" / "db").mkdir()
    response = await admin_auth_client.post(
        base + "/move", json={"path": "notes copy", "destination": "elsewhere"}
    )
    assert response.status_code == 403
    assert (root / "notes copy" / "db").is_dir()


@requires_safe_file_descriptors
async def test_binary_file_download_only(admin_auth_client, real_bedrock_server):
    root = Path(real_bedrock_server.paths.server_dir)
    (root / "data.bin").write_bytes(b"\x00\xff")
    base = route(real_bedrock_server)
    assert (
        await admin_auth_client.get(base + "/text", params={"path": "data.bin"})
    ).status_code == 415
    result = await admin_auth_client.get(
        base + "/download", params={"path": "data.bin"}
    )
    assert result.content == b"\x00\xff"


@pytest.mark.skipif(
    HAS_SAFE_FILE_DESCRIPTORS, reason="Unsupported-platform behavior only"
)
async def test_file_manager_unavailable_on_unsupported_platform(
    admin_auth_client, auth_client, unauth_client, real_bedrock_server
):
    base = route(real_bedrock_server)
    assert (await unauth_client.get(base)).status_code == 401
    assert (await auth_client.get(base)).status_code == 403
    response = await admin_auth_client.get(base)
    assert response.status_code == 501, response.text
    response = await admin_auth_client.post(base + "/create", json={"path": "no.txt"})
    assert response.status_code == 501, response.text
    assert not (Path(real_bedrock_server.paths.server_dir) / "no.txt").exists()
