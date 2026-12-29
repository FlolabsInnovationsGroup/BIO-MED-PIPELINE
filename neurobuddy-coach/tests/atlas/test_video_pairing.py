"""Exercise videos from Dropbox paired with watch workouts (owner 2026-12-26). All data SYNTHETIC: made-up workouts, sample values
that can be checked by hand, and video headers without a picture."""
import datetime as dt
import io
import json
import time

import httpx
import numpy as np
import pytest

from backend.atlas.connectors import activity_label as lab
from backend.atlas.connectors import demo, lift_text, lifts, pairing, video_time
from backend.atlas.connectors import pairing_rules as rules
from backend.atlas.connectors.base import ConnectorError, FileRefused, RateLimited
from backend.atlas.connectors.dropbox import Dropbox
from backend.atlas.connectors.intervals import Intervals
from test_connector_autosync import _demo_env, connect, db  # noqa: F401
from test_atlas_api import cli  # noqa: F401

UTC = dt.timezone.utc
CONSENT = ('biomedical', 'performance')


# ---------------------------------------------------------------- the label
@pytest.mark.parametrize('text, want', [
    ('Training - Trial 1 - Sprint', ('training', 1, 'sprint')),
    ('competition – trial #2 – ENDURANCE', ('competition', 2, 'endurance')),
    ('Training-Trial 3-Lift', ('training', 3, 'lift')),
    ('Training, trial 12, sprints', ('training', 12, 'sprint')),
    ('  Training  |  Trial No. 4 | Strength ', ('training', 4, 'lift')),
    ('Training Trial 5 Endurance', ('training', 5, 'endurance')),
])
def test_label_read_as_written(text, want):
    got = lab.read(text)
    assert got['status'] == 'complete' and lab.key(got) == want


def test_label_with_sport_or_exercise():
    got = lab.read('Training - Trial 1 - Running - Sprint')
    assert (lab.key(got), got['sport'], got['exercise']) == (('training', 1, 'sprint'), 'running', None)
    got = lab.read('Training - Trial 3 - Strength - Squat')
    assert (lab.key(got), got['exercise']) == (('training', 3, 'lift'), 'Squat')
    assert lab.text(got) == 'Training - Trial 3 - Lift'


def test_label_on_the_first_line_of_the_notes_with_lifts_below():
    got = lab.read('Morning lift', 'Training - Trial 1 - Lift\nSquat 100 kg x 5\nBlood work: 2026-12-20')
    assert got['status'] == 'complete' and lab.key(got) == ('training', 1, 'lift')


def test_labels_that_are_not_complete_or_not_labels():
    assert lab.read('Morning run', 'felt good') is None and lab.read(None, None) is None
    assert lab.read('Training in the park') is None                    # a title, not a label
    got = lab.read('Training - Sprint')
    assert got['status'] == 'incomplete' and got['missing'] == ['trial']
    assert lab.read('Training - Trial 1')['missing'] == ['category']
    assert lab.read('Training - Trial 0 - Sprint')['missing'] == ['trial']
    got = lab.read('Training - Trial 1 - Sprint', 'Training - Trial 2 - Sprint')
    assert got['status'] == 'several' and len(got['lines']) == 2 and not lab.complete(got)
    assert lab.read('Training - Trial 1 - Sprint', 'training - trial 1 - sprint')['status'] == 'complete'


def test_label_and_sport_from_a_file_name():
    assert lab.key(lab.from_file_name('Training_-_Trial_2_-_Sprint (1).mp4')) == ('training', 2, 'sprint')
    assert lab.key(lab.from_file_name('SYNTHETIC Training - Trial 1 - Lift 2026-12-26.mov')) == ('training', 1, 'lift')
    assert lab.from_file_name('IMG_1234.MOV') is None
    assert lab.shown_sport('back squat 100kg.mp4') == 'strength' and lab.shown_sport('IMG_1.mov') is None
    assert lab.shown_sport('run then squat.mp4') is None and lab.shown_sport('Training - Trial 1 - Sprint.mp4') is None


# ---------------------------------------------------------------- the time in the file
def test_video_time_known_answers():
    at = dt.datetime(2026, 12, 20, 2, 30, tzinfo=UTC)
    f = video_time.facts(io.BytesIO(demo.timed_mp4(at, 12.5)))
    assert f == {'recorded_utc': at.isoformat(), 'stamp': 'unknown', 'offset_min': None, 'duration_s': 12.5}
    # 02:30 UTC is still the evening before in New York
    assert video_time.filmed_day('a.mp4', f, 'America/New_York') == ('2026-12-19', 'video')
    assert video_time.filmed_day('a.mp4', f, 'UTC') == ('2026-12-20', 'video')
    f = video_time.facts(io.BytesIO(demo.timed_mp4(at, 8, '-0530')))
    assert (f['stamp'], f['offset_min'], f['recorded_utc']) == ('start', -330, at.isoformat())
    assert video_time.filmed_day('a.mov', f, 'UTC') == ('2026-12-19', 'video')          # the phone's own zone wins
    f = video_time.facts(io.BytesIO(demo.timed_mp4(None, 8)))
    assert f['recorded_utc'] is None and video_time.filmed_day('VID_20261220_143000.mp4', f, None) == ('2026-12-20', 'name')
    assert video_time.filmed_day('IMG_1.mp4', f, None) == (None, None)


@pytest.mark.parametrize('data', [b'', b'\x00' * 7, b'\x00\x00\x00\x08moov', b'\xff' * 300, b'\x00\x00\x00\x10moovmvhd\x00\x00\x00\x00', b'\x1aE\xdf\xa3 webm'])
def test_video_time_of_a_damaged_file(data):
    assert video_time.facts(io.BytesIO(data))['recorded_utc'] is None


# ---------------------------------------------------------------- the rules
def workout(i, start='2026-12-20T07:00:00+00:00', minutes=30, **k):
    return {'id': i, 'start_utc': start, 'length_s': minutes * 60, 'local_date': start[:10], 'utc_offset_min': 0, 'sport': 'running', 'label': None} | k


def video(at='2026-12-20T07:10:00+00:00', seconds=10, **k):
    return {'recorded_utc': at, 'stamp': 'start', 'duration_s': seconds, 'day': (at or '2026-12-20')[:10], 'day_from': 'video',
            'uploaded_utc': '2026-12-23T09:00:00+00:00', 'label': None, 'shows': None, 'rejected': []} | k


L1, L2 = lab.read('Training - Trial 1 - Sprint'), lab.read('Training - Trial 2 - Sprint')


def test_filmed_inside_one_workout_is_matched_even_when_uploaded_days_later():
    got = rules.decide(video(), [workout('a'), workout('b', '2026-12-20T17:00:00+00:00'), workout('c', '2026-12-22T07:00:00+00:00')])
    assert (got['status'], got['workout'], got['by']) == ('matched', 'a', 'clock')


def test_edges_of_a_workout():
    a = [workout('a')]                                                  # 07:00:00 to 07:30:00, 60 s of slack
    assert rules.decide(video('2026-12-20T06:59:05+00:00'), a)['status'] == 'matched'
    assert rules.decide(video('2026-12-20T07:30:45+00:00'), a)['status'] == 'matched'
    # 07:00:00 may be a time typed by hand, known to the minute only, so the real start and end can be up to a minute later
    assert rules.decide(video('2026-12-20T07:31:30+00:00'), a)['status'] == 'matched' and rules.decide(video('2026-12-20T07:32:30+00:00'), a)['by'] == 'day'
    exact = [workout('a', '2026-12-20T07:00:01+00:00')]
    assert rules.decide(video('2026-12-20T07:30:45+00:00'), exact)['status'] == 'matched' and rules.decide(video('2026-12-20T07:31:30+00:00'), exact)['by'] == 'day'
    # a phone whose time may be the end of the clip: 07:00:30 minus 120 s is before the workout, so a person decides
    got = rules.decide(video('2026-12-20T07:00:30+00:00', 120, stamp='unknown'), a)
    assert (got['status'], got['workout'], got['by']) == ('pending', 'a', 'clock')
    assert rules.window_ms(video('2026-12-20T07:10:00+00:00', 20, stamp='unknown'), a[0]) == (580_000, 620_000)
    assert rules.window_ms(video('2026-12-20T07:10:00+00:00', 20), a[0]) == (600_000, 620_000)


def test_doubts_stop_an_automatic_match():
    for w, v in ((workout('a', label=L1), video(label=L2)), (workout('a'), video(shows='strength')), (workout('a', movement='still'), video()),
                 (workout('a', label=lab.read('Training - Trial 1 - Lift')), video()),
                 (workout('a', label=lab.read('Training - Trial 1 - Sprint', 'Training - Trial 2 - Sprint')), video())):
        got = rules.decide(v, [w])
        assert (got['status'], got['workout']) == ('pending', 'a') and len(got['reasons']) == 2
    assert rules.decide(video(label=L1), [workout('a', label=L1, movement='moving')])['status'] == 'matched'


def test_two_recordings_at_once():
    both = [workout('a', label=L1), workout('b', label=L2)]
    got = rules.decide(video(), both)
    assert got['status'] == 'ambiguous' and got['workout'] is None and got['options'] == ['a', 'b']
    assert rules.decide(video(label=L2), both)['workout'] == 'b'


def test_without_a_time_the_day_only_suggests_and_the_label_decides():
    none = {'at': None, 'day_from': 'name'}
    a, b = workout('a', label=L1), workout('b', '2026-12-20T17:00:00+00:00', label=L2)
    assert rules.decide(video(**none), [a])['status'] == 'pending'
    assert rules.decide(video(**none), [a, b])['status'] == 'ambiguous'
    got = rules.decide(video(**none, label=L2), [a, b])
    assert (got['status'], got['workout'], got['by']) == ('matched', 'b', 'label')
    # the upload day alone never matches by itself, also not with the right label
    up = {'at': None, 'day_from': 'upload', 'uploaded_utc': '2026-12-20T20:00:00+00:00'}
    assert rules.decide(video(**up, label=L2), [a, b])['status'] == 'pending'
    assert rules.decide(video(**up), [a])['by'] == 'upload_day'
    # uploaded at 12:00: the workout of 17:00 had not begun
    assert rules.decide(video(**{**up, 'uploaded_utc': '2026-12-20T12:00:00+00:00'}), [a, b])['options'] == ['a']


def test_an_edited_copy_a_long_clip_a_rejected_workout_and_no_workout():
    got = rules.decide(video('2026-12-20T09:00:00+00:00', label=L1), [workout('a', label=L1)])
    assert (got['status'], got['by']) == ('matched', 'label')                # the label goes before the clock
    got = rules.decide(video('2026-12-20T09:00:00+00:00'), [workout('a', label=L1)])
    assert got['status'] == 'pending' and 'outside every workout' in got['reasons'][0]
    assert rules.decide(video(seconds=3600), [workout('a')])['status'] == 'unmatched'
    assert rules.decide(video(rejected=['a']), [workout('a')])['status'] == 'unmatched'
    got = rules.decide(video(), [])
    assert (got['status'], got['workout'], got['options']) == ('unmatched', None, [])


def test_the_day_is_the_day_where_the_workout_was():
    # 03:00 UTC on the 21st is 22:00 on the 20th at UTC-5; the workout ran 20:00 to 20:30
    w = workout('a', '2026-12-21T01:00:00+00:00', local_date='2026-12-20', utc_offset_min=-300)
    got = rules.decide(video('2026-12-21T03:00:00+00:00', day='2026-12-21'), [w])
    assert (got['status'], got['by']) == ('pending', 'day')


def test_movement_and_step_rhythm():
    assert rules.movement([0.0, 3.1], []) == 'moving' and rules.movement([0.1, 0.0, 0.2], [0, 0]) == 'still'
    assert rules.movement([0.1, 0.0, 0.2], [80]) == 'no_data' and rules.movement([], []) == 'no_data' and rules.movement([], [80]) == 'moving'
    assert pairing.steps_per_min([84, 86, 0]) == 170 and pairing.steps_per_min([168, 172]) == 170
    assert pairing.steps_per_min([117]) is None and pairing.steps_per_min([0]) is None
    assert [pairing.sport_of(x) for x in ('Run', 'WeightTraining', 'training strength_training', 'running track', 'Yoga', None)] == [
        'running', 'strength', 'strength', 'running', None, None]


# ---------------------------------------------------------------- samples from Intervals.icu
def _samples(monkeypatch, body, domains=CONSENT, length=100, status=200):
    import httpx
    from backend.atlas.connectors.base import TokenSet
    p, asked = Intervals(), []

    def answer(request):
        asked.append(request)
        return httpx.Response(status, json=body)
    monkeypatch.setattr(p, 'http', lambda: httpx.Client(transport=httpx.MockTransport(answer)))
    return p.samples(TokenSet('t', None, None, 'i1', ''), 'i5', domains, length), asked[0]


def test_samples_keep_pauses_drop_gaps_and_ask_only_for_what_is_allowed(monkeypatch):
    body = [{'type': 'time', 'data': [0, 1, 60, 61]}, {'type': 'heartrate', 'data': [100, None, 0, 130]}, {'type': 'velocity_smooth', 'data': [0, 1.5, 2, 2.5]}]
    (raw, got), request = _samples(monkeypatch, body)
    hr = next(s for s in got if s.metric == 'heart_rate')
    assert (hr.t_ms, hr.values, raw) == ([0, 61000], [100, 130], body)
    assert request.url.params['types'] == 'time,heartrate,velocity_smooth,cadence' and 'latlng' not in str(request.url)
    (_, got), request = _samples(monkeypatch, body, ('performance',))
    assert [s.metric for s in got] == ['speed'] and 'heartrate' not in request.url.params['types']
    assert _samples(monkeypatch, [], status=404)[0] == ([], [])


@pytest.mark.parametrize('t', [[0, 2, 1], [0, 0, 1], [-5, 0, 1], [0, 1, 500], [0, None, 2]])
def test_samples_with_impossible_times_are_refused(monkeypatch, t):
    with pytest.raises(ConnectorError, match='do not fit'):
        _samples(monkeypatch, [{'type': 'time', 'data': t}, {'type': 'heartrate', 'data': [100, 101, 102]}])


# ---------------------------------------------------------------- the whole route
@pytest.fixture()
def world(cli, monkeypatch):  # noqa: F811
    """An athlete, and lists of SYNTHETIC workouts and Dropbox clips the tests fill in."""
    team = cli.post('/api/v3/teams', json={'name': 'Pairing (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Athlete'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [{'pipeline_id': 'P03', 'module_id': 'gait', 'baselines': 2}], 'note': ''}).json()['link']
    rows, clips = [], []
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: list(rows))
    monkeypatch.setattr(demo, 'intervals_lifts', lambda today=None: [])
    monkeypatch.setattr(demo, 'dropbox_files', lambda today=None: list(clips))

    class W:
        c, drop, day = cli, link[link.index('/drop/'):], dt.date.today() - dt.timedelta(days=3)

        def run(self, i, hour=12, title='Training - Trial 1 - Sprint', kind='Run', days=0, **k):
            """Local time is 5 hours behind UTC."""
            local = dt.datetime.combine(self.day + dt.timedelta(days=days), dt.time(hour))
            rows.append({'id': i, 'start_date_local': local.isoformat(), 'start_date': (local + dt.timedelta(hours=5)).isoformat() + 'Z', 'type': kind, 'name': title,
                         'moving_time': 1500, 'elapsed_time': 1560, 'average_heartrate': 125, 'source': 'GARMIN_CONNECT', 'device_name': 'SYNTHETIC Garmin', 'synthetic': True} | k)
            return local.replace(tzinfo=UTC) + dt.timedelta(hours=5)

        def clip(self, name, when, seconds=10, apple='-0500'):
            clips.append({'.tag': 'file', 'id': f'id:{name}', 'name': f'SYNTHETIC {name}', 'content_hash': name, 'client_modified': '2026-01-01T00:00:00Z',
                          '_bytes': demo.timed_mp4(when, seconds, apple if when else None, name)})

        def connect(self, *apps):
            for a in apps:
                connect(cli, self.drop, a)
            self.share('performance')

        def share(self, *domains):
            for d in domains:
                assert cli.post(f'{self.drop}/wearables/share/set', data={'domain': d, 'allow': '1'}, follow_redirects=False).status_code == 303

        def check(self, *apps):
            with db() as con:                                              # as if the last check was a while ago
                con.execute("UPDATE connector_accounts SET last_sync_at=datetime('now', '-1 hour') || '+00:00'")
                con.commit()
            for a in apps:
                cli.post(f'{self.drop}/apps/{a}/sync', follow_redirects=False)

        def pairs(self):
            r = cli.get(f'/api/v3/connectors/athletes/{aid}/pairs')
            assert r.status_code == 200, r.text
            return {v['filename'].removeprefix('SYNTHETIC '): v for v in r.json()['videos']}

        def answer(self, pid, action, session=None):
            return cli.post(f'/api/v3/connectors/athletes/{aid}/pairs/{pid}', json={'action': action, 'session_id': session})

        def heart(self, pid):
            return cli.get(f'/api/v3/connectors/athletes/{aid}/pairs/{pid}/heart-rate')

        def trials(self):
            return cli.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['trials']

        def condition(self):
            return next(t['condition'] for t in self.trials() if t['files'][0]['filename'].endswith('.mov'))

        def inbox(self):
            return [f for f in cli.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['files'] if f['filename'].endswith(('.mov', '.mp4'))]
    W.aid, W.rows, W.clips = aid, rows, clips
    return W()


@pytest.mark.parametrize('order', [('intervals', 'dropbox'), ('dropbox', 'intervals')])
def test_garmin_workout_and_dropbox_video_in_any_order(world, order):
    start = world.run('i1')
    world.run('i2', hour=18, title='Training - Trial 2 - Sprint')
    world.clip('IMG_1.mov', start + dt.timedelta(seconds=600), 30)
    world.connect(*order)
    got = world.pairs()['IMG_1.mov']
    assert got['status'] == 'matched' and got['by'] == 'clock' and got['workout']['label'] == 'Training - Trial 1 - Sprint'
    # a sprint video goes to the running part, where the digital twin reads it, on the day the athlete lived
    assert got['part']['key'] == 'P03/gait' and world.inbox()[0]['trial_date'] == world.day.isoformat()
    # the coach sees a heart rate only after the athlete shares it
    assert got['heart_rate'] == 'not_shared' and world.heart(got['id']).status_code == 403
    world.share('biomedical')
    h = world.heart(got['id']).json()
    # SYNTHETIC heart rate is 100 + t // 30: from 600 s to 630 s (both ends) that is 30 x 120 and one 121
    # the clocks say 600 s, but only the start of the exercise in both recordings, or a person's mark, places the clip
    assert h['clip'] is None and h['exercise'] is None and 'Mark one moment' in h['why']
    url = f'/api/v3/connectors/athletes/{world.aid}/pairs/{got["id"]}/start'
    assert world.c.post(url, json={'action': 'set', 'video_s': 0, 'watch_s': 600}).status_code == 200
    h = world.heart(got['id']).json()
    assert h['clip'] == {'from_ms': 600_000, 'to_ms': 630_000, 'exact': True, 'by': 'person', 'u_ms': None, 'samples': 31, 'mean': round((30 * 120 + 121) / 31, 1), 'low': 120, 'high': 121}
    assert h['workout'] == {'samples': 1500, 'mean': 124.5, 'low': 100, 'high': 149}


def test_the_label_names_the_condition_the_clip_is_stored_under(world):
    trial = lambda n: next(t for t in world.trials() if t['files'][0]['filename'].endswith(n))  # noqa: E731
    start = world.run('i1')
    world.run('i2', hour=15, title='Evening', kind='WeightTraining', description='Training - Trial 1 - Lift - Back squat')
    world.run('i3', hour=18, title='Morning run')
    for n, h in (('a.mov', 0), ('b.mov', 3), ('c.mov', 6)):
        world.clip(n, start + dt.timedelta(hours=h, seconds=60))
    world.connect('intervals', 'dropbox')
    assert [trial(n)['condition'] for n in ('a.mov', 'b.mov', 'c.mov')] == ['sprint', 'lift_back_squat', None]
    world.answer(world.pairs()['a.mov']['id'], 'no_workout')
    assert trial('a.mov')['condition'] is None


def test_only_workouts_with_a_label_or_a_video_have_their_samples_fetched(world):
    world.run('i1')
    world.run('i2', hour=8, title='Morning run', days=-4)
    world.connect('intervals')
    with db() as con:
        assert dict(con.execute('SELECT title, samples FROM connector_workouts').fetchall()) == {'Training - Trial 1 - Sprint': 'stored', 'Morning run': 'waiting'}
    world.clip('IMG_2.mov', dt.datetime.combine(world.day - dt.timedelta(days=4), dt.time(13, 5), UTC))
    world.connect('dropbox')                                               # the video asks for that workout's samples at once
    with db() as con:
        assert {r[0] for r in con.execute('SELECT samples FROM connector_workouts')} == {'stored'}
    assert world.pairs()['IMG_2.mov']['workout']['title'] == 'Morning run'


def test_weight_training_is_paired_and_goes_to_the_lifting_part(world):
    start = world.run('i1', title='Lift', kind='WeightTraining', description='Training - Trial 1 - Lift\nSquat 100 kg x 5')
    world.clip('IMG_3.mov', start + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    got = world.pairs()['IMG_3.mov']
    assert (got['status'], got['part']['key'], got['workout']['label']) == ('matched', 'P03/lifting', 'Training - Trial 1 - Lift')
    # it is not offered as a race or timed session
    shown = [e for e in world.c.get(f'/api/v3/connectors/athletes/{world.aid}/incoming').json()['incoming']]
    assert not any(e['counts'].get('activity') for e in shown)


def test_a_person_decides_and_the_choice_stays(world):
    world.run('i1', hour=8)
    world.run('i2', hour=12, title='Training - Trial 2 - Sprint')
    day = world.day.isoformat()
    world.clip(f'{day} a.mp4', None)
    world.connect('intervals', 'dropbox')
    got = world.pairs()[f'{day} a.mp4']
    assert got['status'] == 'ambiguous' and got['workout'] is None and len(got['options']) == 2
    pick = next(o for o in got['options'] if o['label'].startswith('Training - Trial 2'))
    assert world.answer(got['id'], 'confirm', 'nobody').status_code == 422
    assert world.answer(got['id'], 'confirm', pick['id']).status_code == 200
    world.run('i3', hour=15, title='Training - Trial 3 - Sprint')
    world.check('intervals')
    got = world.pairs()[f'{day} a.mp4']
    assert (got['status'], got['workout']['id'], got['decided_by']) == ('confirmed', pick['id'], 'coach')
    world.share('biomedical')
    h = world.heart(got['id']).json()                                       # only the day is known: no second of the workout is claimed
    assert h['clip'] is None and 'Mark one moment' in h['why'] and h['workout']['samples'] == 1500
    assert world.answer(got['id'], 'no_workout').status_code == 200
    got = world.pairs()[f'{day} a.mp4']
    assert got['status'] == 'rejected' and got['workout'] is None and world.heart(got['id']).status_code == 404
    world.answer(got['id'], 'reopen')
    assert world.pairs()[f'{day} a.mp4']['status'] in ('ambiguous', 'pending')


def test_not_this_workout_is_not_offered_again(world):
    start = world.run('i1')
    world.clip('IMG_4.mov', start + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    got = world.pairs()['IMG_4.mov']
    world.answer(got['id'], 'not_this', got['workout']['id'])
    got = world.pairs()['IMG_4.mov']
    assert got['status'] == 'unmatched' and got['options'] == []


def test_a_corrected_title_changes_the_label(world):
    start = world.run('i1', title='Lunch run')
    world.clip('IMG_5.mov', start + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    assert world.pairs()['IMG_5.mov']['workout']['label'] is None
    world.rows[0]['name'] = 'Competition - Trial 1 - Endurance'
    world.check('intervals')
    got = world.pairs()['IMG_5.mov']
    assert got['status'] == 'matched' and got['workout']['label'] == 'Competition - Trial 1 - Endurance'


def test_clips_of_one_workout_are_never_baseline_and_test(world):
    start = world.run('i1')
    for k in range(4):
        world.clip(f'IMG_1{k}.mov', start + dt.timedelta(seconds=60 * (k + 1)))
    world.connect('intervals', 'dropbox')
    assert [f['role'] for f in world.inbox()] == ['baseline'] * 4
    for n, role in ((1, 'baseline'), (2, 'testing')):
        start = world.run(f'j{n}', days=n)
        world.clip(f'IMG_2{n}.mov', start + dt.timedelta(seconds=60))
        world.check('intervals', 'dropbox')
        assert next(f for f in world.inbox() if f['filename'].endswith(f'IMG_2{n}.mov'))['role'] == role


def test_a_failed_download_is_tried_again_and_a_refused_file_is_not(world, monkeypatch):
    start = world.run('i1')
    world.clip('IMG_6.mov', start + dt.timedelta(seconds=60))
    world.clip('IMG_7.mov', start + dt.timedelta(seconds=90))
    real, calls = Dropbox.download, []

    def download(self, tokens, file_id, fh):
        calls.append(file_id)
        if 'IMG_7' in file_id:
            raise FileRefused('A file in the Atlas folder is larger than 2 GB; it was skipped.')
        if len([c for c in calls if 'IMG_6' in c]) == 1:
            raise ConnectorError('Dropbox answered 500 for a file.')
        return real(self, tokens, file_id, fh)
    monkeypatch.setattr(Dropbox, 'download', download)
    world.connect('intervals', 'dropbox')
    assert world.inbox() == [] and 'tried again' in world.c.get(f'/api/v3/connectors/athletes/{world.aid}').text
    for _ in range(2):
        world.check('dropbox')
    assert [f['filename'] for f in world.inbox()] == ['SYNTHETIC IMG_6.mov']
    assert calls.count('id:IMG_6.mov') == 2 and calls.count('id:IMG_7.mov') == 1


def _page(world):
    import re
    html = world.c.get(f'/api/v3/connectors/athletes/{world.aid}/atlas-view').text
    return re.sub(r'<[^>]+>', ' ', re.search(r'id="app-dropbox".*?(?=id="app-|</section>)', html, re.S).group(0))


def _marked_by_an_older_version(world):
    """Older versions wrote only connector_synced, for files that failed as well."""
    with db() as con:
        con.execute('DELETE FROM connector_files')
        for f in demo.dropbox_files():
            con.execute("INSERT OR IGNORE INTO connector_synced VALUES(?,'file',?,NULL,'2026-01-01T00:00:00+00:00')", (f'{world.aid}:dropbox', f'{f["id"]}:{f["content_hash"]}'))
        con.commit()


def test_files_an_older_version_marked_after_a_failed_download_are_fetched_again(world, monkeypatch):
    start = world.run('o1')
    world.clip('IMG_8.mov', start + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')                       # IMG_8 arrives
    world.clip('IMG_9.mov', start + dt.timedelta(seconds=90))
    _marked_by_an_older_version(world)
    calls, real = [], Dropbox.download
    monkeypatch.setattr(Dropbox, 'download', lambda self, t, i, fh: (calls.append(i), real(self, t, i, fh))[1])
    for _ in range(2):
        world.check('dropbox')
    assert calls == ['id:IMG_9.mov']                            # the lost one, once; the one that arrived is left alone
    assert sorted(f['filename'] for f in world.inbox()) == ['SYNTHETIC IMG_8.mov', 'SYNTHETIC IMG_9.mov']
    assert '2 files sent' in _page(world)


def test_a_missing_dropbox_permission_is_said_until_it_is_solved(world, monkeypatch):
    start = world.run('p1')
    world.clip('IMG_3.mov', start + dt.timedelta(seconds=60))
    world.clip('IMG_4.mov', start + dt.timedelta(seconds=90))
    _marked_by_an_older_version(world)
    calls, real = [], Dropbox.download

    def refused(self, tokens, file_id, fh):
        calls.append(file_id)
        self._check(httpx.Response(401, json={'error_summary': 'missing_scope/..', 'error': {'.tag': 'missing_scope', 'required_scope': 'files.content.read'}}), 'a file')
    monkeypatch.setattr(Dropbox, 'download', refused)
    world.connect('intervals', 'dropbox')
    world.check('dropbox')
    assert len(calls) == 2                                      # one try per check, not one per file
    said = _page(world)
    assert 'files.content.read is missing' in said and 'Nothing new sent yet' in said
    assert 'files.content.read is missing' in world.c.get(f'/api/v3/connectors/athletes/{world.aid}').text      # the coach's side
    monkeypatch.setattr(Dropbox, 'download', real)
    world.check('dropbox')
    assert len(world.inbox()) == 2 and 'Last problem' not in _page(world) and '2 files sent' in _page(world)


def test_a_file_the_atlas_cannot_take_stays_listed(world, monkeypatch):
    world.clip('IMG_5.mov', None)

    def refused(self, tokens, file_id, fh):
        raise FileRefused('A file in the Atlas folder is larger than 2 GB; it was skipped.')
    monkeypatch.setattr(Dropbox, 'download', refused)
    world.connect('dropbox')
    for _ in range(2):
        world.check('dropbox')
    assert 'larger than 2 GB' in _page(world) and 'Nothing new sent yet' in _page(world)


@pytest.mark.parametrize('status, body, said', [
    (409, {'error_summary': 'path/not_found/..'}, 'answered 409 for a file (path/not_found)'),
    (401, {'error_summary': 'expired_access_token/.'}, 'refused the access key'),
    (500, None, 'answered 500 for a file')])
def test_dropbox_reasons(status, body, said):
    r = httpx.Response(status, json=body) if body else httpx.Response(status, text='<html>')
    with pytest.raises(ConnectorError, match='.*') as e:
        Dropbox()._check(r, 'a file')
    assert said in str(e.value)


def test_a_pause_asked_by_dropbox_stops_the_round(world, monkeypatch):
    world.clip('a.mov', None)
    world.clip('b.mov', None)
    calls = []

    def download(self, tokens, file_id, fh):
        calls.append(file_id)
        raise RateLimited('Dropbox rate limit reached.', 60)
    monkeypatch.setattr(Dropbox, 'download', download)
    world.connect('dropbox')
    assert calls == ['id:a.mov']


def test_deleting_the_watch_data_or_the_athlete_leaves_no_pair_behind(world):
    start = world.run('i1')
    world.clip('IMG_8.mov', start + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    pid = world.pairs()['IMG_8.mov']['id']
    world.answer(pid, 'confirm', world.pairs()['IMG_8.mov']['workout']['id'])
    world.c.post(f'{world.drop}/wearables/forget/set', data={'connector': 'intervals'}, follow_redirects=False)
    assert world.pairs()['IMG_8.mov']['status'] == 'unmatched'
    with db() as con:
        assert con.execute('SELECT COUNT(*) FROM connector_workouts').fetchone()[0] == 0
    assert world.c.delete(f'/api/v3/athletes/{world.aid}').status_code in (200, 204)
    with db() as con:
        assert con.execute('SELECT COUNT(*) FROM connector_pairs').fetchone()[0] == 0


def test_one_athlete_never_reaches_the_pairs_of_another(world):
    start = world.run('i1')
    world.clip('IMG_9.mov', start + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    got = world.pairs()['IMG_9.mov']
    team = world.c.post('/api/v3/teams', json={'name': 'Other (SYNTHETIC)'}).json()['id']
    other = world.c.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Athlete'}).json()['id']      # the same name on purpose
    link = world.c.post(f'/api/v3/connectors/athletes/{other}/instructions', json={'items': [{'pipeline_id': 'P03', 'module_id': 'gait', 'baselines': 2}], 'note': ''}).json()['link']
    for d in ('biomedical', 'performance'):
        world.c.post(f"{link[link.index('/drop/'):]}/wearables/share/set", data={'domain': d, 'allow': '1'}, follow_redirects=False)
    assert world.c.get(f'/api/v3/connectors/athletes/{other}/pairs').json()['videos'] == []
    assert world.c.post(f'/api/v3/connectors/athletes/{other}/pairs/{got["id"]}', json={'action': 'no_workout'}).status_code == 404
    assert world.c.get(f'/api/v3/connectors/athletes/{other}/pairs/{got["id"]}/heart-rate').status_code == 404


def test_a_video_somebody_put_on_a_shelf_is_not_moved(world):
    start = world.run('i1', kind='Ride')
    world.connect('intervals')
    r = world.c.post(f'{world.drop}/P03/gait', files={'upload': ('SYNTHETIC mine.mov', demo.timed_mp4(start + dt.timedelta(seconds=60), 10, '-0500'))},
                     data={'role': 'baseline', 'date': world.day.isoformat()})
    assert r.status_code == 201
    got = world.pairs()['mine.mov']
    assert got['status'] == 'matched' and got['part']['key'] == 'P03/gait', got


# ---------------------------------------------------------------- found by the independent review, 2026-12-26
def _watch_file(world, start, seconds=1560, bpm=lambda t: 100 + t // 30):
    """The same run from a second source: a SYNTHETIC .tcx file, one sample per second."""
    at = lambda s: (start + dt.timedelta(seconds=s)).strftime('%Y-%m-%dT%H:%M:%SZ')  # noqa: E731
    pts = ''.join(f'<Trackpoint><Time>{at(s)}</Time><DistanceMeters>{3 * s}</DistanceMeters><HeartRateBpm><Value>{bpm(s)}</Value></HeartRateBpm></Trackpoint>' for s in range(seconds))
    doc = (f'<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"><Activities><Activity Sport="Running"><Id>{at(0)}</Id>'
           f'<Lap StartTime="{at(0)}"><TotalTimeSeconds>{seconds}</TotalTimeSeconds><DistanceMeters>{3 * seconds}</DistanceMeters><Track>{pts}</Track></Lap></Activity></Activities></TrainingCenterDatabase>')
    r = world.c.post(f'/api/v3/connectors/athletes/{world.aid}/exports', files={'upload': ('SYNTHETIC w.tcx', doc.encode())})
    assert r.status_code == 201, r.text


def test_nothing_of_a_workout_is_shown_before_the_athlete_shares_training_data(world):
    start = world.run('i1')
    world.clip('IMG_1.mov', start + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    pid = world.pairs()['IMG_1.mov']['id']
    assert world.condition() == 'sprint'
    world.c.post(f'{world.drop}/wearables/share/set', data={'domain': 'performance', 'allow': '0'}, follow_redirects=False)
    r = world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs')
    got = r.json()['videos'][0]
    assert (got['status'], got['workout'], got['options'], got['reasons']) == ('not_shared', None, [], []) and 'Trial 1' not in r.text
    assert 'performance' in r.json()['not_shared'] and world.answer(pid, 'no_workout').status_code == 403 and world.condition() is None


def test_heart_rate_of_a_second_source_is_read_at_the_same_moment(world):
    """The file started 80 s after the watch and has more samples. At 600 s after the watch's start the truth is 100 + 600 // 30 = 120."""
    start = world.run('i1')
    _watch_file(world, start + dt.timedelta(seconds=80), bpm=lambda t: 100 + (t + 80) // 30, seconds=1540)
    world.clip('IMG_1.mov', start + dt.timedelta(seconds=600), 20)
    world.connect('intervals', 'dropbox')
    world.share('biomedical')
    pid = world.pairs()['IMG_1.mov']['id']
    world.c.post(f'/api/v3/connectors/athletes/{world.aid}/pairs/{pid}/start', json={'action': 'set', 'video_s': 0, 'watch_s': 600})
    clip = world.heart(pid).json()['clip']
    assert (clip['samples'], clip['low'], clip['high'], clip['mean']) == (21, 120, 120, 120.0)


def test_a_corrected_match_moves_the_clip_to_the_right_part(world):
    ride = world.run('i1', kind='Ride', title='x')
    world.run('i2', hour=15, kind='WeightTraining', title='Training - Trial 1 - Lift - Squat')
    world.clip('IMG_1.mov', ride + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    got = world.pairs()['IMG_1.mov']
    assert got['part']['key'] == 'P03/cycling'
    world.answer(got['id'], 'confirm', next(o['id'] for o in got['options'] if o['sport'] == 'strength'))
    assert world.pairs()['IMG_1.mov']['part']['key'] == 'P03/lifting' and world.condition() == 'lift_back_squat'


def test_a_rejected_workout_stays_rejected_when_a_second_source_brings_it(world):
    start = world.run('i1')
    _watch_file(world, start)
    world.clip('IMG_1.mov', start + dt.timedelta(seconds=60))
    world.connect('dropbox')
    got = world.pairs()['IMG_1.mov']
    world.answer(got['id'], 'not_this', got['workout']['id'])
    world.connect('intervals')
    got = world.pairs()['IMG_1.mov']
    assert got['status'] == 'unmatched' and got['options'] == []


def test_heart_rate_is_fetched_once_it_may_be_and_once_it_is_ready(world, monkeypatch):
    start = world.run('i1')
    world.clip('IMG_1.mov', start + dt.timedelta(seconds=60))
    real = demo.intervals_streams
    monkeypatch.setattr(demo, 'intervals_streams', lambda *a, **k: [])                        # not processed yet
    allow = lambda v: world.c.post(f'{world.drop}/wearables/collect/set', data={'domain': 'biomedical', 'allow': v}, follow_redirects=False)  # noqa: E731
    allow('0')
    world.connect('intervals', 'dropbox')
    world.share('biomedical')
    monkeypatch.setattr(demo, 'intervals_streams', real)
    world.check('intervals')
    assert world.pairs()['IMG_1.mov']['heart_rate'] == 'none'                                 # the athlete does not let it be stored
    allow('1')
    world.check('intervals')
    assert world.pairs()['IMG_1.mov']['heart_rate'] == 'ready'


def test_no_answer_for_one_video_does_not_hold_up_the_others(world, monkeypatch):
    world.clip('a.mov', None)
    world.clip('b.mov', None)
    real = Dropbox.download

    def download(self, tokens, file_id, fh):
        if 'a.mov' in file_id:
            raise httpx.ReadTimeout('timed out')
        return real(self, tokens, file_id, fh)
    monkeypatch.setattr(Dropbox, 'download', download)
    world.connect('dropbox')
    assert [f['filename'] for f in world.inbox()] == ['SYNTHETIC b.mov']


def test_a_pause_asked_for_heart_rate_is_kept(world, monkeypatch):
    world.run('i1')
    calls = []

    def samples(self, *a):
        calls.append(1)
        raise RateLimited('Intervals.icu rate limit reached.', 3600)
    monkeypatch.setattr(Intervals, 'samples', samples)
    world.connect('intervals')
    world.check('intervals')
    assert len(calls) == 1


def test_a_file_of_endless_small_boxes_is_given_up():
    class Counted(io.BytesIO):
        reads = 0

        def read(self, *a):
            self.reads += 1
            return super().read(*a)
    fh = Counted(b'\0\0\0\x08free' * 50_000)
    assert video_time.facts(fh)['recorded_utc'] is None and fh.reads <= video_time.MAX_BOXES + 1


# ---------------------------------------------------------------- lifts a Garmin saves as "Cardio" (owner's own watch, 2026-12-27)
@pytest.mark.parametrize('title, notes, want', [
    ('Back Squat', '', 'back_squat'), ('Bench', '', 'bench_press'), ('OHP', '', 'overhead_press'), ('Barbell Row', '', 'bent_over_row'),
    ('Cardio', 'Squat 100 kg x 5', 'back_squat'), ('Gym', 'Squat 100 kg x 5\nBench 80 kg x 8', 'several'),
    ('Row', '', None), ('Cardio', '', None), ('Cardio', '20 min easy, felt good', None), ('Treadmill Running', '', None), ('', None, None)])
def test_which_untyped_workouts_are_lifts(title, notes, want):
    assert lift_text.lift_of(title, notes) == want


@pytest.mark.parametrize('kind', ['Workout', 'Cardio'])
def test_a_lift_saved_as_cardio_goes_to_the_lifting_part(world, kind):
    first = world.run('i1', hour=8, title='Back Squat', kind=kind)
    second = world.run('i2', hour=11, title='Row', kind=kind, description='Training - Trial 1 - Lift')
    third = world.run('i3', hour=14, title='Cardio', kind=kind)
    for n, s in (('a.mov', first), ('b.mov', second), ('c.mov', third)):
        world.clip(n, s + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    got = world.pairs()
    assert {n: (v['status'], v['part']['key'], v['workout']['sport']) for n, v in got.items()} == {
        'a.mov': ('matched', 'P03/lifting', 'strength'), 'b.mov': ('matched', 'P03/lifting', 'strength'), 'c.mov': ('matched', 'P03/gait', None)}
    named = {t['files'][0]['filename'][-5:]: t['condition'] for t in world.trials() if t['files'][0]['filename'].endswith('.mov')}
    assert named == {'a.mov': 'lift_back_squat', 'b.mov': 'lift', 'c.mov': None}


def test_a_run_with_the_name_of_a_lift_stays_a_run_and_is_questioned(world):
    start = world.run('i1', title='Training - Trial 1 - Lift', kind='Run')
    world.clip('a.mov', start + dt.timedelta(seconds=60))
    world.connect('intervals', 'dropbox')
    assert (world.pairs()['a.mov']['status'], world.pairs()['a.mov']['workout']['sport']) == ('pending', 'running')


def test_the_title_names_the_lift_and_the_description_the_sets():
    s = {'date': '2026-12-26', 'name': 'Back Squat', 'text': '100 kg x 5\n110 kg x 3', 'loose': True}
    got = lifts.reading(s)['lifts']
    assert [(y['exercise'], [(z['load_kg'], z['reps']) for z in y['sets']]) for y in got] == [('back_squat', [(100, 5), (110, 3)])]
    assert lifts.worth_keeping(s) and lifts.digest(s) != lifts.digest(s | {'name': 'Bench'})
    assert not lifts.worth_keeping(s | {'name': 'Cardio'}) and not lifts.worth_keeping(s | {'text': ''})
    own = s | {'text': 'Bench 80 kg x 8'}                                   # a lift named in the description wins over the title
    assert [y['exercise'] for y in lifts.reading(own)['lifts']] == ['bench_press'] and lifts.digest(own) == lifts.digest(own | {'name': 'x'})


# ---------------------------------------------------------------- lined up on the start of the exercise (start_align.py)
def _sprint(world, monkeypatch, video, start_seconds='21', length=52, on=(9, 51), streams=None):
    """A 52 s treadmill recording, running from second `on`, and a 60 s video in which running was seen at video['start_s']."""
    from backend.atlas.connectors import start_align
    begin = world.run('s1', kind='VirtualRun', moving_time=43, elapsed_time=length)
    world.rows[0].update(start_date=(begin + dt.timedelta(seconds=int(start_seconds))).isoformat().replace('+00:00', 'Z'))
    n = list(range(length))
    data = streams or {'time': n, 'heartrate': [100 + t for t in n], 'velocity_smooth': [4.0 * (on[0] <= t < on[1]) for t in n], 'cadence': [88 * (on[0] <= t < on[1]) for t in n]}
    monkeypatch.setattr(demo, 'intervals_streams', lambda i, types, today=None: [{'type': k, 'data': data[k]} for k in types if k in data])
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'found', 'start_s': None, 'end_s': None, 'count': 100, 'why': None, 'asked': kind} | video)
    world.clip('RUN.mov', begin + dt.timedelta(seconds=21), 60)
    world.connect('intervals', 'dropbox')
    world.share('biomedical')
    return begin


def test_heart_rate_is_lined_up_on_the_first_running_step(world, monkeypatch):
    _sprint(world, monkeypatch, {'start_s': 14.0, 'end_s': 56.0})
    got = world.pairs()['RUN.mov']
    s = got['start']
    assert (got['status'], got['workout']['sport'], s['state'], s['gap_ms'], s['u_ms']) == ('matched', 'running', 'aligned', -5000, 6000)
    assert (s['watch']['start_s'], s['watch']['end_s']) == (9.0, 50.0)
    h = world.heart(got['id']).json()
    assert (h['clip']['by'], h['clip']['from_ms'], h['clip']['to_ms'], h['clip']['exact']) == ('movement', -5000, 55_000, True)
    # heart rate is 100 + t: from 9 s to 50 s that is 109 to 150
    assert h['exercise'] == {'from_ms': 9000, 'to_ms': 50_000, 'samples': 42, 'mean': 129.5, 'low': 109, 'high': 150}
    assert h['seconds'] == [{'s': s, 'bpm': 109 + s} for s in range(0, 45, 5)]


def test_an_uncertain_start_waits_for_a_person_who_can_confirm_mark_and_undo(world, monkeypatch):
    _sprint(world, monkeypatch, {'start_s': 14.0, 'end_s': 56.0, 'state': 'unsure', 'why': 'SYNTHETIC doubt.'})
    say = lambda **k: world.c.post(f'/api/v3/connectors/athletes/{world.aid}/pairs/{pid}/start', json=k)  # noqa: E731
    got = world.pairs()['RUN.mov']
    pid = got['id']
    assert got['start']['state'] == 'check' and got['start']['gap_ms'] == -5000 and got['start']['reasons']
    assert world.heart(pid).json()['clip'] is None                                               # nothing is lined up on a guess
    assert say(action='use').status_code == 200
    assert world.heart(pid).json()['clip']['from_ms'] == -5000 and world.pairs()['RUN.mov']['start']['state'] == 'person'
    assert say(action='use').status_code == 409
    assert say(action='set', video_s=3.5, watch_s=0).status_code == 200                             # the start button, seen in the video
    h = world.heart(pid).json()
    assert (h['clip']['by'], h['clip']['from_ms'], h['exercise']['from_ms']) == ('person', -3500, 10_500)
    for bad in ({'video_s': 61, 'watch_s': 0}, {'video_s': 1, 'watch_s': 60}, {'video_s': 1}, {'video_s': -1, 'watch_s': 0}):
        assert say(action='set', **bad).status_code == 422
    world.check('intervals', 'dropbox')
    assert world.pairs()['RUN.mov']['start']['person'] == {'video_s': 3.5, 'watch_s': 0.0, 'how': 'marked'}
    assert say(action='reset').status_code == 200 and world.pairs()['RUN.mov']['start']['state'] == 'check'
    say(action='set', video_s=3.5, watch_s=0)
    world.answer(pid, 'no_workout')
    assert world.pairs()['RUN.mov']['start'] is None and say(action='use').status_code == 404


def test_a_lift_says_what_the_watch_cannot(world, monkeypatch):
    from backend.atlas.connectors import start_align
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'found', 'start_s': 15.0, 'end_s': 30.0, 'count': 5, 'why': None})
    begin = world.run('l1', kind='Workout', title='Training - Trial 1 - Lift')
    world.clip('LIFT.mov', begin + dt.timedelta(seconds=30), 40)
    world.connect('intervals', 'dropbox')
    got = world.pairs()['LIFT.mov']
    s = got['start']
    assert s['state'] == 'video_only' and s['gap_ms'] is None and s['video']['count'] == 5 and 'heart rate' in s['reasons'][0]       # a 26 min recording
    world.rows[0].update(moving_time=20, elapsed_time=20)
    n = list(range(20))
    monkeypatch.setattr(demo, 'intervals_streams', lambda i, types, today=None: [{'type': 'time', 'data': n}, {'type': 'heartrate', 'data': [100 + t for t in n]}])
    world.c.post(world.drop + '/wearables/forget/set', data={'connector': 'intervals'}, follow_redirects=False)
    world.clips.clear()
    world.clip('LIFT2.mov', begin + dt.timedelta(hours=2), 40)                             # filmed at another time of day
    world.check('intervals', 'dropbox')
    world.share('performance', 'biomedical')
    got = world.pairs()['LIFT2.mov']
    world.answer(got['id'], 'confirm', got['options'][0]['id'])
    assert world.pairs()['LIFT2.mov']['start']['state'] == 'assumed'
    h = world.heart(got['id']).json()                                                     # second 0 of the watch is second 15 of the video
    assert (h['clip']['from_ms'], h['clip']['exact'], h['clip']['by']) == (-15_000, False, 'watch_start')
    assert (h['exercise']['from_ms'], h['exercise']['to_ms'], h['exercise']['low'], h['exercise']['high']) == (0, 15_000, 100, 115)
    assert h['seconds'] == [{'s': 0, 'bpm': 100}, {'s': 5, 'bpm': 105}, {'s': 10, 'bpm': 110}, {'s': 15, 'bpm': 115}]


@pytest.mark.parametrize('late', [0, 20, 40, 59])
def test_a_start_time_typed_to_the_minute_still_pairs(world, monkeypatch, late):
    """The watch was really started `late` seconds after the minute the corrected time says; the video 8 s before it."""
    video = {'start_s': 17.0, 'end_s': 59.0}
    begin = world.run('s1', kind='VirtualRun', moving_time=43, elapsed_time=52)
    world.run('s2', kind='VirtualRun', moving_time=76, elapsed_time=87, title='Training - Trial 1 - Endurance')
    world.rows[1].update(start_date=(begin + dt.timedelta(minutes=2)).isoformat().replace('+00:00', 'Z'), start_date_local=(begin - dt.timedelta(hours=5) + dt.timedelta(minutes=2)).replace(tzinfo=None).isoformat())
    from backend.atlas.connectors import start_align
    monkeypatch.setattr(start_align, 'read', lambda path, kind: {'state': 'found', 'count': 9, 'why': None} | video)
    world.clip('A.mov', begin + dt.timedelta(seconds=late - 8), 60)
    world.clip('B.mov', begin + dt.timedelta(minutes=2, seconds=late - 8), 95)
    world.connect('intervals', 'dropbox')
    got = world.pairs()
    assert got['A.mov']['workout']['label'] == 'Training - Trial 1 - Sprint' and got['B.mov']['workout']['label'] == 'Training - Trial 1 - Endurance'
    assert got['A.mov']['status'] == got['B.mov']['status'] == 'matched'


def test_a_start_time_corrected_later_is_used(world, monkeypatch):
    """One video, one workout and no label: the watch clock was 10 h 39 min behind; the athlete corrects the time in Garmin and the workout is listed again."""
    begin = world.run('s1', kind='VirtualRun', moving_time=43, elapsed_time=52)
    right = dict(world.rows[0])
    wrong = begin - dt.timedelta(hours=10, minutes=39)
    world.rows[0].update(start_date=wrong.isoformat().replace('+00:00', 'Z'), start_date_local=(wrong - dt.timedelta(hours=5)).replace(tzinfo=None).isoformat())
    world.clip('LATE.mov', begin + dt.timedelta(seconds=5), 50)
    world.connect('intervals', 'dropbox')
    assert world.pairs()['LATE.mov']['status'] != 'matched'
    world.rows[0].update(right)
    world.check('intervals')
    assert world.pairs()['LATE.mov']['status'] == 'matched'


def test_the_video_is_read_once_and_again_when_asked(world, monkeypatch):
    from backend.atlas.connectors import start_align
    calls = []
    _sprint(world, monkeypatch, {'start_s': 14.0, 'end_s': 56.0})
    monkeypatch.setattr(start_align, 'read', lambda path, kind: calls.append(kind) or {'state': 'none', 'start_s': None, 'end_s': None, 'count': None, 'why': 'Nothing.'})
    for _ in range(3):
        world.check('intervals', 'dropbox')
        pid = world.pairs()['RUN.mov']['id']
    assert calls == []
    world.c.post(f'/api/v3/connectors/athletes/{world.aid}/pairs/{pid}/start', json={'action': 'again'})
    assert calls == ['running'] and world.pairs()['RUN.mov']['start']['state'] == 'none'
    with db() as con:                                                       # a restart in the middle: tried once more, not for ever
        con.execute("UPDATE connector_starts SET state='waiting', video=NULL, tries=1")
        con.commit()
    world.pairs()
    with db() as con:
        assert tuple(con.execute('SELECT state, tries FROM connector_starts').fetchone()) == ('done', 2)
        con.execute("UPDATE connector_starts SET state='waiting', video=NULL")
        con.commit()
    s = world.pairs()['RUN.mov']['start']
    assert s['state'] == 'failed' and 'interrupted' in s['reasons'][0]
    assert world.c.delete(f'/api/v3/athletes/{world.aid}').status_code == 200
    with db() as con:
        assert con.execute('SELECT COUNT(*) FROM connector_starts').fetchone()[0] == 0


def test_a_video_file_without_a_length_uses_what_was_read():
    start = {'state': 'aligned', 'gap_ms': -5000, 'u_ms': 6000, 'video': {'read_s': 30.9}}
    assert pairing.Pairing.clip_on_watch({'duration_s': None}, start)['to_ms'] == 25_900
    assert pairing.Pairing.clip_on_watch({'duration_s': None}, start | {'state': 'person', 'video': None})['to_ms'] == -5000


def test_a_marked_moment_decides_which_run_the_heart_rate_is_of(world, monkeypatch):
    """Three runs on the watch, the video shows the last one. The mark, not the longest run on the watch, says which."""
    runs = lambda t: 10 <= t <= 52 or 120 <= t <= 160 or 230 <= t <= 270  # noqa: E731
    n = list(range(290))
    _sprint(world, monkeypatch, {'start_s': 10.0, 'end_s': 50.0}, length=290, streams={
        'time': n, 'heartrate': [60 + t / 2 for t in n], 'velocity_smooth': [4.0 * runs(t) for t in n], 'cadence': [88 * runs(t) for t in n]})
    got = world.pairs()['RUN.mov']
    if got['start'] is None:
        world.answer(got['id'], 'confirm')
    url = f"/api/v3/connectors/athletes/{world.aid}/pairs/{got['id']}/start"
    assert world.c.post(url, json={'action': 'set', 'video_s': 10, 'watch_s': 230}).status_code == 200
    h = world.heart(got['id']).json()
    assert (h['exercise']['from_ms'], h['exercise']['to_ms'], h['exercise']['low'], h['exercise']['high']) == (230_000, 270_000, 175, 195)
    world.answer(got['id'], 'no_workout')                                       # the mark goes with the workout it was made on
    r = world.c.post(world.drop + '/wearables/forget/set', data={'connector': 'intervals'}, follow_redirects=False)
    assert r.status_code in (200, 303)
    with db() as con:
        assert con.execute('SELECT person FROM connector_starts').fetchone()[0] is None


# ---------------------------------------------------------------- seconds instead of the time of day (owner 2026-12-27)
def _at(clock, seconds, i, **k):
    return video(f'2026-12-20T{clock}+00:00', seconds, id=i, **k)


def _trial(clock, seconds, i, **k):
    return workout(i, f'2026-12-20T{clock}+00:00', seconds / 60, **k)


def _arrange(videos, workouts):
    return {k: (a['status'], a['workout'], a['by']) for k, a in rules.arrange(videos, lambda v: workouts).items()}


# the owner's evening as it was filmed: two treadmill runs, then five clips of lifts, with a watch 10 h 39 min behind
EVENING = [_at(*x) for x in (('20:05:21', 55, 'v86'), ('20:07:18', 92, 'v87'), ('20:13:39', 82, 'v88'), ('20:27:18', 68, 'v89'), ('20:38:19', 49, 'v90'), ('20:44:11', 36, 'v91'), ('20:45:19', 40, 'v92'))]


def test_a_watch_that_is_hours_off_keeps_the_seconds_between_recordings():
    runs = [_trial('09:26:29', 46, 'sprint', label=L1), _trial('09:28:31', 80, 'endurance')]
    got = _arrange(EVENING, runs)
    assert got.pop('v86') == ('matched', 'sprint', 'gaps') and got.pop('v87') == ('matched', 'endurance', 'gaps')
    assert {s for s, _, _ in got.values()} == {'ambiguous'}                                 # the lifts are not here yet: never given a run
    lifts = [_trial('09:34:52', 75, 'l1', sport='strength'), _trial('09:48:28', 60, 'l2', sport='strength'), _trial('09:59:33', 45, 'l3', sport='strength'), _trial('10:05:20', 33, 'l4', sport='strength')]
    got = _arrange(EVENING, runs + lifts)
    assert {k: w for k, (s, w, _) in got.items() if s == 'matched'} == {'v86': 'sprint', 'v87': 'endurance', 'v88': 'l1', 'v89': 'l2', 'v90': 'l3', 'v91': 'l4'}
    assert got['v92'][0] != 'matched'                                                       # five clips, four lifts


def test_a_watch_a_few_minutes_off_does_not_give_a_clip_the_next_trial():
    """3 minutes off with trials 3 minutes apart: by the time of day clip 1 lies exactly in workout 2."""
    vs = [_at('10:00:00', 60, 'a'), _at('10:03:00', 80, 'b'), _at('10:07:00', 50, 'c')]
    ws = [_trial('10:03:02', 55, '1'), _trial('10:06:03', 75, '2'), _trial('10:10:01', 45, '3')]
    assert {k: v[1] for k, v in _arrange(vs, ws).items()} == {'a': '1', 'b': '2', 'c': '3'}


def test_gaps_that_agree_by_chance_are_only_a_suggestion():
    vs, ws = [_at('10:00:00', 60, 'a'), _at('10:05:00', 80, 'b')], [_trial('15:00:10', 110, '1'), _trial('15:05:12', 170, '2')]
    assert _arrange(vs, ws) == {'a': ('pending', '1', 'gaps'), 'b': ('pending', '2', 'gaps')}
    # three trials 5 minutes apart and two clips 5 minutes apart: two answers are equally good
    ws = [_trial('15:00:10', 60, '1'), _trial('15:05:12', 80, '2'), _trial('15:10:11', 80, '3')]
    assert {s for s, _, _ in _arrange(vs, ws).values()} == {'ambiguous'}
    # one answer of the coach settles the other
    vs[0]['confirmed'] = '2'
    assert _arrange(vs, ws) == {'b': ('matched', '3', 'gaps')}


def test_evenly_spaced_sets_are_never_matched_by_their_gaps():
    """Every 3 minutes: one set further fits as well, also while one workout has not arrived yet, or the watch missed a set."""
    vs = [_at(f'10:{3 * k:02d}:00', 40, f'v{k}') for k in range(3)]
    for hour in (10, 7):                                                                    # the right clock, and 3 hours off
        ws = [_trial(f'{hour:02d}:{3 * k:02d}:07', 40, f'w{k}') for k in range(1, 4)]
        got = _arrange(vs, ws)
        assert all(s != 'matched' or (k, w) in (('v1', 'w1'), ('v2', 'w2')) for k, (s, w, _) in got.items()), got
        got = _arrange(vs[:2], ws[:2])
        assert all(s != 'matched' or (k, w) == ('v1', 'w1') or hour == 7 for k, (s, w, _) in got.items()), got


def test_the_same_routine_on_the_next_day_is_only_suggested():
    vs = [_at('10:00:00', 40, 'a'), _at('10:07:00', 50, 'b'), _at('10:11:00', 45, 'c')]
    ws = [workout(i, f'2026-12-21T17:{m}:05+00:00', 45 / 60) for i, m in (('1', '00'), ('2', '07'), ('3', '11'))]
    for v in vs:
        v['uploaded_utc'] = '2026-12-23T00:00:00+00:00'
    assert {s for s, _, _ in _arrange(vs, ws).values()} == {'pending'}


def test_a_confirmed_answer_does_not_carry_a_clip_of_another_length_or_a_second_clip():
    vs = [_at('10:00:00', 40, 'a', confirmed='1'), _at('10:05:00', 30, 'b')]
    assert _arrange(vs, [_trial('07:00:07', 40, '1'), _trial('07:05:07', 140, '2')])['b'][0] == 'pending'
    assert _arrange([vs[0], _at('10:00:50', 30, 'b')], [_trial('10:00:07', 40, '1')])['b'][0] == 'pending'


def test_unrelated_recordings_are_rarely_matched_by_chance():
    r = np.random.default_rng(7)
    def some(n, lo, hi, make, tag):  # noqa: E306
        return [make(f'{10 + s // 3600:02d}:{s // 60 % 60:02d}:{max(1, s % 60):02d}', int(r.integers(lo, hi)), f'{tag}{k}') for k, s in enumerate(sorted(int(x) for x in r.integers(0, 7200, n)))]
    wrong = 0
    for k in range(200):
        vs = some(3 + k % 3, 20, 60, _at, 'v')
        ws = [w | {'start_utc': w['start_utc'].replace('T1', 'T0')} for w in some(3 + k % 9, 20, 90, _trial, 'w')]        # 10 hours apart
        wrong += any(s == 'matched' for s, _, _ in _arrange(vs, ws).values())
    assert wrong <= 4, wrong                                                                # 2 %


def test_many_recordings_in_one_day_are_not_tried_one_by_one():
    vs, ws = [_at(f'10:{k:02d}:00', 30, f'v{k}') for k in range(60)], [_trial(f'07:{k:02d}:05', 30, f'w{k}') for k in range(60)]
    began = time.monotonic()
    assert not any(s == 'matched' for s, _, _ in _arrange(vs, ws).values()) and time.monotonic() - began < 3


def test_the_order_that_day_is_a_suggestion():
    vs = [_at('10:00:00', 60, 'a'), _at('10:05:00', 80, 'b'), _at('10:20:00', 50, 'c')]
    ws = [_trial('15:00:10', 60, '1'), _trial('15:12:00', 80, '2'), _trial('15:14:00', 50, '3')]
    assert {k: v[:2] for k, v in _arrange(vs, ws).items()} == {'a': ('pending', '1'), 'b': ('pending', '2'), 'c': ('pending', '3')}
    assert _arrange(vs, ws)['b'][2] == 'order'
    assert {s for s, _, _ in _arrange(vs, ws[:2]).values()} == {'ambiguous'}


def test_a_coach_answer_that_the_clocks_contradict_switches_the_clocks_off():
    vs = [_at('10:00:00', 600, 'a', confirmed='1'), _at('12:00:00', 30, 'b')]
    ws = [_trial('07:00:00', 1800, '1'), _trial('11:59:00', 1800, '2')]
    assert _arrange(vs, ws)['b'][0] == 'ambiguous'
    assert _arrange([vs[1]], ws)['b'] == ('matched', '2', 'clock')


# ---------------------------------------------------------------- a watch with another date, and buttons pressed at uneven moments (owner 2026-12-28)
NIGHT = [_at(*x) for x in (('05:43:27', 44, 'fast'), ('05:45:41', 59, 'easy'), ('05:51:58', 66, 'squat'), ('05:57:27', 54, 'bench'), ('06:02:47', 44, 'press'), ('06:05:47', 33, 'row'))]


def _of(day, clock, seconds, i, **k):
    return workout(i, f'2026-12-{day}T{clock}+00:00', seconds / 60, **k)


def _night(day):
    return [_of(day, '19:07:03', 44, 'W-easy'), *(_of(day, c, s, f'W-{i}', sport='strength') for c, s, i in (('19:12:02', 63, 'squat'), ('19:17:43', 47, 'bench'), ('19:23:15', 37, 'press'), ('19:26:24', 27, 'row')))]


def test_a_watch_on_another_date_with_uneven_starts_is_guessed_right():
    """Gaps that differ by up to 33 s, the watch 10 h 39 min behind and so on the day before, and one run whose workout never came."""
    for v in NIGHT:
        v['uploaded_utc'] = '2026-12-20T07:30:00+00:00'
    for day in (19, 20):                                                                    # as recorded, and after a person corrected the date
        ws = _night(day)
        got = rules.arrange(NIGHT, lambda v, ws=ws: ws)
        assert {k: a['workout'] for k, a in got.items()} == {'fast': None} | {k: f'W-{k}' for k in ('easy', 'squat', 'bench', 'press', 'row')}
        assert {a['status'] for k, a in got.items() if k != 'fast'} == {'pending'}          # a suggestion, marked as one
        assert rules.guess(NIGHT, got, ws, {}) == {k: f'W-{k}' for k in ('easy', 'squat', 'bench', 'press', 'row')}
        assert ('another date' in got['squat']['reasons'][0]) == (day == 19) and 'how far the clocks' in got['easy']['reasons'][0]


def test_workouts_that_have_their_video_are_not_given_to_the_next_day():
    """The same routine on two days: the workouts of the first day are matched there, so the clips of the second day wait for their own."""
    first = [_at(c, s, f'v{k}') for k, (c, s) in enumerate((('10:00:00', 40), ('10:07:00', 50), ('10:11:00', 45)))]
    later = [video(f'2026-12-21T{c}+00:00', s, id=f'x{k}', uploaded_utc='2026-12-23T00:00:00+00:00') for k, (c, s) in enumerate((('10:00:09', 40), ('10:07:02', 50), ('10:11:08', 45)))]
    ws = [_of(20, f'10:{m}:05', 45, f'w{k}') for k, m in enumerate(('00', '07', '11'))]
    got = rules.arrange(first + later, lambda v: ws)
    assert [got[f'v{k}']['workout'] for k in range(3)] == ['w0', 'w1', 'w2'] and {got[f'x{k}']['status'] for k in range(3)} == {'unmatched'}


def test_the_clock_difference_of_the_day_never_gives_a_workout_twice_or_from_afar():
    vs = [_at('10:00:00', 60, 'a'), _at('10:07:00', 80, 'b'), _at('10:20:00', 50, 'c'), _at('10:21:10', 50, 'd'), _at('10:40:00', 50, 'e')]
    ws = [_trial('15:00:05', 60, '1'), _trial('15:07:09', 80, '2'), _trial('15:20:02', 50, '3'), _trial('15:44:00', 50, '5')]
    got = _arrange(vs, ws)
    assert [got[k][1] for k in 'abc'] == ['1', '2', '3'] and got['d'][0] != 'matched' and got['d'][1] is None and got['e'][0] != 'matched'
    assert rules.by_shift({k: {'workout': w, 'n': 3, 'sure': True} for k, w in zip('abc', '123')}, vs, ws).keys() == set('abc')


def test_an_activity_deleted_and_sent_again_has_its_new_name(world):
    start = world.run('i1', title='Cardio', kind='Workout', elapsed_time=60, moving_time=60)
    world.clip('a.mov', start + dt.timedelta(seconds=5))
    world.connect('intervals', 'dropbox')
    assert world.pairs()['a.mov']['workout']['title'] == 'Cardio'
    world.rows[0] |= {'id': 'i2', 'name': 'Bench Press'}                                    # deleted in the app, uploaded again and named
    with db() as con:
        con.execute('UPDATE connector_workouts SET updated_at=?', ((dt.datetime.now(UTC) - dt.timedelta(hours=2)).isoformat(),))
        con.commit()
    world.check('intervals')
    got = world.pairs()['a.mov']
    assert (got['workout']['title'], got['workout']['sport'], got['part']['key']) == ('Bench Press', 'strength', 'P03/lifting') and world.condition() == 'lift_bench_press'


def test_a_clip_paired_with_a_watch_on_the_wrong_date_keeps_the_day_of_the_phone(world, monkeypatch):
    monkeypatch.setenv('ATLAS_AUTO_GUESS', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    for k, (minute, name) in enumerate(((0, 'Back Squat'), (5, 'Bench'), (12, 'OHP'), (21, 'Row'))):
        start = world.run(f'i{k}', hour=12, title=name, kind='Workout', elapsed_time=40, moving_time=40)
        world.rows[-1] |= {x: (dt.datetime.fromisoformat(world.rows[-1][x].rstrip('Z')) + dt.timedelta(minutes=minute, seconds=3 * k)).isoformat() + z for x, z in (('start_date_local', ''), ('start_date', 'Z'))}
        world.clip(f'{k}.mov', start + dt.timedelta(hours=14, minutes=minute), seconds=45)
    world.connect('intervals', 'dropbox')
    got = world.pairs()
    assert [got[f'{k}.mov']['workout']['title'] for k in range(4)] == ['Back Squat', 'Bench', 'OHP', 'Row'] and {v['status'] for v in got.values()} == {'guessed'}
    filmed = (world.day + dt.timedelta(days=1)).isoformat()
    assert {t['date'] for t in world.trials() if t['files'][0]['filename'].endswith('.mov')} == {filmed}


@pytest.mark.parametrize('other, seconds, want', [('Back Squat', 40, 'strength'), ('Easy ride', 40, None), ('Back Squat', 1500, None)])
def test_row_among_other_lifts_is_the_barbell_row(world, other, seconds, want):
    world.run('i1', hour=8, title=other, kind='Workout', elapsed_time=60, moving_time=60)
    start = world.run('i2', hour=9, title='Row', kind='Workout', elapsed_time=seconds, moving_time=seconds)
    world.clip('a.mov', start + dt.timedelta(seconds=5))
    world.connect('intervals', 'dropbox')
    assert world.pairs()['a.mov']['workout']['sport'] == want
    assert world.condition() == ('lift_bent_over_row' if want else None)


@pytest.mark.parametrize('kind, part', [('running', 'P03/gait'), ('strength', 'P03/lifting'), (None, None)])
def test_a_clip_without_a_workout_goes_where_it_shows(world, monkeypatch, kind, part):
    from backend.atlas.connectors import start_align
    monkeypatch.setattr(start_align, 'read_any', lambda path: {'state': 'found' if kind else 'none', 'kind': kind, 'start_s': 5.0 if kind else None, 'end_s': 9.0, 'count': 5, 'why': None, 'version': start_align.VERSION})
    world.clip('a.mov', dt.datetime.combine(world.day, dt.time(12), UTC))
    world.connect('dropbox')
    with db() as con:
        first = con.execute('SELECT first_part FROM connector_pairs').fetchone()[0]
    assert world.pairs()['a.mov']['status'] == 'unmatched' and (part is None or world.pairs()['a.mov']['part']['key'] == part) and first in (part, 'P03/gait')


def test_a_confirmed_workout_moves_a_clip_that_was_placed_by_what_it_shows(world, monkeypatch):
    from backend.atlas.connectors import start_align
    monkeypatch.setenv('ATLAS_AUTO_GUESS', '0')
    monkeypatch.setattr(start_align, 'read_any', lambda path: {'state': 'found', 'kind': 'running', 'start_s': 5.0, 'end_s': 9.0, 'count': 5, 'why': None, 'version': start_align.VERSION})
    start = world.run('i1', title='Back squat', kind='WeightTraining', elapsed_time=60, moving_time=60)
    world.clip('a.mov', start + dt.timedelta(hours=3), 40)
    world.connect('intervals', 'dropbox')
    v = world.pairs()['a.mov']
    assert v['status'] == 'pending' and world.pairs()['a.mov']['part']['key'] == 'P03/gait'
    assert world.answer(v['id'], 'confirm', v['workout']['id']).status_code == 200
    v = world.pairs()['a.mov']
    assert (v['status'], v['part']['key']) == ('confirmed', 'P03/lifting') and world.condition() == 'lift_back_squat'


def test_two_gaps_that_agree_only_roughly_do_not_overrule_the_clock():
    """SYNTHETIC times: by chance both clips also lie about as far apart as two other workouts."""
    at = lambda s: (dt.datetime(2026, 12, 20, 10, 0, tzinfo=UTC) + dt.timedelta(seconds=s)).isoformat()  # noqa: E731
    clip = lambda i, s, d: {'id': i, 'recorded_utc': at(s), 'stamp': 'start', 'duration_s': d, 'day': '2026-12-20', 'day_from': 'video', 'uploaded_utc': at(90000), 'label': None, 'shows': None, 'rejected': [], 'confirmed': None}  # noqa: E731
    work = lambda i, s, d: {'id': i, 'start_utc': at(s), 'length_s': d, 'local_date': '2026-12-20', 'utc_offset_min': 0, 'sport': 'strength', 'label': None}  # noqa: E731
    works = [work('w0', 152, 65), work('w1', 318, 63), work('w2', 472, 51)]
    got = rules.arrange([clip('v1', 301, 58), clip('v2', 459, 46)], lambda v: works)
    assert (got['v1']['status'], got['v1']['workout']) == ('matched', 'w1')


# ---------------------------------------------------------------- an app connected before the wearable store existed (owner 2026-12-27)
def _older(w):
    """As the version before the wearable store left it: connected, an older agreement, nothing asked and nothing stored."""
    with db() as con:
        for t in ('connector_workouts', 'connector_measurements', 'connector_signals', 'connector_sessions', 'connector_originals', 'connector_consents'):
            con.execute(f'DELETE FROM {t}')
        con.execute("UPDATE connector_accounts SET consent=? WHERE provider='intervals'", (json.dumps({'version': 'atlas-connector-consent/1', 'text': ['old text']}),))
        con.commit()


def _filings(w):
    return w.c.get(f'/api/v3/connectors/athletes/{w.aid}/filings').json()


def test_an_app_connected_before_the_update_asks_once_more_and_then_works(world):
    when = world.run('r1', days=-7)                                                            # 10 days ago: older than what a later check looks back
    world.clip('a.mp4', when, 30)
    for a in ('intervals', 'dropbox'):
        connect(world.c, world.drop, a)
    _older(world)
    world.check('intervals', 'dropbox')
    stored = lambda: world.c.get(f'/api/v3/connectors/athletes/{world.aid}/wearables').json()['counts']  # noqa: E731
    html = world.c.get(world.drop).text
    assert stored() == [] and '3 answers needed from you' in html and 'I agree, use my Intervals.icu data' in html and 'The original records and every value' in html
    assert 'use my Dropbox data' not in html                                                   # a folder of files brings no watch data
    coach = world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs').json()
    assert coach['needs_yes'] == ['Intervals.icu'] and coach['not_shared'] == ['performance', 'biomedical']
    assert 'agree once more' in next(x for x in _filings(world)['waiting'] if x['need'] == 'workout')['why']

    # sharing alone does not store anything: the yes for the app is a separate answer
    for d in ('performance', 'biomedical'):
        r = world.c.post(f'{world.drop}/wearables/share/set', data={'domain': d, 'allow': '1', 'back': 'page'}, follow_redirects=False)
        assert r.status_code == 303 and r.headers['location'] == world.drop
    world.check('intervals')
    assert stored() == [] and '1 answer needed from you' in world.c.get(world.drop).text

    r = world.c.post(f'{world.drop}/apps/intervals/agree', follow_redirects=False)
    assert r.status_code == 303 and stored() != []                                             # the first check starts by itself
    assert world.pairs()['a.mp4']['status'] == 'matched' and world.pairs()['a.mp4']['workout']
    assert 'needed from you' not in world.c.get(world.drop).text
    with db() as con:
        rows = con.execute("SELECT domain, allowed, text_version FROM connector_consents WHERE connector_id='intervals' ORDER BY domain").fetchall()
        kept = json.loads(con.execute("SELECT consent FROM connector_accounts WHERE provider='intervals'").fetchone()[0])
    assert [tuple(x) for x in rows] == [('biomedical', 1, 'atlas-connector-consent/3'), ('performance', 1, 'atlas-connector-consent/3')]
    assert kept['version'] == 'atlas-connector-consent/3' and kept['before']['text'] == ['old text']      # what was agreed first stays readable
    assert world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs').json()['needs_yes'] == []
    world.c.post(f'{world.drop}/apps/intervals/agree', follow_redirects=False)                  # a second tap adds nothing
    with db() as con:
        assert con.execute("SELECT COUNT(*) FROM connector_consents WHERE connector_id='intervals'").fetchone()[0] == 2


def test_a_no_is_an_answer_and_is_not_asked_again(world):
    connect(world.c, world.drop, 'intervals')
    assert '2 answers needed from you' in world.c.get(world.drop).text                         # connected today: only the sharing is open
    for d in ('performance', 'biomedical'):
        world.c.post(f'{world.drop}/wearables/share/set', data={'domain': d, 'allow': '0', 'back': 'page'}, follow_redirects=False)
    assert 'needed from you' not in world.c.get(world.drop).text
    assert world.c.get(f'/api/v3/connectors/athletes/{world.aid}/wearables').json()['shared'] == []


def test_the_questions_are_for_the_athlete_only(world):
    assert 'needed from you' not in world.c.get(world.drop).text                               # nothing connected, nothing to ask
    connect(world.c, world.drop, 'intervals')
    view = world.c.get(f'/api/v3/connectors/athletes/{world.aid}/atlas-view').text
    assert 'needed from you' not in view and 'My wearable data' in view and 'href="/drop/coach-view/' not in view
    assert world.c.post('/drop/' + 'x' * 43 + '/apps/intervals/agree', follow_redirects=False).status_code == 410


def test_a_scale_is_not_blamed_for_a_missing_workout(world):
    world.clip('a.mp4', dt.datetime.now(UTC) - dt.timedelta(days=3), 30)
    for a in ('withings', 'intervals', 'dropbox'):
        connect(world.c, world.drop, a)
    with db() as con:
        con.execute("DELETE FROM connector_consents WHERE connector_id='withings'")
        con.commit()
    assert 'I agree, use my Withings data' in world.c.get(world.drop).text                     # the athlete is asked about it all the same
    assert world.c.get(f'/api/v3/connectors/athletes/{world.aid}/pairs').json()['needs_yes'] == []
    assert not any('agree once more' in x['why'] for x in _filings(world)['waiting'])


def test_what_the_athlete_stopped_stays_stopped(world):
    connect(world.c, world.drop, 'intervals')
    _older(world)
    stop = lambda d, allow='0': world.c.post(f'{world.drop}/wearables/collect/set', data={'domain': d, 'allow': allow}, follow_redirects=False)  # noqa: E731
    stop('biomedical')
    html = world.c.get(world.drop).text
    assert 'I agree, use my Intervals.icu data' in html and 'You stopped storing this: Body and health' in html
    stop('performance')
    assert 'I agree, use my' not in world.c.get(world.drop).text                               # a yes would store nothing
    world.c.post(f'{world.drop}/apps/intervals/agree', follow_redirects=False)
    with db() as con:
        assert con.execute("SELECT COUNT(*) FROM connector_consents WHERE connector_id='intervals'").fetchone()[0] == 0
