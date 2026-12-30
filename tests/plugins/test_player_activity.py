from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bedrock_server_manager.events.player import (
    PlayerSnapshot,
    PlayerTransition,
    publish_player_snapshot,
)
from bedrock_server_manager.plugins.default.player_activity import (
    ActivityStore,
    PluginSettings,
    dashboard,
    period_start,
    timestamp,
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
    assert len(report["fleet"]) == 1
    assert len(store.report(settings, 1300, "")["fleet"]) == 2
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
    await real_bedrock_server.configuration.update(
        "custom.bsm_display_name", "DEV - Sample"
    )
    schema = app_context.plugin_service.get_settings_schema("player_activity")
    assert (
        schema["properties"]["servers"]["items"]["x-bsm-choice-labels"]["test_server"]
        == "DEV - Sample"
    )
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
    assert "DEV - Sample" in response.text
    assert "All servers · All players" in response.text
    filtered = await admin_auth_client.get(
        "/player_activity/ui?activity_server=test_server&activity_player=Sample%20Player&activity_period=today&browser_timezone=America%2FLos_Angeles"
    )
    assert filtered.status_code == 200, filtered.text
    assert "DEV - Sample · Sample Player · Today" in filtered.text
    assert "America/Los_Angeles" in filtered.text
    assert (
        await admin_auth_client.get("/player_activity/ui?activity_period=invalid")
    ).status_code == 422
    assert (
        "Timezone: UTC"
        in (
            await admin_auth_client.get(
                "/player_activity/ui?browser_timezone=Invalid/Zone"
            )
        ).text
    )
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


def test_chart_and_date_filter_cross_unix_epoch(tmp_path):
    zone = ZoneInfo("America/Los_Angeles")
    store = ActivityStore(tmp_path / "activity.sqlite3")
    store.initialize()
    settings = PluginSettings(servers=["test"])
    store.transition(transition(1), settings, 1000)
    store.transition(transition(2, "disconnected"), settings, 1600)

    assert timestamp(-1, ZoneInfo("UTC")) == "1969-12-31 23:59:59"
    assert period_start(1800, "today", zone) == -57600
    report = store.report(settings, 1800, "", zone=zone)
    assert len(report["daily"]) == 30
    assert report["daily"][0] == {"day": "1969-12-02", "minutes": 0.0}
    assert report["daily"][-1] == {"day": "1969-12-31", "minutes": 10.0}
    assert report["totals"]["seconds"] == 600
    today = store.report(settings, 1800, "", period="today", zone=zone)
    assert today["daily"] == [{"day": "1969-12-31", "minutes": 10.0}]
    assert today["totals"]["seconds"] == 600


def test_global_dashboard_filters_dates_and_combines_players(tmp_path):
    zone = ZoneInfo("America/Los_Angeles")
    midnight = datetime(2026, 12, 30, tzinfo=zone).timestamp()
    store = ActivityStore(tmp_path / "activity.sqlite3")
    store.initialize()
    settings = PluginSettings(servers=["test", "other"])
    store.transition(transition(1), settings, midnight - 600)
    store.transition(transition(1, server="other"), settings, midnight + 120)
    store.transition(transition(2, "disconnected"), settings, midnight + 600)
    store.transition(
        transition(2, "disconnected", server="other"), settings, midnight + 900
    )
    store.transition(
        transition(1, xuid="456").model_copy(update={"name": "Other Player"}),
        settings,
        midnight + 1200,
    )
    report = store.report(settings, midnight + 1300, "", "Sample Player", "today", zone)
    assert report["totals"] == dict(
        players=1, sessions=2, online=0, incomplete=0, seconds=900
    )
    assert len(report["players"]) == 1
    assert report["players"][0]["seconds"] == 900
    assert report["daily"] == [{"day": "2026-12-30", "minutes": 23.0}]
    assert sorted(row["seconds"] for row in report["fleet"]) == [600, 780]
    only = store.report(settings, midnight + 1300, "other", "", "today", zone)
    assert only["totals"]["seconds"] == 780
    assert len(only["fleet"]) == 1
    assert store.report(settings, midnight + 1300, "")["totals"]["seconds"] == 1500
    view = dashboard(
        report,
        settings,
        "",
        midnight + 1300,
        player="Sample Player",
        period="today",
        zone=zone,
        labels={"test": "Peaceful", "other": "Creative"},
    )
    assert "Peaceful" in str(view) and "Creative" in str(view)
    assert "2026-12-29 23:50:00" in str(view)
