"""Synthetic player data only; no real account identifiers or world records."""

import os
import struct

import pytest

from bedrock_server_manager.core.server import player_recovery as recovery
from bedrock_server_manager.core.server.file_manager import FileManagerError


def tag(kind, name, payload):
    encoded = name.encode()
    return bytes([kind]) + struct.pack("<H", len(encoded)) + encoded + payload


def compound(*tags):
    return b"\x0a\x00\x00" + b"".join(tags) + b"\x00"


def string(name, value):
    encoded = value.encode()
    return tag(8, name, struct.pack("<H", len(encoded)) + encoded)


def integer(name, value):
    return tag(3, name, struct.pack("<i", value))


def player(level, item, uid, permission, slot=None):
    inventory = (
        b"\x0a"
        + struct.pack("<i", 1)
        + string("Name", item)
        + tag(1, "Count", b"\x01")
        + (tag(1, "Slot", struct.pack("<b", slot)) if slot is not None else b"")
        + b"\x00"
    )
    return compound(
        integer("PlayerLevel", level),
        tag(5, "PlayerLevelProgress", struct.pack("<f", 0.5)),
        tag(9, "Inventory", inventory),
        tag(9, "Pos", b"\x05" + struct.pack("<i3f", 3, 1.0, 64.0, 3.0)),
        integer("DimensionId", 0),
        tag(4, "UniqueID", struct.pack("<q", uid)),
        integer("permissionsLevel", permission),
        integer("PlayerGameMode", permission),
        string("UnknownMetadata", str(uid)),
    )


def top_payloads(value):
    raw, tags = recovery._tags(value)
    return {
        path[0]: raw[slice(start, end)]
        for path, (_, start, end) in tags.items()
        if len(path) == 1
    }


def test_merge_preserves_identity_and_unknown_fields():
    local = player(19, "minecraft:diamond", 1, 2)
    target = player(0, "minecraft:stick", 2, 0)
    result = recovery._merge(local, target)
    source_tags, target_tags, result_tags = map(top_payloads, (local, target, result))
    for key, value in result_tags.items():
        assert value == (
            source_tags[key] if key in recovery.FIELDS else target_tags[key]
        )
    assert recovery._summary(b"~local_player", local, [])["level"] == 19
    assert recovery._summary(b"~local_player", local, [])["inventory"] == [
        {"name": "minecraft:diamond", "count": 1, "slot": None}
    ]
    with pytest.raises(FileManagerError):
        recovery._merge(compound(integer("PlayerLevel", 3)), target)


@pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"),
    reason="Recovery uses POSIX no-follow descriptors",
)
def test_native_recovery_preserves_every_other_record_and_original(tmp_path):
    leveldb = pytest.importorskip("leveldb")
    original = tmp_path / "worlds" / "Original"
    original.mkdir(parents=True)
    (original / "level.dat").write_bytes(b"unchanged world metadata")
    (original / "levelname.txt").write_bytes(b"Original")
    (original / "behavior_packs").mkdir()
    (original / "behavior_packs" / "manifest.json").write_bytes(b"{}")
    values = {
        b"~local_player": player(19, "minecraft:diamond", 1, 2),
        b"player_server_test-target": player(0, "minecraft:stick", 2, 0),
        b"player_server_other": player(5, "minecraft:apple", 3, 0),
        b"player_identity-target": compound(
            string("ServerId", "player_server_test-target")
        ),
        b"player_identity-other": compound(string("ServerId", "player_server_other")),
        b"chunk_record": b"preserve every unrelated world byte",
    }
    db = leveldb.LevelDB(
        str(original / "db"), True, leveldb.CompressionType.ZlibRawCompression
    )
    for key, value in values.items():
        db.put(key, value)
    db.close(compact=True)
    before = recovery._tree_revision(original, None)
    preview = recovery.inspect(tmp_path, "Original")
    assert recovery._tree_revision(original, None) == before
    assert preview["revision"] == before[0]
    assert len(preview["records"]) == 3
    target = "player_server_test-target"
    with pytest.raises(FileManagerError, match="already exists"):
        recovery.recover(tmp_path, "Original", "original", target, preview["revision"])
    with pytest.raises(FileManagerError, match="changed"):
        recovery.recover(tmp_path, "Original", "Bad", target, "a" * 64)
    with pytest.raises(FileManagerError, match="unavailable"):
        recovery.recover(
            tmp_path, "Original", "Bad", "player_server_absent", preview["revision"]
        )
    assert not (tmp_path / "worlds/Bad").exists()
    recovery.recover(tmp_path, "Original", "Recovered", target, preview["revision"])
    assert recovery._tree_revision(original, None) == before
    recovered = tmp_path / "worlds/Recovered"
    db = leveldb.LevelDB(str(recovered / "db"))
    result = dict(db.iterate())
    db.close()
    assert result.keys() == values.keys()
    for key, value in values.items():
        expected = (
            recovery._merge(values[b"~local_player"], value)
            if key == target.encode()
            else value
        )
        assert result[key] == expected
    assert (recovered / "level.dat").read_bytes() == (
        original / "level.dat"
    ).read_bytes()
    assert (recovered / "behavior_packs/manifest.json").read_bytes() == b"{}"


def test_inventory_slots_are_observed_not_inferred():
    for slot in (0, 8, 35, None, -1):
        value = player(5, "minecraft:apple", 1, 0, slot)
        summary = recovery._summary(b"~local_player", value, [])
        assert summary["inventory"] == [
            {
                "name": "minecraft:apple",
                "count": 1,
                "slot": slot if slot != -1 else None,
            }
        ]
