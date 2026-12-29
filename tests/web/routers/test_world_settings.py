import os
import struct
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bedrock_server_manager.core.server import world_settings as ws
from bedrock_server_manager.core.server.file_manager import FileManagerError

pytestmark = pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"),
    reason="World settings use POSIX no-follow descriptors",
)


def named(kind, name, value):
    return bytes([kind]) + struct.pack("<H", len(name)) + name.encode() + value


def metadata(with_experiments=True):
    extra = named(1, "unknown_flag", b"\x01") + named(
        1, "experiments_ever_used", b"\x00"
    )
    payload = b"\x0a\x00\x00" + named(3, "GameType", struct.pack("<i", 1))
    if with_experiments:
        payload += named(10, "experiments", extra + b"\x00")
    payload += named(8, "LevelName", b"\x05\x00World") + b"\x00"
    return struct.pack("<II", 10, len(payload)) + payload


@pytest.mark.parametrize("with_experiments", [True, False])
def test_lossless_experiment_edit(with_experiments):
    data = metadata(with_experiments)
    result = ws.edit_experiments(data, {"gametest": True})
    assert ws.experiment_state(result)["gametest"]
    assert ws.experiment_state(result)["experiments_ever_used"]
    assert ws.experiment_state(result)["saved_with_toggled_experiments"]
    if with_experiments:
        assert ws.experiment_state(result)["unknown_flag"]
    for key in ("GameType", "LevelName"):
        _, a, b = ws._parse(data)[(key,)]
        _, c, d = ws._parse(result)[(key,)]
        assert data[a:b] == result[c:d]
    disabled = ws.edit_experiments(result, {"gametest": False})
    assert not ws.experiment_state(disabled)["gametest"]
    assert ws.experiment_state(disabled)["experiments_ever_used"]


def test_bad_metadata_and_unknown_flags_rejected():
    with pytest.raises(ValueError):
        ws.edit_experiments(metadata()[:-1], {"gametest": True})
    with pytest.raises(ValueError):
        ws.edit_experiments(metadata(), {"unknown_flag": False})


def create_world(root, name):
    path = root / "worlds" / name
    (path / "db").mkdir(parents=True, exist_ok=True)
    (path / "level.dat").write_bytes(metadata())
    (path / "db" / "test.ldb").write_bytes(b"synthetic world")
    return path


def test_copy_collision_and_links(tmp_path):
    original = create_world(tmp_path, "Original")
    ws.copy_world(tmp_path, "Original", "New World")
    assert (original / "db" / "test.ldb").read_bytes() == (
        tmp_path / "worlds/New World/db/test.ldb"
    ).read_bytes()
    with pytest.raises(FileManagerError):
        ws.copy_world(tmp_path, "Original", "new world")
    (tmp_path / "worlds" / "Linked").symlink_to(original, target_is_directory=True)
    assert not ws.valid_world(tmp_path, "Linked")
    for invalid in ("../outside", "dir/name", ".hidden", "CON"):
        with pytest.raises(FileManagerError):
            ws.name_ok(invalid)


async def test_world_api_requires_backup_and_stopped_server(
    admin_auth_client, real_bedrock_server, monkeypatch
):
    server = real_bedrock_server
    root = Path(server.paths.server_dir)
    source = create_world(root, "Original")
    create_world(root, "Other")
    await server.properties.set_server_property("level-name", "Original")
    url = f"/api/server/{server.server_name}/world/settings"
    backup = AsyncMock(return_value=SimpleNamespace(backup_id="synthetic-backup"))
    monkeypatch.setattr(server.backups, "create_snapshot", backup)
    response = await admin_auth_client.get(url)
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["active"] == "Original"
    assert {"Original", "Other"} <= {w["name"] for w in view["worlds"]}
    body = {
        "action": "experiments",
        "active": "Original",
        "world_name": "Original",
        "confirmed": True,
        "revision": view["experiments"]["revision"],
        "flags": {"gametest": True},
    }
    before = (source / "level.dat").read_bytes()
    stale = await admin_auth_client.post(url, json={**body, "revision": "stale"})
    assert stale.status_code == 409
    backup.assert_not_awaited()
    # Backup failure prevents all writes.
    from bedrock_server_manager.error import BackupRestoreError

    backup.side_effect = BackupRestoreError("Synthetic failure")
    failed = await admin_auth_client.post(url, json=body)
    assert failed.status_code != 200
    assert (source / "level.dat").read_bytes() == before
    backup.side_effect = None
    result = await admin_auth_client.post(url, json=body)
    assert result.status_code == 200, result.text
    assert ws.experiment_state((source / "level.dat").read_bytes())["gametest"]
    assert backup.await_args.kwargs["components"] == ["world", "server.properties"]
    # Normal property changes cannot bypass the world selector.
    props = f"/api/server/{server.server_name}/properties/set"
    denied = await admin_auth_client.post(
        props, json={"properties": {"level-name": "Unintended"}}
    )
    assert denied.status_code == 409
    renamed = await admin_auth_client.post(
        url,
        json={
            "action": "rename",
            "active": "Original",
            "world_name": "Renamed",
            "confirmed": True,
        },
    )
    assert renamed.status_code == 200, renamed.text
    assert source.exists()
    assert (root / "worlds/Renamed/db/test.ldb").read_bytes() == b"synthetic world"
    assert await server.properties.get_server_property("level-name") == "Renamed"
    # Select existing world, then explicitly create a new one.
    selected = await admin_auth_client.post(
        url,
        json={
            "action": "select",
            "active": "Renamed",
            "world_name": "Other",
            "confirmed": True,
        },
    )
    assert selected.status_code == 200, selected.text
    created = await admin_auth_client.post(
        url,
        json={
            "action": "create",
            "active": "Other",
            "world_name": "Fresh",
            "confirmed": True,
        },
    )
    assert created.status_code == 200, created.text
    assert not (root / "worlds/Fresh").exists()


async def test_world_settings_requires_admin(auth_client, real_bedrock_server):
    response = await auth_client.get(
        f"/api/server/{real_bedrock_server.server_name}/world/settings"
    )
    assert response.status_code == 403


async def test_real_safety_backup_and_running_guard(
    admin_auth_client, real_bedrock_server, monkeypatch
):
    server = real_bedrock_server
    root = Path(server.paths.server_dir)
    original = create_world(root, "Original")
    await server.properties.set_server_property("level-name", "Original")
    url = f"/api/server/{server.server_name}/world/settings"
    view = (await admin_auth_client.get(url)).json()
    body = {
        "action": "experiments",
        "active": "Original",
        "world_name": "Original",
        "confirmed": True,
        "revision": view["experiments"]["revision"],
        "flags": {"gametest": True},
    }
    with monkeypatch.context() as patch:
        patch.setattr(server, "is_running", AsyncMock(return_value=True))
        refused = await admin_auth_client.post(url, json=body)
        assert refused.status_code == 409
    assert not ws.experiment_state((original / "level.dat").read_bytes()).get(
        "gametest"
    )
    result = await admin_auth_client.post(url, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["backup"]
    assert list(Path(server.backups.server_backup_directory).glob("*.bsmbackup"))
    assert ws.experiment_state((original / "level.dat").read_bytes())["gametest"]
