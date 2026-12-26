"""One clock for a watch file and a video, and what can be calculated from them. Plain functions, no storage.

The session's clock is the watch's: milliseconds after the session's start in UTC. A video has its own clock (seconds
from its first frame). A sync says how one follows from the other:

    session_ms = a_ms + b * video_ms

- One event seen in both (a lap press in front of the camera) gives a_ms; b stays 1.
- Two or more events give b as well (weighted least squares). b is used only when it differs from 1 by more than twice its
  own uncertainty; otherwise the events cannot show a drift and b stays 1.
- |b - 1| over 1 % is not a clock drift. It is a slow-motion file or a wrong event, so the sync is refused.
- A time from the video file's own header is never trusted: some cameras write the end of the recording, or local time as
  UTC. It gives a first guess with an unknown uncertainty.

Uncertainty grows with the distance from the events. Streams keep their own sampling: a moment is answered with the
nearest recorded sample, or with "no sample" when the nearest one is further than 0.75 of that stream's step. Nothing is
interpolated.
"""
from __future__ import annotations

import datetime as dt
import math
import struct

SYNC_VERSION = 'atlas-sync/1.0.0'
CALC_VERSION = 'atlas-movement/1.0.0'
ALIGNED_MS = 1000.0          # a sync counts as aligned while its uncertainty over the whole clip stays within this
STAMP_MS = 500.0             # half of the whole second most watches write; no event can be known better from such a file
DRIFT_PPM = 100.0            # allowed for when no drift could be measured; two quartz clocks normally differ by less
MAX_DRIFT = 0.01
NEAR = 0.75
GRADE_BIN_M, GRADE_MIN_SAMPLES, GRADE_LIMIT = 100.0, 5, 2.0
# Pilot limits, proposed on 2026-12-26 before any pilot result existed. The team confirms them.
CRITERIA = {'sync_uncertainty_ms': ALIGNED_MS, 'cadence_difference_spm': 3.0, 'cadence_overlap_s': 10.0, 'pose_found_pct': 90.0}


class SyncError(ValueError):
    pass


# ---------------------------------------------------------------- sync
def fit_sync(events: list[dict], duration_s: float) -> dict:
    """events: [{video_s, session_ms, u_ms}] -> {a_ms, b, u_ms, status, drift_ppm, residuals_ms, notes}"""
    ev = [(float(e['video_s']) * 1000, float(e['session_ms']), float(e['u_ms'])) for e in events]
    if not ev:
        raise SyncError('A sync needs at least one event.')
    if any(u <= 0 or not math.isfinite(v + s + u) for v, s, u in ev):
        raise SyncError('Every event needs a time in the video, a time in the session and an uncertainty above zero.')
    if any(not 0 <= v <= duration_s * 1000 + 1 for v, _, _ in ev):
        raise SyncError('An event lies outside the video.')
    w = [1 / u ** 2 for *_, u in ev]
    vm = sum(x * v for x, (v, _, _) in zip(w, ev)) / sum(w)
    sm = sum(x * s for x, (_, s, _) in zip(w, ev)) / sum(w)
    sxx = sum(x * (v - vm) ** 2 for x, (v, _, _) in zip(w, ev))
    b, ppm, u_ppm, notes, status = 1.0, None, None, [], None
    if len(ev) > 1:
        if sxx <= 0:
            raise SyncError('Two events need two different moments of the video.')
        slope, u_b = sum(x * (v - vm) * (s - sm) for x, (v, s, _) in zip(w, ev)) / sxx, 1 / math.sqrt(sxx)
        ppm, u_ppm = (slope - 1) * 1e6, u_b * 1e6
        if abs(slope - 1) > 2 * u_b:
            b = slope
            if abs(slope - 1) > MAX_DRIFT:
                status = 'refused'
                notes.append(f'The session runs {slope:.3f} times as fast as the video. That is not a clock drift: the file is slow motion, or an event is wrong.')
            else:
                notes.append(f'Clock drift of {ppm:.0f} ppm found and corrected.')
        else:
            notes.append(f'No drift can be shown from these events (measured {ppm:.0f} ppm, uncertainty {u_ppm:.0f} ppm), so none is applied.')
    a = sm - b * vm
    res = [s - (a + b * v) for v, s, _ in ev]
    u0 = min(u for *_, u in ev)
    off = [abs(r) > 3 * u for r, (*_, u) in zip(res, ev)]
    if any(off):
        u0 = max(u0, max(abs(r) for r in res))
        notes.append('The events do not agree with each other. Check them.')
    out = {'a_ms': a, 'b': b, 'centre_ms': vm, 'u_event_ms': u0, 'drift_ppm': ppm, 'drift_u_ppm': u_ppm, 'drift_used': b != 1.0,
           'residuals_ms': [round(r, 1) for r in res], 'notes': notes, 'version': SYNC_VERSION}
    worst = max(uncertainty_ms(out, 0), uncertainty_ms(out, duration_s * 1000))
    out['u_ms'] = round(worst, 1)
    out['status'] = status or ('uncertain' if any(off) or worst > ALIGNED_MS else 'aligned')
    return out


def guess_sync(start_ms: float, why: str) -> dict:
    """From the time in the video file's header: a place to start looking, never an alignment."""
    return {'a_ms': start_ms, 'b': 1.0, 'centre_ms': 0.0, 'u_event_ms': None, 'drift_ppm': None, 'drift_u_ppm': None, 'drift_used': False,
            'residuals_ms': [], 'notes': [why], 'version': SYNC_VERSION, 'u_ms': None, 'status': 'uncertain'}


def uncertainty_ms(sync: dict, video_ms: float) -> float | None:
    if sync['u_event_ms'] is None:
        return None
    rate = sync['drift_u_ppm'] if sync['drift_used'] else min(DRIFT_PPM, sync['drift_u_ppm'] or DRIFT_PPM)
    return math.hypot(sync['u_event_ms'], abs(video_ms - sync['centre_ms']) * rate / 1e6)


def to_session(sync: dict, video_ms: float) -> float:
    return sync['a_ms'] + sync['b'] * video_ms


def to_video(sync: dict, session_ms: float) -> float:
    return (session_ms - sync['a_ms']) / sync['b']


# ---------------------------------------------------------------- reading a moment
def step_of(t_ms: list[float], hz: float | None = None) -> float | None:
    if hz:
        return 1000 / hz
    steps = sorted(b - a for a, b in zip(t_ms, t_ms[1:]) if b > a)
    return steps[len(steps) // 2] if steps else None


def nearest(t_ms: list[float], at_ms: float, step_ms: float | None) -> int | None:
    """Index of the recorded sample that answers this moment, or None: no sample is made up."""
    import bisect
    if not t_ms:
        return None
    i = bisect.bisect_left(t_ms, at_ms)
    i = min((j for j in (i - 1, i) if 0 <= j < len(t_ms)), key=lambda j: abs(t_ms[j] - at_ms))
    return i if abs(t_ms[i] - at_ms) <= NEAR * (step_ms or 1000) else None


def envelope(t_ms, values, bins: int) -> dict:
    """Lowest and highest recorded value per stretch of time, for drawing a signal with very many samples."""
    width, out = (t_ms[-1] - t_ms[0]) / bins or 1, {}
    for t, v in zip(t_ms, values):
        k = min(bins - 1, int((t - t_ms[0]) / width))
        lo, hi = out.get(k, (v, v))
        out[k] = (min(lo, v), max(hi, v))
    ks = sorted(out)
    return {'t_ms': [round(t_ms[0] + (k + 0.5) * width) for k in ks], 'low': [out[k][0] for k in ks], 'high': [out[k][1] for k in ks]}


# ---------------------------------------------------------------- distance, speed, slope
def haversine_m(a, b) -> float:
    la1, lo1, la2, lo2 = (math.radians(x) for x in (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def from_positions(t_ms, lat, lon) -> dict:
    """Distance and speed between recorded positions, for a file that has neither. No speed is given across a gap."""
    step, dist, d, v = step_of(t_ms) or 1000, 0.0, [0.0], []
    for i in range(1, len(t_ms)):
        gone, took = haversine_m((lat[i - 1], lon[i - 1]), (lat[i], lon[i])), t_ms[i] - t_ms[i - 1]
        dist += gone
        d.append(dist)
        if 0 < took <= 1.5 * step:
            v.append((t_ms[i], gone / took * 1000))
    return {'distance': (list(t_ms), d), 'speed': ([t for t, _ in v], [x for _, x in v])}


def grade_segments(dist: tuple, alt: tuple, others: dict | None = None) -> dict:
    """Uphill, flat and downhill parts. The slope of each 100 m is the least-squares line through the recorded heights;
    neighbours of the same kind become one part. A piece with a gap or with fewer than 5 samples is left out and counted."""
    heights = dict(zip(*alt))
    rows = [(t, d, heights[t]) for t, d in zip(*dist) if t in heights]
    out = {'segments': [], 'left_out_m': 0.0, 'method': f'least-squares slope per {GRADE_BIN_M:g} m, limit {GRADE_LIMIT:g} %', 'version': CALC_VERSION}
    if len(rows) < GRADE_MIN_SAMPLES or rows[-1][1] - rows[0][1] < GRADE_BIN_M:
        return out
    step, bins = step_of([r[0] for r in rows]) or 1000, {}
    for r in rows:
        bins.setdefault(int((r[1] - rows[0][1]) // GRADE_BIN_M), []).append(r)
    keys, parts = sorted(bins), []
    for k in keys:
        p = bins[k]
        nxt = bins[k + 1][0] if k + 1 in bins else p[-1]                # a piece ends where the next one begins
        whole = [*p, nxt] if nxt is not p[-1] else p
        length = whole[-1][1] - whole[0][1]
        if len(p) < GRADE_MIN_SAMPLES or length < 0.6 * GRADE_BIN_M or any(b[0] - a[0] > 1.5 * step for a, b in zip(whole, whole[1:])):
            out['left_out_m'] += max(0.0, length)
            continue
        n, mx, my = len(p), sum(r[1] for r in p) / len(p), sum(r[2] for r in p) / len(p)
        sxx = sum((r[1] - mx) ** 2 for r in p)
        g = 100 * sum((r[1] - mx) * (r[2] - my) for r in p) / sxx if sxx else 0.0
        kind = 'uphill' if g > GRADE_LIMIT else 'downhill' if g < -GRADE_LIMIT else 'flat'
        if parts and parts[-1]['kind'] == kind and parts[-1]['_k'] == k - 1:
            q = parts[-1]
            q.update(end_ms=whole[-1][0], distance_m=q['distance_m'] + length, _g=q['_g'] + g * length, _k=k)
        else:
            parts.append({'kind': kind, 'start_ms': whole[0][0], 'end_ms': whole[-1][0], 'distance_m': length, '_g': g * length, '_k': k})
    for q in parts:
        q['grade_pct'] = round(q.pop('_g') / q['distance_m'], 2)
        q.pop('_k')
        secs = (q['end_ms'] - q['start_ms']) / 1000
        q['pace_s_per_km'] = round(secs / q['distance_m'] * 1000, 1) if q['distance_m'] and secs else None
        q['distance_m'] = round(q['distance_m'], 1)
        for name, (t, v) in (others or {}).items():
            got = [y for x, y in zip(t, v) if q['start_ms'] <= x < q['end_ms']]
            q[f'mean_{name}'] = round(sum(got) / len(got), 1) if got else None
    out['segments'], out['left_out_m'] = parts, round(out['left_out_m'], 1)
    return out


# ---------------------------------------------------------------- cadence: watch against video
def step_factor(original_name: str | None, sport: str | None) -> int | None:
    """FIT and TCX write running cadence for one leg (strides per minute), so steps are twice that. A GPX file or a table
    does not say which of the two it holds, so no comparison is made from them."""
    name = (original_name or '').lower().removesuffix('.gz')
    return 2 if name.endswith(('.fit', '.tcx')) and is_on_foot(sport) else None


def is_on_foot(sport) -> bool:
    return any(w in str(sport or '').lower() for w in ('run', 'walk', 'hik'))


def compare_cadence(watch: tuple, factor: int | None, video_spm: float | None, start_ms: float, end_ms: float, sync_status: str) -> dict:
    out = {'video_spm': round(video_spm, 1) if video_spm else None, 'watch_spm': None, 'difference_spm': None, 'overlap_s': None,
           'limit_spm': CRITERIA['cadence_difference_spm'], 'result': 'not_comparable', 'why': None, 'version': CALC_VERSION}
    t, v = watch
    got = [y * (factor or 0) for x, y in zip(t, v) if start_ms <= x <= end_ms and y > 0]
    step = step_of(t) or 1000
    span = len(got) * step / 1000
    if video_spm is None:
        out['why'] = 'The video gave no cadence.'
    elif not t:
        out['why'] = 'The watch recorded no cadence.'
    elif factor is None:
        out['why'] = 'The file does not say whether its cadence counts steps or strides.'
    elif sync_status != 'aligned':
        out['why'] = 'The video is not aligned well enough with the watch.'
    elif span < CRITERIA['cadence_overlap_s']:
        out.update(overlap_s=round(span, 1), why=f'Only {span:.0f} s of watch cadence fall inside the analysed video; {CRITERIA["cadence_overlap_s"]:g} s are needed.')
    else:
        mean = sum(got) / len(got)
        diff = video_spm - mean
        out.update(watch_spm=round(mean, 1), difference_spm=round(diff, 1), overlap_s=round(span, 1),
                   result='within_limit' if abs(diff) <= CRITERIA['cadence_difference_spm'] else 'outside_limit')
    return out


# ---------------------------------------------------------------- the time a video file states about itself
MP4_EPOCH = dt.datetime(1904, 1, 1, tzinfo=dt.timezone.utc)


def header_time(fh) -> dt.datetime | None:
    """creation_time of the movie header (moov/mvhd) of an MP4 or MOV file, read as UTC as the format asks."""
    def boxes(end):
        while fh.tell() + 8 <= end:
            at = fh.tell()
            size, kind = struct.unpack('>I4s', fh.read(8))
            if size == 1:
                size = struct.unpack('>Q', fh.read(8))[0]
            stop = end if size == 0 else at + size
            if stop <= at or stop > end:
                return
            yield kind, stop
            fh.seek(stop)
    fh.seek(0, 2)
    total = fh.tell()
    fh.seek(0)
    try:
        for kind, stop in boxes(total):
            if kind == b'moov':
                for k2, _ in boxes(stop):
                    if k2 == b'mvhd':
                        version = fh.read(4)[0]
                        secs = struct.unpack('>Q', fh.read(8))[0] if version == 1 else struct.unpack('>I', fh.read(4))[0]
                        when = MP4_EPOCH + dt.timedelta(seconds=secs) if secs else None
                        return when if when and when.year >= 2000 else None
    except (struct.error, OverflowError, IndexError):
        pass
    return None
