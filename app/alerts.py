"""Alert derivation (idle, sustained overload, trip) and acknowledgement/RCA storage."""
from __future__ import annotations

from datetime import datetime, timezone

from . import config, ingest, timeutil
from .analytics import compute_energy, load_machine_readings
from .db import get_machines


def make_alert_id(alert_type: str, machine_id: str, start_dt: datetime) -> str:
    return f"{alert_type}:{machine_id}:{timeutil.fmt_utc_seconds(start_dt)}"


def _ack_map(conn) -> dict[str, dict]:
    rows = conn.execute(
        """SELECT a.alert_id, a.acked_by, a.acked_at, a.rca_note,
                  u.display_name AS acked_by_name, u.role AS acked_by_role
           FROM alert_acks a LEFT JOIN users u ON u.username = a.acked_by"""
    ).fetchall()
    return {r["alert_id"]: dict(r) for r in rows}


def _base_alert(
    *,
    alert_type: str,
    machine: dict,
    start_dt: datetime,
    end_dt: datetime | None,
    duration_seconds: float,
    ongoing: bool,
    title: str,
    details: dict,
) -> dict:
    start_utc = timeutil.fmt_utc(start_dt)
    return {
        "alert_id": make_alert_id(alert_type, machine["machine_id"], start_dt),
        "type": alert_type,
        "machine_id": machine["machine_id"],
        "cell": machine["cell"],
        "machine_type": machine["machine_type"],
        "started_at_utc": start_utc,
        "started_at_ist": timeutil.fmt_ist(start_dt),
        "ended_at_utc": timeutil.fmt_utc(end_dt) if end_dt else None,
        "ended_at_ist": timeutil.fmt_ist(end_dt) if end_dt else None,
        "duration_seconds": round(duration_seconds, 3),
        "ongoing": ongoing,
        "title": title,
        "details": details,
        "status": "open",
        "acknowledged_by": None,
        "acknowledged_by_name": None,
        "acknowledged_at_utc": None,
        "acknowledged_at_ist": None,
        "rca_note": None,
    }


def derive_alerts(conn) -> list[dict]:
    """Recompute all alerts from immutable telemetry + corrections ledger.

    Alert IDs are deterministic per (type, machine, episode start), so acks
    survive recomputation and late/out-of-order packets.
    """
    machines = get_machines(conn)
    timelines = load_machine_readings(conn)
    acks = _ack_map(conn)
    alerts: dict[str, dict] = {}

    for mid, machine in machines.items():
        readings = timelines.get(mid, [])
        rated = machine["rated_max_kw"]
        if not readings:
            continue

        # ---------------- Sustained overload episodes ----------------
        ep = None
        for r in readings:
            is_high = r["kw"] > rated
            if is_high:
                if ep is None:
                    ep = {
                        "start_dt": r["ts_dt"],
                        "last_high_dt": r["ts_dt"],
                        "max_kw": r["kw"],
                        "packet_id": r["packet_id"],
                    }
                else:
                    ep["last_high_dt"] = r["ts_dt"]
                    ep["max_kw"] = max(ep["max_kw"], r["kw"])
            elif ep is not None:
                duration = (r["ts_dt"] - ep["start_dt"]).total_seconds()
                if duration >= config.OVERLOAD_DEBOUNCE_SECONDS:
                    alert = _base_alert(
                        alert_type="OVERLOAD",
                        machine=machine,
                        start_dt=ep["start_dt"],
                        end_dt=r["ts_dt"],
                        duration_seconds=duration,
                        ongoing=False,
                        title=f"{mid}: sustained overload ({ep['max_kw']:.1f} kW > {rated:.1f} kW rated)",
                        details={
                            "peak_kw": ep["max_kw"],
                            "rated_max_kw": rated,
                            "debounce_seconds": config.OVERLOAD_DEBOUNCE_SECONDS,
                            "opening_packet": ep["packet_id"],
                            "closing_packet": r["packet_id"],
                        },
                    )
                    alerts[alert["alert_id"]] = alert
                ep = None
        if ep is not None:
            duration = (ep["last_high_dt"] - ep["start_dt"]).total_seconds()
            if duration >= config.OVERLOAD_DEBOUNCE_SECONDS:
                alert = _base_alert(
                    alert_type="OVERLOAD",
                    machine=machine,
                    start_dt=ep["start_dt"],
                    end_dt=None,
                    duration_seconds=duration,
                    ongoing=True,
                    title=f"{mid}: ongoing overload ({ep['max_kw']:.1f} kW > {rated:.1f} kW rated)",
                    details={
                        "peak_kw": ep["max_kw"],
                        "rated_max_kw": rated,
                        "debounce_seconds": config.OVERLOAD_DEBOUNCE_SECONDS,
                        "opening_packet": ep["packet_id"],
                    },
                )
                alerts[alert["alert_id"]] = alert

        # ---------------- Idle > 15 minutes episodes ----------------
        idle_ep = None
        for r in readings:
            if r["state"] == "IDLE":
                if idle_ep is None:
                    idle_ep = {
                        "start_dt": r["ts_dt"],
                        "last_idle_dt": r["ts_dt"],
                        "kw_sum": r["kw"],
                        "kw_count": 1,
                        "packet_id": r["packet_id"],
                    }
                else:
                    idle_ep["last_idle_dt"] = r["ts_dt"]
                    idle_ep["kw_sum"] += r["kw"]
                    idle_ep["kw_count"] += 1
            elif idle_ep is not None:
                duration = (r["ts_dt"] - idle_ep["start_dt"]).total_seconds()
                if duration > config.IDLE_ALERT_SECONDS:
                    avg_kw = idle_ep["kw_sum"] / idle_ep["kw_count"]
                    alert = _base_alert(
                        alert_type="IDLE",
                        machine=machine,
                        start_dt=idle_ep["start_dt"],
                        end_dt=r["ts_dt"],
                        duration_seconds=duration,
                        ongoing=False,
                        title=f"{mid}: idle for {duration / 60:.0f} min (> 15 min threshold)",
                        details={
                            "avg_kw_while_idle": avg_kw,
                            "idle_threshold_minutes": config.IDLE_ALERT_SECONDS / 60,
                            "opening_packet": idle_ep["packet_id"],
                            "closing_packet": r["packet_id"],
                        },
                    )
                    alerts[alert["alert_id"]] = alert
                idle_ep = None
        if idle_ep is not None:
            duration = (idle_ep["last_idle_dt"] - idle_ep["start_dt"]).total_seconds()
            if duration > config.IDLE_ALERT_SECONDS:
                avg_kw = idle_ep["kw_sum"] / idle_ep["kw_count"]
                alert = _base_alert(
                    alert_type="IDLE",
                    machine=machine,
                    start_dt=idle_ep["start_dt"],
                    end_dt=None,
                    duration_seconds=duration,
                    ongoing=True,
                    title=f"{mid}: ongoing idle ({duration / 60:.0f} min > 15 min threshold)",
                    details={
                        "avg_kw_while_idle": avg_kw,
                        "idle_threshold_minutes": config.IDLE_ALERT_SECONDS / 60,
                        "opening_packet": idle_ep["packet_id"],
                    },
                )
                alerts[alert["alert_id"]] = alert

    # ---------------- Trip alerts (odometer reset) ----------------
    _, resets = compute_energy(conn)
    for reset in resets:
        mid = ingest.assignment_at(conn, reset["meter_id"], reset["ts_utc"])
        if not mid or mid not in machines:
            continue
        machine = machines[mid]
        alert = _base_alert(
            alert_type="TRIP",
            machine=machine,
            start_dt=reset["ts_dt"],
            end_dt=None,
            duration_seconds=0.0,
            ongoing=False,
            title=(
                f"{mid}: trip / odometer reset on {reset['meter_id']} "
                f"({reset['previous_kwh_total']:.2f} → {reset['new_kwh_total']:.2f} kWh)"
            ),
            details={
                "meter_id": reset["meter_id"],
                "previous_kwh_total": reset["previous_kwh_total"],
                "new_kwh_total": reset["new_kwh_total"],
                "energy_after_reset_kwh": reset["energy_after_reset_kwh"],
                "packet_id": reset["packet_id"],
            },
        )
        alerts[alert["alert_id"]] = alert

    # ---------------- Attach acknowledgements ----------------
    for alert_id, alert in alerts.items():
        ack = acks.get(alert_id)
        if ack:
            alert["status"] = "acknowledged"
            alert["acknowledged_by"] = ack["acked_by"]
            alert["acknowledged_by_name"] = ack.get("acked_by_name")
            alert["acknowledged_at_utc"] = ack["acked_at"]
            alert["acknowledged_at_ist"] = timeutil.fmt_ist(
                timeutil.parse_ts(ack["acked_at"])
            )
            alert["rca_note"] = ack["rca_note"]

    return sorted(alerts.values(), key=lambda a: (a["started_at_utc"], a["alert_id"]), reverse=True)


def ack_alert(conn, alert_id: str, username: str, note: str | None) -> dict:
    alerts = derive_alerts(conn)
    if not any(a["alert_id"] == alert_id for a in alerts):
        raise KeyError(f"alert {alert_id!r} not found")
    note = (note or "").strip()
    now_utc = timeutil.fmt_utc(datetime.now(timezone.utc))
    conn.execute(
        """INSERT INTO alert_acks (alert_id, acked_by, acked_at, rca_note)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(alert_id) DO UPDATE SET
               acked_by = excluded.acked_by,
               acked_at = excluded.acked_at,
               rca_note = excluded.rca_note""",
        (alert_id, username, now_utc, note),
    )
    conn.commit()
    for a in derive_alerts(conn):
        if a["alert_id"] == alert_id:
            return a
    raise KeyError(f"alert {alert_id!r} not found")
