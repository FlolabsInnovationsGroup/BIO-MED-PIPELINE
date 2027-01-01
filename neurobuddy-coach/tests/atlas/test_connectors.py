"""Connectors (owner 2026-12-08): the coach links an athlete's Garmin / Polar / Withings / Concept2 account through the
provider's own sign-in window, then files chosen sessions as baseline or testing. Everything here runs in demo mode
against SYNTHETIC provider responses (httpx MockTransport answering the providers' real endpoints)."""
import base64
import datetime as dt
import json
import sqlite3
from urllib.parse import parse_qs, urlparse

import pytest

from backend.atlas.connectors import base, demo, mapping, sports, vault
from backend.atlas.connectors.registry import get

from test_atlas_api import cli, wait  # noqa: F401


@pytest.fixture()
def dcli(cli, monkeypatch):     # noqa: F811
    monkeypatch.setenv('ATLAS_CONNECTORS_DEMO', '1')
    return cli


@pytest.fixture(autouse=True)
def _demo_env(monkeypatch):
    monkeypatch.setenv('ATLAS_CONNECTORS_DEMO', '1')
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', base64.b64encode(b'k' * 32).decode())


def _athlete(cli, name='SYNTHETIC Connector athlete'):
    team = cli.post('/api/v3/teams', json={'name': 'Connectors (SYNTHETIC)'}).json()['id']
    return cli.post('/api/v3/athletes', json={'team_id': team, 'name': name}).json()['id']


def _connect(cli, aid, pid):
    r = cli.post(f'/api/v3/connectors/athletes/{aid}/{pid}/start', json={'consent': True})
    assert r.status_code == 200, r.text
    u = urlparse(r.json()['authorize_url'])
    page = cli.get(u.path + '?' + u.query)
    assert page.status_code == 200, page.text
    assert 'is connected' in page.text
    return parse_qs(u.query)['state'][0]


def _db(cli):
    import os
    from pathlib import Path
    path = next(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('coach.sqlite3'))
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


# ---------------------------------------------------------------- unit level
def test_vault_round_trip_and_tamper(tmp_path):
    vault.init(tmp_path)
    blob = vault.seal({'access_token': 'secret-AT'}, 'acc-1')
    assert blob.startswith('v1:') and 'secret-AT' not in blob
    assert vault.open_(blob, 'acc-1') == {'access_token': 'secret-AT'}
    with pytest.raises(Exception):
        vault.open_(blob, 'acc-2')                         # tokens are bound to their account row
    raw = bytearray(base64.urlsafe_b64decode(blob[3:] + '=' * (-len(blob[3:]) % 4)))
    raw[-1] ^= 1
    with pytest.raises(Exception):
        vault.open_('v1:' + base64.urlsafe_b64encode(bytes(raw)).decode().rstrip('='), 'acc-1')


def test_vault_without_env_key_writes_a_private_key_file(tmp_path, monkeypatch):
    monkeypatch.delenv('ATLAS_CONNECTOR_KEY')
    vault.init(tmp_path)
    assert 'key file' in vault.source()
    key = tmp_path / 'connector.key'
    assert key.is_file() and (key.stat().st_mode & 0o777) == 0o600
    assert vault.open_(vault.seal([1, 2], 'x'), 'x') == [1, 2]


def test_pkce_is_s256():
    import hashlib
    verifier, challenge = base.pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')


def test_token_expiry_margin():
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    assert base.TokenSet('a', expires_at=now + 60).expired()
    assert not base.TokenSet('a', expires_at=now + 3600).expired()
    assert not base.TokenSet('a').expired()


@pytest.mark.parametrize('label,sport', [('RUNNING', 'running'), ('ROAD_BIKING', 'cycling'), ('INDOOR_ROWING', 'rowing'),
                                         ('rower', 'rowing'), ('LAP_SWIMMING', 'swimming'), ('SkiErg', 'other_timed'),
                                         ('STRENGTH_TRAINING', None), ('YOGA', None)])
def test_sport_map(label, sport):
    assert sports.p11_sport(label) == sport


def test_suggested_event_names():
    ev = lambda **s: mapping.suggested_event(base.Item('i', 'activity', '2026-01-01', 't', s))  # noqa: E731
    assert ev(sport='running', distance_m=5000) == '5 km run'
    assert ev(sport='running', distance_m=10030) == '10 km run'
    assert ev(sport='running', distance_m=21097) == '21.1 km run'
    assert ev(sport='rowing', distance_m=2000) == '2000 m row'
    assert ev(sport='other_timed', distance_m=None) == ''


@pytest.mark.parametrize('pid,kind,expect', [('polar', 'sleep', 25), ('polar', 'activity', 9), ('withings', 'sleep', 25),
                                             ('withings', 'weight', 5), ('concept2', 'activity', 5)])
def test_providers_list_synthetic_items(pid, kind, expect):
    p = get(pid, demo.transport(pid))
    t = p.exchange_code(demo.DEMO_CODE, 'https://x/cb', None)
    t = p.after_connect(t, 'member-1')
    end = dt.date.today()
    items = p.list_items(t, kind, end - dt.timedelta(days=30), end)
    assert len(items) >= expect
    assert all(i.kind == kind and i.synthetic for i in items)
    if kind == 'sleep':
        assert all(i.summary['bed_local'] and i.summary['wake_local'] for i in items)
        assert all(4 < (i.summary['sleep_h'] or 0) < 10 for i in items)


def test_polar_skips_sessions_with_no_p11_sport():
    p = get('polar', demo.transport('polar'))
    t = p.after_connect(p.exchange_code(demo.DEMO_CODE, 'https://x/cb', None), 'm')
    end = dt.date.today()
    items = p.list_items(t, 'activity', end - dt.timedelta(days=30), end)
    assert items and all(i.summary['sport'] in ('running', 'cycling', 'rowing', 'swimming', 'other_timed') for i in items)


# ---------------------------------------------------------------- API level
def test_provider_list_and_consent_text(dcli):
    body = dcli.get('/api/v3/connectors').json()
    ids = {p['id']: p for p in body['providers']}
    assert set(ids) == {'garmin', 'polar', 'polarnotes', 'withings', 'concept2', 'intervals', 'wahoo', 'coros', 'dropbox', 'googlehealth', 'fhir', 'strava'} and body['demo']
    assert all(p['configured'] for p in ids.values())
    assert any('password' in line.lower() for line in ids['polar']['consent'])


def test_start_needs_consent_and_a_set_up_app(dcli, monkeypatch):
    aid = _athlete(dcli)
    assert dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/start', json={}).status_code == 422
    monkeypatch.delenv('ATLAS_CONNECTORS_DEMO')
    monkeypatch.delenv('ATLAS_POLAR_CLIENT_ID', raising=False)
    r = dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/start', json={'consent': True})
    assert r.status_code == 422 and 'not set up' in r.json()['detail']


def test_state_is_single_use(dcli):
    aid = _athlete(dcli)
    r = dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/start', json={'consent': True}).json()
    u = urlparse(r['authorize_url'])
    assert dcli.get(u.path + '?' + u.query).status_code == 200
    again = dcli.get(u.path + '?' + u.query)
    assert again.status_code == 400 and 'not valid' in again.text
    assert dcli.get('/api/v3/connectors/polar/callback?code=x&state=forged').status_code == 400


def test_expired_state_is_refused(dcli):
    aid = _athlete(dcli)
    u = urlparse(dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/start', json={'consent': True}).json()['authorize_url'])
    with _db(dcli) as con:
        con.execute("UPDATE connector_states SET expires_at='2000-01-01T00:00:00+00:00'")
    assert dcli.get(u.path + '?' + u.query).status_code == 400


def test_provider_refusal_connects_nothing(dcli):
    aid = _athlete(dcli)
    u = urlparse(dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/start', json={'consent': True}).json()['authorize_url'])
    state = parse_qs(u.query)['state'][0]
    r = dcli.get(f'/api/v3/connectors/polar/callback?error=access_denied&state={state}')
    assert r.status_code == 400
    assert dcli.get(f'/api/v3/connectors/athletes/{aid}').json()['accounts'] == []


def test_tokens_are_stored_encrypted_and_never_returned(dcli):
    aid = _athlete(dcli)
    _connect(dcli, aid, 'polar')
    acc = dcli.get(f'/api/v3/connectors/athletes/{aid}').json()['accounts']
    assert len(acc) == 1 and acc[0]['status'] == 'connected' and acc[0]['via'] == 'coach_window'
    assert 'tokens' not in acc[0] and 'access_token' not in json.dumps(acc)
    with _db(dcli) as con:
        row = dict(con.execute('SELECT * FROM connector_accounts').fetchone())
    assert row['tokens'].startswith('v1:') and 'SYNTHETIC' not in row['tokens']
    consent = json.loads(row['consent'])
    assert consent['version'] == 'atlas-connector-consent/3' and consent['text'] and consent['demo']


def test_import_sleep_baselines_then_testing_runs_the_p05_comparison(dcli):
    aid = _athlete(dcli)
    _connect(dcli, aid, 'polar')
    listing = dcli.get(f'/api/v3/connectors/athletes/{aid}/polar/items?kind=sleep&days=30').json()
    items = listing['items']
    assert len(items) >= 20 and all(i['synthetic'] and not i['imported'] for i in items)
    base_ids = [i['id'] for i in items[:3]]
    r = dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/import',
                  json={'kind': 'sleep', 'role': 'baseline', 'item_ids': base_ids, 'setting': 'home'})
    assert r.status_code == 201, r.text
    made = r.json()['created']
    assert len(made) == 3 and all(m['pipeline_id'] == 'P05' and m['module_id'] == 'sleep' for m in made)
    assert all(m['label'].startswith('SYNTHETIC ') and m['label'].endswith('(Polar)') for m in made)
    # testing = exactly one session
    two = [i['id'] for i in items[3:5]]
    assert dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/import',
                     json={'kind': 'sleep', 'role': 'testing', 'item_ids': two}).status_code == 422
    t = dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/import',
                  json={'kind': 'sleep', 'role': 'testing', 'item_ids': [items[-1]['id']]}).json()['created'][0]
    again = dcli.get(f'/api/v3/connectors/athletes/{aid}/polar/items?kind=sleep&days=30').json()['items']
    assert sum(bool(i['imported']) for i in again) == 4
    shelves = dcli.get(f'/api/v3/shelves?athlete_id={aid}').json()['shelves']
    mine = {s['id']: s for s in shelves}
    assert mine[t['shelf_id']]['source_id'] == 'connector:polar'
    job = dcli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': aid, 'pipeline_id': 'P05', 'module_id': 'sleep',
                                          'test_shelf_id': t['shelf_id'], 'params': {}}).json()
    j = wait(dcli, f'/api/v3/jobs/{job["id"]}', timeout=120)
    assert j['status'] == 'completed', j
    html = dcli.get(f'/api/v3/reports/{j["report_ids"][0]}/html').text
    assert 'SYNTHETIC' in html


def test_import_activity_goes_to_p11_with_an_event(dcli):
    aid = _athlete(dcli)
    _connect(dcli, aid, 'concept2')
    items = dcli.get(f'/api/v3/connectors/athletes/{aid}/concept2/items?kind=activity').json()['items']
    assert items and items[0]['suggested_event'] == '2000 m row'
    r = dcli.post(f'/api/v3/connectors/athletes/{aid}/concept2/import',
                  json={'kind': 'activity', 'role': 'baseline', 'item_ids': [items[0]['id']]})
    assert r.status_code == 422                                      # P11 needs the event name
    r = dcli.post(f'/api/v3/connectors/athletes/{aid}/concept2/import',
                  json={'kind': 'activity', 'role': 'baseline', 'item_ids': [i['id'] for i in items[:2]], 'event': '2000 m row'})
    assert r.status_code == 201, r.text
    made = r.json()['created']
    assert all(m['pipeline_id'] == 'P11' and m['module_id'] == 'event' and m['protocol'] == 'rowing_2000_m_row' for m in made)


def test_weight_is_listed_but_not_filed(dcli):
    aid = _athlete(dcli)
    _connect(dcli, aid, 'withings')
    w = dcli.get(f'/api/v3/connectors/athletes/{aid}/withings/items?kind=weight').json()['items']
    assert w and 40 < w[0]['summary']['body_mass_kg'] < 120
    r = dcli.post(f'/api/v3/connectors/athletes/{aid}/withings/import',
                  json={'kind': 'weight', 'role': 'baseline', 'item_ids': [w[0]['id']]})
    assert r.status_code == 422                                      # P07 needs foods: weight only prefills the form


def test_disconnect_deletes_tokens_and_cache_but_keeps_shelves(dcli):
    aid = _athlete(dcli)
    _connect(dcli, aid, 'garmin')
    items = dcli.get(f'/api/v3/connectors/athletes/{aid}/garmin/items?kind=sleep').json()['items']
    assert items
    dcli.post(f'/api/v3/connectors/athletes/{aid}/garmin/import',
              json={'kind': 'sleep', 'role': 'baseline', 'item_ids': [items[0]['id']]})
    assert dcli.delete(f'/api/v3/connectors/athletes/{aid}/garmin').status_code == 200
    with _db(dcli) as con:
        assert con.execute('SELECT COUNT(*) FROM connector_accounts').fetchone()[0] == 0
        assert con.execute('SELECT COUNT(*) FROM connector_cache').fetchone()[0] == 0
    assert any(s['source_id'] == 'connector:garmin' for s in dcli.get(f'/api/v3/shelves?athlete_id={aid}').json()['shelves'])
    assert dcli.get(f'/api/v3/connectors/athletes/{aid}/garmin/items?kind=sleep').status_code == 409


def test_garmin_push_checks_the_client_header_and_handles_deregistration(dcli, monkeypatch):
    monkeypatch.setenv('ATLAS_GARMIN_CLIENT_ID', 'garmin-cid')
    from backend.atlas.connectors.garmin import Garmin
    monkeypatch.setattr(Garmin, 'grant_active', lambda self, t: False)      # Garmin confirms the connection is gone
    aid = _athlete(dcli)
    _connect(dcli, aid, 'garmin')
    with _db(dcli) as con:
        uid = con.execute("SELECT external_user_id FROM connector_accounts WHERE provider='garmin'").fetchone()[0]
        before = con.execute('SELECT COUNT(*) FROM connector_cache').fetchone()[0]
    url = dcli.get('/api/v3/connectors/setup').json()['apps']['garmin']['push_url']
    push = url[url.index('/api/'):]
    payload = demo.garmin_push(today=dt.date.today() + dt.timedelta(days=3), user_id=uid)
    assert dcli.post('/api/v3/connectors/garmin/push/guess', json=payload).status_code == 401
    assert dcli.post(push, json=payload, headers={'garmin-client-id': 'wrong'}).status_code == 401
    r = dcli.post(push, json=payload, headers={'garmin-client-id': 'garmin-cid'})
    assert r.status_code == 200 and r.json()['stored'] > 0
    other = demo.garmin_push(user_id='someone-else')
    assert dcli.post(push, json=other, headers={'garmin-client-id': 'garmin-cid'}).json()['stored'] == 0
    with _db(dcli) as con:
        assert con.execute('SELECT COUNT(*) FROM connector_cache').fetchone()[0] >= before
    r = dcli.post(push, json={'deregistrations': [{'userId': uid}]},
                  headers={'garmin-client-id': 'garmin-cid'})
    assert r.status_code == 200
    acc = dcli.get(f'/api/v3/connectors/athletes/{aid}').json()['accounts'][0]
    assert acc['status'] == 'revoked' and 'removed' in acc['last_error']
    with _db(dcli) as con:
        assert con.execute('SELECT COUNT(*) FROM connector_cache').fetchone()[0] == 0
        assert con.execute('SELECT tokens FROM connector_accounts').fetchone()[0] is None


def test_athlete_invite_link(dcli):
    aid = _athlete(dcli, 'SYNTHETIC Ana Invite')
    r = dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/invite', json={'days': 3})
    assert r.status_code == 201, r.text
    link = urlparse(r.json()['link'])
    land = dcli.get(link.path)
    assert land.status_code == 200 and 'Polar' in land.text and '<script' not in land.text.lower()
    assert "default-src 'none'" in land.headers['content-security-policy']
    go = dcli.get(link.path + '/go', follow_redirects=False)
    assert go.status_code == 303
    u = urlparse(go.headers['location'])
    assert 'is connected' in dcli.get(u.path + '?' + u.query).text
    acc = dcli.get(f'/api/v3/connectors/athletes/{aid}').json()['accounts'][0]
    assert acc['via'] == 'athlete_link'
    assert dcli.get(link.path).status_code == 410                    # single use
    assert dcli.post(f'/api/v3/connectors/athletes/{aid}/polar/invite', json={'email': 'not an email'}).status_code == 422


def test_unknown_provider_and_athlete(dcli):
    aid = _athlete(dcli)
    assert dcli.post(f'/api/v3/connectors/athletes/{aid}/nosuchapp/start', json={'consent': True}).status_code == 404
    assert dcli.post(f'/api/v3/connectors/athletes/{aid}/strava/start', json={'consent': True}).status_code == 422     # not offered
    assert dcli.post(f'/api/v3/connectors/athletes/{aid}/coros/start', json={'consent': True}).status_code == 422      # only from the athlete's own page
    assert dcli.get('/api/v3/connectors/athletes/00000000-0000-0000-0000-000000000000').status_code == 404


def test_sleep_setting_matches_the_p05_form(dcli):
    from backend.atlas import recovery
    assert mapping.SLEEP_SETTINGS == recovery.SLEEP_SETTINGS
    aid = _athlete(dcli)
    _connect(dcli, aid, 'withings')
    items = dcli.get(f'/api/v3/connectors/athletes/{aid}/withings/items?kind=sleep').json()['items']
    r = dcli.post(f'/api/v3/connectors/athletes/{aid}/withings/import',
                  json={'kind': 'sleep', 'role': 'baseline', 'item_ids': [items[0]['id']], 'setting': 'away'})
    assert r.status_code == 201 and r.json()['created'][0]['protocol'] == 'night_away'
    bad = dcli.post(f'/api/v3/connectors/athletes/{aid}/withings/import',
                    json={'kind': 'sleep', 'role': 'baseline', 'item_ids': [items[1]['id']], 'setting': 'camp'})
    assert bad.status_code == 422


# ---------------------------------------------------------------- "From an app or file" window: the routes per part
def test_every_part_has_a_route_and_file_routes_only_where_files_are_read(dcli):
    from backend.atlas.connectors import catalog
    from backend.atlas.connectors.registry import PROVIDERS
    pipes = dcli.get('/api/v3/pipelines').json()['pipelines']
    seen = set()
    for p in pipes:
        for m in p['modules']:
            if m['status'] not in ('implemented', 'existing') or m['id'] == 'ai_analysis':
                continue
            seen.add(f"{p['id']}/{m['id']}")
            r = dcli.get(f"/api/v3/connectors/parts/{p['id']}/{m['id']}").json()
            assert r['signin'] or r['file'] or r['look'] or r['planned'], m['id']
            accept = (m.get('adapter') or {}).get('accept') or ''
            reads_files = p['id'] == 'P02' or any(x.strip() not in ('', '.json') for x in accept.split(','))
            if r['file']:
                assert reads_files, f"{m['id']} offers a file route but reads no files"
            for e in r['file']:
                assert e['fit'] in ('native', 'template') and e['export']
            for e in r['signin']:
                assert e['provider'] in PROVIDERS
            for e in r['planned']:
                assert e['why']
    for key, entries in catalog.CATALOG.items():
        assert key in seen, f'{key} is not an implemented part'
        for e in entries:
            assert e.get('url') is None or e['url'].startswith('https://'), e


def test_signin_routes_match_the_built_connectors(dcli):
    r = dcli.get('/api/v3/connectors/parts/P05/sleep').json()
    assert {e['provider'] for e in r['signin']} == {'garmin', 'polar', 'withings'}
    assert {e['provider'] for e in dcli.get('/api/v3/connectors/parts/P11/event').json()['signin']} == {'garmin', 'polar', 'concept2', 'intervals', 'wahoo'}
    assert {e['provider'] for e in dcli.get('/api/v3/connectors/parts/P07/intake').json()['signin']} == {'garmin', 'polar', 'withings', 'intervals', 'googlehealth'}   # Polar profile weight (2026-12-11); Google Health food days (2026-12-14)
    assert any(e['name'] == 'Oura' and 'AI' in e['why'] for e in r['planned'])
    assert dcli.get('/api/v3/connectors/parts/P01/vo2max').json()['file'][0]['fit'] == 'template'
