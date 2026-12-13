"""Brain activity over the course of one EEG recording (owner 2026-12-13: "I want the brains to show brain activity
change over the course of the file duration").

For one P02 longitudinal comparison (one EEG test), the testing recording is cut into windows (30 s for sleep, the
standard scoring epoch; awake recordings into about 90 steps of 4-60 s). In each window and for each electrode the
relative power of the delta, theta, alpha and beta bands (% of 0.5-45 Hz power, Welch, the same definition as
Neuro-Buddy's player) is compared with the same electrode and band in the athlete's baseline recordings of the same
test: z = (window value - mean of all baseline windows) / SD of all baseline windows. For sleep, a window is compared
only with baseline windows of the same sleep stage (stages from the recordings' own reports: the scored hypnogram, or
the YASA estimate when the file had none). Short windows are noisier than whole-recording averages.

Nothing here is AI. The original files are read from the athlete's EEG shelves (matched by SHA-256 to the reports'
input manifests); the result is cached next to the comparison report.
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
from pathlib import Path

import numpy as np

from . import anatomy, imaging

VERSION = 1
BANDS = {'delta': (0.5, 4.0), 'theta': (4.0, 8.0), 'alpha': (8.0, 13.0), 'beta': (13.0, 30.0)}
TOTAL = (0.5, 45.0)
Z_OUTSIDE = 3.0                 # same threshold as the EEG comparison flags (api.EEG_Z)
SLEEP_WIN_S = 30.0
MIN_STAGE_WINDOWS = 5           # fewer baseline windows of a stage than this: no comparison for that stage
STAGES = ('W', 'N1', 'N2', 'N3', 'REM')
NOTE = ('Each step compares a short window of the testing recording with all windows of the same test in the '
        'baselines (for sleep: windows of the same sleep stage). Short windows are noisier than whole-recording '
        'averages, so expect some flicker. Electrodes are drawn on the lobe under them, not where the signal comes from.')

_LOCK = threading.Lock()
_RUNNING: dict[str, dict] = {}


class TimelineError(Exception):
    pass


def window_seconds(task: str, duration_s: float) -> float:
    if task == 'sleep':
        return SLEEP_WIN_S
    return float(min(60, max(4, round(duration_s / 90))))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _signal(report: dict) -> dict:
    sig = [m for m in report.get('input_manifest') or [] if m.get('role') == 'signal']
    if len(sig) != 1:
        raise TimelineError('The report does not name exactly one EEG signal file.')
    return sig[0]


def find_file(entry: dict, candidates: list[Path]) -> Path:
    """The athlete's stored file with this name and SHA-256 (never a look-alike)."""
    for p in candidates:
        if p.name == entry['name'] and p.is_file() and (not entry.get('bytes') or p.stat().st_size == entry['bytes']):
            if not entry.get('sha256') or _sha256(p) == entry['sha256']:
                return p
    raise TimelineError(f'The original file {entry["name"]} is no longer in the athlete\'s EEG shelves.')


def _find_key(tree, key):
    if isinstance(tree, dict):
        if key in tree:
            return tree[key]
        for v in tree.values():
            found = _find_key(v, key)
            if found is not None:
                return found
    return None


def stage_intervals(report: dict) -> list[tuple[float, float, str]]:
    raw = _find_key(report.get('specialized_metrics') or {}, 'stage_intervals') or []
    out = []
    for iv in raw:
        try:
            a, b, s = float(iv['start_s']), float(iv['end_s']), str(iv['stage']).upper()
        except (KeyError, TypeError, ValueError):
            continue
        s = {'R': 'REM', 'WAKE': 'W', 'S1': 'N1', 'S2': 'N2', 'S3': 'N3', 'S4': 'N3'}.get(s, s)
        if s in STAGES and b > a:
            out.append((a, b, s))
    return out


def stage_of(intervals, start: float, end: float) -> str | None:
    """The stage covering most of [start, end), or None when unscored."""
    best, cover = None, 0.0
    for a, b, s in intervals:
        c = min(b, end) - max(a, start)
        if c > cover:
            best, cover = s, c
    return best if cover >= (end - start) / 2 else None


def band_windows(path: Path, win_s: float) -> tuple[list[str], list[float], np.ndarray, float]:
    """Relative band power per window: (channel keys, window starts, array [windows, channels, bands], duration)."""
    import mne
    from scipy import signal
    raw = mne.io.read_raw(str(path), preload=False, verbose='ERROR')
    try:
        names = [ch for ch, kind in zip(raw.ch_names, raw.get_channel_types()) if kind == 'eeg']
        keep, keys = [], []
        for ch in names:
            k = imaging.channel_key(ch)
            if anatomy.electrode_parts(k) and k not in keys:
                keep.append(ch); keys.append(k)
        if not keep:
            raise TimelineError('No EEG channel on a standard 10-20 position, so nothing can be drawn on the brain.')
        sf = float(raw.info['sfreq'])
        n = int(round(win_s * sf))
        dur = raw.n_times / sf
        starts, rows = [], []
        for a in range(0, raw.n_times - n + 1, n):
            data = raw.get_data(picks=keep, start=a, stop=a + n)
            f, psd = signal.welch(data, fs=sf, axis=1, nperseg=min(n, int(4 * sf)))
            step = f[1] - f[0]
            total = psd[:, (f >= TOTAL[0]) & (f <= min(TOTAL[1], sf / 2))].sum(axis=1) * step
            vals = [psd[:, (f >= lo) & (f < hi)].sum(axis=1) * step / np.maximum(total, 1e-30) * 100 for lo, hi in BANDS.values()]
            rows.append(np.stack(vals, axis=1))
            starts.append(a / sf)
        if not rows:
            raise TimelineError('The recording is shorter than one window.')
        return keys, starts, np.stack(rows), dur
    finally:
        raw.close()


def _round(v, nd=2):
    return None if v is None or not math.isfinite(v) else round(float(v), nd)


def compute(task: str, test_report: dict, base_reports: list[dict], candidates: list[Path]) -> dict:
    task = task if task in anatomy.TESTS else 'unspecified'
    if len(base_reports) < 2:
        raise TimelineError('At least two baseline recordings are needed to compare each moment with.')
    tpath = find_file(_signal(test_report), candidates)
    import mne
    probe = mne.io.read_raw(str(tpath), preload=False, verbose='ERROR')
    duration = probe.n_times / float(probe.info['sfreq']); probe.close()
    win = window_seconds(task, duration)
    keys, starts, tv, duration = band_windows(tpath, win)
    sleep = task == 'sleep'
    t_iv = stage_intervals(test_report) if sleep else []
    t_stage = [stage_of(t_iv, s, s + win) for s in starts] if t_iv else [None] * len(starts)
    # baseline windows, per channel key, pooled over the baseline recordings (and per stage for sleep)
    pools: dict[str | None, list[np.ndarray]] = {}
    for rep in base_reports:
        bkeys, bstarts, bv, _ = band_windows(find_file(_signal(rep), candidates), win)
        idx = [bkeys.index(k) if k in bkeys else -1 for k in keys]
        aligned = np.full((len(bstarts), len(keys), len(BANDS)), np.nan)
        for j, i in enumerate(idx):
            if i >= 0:
                aligned[:, j, :] = bv[:, i, :]
        b_iv = stage_intervals(rep) if sleep else []
        for w, s in enumerate(bstarts):
            st = stage_of(b_iv, s, s + win) if b_iv else None
            pools.setdefault(None, []).append(aligned[w])
            if st:
                pools.setdefault(st, []).append(aligned[w])
    ref = {}
    for st, rows in pools.items():
        arr = np.stack(rows)
        if st is not None and len(arr) < MIN_STAGE_WINDOWS:
            continue
        with np.errstate(invalid='ignore'):
            ref[st] = (np.nanmean(arr, axis=0), np.nanstd(arr, axis=0, ddof=1), len(arr))
    staged = sleep and any(t_stage) and any(k is not None for k in ref)
    z = np.full(tv.shape, np.nan)
    for w in range(len(starts)):
        key = t_stage[w] if staged else None
        if (staged and key is None) or key not in ref:     # unscored window in a staged night: nothing to compare
            continue
        mean, sd, _ = ref[key]
        with np.errstate(invalid='ignore', divide='ignore'):
            z[w] = np.where(sd > 1e-9, (tv[w] - mean) / sd, np.nan)
    bands = list(BANDS)
    return {
        'version': VERSION, 'task': task, 'window_s': win, 'duration_s': round(duration, 1),
        'starts': [round(s, 1) for s in starts], 'stages': t_stage if staged else None,
        'stage_source': 'the recordings\' own sleep stages (scored, or estimated by YASA when unscored)' if staged else None,
        'channels': [{'name': k, 'parts': anatomy.electrode_parts(k)} for k in keys],
        'bands': bands, 'z_outside': Z_OUTSIDE,
        'z': {b: [[_round(v) for v in z[w, :, i]] for w in range(len(starts))] for i, b in enumerate(bands)},
        'value': {b: [[_round(v) for v in tv[w, :, i]] for w in range(len(starts))] for i, b in enumerate(bands)},
        'baseline_windows': {('all' if k is None else k): v[2] for k, v in ref.items()},
        'baseline_recordings': len(base_reports),
        'note': NOTE + ('' if staged or not sleep else ' No sleep stages were found, so each window is compared with the whole baseline nights.'),
        'synthetic': 'SYNTHETIC' in tpath.name.upper(),
    }


def cache_path(job_dir: Path) -> Path:
    return job_dir / f'brain_timeline.v{VERSION}.json'


def get(report_id: str, job_dir: Path, task: str, test_report: dict, base_reports: list[dict],
        candidates: list[Path], start: bool = True) -> dict:
    """Cached result, or start it in the background and say it is being worked out."""
    cp = cache_path(job_dir)
    if cp.is_file():
        return {'status': 'ready', **json.loads(cp.read_text(encoding='utf-8'))}
    with _LOCK:
        st = _RUNNING.get(report_id)
        if st and st.get('error'):
            return {'status': 'unavailable', 'reason': st['error']}
        if st or not start:
            return {'status': 'computing' if st else 'not_started'}
        _RUNNING[report_id] = {}

    def run():
        try:
            out = compute(task, test_report, base_reports, candidates)
            tmp = cp.with_suffix('.tmp')
            tmp.write_text(json.dumps(out, allow_nan=False), encoding='utf-8')
            tmp.replace(cp)
            with _LOCK:
                _RUNNING.pop(report_id, None)
        except Exception as exc:   # shown to the coach; the whole-recording brain still works
            msg = str(exc) if isinstance(exc, TimelineError) else f'{type(exc).__name__}: {exc}'
            with _LOCK:
                _RUNNING[report_id] = {'error': msg[:400]}
    threading.Thread(target=run, name=f'brain-timeline-{report_id[:12]}', daemon=True).start()
    return {'status': 'computing'}
