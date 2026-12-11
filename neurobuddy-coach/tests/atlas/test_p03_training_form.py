"""P03 training form for lifting, cycling and swimming (owner 2026-12-11): one engine shared with P11 competition."""
import json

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
    assert [m['id'] for m in p03['modules']] == ['gait', 'lifting', 'cycling', 'swimming']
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
