"""Brain activity over the course of a recording (3D brain timeline): known answers on SYNTHETIC EEG files."""
import hashlib

import numpy as np
import pytest

mne = pytest.importorskip('mne')
from backend.atlas import brain_timeline as bt

CH = ['Fp1', 'Fp2', 'C3', 'C4', 'O1', 'O2']
SF = 128


def _fif(path, seed, alpha_o1_late=1.0, dur=120):
    """SYNTHETIC: white noise + 10 Hz alpha; O1 alpha scaled by alpha_o1_late in the second half."""
    rng = np.random.default_rng(seed)
    t = np.arange(dur * SF) / SF
    data = []
    for ch in CH:
        amp = np.full(t.shape, 10.0)
        if ch == 'O1':
            amp[t >= dur / 2] *= alpha_o1_late
        data.append(rng.standard_normal(t.size) * 3 + amp * np.sin(2 * np.pi * 10 * t + rng.uniform(0, 6)))
    raw = mne.io.RawArray(np.array(data) * 1e-6, mne.create_info(CH, SF, 'eeg'), verbose=False)
    raw.save(path, overwrite=True, verbose=False)
    return path


def _report(path, intervals=None):
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    rep = {'input_manifest': [{'name': path.name, 'role': 'signal', 'sha256': sha, 'bytes': path.stat().st_size}]}
    if intervals:
        rep['specialized_metrics'] = {'sleep': {'metrics': {'stage_intervals': [
            {'start_s': a, 'end_s': b, 'stage': s} for a, b, s in intervals]}}}
    return rep


def test_alpha_rise_late_in_the_testing_file_shows_up_late_and_only_on_o1(tmp_path):
    bases = [_fif(tmp_path / f'SYNTHETIC_b{i}_raw.fif', i) for i in range(3)]
    test = _fif(tmp_path / 'SYNTHETIC_t_raw.fif', 9, alpha_o1_late=3.0)
    out = bt.compute('unspecified', _report(test), [_report(p) for p in bases], bases + [test])
    assert out['window_s'] == 4 and len(out['starts']) == 30 and out['stages'] is None
    names = [c['name'] for c in out['channels']]
    o1, c3 = names.index('O1'), names.index('C3')
    z = np.array(out['z']['alpha'], dtype=float)
    assert np.all(np.abs(z[:14, o1]) < 3)                 # first half: like the baselines
    assert np.all(z[16:, o1] > 3)                          # second half: alpha up on O1 only
    assert np.all(np.abs(z[:, c3]) < 3)
    assert out['channels'][o1]['parts'] == ['occipital_l'] and out['baseline_recordings'] == 3


def test_sleep_windows_are_compared_with_the_same_stage(tmp_path):
    iv = [(0, 60, 'N2'), (60, 120, 'N3')]
    bases = [_fif(tmp_path / f'SYNTHETIC_s{i}_raw.fif', i, dur=300) for i in range(2)]
    test = _fif(tmp_path / 'SYNTHETIC_st_raw.fif', 7, dur=300)
    b_iv = [(0, 150, 'N2'), (150, 300, 'N3')]
    out = bt.compute('sleep', _report(test, iv), [_report(p, b_iv) for p in bases], bases + [test])
    assert out['window_s'] == 30 and out['stages'][:4] == ['N2', 'N2', 'N3', 'N3'] and out['stages'][4] is None
    assert out['baseline_windows']['N2'] == 10 and out['baseline_windows']['N3'] == 10
    assert all(v is None for v in out['z']['alpha'][4])     # unscored window: no same-stage comparison
    assert out['z']['alpha'][0][0] is not None


def test_a_changed_file_is_never_used(tmp_path):
    p = _fif(tmp_path / 'SYNTHETIC_x_raw.fif', 1)
    rep = _report(p)
    rep['input_manifest'][0]['sha256'] = '0' * 64
    with pytest.raises(bt.TimelineError, match='no longer'):
        bt.find_file(bt._signal(rep), [p])


def test_needs_two_baselines(tmp_path):
    p = _fif(tmp_path / 'SYNTHETIC_y_raw.fif', 1)
    with pytest.raises(bt.TimelineError, match='two baseline'):
        bt.compute('oddball', _report(p), [_report(p)], [p])


@pytest.mark.parametrize('task, dur, win', [('sleep', 28800, 30), ('oddball', 180, 4), ('motor', 3600, 40), ('unspecified', 7200, 60)])
def test_window_lengths(task, dur, win):
    assert bt.window_seconds(task, dur) == win


def test_stage_names_and_majority():
    iv = bt.stage_intervals({'specialized_metrics': {'x': {'stage_intervals': [
        {'start_s': 0, 'end_s': 20, 'stage': 'R'}, {'start_s': 20, 'end_s': 30, 'stage': 'Wake'}, {'start_s': 30, 'end_s': 40, 'stage': '?'}]}}})
    assert iv == [(0, 20, 'REM'), (20, 30, 'W')]
    assert bt.stage_of(iv, 0, 30) == 'REM' and bt.stage_of(iv, 25, 55) is None
