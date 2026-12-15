"""P01 Physiological / Breathing from a respiration belt (chest or abdomen) at rest (owner 2026-12-14).

Input: CSV with ``# fs_hz: <rate>`` (10-1000 Hz) and a ``resp`` (or ``rsp``, ``resp_belt``) column in any unit. Optional
``# test_date:``, ``# sensor:``, ``# protocol:``, ``# synthetic:``. At least 60 s; 5 minutes is recommended.

Methods:
- NeuroKit2 rsp_process (method "khodadad2018"): cleaning and detection of each breath's end of inhalation (peak) and
  end of exhalation (trough).
- Breath-to-breath intervals = time between successive inhalation peaks. Intervals outside 1-15 s (60 to 4 breaths per
  minute) are excluded as artifacts and counted.
- Breathing rate = 60 / mean kept interval (breaths per minute).
- Breath-to-breath variability: SDBB = sample SD of the kept intervals (s) and RMSSD-BB = root mean square of the
  differences between successive kept intervals (s), as in NeuroKit2 rsp_rrv.
- Depth variability (shown, not flagged) = coefficient of variation of the breath amplitude (%). Belt amplitude is in
  arbitrary units that change with how tight the belt is, so the depth itself is never compared between sessions.
A faster or more irregular resting breathing pattern than usual may be related to stress, fatigue, illness or heat; it is
only compared with the athlete's own recordings of the same condition and posture (the shelf protocol).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import biosignals, render
from .adapter_base import Adapter, AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .render import esc, num

ENGINE_VERSION = 'atlas-breathing/1.0.0'
COLUMNS = {'resp': ('resp', 1.0), 'rsp': ('resp', 1.0), 'resp_belt': ('resp', 1.0), 'respiration': ('resp', 1.0)}
MIN_S, GOOD_S, BB_RANGE = 60.0, 120.0, (1.0, 15.0)
METRICS = [
    MetricConfig('resp.rate_brpm', 'Breathing rate', 'breaths/min'),
    MetricConfig('resp.sdbb_s', 'Breath-to-breath variability, SDBB', 's', transform='log'),
    MetricConfig('resp.rmssd_bb_s', 'Breath-to-breath variability, RMSSD-BB', 's', transform='log'),
    MetricConfig('resp.depth_cv_pct', 'Depth variability (shown, not flagged)', '%', descriptive=True, pct_meaningful=False),
]
KIND_BY_METRIC.update({m.metric_id: 'measured-derived' for m in METRICS})


def interval_metrics(bb_s: np.ndarray) -> dict:
    """Pure function on breath-to-breath intervals in seconds (known-answer tested)."""
    keep = (bb_s >= BB_RANGE[0]) & (bb_s <= BB_RANGE[1])
    kept = bb_s[keep]
    diffs = np.diff(bb_s)[keep[1:] & keep[:-1]]
    return {'keep': keep, 'n': int(len(bb_s)), 'n_kept': int(keep.sum()),
            'rate': 60.0 / float(np.mean(kept)) if len(kept) else None,
            'sdbb': float(np.std(kept, ddof=1)) if len(kept) >= 3 else None,
            'rmssd': float(np.sqrt(np.mean(diffs ** 2))) if len(diffs) >= 2 else None}


def features(x: np.ndarray, fs: float) -> dict:
    import warnings
    import neurokit2 as nk
    n = len(x)
    if n < MIN_S * fs:
        raise AdapterInputError(f'Breathing recording shorter than {MIN_S:g} s.')
    if np.std(x) <= 0:
        raise AdapterInputError('Breathing: the signal is flat; check that the belt was worn and recording.')
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        sig, info = nk.rsp_process(x, sampling_rate=int(round(fs)))
    peaks = np.asarray(info['RSP_Peaks'], int)
    if len(peaks) < 6:
        raise AdapterInputError('Breathing: fewer than 6 breaths were found; check the file and the sampling rate.')
    bb = np.diff(peaks) / fs
    m = interval_metrics(bb)
    amp = np.asarray(sig['RSP_Amplitude'], float)[peaks]
    amp = amp[np.isfinite(amp)]
    depth_cv = float(np.std(amp, ddof=1) / np.mean(amp) * 100) if len(amp) >= 3 and np.mean(amp) > 0 else None
    notes, quality = [], 'valid'
    excluded = m['n'] - m['n_kept']
    if excluded:
        notes.append(f'{excluded} of {m["n"]} breath intervals excluded (outside 1-15 s).')
    if m['n'] and excluded / m['n'] > 0.2:
        notes.append('More than 20 % of breath intervals were excluded: the session is limited (talking, movement or a slipping belt).')
        quality = 'limited'
    if n < GOOD_S * fs:
        notes.append('Recording shorter than 2 minutes: the variability measures rest on few breaths.')
        quality = 'limited'
    t = np.arange(n) / fs
    clean = np.asarray(sig['RSP_Clean'], float)
    win = t <= min(t[-1], 60.0)
    return {'values': {'resp.rate_brpm': m['rate'], 'resp.sdbb_s': m['sdbb'], 'resp.rmssd_bb_s': m['rmssd'],
                       'resp.depth_cv_pct': depth_cv},
            'quality': quality, 'notes': notes, 'n_breaths': int(len(peaks)), 'excluded': excluded,
            'wave_points': [(float(a), float(b)) for a, b in zip(t[win], clean[win])],
            'peak_marks': [(float(p / fs), float(clean[p])) for p in peaks if p / fs <= 60.0],
            'intervals': [(float(p / fs), float(b)) for p, b, k in zip(peaks[1:], bb, m['keep']) if k]}


class BreathingAdapter(Adapter):
    pipeline_id, module_id, name = 'P01', 'breathing', 'Breathing (respiration belt)'
    engine_version = ENGINE_VERSION
    metrics = METRICS
    suffixes = ('.csv', '.txt')
    intake_note = 'Respiration belt CSV: "# fs_hz:" line and a resp column.'
    settings = [{'id': 'protocol', 'label': 'Condition and posture', 'type': 'text', 'default': 'seated_rest_5min',
                 'help': 'Same posture, belt position and time of day for every compared recording; no talking.'}]
    default_params = {'protocol': 'seated_rest_5min'}
    fixtures = [{'id': f'resp_{k}', 'label': f'Synthetic chest-belt breathing, seated rest, {k} ({d})', 'files': [f'breathing/resp_{k}.csv']}
                for k, d in (('A', '2026-10-01'), ('B', '2026-10-15'), ('C', '2026-11-01'), ('D', '2026-12-01, faster'))]
    limitations = [
        'Breathing rate changes with talking, posture, movement and attention to breathing; record quietly and the same way.',
        'Belt amplitude is not a volume: tidal volume and VO2 need a spirometer or a metabolic cart (P01 VO2 max).',
        'A faster or more irregular resting breathing pattern may be related to stress, fatigue, illness or heat; it is not '
        'a diagnosis.',
    ]
    method_html = '<p class="note">' + esc(__doc__.split('Methods:')[1].strip()).replace('\n', '<br>') + '</p>'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        name = next(n for n in sorted(names) if n.lower().endswith(self.suffixes))
        data = biosignals.read_table((folder / name).read_text(encoding='utf-8', errors='replace'), COLUMNS,
                                     what='Breathing', min_fs=10, max_fs=1000)
        x = data['channels']['resp']
        f = features(x, data['fs'])
        meta = data['meta']
        return {'engine_version': ENGINE_VERSION, 'params': params,
                'sessions': [{'session_id': meta.get('test_id') or name, 'date': meta.get('test_date'), 'quality': f['quality'],
                              'values': f['values'], 'detail': {}}],
                'source': {'form': data['form'], 'file': name, 'meta': meta, 'fs_hz': data['fs'], 'n_samples': len(x),
                           'synthetic': biosignals.is_synthetic(meta)},
                'detail': {k: f[k] for k in ('n_breaths', 'excluded', 'wave_points', 'peak_marks', 'intervals')},
                'notes': f['notes']}

    def qc_rows(self, a):
        s, meta, d = a['source'], a['source'].get('meta', {}), a['detail']
        return [('File', s['file']), ('Synthetic fixture', 'yes' if s.get('synthetic') else 'no'),
                ('Sensor (file)', meta.get('sensor', 'not declared')), ('Sampling rate', f'{num(s["fs_hz"])} Hz'),
                ('Duration', f'{num(s["n_samples"] / s["fs_hz"] / 60, 3)} min'), ('Breaths found', d['n_breaths']),
                ('Intervals excluded', d['excluded'])]

    def values_html(self, a):
        v, d = a['sessions'][0]['values'], a['detail']
        out = render.table(['Metric', 'Value'], [[esc(m.label), f'{num(v[m.metric_id])} {esc(m.unit)}'] for m in METRICS
                                                  if v.get(m.metric_id) is not None])
        out += render.line_svg(d['wave_points'], title='Breathing, first 60 s (cleaned)', x_label='Time (s)', y_label='a.u.',
                               markers=d['peak_marks'])
        out += render.line_svg(d['intervals'], title='Breath-to-breath intervals (kept)', x_label='Time (s)', y_label='s', dots=True)
        out += '<p class="note">Red dots: end of each inhalation. The interval chart shows how regular the breathing was.</p>'
        return out

    def trend_metrics(self, metrics):
        return ['resp.rate_brpm', 'resp.sdbb_s']


ADAPTER = BreathingAdapter()
