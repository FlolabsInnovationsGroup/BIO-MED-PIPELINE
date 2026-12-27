"""P04 lifts read from the description of a weight training activity (owner 2026-12-23). Known texts -> known sets; nothing
is filed before a person has checked the reading. SYNTHETIC Intervals.icu answers."""
import datetime as dt
import json

import pytest

from backend.atlas import strength
from backend.atlas.connectors import demo, lift_text
from backend.atlas.connectors.intervals import Intervals
from test_connector_autosync import _demo_env, ath, connect, db, live  # noqa: F401
from test_atlas_api import cli, wait  # noqa: F401


def got(text, unit=None):
    r = lift_text.read(text, unit)
    return {x['exercise']: [(s['load_kg'], s['reps']) for s in x['sets'] if not s['warmup']] for x in r['lifts']}


@pytest.mark.parametrize('text, want', [
    ('Squat 100 kg x 5, Bench 80 kg x 8', {'back_squat': [(100, 5)], 'bench_press': [(80, 8)]}),       # the owner's format
    ('Squat 100kg x 5 Bench 80kg x 8', {'back_squat': [(100, 5)], 'bench_press': [(80, 8)]}),
    ('squat 100 kg × 5 and bench 80 kg for 8 reps', {'back_squat': [(100, 5)], 'bench_press': [(80, 8)]}),
    ('Deadlift 3x5 @ 140kg', {'deadlift': [(140, 5)] * 3}),
    ('RDL 4 sets of 6 at 90 kg', {'romanian_deadlift': [(90, 6)] * 4}),
    ('Squat 3x5x100kg', {'back_squat': [(100, 5)] * 3}),
    ('Squat 100 kg 3x5', {'back_squat': [(100, 5)] * 3}),
    ('Squat 100 kg x 5 x 3', {'back_squat': [(100, 5)] * 3}),
    ('Squats 100 kg x 5, 5, 3', {'back_squat': [(100, 5), (100, 5), (100, 3)]}),
    ('Bench 82,5 kg x 5/5/3', {'bench_press': [(82.5, 5), (82.5, 5), (82.5, 3)]}),
    ('Squat 5x100kg, 3x110kg', {'back_squat': [(100, 5), (110, 3)]}),
    ('BENCH PRESS\nSet 1: 80 kg x 8\nSet 2: 82.5 kg x 6', {'bench_press': [(80, 8), (82.5, 6)]}),
    ('1. Squat 100kg x 5\n2. OHP 50 kg x 5', {'back_squat': [(100, 5)], 'overhead_press': [(50, 5)]}),
    ('Bench 225 lb x 5', {'bench_press': [(102.06, 5)]}),                                                 # 225 x 0.45359237
    ('Pull-ups 3x8\nDips +20 kg x 5', {'pull_up': [(0, 8)] * 3, 'dip': [(20, 5)]}),                       # added weight
    ('Incline bench 60 kg x 8', {'other_incline_bench': [(60, 8)]}),                                      # not the bench press
    ('Squat 100kg x5 (warm up 60kg x5)', {'back_squat': [(100, 5)]}),
    ('Squat 100 kg', {'back_squat': [(100, None)]}),
])
def test_known_descriptions(text, want):
    assert got(text) == want


@pytest.mark.parametrize('text', ['Squat 3x8-10 @ 100 kg', 'Squat 5x5 80%', 'Plank 3x30s', 'Ran 5 km', 'Next week squat 110 kg x 5', 'Squat 3x5',
                                  'Squat 10x10', 'Total volume 5400 kg', 'Squat 1000 kg x 5', 'Squat 100 kg x 5 failed', '100 kg x 5',
                                  'Squat 100 x 5 kg', 'Dumbbell bench 2x30kg x 8', 'BW 80 kg', 'Squat 1RM 140 kg'])
def test_what_does_not_fit_is_shown_as_not_read(text):
    r = lift_text.read(text)
    assert r['lifts'] == [] and r['unread'] == [text]


def test_a_body_weight_line_does_not_become_a_set_of_the_lift_above():
    assert got('Squat 100 kg x 5\nWeight 80 kg') == {'back_squat': [(100, 5)]}
    assert got('Pull ups bw x 8\nBW 80 kg') == {'pull_up': [(0, 8)]}


def test_units_are_never_assumed():
    r = lift_text.read('Squat 225x5')
    assert r['needs_unit'] and r['lifts'][0]['sets'][0]['load_kg'] is None and '225 (kg or lb?)' in lift_text.set_line(r['lifts'][0]['sets'])
    assert got('Squat 225x5', 'lb') == {'back_squat': [(102.06, 5)]} and got('Squat 225x5', 'kg') == {'back_squat': [(225, 5)]}
    assert got('Squat 100 kg x 5, 225x3', 'lb') == {'back_squat': [(100, 5), (102.06, 3)]}               # a typed unit wins


def test_effort_and_no_text():
    s = lambda t: lift_text.read(t)['lifts'][0]['sets'][0]['rpe']  # noqa: E731
    assert (s('Squat 100 kg x 5 @8'), s('Squat 100 kg x 5 RPE 8.5'), s('Squat 100 kg x 5 RIR 2'), s('Squat 100 kg x 5 RPE 5')) == (8, 8.5, 8, None)
    assert lift_text.read('') == {'lifts': [], 'unread': [], 'needs_unit': False} == lift_text.read('Felt good')


def test_sets_kept_by_intervals_itself():
    r = lift_text.read_sets({'exercises': [
        {'name': 'Squat (Barbell)', 'sets': [{'kg': 60, 'reps': 5, 'type': 'warmup'}, {'kg': 100, 'reps': 5, 'rpe': 8}]},
        {'name': 'Bench Press (Dumbbell)', 'implements': 2, 'sets': [{'kg': 30, 'reps': 8}]}, {'name': 'Plank', 'sets': [{'seconds': 60}]}]})
    assert [(x['exercise'], [(s['load_kg'], s['reps'], s['warmup']) for s in x['sets']]) for x in r['lifts']] == [
        ('back_squat', [(60, 5, True), (100, 5, False)]), ('other_bench_press_dumbbell', [(60, 8, False)])]
    assert len(r['unread']) == 1
    for odd in (None, [], {}, {'exercises': 'x'}, {'exercises': [None, {'name': 3, 'sets': 4}, {'name': 'Squat', 'sets': [None, {'kg': 'a'}]}]}):
        assert lift_text.read_sets(odd) is None


def test_which_activities_are_read():
    f, base = Intervals._lifts, {'id': 1, 'start_date_local': '2026-12-20T18:00:00', 'type': 'WeightTraining', 'description': 'Squat 100 kg x 5'}
    assert f(base)['date'] == '2026-12-20' and f(base)['loose'] is False and f({**base, 'type': 'Workout'})['loose'] is True
    assert f({**base, 'source': 'STRAVA'}) is None and f({**base, 'type': 'Run'}) is None and f({**base, 'description': None}) is None


# ------------------------------------------------------------------ sync -> check -> P04
def waiting(c, aid):
    return c.get(f'/api/v3/connectors/athletes/{aid}/lifts').json()['waiting']


def answer(c, aid, w, **kw):
    return c.post(f'/api/v3/connectors/athletes/{aid}/lifts', json={'provider': w['provider'], 'item_id': w['item_id'], 'digest': w['digest'], **kw})


def p04(c, aid):
    ts = c.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P04&module_id=strength').json()['trials']
    return sorted(((d['date'], d['exercise'], t['role'], d) for t in ts
                   for d in [c.get(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/file').json()]), key=lambda x: x[:2])


def resync(c, drop, monkeypatch, rows):
    monkeypatch.setattr(demo, 'intervals_lifts', lambda today=None: rows)
    with db() as con:
        con.execute('UPDATE connector_accounts SET last_sync_at=?', ((dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).isoformat(),))
    con.commit()
    c.post(f'{drop}/apps/intervals/sync', follow_redirects=False)


def lift(text, day=0, id='x'):
    d = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=day)).isoformat()
    return {'id': id, 'start_date_local': f'{d}T00:10:00', 'type': 'WeightTraining', 'name': 'Lift', 'description': text, 'synthetic': True}


def test_nothing_reaches_p04_before_the_check_then_the_report_uses_it(ath):
    c, aid, drop = ath
    connect(c, drop, 'intervals')
    ws = waiting(c, aid)
    assert len(ws) == 3 and p04(c, aid) == [] and [w['needs_unit'] for w in ws] == [False, False, True]
    html = c.get(drop).text
    assert 'Your lifts from Intervals.icu' in html and 'Squat 95 kg x 5, Bench 75 kg x 8' in html and '3 workouts to check' in html
    # the athlete answers the first on their page, the coach the others
    r = c.post(f'{drop}/lifts', data={'provider': 'intervals', 'item': ws[0]['item_id'], 'digest': ws[0]['digest'], 'answer': 'yes'})
    assert r.status_code == 200 and 'Sent to your coach: Back squat, Bench press.' in r.text and '2 workouts to check' in r.text
    assert c.post(f'{drop}/lifts', data={'provider': 'intervals', 'item': ws[0]['item_id'], 'digest': ws[0]['digest'], 'answer': 'yes'}).status_code == 409
    assert answer(c, aid, ws[1]).json()['filed'] == ['Back squat', 'Bench press']
    assert answer(c, aid, ws[2]).status_code == 409                                    # "Bench 80x8": kg or lb?
    assert answer(c, aid, ws[2], unit='kg').status_code == 200 and waiting(c, aid) == []
    rows = p04(c, aid)
    assert [(x[1], x[2]) for x in rows] == [('back_squat', 'baseline'), ('bench_press', 'baseline')] * 2 + [('back_squat', 'testing'), ('bench_press', 'testing')]
    assert [s['reps'] for s in rows[3][3]['sets']] == [8, 8, 7] and rows[0][3]['source']['checked_by'] == 'athlete'
    with db() as con:                                                                  # the free text is not kept
        assert {r[0] for r in con.execute('SELECT record FROM lift_sessions')} == {''}
    for t in c.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P04&module_id=strength').json()['trials']:   # the page's formEntry
        d = c.get(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/file').json()
        meta = d.pop('atlas_form')
        sh = c.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P04', 'module_id': 'strength', 'role': t['role'],
                                             'protocol': meta['protocol'], 'label': meta['label'], 'measurement_date': d['date']}).json()
        r = c.post(f'/api/v3/shelves/{sh["id"]}/files', files={'uploads': (t['files'][0]['filename'], json.dumps(d), 'application/json')})
        assert r.status_code == 201, r.text
        c.post(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/imported', json={'role': t['role']})
    job = c.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': aid, 'pipeline_id': 'P04', 'module_id': 'strength'})
    assert job.status_code == 202, job.text
    assert wait(c, f'/api/v3/jobs/{job.json()["id"]}')['status'] == 'completed'
    reps = [r for r in c.get('/api/v3/reports').json()['reports'] if r['pipeline_id'] == 'P04']
    assert reps and 'SYNTHETIC' in c.get(f'/api/v3/reports/{reps[0]["report_id"]}/html').text


def test_sets_give_the_expected_strength_values():
    v = strength.session_from({'exercise': 'back_squat', 'sets': [{'load_kg': 100, 'reps': 5, 'rpe': None, 'typed': '100 kg'}] * 3})['values']
    assert v['strength.top_set_kg'] == 100 and v['strength.volume_load_kg'] == 1500 and v['strength.total_reps'] == 15
    assert v['strength.e1rm_epley_kg'] == pytest.approx(116.667, abs=.001) and v['strength.e1rm_brzycki_kg'] == pytest.approx(112.5)


def test_an_edited_description_is_checked_again_and_replaces_what_is_not_imported(ath, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_lifts', lambda today=None: [lift('Squat 100 kg x 5')])
    connect(c, drop, 'intervals')
    old = waiting(c, aid)[0]
    resync(c, drop, monkeypatch, [lift('Squat 105 kg x 5')])                           # edited before the check
    assert answer(c, aid, old).status_code == 409                                      # the reading the person saw is gone
    assert answer(c, aid, waiting(c, aid)[0]).status_code == 200
    resync(c, drop, monkeypatch, [lift('Squat 105 kg x 5')])
    assert waiting(c, aid) == []                                                       # nothing twice
    resync(c, drop, monkeypatch, [lift('Squat 107.5 kg x 5')])
    w = waiting(c, aid)[0]
    assert w['changed'] and answer(c, aid, w).json() == {'filed': ['Back squat'], 'skipped': []}
    assert [x[3]['sets'][0]['load_kg'] for x in p04(c, aid)] == [107.5]
    resync(c, drop, monkeypatch, [lift('Squat 107.5 kg x 5'), lift('Squat 60 kg x 3, Deadlift 140 kg x 3', id='y')])
    assert answer(c, aid, waiting(c, aid)[0]).json() == {'filed': ['Deadlift'], 'skipped': ['Back squat']}   # same day, same lift


def test_left_out_unread_and_notes_only(ath, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_lifts', lambda today=None: [
        lift('Felt good', id='a'), lift('Squat 5x5 80%', id='b'), {**lift('Swam 20 min', id='c'), 'type': 'Workout'}, lift('Bench 80 kg x 8', id='d')])
    connect(c, drop, 'intervals')
    ws = {w['item_id']: w for w in waiting(c, aid)}
    assert set(ws) == {'b', 'd'} and ws['b']['unread'] == ['Squat 5x5 80%'] and 'could not read a lift' in c.get(drop).text
    assert answer(c, aid, ws['b']).status_code == 409 and answer(c, aid, ws['d'], use=False).status_code == 200
    assert [w['item_id'] for w in waiting(c, aid)] == ['b'] and p04(c, aid) == []


def test_another_athletes_page_cannot_answer_and_deleting_the_athlete_removes_it(ath, monkeypatch):
    c, aid, drop = ath
    connect(c, drop, 'intervals')
    w = waiting(c, aid)[0]
    team = next(t['id'] for t in c.get('/api/v3/directory').json()['teams'] if any(a['id'] == aid for a in t['athletes']))
    other = c.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Other'}).json()['id']
    assert answer(c, other, w).status_code == 409 and len(waiting(c, aid)) == 3
    assert c.delete(f'/api/v3/teams/{team}').status_code == 200
    with db() as con:
        assert con.execute('SELECT COUNT(*) FROM lift_sessions').fetchone()[0] == 0


def test_the_description_is_escaped_and_the_consent_names_it(ath, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_lifts', lambda today=None: [lift('<script>x</script> Squat 100 kg x 5')])
    assert 'the description of your weight training activities' in c.get(f'{drop}/apps/intervals').text
    connect(c, drop, 'intervals')
    html = c.get(drop).text
    assert '<script>' not in html and '&lt;script&gt;' in html
