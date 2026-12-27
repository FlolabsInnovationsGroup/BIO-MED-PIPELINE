"""P03 training form for lifting, cycling and swimming (owner 2026-12-11): one engine shared with P11 competition."""
import json

import numpy as np
import pytest

from backend.atlas import competition as comp, gait, registry, sport_form, synthetic_p11 as sp, training_form as tf
from backend.atlas.adapter_base import AdapterInputError

from test_atlas_api import cli, wait  # noqa: F401 (cli is a fixture)

PARTS = {'lifting': ('MS01lift', tf.LIFTING), 'cycling': ('MS01cyc', tf.CYCLING), 'swimming': ('MS01swim', tf.SWIMMING)}


def _clip(tmp_path, pid, k):
    p = tmp_path / f'{pid}-{k}.csv'
    p.write_text(sp.multi_pose_csv(pid, k))
    return p


def test_p03_has_the_four_sports_and_p11_keeps_its_event():
    p03 = next(p for p in registry.PIPELINES if p['id'] == 'P03')
    assert [m['id'] for m in p03['modules']] == ['gait', 'lifting', 'cycling', 'swimming', 'emg']   # EMG added 2026-12-14
    assert all(m['status'] == registry.IMPLEMENTED for m in p03['modules'])
    for mid in ('lifting', 'cycling', 'swimming', 'gait'):
        assert registry.pipeline_of(mid) == 'P03'
    assert registry.pipeline_of('event') == 'P11'


@pytest.mark.parametrize('part', ['lifting', 'cycling', 'swimming'])
def test_known_answers_from_the_synthetic_generator(tmp_path, part):
    """The generator builds each clip from a known angle or rhythm; P03 must read it back."""
    pid, ad = PARTS[part]
    a = sp.MULTI[pid]
    for k in (1, 5):
        path = _clip(tmp_path, pid, k)
        res = ad.analyze(tmp_path, [path.name], ad.clean_params({}))
        v = res['sessions'][0]['values']
        if part == 'cycling':
            assert v['vid.cyc_knee_bdc_deg'] == pytest.approx(a['bdc'][k - 1], abs=2.5)
        elif part == 'lifting':
            assert v['vid.lift_knee_max_deg'] == pytest.approx(a['depth'][k - 1], abs=2.5)
        else:
            assert v['vid.swim_stroke_rate_cpm'] == pytest.approx(a['spm'][k - 1], abs=0.5)
        assert set(v) == {m.metric_id for m in ad.metrics}
        path.unlink()


@pytest.mark.parametrize('part', ['lifting', 'cycling', 'swimming'])
def test_training_and_competition_measure_a_clip_identically(tmp_path, part):
    """P03 (training) and P11 (competition) share sport_form: the same clip gives the same video values."""
    pid, ad = PARTS[part]
    clip = _clip(tmp_path, pid, 2)
    p03 = ad.analyze(tmp_path, [clip.name], ad.clean_params({}))['sessions'][0]['values']
    entry = dict(sp._multi_entry(pid, 2))
    (tmp_path / 'entry.json').write_text(json.dumps(entry))
    p11 = comp.ADAPTER.analyze(tmp_path, ['entry.json', clip.name], comp.ADAPTER.clean_params({}))['sessions'][0]['values']
    for mid, val in p03.items():
        if mid.startswith('vid.'):        # video values; typed swim values are checked in the swim tests below
            assert p11[mid] == pytest.approx(val, abs=1e-9), mid


def test_swimming_refuses_rather_than_guesses(tmp_path):
    tr = gait.parse_pose_csv(sp.multi_pose_csv('MS01swim', 1))
    for k in ('left_wrist', 'right_wrist'):
        tr['vis'][k][:] = 0.1
    with pytest.raises(AdapterInputError, match='arm'):
        sport_form.movement(tr, 'swimming')
    with pytest.raises(AdapterInputError, match='No movement model'):
        sport_form.movement(tr, 'rowing')


def test_swimming_training_series_flags_the_test_at_3_sd(cli, tmp_path):
    """4 baseline clips (47.5-48.2 cycles/min) and 1 test clip (53.5): far beyond +3 SD, flagged above."""
    team = cli.post('/api/v3/teams', json={'name': 'P03 swim'}).json()['id']
    ath = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'Synthetic MS01'}).json()['id']
    for k in range(1, 6):
        role = 'testing' if k == 5 else 'baseline'
        s = cli.post('/api/v3/shelves', json={'athlete_id': ath, 'pipeline_id': 'P03', 'module_id': 'swimming', 'role': role,
                                              'protocol': 'freestyle_100m', 'label': f'swim {k}',
                                              'measurement_date': f'2026-09-{k + 1:02d}'}).json()
        r = cli.post(f'/api/v3/shelves/{s["id"]}/files',
                     files=[('uploads', (f'swim{k}.csv', sp.multi_pose_csv('MS01swim', k).encode(), 'text/csv'))])
        assert r.status_code == 201, r.text
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath, 'pipeline_id': 'P03', 'module_id': 'swimming',
                                         'params': {'protocol': 'freestyle_100m'}}).json()
    j = wait(cli, f'/api/v3/jobs/{job["id"]}', timeout=120)
    assert j['status'] == 'completed', j
    ev = {e['metric_id']: e for e in cli.get(f'/api/v3/reports/{j["report_ids"][0]}/evidence').json()['evidence']}
    assert ev['vid.swim_stroke_rate_cpm']['value'] == pytest.approx(53.5, abs=0.5)
    assert ev['vid.swim_stroke_rate_cpm']['flag'] == 'above_personal_range'


def test_swim_speed_and_distance_per_cycle_known_answer():
    """100 m in 62.5 s = 1.6 m/s; at 48 cycles/min (0.8 per s) that is 2.0 m per cycle (Craig & Pendergast 1979)."""
    v, notes = sport_form.swim_typed(100, 62.5, 48.0)
    assert v['swim.speed_ms'] == pytest.approx(1.6) and v['swim.dist_per_cycle_m'] == pytest.approx(2.0)
    assert 'push-offs and turns' in notes[0]
    v, notes = sport_form.swim_typed(None, 62.5, 48.0)          # nothing typed: nothing guessed
    assert v == {'swim.speed_ms': None, 'swim.dist_per_cycle_m': None} and notes == []
    v, _ = sport_form.swim_typed(100, 62.5, None)              # no stroke rate: speed only
    assert v['swim.speed_ms'] == pytest.approx(1.6) and v['swim.dist_per_cycle_m'] is None


def _swim_entry(k, **over):
    a = sp.MULTI['MS01swim']
    return {'atlas_entry': 'p03.swim/1', 'date': f'2026-09-{k + 1:02d}', 'stroke': 'freestyle', 'pool': '25m_pool',
            'distance_m': 100, 'time_s': a['times'][k - 1], 'synthetic': True, **over}


def test_p03_swim_entry_with_video(tmp_path):
    clip = _clip(tmp_path, 'MS01swim', 5)
    (tmp_path / 'swim.json').write_text(json.dumps(_swim_entry(5)))
    a = tf.SWIMMING.analyze(tmp_path, ['swim.json', clip.name], tf.SWIMMING.clean_params({}))
    v = a['sessions'][0]['values']
    rate = v['vid.swim_stroke_rate_cpm']
    assert v['swim.speed_ms'] == pytest.approx(100 / 61.3)
    assert v['swim.dist_per_cycle_m'] == pytest.approx(100 / 61.3 / (rate / 60))
    assert v['swim.dist_per_cycle_m'] == pytest.approx(1.83, abs=0.02)
    assert a['sessions'][0]['date'] == '2026-09-06'
    with pytest.raises(AdapterInputError, match='stroke'):
        tf.SWIMMING.clean(_swim_entry(1, stroke='doggy'))
    # video only: stroke rate, no speed
    a = tf.SWIMMING.analyze(tmp_path, [clip.name], tf.SWIMMING.clean_params({}))
    assert a['sessions'][0]['values']['swim.speed_ms'] is None and 'only the stroke rate' in a['notes'][-1]


def test_p11_swimming_uses_the_same_distance_per_cycle(tmp_path):
    clip = _clip(tmp_path, 'MS01swim', 2)
    (tmp_path / 'entry.json').write_text(json.dumps(sp._multi_entry('MS01swim', 2)))
    p11 = comp.ADAPTER.analyze(tmp_path, ['entry.json', clip.name], comp.ADAPTER.clean_params({}))['sessions'][0]['values']
    (tmp_path / 'entry.json').unlink()
    (tmp_path / 'swim.json').write_text(json.dumps(_swim_entry(2)))
    p03 = tf.SWIMMING.analyze(tmp_path, ['swim.json', clip.name], tf.SWIMMING.clean_params({}))['sessions'][0]['values']
    assert p11['swim.dist_per_cycle_m'] == pytest.approx(p03['swim.dist_per_cycle_m'])
    assert p11['comp.speed_ms'] == pytest.approx(p03['swim.speed_ms'])


def test_typed_swim_series_flags_shorter_strokes(cli):
    """Same 100 m time, +5 cycles/min on the test day: distance per cycle falls far below the baseline (-3 SD or more)."""
    team = cli.post('/api/v3/teams', json={'name': 'P03 swim typed'}).json()['id']
    ath = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'Synthetic MS01'}).json()['id']
    for k in range(1, 6):
        s = cli.post('/api/v3/shelves', json={'athlete_id': ath, 'pipeline_id': 'P03', 'module_id': 'swimming',
                                              'role': 'testing' if k == 5 else 'baseline', 'protocol': 'freestyle_100m_25m_pool',
                                              'label': f'swim {k}', 'measurement_date': f'2026-09-{k + 1:02d}'}).json()
        r = cli.post(f'/api/v3/shelves/{s["id"]}/files', files=[
            ('uploads', (f'swim_entry_{k}.json', json.dumps(_swim_entry(k)).encode(), 'application/json')),
            ('uploads', (f'swim{k}.csv', sp.multi_pose_csv('MS01swim', k).encode(), 'text/csv'))])
        assert r.status_code == 201, r.text
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath, 'pipeline_id': 'P03', 'module_id': 'swimming',
                                         'params': {}}).json()
    j = wait(cli, f'/api/v3/jobs/{job["id"]}', timeout=120)
    assert j['status'] == 'completed', j
    ev = {e['metric_id']: e for e in cli.get(f'/api/v3/reports/{j["report_ids"][0]}/evidence').json()['evidence']}
    assert ev['swim.dist_per_cycle_m']['flag'] == 'below_personal_range'
    assert ev['swim.speed_ms']['flag'].startswith('within')
    html = cli.get(f'/api/v3/reports/{j["report_ids"][0]}/html').text
    assert 'Distance per stroke cycle' in html and 'freestyle, 100 m in 61.3 s, 25m pool' in html


@pytest.mark.parametrize('part,far', [(p, f) for p in ('lifting', 'cycling') for f in ('left', 'right')])
def test_one_side_and_no_feet_are_enough_for_joint_angles(tmp_path, part, far):
    """From the side the near leg hides the far one, and plates or a pedal hide the feet: the known angle is still read back."""
    pid, ad = PARTS[part]
    a, k = sp.MULTI[pid], 1
    track = gait.parse_pose_csv(_clip(tmp_path, pid, k).read_text())
    near = 'right' if far == 'left' else 'left'
    for p in ('shoulder', 'hip', 'knee', 'ankle', 'heel', 'foot_index'):
        track['xy'][f'{near}_{p}'], track['vis'][f'{near}_{p}'] = track['xy'][f'left_{p}'].copy(), track['vis'][f'left_{p}'].copy()
    for p in ('shoulder', 'hip', 'knee', 'ankle', 'heel', 'foot_index'):
        track['xy'][f'{far}_{p}'] = track['xy'][f'{far}_{p}'] + 400
        track['vis'][f'{far}_{p}'] = np.full(len(track['t']), 0.2)
    for p in ('heel', 'foot_index'):
        track['vis'][f'{near}_{p}'] = np.full(len(track['t']), 0.2)
    v, notes = sport_form.angles_from_track(track, part)
    assert f'{near} side' in notes[0]
    if part == 'cycling':
        assert v['vid.cyc_knee_bdc_deg'] == pytest.approx(a['bdc'][k - 1], abs=2.5)
    else:
        assert v['vid.lift_knee_max_deg'] == pytest.approx(a['depth'][k - 1], abs=2.5) and all(np.isfinite(x) for x in v.values())


@pytest.mark.parametrize('turn', [1, -1])
@pytest.mark.parametrize('feet', [True, False])
def test_the_hip_bends_the_right_way_when_the_face_is_hidden(tmp_path, turn, feet):
    track = gait.parse_pose_csv(_clip(tmp_path, 'MS01lift', 1).read_text())
    want = sport_form.angles_from_track(track, 'lifting')[0]['vid.lift_hip_max_deg']
    for k in track['xy']:
        track['xy'][k] = track['xy'][k] * [turn, 1]
    low = np.full(len(track['t']), 0.2)
    for k in ['nose'] + ([] if feet else ['left_heel', 'right_heel', 'left_foot_index', 'right_foot_index']):
        track['vis'][k] = low
    assert want > 60 and sport_form.angles_from_track(track, 'lifting')[0]['vid.lift_hip_max_deg'] == pytest.approx(want, abs=1)
