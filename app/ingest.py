"""Ingest, effective-reading resolution, meter assignments and corrections ledger."""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timezone

from . import timeutil
from .db import connect


# ---------------------------------------------------------------------------
# Meter -> machine mapping
# ---------------------------------------------------------------------------
def assignment_at(conn: sqlite3.Connection, meter_id: str, ts_utc: str) -> str | None:
    """Return the machine_id mapped to meter_id at the given UTC storage timestamp."""
    row = conn.execute(
        """SELECT machine_id FROM meter_assignments
           WHERE meter_id = ?
             AND valid_from_utc <= ?
             AND (valid_to_utc IS NULL OR ? < valid_to_utc)
           ORDER BY valid_from_utc DESC LIMIT 1""",
        (meter_id, ts_utc, ts_utc),
    ).fetchone()
    return row["machine_id"] if row else None


def assignment_boundaries(conn: sqlite3.Connection, meter_id: str) -> list[datetime]:
    rows = conn.execute(
        "SELECT valid_from_utc, valid_to_utc FROM meter_assignments WHERE meter_id = ?",
        (meter_id,),
    ).fetchall()
    out: list[datetime] = []
    for r in rows:
        for key in ("valid_from_utc", "valid_to_utc"):
            if r[key]:
                out.append(timeutil.parse_ts(r[key]))
    return out


def list_assignments(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT a.id, a.meter_id, a.machine_id, a.valid_from_utc, a.valid_to_utc,
                  a.ct_ratio, m.cell, m.machine_type
           FROM meter_assignments a JOIN machines m ON m.machine_id = a.machine_id
           ORDER BY a.machine_id, a.valid_from_utc"""
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Effective readings = raw packet + latest correction per field
# ---------------------------------------------------------------------------
def _num_or_none(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be a number or null")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("value must be finite")
    return value


def effective_packets(conn: sqlite3.Connection) -> list[dict]:
    """All raw packets sorted chronologically with correction overrides applied."""
    raw_rows = conn.execute(
        "SELECT * FROM raw_packets ORDER BY ts_utc, seq"
    ).fetchall()
    corr_rows = conn.execute(
        "SELECT packet_id, field, corrected_value FROM corrections ORDER BY id"
    ).fetchall()
    latest: dict[tuple[str, str], float] = {}
    for c in corr_rows:
        latest[(c["packet_id"], c["field"])] = c["corrected_value"]

    packets: list[dict] = []
    for r in raw_rows:
        kw = latest.get((r["packet_id"], "kw"), r["kw"])
        kwh = latest.get((r["packet_id"], "kwh_total"), r["kwh_total"])
        raw_fault = bool(r["is_fault"])
        eff_fault = kw is None or kwh is None or kw < 0 or kwh < 0
        packets.append(
            {
                "seq": r["seq"],
                "packet_id": r["packet_id"],
                "meter_id": r["meter_id"],
                "ts_raw": r["ts_raw"],
                "ts_utc": r["ts_utc"],
                "received_at": r["received_at"],
                "raw_kw": r["kw"],
                "raw_kwh_total": r["kwh_total"],
                "kw": kw,
                "kwh_total": kwh,
                "raw_is_fault": raw_fault,
                "effective_is_fault": eff_fault,
                "corrected_fields": sorted(
                    f for (pid, f) in latest.keys() if pid == r["packet_id"]
                ),
            }
        )
    return packets


def valid_effective_packets(conn: sqlite3.Connection) -> list[dict]:
    return [p for p in effective_packets(conn) if not p["effective_is_fault"]]


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------
def _extract_items(payload) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if isinstance(payload.get("packets"), list) and "packet_id" not in payload:
            return payload["packets"]
        return [payload]
    raise ValueError("payload must be a JSON object, a JSON array, or {'packets': [...]}")


def ingest_packets(conn: sqlite3.Connection, payload) -> dict:
    """Validate and append packets. Idempotent on packet_id (first write wins)."""
    items = _extract_items(payload)
    received_at = timeutil.fmt_utc(datetime.now(timezone.utc))
    summary = {
        "received": len(items),
        "inserted": 0,
        "duplicates": 0,
        "faults": 0,
        "rejected": 0,
        "results": [],
    }
    for idx, item in enumerate(items):
        try:
            if not isinstance(item, dict):
                raise ValueError("packet must be a JSON object")
            packet_id = item.get("packet_id")
            meter_id = item.get("meter_id")
            if not isinstance(packet_id, str) or not packet_id.strip():
                raise ValueError("packet_id must be a non-empty string")
            if not isinstance(meter_id, str) or not meter_id.strip():
                raise ValueError("meter_id must be a non-empty string")
            if "ts" not in item:
                raise ValueError("ts is required")
            if "kw" not in item or "kwh_total" not in item:
                raise ValueError("kw and kwh_total are required (may be null)")
            ts_dt = timeutil.parse_ts(item["ts"])
            kw = _num_or_none(item["kw"])
            kwh = _num_or_none(item["kwh_total"])
            is_fault = int(kw is None or kw < 0 or kwh is None or kwh < 0)
            cur = conn.execute(
                """INSERT OR IGNORE INTO raw_packets
                   (packet_id, meter_id, ts_raw, ts_utc, kw, kwh_total, is_fault, received_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    packet_id.strip(),
                    meter_id.strip(),
                    str(item["ts"]),
                    timeutil.fmt_utc(ts_dt),
                    kw,
                    kwh,
                    is_fault,
                    received_at,
                ),
            )
            if cur.rowcount == 1:
                summary["inserted"] += 1
                summary["faults"] += is_fault
                summary["results"].append(
                    {
                        "index": idx,
                        "packet_id": packet_id,
                        "status": "fault" if is_fault else "inserted",
                    }
                )
            else:
                summary["duplicates"] += 1
                summary["results"].append(
                    {"index": idx, "packet_id": packet_id, "status": "duplicate"}
                )
        except ValueError as exc:
            summary["rejected"] += 1
            summary["results"].append(
                {
                    "index": idx,
                    "packet_id": item.get("packet_id") if isinstance(item, dict) else None,
                    "status": "rejected",
                    "reason": str(exc),
                }
            )
    conn.commit()
    return summary


# ---------------------------------------------------------------------------
# Corrections ledger
# ---------------------------------------------------------------------------
CORRECTION_FIELDS = {"kw", "kwh_total"}


def add_correction(
    conn: sqlite3.Connection,
    *,
    packet_id: str,
    field: str,
    corrected_value: float,
    reason: str,
    created_by: str,
) -> dict:
    if field not in CORRECTION_FIELDS:
        raise ValueError("field must be 'kw' or 'kwh_total'")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("reason is required")
    if isinstance(corrected_value, bool):
        raise ValueError("corrected_value must be a number")
    try:
        value = float(corrected_value)
    except (TypeError, ValueError) as exc:
        raise ValueError("corrected_value must be a number") from exc
    if not math.isfinite(value):
        raise ValueError("corrected_value must be finite")
    row = conn.execute(
        "SELECT 1 FROM raw_packets WHERE packet_id = ?", (packet_id,)
    ).fetchone()
    if not row:
        raise KeyError(f"packet_id {packet_id!r} does not exist")
    created_at = timeutil.fmt_utc(datetime.now(timezone.utc))
    cur = conn.execute(
        """INSERT INTO corrections
           (packet_id, field, corrected_value, reason, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (packet_id, field, value, reason.strip(), created_by, created_at),
    )
    conn.commit()
    return get_correction(conn, int(cur.lastrowid))


def get_correction(conn: sqlite3.Connection, correction_id: int) -> dict:
    row = conn.execute(
        """SELECT c.*, u.display_name AS created_by_name, u.role AS created_by_role
           FROM corrections c LEFT JOIN users u ON u.username = c.created_by
           WHERE c.id = ?""",
        (correction_id,),
    ).fetchone()
    if not row:
        raise KeyError("correction not found")
    return dict(row)


def list_corrections(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT c.*, u.display_name AS created_by_name, u.role AS created_by_role
           FROM corrections c LEFT JOIN users u ON u.username = c.created_by
           ORDER BY c.id"""
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Raw faults
# ---------------------------------------------------------------------------
def fault_summary(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        """SELECT packet_id, meter_id, ts_raw, ts_utc, kw, kwh_total, is_fault
           FROM raw_packets ORDER BY ts_utc, seq"""
    ).fetchall()
    effective = {p["packet_id"]: p for p in effective_packets(conn)}
    faults = []
    by_meter: dict[str, int] = {}
    for r in rows:
        if not r["is_fault"]:
            continue
        by_meter[r["meter_id"]] = by_meter.get(r["meter_id"], 0) + 1
        eff = effective.get(r["packet_id"], {})
        faults.append(
            {
                "packet_id": r["packet_id"],
                "meter_id": r["meter_id"],
                "machine_id": assignment_at(conn, r["meter_id"], r["ts_utc"]),
                "ts_utc": r["ts_utc"],
                "ts_ist": timeutil.fmt_ist(timeutil.parse_ts(r["ts_utc"])),
                "kw": r["kw"],
                "kwh_total": r["kwh_total"],
                "corrected_fields": eff.get("corrected_fields", []),
                "effective_is_fault": eff.get("effective_is_fault", True),
                "effective_kw": eff.get("kw"),
                "effective_kwh_total": eff.get("kwh_total"),
            }
        )
    return {"total": len(faults), "by_meter": by_meter, "faults": faults}
