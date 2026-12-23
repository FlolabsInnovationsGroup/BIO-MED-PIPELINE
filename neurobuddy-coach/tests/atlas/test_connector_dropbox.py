"""Dropbox App folder (owner 2026-12-11): videos and files the athlete saves there come into their Atlas and the
any-file sorter puts them on the right shelf. Demo mode: SYNTHETIC answers on Dropbox's real endpoints."""
import hashlib
import hmac
import json

from backend.atlas.connectors import demo
from test_connector_autosync import _demo_env, connect, db  # noqa: F401
from test_atlas_api import cli  # noqa: F401
import pytest


@pytest.fixture()
def ath(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Dropbox (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Sprinter'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P04', 'module_id': 'sprint', 'baselines': 2}], 'note': ''}).json()['link']
    return cli, aid, link[link.index('/drop/'):]


def sprint_trials(c, aid):
    return [(t['role'], t['date']) for t in c.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['trials']
            if (t['pipeline_id'], t['module_id']) == ('P04', 'sprint')]


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_clips_in_the_dropbox_folder_land_on_the_sprint_shelf(ath, monkeypatch):
    c, aid, drop = ath
    page = c.get(f'{drop}/apps/dropbox')
    assert 'Atlas folder' in page.text
    connect(c, drop, 'dropbox')
    got = sprint_trials(c, aid)
    files = [f for f in demo.dropbox_files() if not f.get('_muse')]
    assert sorted(got) == sorted(('baseline', f['_day']) for f in files)                 # dates from the clips
    assert '3 files sent to your Atlas' in c.get(drop).text
    eeg = [t for t in c.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['trials'] if t['pipeline_id'] == 'P02']
    assert len(eeg) == 1 and eeg[0]['module_id'] == 'eeg'                               # the Muse CSV, as EDF

    # a third clip appears; Dropbox signs its notification with the app secret
    monkeypatch.setenv('ATLAS_DROPBOX_CLIENT_ID', 'syn-id')
    monkeypatch.setenv('ATLAS_DROPBOX_CLIENT_SECRET', 'syn-secret')
    real = demo.dropbox_files

    def more(today=None):
        import datetime as dt
        d = dt.date.today()
        return real(today) + [{'.tag': 'file', 'id': 'id:SYNTHETIC-new', 'name': 'SYNTHETIC sprint test.mp4', 'content_hash': 'hn',
                               'client_modified': f'{d.isoformat()}T08:00:00Z', '_day': d.isoformat()}]
    monkeypatch.setattr(demo, 'dropbox_files', more)
    body = json.dumps({'list_folder': {'accounts': ['dbid:SYNTHETIC']}, 'delta': {'users': [1]}}).encode()
    assert c.get('/api/v3/connectors/dropbox/webhook?challenge=abc123').text == 'abc123'
    bad = c.post('/api/v3/connectors/dropbox/webhook', content=body, headers={'X-Dropbox-Signature': '00'})
    assert bad.status_code == 401
    ok = c.post('/api/v3/connectors/dropbox/webhook', content=body, headers={'X-Dropbox-Signature': sign(body, 'syn-secret')})
    assert ok.status_code == 200
    got = sprint_trials(c, aid)
    assert len(got) == 3 and ('testing', __import__('datetime').date.today().isoformat()) in got    # 2 baselines on file -> test
    with db() as con:
        note = json.loads(con.execute("SELECT last_sync_note FROM connector_accounts WHERE provider='dropbox'").fetchone()[0])
    assert note['why'] == 'webhook' and note['new'] == {'file': 1}
    c.post('/api/v3/connectors/dropbox/webhook', content=body, headers={'X-Dropbox-Signature': sign(body, 'syn-secret')})
    assert len(sprint_trials(c, aid)) == 3                                                 # each file once
    assert c.post(f'{drop}/apps/dropbox/disconnect', follow_redirects=False).status_code == 303
    assert len(sprint_trials(c, aid)) == 3


def test_every_connect_asks_for_the_dropbox_login(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from backend.atlas.connectors.dropbox import Dropbox
    monkeypatch.setenv('ATLAS_DROPBOX_CLIENT_ID', 'syn-id')
    monkeypatch.setenv('ATLAS_DROPBOX_CLIENT_SECRET', 'syn-secret')
    url = urlsplit(Dropbox().authorize_url('https://atlas.example/callback', 'st', None))
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert (url.netloc, url.path) == ('www.dropbox.com', '/oauth2/authorize')
    assert q == {'client_id': 'syn-id', 'response_type': 'code', 'redirect_uri': 'https://atlas.example/callback', 'state': 'st',
                 'token_access_type': 'offline', 'scope': 'files.metadata.read files.content.read',
                 'force_reauthentication': 'true'}
