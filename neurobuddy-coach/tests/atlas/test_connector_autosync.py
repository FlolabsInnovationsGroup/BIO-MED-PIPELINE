"""Athletes connect Polar / Withings / Concept2 from their own Atlas and new sessions come in by themselves
(owner 2026-12-10). Demo mode: SYNTHETIC provider answers (httpx MockTransport on the providers' real endpoints)."""
import base64
import hashlib
import hmac
import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlparse

import pytest

from backend.atlas.connectors import demo, vault
from test_atlas_api import cli  # noqa: F401


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    monkeypatch.setenv('ATLAS_CONNECTORS_DEMO', '1')
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', base64.b64encode(b'k' * 32).decode())


@pytest.fixture()
def ath(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Connected apps (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Runner'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P11', 'module_id': 'event', 'baselines': 2}], 'note': ''}).json()['link']
    return cli, aid, link[link.index('/drop/'):]


def db():
    path = next(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('coach.sqlite3'))
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


def connect(c, drop, pid):
    page = c.get(f'{drop}/apps/{pid}')
    assert page.status_code == 200 and 'comes into your Atlas by itself' in page.text
    go = c.get(f'{drop}/apps/{pid}/go', follow_redirects=False)
    assert go.status_code == 303
    u = urlparse(go.headers['location'])                 # demo: straight back to the Atlas callback
    assert u.path == f'/api/v3/connectors/{pid}/callback'
    back = c.get(u.path + '?' + u.query)
    assert back.status_code == 200, back.text
    assert f'{drop}#apps' in back.text and 'http-equiv="refresh"' in back.text
    return back


def live(c, aid, pid):
    rows = [e for e in c.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming'] if e['export_id'] == f'live-{aid}-{pid}']
    return rows[0] if rows else None


def test_page_lists_the_apps_to_connect(ath):
    c, aid, drop = ath
    html = c.get(drop).text
    assert 'id="apps"' in html and 'Connect your apps' in html and 'Before you connect' in html
    for pid, name in (('polar', 'Polar'), ('withings', 'Withings'), ('concept2', 'Concept2 Logbook')):
        assert f'href="{drop}/apps/{pid}/go"' in html and f'Connect {name}' in html     # one tap to the sign-in


def test_athlete_connects_concept2_and_new_rows_arrive_by_webhook(ath, monkeypatch):
    c, aid, drop = ath
    connect(c, drop, 'concept2')
    e = live(c, aid, 'concept2')                           # first check: the last 30 days (SYNTHETIC rows every 4 days)
    assert e and e['source_name'] == 'Concept2 Logbook (connected account)' and e['synthetic']
    first = e['counts']['activity']
    assert first == e['unfiled']['activity'] >= 6
    assert c.get('/api/v3/connectors/new').json()['athletes'][aid] >= 1
    assert any(x['export_id'] == e['export_id'] for x in c.get(f'/api/v3/connectors/athletes/{aid}/new').json()['exports'])
    page = c.get(drop).text
    assert 'Connected: sends by itself' in page and f'{first} sessions sent to your Atlas' in page

    # the athlete rows a new 2000 m piece today; Concept2 calls the webhook
    import datetime as dt
    real = demo.concept2_results

    def more(today=None):
        d = real(today)
        d['data'].append({'id': 9999, 'user_id': 1, 'date': f'{dt.date.today().isoformat()} 07:10:00', 'distance': 2000,
                          'type': 'rower', 'time': 4150, 'workout_type': 'FixedDistanceSplits', 'synthetic': True})
        return d
    monkeypatch.setattr(demo, 'concept2_results', more)
    # without the key the webhook is refused (security plan item 10); the setup listing gives the keyed URL
    assert c.post('/api/v3/connectors/concept2/webhook', json={'data': {}}).status_code == 401
    hook = c.get('/api/v3/connectors/setup').json()['apps']['concept2']['webhook_url']
    hook = hook[hook.index('/api/'):]
    r = c.post(hook, json={'data': {'type': 'result-added', 'result': {'id': 9999, 'user_id': 1}}})
    assert r.status_code == 200
    e2 = live(c, aid, 'concept2')
    assert e2['counts']['activity'] == first + 1
    with db() as con:
        note = json.loads(con.execute("SELECT last_sync_note FROM connector_accounts WHERE provider='concept2'").fetchone()[0])
    assert note['why'] == 'webhook' and note['new'] == {'activity': 1}
    # the same webhook again adds nothing (each session is sent once)
    c.post(hook, json={'data': {'type': 'result-updated', 'result': {'id': 9999, 'user_id': 1}}})
    assert live(c, aid, 'concept2')['counts']['activity'] == first + 1

    # the coach files them like any export: 2 baselines + the new piece as the test
    base = f'/api/v3/connectors/athletes/{aid}/exports/{e2["export_id"]}'
    items = c.get(base + '/items?kind=activity&days=3650').json()['items']
    assert items[0]['date'] == dt.date.today().isoformat()
    b = c.post(base + '/import', json={'kind': 'activity', 'role': 'baseline', 'item_ids': [items[1]['id'], items[2]['id']], 'event': '2000 m row'})
    t = c.post(base + '/import', json={'kind': 'activity', 'role': 'testing', 'item_ids': [items[0]['id']], 'event': '2000 m row'})
    assert b.status_code == 201 and t.status_code == 201, (b.text, t.text)
    assert live(c, aid, 'concept2')['unfiled']['activity'] == first + 1 - 3


def test_polar_webhook_is_registered_and_signature_checked(ath):
    c, aid, drop = ath
    connect(c, drop, 'polar')
    assert live(c, aid, 'polar')['counts'].get('activity')
    assert c.post('/api/v3/connectors/polar/webhook', json={'event': 'PING', 'timestamp': 'x'},
                  headers={'Polar-Webhook-Event': 'PING'}).status_code == 200
    body = json.dumps({'event': 'EXERCISE', 'user_id': 4242, 'entity_id': 'abc', 'timestamp': 'x'}).encode()
    bad = c.post('/api/v3/connectors/polar/webhook', content=body, headers={'Polar-Webhook-Event': 'EXERCISE', 'Polar-Webhook-Signature': '00'})
    assert bad.status_code == 401
    sig = hmac.new(b'synthetic-polar-signing-key', body, hashlib.sha256).hexdigest()   # the demo create-webhook answer's key
    ok = c.post('/api/v3/connectors/polar/webhook', content=body,
                headers={'Polar-Webhook-Event': 'EXERCISE', 'Polar-Webhook-Signature': sig, 'Content-Type': 'application/json'})
    assert ok.status_code == 200
    with db() as con:
        note = json.loads(con.execute("SELECT last_sync_note FROM connector_accounts WHERE provider='polar'").fetchone()[0])
    assert note['why'] == 'webhook' and note['new'] == {}


def test_withings_subscribes_and_notify_needs_its_key(ath):
    c, aid, drop = ath
    connect(c, drop, 'withings')
    e = live(c, aid, 'withings')
    assert e['counts'].get('weight') and e['counts'].get('sleep')
    with db() as con:
        row = con.execute("SELECT id, notify FROM connector_accounts WHERE provider='withings'").fetchone()
    vault.init(next(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('coach.sqlite3')).parent)
    cb = vault.open_(row['notify'], f'notify:{row["id"]}')['callback']
    assert cb.startswith('http://testserver/api/v3/connectors/withings/notify?k=')
    path = cb[len('http://testserver'):]
    assert c.head('/api/v3/connectors/withings/notify').status_code == 200        # Withings' URL check
    assert c.post('/api/v3/connectors/withings/notify', data={'userid': '31337', 'appli': '1'}).status_code == 401
    assert c.post(path, data={'userid': '31337', 'appli': '1', 'startdate': '1', 'enddate': '2'}).status_code == 200


def test_disconnect_from_the_athlete_page_keeps_what_was_sent(ath):
    c, aid, drop = ath
    connect(c, drop, 'concept2')
    n = live(c, aid, 'concept2')['counts']['activity']
    r = c.post(f'{drop}/apps/concept2/disconnect', follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'] == f'{drop}#apps'
    assert c.get(f'/api/v3/connectors/athletes/{aid}').json()['accounts'] == []
    assert live(c, aid, 'concept2')['counts']['activity'] == n          # sent sessions wait for the coach
    assert 'Connect Concept2 Logbook' in c.get(drop).text
    connect(c, drop, 'concept2')                                          # connecting again sends nothing twice
    assert live(c, aid, 'concept2')['counts']['activity'] == n


def test_apps_are_behind_the_face_scan(ath, monkeypatch):
    c, aid, drop = ath
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    assert c.get(f'{drop}/apps/polar').status_code == 401
    assert c.get(f'{drop}/apps/polar/go', follow_redirects=False).status_code == 401
    assert c.post(f'{drop}/apps/polar/disconnect', follow_redirects=False).status_code == 401


def test_coach_view_has_no_connect_buttons(ath):
    c, aid, drop = ath
    html = c.get(f'/api/v3/connectors/athletes/{aid}/atlas-view').text
    assert 'Connect your apps' in html and 'class="appgo"' not in html
