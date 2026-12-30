"""Opt-in, local player connection history; never touches Bedrock world data."""

import asyncio
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from bedrock_server_manager import (
    ExistingServerName,
    PluginBase,
    app_event,
    require_permissions,
    task_loop,
)
from bedrock_server_manager.events.context import PluginEvent
from bedrock_server_manager.events.player import AfterPlayerChange, PlayerTransition
from bedrock_server_manager.utils.threads import run_in_thread
from bedrock_server_manager.web.schemas.users import UserResponse


class PluginSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    servers: list[ExistingServerName] = Field(
        default_factory=list,
        description="Explicitly select servers to track. Empty means no collection.",
    )
    retention_days: int = Field(default=90, ge=1, le=3650)


class ActivityStore:
    """Private, transactional session history with persistent event deduplication."""

    def __init__(self, path: Path):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY,
                    server TEXT NOT NULL, generation TEXT NOT NULL,
                    xuid TEXT NOT NULL, player TEXT NOT NULL,
                    joined REAL NOT NULL, departed REAL,
                    status TEXT NOT NULL, observed REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS session_identity
                    ON sessions(server, generation, xuid, status);
                CREATE INDEX IF NOT EXISTS session_recent ON sessions(observed);
                CREATE TABLE IF NOT EXISTS watermarks (
                    server TEXT NOT NULL, generation TEXT NOT NULL,
                    xuid TEXT NOT NULL, sequence INTEGER NOT NULL,
                    observed REAL NOT NULL,
                    PRIMARY KEY(server, generation, xuid)
                );
                """)
            # A reload/restart is an observation gap, not a known disconnect time.
            db.execute("UPDATE sessions SET status='incomplete' WHERE status='online'")

    def invalidate_open(self) -> None:
        with closing(self.connect()) as db, db:
            db.execute("UPDATE sessions SET status='incomplete' WHERE status='online'")

    def maintain(
        self, db: sqlite3.Connection, settings: PluginSettings, now: float
    ) -> None:
        placeholders = ",".join("?" for _ in settings.servers)
        if placeholders:
            db.execute(
                f"UPDATE sessions SET status='incomplete' WHERE status='online' "
                f"AND server NOT IN ({placeholders})",
                tuple(settings.servers),
            )
        else:
            db.execute("UPDATE sessions SET status='incomplete' WHERE status='online'")
        cutoff = now - settings.retention_days * 86400
        db.execute(
            "DELETE FROM sessions WHERE status!='online' AND observed < ?", (cutoff,)
        )
        db.execute(
            """DELETE FROM watermarks WHERE observed < ? AND NOT EXISTS (
                SELECT 1 FROM sessions s WHERE s.server=watermarks.server
                AND s.generation=watermarks.generation AND s.xuid=watermarks.xuid
                AND s.status='online')""",
            (cutoff,),
        )

    def prune(self, settings: PluginSettings, now: float) -> None:
        with closing(self.connect()) as db, db:
            self.maintain(db, settings, now)

    def transition(
        self, event: PlayerTransition, settings: PluginSettings, now: float
    ) -> None:
        with closing(self.connect()) as db, db:
            self.maintain(db, settings, now)
            if event.server_name not in settings.servers:
                return
            identity = (event.server_name, event.generation, event.xuid)
            previous = db.execute(
                "SELECT sequence FROM watermarks WHERE server=? AND generation=? AND xuid=?",
                identity,
            ).fetchone()
            if previous and previous["sequence"] >= event.sequence:
                return
            db.execute(
                """INSERT INTO watermarks VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(server, generation, xuid) DO UPDATE SET
                sequence=excluded.sequence, observed=excluded.observed""",
                (*identity, event.sequence, now),
            )
            if event.action == "connected":
                # A new process cannot inherit an open connection from an old process.
                db.execute(
                    """UPDATE sessions SET status='incomplete' WHERE server=? AND xuid=?
                    AND generation!=? AND status='online'""",
                    (event.server_name, event.xuid, event.generation),
                )
                existing = db.execute(
                    """SELECT 1 FROM sessions WHERE server=? AND generation=? AND xuid=?
                    AND status='online'""",
                    identity,
                ).fetchone()
                if not existing:
                    db.execute(
                        """INSERT INTO sessions(server,generation,xuid,player,joined,status,observed)
                        VALUES (?, ?, ?, ?, ?, 'online', ?)""",
                        (*identity, event.name, now, now),
                    )
            else:
                db.execute(
                    """UPDATE sessions SET
                    status=CASE WHEN ?='observed' AND joined<=? THEN 'complete' ELSE 'incomplete' END,
                    departed=CASE WHEN ?='observed' AND joined<=? THEN ? ELSE NULL END,
                    observed=? WHERE server=? AND generation=? AND xuid=? AND status='online'""",
                    (event.reason, now, event.reason, now, now, now, *identity),
                )

    def reconcile(
        self, server: str, xuids: list[str], settings: PluginSettings, now: float
    ) -> None:
        """A snapshot can invalidate a missing connection, never invent a join."""
        with closing(self.connect()) as db, db:
            self.maintain(db, settings, now)
            if server not in settings.servers:
                return
            active = set(xuids)
            for row in db.execute(
                "SELECT id,xuid FROM sessions WHERE server=? AND status='online'",
                (server,),
            ):
                if row["xuid"] not in active:
                    db.execute(
                        "UPDATE sessions SET status='incomplete', observed=? WHERE id=?",
                        (now, row["id"]),
                    )

    def report(
        self, settings: PluginSettings, now: float, server: str
    ) -> dict[str, Any]:
        with closing(self.connect()) as db, db:
            self.maintain(db, settings, now)
            condition = "WHERE server=?" if server else ""
            params = (server,) if server else ()
            totals = dict(
                db.execute(
                    f"""SELECT COUNT(DISTINCT xuid) AS players, COUNT(*) AS sessions,
                    SUM(status='online') AS online, SUM(status='incomplete') AS incomplete,
                    SUM(CASE WHEN status='complete' THEN departed-joined ELSE 0 END) AS seconds
                    FROM sessions {condition}""",
                    params,
                ).fetchone()
            )
            fleet = [
                dict(row)
                for row in db.execute(
                    """SELECT server, COUNT(DISTINCT xuid) AS players, COUNT(*) AS sessions,
                SUM(status='online') AS online,
                SUM(CASE WHEN status='complete' THEN departed-joined ELSE 0 END) AS seconds
                FROM sessions GROUP BY server ORDER BY server LIMIT 200"""
                )
            ]
            known_servers = {row["server"] for row in fleet}
            fleet.extend(
                dict(server=name, players=0, sessions=0, online=0, seconds=0)
                for name in settings.servers
                if name not in known_servers
            )
            fleet.sort(key=lambda row: row["server"])
            if not server:
                # Union overlapping confirmed intervals for the same account.
                seconds = 0.0
                last_xuid = None
                end = 0.0
                for row in db.execute(
                    "SELECT xuid, joined, departed FROM sessions WHERE status='complete' ORDER BY xuid, joined"
                ):
                    if row["xuid"] != last_xuid:
                        last_xuid, end = row["xuid"], row["joined"]
                    seconds += max(0.0, row["departed"] - max(end, row["joined"]))
                    end = max(end, row["departed"])
                totals["seconds"] = seconds
            players = [
                dict(row)
                for row in db.execute(
                    f"""SELECT server, xuid,
                (SELECT p.player FROM sessions p WHERE p.server=s.server AND p.xuid=s.xuid
                ORDER BY p.observed DESC,p.id DESC LIMIT 1) AS player,
                MIN(joined) AS first_seen, MAX(observed) AS last_seen,
                COUNT(*) AS sessions, SUM(status='online') AS online,
                AVG(CASE WHEN status='complete' THEN departed-joined END) AS average,
                MAX(CASE WHEN status='complete' THEN departed-joined END) AS longest,
                SUM(CASE WHEN status='complete' THEN departed-joined ELSE 0 END) AS seconds
                FROM sessions s {condition} GROUP BY server,xuid
                ORDER BY last_seen DESC LIMIT 200""",
                    params,
                )
            ]
            sessions = [
                dict(row)
                for row in db.execute(
                    f"""SELECT server, player, joined, departed, status FROM sessions {condition}
                ORDER BY (status='online') DESC, joined DESC, id DESC LIMIT 100""",
                    params,
                )
            ]
            cutoff = now - 30 * 86400
            daily = [
                dict(row)
                for row in db.execute(
                    """SELECT date(departed,'unixepoch') AS day,
                ROUND(SUM(departed-joined)/3600.0,2) AS hours FROM sessions
                WHERE status='complete' AND departed>=?"""
                    + (" AND server=?" if server else "")
                    + " GROUP BY day ORDER BY day",
                    (cutoff, *params),
                )
            ]
            return dict(
                totals=totals,
                fleet=fleet,
                players=players,
                sessions=sessions,
                daily=daily,
            )


def timestamp(value: float | None) -> str:
    if value is None:
        return "—"
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def duration(seconds: float | None) -> str:
    minutes = max(0, int(seconds or 0)) // 60
    return f"{minutes // 60}h {minutes % 60:02d}m"


def component(kind: str, **props: Any) -> dict[str, Any]:
    return {"type": kind, "props": props}


def card(title: str, *children: dict[str, Any]) -> dict[str, Any]:
    return {"type": "Card", "props": {"title": title}, "children": list(children)}


def dashboard(
    report: dict[str, Any], settings: PluginSettings, server: str, now: float
) -> dict[str, Any]:
    totals = report["totals"]
    return {
        "type": "Container",
        "refreshInterval": 30,
        "children": [
            component("Text", content="Player Activity", variant="h1"),
            component(
                "Text",
                content="Connection history from observed server events. All timestamps are UTC. Connected time includes idle time; incomplete sessions are excluded from confirmed totals.",
            ),
            component(
                "Text",
                content="Tracking: "
                + (
                    ", ".join(settings.servers)
                    or "No servers selected. Configure this plugin to begin recording."
                )
                + f" · Retention: {settings.retention_days} days",
            ),
            card(
                "Fleet overview",
                component(
                    "Table",
                    headers=[
                        "Server",
                        "Players",
                        "Observed online",
                        "Sessions",
                        "Confirmed time",
                    ],
                    rows=[
                        [
                            r["server"],
                            r["players"],
                            r["online"],
                            r["sessions"],
                            duration(r["seconds"]),
                        ]
                        for r in report["fleet"]
                    ],
                ),
            ),
            {
                "type": "Row",
                "children": [
                    component(
                        "StatCard",
                        label="Observed players",
                        value=totals["players"],
                        icon="Users",
                    ),
                    component(
                        "StatCard",
                        label="Observed online",
                        value=totals["online"] or 0,
                        icon="Activity",
                    ),
                    component(
                        "StatCard",
                        label="Confirmed connected time",
                        value=duration(totals["seconds"]),
                        icon="Clock",
                    ),
                    component(
                        "StatCard",
                        label="Incomplete sessions",
                        value=totals["incomplete"] or 0,
                        icon="AlertCircle",
                    ),
                ],
            },
            component(
                "Text",
                content=f"Details: {server or 'All servers'} · Change the server workspace to view another server. Up to 200 player entries and 100 recent sessions; first/last seen are within retained history.",
            ),
            card(
                "Server session hours by end date (last 30 days, UTC)",
                component(
                    "Chart",
                    type="bar",
                    data=report["daily"],
                    xAxis="day",
                    series=[
                        {
                            "dataKey": "hours",
                            "name": "Hours",
                            "color": "var(--bsm-success)",
                        }
                    ],
                ),
            ),
            card(
                "Player history",
                component(
                    "Table",
                    headers=[
                        "Server",
                        "Gamertag",
                        "First observed",
                        "Last event",
                        "Sessions",
                        "Status",
                        "Confirmed time",
                        "Average session",
                        "Longest session",
                    ],
                    rows=[
                        [
                            r["server"],
                            r["player"],
                            timestamp(r["first_seen"]),
                            timestamp(r["last_seen"]),
                            r["sessions"],
                            "Observed online" if r["online"] else "Not observed online",
                            duration(r["seconds"]),
                            duration(r["average"]) if r["average"] is not None else "—",
                            duration(r["longest"]) if r["longest"] is not None else "—",
                        ]
                        for r in report["players"]
                    ],
                ),
            ),
            card(
                "Recent sessions",
                component(
                    "Table",
                    headers=[
                        "Server",
                        "Gamertag",
                        "Joined",
                        "Left",
                        "Status",
                        "Connected time",
                    ],
                    rows=[
                        [
                            r["server"],
                            r["player"],
                            timestamp(r["joined"]),
                            timestamp(r["departed"]),
                            r["status"],
                            (
                                duration(r["departed"] - r["joined"])
                                if r["status"] == "complete"
                                else (
                                    duration(now - r["joined"]) + " (ongoing)"
                                    if r["status"] == "online"
                                    else "Unknown"
                                )
                            ),
                        ]
                        for r in report["sessions"]
                    ],
                ),
            ),
            component(
                "Text",
                content="History starts when tracking is enabled. Players already connected at that time may not appear until reconnecting. No chat, IP addresses, inventories, or world files are collected.",
            ),
        ],
    }


class PlayerActivityPlugin(PluginBase):
    name = "Player Activity"
    version = "0.1.0"
    author = "x-lr8"
    description = "Optional local connection history and player activity dashboard."
    settings_model = PluginSettings
    permissions = []
    http_permissions = [("view", "View player activity history", ["admin"])]

    async def settings(self) -> PluginSettings:
        return PluginSettings.model_validate(await self.get_plugin_settings())

    @app_event("on_load")
    async def load(self) -> None:
        path = await self.api.runtime.get_plugin_data_path("activity.sqlite3")
        self.store = ActivityStore(path)
        self.lock = asyncio.Lock()
        self.gap = False
        await run_in_thread(self.store.initialize)
        self.api.events.observe(
            "after_server_player_connected",
            self.player_event,
            payload_model=PlayerTransition,
        )
        self.api.events.observe(
            "after_server_player_disconnected",
            self.player_event,
            payload_model=PlayerTransition,
        )
        self.api.events.observe(
            "after_server_players_change",
            self.snapshot_event,
            payload_model=AfterPlayerChange,
        )
        self.router = APIRouter()

        @self.router.get(
            "/player_activity/ui",
            name="Player Activity",
            operation_id="player_activity_native_ui",
            tags=["plugin-json-ui"],
            response_class=JSONResponse,
        )
        async def get_ui(
            request: Request,
            server: str = "",
            user: UserResponse = Security(
                require_permissions, scopes=["plugin:player_activity:view"]
            ),
        ) -> JSONResponse:
            authorization = getattr(request.state, "authorization", None)
            if (
                user.role != "admin"
                or authorization is None
                or authorization.restricted
            ):
                raise HTTPException(403, "Unrestricted administrator access required.")
            async with self.lock:
                settings = await self.settings()
                await self.recover_gap()
                now = time.time()
                report = await run_in_thread(self.store.report, settings, now, server)
            return JSONResponse(
                dashboard(report, settings, server, now),
                headers={"Cache-Control": "no-store"},
            )

    async def recover_gap(self) -> None:
        if self.gap:
            await run_in_thread(self.store.invalidate_open)
            self.gap = False

    async def player_event(self, event: PluginEvent[PlayerTransition]) -> None:
        now = time.time()
        async with self.lock:
            try:
                await self.recover_gap()
                await run_in_thread(
                    self.store.transition, event.payload, await self.settings(), now
                )
            except (Exception, asyncio.CancelledError):
                self.gap = True
                raise

    async def snapshot_event(self, event: PluginEvent[AfterPlayerChange]) -> None:
        now = time.time()
        async with self.lock:
            try:
                await self.recover_gap()
                await run_in_thread(
                    self.store.reconcile,
                    event.payload.server_name,
                    [p.xuid for p in event.payload.players],
                    await self.settings(),
                    now,
                )
            except (Exception, asyncio.CancelledError):
                self.gap = True
                raise

    @task_loop(60)
    async def retention(self) -> None:
        async with self.lock:
            await self.recover_gap()
            await run_in_thread(self.store.prune, await self.settings(), time.time())
