"""P02 Neuro-Buddy sleep and P05 Sleep study give the same answers on the same night (owner request 2026-12-11).

SYNTHETIC night, no real person: sine waves of known amplitude per stage, so band power has a known answer
(a sine of amplitude A uV carries A²/2 uV² of power).
"""
import importlib.util
import math
import sys
import types
from datetime import datetime
from pathlib import Path

import mne
import numpy as np
import pytest

from backend.atlas import sleep_study as p05
from backend.atlas.baseline import MetricConfig, compare, fit
from neurobuddy_v2 import sleep_stats as shared
from neurobuddy_v2.analysis import sleep as p02_sleep
from neurobuddy_v2.comparative import build_comparison, baseline_minimum

ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fake_yasa = _load('sleep_adv_fixtures', 'scientific/test_sleep_advanced.py').fake_yasa
fake_report = _load('athlete_comparative_fixtures', 'scientific/test_athlete_comparative.py').fake_report

SF = 100
# (stage, epochs, frequency Hz, amplitude uV). The wake before sleep onset and after the last sleep epoch is outside
# the sleep period and has a very different signal: if either pipeline used it, W power would be far off.
NIGHT = [('W', 4, 6.0, 150.0), ('N1', 2, 6.0, 40.0), ('N2', 6, 13.0, 30.0), ('N3', 6, 2.0, 100.0),
         ('REM', 4, 6.0, 40.0), ('W', 2, 6.0, 30.0), ('N2', 4, 13.0, 30.0), ('W', 4, 6.0, 150.0)]
ARTIFACT_EPOCH = 8          # an N2 epoch with a 600 uV spike on C4: both pipelines leave it out


def _night():
    epochs, x = [], []
    t = np.arange(int(shared.EPOCH_S * SF)) / SF
    for stage, n, f, amp in NIGHT:
        for _ in range(n):
            epochs.append(stage)
            x.append(amp * np.sin(2 * np.pi * f * t))
    x[ARTIFACT_EPOCH] = x[ARTIFACT_EPOCH].copy()
    x[ARTIFACT_EPOCH][100] = 1200.0         # 600 uV on C4
    sig = np.concatenate(x) * 1e-6
    data = np.vstack([sig, 0.5 * sig])
    raw = mne.io.RawArray(data, mne.create_info(['C3', 'C4'], SF, ['eeg', 'eeg']), verbose='ERROR')
    return raw, epochs


def _events(epochs):
    """Merged runs, the way scored PSG events often arrive in Neuro-Buddy."""
    out, k = [], 0
    while k < len(epochs):
        j = k
        while j + 1 < len(epochs) and epochs[j + 1] == epochs[k]:
            j += 1
        out.append(types.SimpleNamespace(family='sleep', alignment='verified_within_recording', semantic_label=epochs[k],
                                         onset_s=k * shared.EPOCH_S, duration_s=(j - k + 1) * shared.EPOCH_S))
        k = j + 1
    return out


@pytest.fixture()
def both(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, 'yasa', fake_yasa())
    raw, epochs = _night()
    nb = p02_sleep(raw, None, _events(epochs), tmp_path, None, staging_policy='off')['metrics']
    arch = p05.night_metrics(epochs, datetime(2026, 1, 1, 23, 0))
    ref = p05.pick_eeg(raw)
    eeg = p05.eeg_features(raw, ref[0], epochs, arch['window'], 50)
    micro = p05.micro_features(raw, ref, epochs, arch['window'])
    return nb, arch, eeg, micro, ref


def test_same_reference_channel(both):
    nb, _, _, _, ref = both
    assert ref[0] == 'C4' and nb['stage_psd_channel'] == 'C4'       # C4 ranks before C3 in both pipelines


def test_band_power_known_answer_and_equal(both):
    nb, _, eeg, _, _ = both
    # C4 carries half the amplitude: N3 2 Hz sine of 50 uV -> 50²/2 = 1250 uV² of delta
    assert eeg['by_stage']['N3']['delta'] == pytest.approx(1250, rel=0.03)
    assert eeg['by_stage']['N2']['sigma'] == pytest.approx(15 ** 2 / 2, rel=0.03)
    # W inside the sleep period only (15 uV theta, 112.5 uV²); the 75 uV wake outside it would give 2812.5
    assert eeg['by_stage']['W']['theta'] == pytest.approx(15 ** 2 / 2, rel=0.03)
    for stage, row in eeg['by_stage'].items():
        for band in (*shared.BANDS, 'total'):
            assert nb['stage_bandpower_uv2'][stage][band] == pytest.approx(row[band], rel=1e-9), (stage, band)
    assert nb['stage_psd_rejected_epochs']['N2'] == eeg['by_stage']['N2']['rejected'] == 1
    assert nb['stage_psd_epochs']['N2'] == eeg['by_stage']['N2']['epochs'] == 9


def test_stage_shifts_per_hour_equal(both):
    nb, arch, _, _, _ = both
    # sleep period: N1 N2 N3 REM W N2 -> 5 shifts in 24 epochs (0.2 h) = 25 per hour
    assert arch['values']['psg.stage_shifts_per_h'] == pytest.approx(25.0)
    assert nb['stage_shifts_per_h'] == pytest.approx(25.0)
    assert p05.stage_transitions(['N2', '?', 'N2', 'N3'])['shifts'] == shared.stage_shifts(['N2', '?', 'N2', 'N3']) == 1


def test_spindles_and_slow_waves_equal(both):
    nb, _, _, micro, _ = both
    r = nb['reference_channel_events']
    assert micro['available']
    for k in ('spindle_density_n2', 'spindle_amplitude_uv', 'sw_density_n3', 'sw_amplitude_uv'):
        assert r[k] == pytest.approx(micro['values'][f'eeg.{k}']), k


def test_p05_uses_the_shared_definitions():
    assert p05.BANDS is shared.BANDS and p05.TOTAL_BAND is shared.TOTAL_BAND
    assert (p05.ART_MAX_UV, p05.ART_FLAT_SD_UV) == (500.0, 0.3)


def _sleep_report(i, delta, shifts):
    r = fake_report(i, 10 + i, fam='SLEEP', subtype='scored_sleep')
    r['specialized_metrics'] = {'sleep': {'stage_bandpower_uv2': {'N3': {'delta': delta}}, 'stage_shifts_per_h': shifts}}
    return r


def test_baseline_comparison_matches_the_atlas():
    """Two baselines are enough, band power is compared on the log scale, and exactly 3 SD is flagged, in both."""
    assert baseline_minimum('sleep') == 2
    _, comp = build_comparison([_sleep_report(1, 4000.0, 10.0), _sleep_report(2, 5000.0, 12.0)], _sleep_report(3, 9000.0, 11.0))
    row = next(r for r in comp['metrics'] if r['metric'] == 'specialized.sleep.stage_bandpower_uv2.N3.delta')
    cfg = MetricConfig('eeg.delta_n3_uv2', 'Delta N3', 'uV²', transform='log')
    snap = fit(cfg, [('a', 4000.0, 'valid'), ('b', 5000.0, 'valid')])
    atlas = compare(cfg, 9000.0, 'valid', snap)
    assert row['unit'] == 'µV²' and row['transform'] == 'log'
    assert row['z_score'] == pytest.approx(atlas['z'])
    assert row['baseline_mean'] == pytest.approx(atlas['baseline']) == pytest.approx(math.sqrt(4000 * 5000))
    assert row['lower_bound'] == pytest.approx(atlas['baseline_low']) and row['upper_bound'] == pytest.approx(atlas['baseline_high'])
    assert (row['flag'] == 'elevated') == (atlas['flag'] == 'above_personal_range')

    # exactly 3 SD: baselines 10, 11, 12 (mean 11, SD 1), test 14 -> z = 3, flagged in both (owner, 2026-12-11)
    _, comp = build_comparison([_sleep_report(i, 5000.0 + i, s) for i, s in ((1, 10.0), (2, 11.0), (3, 12.0))],
                               _sleep_report(4, 5000.0, 14.0))
    row = next(r for r in comp['metrics'] if r['metric'] == 'specialized.sleep.stage_shifts_per_h')
    cfg = MetricConfig('psg.stage_shifts_per_h', 'Stage shifts', 'per h')
    atlas = compare(cfg, 14.0, 'valid', fit(cfg, [(str(i), v, 'valid') for i, v in enumerate((10.0, 11.0, 12.0))]))
    assert row['z_score'] == atlas['z'] == 3.0
    assert row['flag'] == 'elevated' and atlas['flag'] == 'above_personal_range'
