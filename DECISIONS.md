# DECISIONS — CNC Power & Energy Monitor (Unit-2)

## 1. What works / What partly works / What I did not do

### What works (implemented, tested, smoke-tested)
- **Immutable raw ingest** (`POST /api/ingest`): single object, array or `{packets:[...]}`;
  `packet_id` dedupe (first write wins); UTC-normalised timestamps from `Z` and `+05:30`;
  SQLite triggers reject `UPDATE`/`DELETE` on `raw_packets`.
- **Fault handling**: `-999`, negative or `null` readings stored and counted per meter, excluded
  from kWh, cost and peak-kW maths. Sample PKT-010 counted as 1 EM-05A fault.
- **Corrections ledger** (append-only, who + why): per-packet `kw` / `kwh_total` overrides folded
  into reports and alerts; raw rows never modified. Corrected faults become usable while raw
  fault counts stay truthful.
- **Time-bounded meter→machine mapping**: EM-05A→M05 until 10:00 IST and EM-05B→M05 from
  10:00 IST; first reading of EM-05B is treated as a new-odometer baseline.
- **Energy engine**: per-meter odometer deltas with out-of-order sorting, duplicate immunity and
  odometer-reset handling (`curr.kwh_total` after a reset, never negative).
- **Boundary allocation**: intervals split at IST shift (06/14/22), tariff (06/18/22) and
  assignment boundaries; energy allocated proportional to slice duration; shift C attributed
  to its start calendar day (verified across midnight).
- **Reports** (`GET /api/reports/summary?date=`): per shift/cell/machine kWh, ToD cost, idle waste
  kWh + Rs, peak kW, top-3 wasting machines per shift and week (plus week-by-shift), fault
  counts and correction count. Sample-feed numbers match hand calculations (6.35 kWh, Rs 54.3375,
  idle 1.05 kWh / Rs 8.40, zero faults in energy).
- **Alerts**: sustained overload (≥ 60 s; 8 s spike at PKT-004 suppressed), idle > 15 min (one
  per episode), trip on odometer reset. Deterministic alert IDs; acknowledgement + RCA note
  stored with user and timestamp in a separate `alert_acks` table.
- **PIN auth + roles** (DB sessions, cookie or `X-Session-Token`/Bearer): supervisor/maintenance/
  IT admin can acknowledge; maintenance/IT admin can add corrections; manager is read-only.
- **Web UI** (vanilla HTML/JS, no external assets): login, live machine states, alerts with
  ack/RCA, reports, faults & correction form + ledger + assignments, raw telemetry view, sample
  feed loader.
- **Ops**: auto-created SQLite DB/seeds on startup, `python -m app` / `uvicorn` run commands,
  sample CLI loader, 13 pytest edge-case tests, live HTTP smoke test.

### What partly works (known limits of the 90-minute slice)
- **CT ratio** is stored on assignments (default 1.0) but not auto-applied because the brief
  gives no ratio numbers; manual ledger corrections are the current mechanism.
- **Sparse-sampling approximations**: step-hold state and proportional time allocation are
  assumptions (documented in `ASSUMPTIONS.md`); 10-minute samples cannot capture sub-minute
  load shape, and energy between the last reading before a reset and the reset instant is not
  recoverable.
- **Peak kW** is the maximum valid effective reading in the period; it is not a de-spiked peak.
- **UI** is functional and desktop-first, not a polished mobile app.
- **Scale**: all analytics are recomputed in Python on each request — fine for 12 machines and
  minutes-level data, not tuned for millions of packets.

### What I did not do (deliberate or pending)
- **Docker / Compose** — optional in the brief; skipped in favour of a direct Python run.
- **Push/SMS/WhatsApp/email notifications** — alerts are in-app/API only (LAN-only, no cloud).
- **Final typed write-up** — **must be authored by the candidate in their own words** (AI-authorship
  checked). A fillable template is included at `FINAL_WRITEUP.docx`; it is intentionally left
  blank for the candidate to complete.
- Multi-tenant users, password hashing, audit export, DB migrations, pagination, automated
  backups, CT-ratio recalibration UI — out of scope for this slice.

## 2. Architecture Decision Records (ADRs)

### ADR-01 — Stack: Python 3.12 + FastAPI + SQLite + vanilla JS, no Docker
- **Decision:** single Uvicorn process on `:8080`, SQLite file in `data/`, static UI served by
  the same app; Docker omitted.
- **Alternatives:** Node/Express + Postgres; Flask; Django; Docker Compose with Postgres.
- **Why:** already-installed toolchain, zero external services, fastest path to a working
  vertical slice; SQLite triggers give hard immutability; Run instructions are two commands.
- **Revisit if:** multi-writer concurrency, >100k packets/day, or platform mandates containers.

### ADR-02 — Derive analytics/alerts on read from sorted raw + ledger
- **Decision:** raw packets and corrections are the only durable truth; energy slices, reports
  and alerts are recomputed deterministically per request.
- **Alternatives:** materialise interval/alert rows on ingest (streaming state machines).
- **Why:** out-of-order and late packets become harmless; duplicate packets cannot double-count;
  corrections and new packets take effect immediately without backfills; easy to test.
- **Revisit if:** dataset grows large or request latency becomes noticeable (add cached
  projections keyed by max(seq)/correction id).

### ADR-03 — Strict immutability at DB level + separate ledgers
- **Decision:** SQLite `BEFORE UPDATE`/`BEFORE DELETE` triggers abort changes on `raw_packets`
  and `corrections`; corrections are new rows with `created_by`/`reason`/`created_at`; acks live
  in `alert_acks`.
- **Alternatives:** application-level discipline only; mutable packet rows with audit table;
  event sourcing.
- **Why:** brief's "strict immutability" is enforced even against bugs/SQL; simple to reason.
- **Revisit if:** schema evolution needs data migration (triggers would be dropped deliberately
  in a versioned migration).

### ADR-04 — Odometer reset rule
- **Decision:** sort valid readings per meter; `delta = curr - prev`; if `delta < 0`, interval
  energy = `curr.kwh_total` and raise a TRIP event; faults break the chain; first reading is a
  baseline only.
- **Alternatives:** `max - min` (wrong: negative/ignores consumption after reset); treat reset as
  0 kWh (undercounts); interpolate missing pre-reset energy (impossible from feed).
- **Why:** matches brief's breaker-trip behaviour and keeps all energy non-negative; documented
  unrecoverable gap before reset.
- **Revisit if:** meters report reset timestamp or have on-device backup totals.

### ADR-05 — Time-bounded meter→machine assignments
- **Decision:** `meter_assignments(meter_id, machine_id, valid_from_utc, valid_to_utc, ct_ratio)`;
  assigned by packet timestamp; EM-05A→M05 until 2026-11-10 10:00 IST, EM-05B→M05 after.
- **Alternatives:** hard-code M05 logic; map machine→meter 1:1; identify machines from packet
  fields (feed has none).
- **Why:** handles physical meter swaps and future re-assignments generically; both meters
  seamlessly roll into M05 totals.
- **Revisit if:** plant adds full meter inventory/CT configuration with effective dates and
  numeric ratio changes.

### ADR-06 — Proportional time split at shift/tariff/assignment boundaries
- **Decision:** split each meter interval at all IST boundaries (06/14/18/22), allocate energy
  by `slice_seconds / interval_seconds`, take shift/tariff from slice local start.
- **Alternatives:** assign whole interval to start-time tariff (misattributes 18:00 crossing);
  integrate kW trapezoids (feed may be sparse/faulty); split by average power (similar result
  here, less faithful to odometer total).
- **Why:** simple, deterministic, conserves odometer energy exactly; matches hand calculation for
  17:50→18:10 (1.415 + 1.415 kWh).
- **Revisit if:** sub-minute load curves or billing-grade tariff boundaries are required.

### ADR-07 — Anti-alert-storm rules
- **Decision:** overload episode only alerts when held high ≥ 60 s; idle episode only > 15 min;
  trip only on odometer reset; one alert per episode with deterministic ID; no repeated firing
  while an episode continues.
- **Alternatives:** alert on every high reading (flood — brief's 8 s spike produced 20 alerts);
  require 2+ consecutive readings (misses sparse 10-min cadence); fixed cooldown only.
- **Why:** directly addresses Ramesh's startup surge while catching sustained overloads; 60 s is
  a single constant in `config.py`.
- **Revisit if:** plant reports overload patterns shorter than 60 s that matter (tune debounce).

### ADR-08 — Shift C attribution & report date
- **Decision:** shift C 22:00–06:00 attributed to the date it started; reports and top-3 group
  by shift attribution date (`report D = A(D)+B(D)+C(D)`); week Mon–Sun by same date.
- **Alternatives:** group by calendar timestamp date (splits C shift across two reports).
- **Why:** matches brief's explicit attribution and keeps shifts whole for supervisors.
- **Revisit if:** payroll/billing demands calendar-day alignment instead.

### ADR-09 — Faults stored, counted, excluded; corrections can rehabilitate them
- **Decision:** `is_fault` flag on ingest for `kw` null/<0 or `kwh_total` null/<0; report fault
  counts use raw flags; effective readings apply latest ledger override per (packet, field), so a
  fully corrected fault participates in reports/alerts again.
- **Alternatives:** drop fault packets (violates brief); treat -999 as kW (garbage peaks/energy);
  mutate raw (forbidden).
- **Why:** satisfies Meenakshi's fault visibility and immutability; makes manual corrections
  actually useful.
- **Revisit if:** fault taxonomy needs per-code categories (comms vs meter vs CT).

### ADR-10 — Auth model
- **Decision:** 5 seeded users with PIN login, DB-backed bearer/cookie sessions, role checks:
  ack = supervisor/maintenance/it_admin; corrections = maintenance/it_admin; all authenticated
  read reports/raw; ingest/sample/health open on LAN.
- **Alternatives:** HTTP basic per user; OAuth/JWT; no auth.
- **Why:** matches brief's "(PIN, role)" list and gateway reality (gateways cannot log in);
  simple demo.
- **Revisit if:** exposed beyond trusted LAN; then hash PINs, require gateway tokens, add TLS.

### ADR-11 — Top-3 wasting definition
- **Decision:** rank machines by idle kWh (descending), tie-break idle cost then machine id, omit
  zero-waste machines, up to 3; produce per shift (date), week overall and week-by-shift.
- **Alternatives:** rank by total kWh or total cost (hides idle waste KPI Kavitha asked for).
- **Why:** "energy-wasting" best maps to idle kWh; also returns idle Rs and total kWh context.
- **Revisit if:** manager wants total-consumption leaders instead (easy to add a second ranking).

### ADR-12 — Top summary for date
- **Decision:** report "date" = shift-attribution date; default date = latest shift date with
  energy slices (else latest machine reading date, else today IST).
- **Why:** avoids an empty default report after loading the sample feed (2026-11-10).
- **Revisit if:** operators need "today" live view independent of historical sample data.

### ADR-13 — UI visual language: industrial operations console
- **Decision:** custom local design system in `app/static/styles.css` — graphite control rail,
  warm paper canvas, burnt-amber accent, DIN-style display + tabular mono data type, inline SVG
  icon sprite, split sign-in with operator roster, load bars on machine cards, dense data tables
  and ranked idle-waste cards. No external fonts, CSS frameworks or CDNs.
- **Alternatives:** generic component-library dashboard (felt templated/AI-generated), dark neon
  analytics theme (weaker for shop-floor readability), external CDN fonts (breaks LAN-only rule).
- **Why:** reads like a purpose-built plant monitoring product while keeping every API contract
  and workflow unchanged; consistent tokens, focus states, aria labels and responsive layout
  from desktop to phone-width.
- **Revisit if:** plant brand guidelines or a formal component library are supplied.

## 3. Where the AI was wrong and how I caught it
*(This section records real issues observed while building; keep appending as work continues.)*

1. **PDF couldn't be read directly by the model** — the assistant's PDF reader returned "this
   model does not support pdf input". Caught immediately; extracted the text with `pypdf`
   instead. No impact on the application.
2. **Sample-feed counts were wrong in the first docs/tests, then made worse by a "fix"** — the AI
   documented "13 entries, 12 unique" when the brief actually lists **12 entries (11 unique:
   PKT-003 repeats once)**. While correcting, it added an extra duplicate, briefly putting three
   PKT-003 rows in `config.py`. `pytest` failed (`received`/`inserted`/`duplicates` mismatches)
   and the extra row was removed; `ASSUMPTIONS.md` and tests were corrected to 12 / 11 / 1 / 1.
   **Catch mechanism:** automated sample-ingest tests asserting exact counts.
3. **Shift-boundary test arithmetic was internally inconsistent** — the AI first asserted
   Shift B = 1.0 kWh for the 21:50→22:10 + 13:50→14:10 test while its own later assertion expected
   1.5 kWh. `pytest` showed 1.5 obtained; the engine was right (1.0 Peak/B + 0.5 Normal/B =
   Rs 14.50) and the test expectations were fixed. **Catch mechanism:** pytest failure diff.
4. **Correction-field ordering expectation** — test expected `["kwh_total", "kw"]` while the
   implementation returns alphabetical `["kw", "kwh_total"]`. Not an engine bug; test corrected
   after pytest failure.
5. **Meter-assignment boundary nuance found while testing** — a decoy EM-05B reading placed
   before the meter's assignment start created a tiny energy slice inside the assigned window
   (because the long interval was split at the assignment boundary and only the mapped fraction
   was attributed). Confirmed the behaviour matched ADR-05/ASSUMPTIONS #25; removed the decoy
   from the core swap test and documented the rule rather than changing the engine.
6. **Idle-episode documentation drift** — docs originally said an open idle episode waits for a
   closing reading; the engine also alerts an ongoing episode once observed idle readings span
   >15 min. Docs (`DESIGN.md`, `ASSUMPTIONS.md #13`) were updated to match the tested behaviour.

*Candidate: add your own observations here after you finish the build/review — especially any
place where the AI's suggestion felt wrong and how you verified it.*

## 4. Verification
- `python -m pytest -q` → **13 passed** (dedupe, tz/out-of-order, faults, immutability, boundary
  splits, midnight shift C, reset + trip, meter swap, spike suppression, sustained overload,
  idle dedupe, ack/RCA, corrections, API auth/roles end-to-end).
- Live smoke on `http://localhost:8080`: health ok → sample load 12 received / 11 inserted /
  1 duplicate / 1 fault → manager login → report 6.35 kWh, Rs 54.3375, idle 1.05 kWh / Rs 8.40,
  1 fault → alerts 0 → `/` and `/static/app.js` served (200).
- Browser UI check: PIN login as Ramesh → Load sample feed toast (11 inserted, 1 duplicate, 1
  fault) → Overview shows 4 CUTTING / 8 NO DATA with latest reading 18:10 IST → Reports renders
  6.35 kWh, ₹54.34, M01 top waste, fault count 1 → Alerts shows zero with explanation → Faults &
  Corrections shows PKT-010 and the EM-05A/EM-05B mapping → Raw shows 11 packets. No JS console
  errors (only the expected initial 401 from `/api/me` before login).
