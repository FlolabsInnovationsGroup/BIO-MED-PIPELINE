"""P08 weather fills itself in (owner 2026-12-23): workouts sent by an app get the weather of their hour in the training city.
SYNTHETIC app data; the weather service is stubbed (no network in the tests)."""
import datetime as dt
import json

import pytest

from backend.atlas import environment
from backend.atlas.adapter_base import AdapterInputError
from backend.atlas.connectors import auto_weather as aw, demo
from backend.atlas.connectors.base import Item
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
    monkeypatch.setattr(demo, 'intervals_lifts', lambda *a, **k: [])          # the demo's gym days would add days of their own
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
    for x in ('WeightTraining', 'Workout', 'HighIntensityIntervalTraining'):      # a gym type gives no place: taken as indoors
        assert aw.indoors({'sport': None, 'source_sport': x}), x
    assert not aw.indoors({'sport': None, 'source_sport': 'Soccer'}) and not aw.indoors({'sport': 'running', 'source_sport': 'Run'})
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


def test_away_and_missing_records_are_not_filled(ath, wx, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    connect(c, drop, 'intervals')
    city(c, aid)
    day = dt.date.today().isoformat()
    queue_one(c, monkeypatch, drop, id='a', start_date=f'{day}T05:40:00Z')       # the watch says UTC+1, Denver is UTC-6/-7

    def none(*a, **k):
        raise AdapterInputError('No weather was found')
    good = environment.weather_at
    monkeypatch.setattr(environment, 'weather_at', none)
    queue_one(c, monkeypatch, drop, id='c')
    tid = team_of(c, aid)
    a = c.get(f'/api/v3/teams/{tid}/training-place').json()['athletes'][0]
    assert (a['away'], a['waiting'], a['days_filled']) == (1, 1, 0) and p08(c, aid) == []
    assert live(c, aid, 'intervals')['counts']['activity'] == 2                    # the workouts themselves always arrive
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


def ago(n):
    return (dt.date.today() - dt.timedelta(days=n)).isoformat()


def test_indoor_workouts_fill_an_indoor_day_marked_as_the_weather_outside(ath, wx, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    connect(c, drop, 'intervals')
    city(c, aid)
    queue_one(c, monkeypatch, drop, id='t', trainer=True)                            # a run without GPS: Intervals.icu says indoor
    t, = p08(c, aid)
    d = doc(c, aid, t)
    assert d['setting'] == 'indoor' and d['atlas_form']['protocol'] == 'conditions_indoor' and 'outside, trained indoors' in d['atlas_form']['label']
    vals, notes, _ = environment.ADAPTER.values_for(environment.ADAPTER.clean(d))
    assert vals['env.temp_c'] == 6.0 and vals['env.wbgt_est_c'] is None and any('weather outside' in n and 'GPS' in n for n in notes)
    a = c.get(f'/api/v3/teams/{team_of(c, aid)}/training-place').json()['athletes'][0]
    assert (a['days_filled'], a['indoor'], a['waiting']) == (1, 1, 0)
    e = environment.ADAPTER.clean(d)
    html = environment.ADAPTER.values_html({'sessions': [{'date': d['date'], 'values': vals, 'detail': {'entry': e}}]})
    assert html.count('Outside, not in the room.') == 4


def test_a_gym_day_gets_its_weather_too(ath, wx, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    connect(c, drop, 'intervals')
    city(c, aid)
    queue_one(c, monkeypatch, drop, id='w', type='WeightTraining', distance=None, start_date_local=f'{ago(1)}T18:00:00')
    t, = p08(c, aid)
    assert t['date'] == ago(1) and doc(c, aid, t)['setting'] == 'indoor' and wx[-1][2] == '18:00'


def test_hot_outside_is_not_a_heat_warning_for_an_indoor_session():
    e = {'date': '2026-07-10', 'setting': 'indoor', 'place_id': NYC, 'weather': {'temp_c': 35.0, 'rh_pct': 60.0}}
    _, notes, _ = environment.ADAPTER.values_for(environment.ADAPTER.clean(e))
    assert any(n.startswith('Heat index outside') for n in notes) and not any('before hard sessions' in n for n in notes)
    _, notes, _ = environment.ADAPTER.values_for(environment.ADAPTER.clean({**e, 'setting': 'outdoor'}))
    assert any('before hard sessions' in n for n in notes)


def test_an_outdoor_workout_takes_over_the_indoor_day_but_not_the_other_way(ath, wx, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [])
    connect(c, drop, 'intervals')
    city(c, aid)
    queue_one(c, monkeypatch, drop, id='in', trainer=True, moving_time=7200)
    assert doc(c, aid, p08(c, aid)[0])['setting'] == 'indoor'
    queue_one(c, monkeypatch, drop, id='out', moving_time=600, start_date_local=f'{ago(0)}T09:00:00')
    t, = p08(c, aid)
    assert doc(c, aid, t)['setting'] == 'outdoor' and doc(c, aid, t)['weather']['session_time'] == '09:00'
    queue_one(c, monkeypatch, drop, id='in2', trainer=True, moving_time=9000)
    t2, = p08(c, aid)
    assert t2['trial_id'] == t['trial_id']


def test_indoor_and_outdoor_days_have_their_own_baselines(ath, wx, monkeypatch):
    c, aid, drop = ath
    days = [{'id': f'x{n}', 'start_date_local': f'{ago(n)}T07:00:00', 'type': 'Run', 'moving_time': 1200, 'distance': 4000.0, 'source': 'SUUNTO',
             'synthetic': True, 'trainer': n in (1, 3)} for n in (6, 5, 4, 3, 1)]
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: days)
    city(c, aid)
    connect(c, drop, 'intervals')
    got = [(t['date'], doc(c, aid, t)['setting'], t['role']) for t in p08(c, aid)]
    assert got == [(ago(6), 'outdoor', 'baseline'), (ago(5), 'outdoor', 'baseline'), (ago(4), 'outdoor', 'testing'),
                   (ago(3), 'indoor', 'baseline'), (ago(1), 'indoor', 'baseline')]


def test_workouts_left_out_as_indoor_before_are_filled_now(tmp_path, wx):
    """The server's table of before 2027-01-01: no indoor column, and the indoor workouts set aside."""
    import sqlite3
    path = tmp_path / 'old.db'
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE weather_days (athlete_id TEXT NOT NULL, date TEXT NOT NULL, digest TEXT NOT NULL, role TEXT NOT NULL, iid TEXT,
      time_s REAL NOT NULL, at TEXT NOT NULL, PRIMARY KEY(athlete_id, date));
      INSERT INTO weather_days VALUES('a','2026-12-01','d','baseline','i',60,'t');
      CREATE TABLE weather_sessions (athlete_id TEXT NOT NULL, item_id TEXT NOT NULL, record TEXT NOT NULL, state TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0,
      next_at TEXT, at TEXT NOT NULL, PRIMARY KEY(athlete_id, item_id));
      INSERT INTO weather_sessions VALUES('a','1','r','indoor',0,NULL,'t'),('a','2','r','done',0,NULL,'t');""")
    con.close()
    import contextlib
    import threading

    @contextlib.contextmanager
    def database():
        k = sqlite3.connect(path)
        k.row_factory = sqlite3.Row
        with k:
            yield k
        k.close()
    for _ in range(2):                                                               # a restart changes nothing more
        aw.AutoWeather(release=None, database=database, lock=threading.RLock(), now=None, utc=None, seal=None, open_=None, keep_file=None, part=None,
                       baselines=None, background=None)
    with database() as k:
        assert [r['state'] for r in k.execute('SELECT state FROM weather_sessions ORDER BY item_id')] == ['waiting', 'done']
        assert k.execute('SELECT indoor FROM weather_days').fetchone()[0] == 0
