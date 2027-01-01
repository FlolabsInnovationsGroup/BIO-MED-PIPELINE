"""Garmin connection and body fat scales that file themselves (owner 2026-12-23). SYNTHETIC answers only."""
import datetime as dt
import io
import json

import httpx
import pytest

from backend.atlas.connectors import demo, weighins
from backend.atlas.connectors.base import TokenSet
from backend.atlas.connectors.garmin import Garmin
from backend.atlas.connectors.intervals import Intervals
from backend.atlas.connectors.withings import Withings
from test_connector_autosync import _demo_env, ath, connect, db, live  # noqa: F401
from test_atlas_api import cli, wait  # noqa: F401

REAL_WELLNESS = demo.intervals_wellness

UID = 'SYNTHETIC-GARMIN-USER'
TODAY = dt.date.today()


def epoch(day, hh, mm=0):
    """Unix seconds of a local time at UTC+1 (offset 3600 is sent next to it)."""
    return int(dt.datetime.combine(day, dt.time(hh, mm), dt.timezone.utc).timestamp()) - 3600


def comp(day, kg, fat, hh=6, mm=45, sid=None):
    rec = {'userId': UID, 'summaryId': sid or f'bc-{day}-{hh}', 'measurementTimeInSeconds': epoch(day, hh, mm),
           'measurementTimeOffsetInSeconds': 3600, 'weightInGrams': int(kg * 1000), 'synthetic': True}
    return rec | ({'bodyFatInPercent': fat} if fat is not None else {})


def wellness_with_fat(today=None):
    """Intervals.icu wellness of an athlete who switched the scale's body fat on there."""
    return [w | {'bodyFat': 14.0} for w in REAL_WELLNESS(today)]


def push_path(c):
    url = c.get('/api/v3/connectors/setup').json()['apps']['garmin']['push_url']
    return url[url.index('/api/'):]


def trials(c, aid):
    ts = c.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P07&module_id=intake').json()['trials']
    return [t for t in ts if t['source'].endswith(weighins.SUFFIX)]          # not the food-app days


def doc(c, aid, t):
    return c.get(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/file').json()


@pytest.fixture()
def garmin(ath, monkeypatch):  # noqa: F811
    """Connected, nothing sent yet."""
    c, aid, drop = ath
    monkeypatch.setenv('ATLAS_GARMIN_CLIENT_ID', 'garmin-cid')
    monkeypatch.setattr(demo, 'garmin_push', lambda today=None, user_id=UID: {'sleeps': [], 'activities': [], 'bodyComps': []})
    connect(c, drop, 'garmin')
    path = push_path(c)

    def push(**body):
        r = c.post(path, json=body, headers={'garmin-client-id': 'garmin-cid'})
        assert r.status_code == 200, r.text
        return r.json()
    return c, aid, drop, push


# ------------------------------------------------------------------ provider
def test_sign_in_uses_garmins_current_token_address_and_reads_permissions():
    seen = []

    def answer(req):
        seen.append(str(req.url))
        if req.url.path.endswith('/oauth/token'):
            return httpx.Response(200, json={'access_token': 'a', 'refresh_token': 'r2', 'expires_in': 86400})
        if req.url.path.endswith('/user/permissions'):
            return httpx.Response(200, json=['ACTIVITY_EXPORT'])
        return httpx.Response(200, json={'userId': 'u1'})
    p = Garmin(httpx.MockTransport(answer))
    t = p.after_connect(p.exchange_code('code', 'https://x/cb', 'v'), 'acc')
    assert seen[0] == 'https://diauth.garmin.com/di-oauth2-service/oauth/token'
    assert t.user_id == 'u1' and t.extra['permissions'] == ['ACTIVITY_EXPORT']
    assert 'sleep and weigh-ins' in p.warning(t) and 'workouts' not in p.warning(t)
    new = p.refresh(t)                                                    # a refresh keeps what is known
    assert new.refresh_token == 'r2' and new.extra['permissions'] == ['ACTIVITY_EXPORT'] and new.user_id == 'u1'
    assert p.warning(TokenSet('a')) is None                               # unknown is not "switched off"


def test_body_composition_maps_with_known_values_and_an_odd_record_hides_nothing():
    p, day = Garmin(), TODAY - dt.timedelta(days=1)
    items = p.list_items(None, 'weight', day, TODAY, [{'weightInGrams': 'x', 'measurementTimeInSeconds': 'y'}, comp(day, 71.25, 12.34)])
    assert len(items) == 1
    s = items[0].summary
    assert (s['body_mass_kg'], s['body_fat_pct'], s['body_fat_method'], s['time_local']) == (71.25, 12.3, 'bia_scale', '06:45')
    a = {'summaryId': 'a', 'activityType': 'RUNNING', 'durationInSeconds': 1500, 'distanceInMeters': 5000, 'deviceName': 'Forerunner 965',
         'maxHeartRateInBeatsPerMinute': 181, 'startTimeInSeconds': epoch(day, 7), 'startTimeOffsetInSeconds': 3600}
    got = p.list_items(None, 'activity', day, TODAY, [{'activityType': 'RUNNING', 'durationInSeconds': 5}, a])
    assert [g.summary['device'] for g in got] == ['Garmin Forerunner 965'] and got[0].summary['max_hr_bpm'] == 181


# ------------------------------------------------------------------ push endpoint
def test_push_needs_the_secret_address_and_arrives_at_once(garmin):
    c, aid, drop, push = garmin
    body = {'bodyComps': [comp(TODAY, 72.0, 12.5)]}
    hdr = {'garmin-client-id': 'garmin-cid'}                               # public: proves nothing on its own
    assert c.post('/api/v3/connectors/garmin/push/wrong', json=body, headers=hdr).status_code == 401
    assert c.post('/api/v3/connectors/garmin/push', json=body, headers=hdr).status_code in (404, 405)
    assert c.post(push_path(c), json=body, headers={'garmin-client-id': 'other-app'}).status_code == 401
    assert trials(c, aid) == []
    assert c.post(push_path(c), json=body).json() == {'stored': 1}         # the header may be missing
    assert len(trials(c, aid)) == 1                                        # no hourly wait
    assert c.post(push_path(c), json=['odd']).json() == {'stored': 0}
    assert c.post(push_path(c), json={'bodyComps': 'odd', 'sleeps': ['odd', None]}).json() == {'stored': 0}


def test_consent_does_not_promise_earlier_days(ath):  # noqa: F811
    c, _, drop = ath
    text = c.get(f'{drop}/apps/garmin').text
    assert 'only sends what you sync after connecting' in text and 'your last 30 days' not in text


def test_a_switched_off_permission_is_shown_and_clears(garmin):
    c, aid, drop, push = garmin
    push(userPermissionsChange=[{'userId': UID, 'permissions': ['ACTIVITY_EXPORT']}])
    page = c.get(drop).text
    assert 'Garmin is not allowed to send sleep and weigh-ins' in page and 'Connected: sends by itself' in page
    push(userPermissionsChange=[{'userId': UID, 'permissions': ['ACTIVITY_EXPORT', 'HEALTH_EXPORT']}])
    assert 'is not allowed to send' not in c.get(drop).text


def test_deregistration_of_an_old_connection_is_ignored(garmin, monkeypatch):
    c, aid, drop, push = garmin
    status = lambda: c.get(f'/api/v3/connectors/athletes/{aid}').json()['accounts'][0]['status']
    push(deregistrations=[{'userId': UID}])                                # Garmin still answers for this athlete
    assert status() == 'connected'
    monkeypatch.setattr(Garmin, 'grant_active', lambda self, t: False)
    push(deregistrations=[{'userId': UID}])
    assert status() == 'revoked'


def test_a_rescored_night_replaces_the_first_version_and_a_late_sync_is_not_lost(garmin):
    c, aid, drop, push = garmin
    day = TODAY - dt.timedelta(days=9)                                     # the watch was synced 9 days late
    night = {'userId': UID, 'summaryId': 'n1', 'calendarDate': day.isoformat(), 'startTimeInSeconds': epoch(day - dt.timedelta(days=1), 22),
             'startTimeOffsetInSeconds': 3600, 'durationInSeconds': 28800, 'deepSleepDurationInSeconds': 7200,
             'lightSleepDurationInSeconds': 14400, 'validation': 'AUTO_TENTATIVE', 'synthetic': True}
    push(sleeps=[night])
    hours = lambda: [i['summary']['sleep_h'] for i in c.get(f'/api/v3/connectors/athletes/{aid}/exports/live-{aid}-garmin/items?kind=sleep').json()['items']]
    assert hours() == [6.0]
    push(sleeps=[night | {'lightSleepDurationInSeconds': 18000, 'validation': 'ENHANCED_FINAL'}])
    assert hours() == [7.0]


# ------------------------------------------------------------------ weigh-ins
def test_scale_weigh_ins_file_themselves_one_test_at_a_time(garmin):
    c, aid, drop, push = garmin
    days = [TODAY - dt.timedelta(days=n) for n in (4, 3, 2, 1, 0)]
    push(bodyComps=[comp(days[0], 72.0, 12.0), comp(days[1], 72.4, 12.4)])
    assert [t['role'] for t in trials(c, aid)] == ['baseline', 'baseline']
    push(bodyComps=[comp(days[2], 71.8, 12.2)])
    push(bodyComps=[comp(days[3], 71.6, 11.9)])                            # newer, before any import: the last test steps back
    by = {t['date']: t['role'] for t in trials(c, aid)}
    assert by == {d.isoformat(): r for d, r in zip(days, ['baseline'] * 3 + ['testing'])}
    # evening and morning on one day: the earliest reading with body fat counts, whichever arrives first
    push(bodyComps=[comp(days[4], 73.1, 13.5, hh=20)])
    push(bodyComps=[comp(days[4], 71.5, None, hh=5), comp(days[4], 71.7, 12.1, hh=7)])
    ts = trials(c, aid)
    assert len(ts) == 5
    e = doc(c, aid, next(t for t in ts if t['date'] == days[4].isoformat()))
    assert (e['body_mass_kg'], e['body_fat_pct'], e['weigh_in']['time_local'], e['foods']) == (71.7, 12.1, '07:45', [])
    assert e['atlas_form']['protocol'] == 'weigh_in_garmin'
    assert not (live(c, aid, 'garmin') or {'counts': {}})['counts'].get('weight')       # the 5 o'clock weight has the day's reading beside it
    push(bodyComps=[comp(days[4], 71.7, 12.1, hh=7)])                      # sent again: nothing new
    assert len(trials(c, aid)) == 5


def test_a_weight_without_body_fat_is_filed_too(garmin):
    """Owner 2027-01-01: a weight alone also goes into P07."""
    c, aid, drop, push = garmin
    push(bodyComps=[comp(TODAY, 72.4, None, hh=19), comp(TODAY, 72.0, None, hh=6)])
    (t,) = trials(c, aid)
    e = doc(c, aid, t)
    assert (e['body_mass_kg'], e['body_fat_pct'], e['body_fat_method'], e['foods']) == (72.0, None, None, [])      # the earliest of the day
    assert '% fat' not in e['atlas_form']['label'] and not (live(c, aid, 'garmin') or {'counts': {}})['counts'].get('weight')
    push(bodyComps=[comp(TODAY, 72.1, 12.0, hh=8)])                        # a reading with body fat is the better one of the day
    (t,) = trials(c, aid)
    assert (doc(c, aid, t)['body_mass_kg'], doc(c, aid, t)['body_fat_pct']) == (72.1, 12.0)
    push(bodyComps=[comp(TODAY, 71.9, None, hh=5)])                        # and is not replaced by a weight alone
    assert [doc(c, aid, t)['body_mass_kg'] for t in trials(c, aid)] == [72.1]


def test_a_weight_that_waited_from_before_is_filed_at_the_next_check(garmin, monkeypatch):
    c, aid, drop, push = garmin
    with monkeypatch.context() as m:
        m.setattr(weighins, 'has_weight', lambda i: False)                  # the app before this change
        push(bodyComps=[comp(TODAY - dt.timedelta(days=1), 82.0, None)])
    assert trials(c, aid) == [] and live(c, aid, 'garmin')['counts'] == {'weight': 1}
    push(bodyComps=[comp(TODAY, 81.5, None)])
    assert sorted(doc(c, aid, t)['body_mass_kg'] for t in trials(c, aid)) == [81.5, 82.0]
    assert not (live(c, aid, 'garmin') or {'counts': {}})['counts'].get('weight')


def test_which_account_gives_the_weight_of_a_day(garmin, monkeypatch):
    """Garmin without body fat does not keep out the body fat of Intervals.icu; a Polar profile is not a scale."""
    c, aid, drop, push = garmin
    yday = TODAY - dt.timedelta(days=1)
    push(bodyComps=[comp(yday, 72.0, None)])
    monkeypatch.setattr(demo, 'intervals_wellness', wellness_with_fat)
    connect(c, drop, 'intervals')
    day = [t for t in trials(c, aid) if t['date'] == yday.isoformat()]
    assert [t['source'] for t in day] == ['Intervals.icu weigh-in'] and doc(c, aid, day[0])['body_fat_pct'] == 14.0
    s = weighins.strength
    assert s(True, 'polar') > s(False, 'garmin') > s(False, 'intervals') > s(False, 'polar') and s(True, 'garmin') > s(True, 'intervals')


def test_weights_alone_make_a_p07_report(garmin):
    c, aid, drop, push = garmin
    for n, kg in enumerate((72.0, 72.4, 71.8, 70.0)):
        push(bodyComps=[comp(TODAY - dt.timedelta(days=3 - n), kg, None)])
    filed = file_all(c, aid)
    assert [r for _, r in filed] == ['baseline'] * 3 + ['testing']
    j = wait(c, f'/api/v3/jobs/{c.post("/api/v3/jobs", json={"mode": "athlete", "target_id": aid, "pipeline_id": "P07", "module_id": "intake"}).json()["id"]}')
    assert j['status'] == 'completed', j
    rid = next(x for x in c.get('/api/v3/reports').json()['reports'] if x['pipeline_id'] == 'P07')['report_id']
    html = c.get(f'/api/v3/reports/{rid}/html').text
    assert 'Weight only: no body fat was sent' in html and 'Body fat and 7-day mean' not in html and 'Body weight and 7-day mean' in html
    ev = {e['metric_id']: e for e in c.get(f'/api/v3/reports/{rid}/evidence').json()['evidence']}
    assert not [m for m in ev if 'fat' in m]                               # nothing is made up
    kg = ev['body.mass_kg']                                                # 72.0, 72.4, 71.8: mean 72.0667, SD 0.30551
    assert kg['baseline'] == pytest.approx(72.0667, abs=1e-3) and kg['z'] == pytest.approx(-6.764, abs=.01)


def test_the_log_of_a_server_from_before_gets_the_new_column(tmp_path):
    import sqlite3
    import threading
    con = sqlite3.connect(tmp_path / 'x.db')
    con.row_factory = sqlite3.Row
    con.execute('CREATE TABLE weighin_days (athlete_id TEXT NOT NULL, date TEXT NOT NULL, source TEXT NOT NULL, digest TEXT NOT NULL, role TEXT NOT NULL, '
                'iid TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(athlete_id, date))')
    con.execute("INSERT INTO weighin_days VALUES('a','2026-12-30','garmin','d','baseline','i','t')")
    for _ in range(2):                                                     # and a second start changes nothing
        weighins.WeighIns(database=lambda: con, lock=threading.Lock(), now=None, keep_file=None, part=None, baselines=None, release=None)
    assert [tuple(r) for r in con.execute('SELECT source, fat FROM weighin_days')] == [('garmin', 1)]


def test_an_imported_weigh_in_is_never_rewritten(garmin):
    c, aid, drop, push = garmin
    push(bodyComps=[comp(TODAY, 72.0, 12.0)])
    t = trials(c, aid)[0]
    c.post(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/imported', json={'role': 'baseline'})
    push(bodyComps=[comp(TODAY, 70.0, 10.0)])
    assert [doc(c, aid, x)['body_mass_kg'] for x in trials(c, aid)] == [72.0]


def file_all(c, aid):
    """What the coach's Import does with each trial (formEntry in v2/atlas.js)."""
    out = []
    for t in sorted(trials(c, aid), key=lambda t: (t['role'] == 'testing', t['date'])):
        e = doc(c, aid, t)
        meta = e.pop('atlas_form')
        sh = c.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P07', 'module_id': 'intake', 'role': t['role'],
                                             'protocol': meta['protocol'], 'label': meta['label'], 'measurement_date': e['date']}).json()
        r = c.post(f'/api/v3/shelves/{sh["id"]}/files', files=[('uploads', (t['files'][0]['filename'], io.BytesIO(json.dumps(e).encode())))])
        assert r.status_code == 201, r.text
        out.append((sh, t['role']))
    return out


def provenance(sid):
    with db() as con:
        return json.loads(con.execute('SELECT provenance FROM atlas_shelves WHERE id=?', (sid,)).fetchone()[0])


def test_the_filed_weigh_ins_make_a_p07_report(garmin):
    c, aid, drop, push = garmin
    vals = [(72.0, 12.0), (72.4, 12.4), (71.8, 12.2), (71.6, 13.9)]
    for n, (kg, fat) in enumerate(vals):
        push(bodyComps=[comp(TODAY - dt.timedelta(days=3 - n), kg, fat)])
    filed = file_all(c, aid)
    test = filed[-1][0]
    assert [r for _, r in filed] == ['baseline'] * 3 + ['testing']
    pv = provenance(test['id'])
    assert pv['provider'] == 'garmin' and pv['ai_allowed'] is True and pv['synthetic'] is True
    job = c.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': aid, 'pipeline_id': 'P07', 'module_id': 'intake'})
    assert job.status_code == 202, job.text
    j = wait(c, f'/api/v3/jobs/{job.json()["id"]}')
    assert j['status'] == 'completed', j
    reps = [x for x in c.get('/api/v3/reports').json()['reports'] if x['pipeline_id'] == 'P07']
    rid = reps[0]['report_id']
    html = c.get(f'/api/v3/reports/{rid}/html').text
    assert 'Weigh-in' in html and '13.9 %' in html and 'Body fat and 7-day mean' in html and 'Vitamins, minerals' not in html
    ev = json.dumps(c.get(f'/api/v3/reports/{rid}/evidence').json())
    assert '12.2' in ev                                                    # the baseline mean of 12.0, 12.4 and 12.2


def test_withings_scale_files_too_and_stays_out_of_the_ai(ath):  # noqa: F811
    c, aid, drop = ath
    connect(c, drop, 'withings')
    ts = trials(c, aid)
    assert len(ts) == weighins.KEEP_DAYS and sum(t['role'] == 'testing' for t in ts) == 1
    assert max(ts, key=lambda t: t['date'])['role'] == 'testing'
    sh, _ = file_all(c, aid)[0]
    pv = provenance(sh['id'])
    assert pv['ai_allowed'] is False and 'forbid' in pv['ai_note'] and sh['label'].endswith('no AI')


# ------------------------------------------------------------------ the same thing through two apps
def test_intervals_method_is_accepted_by_p07():
    w = Intervals()._weight({'id': '2026-12-10', 'weight': 70.4, 'bodyFat': 11.5})
    e, label = weighins.entry(w, Intervals())
    from backend.atlas.nutrition import ADAPTER
    v, _, _ = ADAPTER.values_for(ADAPTER.clean(e))
    assert v['body.fat_pct_other'] == 11.5 and v['body.fat_pct_bia_scale'] is None and v['diet.energy_kcal'] is None


def test_garmin_and_intervals_do_not_send_the_same_thing_twice(garmin, monkeypatch):
    c, aid, drop, push = garmin
    yday = TODAY - dt.timedelta(days=1)
    run = {'userId': UID, 'summaryId': 'run1', 'activityType': 'RUNNING', 'durationInSeconds': 1500, 'distanceInMeters': 5000.0,
           'deviceName': 'SYNTHETIC Forerunner', 'startTimeInSeconds': epoch(yday, 7, 15), 'startTimeOffsetInSeconds': 3600, 'synthetic': True}
    push(activities=[run], bodyComps=[comp(yday, 72.0, 12.0)])
    icu = lambda i, hhmm: {'id': i, 'start_date_local': f'{yday}T{hhmm}:00', 'type': 'Run', 'name': 'Run', 'moving_time': 1490,
                           'distance': 5000.0, 'device_name': 'SYNTHETIC Garmin Forerunner', 'source': 'GARMIN_CONNECT', 'synthetic': True}
    monkeypatch.setattr(demo, 'intervals_wellness', wellness_with_fat)
    monkeypatch.setattr(demo, 'intervals_activities', lambda today=None: [icu('i1', '07:16'), icu('i2', '18:00')])
    connect(c, drop, 'intervals')
    assert live(c, aid, 'intervals')['counts']['activity'] == 1            # the evening run only
    ts = trials(c, aid)                                                    # Intervals.icu passes the scale's readings on: skipped
    assert {t['source'] for t in ts} == {'Garmin weigh-in'} and len(ts) == 1
    push(activities=[run | {'summaryId': 'run2', 'startTimeInSeconds': epoch(yday, 18, 1)}])
    assert live(c, aid, 'garmin')['counts']['activity'] == 1               # and the other way round


def test_garmins_own_reading_replaces_the_relayed_one(ath, monkeypatch):  # noqa: F811
    c, aid, drop = ath
    monkeypatch.setenv('ATLAS_GARMIN_CLIENT_ID', 'garmin-cid')
    monkeypatch.setattr(demo, 'garmin_push', lambda today=None, user_id=UID: {'sleeps': [], 'activities': [], 'bodyComps': []})
    monkeypatch.setattr(demo, 'intervals_wellness', wellness_with_fat)
    connect(c, drop, 'intervals')
    assert {t['source'] for t in trials(c, aid)} == {'Intervals.icu weigh-in'}
    n = len(trials(c, aid))
    yday = max(t['date'] for t in trials(c, aid))
    connect(c, drop, 'garmin')
    c.post(push_path(c), json={'bodyComps': [comp(dt.date.fromisoformat(yday), 72.0, 12.0)]})
    ts = trials(c, aid)
    assert len(ts) == n and next(t for t in ts if t['date'] == yday)['source'] == 'Garmin weigh-in'


def test_deleting_the_athlete_removes_the_weigh_in_log(garmin):
    c, aid, drop, push = garmin
    push(bodyComps=[comp(TODAY, 72.0, 12.0)])
    assert c.delete(f'/api/v3/athletes/{aid}').status_code == 200
    with db() as con:
        assert con.execute('SELECT COUNT(*) FROM weighin_days').fetchone()[0] == 0


def test_withings_summary_has_a_time_to_pick_the_morning():
    i = Withings()._weight({'grpid': 1, 'date': epoch(TODAY, 6, 30), 'measures': [{'type': 1, 'unit': -3, 'value': 70000}, {'type': 6, 'unit': -2, 'value': 1210}]}, 'UTC')
    assert i.summary['time_local'] == '05:30' and weighins.has_fat(i)
