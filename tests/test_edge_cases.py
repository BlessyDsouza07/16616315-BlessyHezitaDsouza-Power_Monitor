"""Edge-case tests for the CNC Power & Energy Monitor."""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import alerts, analytics, config, db, ingest, timeutil
from app.main import app


# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------
@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("POWER_MONITOR_DB", str(tmp_path / "test.db"))
    db.init_db()
    c = db.connect()
    yield c
    c.close()


def pkt(pid, meter, ts, kw, kwh):
    return {"packet_id": pid, "meter_id": meter, "ts": ts, "kw": kw, "kwh_total": kwh}


def load_sample(conn):
    return ingest.ingest_packets(conn, config.SAMPLE_FEED)


# ---------------------------------------------------------------------------
# 1. Ingest: duplicates, timezones, out-of-order, faults, immutability
# ---------------------------------------------------------------------------
def test_sample_ingest_dedupe_timezone_fault_immutability(conn):
    s = load_sample(conn)
    assert s["received"] == 12
    assert s["inserted"] == 11
    assert s["duplicates"] == 1
    assert s["faults"] == 1
    assert s["rejected"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM raw_packets").fetchone()["n"] == 11

    # Idempotent replay
    s2 = load_sample(conn)
    assert s2["inserted"] == 0
    assert s2["duplicates"] == 12

    # PKT-013 is UTC 08:25 = 13:55 IST; PKT-015 is UTC 08:15 = 13:45 IST
    rows = {
        r["packet_id"]: dict(r)
        for r in conn.execute("SELECT * FROM raw_packets").fetchall()
    }
    assert rows["PKT-001"]["ts_utc"] == "2026-11-10T00:30:00.000000Z"
    assert rows["PKT-016"]["ts_utc"] == "2026-11-10T12:20:00.000000Z"
    assert rows["PKT-013"]["ts_utc"] == "2026-11-10T08:25:00.000000Z"
    assert rows["PKT-015"]["ts_utc"] == "2026-11-10T08:15:00.000000Z"

    # Fault PKT-010 is stored, not discarded
    assert rows["PKT-010"]["kw"] == -999.0
    assert rows["PKT-010"]["kwh_total"] is None
    assert rows["PKT-010"]["is_fault"] == 1

    # Raw immutability enforced by triggers
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE raw_packets SET kw = 0 WHERE packet_id = 'PKT-001'")
    conn.rollback()
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM raw_packets WHERE packet_id = 'PKT-001'")
    conn.rollback()
    assert conn.execute("SELECT COUNT(*) AS n FROM raw_packets").fetchone()["n"] == 11


def test_ingest_validation_rejects_bad_records_but_keeps_valid(conn):
    payload = [
        pkt("OK-1", "EM-01A", "2026-11-10T06:00:00+05:30", 6.0, 100.0),
        {"packet_id": "BAD-TS", "meter_id": "EM-01A", "ts": "not-a-date", "kw": 1, "kwh_total": 2},
        {"packet_id": "BAD-MISSING", "meter_id": "EM-01A", "ts": "2026-11-10T06:10:00+05:30", "kw": 1},
        {"packet_id": "", "meter_id": "EM-01A", "ts": "2026-11-10T06:10:00+05:30", "kw": 1, "kwh_total": 2},
        {"packet_id": "NULL-FAULT", "meter_id": "EM-02A", "ts": "2026-11-10T06:10:00+05:30", "kw": None, "kwh_total": None},
    ]
    s = ingest.ingest_packets(conn, payload)
    assert s["received"] == 5
    assert s["inserted"] == 2
    assert s["rejected"] == 3
    assert s["faults"] == 1
    # null kw packet still stored and flagged
    row = conn.execute("SELECT * FROM raw_packets WHERE packet_id = 'NULL-FAULT'").fetchone()
    assert row["is_fault"] == 1


# ---------------------------------------------------------------------------
# 2. Report numbers for the brief's sample feed
# ---------------------------------------------------------------------------
def test_sample_feed_report_math(conn):
    load_sample(conn)
    rep = analytics.build_report(conn, "2026-11-10")

    # M01: 1.05 + 0.55 + 0.02 = 1.62 kWh (all Shift A, Normal)
    # M06: 1.90 kWh (08:15Z->08:25Z = 13:45->13:55 IST, Shift A, Normal)
    # M09: 2.83 kWh split 17:50->18:10 IST = 1.415 Normal + 1.415 Peak (Shift B)
    assert rep["shifts"]["A"]["kwh"] == pytest.approx(3.52)
    assert rep["shifts"]["A"]["cost"] == pytest.approx(3.52 * 8.00)
    assert rep["shifts"]["B"]["kwh"] == pytest.approx(2.83)
    assert rep["shifts"]["B"]["cost"] == pytest.approx(1.415 * 8.00 + 1.415 * 10.50)
    assert rep["shifts"]["C"]["kwh"] == pytest.approx(0.0)
    assert rep["shifts"]["B"]["by_tariff"]["normal"]["kwh"] == pytest.approx(1.415)
    assert rep["shifts"]["B"]["by_tariff"]["peak"]["kwh"] == pytest.approx(1.415)
    assert rep["total"]["kwh"] == pytest.approx(6.35)

    # Idle waste: only M01 06:00->06:10 (state held IDLE at 06:00, 1.05 kWh * 8)
    assert rep["total"]["idle_kwh"] == pytest.approx(1.05)
    assert rep["total"]["idle_cost"] == pytest.approx(1.05 * 8.00)
    assert rep["shifts"]["A"]["idle_kwh"] == pytest.approx(1.05)

    # Faults excluded from energy & peak: PKT-010 (-999) not counted
    assert rep["faults"]["total"] == 1
    assert rep["faults"]["by_meter"] == {"EM-05A": 1}
    assert rep["machines"]["M05"]["peak_kw"] == pytest.approx(9.2)
    assert rep["machines"]["M05"]["kwh"] == pytest.approx(0.0)
    assert rep["machines"]["M01"]["peak_kw"] == pytest.approx(17.5)

    # Cells
    assert rep["cells"]["C1"]["kwh"] == pytest.approx(1.62)
    assert rep["cells"]["C2"]["kwh"] == pytest.approx(1.90)
    assert rep["cells"]["C3"]["kwh"] == pytest.approx(2.83)

    # Top-3 wasting per shift and week (only M01 has idle waste)
    assert [x["machine_id"] for x in rep["top3"]["shifts"]["A"]] == ["M01"]
    assert rep["top3"]["shifts"]["B"] == []
    assert [x["machine_id"] for x in rep["top3"]["week"]] == ["M01"]
    assert rep["top3"]["week"][0]["idle_kwh"] == pytest.approx(1.05)


def test_out_of_order_utc_packets_produce_correct_energy(conn):
    # Ingest 08:25Z before 08:15Z
    ingest.ingest_packets(conn, pkt("U-2", "EM-06A", "2026-11-10T08:25:00Z", 11.4, 820.50))
    ingest.ingest_packets(conn, pkt("U-1", "EM-06A", "2026-11-10T08:15:00Z", 11.0, 818.60))
    slices, resets = analytics.compute_energy(conn)
    assert resets == []
    assert len(slices) == 1
    s = slices[0]
    assert s["machine_id"] == "M06"
    assert s["energy_kwh"] == pytest.approx(1.90)
    assert s["shift"] == "A"
    assert s["tariff"] == "normal"
    assert s["start_utc"] == "2026-11-10T08:15:00.000000Z"
    assert s["end_utc"] == "2026-11-10T08:25:00.000000Z"


# ---------------------------------------------------------------------------
# 3. Boundary allocation (tariff, shift, midnight, shift C attribution)
# ---------------------------------------------------------------------------
def test_tariff_and_shift_boundary_crossing(conn):
    # 21:50 -> 22:10 IST crosses Peak->Off-peak and Shift B->C (both shift date 11-10)
    ingest.ingest_packets(
        conn,
        [
            pkt("B-1", "EM-03A", "2026-11-10T21:50:00+05:30", 5.0, 100.0),
            pkt("B-2", "EM-03A", "2026-11-10T22:10:00+05:30", 5.0, 102.0),
            # 13:50 -> 14:10 IST crosses Shift A->B, tariff stays Normal
            pkt("D-1", "EM-10A", "2026-11-10T13:50:00+05:30", 5.0, 200.0),
            pkt("D-2", "EM-10A", "2026-11-10T14:10:00+05:30", 5.0, 201.0),
        ],
    )
    rep = analytics.build_report(conn, "2026-11-10")
    # EM-03A 2.0 kWh -> 1.0 Peak/B + 1.0 Off-peak/C
    # EM-10A 1.0 kWh -> 0.5 Normal/A + 0.5 Normal/B
    assert rep["shifts"]["A"]["kwh"] == pytest.approx(0.5)
    assert rep["shifts"]["A"]["cost"] == pytest.approx(0.5 * 8.00)
    assert rep["shifts"]["B"]["kwh"] == pytest.approx(1.5)
    assert rep["shifts"]["B"]["cost"] == pytest.approx(1.0 * 10.50 + 0.5 * 8.00)
    assert rep["shifts"]["C"]["kwh"] == pytest.approx(1.0)
    assert rep["shifts"]["C"]["cost"] == pytest.approx(6.00)
    assert rep["shifts"]["B"]["by_tariff"]["normal"]["kwh"] == pytest.approx(0.5)
    assert rep["shifts"]["B"]["by_tariff"]["peak"]["kwh"] == pytest.approx(1.0)
    assert rep["shifts"]["C"]["by_tariff"]["off_peak"]["kwh"] == pytest.approx(1.0)
    assert rep["machines"]["M03"]["kwh"] == pytest.approx(2.0)
    assert rep["machines"]["M10"]["kwh"] == pytest.approx(1.0)
    assert rep["total"]["kwh"] == pytest.approx(3.0)


def test_shift_c_after_midnight_attributed_to_start_day(conn):
    # 23:50 on 11-10 -> 00:10 on 11-11 is entirely Shift C dated 2026-11-10
    ingest.ingest_packets(
        conn,
        [
            pkt("N-1", "EM-07A", "2026-11-10T23:50:00+05:30", 5.0, 10.0),
            pkt("N-2", "EM-07A", "2026-11-11T00:10:00+05:30", 5.0, 10.5),
        ],
    )
    rep10 = analytics.build_report(conn, "2026-11-10")
    assert rep10["shifts"]["C"]["kwh"] == pytest.approx(0.5)
    assert rep10["shifts"]["C"]["by_tariff"]["off_peak"]["kwh"] == pytest.approx(0.5)
    rep11 = analytics.build_report(conn, "2026-11-11")
    assert rep11["total"]["kwh"] == pytest.approx(0.0)
    # 00:05 IST on 11-11 local date is attributed to previous day's C shift
    shift, d = timeutil.shift_for(timeutil.parse_ts("2026-11-11T00:05:00+05:30").astimezone(timeutil.IST))
    assert shift == "C" and d.isoformat() == "2026-11-10"


# ---------------------------------------------------------------------------
# 4. Odometer reset, negative deltas, trip alert
# ---------------------------------------------------------------------------
def test_odometer_reset_energy_and_trip_alert(conn):
    ingest.ingest_packets(
        conn,
        [
            pkt("R-1", "EM-01A", "2026-11-10T08:00:00+05:30", 6.0, 100.0),
            pkt("R-2", "EM-01A", "2026-11-10T08:10:00+05:30", 6.0, 104.0),
            pkt("R-3", "EM-01A", "2026-11-10T08:20:00+05:30", 6.0, 1.5),  # breaker trip reset
            pkt("R-4", "EM-01A", "2026-11-10T08:30:00+05:30", 6.0, 3.0),
        ],
    )
    slices, resets = analytics.compute_energy(conn)
    assert all(s["energy_kwh"] > 0 for s in slices)
    assert len(resets) == 1
    assert resets[0]["meter_id"] == "EM-01A"
    assert resets[0]["previous_kwh_total"] == 104.0
    assert resets[0]["new_kwh_total"] == 1.5
    rep = analytics.build_report(conn, "2026-11-10")
    # 4.0 + 1.5 (since reset) + 1.5 = 7.0 kWh
    assert rep["total"]["kwh"] == pytest.approx(7.0)
    assert rep["machines"]["M01"]["kwh"] == pytest.approx(7.0)

    items = alerts.derive_alerts(conn)
    assert len(items) == 1
    a = items[0]
    assert a["type"] == "TRIP"
    assert a["machine_id"] == "M01"
    assert a["details"]["meter_id"] == "EM-01A"
    assert a["details"]["previous_kwh_total"] == 104.0
    assert a["details"]["new_kwh_total"] == 1.5
    assert a["alert_id"] == "TRIP:M01:2026-11-10T02:50:00Z"


# ---------------------------------------------------------------------------
# 5. Time-bounded meter -> machine mapping (EM-05A / EM-05B swap)
# ---------------------------------------------------------------------------
def test_meter_swap_time_bounded_mapping(conn):
    ts_a = timeutil.fmt_utc(timeutil.parse_ts("2026-11-10T09:30:00+05:30"))
    ts_before = timeutil.fmt_utc(timeutil.parse_ts("2026-11-10T09:55:00+05:30"))
    ts_b = timeutil.fmt_utc(timeutil.parse_ts("2026-11-10T10:05:00+05:30"))
    assert ingest.assignment_at(conn, "EM-05A", ts_a) == "M05"
    assert ingest.assignment_at(conn, "EM-05A", ts_before) == "M05"
    assert ingest.assignment_at(conn, "EM-05A", ts_b) is None
    assert ingest.assignment_at(conn, "EM-05B", ts_before) is None
    assert ingest.assignment_at(conn, "EM-05B", ts_b) == "M05"

    ingest.ingest_packets(
        conn,
        [
            pkt("S-1", "EM-05A", "2026-11-10T09:40:00+05:30", 9.0, 500.0),
            pkt("S-2", "EM-05A", "2026-11-10T09:58:00+05:30", 9.0, 502.7),  # 2.7 kWh
            pkt("S-3", "EM-05B", "2026-11-10T10:02:00+05:30", 8.0, 0.20),  # new meter baseline
            pkt("S-4", "EM-05B", "2026-11-10T10:12:00+05:30", 8.0, 1.50),  # 1.3 kWh
        ],
    )
    rep = analytics.build_report(conn, "2026-11-10")
    # EM-05A 2.7 kWh + EM-05B 1.3 kWh both rolled into M05
    assert rep["machines"]["M05"]["kwh"] == pytest.approx(4.0)
    assert rep["machines"]["M05"]["cell"] == "C2"
    # No TRIP alert from the new meter's first reading
    assert [a["type"] for a in alerts.derive_alerts(conn)] == []


# ---------------------------------------------------------------------------
# 6. Overload debounce (8s spike suppressed, sustained overload caught)
# ---------------------------------------------------------------------------
def test_sample_spike_does_not_trigger_overload(conn):
    load_sample(conn)
    assert alerts.derive_alerts(conn) == []


def test_sustained_overload_alert_and_short_spike_suppressed(conn):
    load_sample(conn)
    ingest.ingest_packets(
        conn,
        [
            # M02 (VMC-850 rated 15 kW): 16+ kW sustained 2 minutes -> alert
            pkt("O-1", "EM-02A", "2026-11-10T10:00:00+05:30", 16.0, 10.0),
            pkt("O-2", "EM-02A", "2026-11-10T10:00:30+05:30", 16.2, 10.1),
            pkt("O-3", "EM-02A", "2026-11-10T10:01:30+05:30", 16.1, 10.4),
            pkt("O-4", "EM-02A", "2026-11-10T10:02:00+05:30", 6.0, 10.5),
            # M03 (Lathe rated 11 kW): 30-second spike -> suppressed
            pkt("P-1", "EM-03A", "2026-11-10T10:00:00+05:30", 12.0, 20.0),
            pkt("P-2", "EM-03A", "2026-11-10T10:00:30+05:30", 5.0, 20.1),
            # M04 (Lathe rated 11 kW): still overloaded at last reading, 90s span -> ongoing alert
            pkt("Q-1", "EM-04A", "2026-11-10T11:00:00+05:30", 12.0, 30.0),
            pkt("Q-2", "EM-04A", "2026-11-10T11:01:30+05:30", 12.5, 30.4),
        ],
    )
    items = alerts.derive_alerts(conn)
    overloads = [a for a in items if a["type"] == "OVERLOAD"]
    assert sorted(a["machine_id"] for a in overloads) == ["M02", "M04"]
    m02 = next(a for a in overloads if a["machine_id"] == "M02")
    assert m02["duration_seconds"] == pytest.approx(120.0)
    assert m02["ongoing"] is False
    assert m02["details"]["peak_kw"] == pytest.approx(16.2)
    assert m02["status"] == "open"
    m04 = next(a for a in overloads if a["machine_id"] == "M04")
    assert m04["ongoing"] is True
    assert m04["duration_seconds"] == pytest.approx(90.0)
    assert m04["ended_at_utc"] is None
    assert all(a["machine_id"] != "M03" for a in overloads)
    assert all(a["machine_id"] != "M01" for a in overloads)  # 8s sample spike suppressed


# ---------------------------------------------------------------------------
# 7. Idle > 15 minutes, one alert per episode, ack + RCA note
# ---------------------------------------------------------------------------
def test_idle_alert_dedupe_and_ack_rca(conn):
    ingest.ingest_packets(
        conn,
        [
            # M02 idle 06:00 -> 06:21 (21 min) then cutting
            pkt("I-1", "EM-02A", "2026-11-10T06:00:00+05:30", 0.80, 100.0),
            pkt("I-2", "EM-02A", "2026-11-10T06:10:00+05:30", 0.90, 100.4),
            pkt("I-3", "EM-02A", "2026-11-10T06:20:00+05:30", 0.85, 100.8),
            pkt("I-4", "EM-02A", "2026-11-10T06:21:00+05:30", 6.00, 101.0),
            # M01 idle only 10 min -> no alert
            pkt("J-1", "EM-01A", "2026-11-10T06:00:00+05:30", 0.85, 50.0),
            pkt("J-2", "EM-01A", "2026-11-10T06:10:00+05:30", 6.20, 51.0),
            # M04 idle > 2h across several readings -> exactly one ongoing alert
            pkt("K-1", "EM-04A", "2026-11-10T07:00:00+05:30", 0.80, 10.0),
            pkt("K-2", "EM-04A", "2026-11-10T08:00:00+05:30", 0.80, 10.3),
            pkt("K-3", "EM-04A", "2026-11-10T09:00:00+05:30", 0.80, 10.6),
        ],
    )
    items = alerts.derive_alerts(conn)
    idle = [a for a in items if a["type"] == "IDLE"]
    assert sorted(a["machine_id"] for a in idle) == ["M02", "M04"]

    m02 = next(a for a in idle if a["machine_id"] == "M02")
    assert m02["duration_seconds"] == pytest.approx(21 * 60)
    assert m02["ongoing"] is False
    assert m02["status"] == "open"

    m04_alerts = [a for a in idle if a["machine_id"] == "M04"]
    assert len(m04_alerts) == 1
    assert m04_alerts[0]["ongoing"] is True
    assert m04_alerts[0]["duration_seconds"] == pytest.approx(2 * 3600)

    # Acknowledge with RCA note (linked to separated ack table)
    acked = alerts.ack_alert(
        conn, m02["alert_id"], "ramesh", "operator left coolant pump on during tea break"
    )
    assert acked["status"] == "acknowledged"
    assert acked["acknowledged_by"] == "ramesh"
    assert acked["acknowledged_by_name"] == "Ramesh"
    assert acked["rca_note"] == "operator left coolant pump on during tea break"
    assert acked["acknowledged_at_ist"] is not None

    # Re-derivation keeps the ack; raw remains untouched
    again = next(a for a in alerts.derive_alerts(conn) if a["alert_id"] == m02["alert_id"])
    assert again["status"] == "acknowledged"
    assert again["rca_note"] == "operator left coolant pump on during tea break"
    assert conn.execute("SELECT COUNT(*) AS n FROM raw_packets").fetchone()["n"] == 9


# ---------------------------------------------------------------------------
# 8. Corrections ledger: separate, attributed, folded into reports
# ---------------------------------------------------------------------------
def test_corrections_ledger_and_report_folding(conn):
    load_sample(conn)
    before = analytics.build_report(conn, "2026-11-10")
    assert before["machines"]["M01"]["kwh"] == pytest.approx(1.62)
    assert before["machines"]["M05"]["kwh"] == pytest.approx(0.0)
    assert before["faults"]["total"] == 1

    # Correct PKT-005 odometer (adds 0.5 kWh to the last M01 interval)
    c1 = ingest.add_correction(
        conn,
        packet_id="PKT-005",
        field="kwh_total",
        corrected_value=1242.22,
        reason="CT ratio recalculated after meter calibration check",
        created_by="meenakshi",
    )
    assert c1["created_by_name"] == "Meenakshi"
    assert c1["reason"]

    # Raw row unchanged
    raw = conn.execute("SELECT kwh_total FROM raw_packets WHERE packet_id = 'PKT-005'").fetchone()
    assert raw["kwh_total"] == 1241.72

    mid = analytics.build_report(conn, "2026-11-10")
    assert mid["machines"]["M01"]["kwh"] == pytest.approx(2.12)
    assert mid["corrections_applied"] == 1

    # Correct the fault PKT-010 (kw + kwh_total) -> becomes usable in reports,
    # but raw fault telemetry count remains 1.
    ingest.add_correction(
        conn, packet_id="PKT-010", field="kw", corrected_value=9.0,
        reason="Scale replaced after -999 fault; restored from gateway buffer", created_by="meenakshi",
    )
    ingest.add_correction(
        conn, packet_id="PKT-010", field="kwh_total", corrected_value=511.0,
        reason="Scale replaced after -999 fault; restored from gateway buffer", created_by="meenakshi",
    )
    after = analytics.build_report(conn, "2026-11-10")
    # EM-05A valid interval 09:30 (510.40) -> 09:45 (511.00) = 0.60 kWh on M05
    assert after["machines"]["M05"]["kwh"] == pytest.approx(0.60)
    assert after["faults"]["total"] == 1  # raw telemetry still shows the fault
    assert after["faults"]["by_meter"] == {"EM-05A": 1}
    assert after["corrections_applied"] == 3

    fs = ingest.fault_summary(conn)
    assert fs["total"] == 1 and fs["by_meter"] == {"EM-05A": 1}
    p010 = fs["faults"][0]
    assert p010["effective_is_fault"] is False
    assert p010["corrected_fields"] == ["kw", "kwh_total"]

    # Ledger is append-only too
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE corrections SET corrected_value = 0")
    conn.rollback()
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM corrections")
    conn.rollback()


# ---------------------------------------------------------------------------
# 9. API integration: auth, roles, ack via HTTP, report endpoint
# ---------------------------------------------------------------------------
def test_api_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("POWER_MONITOR_DB", str(tmp_path / "api.db"))
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

        # Ingest is open for LAN gateways; accepts array and duplicate replay
        r = client.post("/api/ingest", json=config.SAMPLE_FEED)
        assert r.status_code == 200
        body = r.json()
        assert body["received"] == 12
        assert body["inserted"] == 11 and body["duplicates"] == 1 and body["faults"] == 1

        # Auth required
        assert client.get("/api/machines").status_code == 401
        assert client.post("/api/login", json={"pin": "0000"}).status_code == 401

        # Supervisor login
        r = client.post("/api/login", json={"pin": "1111"})
        assert r.status_code == 200
        assert r.json()["user"]["username"] == "ramesh"
        assert r.json()["user"]["permissions"]["can_ack"] is True
        assert client.get("/api/me").json()["user"]["role"] == "supervisor"

        # Reports
        r = client.get("/api/reports/summary?date=2026-11-10")
        assert r.status_code == 200
        rep = r.json()
        assert rep["total"]["kwh"] == pytest.approx(6.35)
        assert client.get("/api/reports/summary?date=bad-date").status_code == 400

        # Sample feed correctly yields no alerts (spike suppressed, idle only 10 min)
        assert client.get("/api/alerts").json()["count"] == 0

        # Add data that creates a sustained overload + an idle alert
        extra = [
            pkt("A-1", "EM-02A", "2026-11-10T10:00:00+05:30", 16.0, 10.0),
            pkt("A-2", "EM-02A", "2026-11-10T10:01:30+05:30", 16.1, 10.3),
            pkt("A-3", "EM-02A", "2026-11-10T10:02:30+05:30", 6.0, 10.4),
            pkt("A-4", "EM-03A", "2026-11-10T11:00:00+05:30", 0.5, 20.0),
            pkt("A-5", "EM-03A", "2026-11-10T11:16:00+05:30", 0.5, 20.1),
            pkt("A-6", "EM-03A", "2026-11-10T11:17:00+05:30", 6.0, 20.2),
        ]
        r = client.post("/api/ingest", json=extra)
        assert r.status_code == 200 and r.json()["inserted"] == 6
        alert_list = client.get("/api/alerts").json()["alerts"]
        assert {a["type"] for a in alert_list} == {"OVERLOAD", "IDLE"}
        ov = next(a for a in alert_list if a["type"] == "OVERLOAD")
        assert ov["machine_id"] == "M02"

        # Supervisor acknowledges with RCA note via cookie session
        from urllib.parse import quote

        path = f"/api/alerts/{quote(ov['alert_id'], safe='')}/ack"
        r = client.post(path, json={"note": "tool jam, spindle load sustained"})
        assert r.status_code == 200
        acked = r.json()["alert"]
        assert acked["status"] == "acknowledged"
        assert acked["acknowledged_by_name"] == "Ramesh"
        assert acked["rca_note"] == "tool jam, spindle load sustained"
        assert client.post(path, json={"note": "x"}).status_code == 200
        assert client.post("/api/alerts/NOPE:M01:2026-11-10T00:00:00Z/ack", json={"note": "x"}).status_code == 404

        # Machine live states
        machines = client.get("/api/machines").json()["machines"]
        assert len(machines) == 12
        m01 = next(m for m in machines if m["machine_id"] == "M01")
        assert m01["state"] == "CUTTING"
        assert m01["kw"] == pytest.approx(6.10)

        # Manager login: read allowed, ack + correction forbidden
        client.post("/api/logout")
        assert client.post("/api/login", json={"pin": "4444"}).status_code == 200
        assert client.get("/api/reports/summary?date=2026-11-10").status_code == 200
        assert client.post(path, json={"note": "manager cannot ack"}).status_code == 403
        corr = {
            "packet_id": "PKT-005",
            "field": "kwh_total",
            "corrected_value": 1242.0,
            "reason": "test",
        }
        assert client.post("/api/corrections", json=corr).status_code == 403

        # Maintenance login: correction allowed and raw stays immutable
        client.post("/api/logout")
        assert client.post("/api/login", json={"pin": "3333"}).status_code == 200
        r = client.post("/api/corrections", json=corr)
        assert r.status_code == 200
        assert r.json()["correction"]["created_by_name"] == "Meenakshi"
        raw = client.get("/api/raw").json()["packets"]
        p005 = next(p for p in raw if p["packet_id"] == "PKT-005")
        assert p005["kwh_total"] == 1241.72
        assert p005["effective_kwh_total"] == 1242.0
        assert p005["corrected_fields"] == ["kwh_total"]

        # Faults & meters endpoints
        f = client.get("/api/faults").json()
        assert f["total"] == 1 and f["by_meter"] == {"EM-05A": 1}
        meters = client.get("/api/meters").json()
        assert any(
            a["meter_id"] == "EM-05B" and a["machine_id"] == "M05"
            for a in meters["assignments"]
        )
        # Bad correction target
        r = client.post(
            "/api/corrections",
            json={"packet_id": "NOPE", "field": "kw", "corrected_value": 1.0, "reason": "x"},
        )
        assert r.status_code == 404
