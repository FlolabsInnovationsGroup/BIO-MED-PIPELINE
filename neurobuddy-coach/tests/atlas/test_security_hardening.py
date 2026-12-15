"""Security plan 2026-12-13 (items 1, 4, 5, 6, 7, 9, 10, 13). Everything here uses SYNTHETIC names and data."""
import base64
import importlib
import os
import sqlite3
import sys

import pytest
from fastapi.testclient import TestClient

from backend.atlas import pseudonyms, ui_modes
from backend.atlas.connectors import vault

from test_atlas_api import cli  # noqa: F401

KEY = base64.urlsafe_b64encode(b'm' * 32).decode()


def _app(tmp_path, monkeypatch, **env):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    sys.modules.pop('backend.app', None)
    mod = importlib.import_module('backend.app')
    return mod, TestClient(mod.app)


def _athlete(c, name='Synthia Testrunner'):
    team = c.post('/api/v3/teams', json={'name': 'SYNTHETIC Security team'}).json()['id']
    return c.post('/api/v3/athletes', json={'team_id': team, 'name': name}).json()['id']


# ---------------------------------------------------------------- item 5: style filter
@pytest.mark.parametrize('css', [r'#x input[value^=a]{background:\75 rl(https://e.example/a)}',
                                 r'a{background:u\rl(x)}', r'@\69 mport "x";', 'a{b:ur/**/l(x)}',
                                 r'a{background:\000075\000072\00006c(x)}', r'a{x:\3c script}'])
def test_css_escapes_cannot_dodge_the_filter(css):
    clean, problems = ui_modes.sanitize_css(css)
    assert clean is None and problems


def test_css_plain_styles_still_pass():
    assert ui_modes.sanitize_css(r'a::before{content:"\2014"} .card{color:#123;gap:8px}')[0]


# ---------------------------------------------------------------- items 1 and 6: route map off, headers
def test_headers_and_no_route_map(cli):  # noqa: F811
    r = cli.get('/')
    assert r.status_code == 200
    h = r.headers
    assert "frame-ancestors 'self'" in h['content-security-policy'] and "object-src 'none'" in h['content-security-policy']
    assert h['strict-transport-security'].startswith('max-age=') and h['x-content-type-options'] == 'nosniff'
    assert h['referrer-policy'] == 'no-referrer' and 'microphone=()' in h['permissions-policy']
    assert 'content-security-policy' in cli.get('/api/v2/health').headers
    for p in ('/docs', '/redoc', '/openapi.json'):
        assert cli.get(p).status_code == 404


def test_route_own_csp_is_kept(cli):  # noqa: F811
    aid = _athlete(cli)
    link = cli.post(f'/api/v3/connectors/droplinks/{aid}', json={}).json()['link']
    page = cli.get(link[link.index('/drop/'):])
    assert page.status_code == 200
    assert "frame-ancestors 'none'" in page.headers['content-security-policy']   # the drop page's stricter CSP


# ---------------------------------------------------------------- item 7: rate limits
def test_ai_rate_limit_per_address(tmp_path, monkeypatch):
    _, c = _app(tmp_path, monkeypatch, ATLAS_RATE_AI_PER_10MIN='3')
    codes = [c.post('/api/v3/ai/chat/none', json={}).status_code for _ in range(5)]
    assert codes[:3] != [429] * 3 and codes[3:] == [429, 429]
    assert c.post('/api/v3/ai/chat/none', json={}).headers.get('retry-after')


def test_ai_site_wide_hourly_cap(tmp_path, monkeypatch):
    _, c = _app(tmp_path, monkeypatch, ATLAS_RATE_AI_PER_10MIN='100', ATLAS_AI_HOURLY_MAX='2')
    codes = [c.post('/api/v3/ai/chat/none', json={}, headers={'x-real-ip': f'10.0.0.{i}'}).status_code for i in range(3)]
    assert codes[2] == 429


def test_uploads_paused_when_disk_nearly_full(tmp_path, monkeypatch):
    _, c = _app(tmp_path, monkeypatch, ATLAS_MIN_FREE_DISK_PCT='101')
    r = c.post('/api/v3/labpdf/extract', files={'file': ('a.pdf', b'%PDF-1.4', 'application/pdf')})
    assert r.status_code == 507


# ---------------------------------------------------------------- item 1: optional coach-device gate
def test_coach_gate_off_by_default(cli):  # noqa: F811
    assert cli.get('/api/v2/library').status_code == 200
    assert cli.get('/api/v3/security/status').json()['coach_gate'] == 'off'


def test_coach_gate_device_flow(tmp_path, monkeypatch):
    _, c = _app(tmp_path, monkeypatch, ATLAS_COACH_GATE='device', ATLAS_COACH_SETUP_CODE='S' * 24)
    r = c.get('/api/v2/library')
    assert r.status_code == 401 and r.headers['x-atlas-gate'] == 'coach-device'
    assert c.get(f'/api/v3/connectors/droplinks/{"x" * 36}').status_code == 401
    assert c.delete(f'/api/v3/athletes/{"x" * 36}/face-scan').status_code == 401
    # open to everyone: the page itself, its files, health, joining, athlete pages, webhooks
    assert c.get('/').status_code == 200 and c.get('/v2/atlas.js').status_code == 200
    assert c.get('/api/v2/health').status_code == 200
    assert c.post('/api/v3/join', json={}).status_code != 401
    assert c.get('/drop/' + 'n' * 40).status_code != 401
    assert 'x-atlas-gate' not in c.post('/api/v3/connectors/concept2/webhook', json={}).headers   # its own key check
    # a wrong device code does nothing; the setup code sets this browser up
    assert c.get('/coach/device/wrong', follow_redirects=False).status_code == 410
    r = c.get('/coach/device/' + 'S' * 24, follow_redirects=False)
    assert r.status_code == 303 and 'httponly' in r.headers['set-cookie'].lower()
    assert c.get('/api/v2/library').status_code == 200
    # a one-use device link for a second computer
    link = c.post('/api/v3/coach-devices/links', json={'label': 'Assistant coach laptop'}).json()['link']
    other = TestClient(c.app)
    assert other.get('/api/v2/library').status_code == 401
    path = link[link.index('/coach/'):]
    assert other.get(path, follow_redirects=False).status_code == 303
    assert other.get('/api/v2/library').status_code == 200
    assert TestClient(c.app).get(path, follow_redirects=False).status_code == 410     # used once
    devices = c.get('/api/v3/coach-devices').json()['devices']
    second = next(d for d in devices if d['label'] == 'Assistant coach laptop')
    assert c.delete(f'/api/v3/coach-devices/{second["id"]}').json() == {'revoked': True}
    assert other.get('/api/v2/library').status_code == 401


# ---------------------------------------------------------------- item 4: face-scan changes are recorded
def test_face_reset_is_logged(cli):  # noqa: F811
    mod = sys.modules['backend.app']
    aid = _athlete(cli)
    with mod.database() as db:
        db.execute('INSERT INTO athlete_faces VALUES(?,?,?,?,?,NULL)', (aid, 'v1:x', 3, mod.now(), mod.now()))
    assert cli.delete(f'/api/v3/athletes/{aid}/face-scan').json() == {'reset': True}
    with mod.database() as db:
        kinds = [r['kind'] for r in db.execute('SELECT kind FROM security_events WHERE athlete_id=?', (aid,))]
    assert kinds == ['face_reset']


# ---------------------------------------------------------------- item 9: prompt-injection guard
def test_injection_guard_is_appended():
    from backend import ai_analysis
    assert ai_analysis.guarded('Base.').endswith(ai_analysis.INJECTION_GUARD)
    blocks = ai_analysis.guarded([{'type': 'text', 'text': 'cached', 'cache_control': {'type': 'ephemeral'}}])
    assert blocks[0]['text'] == 'cached' and blocks[-1]['text'] == ai_analysis.INJECTION_GUARD


# ---------------------------------------------------------------- item 13: key wrapping, database, pseudonyms
def test_plain_key_file_is_wrapped_with_the_same_key(tmp_path, monkeypatch):
    monkeypatch.delenv('ATLAS_CONNECTOR_KEY', raising=False)
    monkeypatch.delenv('ATLAS_MASTER_KEY', raising=False)
    vault.init(tmp_path)
    blob = vault.seal({'t': 'secret'}, 'aad')
    assert (tmp_path / 'connector.key').exists() and not vault.key_off_volume()
    monkeypatch.setenv('ATLAS_MASTER_KEY', KEY)
    vault.init(tmp_path)
    assert not (tmp_path / 'connector.key').exists() and (tmp_path / 'connector.key.wrapped').exists()
    assert vault.key_off_volume() and vault.open_(blob, 'aad') == {'t': 'secret'}     # nothing sealed earlier is lost
    monkeypatch.setenv('ATLAS_MASTER_KEY', base64.urlsafe_b64encode(b'z' * 32).decode())
    with pytest.raises(RuntimeError):
        vault.init(tmp_path)                                                        # a wrong master key opens nothing


def test_database_encryption_moves_the_plain_database(tmp_path, monkeypatch):
    monkeypatch.delenv('ATLAS_CONNECTOR_KEY', raising=False)
    mod, c = _app(tmp_path, monkeypatch)
    aid = _athlete(c, 'Plain Before')
    db_file = mod.DB_PATH
    assert db_file.read_bytes()[:16] == b'SQLite format 3\x00'
    monkeypatch.setenv('ATLAS_MASTER_KEY', KEY)
    monkeypatch.setenv('ATLAS_DB_ENCRYPTION', '1')
    mod2, c2 = _app(tmp_path, monkeypatch)
    assert c2.get('/api/v3/security/status').json()['database_encrypted'] is True
    assert db_file.read_bytes()[:16] != b'SQLite format 3\x00'                      # no longer readable as SQLite
    assert b'Plain Before' not in db_file.read_bytes()
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(db_file).execute('SELECT * FROM athletes').fetchall()
    names = [a['name'] for t in c2.get('/api/v2/library').json()['teams'] for a in t['athletes']] or \
        [r['name'] for r in mod2.connect().execute('SELECT name FROM athletes')]
    assert 'Plain Before' in names and aid


def test_database_encryption_refuses_a_key_on_the_volume(tmp_path, monkeypatch):
    monkeypatch.delenv('ATLAS_CONNECTOR_KEY', raising=False)
    monkeypatch.delenv('ATLAS_MASTER_KEY', raising=False)
    monkeypatch.setenv('ATLAS_DB_ENCRYPTION', '1')
    with pytest.raises(RuntimeError, match='ATLAS_MASTER_KEY'):
        _app(tmp_path, monkeypatch)


def test_pseudonyms_hide_and_restore():
    pseudonyms.configure(lambda: [('athlete', 'a1', 'Synthia Testrunner'), ('team', 't1', 'Harbour Rowing')],
                         lambda: b'p' * 32)
    try:
        m = pseudonyms.Mapping()
        out = m.hide_obj([{'type': 'text', 'text': 'Synthia Testrunner (synthia@example.com) of Harbour Rowing; Testrunner slept 6 h.',
                           'cache_control': {'type': 'ephemeral'}},
                          {'type': 'image', 'source': {'data': 'Synthia'}}])
        text = out[0]['text']
        assert 'Synthia' not in text and 'Testrunner' not in text and 'Harbour' not in text and '@' not in text
        assert out[1]['source']['data'] == 'Synthia'                                 # images untouched
        code = next(c for c, n in m.back.items() if n == 'Synthia Testrunner')
        assert m.hide('Synthia Testrunner') == code == pseudonyms.Mapping().hide('Synthia Testrunner')   # stable
        assert m.show(f'{code} improved.') == 'Synthia Testrunner improved.'
        assert m.show_obj({'a': [code]}) == {'a': ['Synthia Testrunner']}
    finally:
        pseudonyms.configure(None, None)


def test_names_never_reach_the_ai(cli, monkeypatch):  # noqa: F811
    """The real call path: names in the system prompt and messages are swapped before the SDK sees them."""
    from backend import ai_analysis
    _athlete(cli, 'Quinta Synthetica')
    sent = {}

    class Msg:
        stop_reason, model, id = 'end_turn', 'stub', 'r1'

        def __init__(self, text):
            self.content = [type('B', (), {'type': 'text', 'text': text})()]

    class Stream:
        def __init__(self, **kw):
            sent.update(kw)

        def __enter__(self):
            code = [w for w in str(sent['messages']).replace("'", ' ').split() if w.startswith('Athlete-')][0]
            return type('S', (), {'get_final_message': lambda s: Msg('{"answer": "%s is fine"}' % code)})()

        def __exit__(self, *a):
            return False

    class Client:
        def __init__(self, **kw):
            self.beta = type('B', (), {'messages': type('M', (), {'stream': lambda s, **kw: Stream(**kw)})()})()

    import anthropic
    monkeypatch.setattr(anthropic, 'Anthropic', Client)
    monkeypatch.setattr(ai_analysis, 'settings', lambda: {'provider': 'anthropic', 'api_key': 'k', 'model': 'm',
                                                          'timeout': 5, 'effort': 'low'})
    out = ai_analysis.call_anthropic_json([{'type': 'text', 'text': 'Athlete: Quinta Synthetica'}],
                                          [{'role': 'user', 'content': 'How is Quinta doing?'}], {'type': 'object'})
    assert 'Quinta' not in str(sent['system']) and 'Quinta' not in str(sent['messages'])
    assert out['data'] == {'answer': 'Quinta Synthetica is fine'}
