from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

CHROMIUM_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


def chromium_us_to_datetime_utc(value: int | None) -> datetime | None:
    if value in (None, 0):
        return None
    return CHROMIUM_EPOCH + timedelta(microseconds=int(value))


def chromium_us_to_iso_utc(value: int | None) -> str | None:
    dt = chromium_us_to_datetime_utc(value)
    return dt.isoformat() if dt else None


def datetime_to_chromium_us(value: datetime) -> int:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    delta = value.astimezone(timezone.utc) - CHROMIUM_EPOCH
    return int(delta.total_seconds() * 1_000_000)


def iso_utc_to_local_display(value: str | None) -> str:
    if not value:
        return ""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def parse_local_date_to_utc_iso(value: str | None, *, end_of_day: bool = False) -> str | None:
    if not value:
        return None
    parsed = datetime.strptime(value, "%Y-%m-%d").date()
    local_tz = datetime.now().astimezone().tzinfo
    local_dt = datetime.combine(parsed, time.max if end_of_day else time.min, tzinfo=local_tz)
    return local_dt.astimezone(timezone.utc).isoformat()

