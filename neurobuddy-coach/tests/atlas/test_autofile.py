"""What athletes send goes into the pipelines by itself (owner 2026-12-27), connectors/autofile.py. All data SYNTHETIC."""
import datetime as dt
import time

import numpy as np
import pytest

from backend.atlas import gait
from backend.atlas.connectors import autofile, start_align

import test_auto_weather
from test_atlas_api import cli  # noqa: F401
from test_auto_weather import ath, wx  # noqa: F401
from test_connector_autosync import _demo_env  # noqa: F401
from test_video_pairing import db, world  # noqa: F401


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE_WAIT_S', '0')
    monkeypatch.setenv('ATLAS_AUTO_GUESS', '0')                              # what is uncertain waits; test_no_waiting.py has it on


@pytest.fixture()
def film(tmp_path):
    """A real, tiny video without a person in it. SYNTHETIC."""
    import cv2
    p = tmp_path / 'film.mp4'
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*'mp4v'), 30, (64, 64))
    for i in range(30 * 12):
        w.write(np.full((64, 64, 3), i % 255, np.uint8))
    w.release()
    return p.read_bytes()


def look(w):
    """The coach's list, without the demo's food days (P07), which every connected Intervals.icu demo account brings."""
    got = w.c.get(f'/api/v3/connectors/athletes/{w.aid}/filings').json()
    return {k: [x for x in v if not x.get('part', '').startswith('P07')] if isinstance(v, list) else v for k, v in got.items()}


def idle(w):
    for _ in range(300):
        with db() as con:
            if not con.execute("SELECT 1 FROM atlas_jobs WHERE status IN ('queued','running','generating_report')").fetchone():
                return
        time.sleep(0.1)


def change(w, fid, **body):
    idle(w)                                                                # a session that is being analysed cannot be taken out
    return w.c.post(f'/api/v3/connectors/athletes/{w.aid}/filings/{fid}', json=body)


def shelves(w, module=None):
    return [s for s in w.c.get('/api/v3/shelves', params={'athlete_id': w.aid}).json()['shelves'] if s['module_id'] == module or module is None and s['pipeline_id'] != 'P07']


def jobs(w):
    with db() as con:
        return [tuple(r) for r in con.execute('SELECT mode, module_id, test_shelf_id, target_id FROM atlas_jobs WHERE athlete_id=? AND pipeline_id<>? ORDER BY created_at', (w.aid, 'P07'))]


def rr(day, name='rr', mean=900):
    r = np.random.default_rng(int(day.replace('-', '')))
    return f'SYNTHETIC_{name}_{day}.csv', ('rr_ms\n' + '\n'.join(str(int(x)) for x in r.normal(mean, 30, 400))).encode()


def send(w, *files, part='P01/hrv'):
    for name, data in files:
        r = w.c.post(f'{w.drop}/{part}', files={'upload': (name, data)}, follow_redirects=False)
        assert r.status_code in (200, 201, 303), r.text[:500]


def film_clip(w, film, name, day=None):
    w.clips.append({'.tag': 'file', 'id': f'id:{name}', 'name': name, 'content_hash': name, 'client_modified': '2026-01-01T00:00:00Z', '_bytes': film + name.encode()})


def test_workouts_of_an_app_go_in_when_the_asked_number_is_there_then_each_new_one_is_a_test(world):
    for k in range(3):
        world.run(f'r{k}', days=k - 2, distance=5000, title='Easy')
    world.connect('intervals')
    assert shelves(world, 'event') == []
    got = look(world)
    assert got['filed'] == [] and [(x['name'], x['have'], x['need']) for x in got['collecting']] == [('5 km run', 3, 4)]
    world.run('r3', days=1, distance=5000, title='Easy')
    world.check('intervals')
    assert [s['role'] for s in sorted(shelves(world, 'event'), key=lambda s: s['measurement_date'])] == ['baseline'] * 3 + ['testing']
    assert len(jobs(world)) == 1
    for _ in range(2):                                                     # looking again files nothing twice
        world.check('intervals')
    assert len(shelves(world, 'event')) == 4
    world.run('r4', days=2, distance=5000, title='Easy')
    world.run('r5', days=2, distance=10000, title='Long')                 # another event waits for its own series
    world.check('intervals')
    roles = [(s['measurement_date'], s['role']) for s in sorted(shelves(world, 'event'), key=lambda s: s['measurement_date'])]
    assert [r for _, r in roles] == ['baseline'] * 3 + ['testing'] * 2 and len({s['protocol'] for s in shelves(world, 'event')}) == 1
    assert look(world)['waiting'] == []


def test_a_taken_out_workout_stays_out_until_a_person_files_it_with_the_right_role(world):
    for k in range(4):
        world.run(f'r{k}', days=k - 6, distance=5000, title='Easy')
    world.connect('intervals')
    test = next(x for x in look(world)['filed'] if x['role'] == 'testing')
    assert change(world, test['id'], action='undo').status_code == 200
    world.check('intervals')
    assert len(shelves(world, 'event')) == 3 and [x['state'] for x in look(world)['out']] == ['undone']
    assert change(world, test['id'], action='undo').status_code == 409
    assert change(world, test['id'], action='file', role='baseline').status_code == 200
    assert [s['role'] for s in shelves(world, 'event')] == ['baseline'] * 4 and look(world)['out'] == []
    assert change(world, test['id'], action='file', role='testing').status_code == 200                 # straight from one role to the other
    assert sorted(s['role'] for s in shelves(world, 'event')) == ['baseline'] * 3 + ['testing']


def test_only_the_plan_or_two_baselines_decide_and_days_are_not_filed_twice():
    class I:
        def __init__(self, date):
            self.date = date
    new = [(I(f'2026-01-0{k}'), None) for k in range(1, 8)]
    def pick(s, by_person, _p=autofile.AutoFile._pick):
        return _p({'begun': False, 'tests': 0, **s}, by_person)
    got = pick({'baselines': 0, 'need': 3, 'new': new, 'last': ''}, False)
    assert [(i.date[-1], role[0]) for i, _, role in got] == [('4', 'b'), ('5', 'b'), ('6', 'b'), ('7', 't')]
    assert pick({'baselines': 0, 'need': 3, 'new': new[:3], 'last': ''}, False) == []
    assert [r for *_, r in pick({'baselines': 0, 'need': 3, 'new': new[:3], 'last': ''}, True)] == ['baseline', 'baseline', 'testing']
    assert pick({'baselines': 0, 'need': 3, 'new': new[:2], 'last': ''}, True) == []
    assert [(i.date[-1], r) for i, _, r in pick({'baselines': 3, 'need': 3, 'new': new, 'last': '2026-01-05', 'begun': True}, False)] == [('6', 'testing'), ('7', 'testing')]
    # a history that was on file before: only the newest is a test, not one test per old session
    assert [(i.date[-1], r) for i, _, r in pick({'baselines': 3, 'need': 3, 'new': new, 'last': '2026-01-01'}, False)] == [('7', 'testing')]
    # never a test older than what is on file, and a round a coach changed is not filled up again by itself
    assert pick({'baselines': 1, 'need': 3, 'new': new, 'last': '2026-02-01'}, False) == []
    assert pick({'baselines': 1, 'need': 3, 'new': new, 'last': '2026-01-05', 'begun': True}, False) == []


def test_files_go_in_as_baselines_and_test_and_the_test_is_analysed(world):
    days = [(world.day - dt.timedelta(days=k)).isoformat() for k in (3, 2, 1)]
    for d in days:
        r = world.c.post(f'{world.drop}/auto', files={'upload': rr(d)}, follow_redirects=False)
        assert r.status_code in (200, 201), r.text[:300]
    got = look(world)
    assert sorted(x['role'] for x in got['filed']) == ['baseline', 'baseline', 'testing'] and got['waiting'] == []
    assert len(shelves(world, 'hrv')) == 3 and all(t['imported_at'] for t in world.trials())
    assert [j[:2] for j in jobs(world)] == [('athlete', 'hrv')]


def test_a_refused_file_is_not_tried_again_and_says_why(world):
    world.c.post(f'{world.drop}/P01/hrv', files={'upload': ('SYNTHETIC_rr_2026-01-05.csv', b'rr_ms\nhello\n')}, follow_redirects=False)
    out = look(world)['out']
    if not out:
        pytest.skip('the page refused the file already')
    assert out[0]['state'] == 'failed' and 'nothing was added' in out[0]['note'] and shelves(world) == []


def test_nothing_is_filed_for_an_athlete_on_hold_or_when_switched_off(world, monkeypatch):
    from backend.atlas import age_gate
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    world.c.post(f'{world.drop}/auto', files={'upload': rr('2026-01-05')}, follow_redirects=False)
    assert look(world)['on'] is False and shelves(world) == []
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    monkeypatch.setattr(age_gate, 'held', lambda db, aid: 'On hold.')
    assert look(world)['held'] == 'On hold.' or shelves(world) == []


def test_a_video_waits_for_its_answer_then_goes_in_with_the_start_of_the_exercise(world, film, monkeypatch):
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'found', 'start_s': 4.6, 'end_s': 11.0, 'count': 20, 'why': None, 'read_s': 12.0})
    asked = []

    def pose(path, model='full', max_seconds=20, start_s=0.0, **k):
        asked.append((start_s, max_seconds))
        raise gait.AdapterInputError('SYNTHETIC: no body here') if hasattr(gait, 'AdapterInputError') else ValueError('SYNTHETIC')
    monkeypatch.setattr(gait, 'video_landmarks', pose)
    day = world.day.isoformat()
    world.run('i1', title='Morning run')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {day}.mp4')
    world.connect('dropbox')
    got = look(world)
    assert shelves(world) == [] and got['waiting'][0]['person'] and 'which workout' in got['waiting'][0]['why']
    pid = world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs').json()['videos'][0]
    world.answer(pid['id'], 'confirm', pid['workout']['id'])
    s = shelves(world, 'gait')
    assert len(s) == 1 and s[0]['role'] == 'baseline' and s[0]['provenance']['exercise_start_s'] == 4
    assert jobs(world) == [('single', 'gait', None, s[0]['id'])]            # a first clip is analysed on its own, for the digital twin
    for _ in range(100):
        if asked:
            break
        time.sleep(0.1)
    assert asked == [(4.0, 7.0)]                                            # from the start to the stop of the run
    assert look(world)['filed'][0]['source'] == 'Dropbox'


def test_a_video_without_a_workout_waits_only_for_athletes_with_a_watch(world, film, monkeypatch):
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'none', 'why': 'x'})
    world.connect('intervals')
    film_clip(world, film, 'SYNTHETIC treadmill run 2026-01-05.mp4')
    world.connect('dropbox')
    assert shelves(world) == [] and 'No workout' in look(world)['waiting'][0]['why']
    r = world.c.post(f'/api/v3/connectors/athletes/{world.aid}/filings/now').json()                    # the coach says: now
    assert [x['pipeline_id'] for x in r['now']] == ['P03'] and r['refused'] == [] and len(shelves(world)) == 1


def test_a_lift_needs_a_named_exercise(world, film, monkeypatch):
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'none', 'why': 'x'})
    day = (world.day + dt.timedelta(days=1)).isoformat()
    world.run('l1', days=1, kind='WeightTraining', title='Evening')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC lift {day}.mp4')
    world.connect('dropbox')
    v = world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs').json()['videos'][0]
    world.answer(v['id'], 'confirm', v['workout']['id'])
    assert shelves(world) == [] and 'which lift' in look(world)['waiting'][0]['why']
    world.rows[0].update(name='Back squat')
    world.check('intervals')
    assert [s['protocol'] for s in shelves(world, 'lifting')] == ['lift_back_squat']


def test_deleting_the_athlete_deletes_the_list(world):
    for d in ('2026-01-05', '2026-01-06'):
        world.c.post(f'{world.drop}/auto', files={'upload': rr(d)}, follow_redirects=False)
    assert look(world)['filed']
    assert world.c.delete(f'/api/v3/athletes/{world.aid}').status_code == 200
    with db() as con:
        assert con.execute('SELECT COUNT(*) FROM connector_filings').fetchone()[0] == 0


def test_another_athlete_cannot_change_it(world):
    world.c.post(f'{world.drop}/auto', files={'upload': rr('2026-01-05')}, follow_redirects=False)
    fid = look(world)['filed'][0]['id']
    with db() as con:
        team = con.execute('SELECT team_id FROM athletes WHERE id=?', (world.aid,)).fetchone()[0]
    other = world.c.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Other'}).json()['id']
    assert world.c.post(f'/api/v3/connectors/athletes/{other}/filings/{fid}', json={'action': 'undo'}).status_code == 404
    assert world.c.get(f'/api/v3/connectors/athletes/{other}/filings').json()['filed'] == []


def test_the_import_button_files_and_analyses_also_where_filing_by_itself_is_off(world, monkeypatch):
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    for k in range(3):
        world.run(f'r{k}', days=k - 2, distance=5000, title='Easy')
    world.connect('intervals')
    assert look(world)['filed'] == []
    got = world.c.post(f'/api/v3/connectors/athletes/{world.aid}/filings/now').json()
    # a shorter series than the usual three baselines is enough when the coach asks
    assert sorted(x['role'] for x in got['now'] if x['pipeline_id'] == 'P11') == ['baseline', 'baseline', 'testing']
    assert [j[:2] for j in jobs(world)] == [('athlete', 'event')]


def test_an_eeg_recording_goes_to_its_own_library(world, monkeypatch):
    import backend.app as app
    monkeypatch.setattr(app, '_run_job', lambda key: None)
    raw = b'0       ' + b' ' * 5000
    for name in ('SYNTHETIC rest.edf', 'SYNTHETIC rest again.edf'):        # sent twice under two names: one recording
        r = world.c.post(f'{world.drop}/P02/eeg', files={'upload': (name, raw)}, follow_redirects=False)
        assert r.status_code in (200, 201), r.text[:300]
    lib = [a for t in world.c.get('/api/v2/library').json()['teams'] for a in t['athletes'] if a['id'] == world.aid][0]
    assert [x['source_name'] for x in lib['recordings']] == ['SYNTHETIC rest.edf']
    x = look(world)['filed'][0]
    assert x['part'].startswith('P02') and change(world, x['id'], action='undo').status_code == 200
    lib = [a for t in world.c.get('/api/v2/library').json()['teams'] for a in t['athletes'] if a['id'] == world.aid][0]
    assert lib['recordings'] == []


def filed_by_drop(w, *days):
    for d in days:
        assert w.c.post(f'{w.drop}/auto', files={'upload': rr(d)}, follow_redirects=False).status_code in (200, 201)


def test_a_stop_while_filing_files_nothing_twice_and_loses_nothing(world):
    filed_by_drop(world, '2026-01-05')
    with db() as con:                                                      # stopped after the shelf was made, before its files were checked
        con.execute("UPDATE connector_filings SET state='filing' WHERE module_id='hrv'")
        con.commit()
    filed_by_drop(world, '2026-01-06')
    assert len(shelves(world, 'hrv')) == 2 and all(t['imported_at'] for t in world.trials())
    for k in range(4):
        world.run(f'r{k}', days=k - 6, distance=5000, title='Easy')
    world.connect('intervals')
    with db() as con:                                                      # and a workout whose filing was not noted
        con.execute("UPDATE connector_filings SET state='filing', target_id=NULL WHERE module_id='event' AND role='testing'")
        con.commit()
    world.check('intervals')
    assert len(shelves(world, 'event')) == 4 and sum(x['role'] == 'testing' for x in look(world)['filed']) == 1


def test_one_damaged_file_does_not_keep_the_others_out(world, monkeypatch):
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    big = b'rr_ms\n"' + b'9' * 140_000                                      # an open quote: Python's csv reader stops with its own error
    world.c.post(f'{world.drop}/P01/ppg', files={'upload': ('SYNTHETIC_ppg_2026-01-04.csv', big)}, follow_redirects=False)
    filed_by_drop(world, '2026-01-05')
    r = world.c.post(f'/api/v3/connectors/athletes/{world.aid}/filings/now')
    assert r.status_code == 200 and [x['module_id'] for x in r.json()['now'] if x['pipeline_id'] == 'P01'] == ['hrv']
    assert len(r.json()['refused']) == 1 and len(shelves(world)) == 1


def test_what_a_coach_deletes_on_the_pipeline_page_stays_out(world):
    for k in range(4):
        world.run(f'r{k}', days=k - 6, distance=5000, title='Easy')
    world.connect('intervals')
    idle(world)
    assert world.c.post('/api/v3/shelves/delete', json={'athlete_id': world.aid, 'pipeline_id': 'P11'}).status_code == 200
    world.check('intervals')
    assert shelves(world, 'event') == [] and [x['state'] for x in look(world)['out']] == ['undone'] * 4


def test_a_round_a_coach_changed_is_not_filled_up_with_older_sessions(world):
    for k in range(8):
        world.run(f'r{k}', days=k - 9, distance=5000, title='Easy')
    world.connect('intervals')
    before = sorted(s['measurement_date'] for s in shelves(world, 'event'))
    for x in [x for x in look(world)['filed'] if x['role'] == 'baseline'][:2]:
        assert change(world, x['id'], action='undo').status_code == 200
    world.check('intervals')
    assert len(before) == 4 and sorted(s['role'] for s in shelves(world, 'event')) == ['baseline', 'testing']
    assert look(world)['left'][0]['few'] is True


def test_several_sessions_of_one_day_count_once(world):
    for k in range(4):
        world.run(f'r{k}', distance=5000, title='Easy', hour=6 + k)
    world.connect('intervals')
    assert shelves(world, 'event') == [] and [(x['have'], x['need']) for x in look(world)['collecting']] == [(1, 4)]


def test_a_test_that_came_first_is_compared_when_its_baselines_arrive_and_a_failed_one_is_not_repeated(world):
    from backend.atlas.connectors import athlete_folder
    assert athlete_folder.part('P01', 'hrv')
    r = world.c.post(f'{world.drop}/P01/hrv', data={'kind': 'testing', 'role': 'testing', 'date': '2026-01-09'}, files={'upload': rr('2026-01-09')}, follow_redirects=False)
    assert r.status_code in (200, 201, 303)
    first = look(world)['filed'][0]
    if first['role'] != 'testing':
        assert change(world, first['id'], action='file', role='testing').status_code == 200
    x = look(world)['filed'][0]
    assert x['role'] == 'testing' and 'Not compared yet' in x['note'] and jobs(world) == []
    filed_by_drop(world, '2026-01-05')
    filed_by_drop(world, '2026-01-06')
    for x in [x for x in look(world)['filed'] if x['role'] == 'testing' and '2026-01-09' not in x['name']]:
        assert change(world, x['id'], action='file', role='baseline').status_code == 200
    idle(world)
    assert [j[:2] for j in jobs(world)] == [('athlete', 'hrv')] and next(x for x in look(world)['filed'] if x['role'] == 'testing')['note'] is None
    with db() as con:
        con.execute("UPDATE atlas_jobs SET status='failed', error='SYNTHETIC' WHERE module_id='hrv'")
        con.execute("UPDATE connector_filings SET analysed=0 WHERE role='testing'")
        con.commit()
    filed_by_drop(world, '2026-01-07')
    idle(world)
    tests = [j for j in jobs(world) if j[2] == shelves_of(world, '2026-01-09')]
    assert len(tests) == 1 and 'SYNTHETIC' in next(x for x in look(world)['filed'] if '2026-01-09' in x['name'])['note']


def shelves_of(w, day):
    return next(s['id'] for s in shelves(w, 'hrv') if day in s['label'])


def test_an_interrupted_analysis_runs_again(world):
    filed_by_drop(world, '2026-01-05', '2026-01-06', '2026-01-07')
    idle(world)
    with db() as con:
        assert con.execute("UPDATE atlas_jobs SET status='interrupted' WHERE module_id='hrv'").rowcount == 1
        con.execute("UPDATE connector_filings SET analysed=0 WHERE role='testing' AND module_id='hrv'")
        con.commit()
    filed_by_drop(world, '2026-01-08')
    idle(world)
    assert [j[2] for j in jobs(world)].count(shelves_of(world, '2026-01-07')) == 2


def test_every_eeg_test_is_analysed_also_when_its_baselines_come_later(world, monkeypatch):
    import backend.app as app
    ran = []

    def done(key):
        with db() as con:
            ran.append(con.execute('SELECT test_recording_id FROM jobs WHERE id=?', (key,)).fetchone()[0])
            con.execute("UPDATE jobs SET status='completed' WHERE id=?", (key,))
            con.commit()
    monkeypatch.setattr(app, '_run_job', done)
    names = {}
    for n in range(4):
        world.c.post(f'{world.drop}/P02/eeg', files={'upload': (f'SYNTHETIC e{n}.edf', b'0       ' + bytes([32]) * (5000 + n))}, follow_redirects=False)
        x = next(x for x in look(world)['filed'] if x['name'].endswith(f'e{n}.edf'))
        want = 'testing' if n < 2 else 'baseline'
        if x['role'] != want:
            assert change(world, x['id'], action='file', role=want).status_code == 200
        names[n] = x['id']
    for _ in range(50):
        if len(ran) == 2:
            break
        time.sleep(0.1)
    assert len(ran) == 2 and len(set(ran)) == 2
    assert all(x['note'] is None for x in look(world)['filed'])


def test_a_provisional_weather_day_waits_and_a_typed_day_replaces_the_automatic_one(ath, wx, monkeypatch):
    """The weather tests again, with filing by itself switched on: a day that is already in the pipeline still makes room."""
    test_auto_weather.test_a_day_typed_by_the_athlete_wins_and_takes_the_weather(ath, wx, monkeypatch)


def test_a_model_value_waits_for_the_station_record(ath, wx, monkeypatch):
    test_auto_weather.test_a_model_value_is_replaced_by_the_station_record(ath, wx, monkeypatch)


def list_url(w, tail=''):
    return f'/api/v3/connectors/athletes/{w.aid}/filings{tail}'


def test_a_person_names_the_lift_or_files_a_video_without_a_workout(world, film, monkeypatch):
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'none', 'why': 'x'})
    day = (world.day + dt.timedelta(days=1)).isoformat()
    world.run('l1', days=1, kind='WeightTraining', title='Evening')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC lift {day}.mp4')
    film_clip(world, film, 'SYNTHETIC treadmill run 2026-01-05.mp4')
    world.connect('dropbox')
    waits = {x['need']: x for x in look(world)['waiting']}
    assert set(waits) == {'match', 'workout'}
    assert world.c.post(list_url(world, f'/waiting/{waits["match"]["ref"]}'), json={'role': 'baseline'}).status_code == 422
    assert world.c.post(list_url(world, f'/waiting/{waits["workout"]["ref"]}'), json={'role': 'testing'}).status_code == 200
    assert [(s['module_id'], s['role']) for s in shelves(world)] == [('gait', 'testing')]
    v = next(v for v in world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs').json()['videos'] if 'lift' in v['filename'])
    world.answer(v['id'], 'confirm', v['workout']['id'])
    x = look(world)
    ref = next(w for w in x['waiting'] if w['need'] == 'lift')['ref']
    assert {'id': 'back_squat', 'label': 'Back squat'}.items() <= next(e for e in x['lifts'] if e['id'] == 'back_squat').items()
    for lift in (None, 'SYNTHETIC'):
        assert world.c.post(list_url(world, f'/waiting/{ref}'), json={'role': 'baseline', 'lift': lift}).status_code == 422
    assert world.c.post(list_url(world, f'/waiting/{ref}'), json={'role': 'baseline', 'lift': 'deadlift'}).status_code == 200
    assert [s['protocol'] for s in shelves(world, 'lifting')] == ['lift_deadlift']
    assert world.c.post(list_url(world, f'/waiting/{ref}'), json={'role': 'baseline', 'lift': 'deadlift'}).status_code == 409
    f = next(x for x in look(world)['filed'] if 'lift' in x['name'])         # the lift stays when the coach changes the role
    assert change(world, f['id'], action='file', role='testing').status_code == 200
    assert [(s['protocol'], s['role']) for s in shelves(world, 'lifting')] == [('lift_deadlift', 'testing')]


def test_a_person_starts_a_comparison_with_fewer_sessions(world):
    for k in range(2):
        world.run(f'r{k}', days=k - 4, distance=5000, title='Easy')
    world.connect('intervals')
    x = look(world)['collecting'][0]
    assert x['can'] is False and world.c.post(list_url(world, '/series'), json={'series': x['series']}).status_code == 422
    world.run('r2', days=1, distance=5000, title='Easy')
    world.check('intervals')
    x = look(world)['collecting'][0]
    assert x['can'] is True and shelves(world, 'event') == []
    assert world.c.post(list_url(world, '/series'), json={'series': x['series']}).status_code == 200
    assert sorted(s['role'] for s in shelves(world, 'event')) == ['baseline', 'baseline', 'testing']


def test_a_clip_a_coach_put_in_by_hand_is_not_filed_a_second_time(world, film, monkeypatch):
    """The old Import, pressed twice, or stopped before it noted the file as imported."""
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'none', 'why': 'x'})
    world.run('i1')
    world.connect('intervals')
    name = f'SYNTHETIC run {world.day.isoformat()}.mp4'
    s = world.c.post('/api/v3/shelves', json={'athlete_id': world.aid, 'pipeline_id': 'P03', 'module_id': 'cycling', 'role': 'baseline', 'protocol': 'x', 'label': name}).json()
    assert world.c.post(f'/api/v3/shelves/{s["id"]}/files', files={'uploads': (name, film + name.encode())}).status_code == 201
    film_clip(world, film, name)
    world.connect('dropbox')
    v = world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs').json()['videos'][0]
    world.answer(v['id'], 'confirm', v['workout']['id'])
    assert [x['id'] for x in shelves(world)] == [s['id']] and [x['role'] for x in look(world)['filed']] == ['baseline']


def test_after_old_imports_are_deleted_a_clip_is_matched_and_filed_afresh(world, film, monkeypatch):
    """The clean-up of a server that ran the old version: its sessions are deleted, then each clip is given back to the folder."""
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'none', 'why': 'x'})
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    name = f'SYNTHETIC run {world.day.isoformat()}.mp4'
    film_clip(world, film, name)
    world.connect('dropbox')
    t = world.trials()[0]
    iid = t['files'][0]['id']
    s = world.c.post('/api/v3/shelves', json={'athlete_id': world.aid, 'pipeline_id': 'P03', 'module_id': 'cycling', 'role': 'baseline', 'protocol': 'x', 'label': name}).json()
    world.c.post(f'/api/v3/connectors/athletes/{world.aid}/inbox/{iid}/imported', json={'role': 'baseline'})
    with db() as con:                                                      # the old version knew no pairs
        con.execute('DELETE FROM connector_pairs')
        con.commit()
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    world.run('i1')
    world.connect('intervals')
    assert world.c.delete(f'/api/v3/shelves/{s["id"]}').status_code == 200 and shelves(world) == []
    assert world.c.delete(f'/api/v3/connectors/athletes/{world.aid}/inbox/{iid}/imported').status_code == 200
    v = world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs').json()['videos'][0]
    if v['status'] != 'matched':
        world.answer(v['id'], 'confirm', v['workout']['id'])
    assert [(x['module_id'], x['role']) for x in shelves(world)] == [('gait', 'baseline')]


def by_hand(w, name, data, role='baseline', part=('P01', 'hrv')):
    s = w.c.post('/api/v3/shelves', json={'athlete_id': w.aid, 'pipeline_id': part[0], 'module_id': part[1], 'role': role, 'protocol': 'x', 'label': name}).json()
    assert w.c.post(f'/api/v3/shelves/{s["id"]}/files', files={'uploads': (name, data)}).status_code == 201
    return s['id']


def test_changing_the_role_never_loses_a_session_that_exists_twice(world):
    a = rr('2026-01-05')
    send(world, a)
    f = look(world)['filed'][0]
    by_hand(world, 'SYNTHETIC copy.csv', a[1])
    before = {s['id'] for s in shelves(world)}
    assert len(before) == 2 and change(world, f['id'], action='file', role='testing').status_code == 409
    assert {s['id'] for s in shelves(world)} == before


def test_a_test_that_is_on_file_as_a_baseline_says_so(world):
    a = rr('2026-01-05')
    by_hand(world, 'SYNTHETIC copy.csv', a[1])
    world.c.post(f'{world.drop}/P01/hrv', files={'upload': a}, data={'role': 'testing', 'date': '2026-01-05'}, follow_redirects=False)
    x = look(world)['filed']
    assert len(shelves(world)) == 1 and [(f['role'], 'already as a baseline' in f['note']) for f in x] == [('baseline', True)]


def test_a_file_whose_values_were_typed_comes_back_when_its_session_is_deleted(world, film):
    """Its values are typed by a person, so it waits again; it is never filed without them."""
    r = world.c.post(f'{world.drop}/P11/event', files={'upload': ('SYNTHETIC race.mp4', film)}, data={'role': 'baseline', 'date': '2026-01-05'}, follow_redirects=False)
    assert r.status_code in (200, 201, 303), r.text[:300]
    t = world.trials()[0]
    waits = lambda: [w['need'] for w in look(world)['waiting']]  # noqa: E731
    assert waits() == ['values']
    done = f'/api/v3/connectors/athletes/{world.aid}/inbox/{t["files"][0]["id"]}/imported'
    for how in ('deleted', 'taken out'):
        sid = by_hand(world, 'SYNTHETIC race.mp4', film, part=('P11', 'event'))
        assert world.c.post(done, json={'role': 'baseline', 'shelf_id': sid}).status_code == 200
        f = look(world)['filed'][0]
        assert waits() == [] and change(world, f['id'], action='file', role='testing').status_code == 409
        if how == 'deleted':
            assert world.c.delete(f'/api/v3/shelves/{sid}').status_code == 200
        else:
            assert change(world, f['id'], action='undo').status_code == 200 and shelves(world, 'event') == []
        assert waits() == ['values'] and look(world)['out'] == []


def test_a_deleted_session_can_be_given_back_to_the_folder(world):
    send(world, rr('2026-01-05'))
    idle(world)
    iid, sid = world.trials()[0]['files'][0]['id'], shelves(world)[0]['id']
    back = f'/api/v3/connectors/athletes/{world.aid}/inbox/{iid}/imported'
    assert world.c.delete(back).status_code == 409                          # it is in a pipeline
    assert world.c.delete(f'/api/v3/shelves/{sid}').status_code == 200
    assert world.c.delete(back).status_code == 200
    assert len(look(world)['filed']) == 1 and look(world)['out'] == []


def test_an_outdoor_workout_takes_over_an_indoor_day_that_is_already_filed(ath, wx, monkeypatch):
    test_auto_weather.test_an_outdoor_workout_takes_over_the_indoor_day_but_not_the_other_way(ath, wx, monkeypatch)
