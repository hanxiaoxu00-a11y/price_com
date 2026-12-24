"""SQLite 历史库：站点、运行、商品、每次观测与变更事件。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stations (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    homepage TEXT NOT NULL,
    adapter TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_attempt_at TEXT,
    last_success_at TEXT,
    last_status TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    item_count INTEGER NOT NULL DEFAULT 0,
    stats_json TEXT,
    error TEXT,
    raw_file TEXT,
    meta_json TEXT
);
CREATE TABLE IF NOT EXISTS offers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    delisted_at TEXT,
    current_json TEXT NOT NULL,
    UNIQUE(station_id, external_id)
);
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id INTEGER NOT NULL,
    station_id TEXT NOT NULL,
    run_id INTEGER NOT NULL,
    captured_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    station_id TEXT NOT NULL,
    offer_id INTEGER,
    at TEXT NOT NULL,
    type TEXT NOT NULL,
    old_value REAL,
    new_value REAL,
    summary TEXT NOT NULL DEFAULT '',
    details_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_offers_station ON offers(station_id, status);
CREATE INDEX IF NOT EXISTS idx_obs_offer ON observations(offer_id, captured_at);
CREATE INDEX IF NOT EXISTS idx_obs_run ON observations(run_id);
CREATE INDEX IF NOT EXISTS idx_events_at ON events(at);
CREATE INDEX IF NOT EXISTS idx_events_station ON events(station_id, at);
CREATE INDEX IF NOT EXISTS idx_runs_station ON runs(station_id, id);
"""


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def loads(value: str | None) -> Any:
    if not value:
        return None
    return json.loads(value)


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        current = self.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if current is None:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?)", (SCHEMA_VERSION,)
            )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---------- 站点 ----------
    def sync_stations(self, sites: Iterable[Any]) -> None:
        ids: list[str] = []
        for site in sites:
            ids.append(site.id)
            self.conn.execute(
                """
                INSERT INTO stations(id, name, homepage, adapter, description, enabled)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name, homepage=excluded.homepage, adapter=excluded.adapter,
                    description=excluded.description, enabled=excluded.enabled
                """,
                (site.id, site.name, site.homepage, site.adapter, site.description, int(site.enabled)),
            )
        # 配置里已删除的站点不再启用，但保留历史数据。
        if ids:
            marks = ",".join("?" for _ in ids)
            self.conn.execute(
                f"UPDATE stations SET enabled=0 WHERE id NOT IN ({marks})", ids
            )
        else:
            self.conn.execute("UPDATE stations SET enabled=0")
        self.conn.commit()

    def set_station_status(
        self,
        station_id: str,
        attempt_at: str,
        status: str,
        error: str | None = None,
        success_at: str | None = None,
    ) -> None:
        self.conn.execute(
            """
            UPDATE stations SET last_attempt_at=?, last_status=?, last_error=?,
                last_success_at=COALESCE(?, last_success_at)
            WHERE id=?
            """,
            (attempt_at, status, error, success_at, station_id),
        )
        self.conn.commit()

    def get_stations(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM stations ORDER BY rowid").fetchall()
        return [dict(r) for r in rows]

    def get_station(self, station_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM stations WHERE id=?", (station_id,)).fetchone()
        return dict(row) if row else None

    # ---------- 运行 ----------
    def create_run(self, station_id: str, started_at: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO runs(station_id, started_at, status) VALUES(?, ?, 'running')",
            (station_id, started_at),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        *,
        finished_at: str,
        status: str,
        item_count: int,
        stats: dict[str, Any] | None = None,
        error: str | None = None,
        raw_file: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        self.conn.execute(
            """
            UPDATE runs SET finished_at=?, status=?, item_count=?, stats_json=?, error=?, raw_file=?, meta_json=?
            WHERE id=?
            """,
            (
                finished_at,
                status,
                int(item_count),
                dumps(stats) if stats is not None else None,
                error,
                raw_file,
                dumps(meta) if meta is not None else None,
                run_id,
            ),
        )
        self.conn.commit()

    def last_successful_run(self, station_id: str, exclude_run_id: int | None = None) -> dict[str, Any] | None:
        sql = "SELECT * FROM runs WHERE station_id=? AND status IN ('ok','suspect')"
        params: list[Any] = [station_id]
        if exclude_run_id is not None:
            sql += " AND id<>?"
            params.append(exclude_run_id)
        sql += " ORDER BY id DESC LIMIT 1"
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def recent_runs(self, limit: int = 120) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def all_runs_for_station(self, station_id: str, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM runs WHERE station_id=? ORDER BY id DESC LIMIT ?", (station_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]

    # ---------- 商品 ----------
    @staticmethod
    def _offer_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["current"] = loads(item.pop("current_json"))
        return item

    def get_active_offers(self, station_id: str) -> dict[str, dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM offers WHERE station_id=? AND status='active'", (station_id,)
        ).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            offer = self._offer_row(row)
            assert offer is not None
            result[offer["external_id"]] = offer
        return result

    def get_offer(self, station_id: str, external_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM offers WHERE station_id=? AND external_id=?", (station_id, external_id)
        ).fetchone()
        return self._offer_row(row)

    def insert_offer(self, station_id: str, offer: dict[str, Any], at: str) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO offers(station_id, external_id, name, category, kind, status,
                               first_seen_at, last_seen_at, current_json)
            VALUES(?, ?, ?, ?, ?, 'active', ?, ?, ?)
            """,
            (
                station_id,
                str(offer["external_id"]),
                str(offer["name"]),
                str(offer.get("category") or ""),
                str(offer["kind"]),
                at,
                at,
                dumps(offer),
            ),
        )
        return int(cur.lastrowid)

    def update_offer_seen(self, offer_id: int, offer: dict[str, Any], at: str) -> None:
        self.conn.execute(
            """
            UPDATE offers SET name=?, category=?, kind=?, status='active', last_seen_at=?,
                delisted_at=NULL, current_json=?
            WHERE id=?
            """,
            (
                str(offer["name"]),
                str(offer.get("category") or ""),
                str(offer["kind"]),
                at,
                dumps(offer),
                offer_id,
            ),
        )

    def mark_delisted(self, offer_id: int, at: str) -> None:
        self.conn.execute(
            "UPDATE offers SET status='delisted', delisted_at=? WHERE id=?", (at, offer_id)
        )

    def add_observation(
        self, offer_id: int, station_id: str, run_id: int, captured_at: str, offer: dict[str, Any]
    ) -> None:
        self.conn.execute(
            "INSERT INTO observations(offer_id, station_id, run_id, captured_at, data_json) VALUES(?, ?, ?, ?, ?)",
            (offer_id, station_id, run_id, captured_at, dumps(offer)),
        )

    def add_event(
        self,
        *,
        run_id: int,
        station_id: str,
        offer_id: int | None,
        at: str,
        type: str,
        old_value: float | None = None,
        new_value: float | None = None,
        summary: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO events(run_id, station_id, offer_id, at, type, old_value, new_value, summary, details_json)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                station_id,
                offer_id,
                at,
                type,
                old_value,
                new_value,
                summary,
                dumps(details) if details is not None else None,
            ),
        )

    def commit(self) -> None:
        self.conn.commit()

    # ---------- 看板/命令行读取 ----------
    def all_offers(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM offers ORDER BY station_id, id").fetchall()
        result = []
        for row in rows:
            item = self._offer_row(row)
            assert item is not None
            result.append(item)
        return result

    def all_observations(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT offer_id, station_id, run_id, captured_at, data_json FROM observations ORDER BY offer_id, captured_at, id"
        ).fetchall()
        return [
            {
                "offer_id": r["offer_id"],
                "station_id": r["station_id"],
                "run_id": r["run_id"],
                "captured_at": r["captured_at"],
                "data": loads(r["data_json"]),
            }
            for r in rows
        ]

    def events(self, limit: int | None = None, since: str | None = None) -> list[dict[str, Any]]:
        sql = """
            SELECT e.*, o.name AS offer_name, o.kind AS offer_kind, st.name AS station_name
            FROM events e
            LEFT JOIN offers o ON o.id=e.offer_id
            LEFT JOIN stations st ON st.id=e.station_id
        """
        clauses: list[str] = []
        params: list[Any] = []
        if since:
            clauses.append("e.at>=?")
            params.append(since)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY e.at DESC, e.id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["details"] = loads(item.pop("details_json"))
            result.append(item)
        return result

    def raw_files_older_than_latest(self, keep: int) -> list[str]:
        if keep <= 0:
            return []
        rows = self.conn.execute(
            "SELECT id, raw_file FROM runs WHERE raw_file IS NOT NULL ORDER BY id DESC"
        ).fetchall()
        return [r["raw_file"] for r in rows[keep:]]
