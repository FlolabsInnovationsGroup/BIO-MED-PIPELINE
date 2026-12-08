"""Local clock times for imported sessions (the Atlas compares bedtimes and dates as the athlete lived them)."""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def from_unix_offset(ts: float, offset_s: float | None) -> dt.datetime:
    """Garmin style: UTC seconds plus the device's offset from UTC in seconds."""
    return dt.datetime.fromtimestamp(float(ts) + float(offset_s or 0), dt.timezone.utc).replace(tzinfo=None)


def from_unix_tz(ts: float, tz: str | None) -> dt.datetime:
    """Withings style: UTC seconds plus an IANA zone name."""
    try:
        zone = ZoneInfo(tz) if tz else dt.timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        zone = dt.timezone.utc
    return dt.datetime.fromtimestamp(float(ts), zone).replace(tzinfo=None)


def from_iso_local(text: str) -> dt.datetime:
    """Polar style: ISO 8601 with or without an offset; the clock time as written is the local time."""
    s = str(text).strip().replace('Z', '+00:00')
    return dt.datetime.fromisoformat(s).replace(tzinfo=None)


def hhmm(t: dt.datetime) -> str:
    return f'{t.hour:02d}:{t.minute:02d}'


_ISO_DUR = re.compile(r'^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$')


def iso_duration_s(text: str) -> float | None:
    """'PT1H2M3.5S' -> 3723.5 (Polar exercise durations)."""
    m = _ISO_DUR.match(str(text or '').strip())
    if not m or not any(m.groups()):
        return None
    d, h, mi, s = m.groups()
    return int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + float(s or 0)


def clock(secs: float) -> str:
    secs = int(round(secs))
    h, m, s = secs // 3600, secs % 3600 // 60, secs % 60
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'
