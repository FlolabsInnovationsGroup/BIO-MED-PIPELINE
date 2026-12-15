"""Wahoo connector (owner 2026-12-11): rides and runs recorded on Wahoo come into the athlete's Atlas by themselves.
Demo mode: SYNTHETIC answers on Wahoo's real endpoints; sport and numbers are read from each workout's FIT file."""
import json

import pytest

from backend.atlas.connectors import demo
from test_connector_autosync import _demo_env, ath, connect, db, live  # noqa: F401
from test_atlas_api import cli  # noqa: F401


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv('ATLAS_WAHOO_WEBHOOK_TOKEN', 'synthetic-wahoo-token')


def test_athlete_connects_wahoo_and_the_webhook_brings_new_rides(ath, monkeypatch):
    c, aid, drop = ath
    assert f'href="{drop}/apps/wahoo/go"' in c.get(drop).text
    connect(c, drop, 'wahoo')
    e = live(c, aid, 'wahoo')
    n = len(demo.wahoo_workouts()['workouts'])
    assert e and e['synthetic'] and e['counts']['activity'] == n
    base = f'/api/v3/connectors/athletes/{aid}/exports/{e["export_id"]}'
    it = c.get(base + '/items?kind=activity&days=3650').json()['items'][0]
    assert it['summary']['sport'] == 'cycling' and it['summary']['time_s'] == 2400.0        # from the FIT file
    assert 19_000 <= it['summary']['distance_m'] <= 21_000 and it['summary']['device'] == 'Wahoo (FIT file)'
    with db() as con:
        assert con.execute("SELECT external_user_id FROM connector_accounts WHERE provider='wahoo'").fetchone()[0] == '60606'

    real = demo.wahoo_workouts

    def more(today=None):
        import datetime as dt
        d = real(today)
        d['workouts'].insert(0, {'id': 9999, 'starts': f'{dt.date.today().isoformat()}T06:00:00.000Z', 'name': 'New ride',
                                 'workout_type_id': 0, 'synthetic': True,
                                 'workout_summary': {'distance_accum': 30000.0, 'duration_active_accum': 3600.0, 'heart_rate_avg': 150.0,
                                                     'file': {'url': 'https://cdn.wahooligan.com/syn/9999.fit'}}})
        d['total'] += 1
        return d
    monkeypatch.setattr(demo, 'wahoo_workouts', more)
    hook = {'event': 'workout_summary', 'webhook_token': 'synthetic-wahoo-token', 'user': {'id': 60606}, 'workout_summary': {'id': 1}}
    assert c.post('/api/v3/connectors/wahoo/webhook', json=hook | {'webhook_token': 'nope'}).status_code == 401
    assert c.post('/api/v3/connectors/wahoo/webhook', json=hook).status_code == 200
    assert live(c, aid, 'wahoo')['counts']['activity'] == n + 1
    with db() as con:
        note = json.loads(con.execute("SELECT last_sync_note FROM connector_accounts WHERE provider='wahoo'").fetchone()[0])
    assert note['why'] == 'webhook' and note['new'] == {'activity': 1}
    assert c.post(f'{drop}/apps/wahoo/disconnect', follow_redirects=False).status_code == 303
    assert live(c, aid, 'wahoo')['counts']['activity'] == n + 1           # what was sent stays


def test_wahoo_webhook_refused_without_a_token_set(ath, monkeypatch):
    c, _, _ = ath
    monkeypatch.delenv('ATLAS_WAHOO_WEBHOOK_TOKEN')
    assert c.post('/api/v3/connectors/wahoo/webhook', json={'event': 'workout_summary', 'webhook_token': ''}).status_code == 401
