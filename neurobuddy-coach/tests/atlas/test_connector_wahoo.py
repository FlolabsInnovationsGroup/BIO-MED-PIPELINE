"""Wahoo connector (owner 2026-12-11): rides and runs recorded on Wahoo come into the athlete's Atlas by themselves.
Demo mode: SYNTHETIC answers on Wahoo's real endpoints; sport and numbers are read from each workout's FIT file."""
import datetime as dt
import json

import httpx
import pytest

from backend.atlas.connectors import demo, wahoo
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


def test_only_a_missing_profile_is_let_through(caplog):
    from backend.atlas.connectors.base import ConnectorError, TokenSet
    asked = []

    def ask(code, body):
        def answer(r):
            asked.append((r.method, r.url.path))
            return httpx.Response(204) if r.method == 'DELETE' else httpx.Response(code, json=body)
        return wahoo.Wahoo(httpx.MockTransport(answer)).after_connect(TokenSet('syn', None, None, None), 'x').user_id
    assert ask(200, {'id': 60606}) == '60606' and ask(404, {'error': 'Not found'}) is None
    assert ask(422, {'errors': {'birth': ["can't be blank"], 'email': ['a@b.c is taken 5551234']}}) is None
    assert "422 (birth can't be blank; email is taken)" in caplog.text and '@' not in caplog.text and '5551234' not in caplog.text
    assert ('DELETE', '/v1/permissions') not in asked
    for code in (401, 403, 500):
        asked.clear()
        with pytest.raises(ConnectorError):
            ask(code, {})
        assert ('DELETE', '/v1/permissions') in asked                     # a key that is not kept is given back


def test_a_refused_workout_list_says_why():
    from backend.atlas.connectors.base import ConnectorError, TokenSet
    w = wahoo.Wahoo(httpx.MockTransport(lambda r: httpx.Response(422, json={'error': 'Profile is incomplete'})))
    with pytest.raises(ConnectorError, match=r'Wahoo answered 422 for workouts \(Profile is incomplete\)'):
        w.list_items(TokenSet('syn', None, None, None), 'activity', dt.date(2026, 12, 1), dt.date(2026, 12, 31))


def test_an_account_without_a_profile_connects_and_is_named_later(ath, monkeypatch):
    c, aid, drop = ath
    who = {'id': None}
    monkeypatch.setattr(wahoo.Wahoo, 'late_user_id', lambda self, t: who['id'])
    connect(c, drop, 'wahoo')
    assert live(c, aid, 'wahoo')['counts']['activity'] == len(demo.wahoo_workouts()['workouts'])      # the workouts come without it
    ext = "SELECT external_user_id, status FROM connector_accounts WHERE provider='wahoo'"
    with db() as con:
        assert tuple(con.execute(ext).fetchone()) == (None, 'connected')
        con.execute("UPDATE connector_accounts SET last_sync_at='2026-01-01T00:00:00+00:00' WHERE provider='wahoo'")
        con.commit()
    who['id'] = '60606'
    assert c.post(f'{drop}/apps/wahoo/sync', follow_redirects=False).status_code == 303
    with db() as con:
        assert tuple(con.execute(ext).fetchone()) == ('60606', 'connected')


def test_a_late_name_that_belongs_to_another_athlete_stops_the_connection(ath, monkeypatch):
    c, aid, drop = ath
    who = {'id': None}
    monkeypatch.setattr(wahoo.Wahoo, 'late_user_id', lambda self, t: who['id'])
    connect(c, drop, 'wahoo')
    team = c.post('/api/v3/teams', json={'name': 'Other (SYNTHETIC)'}).json()['id']
    other = c.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Other'}).json()['id']
    with db() as con:
        con.execute("INSERT INTO connector_accounts(id, athlete_id, provider, external_user_id, status, connected_at, updated_at) "
                    "VALUES('other', ?, 'wahoo', '60606', 'connected', '2026-01-01', '2026-01-01')", (other,))
        con.execute("UPDATE connector_accounts SET last_sync_at='2026-01-01T00:00:00+00:00' WHERE athlete_id=?", (aid,))
        con.commit()
    n = live(c, aid, 'wahoo')['counts']['activity']
    who['id'] = '60606'
    monkeypatch.setattr(demo, 'enabled', lambda: False)
    monkeypatch.setenv('ATLAS_WAHOO_CLIENT_ID', 'synthetic-id')
    monkeypatch.setenv('ATLAS_WAHOO_CLIENT_SECRET', 'synthetic-secret')
    c.post(f'{drop}/apps/wahoo/sync', follow_redirects=False)
    with db() as con:
        r = con.execute('SELECT status, tokens, last_error FROM connector_accounts WHERE provider=\'wahoo\' AND athlete_id=?', (aid,)).fetchone()
    assert r[0] == 'revoked' and r[1] is None and 'another athlete' in r[2] and live(c, aid, 'wahoo')['counts']['activity'] == n
