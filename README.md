# CNC Power & Energy Monitor — Unit-2

Local, LAN-only web system that turns messy clamp-on smart-meter telemetry from **12 CNC machines
in 3 cells** into **trustworthy alerts** (idle > 15 min, trip, sustained overload — without
startup-spike alert storms) and **per-shift / per-cell / Time-of-Day cost reports**.

Built for the Q4 "AI-Assisted Coding Round" brief (90-minute vertical slice). No cloud, no
ThingSpeak/AWS, no external CDN or internet access at runtime.

> **Runtime:** Python 3.12 + FastAPI + SQLite + vanilla HTML/JS. **Docker is not required** and
> was not used (optional in the brief).

---

## 1. Quick start (exact steps)

Prerequisites: **Python 3.10+** (developed/tested on 3.12) and `pip`.

### Linux (target electrical-room box) / macOS
```bash
cd q4-power-monitor
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8080
# equivalent: python -m app
```

### Windows (PowerShell)
```powershell
cd C:\Users\Blessy\q4-power-monitor
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m app
```

Open **http://localhost:8080** and log in with a PIN (see users below). On first start the app
creates `data/power_monitor.db` automatically and seeds the 12 machines, meter assignments
(including the M05 swap) and 5 users.

- Port override: `PORT=9090 python -m app` (PowerShell: `$env:PORT=9090; python -m app`)
- DB override: `POWER_MONITOR_DB=/path/to/file.db`
- Reset local data: stop the app and delete `data/power_monitor.db*` (raw data is seed-free and
  recreated on next start).

### Docker (optional, not used)
No `docker-compose.yml` is included because Docker was not needed. If desired, a simple image
would be `FROM python:3.12-slim`, copy the repo, `pip install -r requirements.txt`, and run the
same uvicorn command exposed on `8080`.

---

## 2. Load the sample messy feed

The brief's feed (12 entries: 11 unique packets, duplicate `PKT-003`, fault `PKT-010`, 8-second
spike `PKT-004/005`, meter swap `EM-05A→EM-05B`, UTC out-of-order `PKT-013/015`, tariff-crossing
`PKT-016/017`) can be loaded three ways — all idempotent:

- **UI:** after login click **“Load sample feed”** in the header.
- **CLI:** `python -m app.load_sample`
- **HTTP:** `curl -X POST http://localhost:8080/api/sample/load`

Expected result on a fresh DB: `received: 12, inserted: 11, duplicates: 1, faults: 1`.

### Push your own packets
`POST /api/ingest` (open on the LAN for gateways) accepts a single JSON object, a JSON array, or
`{"packets":[...]}`:
```bash
curl -X POST http://localhost:8080/api/ingest \
  -H "Content-Type: application/json" \
  -d '[{"packet_id":"PKT-100","meter_id":"EM-01A","ts":"2026-11-10T06:00:00+05:30","kw":6.2,"kwh_total":1240.10}]'
```
Fields: `packet_id`, `meter_id`, `ts` (ISO-8601 with `Z` or offset; naive assumed IST), `kw`,
`kwh_total`. Faults (`kw = -999`/negative/null or `kwh_total` null/negative) are stored + counted
and excluded from energy/peak maths. Duplicate `packet_id` → ignored (first write wins).

---

## 3. Users (PIN login)

| User | PIN | Role | Can do |
|---|---|---|---|
| Ramesh | `1111` | supervisor | view all, acknowledge alerts + RCA note |
| Anitha | `2222` | supervisor | view all, acknowledge alerts + RCA note |
| Meenakshi | `3333` | maintenance | view all, acknowledge alerts, add corrections |
| Kavitha | `4444` | manager | view reports/alerts/raw, read-only for ack/corrections |
| Prakash | `5555` | it_admin | view all, acknowledge alerts, add corrections |

```bash
# Login (returns a session cookie + token; token also accepted as X-Session-Token)
curl -i -c cookies.txt -X POST http://localhost:8080/api/login \
  -H "Content-Type: application/json" -d '{"pin":"1111"}'
```

---

## 4. What the UI shows

- **Overview** — live state (CUTTING / IDLE / OFF / OVERLOAD / NO_DATA), kW and last reading per
  machine, grouped by cell.
- **Alerts** — OPEN / ACKNOWLEDGED alerts with evidence; supervisors/maintenance/IT admin can
  acknowledge and save an RCA note. (The sample feed correctly shows **0 alerts**: the 17.5 kW
  spike lasts 8 s < 60 s debounce and M01's idle lasts 10 min < 15 min threshold.)
- **Reports** — date picker (shift-attribution date); summary cards; per-shift and per-cell kWh,
  ToD tariff cost split, idle waste kWh + Rs, peak kW; top-3 energy-wasting machines per shift
  and week; per-machine breakdown for all 12 machines.
- **Faults & Corrections** — raw fault counts + packets, append-only corrections ledger and
  add-correction form (maintenance/IT admin), time-bounded meter→machine assignments.
- **Raw Telemetry** — append-only view showing raw vs effective values, faults and corrections.

---

## 5. API summary

| Method & path | Auth | Purpose |
|---|---|---|
| `GET /api/health` | open | status + packet/fault counts |
| `POST /api/ingest` | open (LAN) | ingest single/array/`{packets}`; dedupe, fault flag |
| `POST /api/sample/load` | open | idempotently load brief's sample feed |
| `POST /api/login` `{pin}` | open | create session (cookie + token) |
| `POST /api/logout` | token | end session |
| `GET /api/me` | user | current user + permissions |
| `GET /api/machines` | user | latest machine state + kW |
| `GET /api/alerts?type=&machine_id=` | user | derived alerts + ack/RCA status |
| `POST /api/alerts/{alert_id}/ack` `{note}` | ack role | acknowledge + store RCA note |
| `GET /api/faults` | user | all-time raw fault counts + packets |
| `GET /api/corrections` | user | ledger entries |
| `POST /api/corrections` `{packet_id,field,corrected_value,reason}` | maintenance/it_admin | append ledger correction |
| `GET /api/meters` | user | meter assignments + machines |
| `GET /api/raw` | user | raw packets with effective values + flags |
| `GET /api/reports/summary?date=YYYY-MM-DD` | user | full shift/cell/machine report + top-3 + faults |
| `GET /` , `/static/*` | open | web UI |

`alert_id` format: `TYPE:MACHINE:START_UTC` (e.g. `OVERLOAD:M02:2026-11-10T04:30:00Z`);
URL-encode colons if your client requires it.

---

## 6. Expected results on the brief's sample feed

- Stored: **11 unique packets** (duplicate `PKT-003` ignored); **1 raw fault** `PKT-010` stored
  and counted for `EM-05A`, excluded from kWh/cost/peak.
- Date **2026-11-10** totals: **6.35 kWh**, **Rs 54.3375**.
  - Shift A: 3.52 kWh = M01 1.62 + M06 1.90 (all Normal @ Rs 8.00 = Rs 28.16)
  - Shift B: 2.83 kWh = M09 17:50→18:10 split 1.415 Normal (Rs 11.32) + 1.415 Peak (Rs 14.8575)
  - Shift C: 0
- Idle waste: M01 06:00→06:10 = **1.05 kWh / Rs 8.40**; top wasting Shift A/week = M01.
- Alerts: **0** (spike suppressed; 10-minute idle below threshold). Add a sustained overload,
  >15 min idle or an odometer reset to see alerts fire.
- M05 mapping: `EM-05A → M05` until 10:00 IST, `EM-05B → M05` from 10:00 IST (new meter's first
  reading is a baseline). Sample feed has no energy interval for M05 because EM-05A has only one
  valid reading and PKT-010 is a fault.

---

## 7. Tests

```bash
python -m pytest -q
# 13 passed
```
Covers: duplicate/timezone/out-of-order ingest, fault storage & exclusion, raw + ledger
immutability triggers, sample-feed report math, tariff/shift/midnight boundary allocation, shift C
day attribution, odometer reset + TRIP alert, meter swap mapping, 8 s spike suppression,
sustained/ongoing overload, idle >15 min dedupe, ack + RCA persistence, corrections folded into
reports while raw stays intact, and an end-to-end API auth/role test.

---

## 8. Project structure

```
q4-power-monitor/
├── README.md              ← this file (exact run steps)
├── DESIGN.md              ← architecture, data model, algorithms, trade-offs
├── ASSUMPTIONS.md         ← numbered assumptions (timezones, resets, thresholds, roles…)
├── DECISIONS.md           ← What works/partly/not done + ADRs + Where AI was wrong
├── FINAL_WRITEUP.docx     ← fillable candidate-authored final write-up template
├── PROMPTS.md             ← raw AI prompt log (chronological)
├── requirements.txt
├── app/
│   ├── __init__.py
│   ├── __main__.py        ← `python -m app`
│   ├── config.py          ← machine profiles, users, assignments, sample feed, thresholds
│   ├── timeutil.py        ← UTC/IST parsing, shift/tariff, boundary slicing
│   ├── db.py              ← SQLite schema, append-only triggers, seed
│   ├── ingest.py          ← ingest, effective readings, assignments, corrections, faults
│   ├── analytics.py       ← energy intervals, report builder, live states
│   ├── alerts.py          ← idle/overload/trip derivation + ack/RCA
│   ├── auth.py            ← PIN users, sessions, permissions
│   ├── main.py            ← FastAPI app + routes + static UI
│   ├── load_sample.py     ← CLI sample loader
│   └── static/
│       ├── index.html      ← app shell + login markup + inline SVG icon sprite
│       ├── styles.css      ← local design system (tokens, layout, responsive rules)
│       └── app.js          ← API calls, view rendering, filters, ack/correction flows
├── tests/
│   └── test_edge_cases.py
└── data/                  ← runtime SQLite DB (gitignored)
```

---

## 9. Submission artifacts

- `README.md`, `DESIGN.md`, `ASSUMPTIONS.md`, `DECISIONS.md`, `PROMPTS.md` — present.
- `docker-compose.yml` — intentionally absent (Docker optional and not used).
- **Final typed write-up** — the brief requires a short typed document explaining design
  choices, trade-offs and where the AI tool helped or misled, **written by the candidate in their
  own words** (AI-authorship checked). A fillable Word template is provided at
  `FINAL_WRITEUP.docx` — replace every bracketed placeholder with your own answers and delete the
  grey guidance lines before submitting. It is intentionally **not** pre-written here.
- **`PROMPTS.md`** must contain every raw AI prompt sent during the assessment. Existing entries
  are logged; append any new prompts (including follow-ups and failed attempts) chronologically.

---

## 10. Scope notes / limitations

- Docker omitted (optional); notification channels (SMS/push) omitted — LAN in-app/API alerts only.
- CT ratio is metadata on assignments (default `1.0`, readings treated as calibrated since the
  brief supplies no ratios); corrections ledger handles scaling fixes manually.
- Analytics recompute per request from immutable raw + ledger (fine for this dataset size).
- Allocation uses proportional-time + step-hold state assumptions — see `ASSUMPTIONS.md`.
- No cloud services, no external JS/CSS/fonts.
