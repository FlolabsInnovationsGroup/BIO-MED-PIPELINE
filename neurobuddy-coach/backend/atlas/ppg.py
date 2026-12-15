"""P01 Physiological / Pulse waveform (PPG) from a wrist, finger or ring optical sensor (owner 2026-12-14).

Input: CSV with ``# fs_hz: <rate>`` (20-1000 Hz) and a ``ppg`` (or ``bvp``) column in any unit, or an Empatica E4 ``BVP.csv`` export. Optional ``# test_date:``, ``# site:``, ``# protocol:``, ``# synthetic:``. At least
60 s at rest; 5 minutes is recommended.

Methods:
- NeuroKit2 ppg_process: band-pass cleaning (Elgendi et al. 2013) and systolic peak detection (Elgendi method).
- Pulse-to-pulse (PP) intervals between peaks. Intervals outside 300-2000 ms, or more than 20 % away from the median of
  the previous 5 kept intervals, are excluded as artifacts; the count is reported. More than 20 % excluded marks the
  session limited.
- Pulse rate = 60000 / mean kept PP interval (beats per minute).
- PRV RMSSD = root mean square of the differences between successive kept PP intervals (ms); PRV SDNN = sample SD of the
  kept PP intervals (ms). Both are modelled on the log scale, like HRV, because they are skewed.
- Signal quality (shown, not flagged) = mean NeuroKit2 template-match quality (0-1) of the beats, as a percentage.
Pulse rate variability (PRV) from PPG is close to, but not the same as, heart rate variability from an ECG or chest
strap: it is less accurate during movement and at low perfusion (Schafer and Vagedes 2013). So PRV is kept apart from
the P01 HRV part and is only compared with the athlete's own PPG recordings of the same site and condition.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import biosignals, render
from .adapter_base import Adapter, AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .render import esc, num

ENGINE_VERSION = 'atlas-ppg/1.0.0'
COLUMNS = {'ppg': ('ppg', 1.0), 'bvp': ('ppg', 1.0), 'ppg_au': ('ppg', 1.0), 'pleth': ('ppg', 1.0)}
MIN_S, GOOD_S, PP_RANGE = 60.0, 120.0, (300.0, 2000.0)
METRICS = [
    MetricConfig('ppg.pulse_rate_bpm', 'Pulse rate', 'bpm'),
    MetricConfig('ppg.prv_rmssd_ms', 'Pulse rate variability, RMSSD', 'ms', transform='log'),
    MetricConfig('ppg.prv_sdnn_ms', 'Pulse rate variability, SDNN', 'ms', transform='log'),
    MetricConfig('ppg.quality_pct', 'Signal quality (shown, not flagged)', '%', descriptive=True, pct_meaningful=False),
]
KIND_BY_METRIC.update({m.metric_id: 'measured-derived' for m in METRICS})


def interval_metrics(iv_ms: np.ndarray) -> dict:
    """Pure function on PP intervals (known-answer tested): rate, RMSSD and SDNN with the artifact rule above."""
    keep = biosignals.interval_artifacts(iv_ms, *PP_RANGE)
    kept = iv_ms[keep]
    pairs = keep[1:] & keep[:-1]
    diffs = np.diff(iv_ms)[pairs]
    return {'keep': keep, 'n': int(len(iv_ms)), 'n_kept': int(keep.sum()),
            'rate': 60000.0 / float(np.mean(kept)) if len(kept) else None,
            'rmssd': float(np.sqrt(np.mean(diffs ** 2))) if len(diffs) >= 2 else None,
            'sdnn': float(np.std(kept, ddof=1)) if len(kept) >= 3 else None}


def features(x: np.ndarray, fs: float) -> dict:
    import warnings
    import neurokit2 as nk
    n = len(x)
    if n < MIN_S * fs:
        raise AdapterInputError(f'PPG recording shorter than {MIN_S:g} s.')
    if np.std(x) <= 0:
        raise AdapterInputError('PPG: the signal is flat; the sensor was probably not on the skin.')
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        sig, info = nk.ppg_process(x, sampling_rate=int(round(fs)))
    peaks = np.asarray(info['PPG_Peaks'], int)
    if len(peaks) < 10:
        raise AdapterInputError('PPG: fewer than 10 pulses were found; check the file and the sampling rate.')
    iv = np.diff(peaks) * 1000.0 / fs
    m = interval_metrics(iv)
    q = np.asarray(sig.get('PPG_Quality', np.full(n, np.nan)), float)
    qual = float(np.nanmean(q[peaks])) * 100 if np.isfinite(q[peaks]).any() else None
    notes, quality = [], 'valid'
    excluded = m['n'] - m['n_kept']
    if excluded:
        notes.append(f'{excluded} of {m["n"]} pulse intervals excluded as artifacts (outside 300-2000 ms or more than 20 % '
                     'from the recent median).')
    if m['n'] and excluded / m['n'] > 0.2:
        notes.append('More than 20 % of pulse intervals were excluded: the session is limited (movement or a loose sensor).')
        quality = 'limited'
    if n < GOOD_S * fs:
        notes.append('Recording shorter than 2 minutes: RMSSD and SDNN rest on few pulses.')
        quality = 'limited'
    t = np.arange(n) / fs
    beat_t = peaks[1:] / fs
    clean = np.asarray(sig['PPG_Clean'], float)
    win = t <= min(t[-1], 20.0)
    return {'values': {'ppg.pulse_rate_bpm': m['rate'], 'ppg.prv_rmssd_ms': m['rmssd'], 'ppg.prv_sdnn_ms': m['sdnn'],
                       'ppg.quality_pct': qual},
            'quality': quality, 'notes': notes, 'n_peaks': int(len(peaks)), 'excluded': excluded,
            'wave_points': [(float(a), float(b)) for a, b in zip(t[win], clean[win])],
            'peak_marks': [(float(p / fs), float(clean[p])) for p in peaks if p / fs <= 20.0],
            'tachogram': [(float(a), float(b)) for a, b, k in zip(beat_t, iv, m['keep']) if k]}


class PpgAdapter(Adapter):
    pipeline_id, module_id, name = 'P01', 'ppg', 'Pulse waveform (PPG)'
    engine_version = ENGINE_VERSION
    metrics = METRICS
    suffixes = ('.csv', '.txt')
    intake_note = 'PPG CSV: "# fs_hz:" line and a ppg (or bvp) column, or an Empatica BVP.csv export.'
    settings = [{'id': 'protocol', 'label': 'Site and condition', 'type': 'text', 'default': 'morning_rest_seated_5min',
                 'help': 'Same sensor site (wrist, finger, ring), body position and time of day for every compared recording.'}]
    default_params = {'protocol': 'morning_rest_seated_5min'}
    fixtures = [{'id': f'ppg_{k}', 'label': f'Synthetic wrist PPG, morning rest, {k} ({d})', 'files': [f'ppg/ppg_{k}.csv']}
                for k, d in (('A', '2026-10-01'), ('B', '2026-10-15'), ('C', '2026-11-01'), ('D', '2026-12-01, higher rate'))]
    limitations = [
        'Pulse rate variability from PPG approximates heart rate variability at rest but is less accurate during movement, '
        'in the cold and at low perfusion. It is kept apart from the ECG / chest-strap HRV part.',
        'Values from different devices or sensor sites are not comparable; keep the same device and site.',
        'A higher pulse rate or a lower RMSSD than usual may be related to incomplete recovery, illness, heat, '
        'dehydration, alcohol or poor sleep; it is not a diagnosis.',
    ]
    method_html = '<p class="note">' + esc(__doc__.split('Methods:')[1].strip()).replace('\n', '<br>') + '</p>'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        name = next(n for n in sorted(names) if n.lower().endswith(self.suffixes))
        data = biosignals.read_table((folder / name).read_text(encoding='utf-8', errors='replace'), COLUMNS,
                                     what='PPG', e4='ppg', min_fs=20, max_fs=1000)
        x = data['channels']['ppg']
        f = features(x, data['fs'])
        meta = data['meta']
        return {'engine_version': ENGINE_VERSION, 'params': params,
                'sessions': [{'session_id': meta.get('test_id') or name, 'date': meta.get('test_date'), 'quality': f['quality'],
                              'values': f['values'], 'detail': {}}],
                'source': {'form': data['form'], 'file': name, 'meta': meta, 'fs_hz': data['fs'], 'n_samples': len(x),
                           'start': data['start'], 'synthetic': biosignals.is_synthetic(meta)},
                'detail': {k: f[k] for k in ('n_peaks', 'excluded', 'wave_points', 'peak_marks', 'tachogram')},
                'notes': f['notes']}

    def qc_rows(self, a):
        s, meta, d = a['source'], a['source'].get('meta', {}), a['detail']
        return [('File', s['file']), ('File form', s['form']), ('Synthetic fixture', 'yes' if s.get('synthetic') else 'no'),
                ('Sensor site (file)', meta.get('site', 'not declared')), ('Sampling rate', f'{num(s["fs_hz"])} Hz'),
                ('Duration', f'{num(s["n_samples"] / s["fs_hz"] / 60, 3)} min'), ('Pulses found', d['n_peaks']),
                ('Intervals excluded as artifacts', d['excluded'])]

    def values_html(self, a):
        v, d = a['sessions'][0]['values'], a['detail']
        out = render.table(['Metric', 'Value'], [[esc(m.label), f'{num(v[m.metric_id])} {esc(m.unit)}'] for m in METRICS
                                                  if v.get(m.metric_id) is not None])
        out += render.line_svg(d['wave_points'], title='Cleaned pulse waveform, first 20 s', x_label='Time (s)',
                               y_label='a.u.', markers=d['peak_marks'])
        out += render.line_svg(d['tachogram'], title='Pulse-to-pulse intervals (kept)', x_label='Time (s)', y_label='ms', dots=True)
        out += '<p class="note">Red dots: detected pulse peaks. The interval chart shows the beat-to-beat variation behind RMSSD.</p>'
        return out

    def trend_metrics(self, metrics):
        return ['ppg.pulse_rate_bpm', 'ppg.prv_rmssd_ms']


ADAPTER = PpgAdapter()
