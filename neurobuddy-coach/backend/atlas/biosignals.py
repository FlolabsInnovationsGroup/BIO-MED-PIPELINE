"""Shared reader and helpers for raw biosignal waveforms (owner 2026-12-14): surface EMG (P03), skin conductance / EDA
(P06), pulse waveform / PPG (P01) and respiration belt (P01).

The idea of covering these four signals came from reviewing the Biomedical Buddy prototype
(github.com/aysenurerdemtr/biomedical-buddy). That repository has no licence file, so none of its code is used here:
the processing below is written for the Atlas on NeuroKit2 (MIT) and SciPy (BSD), with methods cited in each module.

File forms accepted (all CSV / TXT):
  1. A table with a header row. Metadata lines ``# key: value`` anywhere above or inside it (``fs_hz`` is the sampling
     rate in Hz; ``test_date``, ``protocol``, ``synthetic`` and module-specific keys are optional). A ``time_s`` column
     may replace ``fs_hz`` when its spacing is regular.
  2. The Empatica E4 single-signal export (EDA.csv, BVP.csv; Empatica E4 wristband): line 1 = start time (Unix seconds, UTC),
     line 2 = sampling rate (Hz), then one sample per line. Only for EDA and PPG, where the unit is known.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
import re

import numpy as np

from .adapter_base import AdapterInputError, check_meta_date

META_RE = re.compile(r'^#\s*([A-Za-z_]\w{0,40})\s*:\s*(.{0,200})$')
MAX_SAMPLES = 4_000_000          # about 66 min at 1 kHz: larger files are refused rather than slowly parsed


def _num(s: str) -> float | None:
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def read_table(text: str, columns: dict[str, tuple[str, float]], *, what: str, e4: str | None = None,
               min_fs: float, max_fs: float) -> dict:
    """Read a biosignal CSV.

    ``columns`` maps an accepted header name to (channel name, factor to the channel's unit), for example
    ``{'emg_left_uv': ('left', 0.001)}``. ``e4`` is the channel name an Empatica single-signal file fills (or None).
    Returns {'meta', 'fs', 'channels': {name: ndarray}, 'form', 'start'}; raises AdapterInputError with a coach-readable
    message otherwise."""
    lines = [ln.strip() for ln in text.splitlines()]
    meta: dict[str, str] = {}
    body: list[str] = []
    for s in lines:
        if not s:
            continue
        if s.startswith('#'):
            m = META_RE.match(s)
            if m:
                meta[m.group(1).lower()] = m.group(2).strip()
            continue
        body.append(s)
    check_meta_date(meta)
    if not body:
        raise AdapterInputError(f'The {what} file has no samples.')
    # Empatica E4: "<unix start>", "<fs>", then values (comma-separated copies of one value are allowed).
    first = [_num(x) for x in body[0].split(',')]
    if e4 and len(body) > 2 and first and first[0] is not None and first[0] > 1e9 and _num(body[1].split(',')[0]):
        fs = _num(body[1].split(',')[0])
        if not min_fs <= fs <= max_fs:
            raise AdapterInputError(f'{what}: sampling rate {fs:g} Hz is outside {min_fs:g}-{max_fs:g} Hz.')
        if len(body) - 2 > MAX_SAMPLES:
            raise AdapterInputError(f'{what}: the recording is too long (more than {MAX_SAMPLES:,} samples).')
        vals = []
        for n, ln in enumerate(body[2:], start=3):
            v = _num(ln.split(',')[0])
            if v is None:
                raise AdapterInputError(f'{what}: line {n} is not a number.')
            vals.append(v)
        start = dt.datetime.fromtimestamp(first[0], tz=dt.timezone.utc)
        meta.setdefault('test_date', start.date().isoformat())
        return {'meta': meta, 'fs': fs, 'channels': {e4: np.asarray(vals, float)}, 'form': 'Empatica single-signal export',
                'start': start.isoformat()}
    rows = list(csv.reader(io.StringIO('\n'.join(body))))
    header = [h.strip().lower() for h in rows[0]]
    found = {h: columns[h] for h in header if h in columns}
    if not found:
        raise AdapterInputError(f'{what}: no signal column found. Accepted columns: {", ".join(columns)}.')
    if len(rows) - 1 > MAX_SAMPLES:
        raise AdapterInputError(f'{what}: the recording is too long (more than {MAX_SAMPLES:,} samples).')
    data: dict[str, list[float]] = {ch: [] for ch, _ in found.values()}
    times: list[float] = []
    ti = header.index('time_s') if 'time_s' in header else None
    for n, r in enumerate(rows[1:], start=2):
        for h, (ch, factor) in found.items():
            v = _num(r[header.index(h)]) if header.index(h) < len(r) else None
            if v is None:
                raise AdapterInputError(f'{what}: row {n}, column {h} is not a number.')
            data[ch].append(v * factor)
        if ti is not None:
            t = _num(r[ti]) if ti < len(r) else None
            if t is None:
                raise AdapterInputError(f'{what}: row {n}, time_s is not a number.')
            times.append(t)
    fs = _num(meta.get('fs_hz', ''))
    if fs is None and len(times) > 2:
        d = np.diff(np.asarray(times))
        if np.any(d <= 0):
            raise AdapterInputError(f'{what}: time_s must increase strictly.')
        med = float(np.median(d))
        if np.max(np.abs(d - med)) > 0.1 * med:
            raise AdapterInputError(f'{what}: time_s is not evenly spaced; add a "# fs_hz:" line or resample the export.')
        fs = 1.0 / med
    if fs is None:
        raise AdapterInputError(f'{what}: add a "# fs_hz: <sampling rate>" line (or a time_s column).')
    if not min_fs <= fs <= max_fs:
        raise AdapterInputError(f'{what}: sampling rate {fs:g} Hz is outside {min_fs:g}-{max_fs:g} Hz.')
    return {'meta': meta, 'fs': float(fs), 'channels': {ch: np.asarray(v, float) for ch, v in data.items()},
            'form': 'CSV table', 'start': None}


def is_synthetic(meta: dict) -> bool:
    return str(meta.get('synthetic', '')).lower() == 'true'


def welch_freqs(x: np.ndarray, fs: float, seg_s: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    from scipy.signal import welch
    nper = int(min(len(x), max(64, round(seg_s * fs))))
    return welch(x, fs=fs, nperseg=nper, noverlap=nper // 2, detrend='constant')


def median_mean_frequency(f: np.ndarray, p: np.ndarray, lo: float, hi: float) -> tuple[float | None, float | None]:
    """Median frequency (splits the power in [lo, hi] into equal halves) and mean (centroid) frequency."""
    m = (f >= lo) & (f <= hi)
    f, p = f[m], p[m]
    total = float(np.sum(p))
    if total <= 0 or len(f) < 2:
        return None, None
    c = np.cumsum(p)
    mdf = float(np.interp(total / 2.0, c, f))
    mnf = float(np.sum(f * p) / total)
    return mdf, mnf


def linear_slope(t: np.ndarray, y: np.ndarray) -> float | None:
    ok = np.isfinite(y)
    if ok.sum() < 3 or np.ptp(t[ok]) <= 0:
        return None
    return float(np.polyfit(t[ok], y[ok], 1)[0])


def symmetry_index(left: float | None, right: float | None) -> float | None:
    """Robinson et al. (1987) symmetry index: |L - R| / mean(L, R) x 100. 0 % = the same on both sides."""
    if left is None or right is None or left + right == 0:
        return None
    return abs(left - right) / ((left + right) / 2.0) * 100.0


def interval_artifacts(iv_ms: np.ndarray, lo: float, hi: float, max_change: float = 0.2) -> np.ndarray:
    """Boolean mask of intervals to keep: inside [lo, hi] ms and within ``max_change`` (20 %) of the median of the
    previous 5 kept intervals (the same rule family as the Atlas HRV module)."""
    keep = np.zeros(len(iv_ms), bool)
    recent: list[float] = []
    for i, v in enumerate(iv_ms):
        if not lo <= v <= hi:
            continue
        ref = float(np.median(recent[-5:])) if recent else None
        recent.append(float(v))
        if ref is not None and abs(v - ref) > max_change * ref:
            continue
        keep[i] = True
    return keep


def downsample_points(t: np.ndarray, y: np.ndarray, n: int = 1200) -> list[tuple[float, float]]:
    """Min/max buckets so peaks stay visible in report charts."""
    if len(y) <= n:
        return [(float(a), float(b)) for a, b in zip(t, y)]
    step = int(math.ceil(len(y) / (n / 2)))
    out = []
    for s in range(0, len(y), step):
        seg = y[s:s + step]
        i, j = s + int(np.argmin(seg)), s + int(np.argmax(seg))
        for k in sorted((i, j)):
            out.append((float(t[k]), float(y[k])))
    return out
