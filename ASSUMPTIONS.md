# ASSUMPTIONS

1. **Timezone** — timestamps with `Z` are UTC; offsets (e.g. `+05:30`) are honoured and converted
   to UTC for storage. Naive timestamps (no offset) are assumed to be IST, the plant's local time.
   All shift/tariff calculations use IST (+05:30, no DST).
2. **Canonical timestamp format** — stored as UTC `YYYY-MM-DDTHH:MM:SS.ffffffZ` so lexicographic
   and chronological order agree.
3. **Duplicates** — `packet_id` is the idempotency key. First write wins; later packets with the
   same id are ignored (even if values differ) and reported as duplicates. Raw rows are append-only.
4. **Fault definition** — a packet is a fault when `kw` is `null`/negative (`-999`), `kwh_total`
   is `null`, or `kwh_total` is negative. Faults are stored, counted per meter from raw telemetry,
   and excluded from kWh, cost and peak-kW calculations.
5. **Corrections** — manual corrections are append-only ledger entries targeting a `packet_id`
   and field (`kw` or `kwh_total`), with `reason` and `created_by`. The latest correction per
   (packet, field) wins for reports/alerts. Raw telemetry is never changed. Fault counts always
   reflect raw incoming telemetry, not corrected values.
6. **Odometer reset** — if a valid reading's `kwh_total` is lower than the previous valid reading
   of the same meter, the meter odometer reset to 0. Interval energy = current `kwh_total`.
   Energy consumed between the previous reading and the reset instant is unrecoverable from the
   feed and is not counted. A reset raises a TRIP alert.
7. **Faults break the odometer chain** — intervals are computed between consecutive *valid*
   readings of the same meter, skipping faults.
8. **Meter swap** — each physical meter has its own odometer; the first reading of a new meter is
   a baseline only (no interval energy from earlier readings of the old meter). Meter→machine
   mapping is time-bounded; M05 maps EM-05A until 2026-11-10 10:00 IST and EM-05B from then.
9. **CT ratio** — the brief supplies no numeric CT ratios, so all seed assignments use
   `ct_ratio = 1.0` and delivered kW values are treated as already calibrated. The column exists
   for future configuration; corrections handle scaling problems today.
10. **Interval energy attribution** — interval energy (odometer delta) is split across shift,
    tariff and assignment boundaries in proportion to time, assuming constant average power over
    the interval. A slice's shift/tariff comes from its local start instant.
11. **Machine state thresholds** — from the profile table: `kw < off_below` → OFF;
    `off_below ≤ kw ≤ idle_max` → IDLE; `idle_max < kw ≤ rated_max` → CUTTING;
    `kw > rated_max` → OVERLOAD. The tiny gap in the brief's ranges (e.g. 1.80–1.81) is absorbed
    by the `≤ idle_max` rule.
12. **Step-hold state** — a reading's state is assumed to hold until the next valid reading of the
    machine. Idle waste is the energy of slices whose held state at slice start is IDLE. No state
    or waste is inferred before a machine's first reading or after its last reading.
13. **Idle alert** — an IDLE episode runs from the reading where the machine enters IDLE until the
    first later reading where it is not IDLE (held-state duration). Alert only if the episode
    lasts **more than 15 minutes**; one alert per episode. If the episode is still open at the
    last reading, it alerts only when the observed idle readings themselves span more than 15
    minutes (a single trailing idle reading has no known duration and does not alert). Sample
    feed: 06:00 idle → 06:10 cutting = 10 min → no alert.
14. **Overload debounce** — sustained overload requires `kw > rated_max` to last **≥ 60 seconds**
    (first overload reading to closing non-overload reading, or to last high reading if open).
    An 8-second startup spike is suppressed. Threshold is a single constant
    (`OVERLOAD_DEBOUNCE_SECONDS`) for easy tuning.
15. **Trip alert** — only odometer resets on a mapped meter raise TRIP (breakers reset the
    counter). A new meter's first reading is a baseline, not a reset. Meter fault packets count as
    faults, not machine trips.
16. **Shifts** — A 06:00–14:00, B 14:00–22:00, C 22:00–06:00 IST. C shift is attributed to the
    calendar date on which it started (00:00–06:00 belongs to the previous day's C shift).
    Reports and top-3 groupings use this shift attribution date: a report dated D contains
    A(D) 06:00–14:00, B(D) 14:00–22:00 and C(D) 22:00 D–06:00 D+1. The 00:00–06:00 segment of
    calendar date D belongs to shift C of D-1 and appears in report D-1.
17. **Week** — Monday through Sunday by shift attribution date containing the report date (a C
    shift that starts Sunday 22:00 and ends Monday 06:00 belongs to the week ending Sunday).
18. **Top wasting machines** — ranked by idle kWh (descending), tie-broken by idle cost and
    machine id; machines with zero idle waste are omitted; up to 3 returned.
19. **Peak kW** — maximum valid effective `kw` observed in the report period; faults excluded.
20. **Auth** — PIN-only login with session cookie. Ingest, sample loader and health are open on
    the LAN (gateways cannot log in). Acknowledge: supervisor, maintenance, it_admin. Corrections
    and meter reads: maintenance, it_admin. Reports/alerts/machines/raw: any authenticated user.
    All users can view; manager is read-only for ack/corrections.
21. **Persistence** — SQLite file `data/power_monitor.db` (override with `POWER_MONITOR_DB`).
    Schema, seed machines, meter assignments and users are created automatically on startup.
22. **Sample feed** — the brief's 12 entries include one duplicate, so 11 unique packets; they
    are loaded via `POST /api/sample/load` or `python -m app.load_sample`. Loading is idempotent.
23. **UI language/currency** — English, Rs (INR), IST display.
24. **Unmapped meters** — a packet from a meter with no assignment at its timestamp is still
    stored immutably and counted in raw faults if faulty, but it is excluded from machine
    timelines, energy intervals, reports and alerts. The same applies to the pre-assignment
    portion of an interval when an assignment starts mid-interval.
25. **Assignment mid-interval** — intervals are also split at meter-assignment `valid_from` /
    `valid_to` instants, and only slices whose start has an active assignment are attributed.
