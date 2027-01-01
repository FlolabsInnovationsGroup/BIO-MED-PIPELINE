"""Weight and reps inside a strength workout's FIT file (owner 2027-01-01). Known SYNTHETIC files -> known sets; a person checks them
before anything reaches P04, also where typed text is filed by itself."""
import base64
import datetime as dt
import json
from zoneinfo import ZoneInfo

import pytest

from backend.atlas.connectors import demo, fit_lifts, lifts, lift_text
from backend.atlas.connectors.synthetic_exports import fit_activity, fit_strength
from test_connector_autosync import _demo_env, ath, connect, db, live  # noqa: F401
from test_atlas_api import cli  # noqa: F401

UTC = ZoneInfo('UTC')
DAY = dt.datetime.combine(dt.date.today() - dt.timedelta(days=2), dt.time(9), dt.timezone.utc)
BENCH, DEADLIFT, PULL, SQUAT = 0, 8, 21, 28                       # exercise_category in the FIT profile
SETS = [(SQUAT, 6, 5, 100), 'rest', (SQUAT, 6, 5, 102.5), 'rest', (BENCH, 1, 8, 80)]
WEBHOOK = {'event': 'workout_summary', 'webhook_token': 'synthetic-wahoo-token', 'user': {'id': 60606}, 'workout_summary': {'id': 1}}


def one(sets, **kw):
    got = fit_lifts.sessions(fit_strength(DAY, sets, **kw), UTC, device='x')
    return got[0] if got else None


def read(sets, **kw):
    r = lifts.reading(one(sets, **kw))
    return {x['exercise']: [(s['load_kg'], s['reps']) for s in x['sets']] for x in r['lifts']}, r['unread']


def test_known_sets():
    assert read(SETS) == ({'back_squat': [(100, 5), (102.5, 5)], 'bench_press': [(80, 8)]}, [])
    assert read([(SQUAT, 6, 5, 102.0625)])[0] == {'back_squat': [(102.06, 5)]}                          # 225 lb, as 1/16 kg
    assert read([(PULL, 38, 8, None), (PULL, 24, 5, 10)])[0] == {'pull_up': [(0, 8), (10, 5)]}            # the added weight
    assert read([(SQUAT, 3, 5, 100)])[0] == {'back_squat': [(100, 5)]}


def test_variations_are_not_the_main_lift():
    assert set(read([(SQUAT, 0, 10, 150), (SQUAT, 8, 5, 80), (BENCH, 6, 8, 30), (DEADLIFT, 23, 6, 90)])[0]) == {
        'leg_press', 'front_squat', 'other_dumbbell_bench_press', 'romanian_deadlift'}
    assert set(read([(SQUAT, None, 5, 100)])[0]) == {'other_squat_type_not_given'}                      # could be a leg press
    assert set(read([(SQUAT, 900, 5, 100)], titles=[(SQUAT, 900, 'Tempo squat')])[0]) == {'other_tempo_squat'}


def test_what_was_not_recorded_is_never_filed_as_zero():
    got, unread = read([(SQUAT, 6, 5, 100), (SQUAT, 6, 0, 100), (SQUAT, 6, None, 100), (BENCH, 1, 8, 0), (BENCH, 1, 8, None), (None, None, 5, 60)])
    assert got == {'back_squat': [(100, 5)]} and len(unread) == 3                                       # squat, bench, without a name
    for sets in ([], ['rest'], [(SQUAT, 6, 0, None)]):
        s = one(sets)
        assert s['empty'] and not lifts.worth_keeping({**s, 'strength': None}) and lift_text.read_sets(s['strength']) is None


def test_the_day_is_the_athletes_and_a_run_is_no_strength_workout():
    late = dt.datetime(2026, 12, 30, 23, 30, tzinfo=dt.timezone.utc)
    assert fit_lifts.sessions(fit_strength(late, SETS, utc_offset_s=3600), UTC, device='x')[0]['date'] == '2026-12-31'
    assert fit_lifts.sessions(fit_activity('running', DAY, 1800, 5000, 150), UTC, device='x') == []
    assert fit_lifts.sessions(b'no fit file', UTC, device='x') == []


def waiting(c, aid):
    return c.get(f'/api/v3/connectors/athletes/{aid}/lifts').json()['waiting']


def p04(aid):
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM athlete_inbox WHERE athlete_id=? AND pipeline_id='P04' AND deleted_at IS NULL", (aid,)).fetchone()[0]


@pytest.mark.parametrize('form', ['0', '1'])
def test_file_added_by_the_athlete_waits_for_a_person(ath, monkeypatch, form):  # noqa: F811
    c, aid, drop = ath
    monkeypatch.setenv('ATLAS_ATHLETE_FORM', form)
    send = lambda sets, name: c.post(f'{drop}/auto', files=[('upload', (name, fit_strength(DAY, sets), 'application/octet-stream'))])  # noqa: E731
    r = send(SETS, 'SYNTHETIC_strength.fit')
    assert r.status_code == 201 and '1 strength workout, waiting for your check' in r.text
    send(SETS, 'SYNTHETIC_again.fit')
    w, = waiting(c, aid)
    assert w['synthetic'] and [(x['exercise'], x['line']) for x in w['lifts']] == [
        ('back_squat', '1 set of 5 reps with 100 kg; 1 set of 5 reps with 102.5 kg'), ('bench_press', '1 set of 8 reps with 80 kg')]
    assert p04(aid) == 0 and lifts.FILE_WRONG in c.get(drop).text
    r = c.post(f'{drop}/lifts', data={'provider': w['provider'], 'item': w['item_id'], 'digest': w['digest'], 'answer': 'yes'})
    assert r.status_code == 200 and p04(aid) == 2 and waiting(c, aid) == []


def test_file_without_weights_says_so(ath):  # noqa: F811
    c, aid, drop = ath
    r = c.post(f'{drop}/auto', files=[('upload', ('SYNTHETIC_strength.fit', fit_strength(DAY, [(SQUAT, 6, 5, None)]), 'application/octet-stream'))])
    assert 'Not received' in r.text and 'holds no exercise with its weight' in r.text and 'Intervals.icu' in r.text and waiting(c, aid) == []


@pytest.mark.parametrize('sets', [SETS, []])
def test_wahoo_strength_workout(ath, monkeypatch, sets):  # noqa: F811
    c, aid, drop = ath
    monkeypatch.setenv('ATLAS_WAHOO_WEBHOOK_TOKEN', 'synthetic-wahoo-token')
    monkeypatch.setenv('ATLAS_ATHLETE_FORM', '0')
    real_list, real_answer = demo.wahoo_workouts, demo.transport

    def more(today=None):
        d = real_list(today)
        d['workouts'].insert(0, {'id': 7777, 'starts': DAY.isoformat(), 'name': 'Gym', 'workout_type_id': 0, 'synthetic': True,
                                 'workout_summary': {'file': {'url': 'https://cdn.wahooligan.com/syn/7777.fit'}}})
        d['total'] += 1
        return d

    def transport(pid):
        import httpx
        t = real_answer(pid)
        return httpx.MockTransport(lambda r: httpx.Response(200, content=fit_strength(DAY, sets)) if '7777.fit' in str(r.url) else t.handle_request(r))
    monkeypatch.setattr(demo, 'wahoo_workouts', more)
    monkeypatch.setattr(demo, 'transport', transport)
    connect(c, drop, 'wahoo')
    with db() as con:
        err, at = con.execute("SELECT last_error, last_sync_at FROM connector_accounts WHERE provider='wahoo'").fetchone()
    assert at and live(c, aid, 'wahoo')['counts']['activity'] == len(real_list()['workouts'])
    if sets:
        w, = waiting(c, aid)
        assert w['provider'] == 'wahoo' and w['name'] == 'Gym' and len(w['lifts']) == 2 and not err and p04(aid) == 0
        assert c.post('/api/v3/connectors/wahoo/webhook', json=WEBHOOK).status_code == 200 and len(waiting(c, aid)) == 1
    else:
        assert waiting(c, aid) == [] and 'holds no exercise with its weight' in err


def test_coros_strength_file():
    from test_connector_coros import T, TODAY, make, wire, text
    blob = base64.b64encode(fit_strength(DAY, SETS)).decode()
    listed = {**text('(1 records)'), 'structuredContent': {'records': [{'labelId': 'syn1', 'sportType': 402, 'date': DAY.date().isoformat()}]}}
    p, _ = make(handler=wire({'querySportRecords': lambda a: listed,
                              'downloadActivityFitFiles': lambda a: {'content': [{'type': 'resource', 'resource': {'blob': blob}}]}}))
    p.owner = 'acc'
    assert p.list_items(T, 'activity', TODAY, TODAY) == []
    s, = p.lift_sessions(T, TODAY, TODAY)
    assert s['id'] == 'coros-syn1' and s['synthetic'] and len(lifts.reading(s)['lifts']) == 2
    assert json.dumps(s)                                                                                # it is sealed as JSON
