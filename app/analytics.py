"""Energy, tariff/shift allocation, machine state and report analytics."""
from __future__ import annotations

import bisect
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import config, ingest, timeutil
from .db import get_machines

TARIFF_KEYS = ("peak", "normal", "off_peak")
SHIFT_CODES = ("A", "B", "C")
EPS = 1e-9


# ---------------------------------------------------------------------------
# State classification & machine timelines
# ---------------------------------------------------------------------------
def classify_kw(machine: dict, kw: float) -> str:
    if kw < machine["off_below_kw"]:
        return "OFF"
    if kw <= machine["idle_max_kw"]:
        return "IDLE"
    if kw <= machine["rated_max_kw"]:
        return "CUTTING"
    return "OVERLOAD"


def load_machine_readings(conn) -> dict[str, list[dict]]:
    """Valid effective readings mapped to machines, sorted chronologically."""
    machines = get_machines(conn)
    timelines: dict[str, list[dict]] = defaultdict(list)
    for p in ingest.valid_effective_packets(conn):
        machine_id = ingest.assignment_at(conn, p["meter_id"], p["ts_utc"])
        if not machine_id or machine_id not in machines:
            continue
        timelines[machine_id].append(
            {
                "packet_id": p["packet_id"],
                "meter_id": p["meter_id"],
                "ts_utc": p["ts_utc"],
                "ts_dt": timeutil.parse_ts(p["ts_utc"]),
                "kw": p["kw"],
                "kwh_total": p["kwh_total"],
                "machine_id": machine_id,
                "state": classify_kw(machines[machine_id], p["kw"]),
            }
        )
    for mid in timelines:
        timelines[mid].sort(key=lambda r: (r["ts_utc"], r["packet_id"]))
    return timelines


def state_at(readings: list[dict], ts_utc: str) -> str | None:
    """Step-hold state: state of the latest reading at or before ts_utc."""
    if not readings:
        return None
    times = [r["ts_utc"] for r in readings]
    idx = bisect.bisect_right(times, ts_utc) - 1
    if idx < 0:
        return None
    return readings[idx]["state"]


# ---------------------------------------------------------------------------
# Energy intervals (odometer deltas) split at shift/tariff/assignment bounds
# ---------------------------------------------------------------------------
def compute_energy(conn) -> tuple[list[dict], list[dict]]:
    """Return (slices, reset_events).

    Each slice: meter_id, machine_id, start/end (UTC datetimes + strings),
    energy_kwh, shift, shift_date (ISO), tariff, packet_from, packet_to.
    """
    packets = ingest.valid_effective_packets(conn)
    by_meter: dict[str, list[dict]] = defaultdict(list)
    for p in packets:
        by_meter[p["meter_id"]].append(p)

    slices: list[dict] = []
    resets: list[dict] = []

    for meter_id, readings in by_meter.items():
        readings.sort(key=lambda p: (p["ts_utc"], p["seq"]))
        boundaries = ingest.assignment_boundaries(conn, meter_id)
        for prev, curr in zip(readings, readings[1:]):
            t1 = timeutil.parse_ts(prev["ts_utc"])
            t2 = timeutil.parse_ts(curr["ts_utc"])
            if t2 <= t1:
                continue
            delta = curr["kwh_total"] - prev["kwh_total"]
            if delta < 0:
                energy = curr["kwh_total"]
                resets.append(
                    {
                        "meter_id": meter_id,
                        "ts_utc": curr["ts_utc"],
                        "ts_dt": t2,
                        "packet_id": curr["packet_id"],
                        "previous_kwh_total": prev["kwh_total"],
                        "new_kwh_total": curr["kwh_total"],
                        "energy_after_reset_kwh": energy,
                    }
                )
            else:
                energy = delta
            total_seconds = (t2 - t1).total_seconds()
            for a, b in timeutil.interval_slices(t1, t2, boundaries):
                a_utc = timeutil.fmt_utc(a)
                machine_id = ingest.assignment_at(conn, meter_id, a_utc)
                if not machine_id:
                    continue  # unmapped meter/time — raw packet is kept, not reported
                duration = (b - a).total_seconds()
                local_a = a.astimezone(timeutil.IST)
                shift, shift_date = timeutil.shift_for(local_a)
                tariff = timeutil.tariff_for(local_a)
                slices.append(
                    {
                        "meter_id": meter_id,
                        "machine_id": machine_id,
                        "start_dt": a,
                        "end_dt": b,
                        "start_utc": a_utc,
                        "end_utc": timeutil.fmt_utc(b),
                        "energy_kwh": energy * duration / total_seconds,
                        "shift": shift,
                        "shift_date": shift_date.isoformat(),
                        "tariff": tariff,
                        "packet_from": prev["packet_id"],
                        "packet_to": curr["packet_id"],
                    }
                )
    return slices, resets


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def _empty_bucket() -> dict:
    return {
        "kwh": 0.0,
        "cost": 0.0,
        "idle_kwh": 0.0,
        "idle_cost": 0.0,
        "peak_kw": 0.0,
        "by_tariff": {k: {"kwh": 0.0, "cost": 0.0} for k in TARIFF_KEYS},
    }


def _add_energy(bucket: dict, tariff: str, energy_kwh: float, idle_kwh: float) -> None:
    rate = timeutil.TARIFF_RATES[tariff]
    cost = energy_kwh * rate
    idle_cost = idle_kwh * rate
    bucket["kwh"] += energy_kwh
    bucket["cost"] += cost
    bucket["idle_kwh"] += idle_kwh
    bucket["idle_cost"] += idle_cost
    bt = bucket["by_tariff"][tariff]
    bt["kwh"] += energy_kwh
    bt["cost"] += cost


def _top3(entries: dict[str, dict]) -> list[dict]:
    rows = []
    for mid, b in entries.items():
        if b["idle_kwh"] > EPS:
            rows.append(
                {
                    "machine_id": mid,
                    "cell": b.get("cell", ""),
                    "idle_kwh": b["idle_kwh"],
                    "idle_cost": b["idle_cost"],
                    "kwh": b["kwh"],
                    "cost": b["cost"],
                }
            )
    rows.sort(key=lambda r: (-r["idle_kwh"], -r["idle_cost"], r["machine_id"]))
    return rows[:3]


def latest_data_date(conn) -> str:
    slices, _ = compute_energy(conn)
    if slices:
        return max(s["shift_date"] for s in slices)
    machines = load_machine_readings(conn)
    dates = []
    for readings in machines.values():
        for r in readings:
            _, d = timeutil.shift_for(r["ts_dt"].astimezone(timeutil.IST))
            dates.append(d.isoformat())
    if dates:
        return max(dates)
    return datetime.now(timeutil.IST).date().isoformat()


def build_report(conn, date_str: str | None = None) -> dict:
    if date_str:
        try:
            report_date = date.fromisoformat(date_str)
        except ValueError as exc:
            raise ValueError("date must be YYYY-MM-DD") from exc
    else:
        report_date = date.fromisoformat(latest_data_date(conn))
    date_str = report_date.isoformat()
    week_start = report_date - timedelta(days=report_date.weekday())
    week_end = week_start + timedelta(days=6)

    machines = get_machines(conn)
    timelines = load_machine_readings(conn)
    all_slices, _ = compute_energy(conn)

    shifts: dict[str, dict] = {}
    shift_machine_buckets: dict[str, dict[str, dict]] = {}
    for code in SHIFT_CODES:
        b = _empty_bucket()
        b["shift"] = code
        b["date"] = date_str
        b["by_cell"] = {cell: _empty_bucket() for cell in config.CELLS}
        shifts[code] = b
        shift_machine_buckets[code] = {}

    cells = {cell: _empty_bucket() for cell in config.CELLS}
    machine_buckets: dict[str, dict] = {}
    for mid, m in machines.items():
        b = _empty_bucket()
        b["machine_id"] = mid
        b["cell"] = m["cell"]
        b["machine_type"] = m["machine_type"]
        b["rated_max_kw"] = m["rated_max_kw"]
        machine_buckets[mid] = b

    # Day slices + weekly buckets for top-3
    week_machine_buckets: dict[str, dict] = {}
    week_shift_machine_buckets: dict[str, dict[str, dict]] = {
        c: {} for c in SHIFT_CODES
    }

    for s in all_slices:
        s_date = s["shift_date"]
        in_day = s_date == date_str
        in_week = week_start.isoformat() <= s_date <= week_end.isoformat()
        if not in_day and not in_week:
            continue
        mid = s["machine_id"]
        cell = machines[mid]["cell"]
        state = state_at(timelines.get(mid, []), s["start_utc"])
        idle_kwh = s["energy_kwh"] if state == "IDLE" else 0.0

        if in_day:
            shift_b = shifts[s["shift"]]
            _add_energy(shift_b, s["tariff"], s["energy_kwh"], idle_kwh)
            _add_energy(shift_b["by_cell"][cell], s["tariff"], s["energy_kwh"], idle_kwh)
            _add_energy(cells[cell], s["tariff"], s["energy_kwh"], idle_kwh)
            _add_energy(machine_buckets[mid], s["tariff"], s["energy_kwh"], idle_kwh)

            sm = shift_machine_buckets[s["shift"]].setdefault(
                mid, {"cell": cell, **_empty_bucket()}
            )
            _add_energy(sm, s["tariff"], s["energy_kwh"], idle_kwh)

        if in_week:
            wm = week_machine_buckets.setdefault(mid, {"cell": cell, **_empty_bucket()})
            _add_energy(wm, s["tariff"], s["energy_kwh"], idle_kwh)
            wsm = week_shift_machine_buckets[s["shift"]].setdefault(
                mid, {"cell": cell, **_empty_bucket()}
            )
            _add_energy(wsm, s["tariff"], s["energy_kwh"], idle_kwh)

    # Peak kW (valid effective readings only; faults already excluded)
    shift_cell_peak = {c: {cell: 0.0 for cell in config.CELLS} for c in SHIFT_CODES}
    shift_peak = {c: 0.0 for c in SHIFT_CODES}
    machine_peak = {mid: 0.0 for mid in machines}
    for mid, readings in timelines.items():
        cell = machines[mid]["cell"]
        for r in readings:
            local = r["ts_dt"].astimezone(timeutil.IST)
            shift, s_date = timeutil.shift_for(local)
            if s_date.isoformat() != date_str:
                continue
            kw = r["kw"]
            shift_peak[shift] = max(shift_peak[shift], kw)
            shift_cell_peak[shift][cell] = max(shift_cell_peak[shift][cell], kw)
            machine_peak[mid] = max(machine_peak[mid], kw)
            cells[cell]["peak_kw"] = max(cells[cell]["peak_kw"], kw)
    for code in SHIFT_CODES:
        shifts[code]["peak_kw"] = shift_peak[code]
        for cell in config.CELLS:
            shifts[code]["by_cell"][cell]["peak_kw"] = shift_cell_peak[code][cell]
    for mid, b in machine_buckets.items():
        b["peak_kw"] = machine_peak.get(mid, 0.0)

    # Attach per-shift machine buckets (useful for drill-down / debugging)
    for code in SHIFT_CODES:
        shifts[code]["machines"] = shift_machine_buckets[code]

    top3 = {
        "shifts": {code: _top3(shift_machine_buckets[code]) for code in SHIFT_CODES},
        "week": _top3(week_machine_buckets),
        "week_by_shift": {
            code: _top3(week_shift_machine_buckets[code]) for code in SHIFT_CODES
        },
    }

    # Total summary for the date
    total = _empty_bucket()
    for code in SHIFT_CODES:
        for k in TARIFF_KEYS:
            tk = shifts[code]["by_tariff"][k]["kwh"]
            # cost is linear in kWh, so summing tariff buckets is exact
            _add_energy(total, k, tk, 0.0)
    # Idle totals come from shift buckets directly
    total["idle_kwh"] = sum(shifts[c]["idle_kwh"] for c in SHIFT_CODES)
    total["idle_cost"] = sum(shifts[c]["idle_cost"] for c in SHIFT_CODES)
    total["peak_kw"] = max(shift_peak.values()) if shift_peak else 0.0

    # Raw fault counts for the report date (shift attribution date) + all time
    raw_effective = ingest.effective_packets(conn)
    day_faults_by_meter: dict[str, int] = {}
    day_faults = 0
    for p in raw_effective:
        if not p["raw_is_fault"]:
            continue
        local = timeutil.parse_ts(p["ts_utc"]).astimezone(timeutil.IST)
        _, s_date = timeutil.shift_for(local)
        if s_date.isoformat() == date_str:
            day_faults += 1
            day_faults_by_meter[p["meter_id"]] = (
                day_faults_by_meter.get(p["meter_id"], 0) + 1
            )

    corrections = ingest.list_corrections(conn)

    return {
        "date": date_str,
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "generated_at_utc": timeutil.fmt_utc(datetime.now(timezone.utc)),
        "currency": "INR",
        "tariffs": {
            k: {"rate_per_kwh": v} for k, v in timeutil.TARIFF_RATES.items()
        },
        "total": total,
        "shifts": shifts,
        "cells": cells,
        "machines": machine_buckets,
        "top3": top3,
        "faults": {
            "total": day_faults,
            "by_meter": day_faults_by_meter,
            "note": "Raw fault packets excluded from kWh/cost/peak; stored and counted.",
        },
        "corrections_applied": len(corrections),
    }


# ---------------------------------------------------------------------------
# Live machine status
# ---------------------------------------------------------------------------
def current_machines(conn) -> list[dict]:
    machines = get_machines(conn)
    timelines = load_machine_readings(conn)
    out = []
    for mid, m in machines.items():
        readings = timelines.get(mid, [])
        base = {
            "machine_id": mid,
            "cell": m["cell"],
            "machine_type": m["machine_type"],
            "rated_max_kw": m["rated_max_kw"],
            "idle_max_kw": m["idle_max_kw"],
            "state": "NO_DATA",
            "kw": None,
            "kwh_total": None,
            "ts_utc": None,
            "ts_ist": None,
            "meter_id": None,
            "packet_id": None,
        }
        if readings:
            r = readings[-1]
            base.update(
                {
                    "state": r["state"],
                    "kw": r["kw"],
                    "kwh_total": r["kwh_total"],
                    "ts_utc": r["ts_utc"],
                    "ts_ist": timeutil.fmt_ist(r["ts_dt"]),
                    "meter_id": r["meter_id"],
                    "packet_id": r["packet_id"],
                }
            )
        out.append(base)
    return out
