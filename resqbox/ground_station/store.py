"""SQLite storage for the ground station (stdlib sqlite3, one file)."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id      INTEGER NOT NULL,
    msg_id         INTEGER NOT NULL,
    crash_time     INTEGER NOT NULL,
    lat REAL, lon REAL,
    flags          TEXT,
    first_seen     REAL NOT NULL,
    first_path     TEXT NOT NULL,
    report         TEXT,
    severity       TEXT,
    eta_min        INTEGER,
    ambulance_base TEXT,
    dispatched_at  REAL,
    volunteer_id   INTEGER,
    accepted_at    REAL,
    accepted_path  TEXT,
    notified       TEXT DEFAULT '[]',
    escalated_at   REAL,
    resolved_at    REAL,
    last_copy_at   REAL,
    acks_sent      INTEGER DEFAULT 0,
    UNIQUE(device_id, msg_id)
);
CREATE TABLE IF NOT EXISTS receptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER, ptype TEXT, path TEXT, retry INTEGER, received_at REAL, duplicate INTEGER
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER, ts REAL, kind TEXT, text TEXT
);
CREATE TABLE IF NOT EXISTS handoffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER, service TEXT, ts REAL, payload TEXT
);
CREATE TABLE IF NOT EXISTS rejected (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL, path TEXT, reason TEXT, hex TEXT
);
CREATE TABLE IF NOT EXISTS volunteers (
    id INTEGER PRIMARY KEY, name TEXT, kind TEXT, lat REAL, lon REAL, last_seen REAL
);
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY, label TEXT, vehicle TEXT
);
"""


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # generic helpers
    def x(self, sql, *args):
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur

    def one(self, sql, *args):
        r = self.db.execute(sql, args).fetchone()
        return dict(r) if r else None

    def all(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    # domain helpers
    def event(self, alert_id, kind, text, ts=None):
        self.x("INSERT INTO events(alert_id, ts, kind, text) VALUES (?,?,?,?)", alert_id, ts or time.time(), kind, text)

    def alert_by_key(self, device_id, msg_id):
        return self.one("SELECT * FROM alerts WHERE device_id=? AND msg_id=?", device_id, msg_id)

    def alert(self, alert_id):
        return self.one("SELECT * FROM alerts WHERE id=?", alert_id)

    def update_alert(self, alert_id, **fields):
        cols = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE alerts SET {cols} WHERE id=?", *[json.dumps(v) if isinstance(v, (list, dict)) else v
                                                        for v in fields.values()], alert_id)
