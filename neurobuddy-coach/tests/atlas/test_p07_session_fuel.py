"""P07 session fueling and hydration (HPI-1213-14). Known answers for every calculation; SYNTHETIC data only."""
import copy
import json
import re

import pytest

from backend.atlas import nutrition, registry, session_fuel, synthetic_p07
from backend.atlas.adapter_base import AdapterInputError

from test_atlas_api import cli, wait  # noqa: F401

AD = session_fuel.ADAPTER
CARB, FLUID, SODIUM = 'diet.session_carb_per_h', 'diet.session_fluid_per_h', 'diet.session_sodium_per_h'


@pytest.fixture
def ride():
    return copy.deepcopy(synthetic_p07.session_entry('SF01', 5))


def run(e):
    return AD.values_for(AD.clean(e))


def real(e, age=27):
    return {**e, 'synthetic': False, 'age': age}


def test_known_answers_per_hour(ride):
    v, _, q = run(ride)
    assert (v[CARB], v[FLUID], v[SODIUM]) == pytest.approx((24.0, 360.0, 240.0)) and q == 'valid'


def test_timing_does_not_depend_on_the_order(ride):
    ride['entries'].reverse()
    e = AD.clean(ride)
    v, notes, _ = AD.values_for(e)
    assert [w['carb_g'] for w in e['_timing']['windows']] == [35, 15, 10]
    assert (v['diet.session_first_intake_min'], v['diet.session_longest_gap_min'], v['diet.session_pre_carb_g']) == (30, 45, 90)
    assert any('60 minutes after' in n for n in notes)


def test_sweat_loss_known_answer_and_what_it_needs(ride):
    v, _, _ = run(ride)
    assert v['sweat.loss_l'] == pytest.approx(2.1) and v['sweat.rate_l_h'] == pytest.approx(0.84)
    assert v['sweat.mass_change_pct'] == pytest.approx(-1.714, abs=1e-3)
    ride['urine_ml'] = None
    v, notes, _ = run(ride)
    assert v['sweat.loss_l'] is None and any('not estimated' in n for n in notes)


def test_blank_is_unknown_and_ten_percent_rule(ride):
    ride['entries'][2]['sodium_mg'] = None
    v, notes, _ = run(ride)
    assert v[SODIUM] is None and v[CARB] == pytest.approx(24) and any('sodium' in n and 'not zero' in n for n in notes)
    for e, g in zip(ride['entries'], (350, 35, 60, 300, 300, 15)):      # 60 g of 710 g without a value = 8.5 %
        e['grams'] = g
    assert run(ride)[0][SODIUM] == pytest.approx(400 / 2.5)
    ride['entries'][2]['grams'] = 100                                   # 100 of 750 g = 13.3 %
    assert run(ride)[0][SODIUM] is None


def test_nothing_logged_is_unknown_but_nothing_taken_is_zero(ride):
    ride['entries'] = ride['entries'][:1]
    v, notes, _ = run(ride)
    assert v[CARB] is None and any('unknown, not zero' in n for n in notes)
    assert run({**ride, 'nothing_taken': True})[0][CARB] == 0


def test_drinks_without_an_amount_make_fluid_unknown_but_gels_do_not(ride):
    assert run(ride)[0][FLUID] == pytest.approx(360)                    # the gel and the chews have no fluid value
    ride['entries'][4]['fluid_ml'] = None
    assert run(ride)[0][FLUID] is None


@pytest.mark.parametrize('change,match', [
    ({'session_kind': 'nap'}, 'Kind of session'), ({'duration_min': 0}, 'Session length'), ({'duration_min': None}, 'required'),
    ({'per_hour': {'carb_g': 40}}, 'not both'), ({'nothing_taken': True}, 'Nothing taken'), ({'entries': []}, 'Add what'),
    ({'post_mass_kg': 60}, 'more than 10 %')])
def test_bad_sessions_are_refused(ride, change, match):
    with pytest.raises(AdapterInputError, match=match):
        AD.clean({**ride, **change})


@pytest.mark.parametrize('change,match', [
    ({'carb_g': -5}, 'between'), ({'sodium_mg': 'a lot'}, 'must be a number'), ({'fluid_ml': 90000}, 'between'),
    ({'offset_min': None}, 'required'), ({'entry_type': 'pill'}, 'type must be'), ({'source_type': 'connected_app'}, 'consented connector')])
def test_bad_entries_are_refused(ride, change, match):
    ride['entries'][1].update(change)
    with pytest.raises(AdapterInputError, match=match):
        AD.clean(ride)


def test_holds_for_qualified_review(ride):
    v, notes, q = run(real(ride, 16))
    assert set(v.values()) == {None} and q == 'insufficient' and 'under 18' in notes[0]
    with pytest.raises(AdapterInputError, match='Age'):
        AD.clean(real(ride, None))
    v, notes, _ = run(real(ride))
    assert v[CARB] == pytest.approx(24) and v['sweat.loss_l'] is None and any('Sweat loss is held' in n for n in notes)
    ride['entries'][1]['entry_type'] = 'supplement'
    v, notes, _ = run(real(ride))
    assert v[CARB] is None and 'supplement' in notes[0]


def _file(cli, ath, role, e, protocol='session_endurance_ride'):
    sh = cli.post('/api/v3/shelves', json={'athlete_id': ath, 'pipeline_id': 'P07', 'module_id': 'session_fuel', 'role': role,
                                           'protocol': protocol, 'measurement_date': e['date']}).json()
    r = cli.post(f'/api/v3/shelves/{sh["id"]}/files', files=[('uploads', ('entry.json', json.dumps(e).encode(), 'application/json'))])
    assert r.status_code == 201, r.text
    return sh['id']


def _report(cli, ath):
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath, 'pipeline_id': 'P07', 'module_id': 'session_fuel', 'params': {}}).json()
    j = wait(cli, f'/api/v3/jobs/{job["id"]}', timeout=120)
    assert j['status'] == 'completed', j
    rid = j['report_ids'][0]
    return {e['metric_id']: e for e in cli.get(f'/api/v3/reports/{rid}/evidence').json()['evidence']}, cli.get(f'/api/v3/reports/{rid}/html').text


def _athlete(cli, name):
    team = cli.post('/api/v3/teams', json={'name': f'Team {name}'}).json()['id']
    return cli.post('/api/v3/athletes', json={'team_id': team, 'name': name}).json()['id']


def _series(cli, pid):
    ath = _athlete(cli, f'Synthetic {pid}')
    res = cli.post('/api/v3/datasets/atlas-synthetic-p07/series', json={'athlete_id': ath, 'module_id': 'session_fuel', 'participant': pid})
    assert res.status_code == 202, res.text
    for sh in res.json()['shelves']:
        assert wait(cli, f'/api/v3/imports/{sh["import_id"]}')['status'] == 'ready'
    return ath


def test_report_of_the_synthetic_ride(cli):
    ath = _series(cli, 'SF01')
    # other kinds of session and later sessions must not enter the reference
    other = {**synthetic_p07.session_entry('SF01', 1), 'per_hour': {'carb_g': 5, 'fluid_ml': 5, 'sodium_mg': 5}}
    _file(cli, ath, 'baseline', {**other, 'session_kind': 'endurance_run'}, 'session_endurance_run')
    _file(cli, ath, 'baseline', {**other, 'date': '2026-12-26'})
    ev, html = _report(cli, ath)
    expected = {CARB: (24, 41, -17, -41.46, -6.584, 'below_personal_range'), FLUID: (360, 510, -150, -29.41, -5.809, 'below_personal_range'),
                SODIUM: (240, 310, -70, -22.58, -2.711, 'within_range_lower')}
    for mid, (value, base, delta, pct, z, flag) in expected.items():
        r = ev[mid]
        assert (r['value'], r['baseline'], r['delta']) == pytest.approx((value, base, delta)) and r['baseline_n'] == 4
        assert r['delta_pct'] == pytest.approx(pct, abs=0.01) and r['z'] == pytest.approx(z, abs=0.001) and r['flag'] == flag
    assert ev['sweat.loss_l']['value'] == pytest.approx(2.1) and ev['sweat.loss_l']['kind'] == 'estimated'
    assert all(r['synthetic'] and r['evidence_id'] for r in ev.values())
    for i in range(1, 9):
        assert f'<h2>{i}. ' in html
    assert 'SYNTHETIC DATA.' in html and 'Not clinical advice' in html and 'rests on 4 earlier sessions' in html
    text = re.sub(r'<style.*?</style>|<[^>]+>', ' ', html, flags=re.S)
    assert not re.search(r'\b(should (eat|drink|take)|eat more|drink more|must (eat|drink)|aim for|target of)\b', text, re.I)


def test_steady_ride_is_not_flagged(cli):
    ev, _ = _report(cli, _series(cli, 'SF02'))
    assert {ev[m]['flag'] for m in (CARB, FLUID, SODIUM)} <= {'within_range', 'within_range_lower', 'within_range_higher'}


def test_real_minor_is_held_in_the_report(cli):
    ath = _athlete(cli, 'Minor')
    for k in range(1, 6):
        _file(cli, ath, 'testing' if k == 5 else 'baseline', real(synthetic_p07.session_entry('SF01', k), 16))
    ev, html = _report(cli, ath)
    assert all(r['value'] is None and r['baseline'] is None for r in ev.values())
    assert 'Held for qualified review' in html and 'under 18' in html and 'Energy gel' not in html and '24 g/h' not in html


def test_registered_and_the_daily_part_is_unchanged(cli):
    p = next(x for x in cli.get('/api/v3/pipelines').json()['pipelines'] if x['id'] == 'P07')
    m = {x['id']: x for x in p['modules']}
    assert m['session_fuel']['status'] == 'implemented' and m['session_fuel']['adapter']['entry_form'] == 'session_fuel'
    assert registry.pipeline_of('session_fuel') == 'P07' and m['hydration']['status'] == 'planned'
    assert nutrition.ADAPTER.engine_version == 'atlas-nutrition/1.0.0'
    assert not {x.metric_id for x in nutrition.METRICS} & {x.metric_id for x in session_fuel.METRICS}
