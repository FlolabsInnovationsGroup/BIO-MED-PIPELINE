"""P03 Biomechanical / Muscle activity: surface EMG of one muscle, one or both sides (owner 2026-12-14).

Input: CSV with ``# fs_hz: <rate>`` (500-4000 Hz) and one or two channels: ``emg_left_mv`` and/or ``emg_right_mv``
(``_uv`` for microvolts), or a single ``emg_mv`` / ``emg_uv``. Optional metadata lines: ``# muscle:``, ``# task:``,
``# test_date:``, ``# protocol:``, ``# synthetic:``. At least 3 s of signal.

Methods:
- Filtering: 4th-order Butterworth band-pass 20-450 Hz (upper edge capped at 0.45 x fs), applied forwards and
  backwards (zero phase), then a notch at the mains frequency (50 or 60 Hz, Q 30), as recommended for surface EMG
  (SENIAM, Hermens et al. 2000; De Luca et al. 2010 for the 20 Hz high-pass). Done with NeuroKit2 signal_filter and
  SciPy iirnotch.
- RMS amplitude = root mean square of the filtered signal over the whole recording (mV).
- Peak RMS = the highest value of the 250 ms moving-RMS envelope (mV): the strongest short burst.
- Median and mean frequency (MDF, MNF) of the filtered signal from Welch's power spectrum (0.5 s segments, 50 %
  overlap) within 20-450 Hz. A fall in MDF during a sustained contraction is a classic sign of local muscle fatigue
  (De Luca 1984; Cifrek et al. 2009).
- MDF slope (shown, not flagged) = linear slope of MDF computed in consecutive 1 s windows, in Hz per minute: negative
  during a sustained fatiguing contraction.
- Left/right symmetry index of RMS = |L - R| / mean(L, R) x 100 % (Robinson et al. 1987), only when both sides were
  recorded in the same file.
- Quality: clipping (share of samples at the recorder's limit), mains interference (share of 20-450 Hz power within
  2 Hz of the mains frequency before the notch) and a baseline-noise ratio (95th / 5th percentile of the envelope).
Raw EMG amplitude depends on electrode placement, skin preparation and subcutaneous fat, so amplitudes are only
compared with the athlete's own recordings of the same muscle, placement and task (the shelf protocol). No
normalisation to a maximal contraction is applied unless the coach records the MVC as its own protocol.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import biosignals, render
from .adapter_base import Adapter, AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .render import esc, num

ENGINE_VERSION = 'atlas-emg/1.0.0'
COLUMNS = {'emg_left_mv': ('left', 1.0), 'emg_left_uv': ('left', 1e-3), 'emg_right_mv': ('right', 1.0),
           'emg_right_uv': ('right', 1e-3), 'emg_mv': ('single', 1.0), 'emg_uv': ('single', 1e-3)}
SIDES = {'left': 'left', 'right': 'right', 'single': ''}
MIN_S, ENV_WIN_S, BAND = 3.0, 0.25, (20.0, 450.0)


def _ids(side: str) -> dict:
    sfx = f'_{side}' if side != 'single' else ''
    return {'rms': f'emg.rms{sfx}_mv', 'peak': f'emg.peak_rms{sfx}_mv', 'mdf': f'emg.mdf{sfx}_hz',
            'mnf': f'emg.mnf{sfx}_hz', 'slope': f'emg.mdf_slope{sfx}_hz_min'}


def _metrics() -> list[MetricConfig]:
    out = []
    for side, word in SIDES.items():
        i, w = _ids(side), (f' ({word})' if word else '')
        out += [MetricConfig(i['rms'], f'RMS amplitude{w}', 'mV'),
                MetricConfig(i['peak'], f'Peak RMS, 250 ms{w}', 'mV'),
                MetricConfig(i['mdf'], f'Median frequency{w}', 'Hz'),
                MetricConfig(i['mnf'], f'Mean frequency{w}', 'Hz'),
                MetricConfig(i['slope'], f'Median-frequency slope{w} (shown, not flagged)', 'Hz/min', descriptive=True,
                             pct_meaningful=False)]
    out.append(MetricConfig('emg.si_rms_pct', 'Left/right symmetry index of RMS', '%', pct_meaningful=False))
    return out


METRICS = _metrics()
KIND_BY_METRIC.update({m.metric_id: 'measured-derived' for m in METRICS})


def clean(x: np.ndarray, fs: float, mains: float) -> np.ndarray:
    import neurokit2 as nk
    from scipy.signal import filtfilt, iirnotch
    hi = min(BAND[1], 0.45 * fs)
    y = nk.signal_filter(x - np.mean(x), sampling_rate=fs, lowcut=BAND[0], highcut=hi, method='butterworth', order=4)
    if mains < 0.45 * fs:
        b, a = iirnotch(mains, 30.0, fs)
        y = filtfilt(b, a, y)
    return np.asarray(y, float)


def envelope(y: np.ndarray, fs: float, win_s: float = ENV_WIN_S) -> np.ndarray:
    n = max(1, int(round(win_s * fs)))
    k = np.ones(n) / n
    return np.sqrt(np.convolve(y ** 2, k, mode='same'))


def channel_features(x: np.ndarray, fs: float, mains: float) -> dict:
    n = len(x)
    raw_hi, raw_lo = float(np.max(x)), float(np.min(x))
    clip = float(np.mean((x >= raw_hi) | (x <= raw_lo))) if raw_hi > raw_lo else 1.0
    import neurokit2 as nk
    pre = np.asarray(nk.signal_filter(x - np.mean(x), sampling_rate=fs, lowcut=BAND[0], highcut=min(BAND[1], 0.45 * fs),
                                      method='butterworth', order=4), float)
    f, p = biosignals.welch_freqs(pre, fs)
    band = (f >= BAND[0]) & (f <= min(BAND[1], 0.45 * fs))
    near = band & (np.abs(f - mains) <= 2.0)
    mains_share = float(p[near].sum() / p[band].sum()) if p[band].sum() > 0 else 0.0
    y = clean(x, fs, mains)
    env = envelope(y, fs)
    f2, p2 = biosignals.welch_freqs(y, fs)
    mdf, mnf = biosignals.median_mean_frequency(f2, p2, BAND[0], min(BAND[1], 0.45 * fs))
    # MDF per 0.5 s window, only in windows where the muscle is active (window RMS at least 3 x the quietest 10 % of
    # windows): the spectrum of the resting noise floor says nothing about the muscle.
    w = max(1, int(fs * 0.5))
    starts = list(range(0, n - w + 1, w))
    wrms = np.array([np.sqrt(np.mean(y[s:s + w] ** 2)) for s in starts])
    floor = float(np.percentile(wrms, 10)) if len(wrms) else 0.0
    t_mid, mdfs = [], []
    for s, r in zip(starts, wrms):
        if r < 3 * floor:
            continue
        fw, pw = biosignals.welch_freqs(y[s:s + w], fs, seg_s=0.25)
        m, _ = biosignals.median_mean_frequency(fw, pw, BAND[0], min(BAND[1], 0.45 * fs))
        t_mid.append((s + w / 2) / fs)
        mdfs.append(np.nan if m is None else m)
    slope = biosignals.linear_slope(np.asarray(t_mid) / 60.0, np.asarray(mdfs)) if len(mdfs) >= 3 else None
    lo5, hi95 = np.percentile(env, 5), np.percentile(env, 95)
    return {'rms': float(np.sqrt(np.mean(y ** 2))), 'peak': float(np.max(env)), 'mdf': mdf, 'mnf': mnf, 'slope': slope,
            'clip_share': clip, 'mains_share': mains_share, 'noise_ratio': float(hi95 / lo5) if lo5 > 0 else None,
            'envelope': env, 'mdf_series': list(zip(t_mid, mdfs))}


def analyze_data(data: dict, params: dict) -> dict:
    fs = data['fs']
    mains = float(params.get('mains_hz', 50))
    chans = data['channels']
    if 'single' in chans and len(chans) > 1:
        raise AdapterInputError('EMG: use either emg_left/emg_right columns or one emg column, not both.')
    n = len(next(iter(chans.values())))
    if n < MIN_S * fs:
        raise AdapterInputError(f'EMG recording shorter than {MIN_S:g} s.')
    feats = {side: channel_features(x, fs, mains) for side, x in chans.items()}
    vals = {m.metric_id: None for m in METRICS}
    notes, quality = [], 'valid'
    if fs < 1000:
        notes.append(f'Sampling rate {fs:g} Hz is below the 1000 Hz SENIAM recommends: the band stops at {0.45 * fs:g} Hz, '
                     'so frequencies are lower than a 1000 Hz recording of the same muscle would give.')
        quality = 'limited'
    for side, f in feats.items():
        i = _ids(side)
        for k in ('rms', 'peak', 'mdf', 'mnf', 'slope'):
            vals[i[k]] = f[k]
        word = SIDES[side] or 'signal'
        if f['clip_share'] > 0.005:
            notes.append(f'{word}: {f["clip_share"] * 100:.1f} % of samples sit at the recorder\'s limit (clipping); '
                         'amplitude is underestimated.')
            quality = 'limited'
        if f['mains_share'] > 0.3:
            notes.append(f'{word}: {f["mains_share"] * 100:.0f} % of the power is mains interference ({mains:g} Hz) '
                         'before the notch filter: check the electrode contact and reference.')
            quality = 'limited'
        if f['noise_ratio'] is not None and f['noise_ratio'] < 2.0:
            notes.append(f'{word}: the envelope barely rises above its quietest part (95th / 5th percentile '
                         f'{f["noise_ratio"]:.1f}); the recording may hold little muscle activity.')
    if 'left' in feats and 'right' in feats:
        vals['emg.si_rms_pct'] = biosignals.symmetry_index(feats['left']['rms'], feats['right']['rms'])
    return {'values': vals, 'quality': quality, 'notes': notes, 'feats': feats}


class EmgAdapter(Adapter):
    pipeline_id, module_id, name = 'P03', 'emg', 'Muscle activity (surface EMG)'
    engine_version = ENGINE_VERSION
    metrics = METRICS
    suffixes = ('.csv', '.txt')
    intake_note = 'Surface EMG CSV: "# fs_hz:" line and emg_left_mv / emg_right_mv (or one emg_mv) column; _uv for microvolts.'
    settings = [{'id': 'protocol', 'label': 'Muscle, placement and task', 'type': 'text', 'default': 'vastus_lateralis_squat',
                 'help': 'Only recordings of the same muscle, electrode placement and task are compared.'},
                {'id': 'mains_hz', 'label': 'Mains frequency', 'type': 'select', 'default': 50,
                 'options': [{'value': 50, 'label': '50 Hz (Europe, Asia, Africa)'}, {'value': 60, 'label': '60 Hz (Americas)'}],
                 'help': 'Notch filter for electrical interference from the mains.'}]
    default_params = {'protocol': 'vastus_lateralis_squat', 'mains_hz': 50}
    fixtures = [{'id': f'emg_{k}', 'label': f'Synthetic EMG, vastus lateralis, both legs, {k} ({d})', 'files': [f'emg/emg_{k}.csv']}
                for k, d in (('A', '2026-10-01'), ('B', '2026-10-15'), ('C', '2026-11-01'), ('D', '2026-12-01, right side weaker'))]
    limitations = [
        'Surface EMG amplitude is not muscle force. It depends on electrode placement, skin preparation, subcutaneous fat '
        'and cross-talk from neighbouring muscles, so it is compared only with the same muscle, placement and task.',
        'A symmetry index needs both legs recorded in the same session with mirrored electrode placement.',
        'Median-frequency changes are a fatigue sign only within a sustained contraction of the same task; across sessions '
        'they also change with temperature and electrode position.',
    ]
    method_html = '<p class="note">' + esc(__doc__.split('Methods:')[1].strip()).replace('\n', '<br>') + '</p>'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        name = next(n for n in sorted(names) if n.lower().endswith(self.suffixes))
        data = biosignals.read_table((folder / name).read_text(encoding='utf-8', errors='replace'), COLUMNS,
                                     what='EMG', min_fs=500, max_fs=4000)
        r = analyze_data(data, params)
        meta = data['meta']
        return {'engine_version': ENGINE_VERSION, 'params': params,
                'sessions': [{'session_id': meta.get('test_id') or name, 'date': meta.get('test_date'), 'quality': r['quality'],
                              'values': r['values'], 'detail': {}}],
                'source': {'form': 'surface EMG', 'file': name, 'meta': meta, 'fs_hz': data['fs'],
                           'channels': sorted(data['channels']), 'n_samples': len(next(iter(data['channels'].values()))),
                           'synthetic': biosignals.is_synthetic(meta)},
                'detail': {'fs': data['fs'], 'feats': {s: {k: v for k, v in f.items() if k != 'envelope'} | {
                    'env_points': biosignals.downsample_points(np.arange(len(f['envelope'])) / data['fs'], f['envelope'])}
                    for s, f in r['feats'].items()}}, 'notes': r['notes']}

    def metrics_for(self, analyses):
        present = {k for a in analyses for s in a['sessions'] for k, v in s['values'].items() if v is not None}
        return [m for m in METRICS if m.metric_id in present]

    def qc_rows(self, a):
        s, meta = a['source'], a['source'].get('meta', {})
        rows = [('File', s['file']), ('Synthetic fixture', 'yes' if s.get('synthetic') else 'no'),
                ('Muscle (file)', meta.get('muscle', 'not declared')), ('Task (file)', meta.get('task', 'not declared')),
                ('Sampling rate', f'{num(s["fs_hz"])} Hz'), ('Duration', f'{num(s["n_samples"] / s["fs_hz"])} s')]
        for side, f in a['detail']['feats'].items():
            word = SIDES[side] or 'signal'
            rows.append((f'Clipping / mains share ({word})', f'{f["clip_share"] * 100:.2f} % / {f["mains_share"] * 100:.1f} %'))
        return rows

    def values_html(self, a):
        v = a['sessions'][0]['values']
        out = render.table(['Metric', 'Value'], [[esc(m.label), f'{num(v[m.metric_id])} {esc(m.unit)}'] for m in METRICS
                                                  if v.get(m.metric_id) is not None])
        colors = {'left': '#4ea1ff', 'right': '#f2a03d', 'single': '#4ea1ff'}
        feats = a['detail']['feats']
        out += render.multi_line_svg([{'points': f['env_points'], 'label': SIDES[s] or 'EMG', 'color': colors[s]}
                                      for s, f in feats.items()],
                                     title='EMG envelope (250 ms moving RMS)', x_label='Time (s)', y_label='mV')
        out += render.multi_line_svg([{'points': [(t, m) for t, m in f['mdf_series'] if m == m], 'label': SIDES[s] or 'EMG',
                                       'color': colors[s]} for s, f in feats.items()],
                                     title='Median frequency, active 0.5 s windows', x_label='Time (s)', y_label='Hz')
        out += ('<p class="note">The envelope shows when and how strongly the muscle was active. A median frequency that '
                'falls through a sustained contraction is a sign of local muscle fatigue.</p>')
        return out

    def trend_metrics(self, metrics):
        ids = [m.metric_id for m in metrics]
        pref = ['emg.si_rms_pct', 'emg.rms_left_mv', 'emg.rms_right_mv', 'emg.rms_mv', 'emg.mdf_left_hz', 'emg.mdf_hz']
        return [m for m in pref if m in ids][:3]


ADAPTER = EmgAdapter()
