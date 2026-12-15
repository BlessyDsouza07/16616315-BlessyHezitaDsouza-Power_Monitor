"""SQLite connection, schema, immutability triggers and seed helpers."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from . import config

BASE_DIR = Path(__file__).resolve().parent.parent


def db_path() -> Path:
    override = os.environ.get("POWER_MONITOR_DB")
    if override:
        return Path(override)
    return BASE_DIR / "data" / "power_monitor.db"


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_packets (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    packet_id TEXT NOT NULL UNIQUE,
    meter_id TEXT NOT NULL,
    ts_raw TEXT NOT NULL,
    ts_utc TEXT NOT NULL,
    kw REAL,
    kwh_total REAL,
    is_fault INTEGER NOT NULL DEFAULT 0,
    received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_raw_meter_ts ON raw_packets(meter_id, ts_utc);
CREATE INDEX IF NOT EXISTS idx_raw_ts ON raw_packets(ts_utc);

CREATE TRIGGER IF NOT EXISTS raw_packets_no_update
BEFORE UPDATE ON raw_packets
BEGIN
    SELECT RAISE(ABORT, 'raw_packets is append-only: UPDATE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS raw_packets_no_delete
BEFORE DELETE ON raw_packets
BEGIN
    SELECT RAISE(ABORT, 'raw_packets is append-only: DELETE is forbidden');
END;

CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    packet_id TEXT NOT NULL,
    field TEXT NOT NULL CHECK (field IN ('kw', 'kwh_total')),
    corrected_value REAL NOT NULL,
    reason TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (packet_id) REFERENCES raw_packets(packet_id)
);
CREATE INDEX IF NOT EXISTS idx_corr_packet ON corrections(packet_id);

CREATE TRIGGER IF NOT EXISTS corrections_no_update
BEFORE UPDATE ON corrections
BEGIN
    SELECT RAISE(ABORT, 'corrections ledger is append-only: UPDATE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS corrections_no_delete
BEFORE DELETE ON corrections
BEGIN
    SELECT RAISE(ABORT, 'corrections ledger is append-only: DELETE is forbidden');
END;

CREATE TABLE IF NOT EXISTS machines (
    machine_id TEXT PRIMARY KEY,
    cell TEXT NOT NULL,
    machine_type TEXT NOT NULL,
    rated_max_kw REAL NOT NULL,
    off_below_kw REAL NOT NULL,
    idle_max_kw REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS meter_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_id TEXT NOT NULL,
    machine_id TEXT NOT NULL REFERENCES machines(machine_id),
    valid_from_utc TEXT NOT NULL,
    valid_to_utc TEXT,
    ct_ratio REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS idx_assign_meter ON meter_assignments(meter_id, valid_from_utc);

CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    pin TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL,
    display_name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    username TEXT NOT NULL REFERENCES users(username),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_acks (
    alert_id TEXT PRIMARY KEY,
    acked_by TEXT NOT NULL REFERENCES users(username),
    acked_at TEXT NOT NULL,
    rca_note TEXT NOT NULL DEFAULT ''
);
"""


def init_db() -> None:
    """Create schema and seed reference data. Safe to call repeatedly."""
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        seed(conn)
        conn.commit()
    finally:
        conn.close()


def seed(conn: sqlite3.Connection) -> None:
    for mid, cell, mtype, rated, off, idle_max in config.MACHINES:
        conn.execute(
            """INSERT OR IGNORE INTO machines
               (machine_id, cell, machine_type, rated_max_kw, off_below_kw, idle_max_kw)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (mid, cell, mtype, rated, off, idle_max),
        )

    count = conn.execute("SELECT COUNT(*) AS n FROM meter_assignments").fetchone()["n"]
    if count == 0:
        for a in config.METER_ASSIGNMENTS:
            conn.execute(
                """INSERT INTO meter_assignments
                   (meter_id, machine_id, valid_from_utc, valid_to_utc, ct_ratio)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    a["meter_id"],
                    a["machine_id"],
                    a["valid_from_utc"],
                    a["valid_to_utc"],
                    a["ct_ratio"],
                ),
            )

    for username, pin, role, display in config.USERS:
        conn.execute(
            """INSERT OR IGNORE INTO users (username, pin, role, display_name)
               VALUES (?, ?, ?, ?)""",
            (username, pin, role, display),
        )


def get_machines(conn: sqlite3.Connection) -> dict[str, dict]:
    rows = conn.execute("SELECT * FROM machines ORDER BY machine_id").fetchall()
    return {r["machine_id"]: dict(r) for r in rows}
