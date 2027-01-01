"""P08 weather fills itself in (owner 2026-12-23): workouts sent by an app get the weather of their hour in the training city.
SYNTHETIC app data; the weather service is stubbed (no network in the tests)."""
import datetime as dt
import gzip
import json

import pytest

from backend.atlas import environment
from backend.atlas.adapter_base import AdapterInputError
from backend.atlas.connectors import auto_weather as aw, demo, exports, synthetic_exports as se
from backend.atlas.connectors.base import ConnectorError, Item
from backend.atlas.connectors.intervals import Intervals
from test_connector_autosync import _demo_env, ath, connect, db, live  # noqa: F401
from test_atlas_api import cli, wait  # noqa: F401

DENVER, LONDON, NYC = '5419384', '2643743', '5128581'


@pytest.fixture()
def wx(monkeypatch):
    """Stubbed weather: temperature = the hour asked for. calls holds (place, date, time)."""
    calls = []

    def fake(place_id, day, hhmm, opener=None, now=None):
        calls.append((place_id, day, hhmm))
        return {'temp_c': float(hhmm[:2]), 'rh_pct': 50.0, 'wind_ms': 2.0, 'precip_mm': 0.0, 'cloud_pct': 25, 'source': 'meteostat',
                'kind': 'observed', 'forecast_time': f'{day}T{hhmm}:00Z', 'fetched_at': dt.datetime.now().isoformat(),
                'station': {'id': 'SYN1', 'name': 'SYNTHETIC station', 'distance_km': 3.0}}
    monkeypatch.setattr(environment, 'weather_at', fake)
    return calls


def p08(c, aid):
    return sorted(c.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P08&module_id=conditions').json()['trials'], key=lambda t: t['date'])


def doc(c, aid, t):
    return c.get(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/file').json()


def team_of(c, aid):
    return next(t['id'] for t in c.get('/api/v3/directory').json()['teams'] if any(a['id'] == aid for a in t['athletes']))


def city(c, aid, pid=DENVER):
    r = c.put(f'/api/v3/teams/{team_of(c, aid)}/training-place', json={'place_id': pid})
    assert r.status_code == 200, r.text
    return r.json()


def test_start_time_on_the_training_citys_clock():
    # 13:30 UTC on 10 Dec = 06:30 in Denver (UTC-7); an app reporting UTC-7 agrees, one reporting UTC+1 was elsewhere
    s = {'date': '2026-12-10', 'start_local': '06:30', 'start_utc': '2026-12-10T13:30:00+00:00'}
    assert aw.when(s, 'America/Denver') == (dt.datetime(2026, 12, 10, 6, 30), '')
    assert aw.when({**s, 'utc_offset_min': -420}, 'America/Denver')[1] == ''
    assert aw.when({**s, 'utc_offset_min': 60}, 'America/Denver') == (None, 'away')
    # Wahoo files only know UTC: 02:00 UTC is 19:00 the evening before in Denver
    assert aw.when({'date': '2026-12-10', 'start_local': '02:00', 'start_utc': '2026-12-10T02:00:00Z'}, 'America/Denver')[0] == dt.datetime(2026, 12, 9, 19, 0)
    # an offset without a UTC start is enough to see a trip; summer time counts (London is UTC+1 in July)
    assert aw.when({'date': '2026-07-10', 'start_local': '07:00', 'utc_offset_min': 60}, 'Europe/London')[0] == dt.datetime(2026, 7, 10, 7, 0)
    assert aw.when({'date': '2026-07-10', 'start_local': '07:00', 'utc_offset_min': 120}, 'Europe/London')[1] == 'away'
    assert aw.when({'date': '2026-07-10', 'start_local': '07:00'}, 'Europe/London')[0] == dt.datetime(2026, 7, 10, 7, 0)
    assert aw.when({'date': '2026-07-10', 'start_local': None}, 'Europe/London') == (None, 'no time')


def test_indoor_sessions_and_offsets_from_the_apps():
    for x in ('TREADMILL_RUNNING', 'cycling indoor_cycling', 'VirtualRide', 'SWIMMING LAP_SWIMMING', 'SkiErg'):
        assert aw.is_indoor(x), x
    for x in ('Run', 'ROAD_BIKING', 'OpenWaterSwim', 'TrailRun', 'Rowing', 'running generic'):
        assert not aw.is_indoor(x), x
    p, base = Intervals(), {'id': 'i', 'type': 'Ride', 'moving_time': 900, 'start_date_local': '2026-12-10T07:15:00'}
    assert p._activity(base).summary['utc_offset_min'] is None
    a = p._activity({**base, 'start_date': '2026-12-10T14:15:00Z', 'trainer': True})
    assert a.summary['utc_offset_min'] == -420 and aw.session_of(a)['indoor'] is True


def test_no_city_waits_then_the_city_fills_every_workout_in(ath, wx):
    c, aid, drop = ath
    connect(c, drop, 'intervals')
    assert p08(c, aid) == [] and wx == []                            # nothing is guessed without a city
    tid = team_of(c, aid)
    st = c.get(f'/api/v3/teams/{tid}/training-place').json()
    n = live(c, aid, 'intervals')['counts']['activity']
    assert st['place'] is None and st['athletes'][0]['waiting'] == n
    assert c.put(f'/api/v3/teams/{tid}/training-place', json={'place_id': '1'}).status_code == 422
    st = city(c, aid)
    assert st['place']['label'].startswith('Denver') and st['athletes'][0]['days_filled'] == n and st['athletes'][0]['waiting'] == 0
    ts = p08(c, aid)
    assert len(ts) == n and {x[2] for x in wx} == {'07:15'}
    assert [t['role'] for t in ts] == ['baseline'] * (n - 1) + ['testing'] and ts[0]['source'] == 'Weather (automatic)'
    d = doc(c, aid, ts[-1])
    assert d['weather']['temp_c'] == 7.0 and d['weather']['session_time'] == '07:15' and d['synthetic'] is True
    assert d['atlas_form']['label'].startswith('SYNTHETIC Denver') and d['place_id'] == DENVER
    parts = {(p['pipeline_id'], p['module_id']): p for p in c.get(f'/api/v3/connectors/athletes/{aid}/new').json()['parts']}
    assert len(parts['P08', 'conditions']['testing']) == 1           # the coach's Import picks it up
    c.post(f'{drop}/apps/intervals/sync', follow_redirects=False)
    assert len(p08(c, aid)) == n and len(wx) == n                     # nothing twice


def test_the_filed_day_makes_a_p08_report(ath, wx):
    c, aid, drop = ath
    city(c, aid)
    connect(c, drop, 'intervals')
    for t in p08(c, aid)[-3:]:                                         # what the page's formEntry does
        d = doc(c, aid, t)
        meta = d.pop('atlas_form')
        sh = c.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P08', 'module_id': 'conditions', 'role': t['role'],
                                             'protocol': meta['protocol'], 'label': meta['label'], 'measurement_date': d['date']}).json()
        r = c.post(f'/api/v3/shelves/{sh["id"]}/files', files={'uploads': (t['files'][0]['filename'], json.dumps(d), 'application/json')})
        assert r.status_code == 201, r.text
        c.post(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/imported', json={'role': t['role']})
    job = c.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': aid, 'pipeline_id': 'P08', 'module_id': 'conditions'})
    assert job.status_code == 202, job.text
    j = wait(c, f'/api/v3/jobs/{job.json()["id"]}')
    assert j['status'] == 'completed', j
    rep = [r for r in c.get('/api/v3/reports').json()['reports'] if r['pipeline_id'] == 'P08']
    html = c.get(f'/api/v3/reports/{rep[0]["report_id"]}/html').text
    assert 'SYNTHETIC station' in html and 'not read from the workout' in html and 'SYNTHETIC' in html


def queue_one(c, monkeypatch, drop, **kw):
    """One more SYNTHETIC Intervals.icu workout today, brought in by a sync."""
    real = demo.intervals_activities
    row = {'id': 'i-new', 'start_date_local': f'{dt.date.today().isoformat()}T06:40:00', 'type': 'Run', 'moving_time': 1440,
           'distance': 5000.0, 'source': 'SUUNTO', 'synthetic': True, **kw}
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: real(today) + [row])
    with db() as con:
        con.execute("UPDATE connector_accounts SET last_sync_at=?", ((dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).isoformat(),))
    con.commit()
    c.post(f'{drop}/apps/intervals/sync', follow_redirects=False)


def test_away_indoor_and_missing_records_are_not_filled(ath, wx, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    connect(c, drop, 'intervals')
    city(c, aid)
    day = dt.date.today().isoformat()
    queue_one(c, monkeypatch, drop, id='a', start_date=f'{day}T05:40:00Z')       # the watch says UTC+1, Denver is UTC-6/-7
    queue_one(c, monkeypatch, drop, id='b', type='VirtualRun')

    def none(*a, **k):
        raise AdapterInputError('No weather was found')
    good = environment.weather_at
    monkeypatch.setattr(environment, 'weather_at', none)
    queue_one(c, monkeypatch, drop, id='c')
    tid = team_of(c, aid)
    a = c.get(f'/api/v3/teams/{tid}/training-place').json()['athletes'][0]
    assert (a['away'], a['indoor'], a['waiting'], a['days_filled']) == (1, 1, 1, 0) and p08(c, aid) == []
    assert live(c, aid, 'intervals')['counts']['activity'] == 3                    # the workouts themselves always arrive
    monkeypatch.setattr(environment, 'weather_at', good)
    city(c, aid)                                                                    # asks again for what is still open
    a = c.get(f'/api/v3/teams/{tid}/training-place').json()['athletes'][0]
    assert (a['away'], a['waiting'], a['days_filled']) == (1, 0, 1)


def test_a_day_typed_by_the_athlete_wins_and_takes_the_weather(ath, wx, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    connect(c, drop, 'intervals')
    city(c, aid)
    queue_one(c, monkeypatch, drop)
    day = dt.date.today().isoformat()
    assert [t['date'] for t in p08(c, aid)] == [day]
    link = c.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P08', 'module_id': 'conditions', 'baselines': 2}], 'note': ''}).json()['link']
    drop = link[link.index('/drop/'):]
    html = c.get(f'{drop}/form').text
    assert 'fills in by itself (training city: Denver' in html
    r = c.post(f'{drop}/form/P08/conditions', data={'role': 'testing', 'date': day, 'setting': 'outdoor', 'jl': '4'}, files={'x': ('', b'')})
    assert r.status_code == 201, r.text
    ts = p08(c, aid)
    assert len(ts) == 1 and not ts[0]['source']                                     # one day, the athlete's
    d = doc(c, aid, ts[0])
    assert d['jet_lag_rating'] == 4 and d['weather']['temp_c'] == 6.0 and d['place_id'] == DENVER
    queue_one(c, monkeypatch, drop, id='later', moving_time=9000)                   # a longer workout does not replace it
    assert len(p08(c, aid)) == 1


def test_athlete_city_overrides_the_team_and_deleting_the_team_removes_it(ath, wx, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    connect(c, drop, 'intervals')
    city(c, aid)
    r = c.put(f'/api/v3/athletes/{aid}/training-place', json={'place_id': LONDON}).json()
    assert r['place']['from'] == 'athlete' and r['place']['label'].startswith('London')
    queue_one(c, monkeypatch, drop)
    assert wx[-1][0] == LONDON
    assert c.put(f'/api/v3/athletes/{aid}/training-place', json={'place_id': None}).json()['place']['from'] == 'team'
    assert c.delete(f'/api/v3/teams/{team_of(c, aid)}').status_code == 200
    with db() as con:
        for t in ('weather_team_place', 'weather_athlete_place', 'weather_sessions', 'weather_days'):
            assert con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] == 0, t


def test_a_model_value_is_replaced_by_the_station_record(ath, wx, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    connect(c, drop, 'intervals')
    city(c, aid)
    good = environment.weather_at
    monkeypatch.setattr(environment, 'weather_at', lambda *a, **k: {**good(*a, **k), 'kind': 'model', 'temp_c': 1.0})
    queue_one(c, monkeypatch, drop)
    first = p08(c, aid)
    assert doc(c, aid, first[0])['weather']['temp_c'] == 1.0
    monkeypatch.setattr(environment, 'weather_at', good)
    city(c, aid)                                                     # checks the open workouts again, like the 3-hourly retry
    now = p08(c, aid)
    assert len(now) == 1 and now[0]['trial_id'] != first[0]['trial_id'] and now[0]['role'] == first[0]['role']
    assert doc(c, aid, now[0])['weather']['temp_c'] == 6.0


# ---- a workout without GPS: the watch's own file decides (owner 2027-01-01). FIT sub_sport: 0 generic, 1 treadmill, 2 street, 3 trail,
# 4 track, 17 lap_swimming, 58 virtual_activity
def watch_file(sub_sport, sport='running'):
    return se.fit_activity(sport, dt.datetime(2026, 12, 10, 13, tzinfo=dt.timezone.utc), 1440, 5000, 150, sub_sport=sub_sport)


NO_GPS = {'trainer': True, 'file_type': 'fit', 'stream_types': ['time', 'heartrate', 'distance']}


@pytest.mark.parametrize('sub_sport,said', [(0, ''), (1, 'indoor'), (2, 'outdoor'), (3, 'outdoor'), (4, ''), (45, 'indoor'), (58, 'indoor')])
def test_what_the_watchs_file_says(sub_sport, said):
    data = watch_file(sub_sport)
    assert exports.fit_setting(data) == said == exports.fit_setting(gzip.compress(data))


def test_every_profile_named_is_one_the_fit_profile_has():
    from fitdecode.profile import FIELD_TYPES
    assert exports.FIT_INDOOR | exports.FIT_OUTDOOR <= set(FIELD_TYPES['sub_sport'].enum.values())
    assert not exports.FIT_INDOOR & exports.FIT_OUTDOOR


def test_only_the_file_of_a_workout_without_gps_is_asked_for():
    def asks(**kw):
        x = {'id': 'i', 'type': 'Run', 'moving_time': 900, 'start_date_local': '2026-12-10T07:15:00', **NO_GPS, **kw}
        s = aw.session_of(Intervals()._activity(x))
        return s['check'], aw.state_of(s)
    assert asks() == (True, 'checking') == asks(trainer=None)
    assert asks(stream_types=['time', 'latlng']) == (False, 'indoor')                 # GPS and the athlete's own tick: indoors, not downloaded
    assert asks(trainer=None, stream_types=['time', 'latlng']) == (False, 'waiting')
    assert asks(type='VirtualRun') == (False, 'indoor')
    assert asks(trainer=False) == (False, 'waiting')                                  # the athlete unticked Indoor
    assert asks(file_type='gpx') == asks(stream_types=None) == asks(stream_types=[]) == (False, 'indoor')


@pytest.fixture()
def files(monkeypatch):
    """SYNTHETIC files by workout id, and the ids that were downloaded."""
    have, asked = {}, []

    def one(activity_id):
        asked.append(activity_id)
        if isinstance(have.get(activity_id), Exception):
            raise have[activity_id]
        return have.get(activity_id)
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    monkeypatch.setattr(demo, 'intervals_file', one)
    return have, asked


def line(c, aid):
    a = c.get(f'/api/v3/teams/{team_of(c, aid)}/training-place').json()['athletes'][0]
    return a['days_filled'], a['indoor'], a['unclear'], a['waiting']


@pytest.mark.parametrize('data,after', [(watch_file(2), (1, 0, 0, 0)), (watch_file(1), (0, 1, 0, 0)), (watch_file(0), (0, 0, 1, 0)),
                                        (None, (0, 0, 1, 0)), (b'SYNTHETIC not a FIT file', (0, 0, 1, 0))])
def test_a_run_without_gps_follows_the_watchs_file(ath, wx, files, monkeypatch, data, after):
    c, aid, drop = ath
    have, asked = files
    have['i-new'] = data
    connect(c, drop, 'intervals')
    city(c, aid)
    queue_one(c, monkeypatch, drop, **NO_GPS)
    assert line(c, aid) == after and len(p08(c, aid)) == len(wx) == after[0]
    queue_one(c, monkeypatch, drop, **NO_GPS)
    assert asked == ['i-new'] and line(c, aid) == after                               # the file is read once


def test_a_pool_swim_never_gets_weather_and_a_plain_swim_stays_as_it_was(ath, wx, files, monkeypatch):
    c, aid, drop = ath
    have, asked = files
    connect(c, drop, 'intervals')
    city(c, aid)
    have['pool'], have['plain'] = watch_file(17), watch_file(0)
    queue_one(c, monkeypatch, drop, id='pool', type='Swim', **NO_GPS | {'trainer': None})
    assert line(c, aid) == (0, 1, 0, 0) and wx == []
    queue_one(c, monkeypatch, drop, id='plain', type='Swim', **NO_GPS | {'trainer': None})
    assert line(c, aid) == (1, 1, 0, 0)


def test_unticking_indoor_in_intervals_brings_the_weather(ath, wx, files, monkeypatch):
    c, aid, drop = ath
    have, asked = files
    have['i-new'] = watch_file(0)
    connect(c, drop, 'intervals')
    city(c, aid)
    queue_one(c, monkeypatch, drop, **NO_GPS)
    assert line(c, aid) == (0, 0, 1, 0)
    queue_one(c, monkeypatch, drop, **NO_GPS | {'trainer': None})                     # unticked, however Intervals.icu writes it
    assert line(c, aid) == (1, 0, 0, 0) and asked == ['i-new']


def test_a_file_that_cannot_be_read_now_is_asked_again(ath, wx, files, monkeypatch):
    c, aid, drop = ath
    have, asked = files
    have['i-new'], have['other'] = ConnectorError('Intervals.icu answered 500 for the file of a workout.'), watch_file(1)
    connect(c, drop, 'intervals')
    city(c, aid)
    queue_one(c, monkeypatch, drop, **NO_GPS)
    assert line(c, aid) == (0, 0, 0, 1) and wx == []                                  # not decided: nothing is filled in
    queue_one(c, monkeypatch, drop, id='other', **NO_GPS)
    assert line(c, aid) == (0, 1, 0, 1)                                              # one bad file does not hold up the next
    have['i-new'] = watch_file(3)
    queue_one(c, monkeypatch, drop, **NO_GPS)
    assert line(c, aid) == (1, 1, 0, 0) and asked.count('other') == 1


def test_workouts_left_out_before_this_version_are_read_too(ath, wx, files, monkeypatch):
    c, aid, drop = ath
    have, asked = files
    connect(c, drop, 'intervals')
    city(c, aid)
    queue_one(c, monkeypatch, drop, **NO_GPS | {'stream_types': None})                # as the version before stored it: indoor, no file
    assert line(c, aid) == (0, 1, 0, 0) and asked == []
    have['i-new'] = watch_file(2)
    queue_one(c, monkeypatch, drop, **NO_GPS)
    assert line(c, aid) == (1, 0, 0, 0)
