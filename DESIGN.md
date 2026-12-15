# DESIGN — CNC Power & Energy Monitor (Unit-2)

## 1. Goal & scope (90-minute vertical slice)
A LAN-only web system that ingests messy gateway telemetry from 12 CNC machines (3 cells),
stores it immutably, and turns it into **trustworthy alerts** (idle > 15 min, trip, sustained
overload — without startup-spike storms) and **shift / cell / tariff cost reports**.

**Stack:** Python 3.12, FastAPI, SQLite (stdlib `sqlite3`, WAL), vanilla HTML/JS UI, single
Uvicorn process on `http://localhost:8080`. Docker not used (optional in the brief).

```
gateways ──HTTP POST /api/ingest──►  ingest.py ──► SQLite  raw_packets (append-only)
                                                     corrections (append-only ledger)
                                                          │
                                      analytics.py ◄──────┤ derive on read (sorted, idempotent)
                                      alerts.py    ◄──────┘
                                                          │
                     browser (PIN session) ◄── FastAPI app/main.py ── /api/alerts, /api/reports/...
```

Why derive-on-read: raw data arrives duplicated and out of order, and must stay immutable.
Recomputing intervals/alerts from the sorted, effective (raw + ledger) readings makes late
packets and duplicates harmless and keeps a single source of truth. Dataset is small
(12 machines, minutes-level cadence).

## 2. Data model
- `raw_packets(seq, packet_id UNIQUE, meter_id, ts_raw, ts_utc, kw, kwh_total, is_fault, received_at)`
  — insert-only. SQLite triggers abort `UPDATE`/`DELETE`. Duplicates dropped by `packet_id`
  (`INSERT OR IGNORE`, first write wins). `is_fault = kw IS NULL OR kw < 0 OR kwh_total IS NULL`
  (`-999` / `null`). Faults are stored and counted, excluded from energy/peak maths.
- `corrections(id, packet_id, field kw|kwh_total, corrected_value, reason, created_by, created_at)`
  — append-only ledger. Effective reading = raw packet with the latest correction per
  `(packet_id, field)` overlaid; raw row is never touched. A corrected fault becomes usable
  only when both fields are valid; raw fault counts still reflect incoming telemetry.
- `meter_assignments(meter_id, machine_id, valid_from_utc, valid_to_utc, ct_ratio)` — time-bounded
  meter→machine mapping. Seeded: one meter per machine, plus **EM-05A→M05 until 10:00 IST
  and EM-05B→M05 from 10:00 IST** on 2026-11-10.
- `machines(machine_id, cell, machine_type, rated_max_kw, off_below_kw, idle_max_kw)` — seeded
  from the brief's profile table.
- `users(username, pin, role, display_name)`, `sessions(token, username, created_at)` — PIN login
  (`Ramesh 1111`, `Anitha 2222`, `Meenakshi 3333`, `Kavitha 4444`, `Prakash 5555`).
- `alert_acks(alert_id PK, acked_by, acked_at, rca_note)` — acknowledgement + RCA note stored
  separately from derived alerts.

## 3. Time, shifts and tariffs
- All timestamps normalised to UTC (fixed-width ISO string) on ingest; input `Z` and `+05:30`
  both handled (naive timestamps are assumed IST). Business logic converts to **IST (+05:30, no DST)**.
- Shifts (IST): **A 06:00–14:00, B 14:00–22:00, C 22:00–06:00** attributed to the shift's start
  calendar day (so 00:00–06:00 belongs to previous day's C shift). Reports group by this shift
  attribution date: report D = A(D) + B(D) + C(D) (where C(D) ends 06:00 on D+1).
- Tariffs (IST): **Peak 18:00–22:00 @ Rs 10.50**, **Normal 06:00–18:00 @ Rs 8.00**,
  **Off-peak 22:00–06:00 @ Rs 6.00** per kWh.

## 4. Energy computation (per meter odometer)
For each meter, sort **valid effective** readings by `ts_utc`. For each consecutive pair
`(prev, curr)` with `dt > 0`:
- `delta = curr.kwh_total - prev.kwh_total`.
- If `delta < 0` → **odometer reset** (breaker trip / swap to zero). Energy for the interval is
  `curr.kwh_total` (assumed consumption since reset); record a trip event at `curr.ts`.
- Else energy = `delta`.
- First reading of a meter only establishes a baseline (no interval, no energy). This naturally
  handles the M05 meter swap: EM-05A and EM-05B are separate odometers; both are stitched to
  M05 through the assignment table.
- A fault packet breaks the odometer chain (it is excluded), so the next valid packet closes the
  interval from the previous valid one.

### Boundary allocation
Each interval `[t1,t2]` with energy `E` is split at every IST boundary in `(t1,t2)`:
shift (06/14/22), tariff (06/18/22) and assignment change. Each slice gets
`E * slice_seconds / total_seconds` (constant average power over the interval). Shift and tariff
are taken from the slice's local start time. Example: PKT-016→PKT-017 (17:50→18:10 IST, 2.83 kWh)
splits 1.415 kWh Normal + 1.415 kWh Peak = Rs 26.1775.

### State & idle waste
State at a reading: `OFF` if `kw < off_below`; `IDLE` if `kw <= idle_max`; `CUTTING` if
`kw <= rated_max`; otherwise `OVERLOAD`. State is **held until the next valid reading**
(step-hold) — used only for slices covered by an observed reading. A slice is idle waste when the
machine's held state at slice start is `IDLE`; its energy is multiplied by that slice's tariff.

## 5. Alerts (derived, deduplicated, acknowledged separately)
Stable ID: `<TYPE>:<machine_id>:<start_utc seconds>Z`.
- **OVERLOAD** — episode of consecutive readings with `kw > rated_max`. Duration = first
  subsequent non-overload reading minus episode start (held-state), or last high reading minus
  start if still open. Alert only if duration **≥ 60 s** (`OVERLOAD_DEBOUNCE_SECONDS`).
  An 8-second spike (PKT-004 17.5 kW → PKT-005 6.1 kW) is 8 s < 60 s → suppressed.
- **IDLE** — episode of held `IDLE` state. Alert once the episode duration exceeds **15 min**
  (900 s); one alert per episode. An episode closed by a non-idle reading uses that closing time;
  a still-open episode at end of data alerts only if the observed idle span itself exceeds 15 min
  (a single trailing reading cannot alert). Sample PKT-001 (idle 06:00) → PKT-003 (cutting
  06:10) = 10 min → no alert.
- **TRIP** — an odometer reset detected between consecutive valid readings of a meter, mapped to
  the machine at reset time. One alert per reset event.
- One alert per episode/event; acknowledgement and RCA note stored in `alert_acks` with user and
  timestamp. Supervisor / maintenance / IT admin may acknowledge; manager has read-only access.

## 6. Reports & API
- `GET /api/reports/summary?date=YYYY-MM-DD` (default latest data date): per-shift, per-cell and
  per-machine **kWh, cost by tariff, idle kWh + idle cost, peak kW** (max valid effective kW);
  top-3 energy-wasting machines (ranked by idle kWh) per shift and for the week (Mon–Sun IST by
  shift-attribution date); raw fault counts per meter. Corrections are folded into effective
  readings automatically. Unmapped meter readings are stored raw but excluded from reports/alerts.
- Raw ingest: `POST /api/ingest` (single object or array, open on LAN); returns inserted /
  duplicate / fault / rejected counts. `GET /api/raw` shows raw + effective + fault flag.
- Other: `/api/machines` (latest state), `/api/alerts` + `/api/alerts/{id}/ack`,
  `/api/faults`, `/api/corrections`, `/api/meters`, `/api/login|logout|me`, `/api/health`,
  `/api/sample/load` (idempotent sample feed loader).

## 7. Trade-offs & what is deliberately out of scope
- Proportional time allocation (not trapezoidal integration) — simple, defensible, matches
  odometer ground truth; sparse 10-minute samples cannot capture sub-minute load shape.
- Step-hold state may overstate idle/overload durations across long gaps — assumption documented.
- CT ratio is modelled on assignments but the feed gives no ratio values; readings are treated
  as already scaled (ratio 1.0). Manual ledger corrections are the escape hatch.
- No cloud/notifications/SMS, no Docker, no multi-tenant auth — LAN demo with PIN sessions.
- AI-assisted docs/code are permitted; the final typed write-up is authored by the candidate.
