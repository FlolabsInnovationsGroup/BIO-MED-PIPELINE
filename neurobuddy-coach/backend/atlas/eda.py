"""P06 Psychological / Skin conductance (electrodermal activity, EDA) at rest (owner 2026-12-14).

Input: CSV with ``# fs_hz: <rate>`` (2-1000 Hz) and an ``eda_us`` (microsiemens) column, or an Empatica E4 ``EDA.csv`` export (start time, rate, then samples in microsiemens). Optional ``# test_date:``,
``# condition:``, ``# protocol:``, ``# synthetic:``. At least 60 s; 5 minutes or more is recommended.

Methods:
- NeuroKit2 eda_process (method "neurokit"): low-pass cleaning, then the signal is split into a slow tonic level (skin
  conductance level, SCL) and a fast phasic part, and skin conductance responses (SCRs) are found in the phasic part.
- SCL = mean tonic level over the recording (microsiemens).
- SCR rate = number of SCRs with an amplitude of at least the chosen minimum (0.05 microsiemens by default; Boucsein et al.
  2012, Society for Psychophysiological Research recommendations) per minute. At rest these are "non-specific" SCRs.
- Mean SCR amplitude = mean amplitude of those SCRs (microsiemens); not computed when there are none.
- SCL slope (shown, not flagged) = linear slope of the tonic level, microsiemens per minute.
- Quality: negative values and a flat signal are refused; a mean level under 0.05 microsiemens (dry or loose
  electrodes, or a non-responder) and abrupt jumps of more than 2 microsiemens within 0.25 s (movement or contact
  artifacts) are reported and mark the session limited.
Skin conductance rises with sympathetic arousal. It may be related to psychological stress, but also to effort, heat,
hydration, caffeine and the time of day, so it is never turned into a stress score and is only compared with the
athlete's own recordings under the same condition (the shelf protocol).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import biosignals, render
from .adapter_base import Adapter, AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .render import esc, num

ENGINE_VERSION = 'atlas-eda/1.0.0'
COLUMNS = {'eda_us': ('eda', 1.0), 'eda_microsiemens': ('eda', 1.0), 'gsr_us': ('eda', 1.0), 'scl_us': ('eda', 1.0)}
MIN_S, GOOD_S = 60.0, 120.0
METRICS = [
    MetricConfig('eda.scl_us', 'Skin conductance level (SCL)', 'µS'),
    MetricConfig('eda.scr_per_min', 'Skin conductance responses per minute', '/min'),
    MetricConfig('eda.scr_amp_us', 'Mean SCR amplitude', 'µS'),
    MetricConfig('eda.scl_slope_us_min', 'SCL slope (shown, not flagged)', 'µS/min', descriptive=True, pct_meaningful=False),
]
KIND_BY_METRIC.update({m.metric_id: 'measured-derived' for m in METRICS})


def features(x: np.ndarray, fs: float, scr_min: float) -> dict:
    import neurokit2 as nk
    if np.any(x < 0):
        raise AdapterInputError('EDA: skin conductance cannot be negative; check the unit (microsiemens).')
    if np.std(x) < 1e-4:
        raise AdapterInputError('EDA: the signal is flat; the sensor was probably not in contact with the skin.')
    n = len(x)
    if n < MIN_S * fs:
        raise AdapterInputError(f'EDA recording shorter than {MIN_S:g} s.')
    notes, quality = [], 'valid'
    if n < GOOD_S * fs:
        notes.append('Recording shorter than 2 minutes: the SCR rate rests on few responses.')
        quality = 'limited'
    lag = max(1, int(round(0.25 * fs)))
    jumps = np.abs(x[lag:] - x[:-lag]) > 2.0
    jump_share = float(np.mean(jumps)) if len(jumps) else 0.0
    if jump_share > 0.01:
        notes.append(f'{jump_share * 100:.1f} % of the recording has jumps of more than 2 µS within 0.25 s '
                     '(movement or electrode contact artifacts).')
        quality = 'limited'
    if float(np.mean(x)) < 0.05:
        notes.append('Mean skin conductance is below 0.05 µS: dry or loose electrodes, or a non-responder.')
        quality = 'limited'
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')   # NeuroKit2 skips its low-pass below 7 Hz (E4 records at 4 Hz) and says so
        sig, info = nk.eda_process(x, sampling_rate=fs, method='neurokit')
    tonic = np.asarray(sig['EDA_Tonic'], float)
    amps = np.asarray(info.get('SCR_Amplitude', []), float)
    peaks = np.asarray(info.get('SCR_Peaks', []), float)
    ok = np.isfinite(amps) & (amps >= scr_min)
    minutes = n / fs / 60.0
    t = np.arange(n) / fs
    return {'values': {'eda.scl_us': float(np.mean(tonic)), 'eda.scr_per_min': float(ok.sum() / minutes),
                       'eda.scr_amp_us': float(np.mean(amps[ok])) if ok.any() else None,
                       'eda.scl_slope_us_min': biosignals.linear_slope(t / 60.0, tonic)},
            'quality': quality, 'notes': notes, 'n_scr': int(ok.sum()), 'n_scr_all': int(np.isfinite(amps).sum()),
            'jump_share': jump_share, 'raw_points': biosignals.downsample_points(t, x),
            'tonic_points': biosignals.downsample_points(t, tonic),
            'scr_marks': [(float(p / fs), float(x[int(p)])) for p, k in zip(peaks, ok) if k and 0 <= int(p) < n]}


class EdaAdapter(Adapter):
    pipeline_id, module_id, name = 'P06', 'eda', 'Skin conductance (EDA)'
    engine_version = ENGINE_VERSION
    metrics = METRICS
    suffixes = ('.csv', '.txt')
    intake_note = 'EDA CSV: "# fs_hz:" line and an eda_us column (microsiemens), or an Empatica EDA.csv export.'
    settings = [{'id': 'protocol', 'label': 'Condition', 'type': 'text', 'default': 'seated_rest_5min',
                 'help': 'Same condition, time of day and sensor site for every compared recording.'},
                {'id': 'scr_min_us', 'label': 'Minimum SCR amplitude', 'type': 'select', 'default': 0.05,
                 'options': [{'value': v, 'label': f'{v:g} µS'} for v in (0.01, 0.03, 0.05)],
                 'help': 'Smaller responses are not counted (Boucsein et al. 2012 list 0.01-0.05 µS).'}]
    default_params = {'protocol': 'seated_rest_5min', 'scr_min_us': 0.05}
    fixtures = [{'id': f'eda_{k}', 'label': f'Synthetic EDA, seated rest, {k} ({d})', 'files': [f'eda/eda_{k}.csv']}
                for k, d in (('A', '2026-10-01'), ('B', '2026-10-15'), ('C', '2026-11-01'), ('D', '2026-12-01, more responses'))]
    limitations = [
        'Skin conductance reflects sympathetic arousal. It may be related to psychological stress, but heat, effort, '
        'hydration, caffeine, medication and time of day change it too. It is not a stress score.',
        'Values from different sensor sites (fingers, palm, wrist) or devices are not comparable; keep the same set-up.',
        'Wrist sensors give lower and noisier conductance than finger or palm electrodes.',
    ]
    method_html = '<p class="note">' + esc(__doc__.split('Methods:')[1].strip()).replace('\n', '<br>') + '</p>'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        name = next(n for n in sorted(names) if n.lower().endswith(self.suffixes))
        data = biosignals.read_table((folder / name).read_text(encoding='utf-8', errors='replace'), COLUMNS,
                                     what='EDA', e4='eda', min_fs=2, max_fs=1000)
        x = data['channels']['eda']
        f = features(x, data['fs'], float(params.get('scr_min_us', 0.05)))
        meta = data['meta']
        return {'engine_version': ENGINE_VERSION, 'params': params,
                'sessions': [{'session_id': meta.get('test_id') or name, 'date': meta.get('test_date'), 'quality': f['quality'],
                              'values': f['values'], 'detail': {}}],
                'source': {'form': data['form'], 'file': name, 'meta': meta, 'fs_hz': data['fs'], 'n_samples': len(x),
                           'start': data['start'], 'synthetic': biosignals.is_synthetic(meta)},
                'detail': {k: f[k] for k in ('n_scr', 'n_scr_all', 'jump_share', 'raw_points', 'tonic_points', 'scr_marks')},
                'notes': f['notes']}

    def qc_rows(self, a):
        s, meta, d = a['source'], a['source'].get('meta', {}), a['detail']
        return [('File', s['file']), ('File form', s['form']), ('Synthetic fixture', 'yes' if s.get('synthetic') else 'no'),
                ('Condition (file)', meta.get('condition', 'not declared')), ('Sampling rate', f'{num(s["fs_hz"])} Hz'),
                ('Duration', f'{num(s["n_samples"] / s["fs_hz"] / 60, 3)} min'),
                ('SCRs counted / found', f'{d["n_scr"]} / {d["n_scr_all"]}'),
                ('Samples with jumps > 2 µS in 0.25 s', f'{d["jump_share"] * 100:.2f} %')]

    def values_html(self, a):
        v, d = a['sessions'][0]['values'], a['detail']
        out = render.table(['Metric', 'Value'], [[esc(m.label), f'{num(v[m.metric_id])} {esc(m.unit)}'] for m in METRICS
                                                  if v.get(m.metric_id) is not None])
        out += render.line_svg(d['raw_points'], title='Skin conductance', x_label='Time (s)', y_label='µS',
                               markers=d['scr_marks'], overlays=[d['tonic_points']])
        out += ('<p class="note">Solid: measured skin conductance. Dashed: the slow tonic level (SCL). Red dots: counted skin '
                'conductance responses (SCRs).</p>')
        return out

    def trend_metrics(self, metrics):
        return ['eda.scr_per_min', 'eda.scl_us', 'eda.scr_amp_us']


ADAPTER = EdaAdapter()
