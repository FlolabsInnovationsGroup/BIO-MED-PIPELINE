"""Intervals.icu hub connector (owner 2026-12-11): watches linked to Intervals.icu (Garmin, COROS, ...) send sessions
into the athlete's Atlas by themselves. Demo mode: SYNTHETIC answers on Intervals.icu's real endpoints."""
import datetime as dt
import json

import pytest

from backend.atlas.connectors import demo
from backend.atlas.connectors.intervals import Intervals
from test_connector_autosync import _demo_env, ath, connect, db, live  # noqa: F401
from test_atlas_api import cli  # noqa: F401


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv('ATLAS_INTERVALS_WEBHOOK_SECRET', 'synthetic-icu-secret')


def test_records_map_with_known_values():
    p = Intervals()
    a = p._activity({'id': 'i1', 'start_date_local': '2026-12-10T07:15:00', 'type': 'Run', 'name': 'Tempo',
                     'moving_time': 1500, 'distance': 5000.0, 'average_heartrate': 151, 'device_name': 'Garmin Forerunner 965',
                     'source': 'GARMIN_CONNECT'})
    assert (a.kind, a.date, a.summary['sport'], a.summary['time_s'], a.summary['distance_m']) == ('activity', '2026-12-10', 'running', 1500.0, 5000.0)
    assert a.summary['device'] == 'Garmin Forerunner 965 via Intervals.icu'          # Garmin attribution kept
    assert a.title == 'Tempo 5.00 km · 25:00'
    assert p._activity({'id': 's', 'start_date_local': '2026-12-10T07:00:00', 'type': 'Run', 'source': 'STRAVA', 'moving_time': 900}) is None
    assert p._activity({'id': 'y', 'start_date_local': '2026-12-10T07:00:00', 'type': 'Yoga', 'moving_time': 900}) is None
    w = p._weight({'id': '2026-12-10', 'weight': 70.4, 'bodyFat': 11.5})
    assert w.summary['body_mass_kg'] == 70.4 and w.summary['body_fat_pct'] == 11.5
    n = p._night({'id': '2026-12-10', 'hrv': 68.0, 'restingHR': 48, 'sleepSecs': 27000})
    assert n.kind == 'hrv' and n.summary['sleep_h'] == 7.5 and n.summary['hrv_ms'] == 68.0
    assert p._night({'id': '2026-12-10', 'hrv': 900}) is None                          # out of range, nothing else


def test_athlete_connects_intervals_and_webhook_brings_the_new_session(ath, monkeypatch):
    c, aid, drop = ath
    assert f'href="{drop}/apps/intervals/go"' in c.get(drop).text
    connect(c, drop, 'intervals')
    e = live(c, aid, 'intervals')
    assert e and e['source_name'] == 'Intervals.icu (connected account)' and e['synthetic']
    first = e['counts']['activity']
    assert first == len([x for x in demo.intervals_activities() if x.get('source') != 'STRAVA'])   # Strava stub skipped
    assert e['counts']['weight'] == 28 - 14 and e['counts']['hrv'] >= 20     # the newest 14 weigh-ins went into P07 by themselves
    with db() as con:
        assert con.execute("SELECT external_user_id FROM connector_accounts WHERE provider='intervals'").fetchone()[0] == 'i777'

    real = demo.intervals_activities

    def more(today=None):
        return real(today) + [{'id': 'i-new', 'start_date_local': f'{dt.date.today().isoformat()}T06:40:00', 'type': 'Run',
                               'name': 'Test 5 km', 'moving_time': 1440, 'distance': 5000.0, 'average_heartrate': 165,
                               'device_name': 'SYNTHETIC Suunto Race', 'source': 'SUUNTO', 'synthetic': True}]
    monkeypatch.setattr(demo, 'intervals_activities', more)
    hook = {'secret': 'synthetic-icu-secret', 'events': [{'athlete_id': 'i777', 'type': 'ACTIVITY_UPLOADED',
                                                           'timestamp': '2026-12-11T06:50:00Z', 'activity': {'id': 'i-new'}}]}
    assert c.post('/api/v3/connectors/intervals/webhook', json=hook | {'secret': 'wrong'}).status_code == 401
    assert c.post('/api/v3/connectors/intervals/webhook', json=hook).status_code == 200
    assert live(c, aid, 'intervals')['counts']['activity'] == first + 1
    with db() as con:
        note = json.loads(con.execute("SELECT last_sync_note FROM connector_accounts WHERE provider='intervals'").fetchone()[0])
    assert note['why'] == 'webhook' and note['new'] == {'activity': 1}
    c.post('/api/v3/connectors/intervals/webhook', json=hook)                      # sent once only
    assert live(c, aid, 'intervals')['counts']['activity'] == first + 1

    # disconnecting tells Intervals.icu (stops its webhooks) and keeps what was sent
    r = c.post(f'{drop}/apps/intervals/disconnect', follow_redirects=False)
    assert r.status_code == 303
    assert live(c, aid, 'intervals')['counts']['activity'] == first + 1


def test_webhook_refused_without_a_configured_secret(ath, monkeypatch):
    c, _, _ = ath
    monkeypatch.delenv('ATLAS_INTERVALS_WEBHOOK_SECRET')
    assert c.post('/api/v3/connectors/intervals/webhook', json={'secret': '', 'events': []}).status_code == 401


def test_setup_lists_the_intervals_urls(ath):
    c, _, _ = ath
    s = c.get('/api/v3/connectors/setup').json()['apps']['intervals']
    assert s['callback_url'].endswith('/api/v3/connectors/intervals/callback')
    assert '/api/v3/connectors/intervals/webhook' in s['webhook_url']
    assert s['env'] == ['ATLAS_INTERVALS_CLIENT_ID', 'ATLAS_INTERVALS_CLIENT_SECRET']
