"""Timezone helpers. All storage is UTC; all business logic uses IST (+05:30)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Iterator

UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))

SHIFT_A = "A"
SHIFT_B = "B"
SHIFT_C = "C"

TARIFF_PEAK = "peak"
TARIFF_NORMAL = "normal"
TARIFF_OFF_PEAK = "off_peak"

TARIFF_RATES = {
    TARIFF_PEAK: 10.50,
    TARIFF_NORMAL: 8.00,
    TARIFF_OFF_PEAK: 6.00,
}

# IST hours at which shift and/or tariff boundaries occur.
BOUNDARY_HOURS = (6, 14, 18, 22)


def parse_ts(value: str) -> datetime:
    """Parse an ISO-8601 timestamp into an aware UTC datetime.

    Handles trailing 'Z', explicit offsets such as '+05:30', and naive strings
    (assumed to be IST, the plant's local timezone).
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non-empty string")
    s = value.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f"invalid ISO-8601 timestamp: {value!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(UTC)


def fmt_utc(dt: datetime) -> str:
    """Canonical fixed-width UTC storage string (sortable lexicographically)."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def fmt_ist(dt: datetime) -> str:
    return dt.astimezone(IST).isoformat()


def fmt_utc_seconds(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def shift_for(local_dt: datetime) -> tuple[str, date]:
    """Return (shift code, shift attribution date) for an IST datetime.

    A 06:00-14:00, B 14:00-22:00, C 22:00-06:00 (attributed to start day).
    """
    local = local_dt.astimezone(IST)
    h = local.hour
    if 6 <= h < 14:
        return SHIFT_A, local.date()
    if 14 <= h < 22:
        return SHIFT_B, local.date()
    if h >= 22:
        return SHIFT_C, local.date()
    # 00:00-06:00 is the tail of the previous day's C shift.
    return SHIFT_C, local.date() - timedelta(days=1)


def tariff_for(local_dt: datetime) -> str:
    """Return tariff key for an IST datetime."""
    h = local_dt.astimezone(IST).hour
    if 18 <= h < 22:
        return TARIFF_PEAK
    if 6 <= h < 18:
        return TARIFF_NORMAL
    return TARIFF_OFF_PEAK


def interval_slices(
    start_utc: datetime, end_utc: datetime, extra_boundaries: list[datetime] | None = None
) -> Iterator[tuple[datetime, datetime]]:
    """Yield sub-intervals of [start, end) split at all IST shift/tariff boundaries
    and any extra boundaries (e.g. meter-assignment changes)."""
    if end_utc <= start_utc:
        return
    points = {start_utc, end_utc}
    local_start = start_utc.astimezone(IST)
    local_end = end_utc.astimezone(IST)
    d = local_start.date() - timedelta(days=1)
    last = local_end.date() + timedelta(days=1)
    while d <= last:
        for h in BOUNDARY_HOURS:
            b = datetime.combine(d, time(h, 0), tzinfo=IST).astimezone(UTC)
            if start_utc < b < end_utc:
                points.add(b)
        d += timedelta(days=1)
    for b in extra_boundaries or []:
        if b is not None and start_utc < b < end_utc:
            points.add(b)
    ordered = sorted(points)
    for a, b in zip(ordered, ordered[1:]):
        if b > a:
            yield a, b
