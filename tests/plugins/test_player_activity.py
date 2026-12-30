from pathlib import Path

from bedrock_server_manager.events.player import (
    PlayerSnapshot,
    PlayerTransition,
    publish_player_snapshot,
)
from bedrock_server_manager.plugins.default.player_activity import (
    ActivityStore,
    PluginSettings,
    dashboard,
)


def transition(
    seq,
    action="connected",
    generation="g1",
    reason="observed",
    server="test",
    xuid="123",
):
    return PlayerTransition(
        server_name=server,
        generation=generation,
        sequence=seq,
        name="Sample Player",
        xuid=xuid,
        action=action,
        reason=reason,
    )


def test_sessions_deduplicate_and_incomplete_on_restart(tmp_path):
    store = ActivityStore(tmp_path / "activity.sqlite3")
    store.initialize()
    settings = PluginSettings(servers=["test"])
    store.transition(transition(1), settings, 1000)
    store.transition(transition(1), settings, 1010)
    store.transition(transition(2), settings, 1020)
    store.transition(transition(3, "disconnected"), settings, 1600)
    store.transition(transition(2), settings, 1700)
    store.transition(transition(4), settings, 1800)
    before = store.report(settings, 1810, "")
    assert before["totals"] == dict(
        players=1, sessions=2, online=1, incomplete=0, seconds=600
    )
    store.initialize()
    after = store.report(settings, 2000, "")
    assert after["totals"] == dict(
        players=1, sessions=2, online=0, incomplete=1, seconds=600
    )
    store.transition(transition(5, "disconnected"), settings, 2100)
    assert store.report(settings, 2100, "") == after


def test_scope_exit_snapshot_retention_and_dashboard(tmp_path):
    store = ActivityStore(tmp_path / "activity.sqlite3")
    store.initialize()
    settings = PluginSettings(servers=["test", "other"], retention_days=1)
    store.transition(transition(1, server="not-selected"), settings, 100)
    store.transition(transition(1), settings, 200)
    store.transition(transition(2, "disconnected", reason="server_exit"), settings, 300)
    store.transition(transition(1, generation="g2"), settings, 400)
    store.reconcile("test", [], settings, 500)
    store.transition(transition(1, server="other"), settings, 600)
    store.transition(transition(2, "disconnected", server="other"), settings, 1200)
    report = store.report(settings, 1300, "test")
    assert report["totals"]["incomplete"] == 2
    assert len(report["fleet"]) == 2
    assert report["totals"]["seconds"] == 0
    assert report["totals"]["sessions"] == 2
    assert dashboard(report, settings, "test", 1300)["type"] == "Container"
    store.transition(transition(2, generation="g2"), settings, 1500)
    store.prune(PluginSettings(retention_days=1), 1600)
    assert store.report(settings, 1700, "")["totals"]["online"] == 0
    store.prune(settings, 90000)
    assert store.report(settings, 90000, "")["totals"]["sessions"] == 0


async def test_plugin_lifecycle_and_events(
    app_context,
    running_app,
    admin_auth_client,
    plugin_factory,
    real_bedrock_server,
    auth_client,
    unauth_client,
):
    from bedrock_server_manager.plugins.default import player_activity

    plugin = await plugin_factory(
        "player_activity", Path(player_activity.__file__).read_text()
    )
    assert plugin is not None
    response = await admin_auth_client.get("/player_activity/ui")
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert (await auth_client.get("/player_activity/ui")).status_code == 403
    assert (await unauth_client.get("/player_activity/ui")).status_code == 401
    # Set settings through own API, not the BSM database.
    result = await plugin.set_plugin_settings(
        dict(servers=["test_server"], retention_days=90)
    )
    assert result.status == "success", result
    subscription = await app_context.events.emit(
        "after_server_player_connected",
        transition(1, server="test_server").model_dump(),
    )
    assert subscription.rejection_reason is None
    await publish_player_snapshot(
        app_context.events,
        PlayerSnapshot(
            server_name="test_server",
            player_count=1,
            players=[dict(name="Sample Player", xuid="123")],
        ),
    )
    response = await admin_auth_client.get("/player_activity/ui?server=test_server")
    assert response.status_code == 200
    assert "Sample Player" in response.text
    await app_context.events.emit(
        "after_server_player_disconnected",
        transition(2, "disconnected", server="test_server").model_dump(),
    )
    report = plugin.store.report(
        PluginSettings(servers=["test_server"]),
        __import__("time").time(),
        "test_server",
    )
    assert report["totals"]["online"] == 0
    assert report["totals"]["sessions"] == 1
    await app_context.plugin_manager.unload_plugins()
    assert (await admin_auth_client.get("/player_activity/ui")).status_code == 404


def test_fleet_time_deduplicates_overlapping_sessions_and_marks_gap(tmp_path):
    store = ActivityStore(tmp_path / "activity.sqlite3")
    store.initialize()
    settings = PluginSettings(servers=["test", "other"])
    store.transition(transition(1), settings, 1000)
    store.transition(transition(1, server="other"), settings, 1200)
    store.transition(transition(2, "disconnected"), settings, 1600)
    store.transition(transition(2, "disconnected", server="other"), settings, 1800)
    assert store.report(settings, 1800, "")["totals"]["seconds"] == 800
    assert store.report(settings, 1800, "test")["totals"]["seconds"] == 600
    store.transition(transition(3), settings, 1900)
    store.invalidate_open()
    store.transition(transition(4, "disconnected"), settings, 2000)
    assert store.report(settings, 2000, "")["totals"]["incomplete"] == 1
    assert store.report(settings, 2000, "")["totals"]["seconds"] == 800
