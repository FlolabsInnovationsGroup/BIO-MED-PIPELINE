"""Known answers for the fixes of the statistics review of 2026-12-13 (owner asked to fix the errors found)."""
import math

import pytest

from backend.atlas import baseline, evidence, nutrition, recovery, sprint, competition, steering, strength, vo2
from backend.atlas.baseline import MetricConfig


def _cpet(vo2_col, vco2_col, s_vo2, s_vco2):
    lines = ['# body_mass_kg: 70', f'time_s,phase,{vo2_col},{vco2_col},hr_bpm,workload_w']
    for i in range(0, 600, 5):
        v = 1200 + 6 * i                                     # mL/min
        lines.append(f'{i},exercise,{v * s_vo2},{0.9 * v * s_vco2},{100 + i / 10},{100 + i / 3}')
    return '\n'.join(lines)


@pytest.mark.parametrize('cols,s1,s2', [(('vo2_ml_min', 'vco2_ml_min'), 1, 1), (('vo2_l_min', 'vco2_l_min'), 1e-3, 1e-3),
                                        (('vo2_l_min', 'vco2_ml_min'), 1e-3, 1)])
def test_rer_is_the_same_whatever_the_vo2_unit(cols, s1, s2):
    f = vo2.cpet_features(vo2.load(_cpet(*cols, s1, s2)), 30)
    assert f['rer_peak'] == pytest.approx(0.9)            # was 900 with VO2 in L/min


def test_sleep_regularity_is_100_for_identical_nights_across_midnight():
    two = [('2026-11-01', 23 * 60, 7 * 60), ('2026-11-02', 23 * 60, 7 * 60)]
    assert recovery.sleep_regularity_index(two) == (pytest.approx(100.0), 1)      # was 91.7
    week = [(f'2026-11-0{i}', 23 * 60, 7 * 60) for i in range(1, 8)]
    assert recovery.sleep_regularity_index(week) == (pytest.approx(100.0), 6)     # was 98.6
    # one night 1 h later: 60 + 60 of 1440 minutes differ -> 200 x 1320/1440 - 100
    shifted = [('2026-11-01', 23 * 60, 7 * 60), ('2026-11-02', 0, 8 * 60)]
    assert recovery.sleep_regularity_index(shifted)[0] == pytest.approx(200 * 1320 / 1440 - 100)


def test_one_change_raises_one_flag():
    allm = {m.metric_id: m for mod in (sprint, competition, strength, nutrition) for m in mod.METRICS}
    from backend.atlas import adapters
    allm.update({m.metric_id: m for m in adapters.get('P05', 'morning_hr').metrics})
    for shown, flagged in (('sprint.avg_speed_m_s', 'sprint.time_s'), ('comp.speed_ms', 'comp.time_s'),
                           ('heart.rmssd_ms', 'heart.ln_rmssd'), ('strength.e1rm_brzycki_kg', 'strength.e1rm_epley_kg'),
                           ('diet.energy_kcal', 'diet.energy_kcal_per_kg'), ('diet.carb_g', 'diet.carb_g_per_kg'),
                           ('diet.protein_g', 'diet.protein_g_per_kg')):
        assert allm[shown].descriptive and not allm[flagged].descriptive, shown


def test_mad_of_zero_falls_back_to_mean_and_sd():
    cfg = MetricConfig('x', 'X', 'u', spread='mad')
    snap = baseline.fit(cfg, [(str(i), v, 'valid') for i, v in enumerate([10, 10, 10, 11, 13])])
    assert snap.mean == pytest.approx(10.8) and snap.sd == pytest.approx(math.sqrt(1.7)) and 'identical' in snap.method_note
    assert baseline.compare(cfg, 30, 'valid', snap)['flag'] == 'above_personal_range'    # was "no variance"


def test_better_direction_is_set_only_where_it_is_clear():
    by = {m.metric_id: m.higher_is for m in vo2.METRICS + sprint.METRICS}
    assert by['vo2.peak_ml_kg_min'] == 'better' and by['sprint.time_s'] == 'worse'
    assert by['hr.peak_bpm'] is None and by['vo2.o2_pulse_ml_beat'] is None
    assert MetricConfig('vo2.peak_ml_kg_min', 'x', 'u', higher_is='worse').higher_is == 'worse'   # an explicit value wins


def test_steering_uses_the_unit_not_percent_where_percent_means_nothing():
    word, spread, kind = steering.steadiness([1.0, -0.5, 0.8], pct_ok=False)        # air temperature in C
    assert kind == 'unit' and spread == pytest.approx(0.8145, abs=1e-4)               # was "variable, 188 %"
    assert steering.direction([-0.2, 0.3, 0.1, 0.4], pct_ok=False) == 'rising'        # +0.48 h fitted vs SD 0.26 (1 SD or more)
    assert steering.direction([0.0, 0.1, -0.1, 0.05], pct_ok=False) == 'steady'
    rows = [{'metric_id': 'brums.tmd', 'label': 'TMD', 'unit': 'points', 'value': 4.0, 'baseline': 1.0, 'baseline_low': None,
             'baseline_high': None, 'delta_pct': None, 'flag': 'within_range_higher', 'pct_meaningful': False}]
    html = steering.render({'addons': ['stat_consistency', 'stat_best_gap', 'graph_best']}, 'P06', 'checkin', rows,
                           {'brums.tmd': [('d1', 2.0), ('d2', -1.0), ('d3', 1.0)]}, {'brums.tmd': 'worse'})
    assert 'moves about 1.53 points' in html and '+5 points vs best -1' in html and '%' not in html.split('Measures')[1].split('</table>')[0].replace('% ', '')


def test_signed_numbers_must_match_the_engine_sign():
    assert evidence.unmatched_against('VO2 changed by +11.7 % from usual.', [-11.7]) == ['+11.7']
    assert evidence.unmatched_against('VO2 changed by -11.7 % from usual.', [-11.7]) == []
    assert evidence.unmatched_against('VO2 fell 11.7 % from usual.', [-11.7]) == []


def test_hrv_baseline_dated_after_the_test_is_left_out(tmp_path, monkeypatch):
    import importlib
    import sys
    import time
    from fastapi.testclient import TestClient
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    sys.modules.pop('backend.app', None)
    cli = TestClient(importlib.import_module('backend.app').app)
    team = cli.post('/api/v3/teams', json={'name': 'T'}).json()
    ath = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'A'}).json()

    def add(role, label, day, a, b):
        s = cli.post('/api/v3/shelves', json={'athlete_id': ath['id'], 'pipeline_id': 'P01', 'module_id': 'hrv', 'role': role,
                                              'protocol': 'resting', 'label': label, 'measurement_date': day}).json()
        rr = ('rr_ms\n' + '\n'.join([str(a), str(b)] * 200)).encode()          # RMSSD = |a - b|
        assert cli.post(f'/api/v3/shelves/{s["id"]}/files', files=[('uploads', ('rr.csv', rr, 'text/csv'))]).json()['shelf']['status'] == 'Ready'
        return s
    add('baseline', 'B1', '2026-11-01', 800, 850)       # RMSSD 50
    add('baseline', 'B2', '2026-11-08', 800, 860)       # RMSSD 60
    add('baseline', 'LATER', '2026-12-20', 800, 1000)   # RMSSD 200, recorded after the test
    add('testing', 'T', '2026-12-01', 800, 855)
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath['id'], 'pipeline_id': 'P01', 'module_id': 'hrv',
                                         'params': {'window_s': 0}}).json()
    for _ in range(600):
        done = cli.get(f'/api/v3/jobs/{job["id"]}').json()
        if done['status'] in ('completed', 'failed'):
            break
        time.sleep(0.05)
    assert done['status'] == 'completed', done
    ev = cli.get(f'/api/v3/reports/{done["report_ids"][0]}/evidence').json()
    row = next(r for r in ev['evidence'] if r['metric_id'] == 'hrv.rmssd_ms')
    assert row['baseline_n'] == 2 and row['baseline'] == pytest.approx(math.sqrt(50 * 60), rel=1e-6)   # geometric mean
    html = cli.get(f'/api/v3/reports/{done["report_ids"][0]}/html').text
    assert 'LATER' in html and 'dated after the test' in html
