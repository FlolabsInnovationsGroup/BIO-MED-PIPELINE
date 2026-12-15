"""Biosignal parts added 2026-12-14 (owner: the extra markers Biomedical Buddy covers): P03 surface EMG, P06 skin
conductance (EDA), P01 pulse waveform (PPG) and P01 breathing belt. Known answers on constructed signals, input checks,
and the shared runner on the labelled SYNTHETIC fixtures (3 baselines + 1 test)."""
from pathlib import Path

import numpy as np
import pytest

from backend.atlas import adapters, biosignals, breathing, eda, emg, inputs, ppg, registry
from backend.atlas.adapter_base import AdapterInputError
from backend.atlas.connectors import athlete_folder, catalog, sorter

from test_atlas_api import cli, wait  # noqa: F401

FIX = Path(emg.__file__).with_name('fixtures')


def write(tmp_path, name, meta, header, cols, digits=6):
    lines = [f'# {k}: {v}' for k, v in meta.items()] + [','.join(header)]
    lines += [','.join(f'{c[i]:.{digits}f}' for c in cols) for i in range(len(cols[0]))]
    (tmp_path / name).write_text('\n'.join(lines) + '\n')
    return name


def run(adapter, folder, name, **params):
    return adapter.analyze(folder, [name], adapter.clean_params(params))


# ------------------------------------------------------------------ EMG
def test_emg_sine_known_rms_frequency_and_symmetry(tmp_path):
    fs, a = 2000, 1.0
    t = np.arange(fs * 6) / fs
    left = a * np.sin(2 * np.pi * 100 * t)
    right = 0.5 * a * np.sin(2 * np.pi * 100 * t)
    name = write(tmp_path, 'e.csv', {'fs_hz': fs}, ['emg_left_mv', 'emg_right_mv'], [left, right])
    v = run(emg.ADAPTER, tmp_path, name)['sessions'][0]['values']
    assert v['emg.rms_left_mv'] == pytest.approx(a / np.sqrt(2), rel=0.01)       # sine RMS = A / sqrt(2)
    assert v['emg.rms_right_mv'] == pytest.approx(0.5 * a / np.sqrt(2), rel=0.01)
    assert v['emg.mdf_left_hz'] == pytest.approx(100, abs=2) and v['emg.mnf_left_hz'] == pytest.approx(100, abs=3)
    assert v['emg.si_rms_pct'] == pytest.approx(100 * 0.5 / 0.75, rel=0.01)     # |1 - 0.5| / 0.75
    assert v['emg.rms_mv'] is None                                               # one-column metrics stay empty


def test_emg_microvolts_mains_notch_and_input_checks(tmp_path):
    fs = 1000
    t = np.arange(fs * 5) / fs
    sig = 500 * np.sin(2 * np.pi * 120 * t) + 2000 * np.sin(2 * np.pi * 50 * t)     # µV, strong 50 Hz hum
    name = write(tmp_path, 'u.csv', {'fs_hz': fs}, ['emg_uv'], [sig])
    r = run(emg.ADAPTER, tmp_path, name)
    v = r['sessions'][0]['values']
    assert v['emg.rms_mv'] == pytest.approx(0.5 / np.sqrt(2), rel=0.05)           # hum removed by the 50 Hz notch
    assert r['sessions'][0]['quality'] == 'limited' and any('mains' in n for n in r['notes'])
    with pytest.raises(AdapterInputError, match='fs_hz'):
        write(tmp_path, 'n.csv', {}, ['emg_mv'], [sig])
        run(emg.ADAPTER, tmp_path, 'n.csv')
    with pytest.raises(AdapterInputError, match='outside'):
        write(tmp_path, 'lo.csv', {'fs_hz': 200}, ['emg_mv'], [sig])
        run(emg.ADAPTER, tmp_path, 'lo.csv')
    with pytest.raises(AdapterInputError, match='shorter'):
        write(tmp_path, 's.csv', {'fs_hz': fs}, ['emg_mv'], [sig[:1000]])
        run(emg.ADAPTER, tmp_path, 's.csv')
    with pytest.raises(AdapterInputError, match='either'):
        write(tmp_path, 'm.csv', {'fs_hz': fs}, ['emg_mv', 'emg_left_mv'], [sig, sig])
        run(emg.ADAPTER, tmp_path, 'm.csv')
    with pytest.raises(AdapterInputError, match='test_date'):
        write(tmp_path, 'd.csv', {'fs_hz': fs, 'test_date': 'YYYY-MM-DD'}, ['emg_mv'], [sig])
        run(emg.ADAPTER, tmp_path, 'd.csv')


# ------------------------------------------------------------------ EDA
def test_eda_counts_constructed_responses_and_level(tmp_path):
    fs, secs = 8, 300
    t = np.arange(fs * secs) / fs
    onsets = [20, 60, 100, 140, 180, 220, 260]
    x = 3.0 + sum(0.3 * np.clip(1 - np.exp(-np.clip(t - o, 0, None) / 0.75), 0, None) * np.exp(-np.clip(t - o, 0, None) / 4)
                  / 0.55 for o in onsets)
    name = write(tmp_path, 'eda.csv', {'fs_hz': fs, 'test_date': '2026-12-01'}, ['eda_us'], [x])
    r = run(eda.ADAPTER, tmp_path, name)
    v = r['sessions'][0]['values']
    assert v['eda.scr_per_min'] == pytest.approx(len(onsets) / 5.0)
    assert 3.0 <= v['eda.scl_us'] <= 3.3
    assert v['eda.scr_amp_us'] == pytest.approx(0.3, rel=0.25)
    assert r['sessions'][0]['date'] == '2026-12-01' and r['sessions'][0]['quality'] == 'valid'
    # a higher minimum amplitude counts fewer responses
    assert run(eda.ADAPTER, tmp_path, name, scr_min_us=0.01)['sessions'][0]['values']['eda.scr_per_min'] >= v['eda.scr_per_min']


def test_eda_refuses_bad_signals_and_reads_empatica_export(tmp_path):
    with pytest.raises(AdapterInputError, match='negative'):
        write(tmp_path, 'neg.csv', {'fs_hz': 4}, ['eda_us'], [np.full(400, -1.0)])
        run(eda.ADAPTER, tmp_path, 'neg.csv')
    with pytest.raises(AdapterInputError, match='flat'):
        write(tmp_path, 'flat.csv', {'fs_hz': 4}, ['eda_us'], [np.full(400, 2.0)])
        run(eda.ADAPTER, tmp_path, 'flat.csv')
    with pytest.raises(AdapterInputError, match='shorter'):
        write(tmp_path, 'short.csv', {'fs_hz': 4}, ['eda_us'], [np.linspace(1, 2, 100)])
        run(eda.ADAPTER, tmp_path, 'short.csv')
    body = (FIX / 'eda' / 'eda_A.csv').read_text().splitlines()
    samples = [ln for ln in body if ln and not ln.startswith('#')][1:]
    (tmp_path / 'EDA.csv').write_text('1764590400.000000\n4.000000\n' + '\n'.join(samples) + '\n')   # 2025-12-01 12:00 UTC
    r = run(eda.ADAPTER, tmp_path, 'EDA.csv')
    assert r['source']['form'] == 'Empatica single-signal export' and r['sessions'][0]['date'] == '2025-12-01'
    ref = run(eda.ADAPTER, FIX / 'eda', 'eda_A.csv')['sessions'][0]['values']
    assert r['sessions'][0]['values']['eda.scr_per_min'] == ref['eda.scr_per_min']
    assert sorter._csv('EDA.csv', (tmp_path / 'EDA.csv').read_text())[0] == ['P06/eda']


# ------------------------------------------------------------------ PPG and breathing interval maths
def test_ppg_interval_metrics_known_values_and_artifacts():
    iv = np.array([1000, 1020, 980, 1000, 250, 1010, 990, 3000, 1000], float)
    m = ppg.interval_metrics(iv)
    assert m['n_kept'] == 7                                             # 250 ms and 3000 ms excluded
    kept = iv[m['keep']]
    assert m['rate'] == pytest.approx(60000 / kept.mean())
    diffs = [20, -40, 20, -20]                                          # only pairs where both intervals are kept
    assert m['rmssd'] == pytest.approx(np.sqrt(np.mean(np.square(diffs))))
    assert m['sdnn'] == pytest.approx(np.std(kept, ddof=1))
    jump = ppg.interval_metrics(np.array([1000, 1000, 1000, 1400, 1000], float))
    assert list(jump['keep']) == [True, True, True, False, True]          # 40 % jump from the recent median


def test_breathing_interval_metrics_known_values():
    bb = np.array([5.0, 5.5, 4.5, 0.5, 5.0, 20.0, 6.0], float)
    m = breathing.interval_metrics(bb)
    kept = np.array([5.0, 5.5, 4.5, 5.0, 6.0])
    assert m['n_kept'] == 5 and m['rate'] == pytest.approx(60 / kept.mean())
    assert m['sdbb'] == pytest.approx(np.std(kept, ddof=1))
    assert m['rmssd'] == pytest.approx(np.sqrt(np.mean(np.square([0.5, -1.0]))))


def test_ppg_and_breathing_on_fixtures_match_the_generator():
    a = run(ppg.ADAPTER, FIX / 'ppg', 'ppg_A.csv')['sessions'][0]['values']
    assert a['ppg.pulse_rate_bpm'] == pytest.approx(58, abs=1.5) and 35 < a['ppg.prv_rmssd_ms'] < 75
    r = run(breathing.ADAPTER, FIX / 'breathing', 'resp_A.csv')['sessions'][0]['values']
    assert r['resp.rate_brpm'] == pytest.approx(12, abs=0.5)
    d = run(breathing.ADAPTER, FIX / 'breathing', 'resp_D.csv')['sessions'][0]['values']
    assert d['resp.rate_brpm'] > 15


def test_reader_rejects_uneven_time_and_missing_columns(tmp_path):
    (tmp_path / 'x.csv').write_text('time_s,resp\n0,1\n0.04,2\n0.2,3\n0.24,2\n')
    with pytest.raises(AdapterInputError, match='evenly'):
        biosignals.read_table((tmp_path / 'x.csv').read_text(), breathing.COLUMNS, what='Breathing', min_fs=10, max_fs=1000)
    with pytest.raises(AdapterInputError, match='Accepted columns'):
        biosignals.read_table('# fs_hz: 25\nfoo\n1\n', breathing.COLUMNS, what='Breathing', min_fs=10, max_fs=1000)
    d = biosignals.read_table('time_s,resp\n' + '\n'.join(f'{i / 25:.2f},{i % 7}' for i in range(50)), breathing.COLUMNS,
                              what='Breathing', min_fs=10, max_fs=1000)
    assert d['fs'] == pytest.approx(25)


# ------------------------------------------------------------------ wiring
PARTS = [('P01', 'ppg'), ('P01', 'breathing'), ('P03', 'emg'), ('P06', 'eda')]


def test_parts_are_registered_everywhere():
    for pid, mid in PARTS:
        assert registry.module(pid, mid)['status'] == registry.IMPLEMENTED
        assert adapters.get(pid, mid) is not None
        assert f'{pid}/{mid}' in athlete_folder.PARTS and f'{pid}/{mid}' in athlete_folder.CONDITIONS
        assert catalog.CATALOG[f'{pid}/{mid}']
        tpl = [i for i in inputs.for_module(pid, mid) if i.get('template')]
        assert tpl and inputs.template_path(tpl[0]['template']) is not None
    for pid, mid, ref in (('P05', 'ppg_ref', 'P01/ppg'), ('P05', 'breathing_ref', 'P01/breathing'), ('P09', 'emg_ref', 'P03/emg')):
        assert registry.module(pid, mid)['references'] == ref
    assert sorter._csv('x.csv', '# test_date: 2026-12-01\nemg_left_mv,emg_right_mv\n0.1,0.2\n') == (['P03/emg'], '2026-12-01', 'a surface EMG recording')
    assert sorter._csv('x.csv', 'resp\n1\n2\n')[0] == ['P01/breathing']
    assert sorter._csv('x.csv', 'ppg\n1\n2\n')[0] == ['P01/ppg']


def test_unedited_templates_are_refused(tmp_path):
    for pid, mid in PARTS:
        ad = adapters.get(pid, mid)
        tpl = inputs.template_path(next(i for i in inputs.for_module(pid, mid) if i.get('template'))['template'])
        (tmp_path / tpl.name).write_text(tpl.read_text())
        with pytest.raises(AdapterInputError):
            ad.analyze(tmp_path, [tpl.name], ad.clean_params({}))


# ------------------------------------------------------------------ shared runner, 3 baselines + 1 test
def _athlete(cli):
    team = cli.post('/api/v3/teams', json={'name': 'Biosignals'}).json()
    return cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'Athlete 021'}).json()


def _shelf(cli, ath, pid, module, role, fixture, protocol):
    s = cli.post('/api/v3/shelves', json={'athlete_id': ath['id'], 'pipeline_id': pid, 'module_id': module,
                                          'role': role, 'protocol': protocol, 'label': fixture}).json()
    r = cli.post(f'/api/v3/shelves/{s["id"]}/fixture', json={'fixture_id': fixture})
    assert r.status_code == 201 and r.json()['shelf']['status'] == 'Ready', r.text
    return s


def _run(cli, ath, pid, module):
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath['id'], 'pipeline_id': pid,
                                         'module_id': module, 'params': {}}).json()
    done = wait(cli, f'/api/v3/jobs/{job["id"]}')
    assert done['status'] == 'completed', done
    rid = done['report_ids'][0]
    return rid, {r['metric_id']: r for r in cli.get(f'/api/v3/reports/{rid}/evidence').json()['evidence']}


@pytest.mark.parametrize('pid,module,prefix,protocol,expect', [
    ('P03', 'emg', 'emg', 'vastus_lateralis_squat', {'emg.si_rms_pct': 'above_personal_range',
                                                     'emg.rms_right_mv': 'below_personal_range'}),
    ('P06', 'eda', 'eda', 'seated_rest_5min', {'eda.scr_per_min': 'above_personal_range', 'eda.scl_us': 'above_personal_range'}),
    ('P01', 'ppg', 'ppg', 'morning_rest_seated_5min', {'ppg.pulse_rate_bpm': 'above_personal_range'}),
    ('P01', 'breathing', 'resp', 'seated_rest_5min', {'resp.rate_brpm': 'above_personal_range'}),
])
def test_end_to_end_flags_against_three_baselines(cli, pid, module, prefix, protocol, expect):
    ath = _athlete(cli)
    for k in 'ABC':
        _shelf(cli, ath, pid, module, 'baseline', f'{prefix}_{k}', protocol)
    _shelf(cli, ath, pid, module, 'testing', f'{prefix}_D', protocol)
    rid, ev = _run(cli, ath, pid, module)
    for metric, flag in expect.items():
        assert ev[metric]['flag'] == flag, (metric, ev[metric])
        assert ev[metric]['baseline_n'] == 3 and ev[metric]['synthetic'] is True
        assert abs(ev[metric]['z']) >= 3
    html = cli.get(f'/api/v3/reports/{rid}/html').text
    assert 'SYNTHETIC' in html and '<svg' in html and '8. Evidence identifiers for AI' in html
    assert 'stress score' not in html.lower().replace('never turned into a stress score', '').replace('it is not a stress score', '')
