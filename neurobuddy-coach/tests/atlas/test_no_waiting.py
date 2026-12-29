"""Uploads go in at once, with the likeliest answer where one is needed, and a test server that asks the athlete nothing (owner 2026-12-27:
"get rid of the form on the athlete side for now", "it all gets inputted immediately upon upload"). All data SYNTHETIC."""
import datetime as dt
import json

import pytest

from backend.atlas.adapter_base import AdapterInputError
from backend.atlas.connectors import autofile, start_align
from backend.atlas.connectors import pairing_rules as rules

from test_age_gate import born, kid  # noqa: F401
from test_atlas_api import cli  # noqa: F401
from test_autofile import change, film, film_clip, idle, jobs, look, shelves  # noqa: F401
from test_connector_autosync import _demo_env, connect  # noqa: F401
from test_lifts_from_description import ath, lift, resync, waiting  # noqa: F401
from test_video_pairing import L1, L2, _older, db, video, workout, world  # noqa: F401


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE_WAIT_S', '0')
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'none', 'why': 'SYNTHETIC'})


def videos(w):
    return {v['filename'].removeprefix('SYNTHETIC '): v for v in w.c.get(f'/api/v3/connectors/athletes/{w.aid}/pairs').json()['videos']}


# ---------------------------------------------------------------- which workout is guessed
def guessed(vs, ws, was=None):
    return rules.guess(vs, rules.arrange(vs, lambda v: ws), ws, was or {})


def test_only_evidence_for_one_workout_is_a_guess():
    v = video(id='v') | {'day_from': 'name', 'recorded_utc': None}
    a, b = workout('a'), workout('b', '2026-12-20T17:00:00+00:00')
    assert guessed([v], [a]) == {'v': 'a'}                                   # the only workout of the day in the file name
    assert guessed([v], [a, b]) == {}                                        # two equal ones: nothing says which
    assert guessed([v | {'day_from': 'upload', 'day': '2026-12-20'}], [a]) == {}          # the day of the upload is no evidence
    assert guessed([v | {'label': L1}], [a | {'label': L2}]) == {}           # the labels say it is another one
    assert guessed([v | {'rejected': ['a']}], [a, b]) == {'v': 'b'}
    assert guessed([video(id='v', at='2026-12-20T07:29:55+00:00')], [workout('a'), workout('b', '2026-12-20T07:20:00+00:00')]) in ({'v': 'a'}, {'v': 'b'})


def test_a_short_recording_gets_one_video_and_an_earlier_guess_stays():
    ws = [workout('a', '2026-12-20T07:00:00+00:00', 1), workout('b', '2026-12-20T09:00:00+00:00', 1)]
    vs = [video('2026-12-20T17:00:00+00:00', 30, id='v1'), video('2026-12-20T17:40:00+00:00', 30, id='v2'), video('2026-12-20T18:10:00+00:00', 30, id='v3')]
    assert guessed(vs, ws) == {}                                             # three clips, two recordings, other gaps
    got = guessed(vs, ws, {'v2': 'a'})
    assert got['v2'] == 'a' and sorted(got.values()) == sorted(set(got.values()))
    long = [workout('a')]                                                    # a whole session can have many clips
    assert guessed([video(id=x) | {'day_from': 'name', 'recorded_utc': None} for x in 'pq'], long) == {'p': 'a', 'q': 'a'}


# ---------------------------------------------------------------- files
def test_a_guessed_video_goes_in_at_once_and_says_that_it_is_a_guess(world, film):
    world.run('i1')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {world.day.isoformat()}.mp4')
    world.connect('dropbox')
    s, x = shelves(world), look(world)
    assert [(a['module_id'], a['protocol'], a['role'], a['measurement_date']) for a in s] == [('gait', 'sprint', 'baseline', world.day.isoformat())]
    assert x['waiting'] == [] and [f['match'] for f in x['filed']] == ['guess']
    v = next(iter(videos(world).values()))
    assert v['status'] == 'guessed' and v['workout']['label'] == 'Training - Trial 1 - Sprint' and v['decided_by'] is None
    idle(world)
    assert world.answer(v['id'], 'confirm', v['workout']['id']).status_code == 200
    assert [f['match'] for f in look(world)['filed']] == [None] and [a['id'] for a in shelves(world)] == [s[0]['id']]       # nothing is filed twice


def test_not_this_workout_takes_it_out_of_the_wrong_place(world, film):
    world.run('i1')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {world.day.isoformat()}.mp4')
    world.connect('dropbox')
    v = next(iter(videos(world).values()))
    idle(world)
    assert world.answer(v['id'], 'not_this', v['workout']['id']).status_code == 200
    assert [a['protocol'] for a in shelves(world)] == ['gait_unnamed'] and [f['match'] for f in look(world)['filed']] == ['none']
    idle(world)
    f = look(world)['filed'][0]
    assert change(world, f['id'], action='undo').status_code == 200
    world.check('dropbox', 'intervals')
    assert shelves(world) == [] and [x['state'] for x in look(world)['out']] == ['undone']                                    # stays out


def test_a_video_goes_in_before_its_workout_and_moves_when_the_workout_arrives(world, film):
    day = world.day.isoformat()
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC IMG_1 {day}.mp4')
    world.connect('dropbox')
    first = shelves(world)
    assert len(first) == 1 and first[0]['protocol'].endswith('_unnamed') and first[0]['role'] == 'baseline'
    idle(world)
    world.run('l1', kind='WeightTraining', title='Back squat')
    world.check('intervals')
    assert [(s['module_id'], s['protocol']) for s in shelves(world)] == [('lifting', 'lift_back_squat')]
    idle(world)
    again = shelves(world)[0]['id']
    for _ in range(2):
        world.check('intervals', 'dropbox')
    assert [s['id'] for s in shelves(world)] == [again]                      # and stays there


def test_a_lift_nobody_named_is_never_called_a_squat_and_a_person_can_name_it(world, film):
    world.run('l1', kind='WeightTraining', title='Evening')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC lift {world.day.isoformat()}.mp4')
    world.connect('dropbox')
    x = look(world)
    assert [(s['protocol'], s['role']) for s in shelves(world, 'lifting')] == [('lifting_unnamed', 'baseline')]
    assert x['waiting'] == [] and x['filed'][0]['lift'] and {e['id'] for e in x['lifts']} >= {'deadlift'}
    fid = x['filed'][0]['id']
    assert change(world, fid, action='file', role='baseline', lift='SYNTHETIC').status_code == 422
    assert change(world, fid, action='file', role='baseline', lift='deadlift').status_code == 200
    assert [s['protocol'] for s in shelves(world, 'lifting')] == ['lift_deadlift'] and not look(world)['filed'][0]['lift']
    world.check('intervals', 'dropbox')
    assert [s['protocol'] for s in shelves(world, 'lifting')] == ['lift_deadlift']                                            # a person's word stays


def test_a_clip_is_a_test_only_against_two_of_the_same_movement(world, film):
    titles = ('Back squat', 'Deadlift', 'Back squat', 'Back squat', 'Evening', 'Noon', 'Gym')
    for k, title in enumerate(titles):
        world.run(f'l{k}', days=k - 5, kind='WeightTraining', title=title)
    world.connect('intervals')
    for k in range(len(titles)):
        film_clip(world, film, f'SYNTHETIC lift {(world.day + dt.timedelta(days=k - 5)).isoformat()}.mp4')
    world.connect('dropbox')
    got = [(s['protocol'], s['role']) for s in sorted(shelves(world, 'lifting'), key=lambda s: s['measurement_date'])]
    assert got == [('lift_back_squat', 'baseline'), ('lift_deadlift', 'baseline'), ('lift_back_squat', 'baseline'), ('lift_back_squat', 'testing')] + [('lifting_unnamed', 'baseline')] * 3
    idle(world)
    f = next(x for x in look(world)['filed'] if x['lift'])
    assert change(world, f['id'], action='file', role='testing').status_code == 422


def test_what_was_filed_before_this_and_by_hand_is_left_alone(world, film):
    world.run('i1')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {world.day.isoformat()}.mp4')
    world.connect('dropbox')
    idle(world)
    sid = shelves(world)[0]['id']
    with db() as con:
        con.execute("UPDATE connector_filings SET workout='?', protocol='sprint'")
    con.commit()
    v = next(iter(videos(world).values()))
    world.answer(v['id'], 'not_this', v['workout']['id'])
    assert [s['id'] for s in shelves(world)] == [sid]
    with db() as con:
        con.execute("UPDATE connector_filings SET workout='x', by_person=1")
    con.commit()
    world.check('intervals')
    assert [s['id'] for s in shelves(world)] == [sid]


def test_a_clip_whose_original_is_gone_from_the_folder_is_never_taken_out(world, film):
    world.run('i1')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {world.day.isoformat()}.mp4')
    world.connect('dropbox')
    idle(world)
    sid = shelves(world)[0]['id']
    with db() as con:                                                        # as 30 days later
        con.execute("UPDATE athlete_inbox SET deleted_at='2026-01-01' WHERE kind='file' AND pipeline_id='P03'")
    con.commit()
    v = next(iter(videos(world).values()))
    world.answer(v['id'], 'not_this', v['workout']['id'])
    world.check('intervals')
    assert [s['id'] for s in shelves(world)] == [sid]


def test_the_same_clip_twice_is_one_session_and_both_move_together(world, film, monkeypatch):
    day = world.day.isoformat()
    world.connect('intervals')
    for n in ('a', 'b'):
        world.clips.append({'.tag': 'file', 'id': f'id:{n}', 'name': f'SYNTHETIC {n} {day}.mp4', 'content_hash': n, 'client_modified': '2026-01-01T00:00:00Z', '_bytes': film})
    world.connect('dropbox')
    assert len(shelves(world)) == 1
    idle(world)
    world.run('l1', kind='WeightTraining', title='Back squat')
    world.check('intervals')
    assert 'lift_back_squat' in [s['protocol'] for s in shelves(world)] and look(world)['out'] == []


@pytest.mark.parametrize('video, want', [
    ({'state': 'unsure', 'start_s': 40.5, 'end_s': 51.9, 'read_s': 91.5}, (40, 12, False)),
    ({'state': 'found', 'start_s': 23.6, 'end_s': 55.1, 'read_s': 67.6}, (23, 20, True)),
    ({'state': 'found', 'start_s': 20.6, 'end_s': None, 'read_s': 39.4}, (20, 19, True)),
    ({'state': 'unsure', 'start_s': 0.4, 'end_s': 30.0, 'read_s': 40.0}, None),               # it begins with the exercise
    ({'state': 'unsure', 'start_s': 0.4, 'end_s': 8.0, 'read_s': 40.0}, (0, 8, False)),       # and what comes after is not measured
    ({'state': 'found', 'start_s': 30.2, 'end_s': 33.1, 'read_s': 60.0}, (30, 5, True)),      # a short set
    ({'state': 'found', 'start_s': 36.0, 'end_s': None, 'read_s': 39.4}, None),              # too little is left
    ({'state': 'none', 'start_s': None, 'end_s': None, 'read_s': 48.4}, None), (None, None)])
def test_the_part_of_the_clip_that_shows_the_exercise(video, want):
    import json
    pair = {'status': 'matched', 'start_kind': 'running', 'start_video': video and json.dumps(video)}
    assert autofile._part_with_exercise(pair, 'gait') == want
    assert autofile._part_with_exercise(pair, 'cycling') is None and autofile._part_with_exercise(pair | {'start_kind': 'any'}, 'gait') is None
    assert autofile._part_with_exercise(pair | {'status': 'unmatched'}, 'gait') == want       # without a workout the clip itself said what it shows
    lift = autofile._part_with_exercise(pair | {'start_kind': 'strength'}, 'lifting')
    if video and video['state'] == 'unsure':                                                 # an uncertain end may be the end of setting up
        assert lift == (max(0, int(video['start_s']) - 1), min(45, int(video['read_s']) - max(0, int(video['start_s']) - 1)), False)
    assert autofile._part_with_exercise(None, 'gait') is None


def test_a_clip_is_measured_where_the_exercise_is_and_once_again_when_that_is_known_later(world, film, monkeypatch):
    from backend.atlas import gait
    asked, seen = [], {'state': 'none', 'why': 'x'}
    monkeypatch.setattr(start_align, 'read', lambda path, kind: dict(seen))

    def pose(path, model='full', max_seconds=20, start_s=0.0, **k):
        asked.append((start_s, max_seconds))
        raise gait.AdapterInputError('SYNTHETIC: no body here')
    monkeypatch.setattr(gait, 'video_landmarks', pose)
    world.run('i1')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {world.day.isoformat()}.mp4')
    world.connect('dropbox')
    idle(world)
    assert asked == [(0.0, 20.0)]
    seen = {'state': 'unsure', 'start_s': 4.6, 'end_s': 10.2, 'count': 20, 'why': 'SYNTHETIC', 'read_s': 12.0}
    v = next(iter(videos(world).values()))
    world.c.post(f'/api/v3/connectors/athletes/{world.aid}/pairs/{v["id"]}/start', json={'action': 'again'})
    for _ in range(3):
        world.check('intervals')
        idle(world)
    assert asked == [(0.0, 20.0), (4.0, 7.0)] and len(shelves(world)) == 1
    v = next(iter(videos(world).values()))
    assert v['start']['state'] != 'aligned' and v['start']['state'] != 'assumed'              # the heart rate is not lined up on an uncertain start


def test_a_test_follows_when_its_baseline_is_measured_in_another_part(world, film, monkeypatch):
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'none', 'why': 'x'})
    for k in range(3):
        world.run(f'i{k}', days=k - 3)
    world.connect('intervals')
    for k in range(3):
        film_clip(world, film, f'SYNTHETIC run {(world.day + dt.timedelta(days=k - 3)).isoformat()}.mp4')
    world.connect('dropbox')
    idle(world)
    before = {s['label']: (s['id'], s['role']) for s in shelves(world)}
    assert sorted(r for _, r in before.values()) == ['baseline', 'baseline', 'testing']
    first = next(k for k, v in before.items() if v[1] == 'baseline')
    v = next(v for n, v in videos(world).items() if first.removeprefix('SYNTHETIC ') in n)
    with db() as con:
        con.execute("UPDATE connector_starts SET video=? WHERE pair_id=?", ('{"state": "found", "start_s": 4.6, "end_s": 10.2, "read_s": 12.0}', v['id']))
    con.commit()
    for _ in range(3):
        world.check('intervals')
        idle(world)
    after = {s['label']: (s['id'], s['role']) for s in shelves(world)}
    same = [k for k in before if before[k][0] == after[k][0]]
    assert {k: r for k, (_, r) in after.items()} == {k: r for k, (_, r) in before.items()} and len(same) == 1 and before[same[0]][1] == 'baseline'


# ---------------------------------------------------------------- workouts and lifts of an app
def test_each_workout_goes_in_when_it_arrives_first_the_baselines(world):
    world.connect('intervals')
    for k in range(4):
        world.run(f'r{k}', days=k, distance=5000, title='Easy')
        world.check('intervals')
        assert len(shelves(world, 'event')) == k + 1
        idle(world)
    assert [s['role'] for s in sorted(shelves(world, 'event'), key=lambda s: s['measurement_date'])] == ['baseline'] * 3 + ['testing']
    x = look(world)
    assert x['collecting'] == [] and x['left'] == [] and x['waiting'] == []


def test_first_round_known_answers():
    class I:
        def __init__(self, day):
            self.date = f'2026-12-{day:02d}'
    pick = lambda n, **k: [(i.date[-2:], role[0]) for i, _, role in autofile.AutoFile._pick(  # noqa: E731
        {'new': [(I(d), None) for d in range(1, n + 1)], 'last': '', 'baselines': 0, 'need': 3, 'begun': False, 'tests': 0} | k, False)]
    assert pick(1) == [('01', 'b')] and pick(3) == [('01', 'b'), ('02', 'b'), ('03', 'b')]
    assert pick(6) == [('03', 'b'), ('04', 'b'), ('05', 'b'), ('06', 't')]
    assert pick(5, last='2026-12-03', baselines=2, begun=True) == [('04', 'b'), ('05', 't')]
    assert pick(5, last='2026-12-03', baselines=2) == [('05', 't')]          # a history from before this began: only its newest one
    assert pick(6, taken_out='2026-12-08', begun=True) == [] and pick(9, taken_out='2026-12-08', begun=True) == [('09', 'b')]        # taken out: only newer ones follow
    assert pick(5, last='2026-12-03', baselines=1, tests=1, begun=True) == []                                  # a coach took baselines out


def test_lifts_read_completely_go_in_and_the_others_still_ask(ath, monkeypatch):
    c, aid, drop = ath
    connect(c, drop, 'intervals')
    assert len(waiting(c, aid)) == 3                                         # the agreement at connecting promises a check, so it stays
    monkeypatch.setenv('ATLAS_ATHLETE_FORM', '0')
    resync(c, drop, monkeypatch, [])
    assert [w['needs_unit'] for w in waiting(c, aid)] == [True]              # "Bench 80x8": kg or lb cannot be guessed
    rows = [s for s in c.get('/api/v3/shelves', params={'athlete_id': aid}).json()['shelves'] if s['module_id'] == 'strength']
    assert sorted(s['protocol'] for s in rows) == ['back_squat', 'back_squat', 'bench_press', 'bench_press']
    resync(c, drop, monkeypatch, [lift('Squat 100 kg x 5\nSomething 12 34 odd', id='odd')])
    assert len(waiting(c, aid)) == 2
    odd = next(w for w in waiting(c, aid) if w['item_id'] == 'odd')
    c.post(f'{drop}/lifts', data={'provider': 'intervals', 'item': 'odd', 'digest': odd['digest'], 'answer': 'no'})
    resync(c, drop, monkeypatch, [lift('Squat 105 kg x 5', id='odd')])          # edited after a no: asked again, not filed
    assert 'odd' in [w['item_id'] for w in waiting(c, aid)]


# ---------------------------------------------------------------- the switch for the athlete's form
@pytest.fixture()
def no_form(monkeypatch):
    monkeypatch.setenv('ATLAS_ATHLETE_FORM', '0')


def test_nobody_is_asked_and_nothing_is_recorded_as_a_yes(kid, no_form, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_SIGNUP', '1')
    c, aid, drop = kid
    assert 'born' not in c.get(drop).text.lower() and 'I agree' not in c.get(drop).text
    with db() as con:
        for t in ('athlete_age', 'athlete_signups', 'connector_consents'):
            assert con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] == 0
    p = c.get(f'/api/v3/athletes/{aid}/privacy').json()
    assert 'AI stays off' in (p['held'] or '')                               # the AI needs its own yes, as before
    monkeypatch.setenv('ATLAS_ATHLETE_FORM', '1')
    assert 'born' in c.get(drop).text.lower()                                # one switch brings it back


def test_an_answer_that_was_given_still_counts(kid, no_form, monkeypatch):  # noqa: F811
    c, aid, drop = kid
    c.post(f'{drop}/age', data=born(15))
    assert c.get(drop, follow_redirects=False).status_code in (200, 403) and 'parent' in c.get(drop).text.lower()
    assert 'under 18' in c.get(f'/api/v3/athletes/{aid}/privacy').json()['held']


def test_sharing_is_on_until_the_athlete_says_no(world, no_form):
    from test_connector_autosync import connect as link
    start = world.run('i1')
    world.clip('IMG_1.mov', start + dt.timedelta(seconds=600), 30)
    for a in ('intervals', 'dropbox'):
        link(world.c, world.drop, a)
    v = videos(world)['IMG_1.mov']
    assert v['status'] == 'matched' and v['heart_rate'] == 'ready'
    world.c.post(f'{world.drop}/wearables/share/set', data={'domain': 'biomedical', 'allow': '0'}, follow_redirects=False)
    assert videos(world)['IMG_1.mov']['heart_rate'] == 'not_shared'


def test_an_app_connected_on_an_old_version_is_read_once_from_the_start(world, no_form):
    start = world.run('i1')
    world.clip('IMG_1.mov', start + dt.timedelta(seconds=600), 30)
    world.connect('intervals', 'dropbox')
    _older(world)                                                            # as if it was connected before the store existed
    with db() as con:
        con.execute("UPDATE connector_pairs SET status='unmatched', session_id=NULL")
    con.commit()
    read = world.c.app.state.atlas_read_unasked
    runs = lambda: db().execute("SELECT COUNT(*) FROM connector_sync_runs WHERE mode='first full check'").fetchone()[0]  # noqa: E731
    read()
    assert videos(world)['IMG_1.mov']['status'] == 'matched' and runs() == 1
    read()
    assert runs() == 1 and db().execute("SELECT COUNT(*) FROM connector_consents WHERE purpose='collect'").fetchone()[0] == 0


def test_the_form_is_on_unless_it_is_switched_off(world, monkeypatch):
    from backend.atlas import privacy
    monkeypatch.delenv('ATLAS_ATHLETE_FORM', raising=False)
    assert privacy.athlete_form()
    world.c.app.state.atlas_read_unasked()
    assert db().execute("SELECT COUNT(*) FROM connector_sync_runs WHERE mode='first full check'").fetchone()[0] == 0


def test_a_clip_read_in_an_older_way_is_measured_again_once(world, film, monkeypatch):
    from backend.atlas import body_motion
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'none', 'why': 'x'})
    now = body_motion.VERSION
    monkeypatch.setattr(body_motion, 'VERSION', 'SYNTHETIC-older')
    world.run('i0', days=-1)
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {(world.day + dt.timedelta(days=-1)).isoformat()}.mp4')
    world.connect('dropbox')
    idle(world)
    ids = [[s['id'] for s in shelves(world)]]
    monkeypatch.setattr(body_motion, 'VERSION', now)
    for _ in range(3):
        world.check('intervals')
        idle(world)
        ids.append([s['id'] for s in shelves(world)])
    assert len(ids[0]) == 1 and ids[1] != ids[0] and ids[1] == ids[2] == ids[3] and len(ids[1]) == 1


def test_a_better_reading_of_the_start_reads_older_clips_once_more(world, film, monkeypatch):
    read = []
    monkeypatch.setattr(start_align, 'read', lambda path, kind: read.append(1) or {'state': 'none', 'why': 'x', 'version': start_align.VERSION})
    world.run('i1')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {world.day.isoformat()}.mp4')
    world.connect('dropbox')
    idle(world)
    videos(world)
    assert len(read) == 1
    monkeypatch.setattr(start_align, 'VERSION', 'atlas-start/next')
    for _ in range(3):
        videos(world)
        world.check('intervals')
        idle(world)
    assert len(read) == 2


@pytest.mark.parametrize('cut_off', [False, True])
def test_reading_again_never_takes_a_good_start_away(world, film, monkeypatch, cut_off):
    good = {'state': 'found', 'start_s': 4.0, 'end_s': 12.0, 'count': 20, 'why': None, 'read_s': 15.0, 'version': start_align.VERSION}
    monkeypatch.setattr(start_align, 'read', lambda path, kind: dict(good))
    world.run('i1')
    world.connect('intervals')
    film_clip(world, film, f'SYNTHETIC run {world.day.isoformat()}.mp4')
    world.connect('dropbox')
    idle(world)
    videos(world)
    idle(world)
    monkeypatch.setattr(start_align, 'VERSION', 'atlas-start/next')
    tries = []

    def broken(path, kind):
        tries.append(1)
        raise AdapterInputError('SYNTHETIC failure')
    monkeypatch.setattr(start_align, 'read', broken)
    if cut_off:                                                                  # the server stopped while it was reading again
        with db() as d:
            d.execute("UPDATE connector_starts SET state='waiting', tries=1")
    for _ in range(3):
        videos(world)
        idle(world)
    with db() as d:
        row = d.execute('SELECT state, video FROM connector_starts').fetchone()
    kept = json.loads(row['video'])
    assert len(tries) == 1 and row['state'] == 'done' and (kept['start_s'], kept['state'], kept['version']) == (4.0, 'found', 'atlas-start/next')


def _any(kind):
    return lambda path: {'state': 'found', 'kind': kind, 'start_s': 2.0, 'end_s': 9.0, 'read_s': 12.0, 'count': 5, 'why': None, 'version': start_align.VERSION}


def test_a_clip_the_athlete_moved_stays_there(world, film, monkeypatch):
    """What the picture shows does not overrule the athlete, and the clip is not taken out and analysed again at every check."""
    monkeypatch.setattr(start_align, 'read_any', _any('running'))
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    film_clip(world, film, 'SYNTHETIC x.mp4')
    world.connect('dropbox')
    world.pairs()
    with db() as con:                                                          # what /drop/{token}/move/{id} does
        con.execute("UPDATE athlete_inbox SET pipeline_id='P03', module_id='cycling'")
        con.commit()
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    seen = []
    for _ in range(3):
        world.check('dropbox')
        idle(world)
        with db() as con:
            seen.append([tuple(r) for r in con.execute('SELECT module_id, target_id FROM connector_filings WHERE athlete_id=?', (world.aid,))])
    assert seen[0] and seen[0][0][0] == 'cycling' and seen[0] == seen[1] == seen[2]


def test_a_reading_nobody_will_finish_does_not_hold_a_clip(world, film, monkeypatch):
    monkeypatch.setattr(start_align, 'read_any', _any('running'))
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    film_clip(world, film, 'SYNTHETIC x.mp4')
    world.connect('dropbox')
    world.pairs()
    with db() as con:                                                          # put on the page by hand, the server stopped while it read, and then the workout went away
        con.execute('UPDATE connector_pairs SET from_app=0')
        con.execute("UPDATE connector_starts SET state='waiting', tries=1, video=NULL")
        con.commit()
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    world.check('dropbox')
    idle(world)
    with db() as con:
        assert con.execute("SELECT COUNT(*) FROM connector_filings WHERE state='filed'").fetchone()[0] == 1


def test_a_known_part_is_never_as_long_as_the_part_that_is_read_when_nothing_is_known():
    pair = {'start_kind': 'strength', 'start_video': json.dumps({'state': 'found', 'start_s': 5.0, 'end_s': 23.0, 'read_s': 60.0, 'count': 5})}
    assert autofile._part_with_exercise(pair, 'lifting', None) == (4, autofile.READ_S + 1, True)
