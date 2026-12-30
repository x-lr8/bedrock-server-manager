"""Read-only diagnostics using synthetic Bedrock data."""

import json
import os
import struct
from contextlib import contextmanager

import pytest

from bedrock_server_manager.core.server import player_recovery as pr
from bedrock_server_manager.core.server import world_health as health

from .test_player_recovery import compound, integer, player, string

PACK = "00000000-0000-4000-8000-000000000001"
MISSING = "00000000-0000-4000-8000-000000000002"

pytestmark = pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"),
    reason="Offline world inspection uses POSIX no-follow descriptors",
)


def source(tmp_path):
    world = tmp_path / "worlds/Original"
    (world / "db").mkdir(parents=True)
    nbt = compound(integer("GameType", 0))
    (world / "level.dat").write_bytes(struct.pack("<II", 10, len(nbt)) + nbt)
    (world / "db/CURRENT").write_text("MANIFEST-000001\n")
    (world / "db/MANIFEST-000001").write_bytes(b"synthetic")
    return world


def test_read_only_report_and_pack_diagnostics(tmp_path, monkeypatch):
    world = source(tmp_path)
    (world / "world_behavior_packs.json").write_text(
        json.dumps(
            [
                {"pack_id": PACK, "version": [1, 0, 0]},
                {"pack_id": MISSING, "version": [1, 0, 0]},
            ]
        )
    )
    pack = tmp_path / "behavior_packs/Synthetic"
    pack.mkdir(parents=True)
    (pack / "manifest.json").write_text(
        json.dumps(
            {
                "header": {"uuid": PACK, "version": [1, 0, 0]},
                "dependencies": [
                    {"module_name": "@minecraft/server", "version": "2.0.0-beta"}
                ],
            }
        )
    )
    values = {
        pr.LOCAL: player(12, "minecraft:apple", 1, 0),
        b"player_server_linked": player(0, "minecraft:air", 2, 0),
        b"player_server_unlinked": b"unsupported",
    }
    accounts = {
        b"player_linked": b"player_server_linked",
        b"player_missing": b"player_server_missing",
    }

    @contextmanager
    def fake_db(path):
        assert path != world / "db"
        # Simulate native engine modifying its private copy only.
        (path / "synthetic-lock").write_text("private")
        yield object()

    monkeypatch.setattr(pr, "_database", fake_db)
    monkeypatch.setattr(pr, "_records", lambda *_: (values, accounts))
    before = pr._tree_revision(world, None)
    result = health.inspect(tmp_path, "Original")
    assert pr._tree_revision(world, None) == before
    assert list((tmp_path / "worlds").iterdir()) == [world]
    assert result["metadata"] == "readable"
    assert result["database"] == "player_records_readable"
    assert result["pack_references"] == 2
    assert result["missing_packs"] == [
        {"kind": "behavior", "pack_id": MISSING, "version": [1, 0, 0]}
    ]
    assert len(result["records"]) == 3
    findings = " ".join(f["message"] for f in result["findings"])
    for expected in (
        "missing server player records",
        "no recognized identity reference",
        "empty recorded inventory and zero XP",
        "unsupported or incomplete",
        "No matching local manifest",
        "requests beta scripting APIs",
    ):
        assert expected in findings


def test_invalid_manifest_never_opens_database(tmp_path, monkeypatch):
    world = source(tmp_path)
    (world / "db/CURRENT").write_text("../../outside")
    monkeypatch.setattr(
        pr, "_database", lambda _: pytest.fail("opened invalid database")
    )
    before = pr._tree_revision(world, None)
    report = health.inspect(tmp_path, "Original")
    assert report["database"] == "unavailable"
    assert any("CURRENT" in f["message"] for f in report["findings"])
    assert pr._tree_revision(world, None) == before


def test_native_read_only_report(tmp_path):
    leveldb = pytest.importorskip("leveldb")
    world = source(tmp_path)
    for path in (world / "db").iterdir():
        path.unlink()
    (world / "db").rmdir()
    db = leveldb.LevelDB(
        str(world / "db"), True, leveldb.CompressionType.ZlibRawCompression
    )
    db.put(pr.LOCAL, player(12, "minecraft:apple", 1, 0))
    db.put(b"player_server_linked", player(5, "minecraft:stick", 2, 0))
    db.put(b"player_linked", compound(string("ServerId", "player_server_linked")))
    db.close(compact=True)
    before = pr._tree_revision(world, None)
    report = health.inspect(tmp_path, "Original")
    assert report["database"] == "player_records_readable"
    assert len(report["records"]) == 2
    assert pr._tree_revision(world, None) == before


def test_unreadable_references_and_linked_packs_are_not_reported_as_healthy(
    tmp_path, monkeypatch
):
    world = source(tmp_path)
    (world / "world_behavior_packs.json").write_text("[invalid")
    external = tmp_path / "external"
    external.mkdir()
    (external / "manifest.json").write_text(
        json.dumps({"header": {"uuid": PACK, "version": [1, 0, 0]}})
    )
    (tmp_path / "behavior_packs").mkdir()
    (tmp_path / "behavior_packs/Linked").symlink_to(external, target_is_directory=True)
    (world / "world_resource_packs.json").write_text(
        json.dumps([{"pack_id": PACK, "version": [1, 0, 0]}])
    )

    @contextmanager
    def fake_db(path):
        yield object()

    monkeypatch.setattr(pr, "_database", fake_db)
    monkeypatch.setattr(pr, "_records", lambda *_: ({}, {}))
    report = health.inspect(tmp_path, "Original")
    assert report["pack_references"] is None
    assert any("could not be fully read" in f["message"] for f in report["findings"])
    assert any("No matching local manifest" in f["message"] for f in report["findings"])


def test_missing_pack_copy_preserves_all_other_world_bytes(tmp_path):
    world = source(tmp_path)
    (world / "db/000002.ldb").write_bytes(b"synthetic player and terrain bytes")
    refs = [
        {"pack_id": PACK, "version": [1, 0, 0], "extra": "keep"},
        {"pack_id": MISSING, "version": [1, 0, 0]},
    ]
    (world / "world_behavior_packs.json").write_text(json.dumps(refs))
    pack = tmp_path / "behavior_packs/Synthetic"
    pack.mkdir(parents=True)
    (pack / "manifest.json").write_text(
        json.dumps({"header": {"uuid": PACK, "version": [1, 0, 0]}})
    )
    revision = pr._tree_revision(world, None)[0]
    selected = [{"kind": "behavior", "pack_id": MISSING, "version": [1, 0, 0]}]
    health.copy_without_missing_packs(tmp_path, "Original", "Clean", revision, selected)
    clean = world.parent / "Clean"
    assert json.loads((clean / "world_behavior_packs.json").read_text()) == refs[:1]
    for path in world.rglob("*"):
        if path.is_file() and path.name != "world_behavior_packs.json":
            assert (clean / path.relative_to(world)).read_bytes() == path.read_bytes()
    assert pr._tree_revision(world, None)[0] == revision
    with pytest.raises(pr.fm.FileManagerError, match="already exists"):
        health.copy_without_missing_packs(
            tmp_path, "Original", "Clean", revision, selected
        )


def test_missing_pack_copy_rejects_stale_or_incomplete_review(tmp_path):
    world = source(tmp_path)
    (world / "world_behavior_packs.json").write_text(
        json.dumps([{"pack_id": MISSING, "version": [1, 0, 0]}])
    )
    selected = [{"kind": "behavior", "pack_id": MISSING, "version": [1, 0, 0]}]
    revision = pr._tree_revision(world, None)[0]
    with pytest.raises(pr.fm.FileManagerError, match="changed since preview"):
        health.copy_without_missing_packs(
            tmp_path, "Original", "Clean", "a" * 64, selected
        )
    pack = tmp_path / "behavior_packs/Synthetic"
    pack.mkdir(parents=True)
    (pack / "manifest.json").write_text(
        json.dumps({"header": {"uuid": MISSING, "version": [1, 0, 0]}})
    )
    with pytest.raises(pr.fm.FileManagerError, match="changed or are incomplete"):
        health.copy_without_missing_packs(
            tmp_path, "Original", "Clean", revision, selected
        )
    assert not (world.parent / "Clean").exists()
    (pack / "manifest.json").write_text("invalid")
    with pytest.raises(pr.fm.FileManagerError, match="changed or are incomplete"):
        health.copy_without_missing_packs(
            tmp_path, "Original", "Clean", revision, selected
        )
    assert not (world.parent / "Clean").exists()
    assert pr._tree_revision(world, None)[0] == revision
