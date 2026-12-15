"""Static plant configuration, seed data and the brief's sample feed."""
from __future__ import annotations

from .timeutil import IST, fmt_utc
from datetime import datetime

# ---------------------------------------------------------------------------
# Machine power profiles (from the brief, Unit-2: 12 CNCs, 3 cells)
# ---------------------------------------------------------------------------
MACHINES = [
    # id, cell, type, rated_max, off_below, idle_max
    ("M01", "C1", "VMC-850", 15.0, 0.15, 1.80),
    ("M02", "C1", "VMC-850", 15.0, 0.15, 1.80),
    ("M03", "C1", "CNC Lathe", 11.0, 0.10, 1.20),
    ("M04", "C1", "CNC Lathe", 11.0, 0.10, 1.20),
    ("M05", "C2", "5-Axis Mill", 22.0, 0.20, 2.50),
    ("M06", "C2", "5-Axis Mill", 22.0, 0.20, 2.50),
    ("M07", "C2", "Surface Grinder", 7.5, 0.10, 0.90),
    ("M08", "C2", "Surface Grinder", 7.5, 0.10, 0.90),
    ("M09", "C3", "Boring Mill", 18.5, 0.20, 2.20),
    ("M10", "C3", "Boring Mill", 18.5, 0.20, 2.20),
    ("M11", "C3", "HMC-500", 18.5, 0.20, 2.20),
    ("M12", "C3", "HMC-500", 18.5, 0.20, 2.20),
]

CELLS = {
    "C1": ["M01", "M02", "M03", "M04"],
    "C2": ["M05", "M06", "M07", "M08"],
    "C3": ["M09", "M10", "M11", "M12"],
}

USERS = [
    # username, pin, role, display_name
    ("ramesh", "1111", "supervisor", "Ramesh"),
    ("anitha", "2222", "supervisor", "Anitha"),
    ("meenakshi", "3333", "maintenance", "Meenakshi"),
    ("kavitha", "4444", "manager", "Kavitha"),
    ("prakash", "5555", "it_admin", "Prakash"),
]

ACK_ROLES = {"supervisor", "maintenance", "it_admin"}
CORRECTION_ROLES = {"maintenance", "it_admin"}

# ---------------------------------------------------------------------------
# Meter -> machine assignments.
# M05 was swapped from EM-05A to EM-05B at 2026-11-10 10:00 IST and the CT
# ratio was changed. The feed gives no ratio values, so ct_ratio defaults to
# 1.0 (readings treated as already scaled). See ASSUMPTIONS.md #8/#9.
# ---------------------------------------------------------------------------
_EPOCH = fmt_utc(datetime(2000, 1, 1, tzinfo=IST))
_SWAP_AT = fmt_utc(datetime(2026, 11, 10, 10, 0, tzinfo=IST))

METER_ASSIGNMENTS: list[dict] = []
for idx in range(1, 13):
    machine_id = f"M{idx:02d}"
    if machine_id == "M05":
        METER_ASSIGNMENTS.append(
            {
                "meter_id": "EM-05A",
                "machine_id": "M05",
                "valid_from_utc": _EPOCH,
                "valid_to_utc": _SWAP_AT,
                "ct_ratio": 1.0,
            }
        )
        METER_ASSIGNMENTS.append(
            {
                "meter_id": "EM-05B",
                "machine_id": "M05",
                "valid_from_utc": _SWAP_AT,
                "valid_to_utc": None,
                "ct_ratio": 1.0,
            }
        )
    else:
        METER_ASSIGNMENTS.append(
            {
                "meter_id": f"EM-{idx:02d}A",
                "machine_id": machine_id,
                "valid_from_utc": _EPOCH,
                "valid_to_utc": None,
                "ct_ratio": 1.0,
            }
        )

# ---------------------------------------------------------------------------
# Sample messy gateway feed copied from the brief (13 entries; PKT-003 repeats)
# ---------------------------------------------------------------------------
SAMPLE_FEED = [
    {"packet_id": "PKT-001", "meter_id": "EM-01A", "ts": "2026-11-10T06:00:00+05:30", "kw": 0.85, "kwh_total": 1240.10},
    {"packet_id": "PKT-003", "meter_id": "EM-01A", "ts": "2026-11-10T06:10:00+05:30", "kw": 6.20, "kwh_total": 1241.15},
    {"packet_id": "PKT-003", "meter_id": "EM-01A", "ts": "2026-11-10T06:10:00+05:30", "kw": 6.20, "kwh_total": 1241.15},
    {"packet_id": "PKT-004", "meter_id": "EM-01A", "ts": "2026-11-10T06:15:00+05:30", "kw": 17.50, "kwh_total": 1241.70},
    {"packet_id": "PKT-005", "meter_id": "EM-01A", "ts": "2026-11-10T06:15:08+05:30", "kw": 6.10, "kwh_total": 1241.72},
    {"packet_id": "PKT-009", "meter_id": "EM-05A", "ts": "2026-11-10T09:30:00+05:30", "kw": 9.20, "kwh_total": 510.40},
    {"packet_id": "PKT-010", "meter_id": "EM-05A", "ts": "2026-11-10T09:45:00+05:30", "kw": -999.0, "kwh_total": None},
    {"packet_id": "PKT-011", "meter_id": "EM-05B", "ts": "2026-11-10T10:05:00+05:30", "kw": 8.90, "kwh_total": 0.45},
    {"packet_id": "PKT-013", "meter_id": "EM-06A", "ts": "2026-11-10T08:25:00Z", "kw": 11.40, "kwh_total": 820.50},
    {"packet_id": "PKT-015", "meter_id": "EM-06A", "ts": "2026-11-10T08:15:00Z", "kw": 11.00, "kwh_total": 818.60},
    {"packet_id": "PKT-016", "meter_id": "EM-09A", "ts": "2026-11-10T17:50:00+05:30", "kw": 8.40, "kwh_total": 400.00},
    {"packet_id": "PKT-017", "meter_id": "EM-09A", "ts": "2026-11-10T18:10:00+05:30", "kw": 8.60, "kwh_total": 402.83},
]

# Alert tuning (seconds) — see ASSUMPTIONS.md #13/#14
IDLE_ALERT_SECONDS = 15 * 60
OVERLOAD_DEBOUNCE_SECONDS = 60
