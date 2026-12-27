"""When a video was filmed, from what the file says about itself (never from the day it was uploaded).

- creationdate (iPhone, com.apple.quicktime.creationdate): the start of the recording with the local time zone.
- mvhd creation time (nearly every phone and camera): UTC. Phones do not agree on whether it is the start or the end of the
  recording, so `stamp` is 'unknown' and both are considered.
- A copy that was edited or sent through a messaging app can carry the time it was saved, or none.
"""
from __future__ import annotations

import datetime as dt
import re
import struct
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

EPOCH = dt.datetime(1904, 1, 1, tzinfo=dt.timezone.utc)
FIRST = dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc)
MAX_MOOV = 64 * 1024 * 1024
MAX_BOXES = 10_000                                           # a real file has a handful at the top level
_APPLE = re.compile(rb'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})([+-]\d{2}):?(\d{2})')
_NAME_DAY = re.compile(r'(?<!\d)(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})(?!\d)')


def _moov(fh) -> bytes:
    """The movie header box of an MP4 or MOV, or b'' when the file has none (WebM, a damaged file)."""
    fh.seek(0, 2)
    total, at = fh.tell(), 0
    for _ in range(MAX_BOXES):
        if at + 8 > total:
            break
        fh.seek(at)
        size, kind = struct.unpack('>I4s', fh.read(8))
        if size == 1:
            wide = fh.read(8)
            size = struct.unpack('>Q', wide)[0] if len(wide) == 8 else 0
        elif size == 0:
            size = total - at
        if size < 8:
            break
        if kind in (b'moov', b'mvhd'):
            fh.seek(at)
            return fh.read(min(size, MAX_MOOV))
        at += size
    return b''


def facts(fh) -> dict:
    """-> {'recorded_utc' (ISO) | None, 'stamp': 'start' | 'unknown' | None, 'offset_min' | None, 'duration_s' | None}"""
    out = {'recorded_utc': None, 'stamp': None, 'offset_min': None, 'duration_s': None}
    try:
        box = _moov(fh)
    except (OSError, struct.error):
        box = b''
    finally:
        fh.seek(0)
    i, when = box.find(b'mvhd'), None
    if i >= 0:
        try:
            if box[i + 4] == 1:
                secs, _, scale, length = struct.unpack('>QQIQ', box[i + 8:i + 36])
            else:
                secs, _, scale, length = struct.unpack('>IIII', box[i + 8:i + 24])
            when = EPOCH + dt.timedelta(seconds=secs) if secs else None
            if scale and 0 < length / scale < 86400:
                out['duration_s'] = round(length / scale, 3)
        except (struct.error, IndexError, OverflowError):
            pass
    if when and _plausible(when):
        out.update(recorded_utc=when.isoformat(), stamp='unknown')
    m = _APPLE.search(box) if b'com.apple.quicktime.creationdate' in box else None
    if m:
        try:
            local = dt.datetime.strptime(f'{m[1].decode()}{m[2].decode()}{m[3].decode()}', '%Y-%m-%dT%H:%M:%S%z')
        except ValueError:
            local = None
        if local and _plausible(local):
            out.update(recorded_utc=local.astimezone(dt.timezone.utc).isoformat(), stamp='start',
                       offset_min=round(local.utcoffset().total_seconds() / 60))
    return out


def _plausible(when: dt.datetime) -> bool:
    return FIRST <= when <= dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)


def day_in_name(name: str) -> str | None:
    """The day phones write in a file name (VID_20261226_143000.mp4, 2026-12-26 squat.mov)."""
    for m in _NAME_DAY.finditer(name):
        try:
            d = dt.date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            continue
        if FIRST.date() <= d <= dt.date.today() + dt.timedelta(days=1):
            return d.isoformat()
    return None


def local_day(utc_iso: str, offset_min: int | None = None, tz: str | None = None) -> str:
    """The calendar day where the athlete was. offset_min wins (a device said it), then the named zone, then UTC."""
    t = dt.datetime.fromisoformat(utc_iso)
    if offset_min is not None:
        return (t + dt.timedelta(minutes=offset_min)).date().isoformat()
    try:
        return t.astimezone(ZoneInfo(tz or 'UTC')).date().isoformat()
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return t.astimezone(dt.timezone.utc).date().isoformat()


def filmed_day(name: str, f: dict, tz: str | None) -> tuple[str | None, str | None]:
    """(day, where it comes from): 'video' | 'name' | None."""
    if f['recorded_utc']:
        return local_day(f['recorded_utc'], f['offset_min'], tz), 'video'
    day = day_in_name(name)
    return day, 'name' if day else None
