"""Health record through SMART on FHIR (owner 2026-12-12): the athlete connects their US health system from their Atlas
and lab results for the Atlas's eight blood markers land on the blood shelves. Demo mode: a SYNTHETIC FHIR server
(httpx MockTransport) with four blood draws; no real patient data anywhere."""
import base64
import datetime as dt
import json
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from backend.atlas import adapters
from backend.atlas.connectors import demo, fhir
from backend.atlas.connectors.base import TokenSet
from test_connector_autosync import _demo_env, db  # noqa: F401
from test_atlas_api import cli  # noqa: F401


def groups():
    return fhir.by_date(demo.fhir_observations(dt.date(2026, 12, 13)))


# ------------------------------------------------------------------ reading Observations
def test_only_our_markers_and_final_results_are_read():
    g = groups()
    assert len(g) == 4                                                   # four draws; the preliminary ferritin is ignored
    keys = {r['key'] for rows in g.values() for r in rows}
    assert keys == set(list(fhir.MARKERS)[:8]) | {'glucose'}             # glucose (2345-7) is a Health Flo marker since 2026-12-15
    assert keys <= set(fhir.MARKERS)
    assert all(r['value'] != 999 for rows in g.values() for r in rows)
    first = sorted(g)[0]
    assert {r['time'] for r in g[first]} == {'08:10'}                    # local time of the draw, as written by the lab


def test_units_are_mapped_to_the_atlas_names():
    assert fhir.unit_name('[iU]/L') == 'IU/L' and fhir.unit_name('mcg/dL') == 'ug/dL' and fhir.unit_name('ng/mL') == 'ng/mL'
    assert fhir.unit_name('µg/L') == 'ug/L' and fhir.unit_name('U/L') == 'U/L'


def test_p01_csv_known_answer_vitamin_d_is_converted():
    g = groups()
    d = sorted(g)[0]
    data, notes = fhir.p01_csv(d, g[d], 'male', 'SYNTHETIC Demo Health', True)
    text = data.decode()
    assert text.startswith('# SYNTHETIC') and '# sex: male' in text
    for name in ('Cortisol (morning)', 'Testosterone (total)', 'Urea nitrogen (BUN)', 'Ferritin', 'Haemoglobin'):
        assert f',{name},' in text                                     # all 8 markers reach P01 (owner 2026-12-14)
    vd = next(r for r in g[d] if r['key'] == '25_oh_vitamin_d')
    folder = Path(tempfile.mkdtemp())
    (folder / 'a.csv').write_text(text)
    res = adapters.get('P01', 'biomarkers').analyze(folder, ['a.csv'], {})
    vals = res['sessions'][0]['values']
    got = next(v for k, v in vals.items() if 'vitamin_d' in k)
    assert got == pytest.approx(vd['value'] * 2.496, rel=1e-6)           # ng/mL x 2.496 = nmol/L (catalogue factor)
    assert res['source']['synthetic']


def test_censored_crp_is_kept_on_p01_and_left_out_on_p05():
    g = groups()
    d = sorted(g)[1]                                                    # the draw with CRP "<1.0"
    text = fhir.p01_csv(d, g[d], 'male', 'S', True)[0].decode()
    assert ',<1,mg/L,' in text
    e, notes = fhir.blood_entry('P05/recovery_blood', d, g[d], 'male', 'S', True)
    assert 'crp' not in e and any('CRP <1' in n for n in notes)


def test_afternoon_cortisol_is_left_out():
    g = groups()
    d = sorted(g)[2]                                                    # cortisol drawn 15:30
    e, notes = fhir.blood_entry('P05/recovery_blood', d, g[d], 'male', 'S', True)
    assert 'cortisol' not in e and any('15:30' in n for n in notes)
    text, notes = fhir.p01_csv(d, g[d], 'male', 'S', True)
    assert 'Cortisol' not in text.decode() and any('15:30' in n for n in notes)   # same rule on P01
    d0 = sorted(g)[0]
    e0, _ = fhir.blood_entry('P05/recovery_blood', d0, g[d0], 'male', 'S', True)
    assert e0['cortisol_unit'] == 'ug/dL' and e0['cortisol_ref_low'] == 7


@pytest.mark.parametrize('shelf,fields', [('P05/recovery_blood', {'ck', 'crp', 'urea', 'cortisol', 'testosterone'}),
                                          ('P09/injury_blood', {'vitd', 'ferritin', 'hb', 'ck', 'crp', 'testosterone'})])
def test_entries_are_read_by_the_shelf_adapters(shelf, fields):
    g = groups()
    d = sorted(g)[0]
    e, _ = fhir.blood_entry(shelf, d, g[d], 'male', 'SYNTHETIC Demo Health', True)
    assert fields <= set(e)
    pid, mid = shelf.split('/')
    folder = Path(tempfile.mkdtemp())
    name = f'{mid}_entry_{d.replace("-", "")}.json'
    (folder / name).write_text(json.dumps({'atlas_entry': f'{pid.lower()}.{mid}/1', **e}))
    res = adapters.get(pid, mid).analyze(folder, [name], {'protocol': 'morning_fasted'})
    vals = res['sessions'][0]['values']
    ck = next(r for r in g[d] if r['key'] == 'creatine_kinase')['value']
    assert vals['blood.ck' if pid == 'P05' else 'inj.ck'] == pytest.approx(ck)
    assert any('health record' in n for n in res['notes']) and res['source']['synthetic']


# ------------------------------------------------------------------ signing key (private_key_jwt)
def test_client_assertion_verifies_with_the_published_key():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    store = {}
    ks = fhir.KeyStore(store.get, store.__setitem__)
    jwt = ks.assertion('client-1', 'https://ehr.example/token')
    head, body, sig = jwt.split('.')
    pad = lambda s: base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))  # noqa: E731
    claims = json.loads(pad(body))
    assert claims['iss'] == claims['sub'] == 'client-1' and claims['aud'] == 'https://ehr.example/token'
    assert json.loads(pad(head))['alg'] == 'RS384'
    k = ks.jwks()['keys'][0]
    pub = rsa.RSAPublicNumbers(int.from_bytes(pad(k['e']), 'big'), int.from_bytes(pad(k['n']), 'big')).public_key()
    pub.verify(pad(sig), f'{head}.{body}'.encode(), padding.PKCS1v15(), hashes.SHA384())      # raises if wrong
    assert 'BEGIN PRIVATE KEY' in store['fhir_rsa_key'] and ks.jwks() == fhir.KeyStore(store.get, store.__setitem__).jwks()


def test_next_page_on_another_server_is_not_followed():
    seen = []

    def handle(req):
        seen.append(req.url.host)
        return httpx.Response(200, json={'resourceType': 'Bundle', 'entry': [],
                                         'link': [{'relation': 'next', 'url': 'https://evil.example/Observation?x=1'}]})
    p = fhir.SmartFhir(httpx.MockTransport(handle))
    t = TokenSet('tok', extra={'iss': 'https://ehr.example/fhir', 'patient': 'p1'})
    assert p.observations(t, None) == [] and seen == ['ehr.example']


# ------------------------------------------------------------------ the athlete connects (SYNTHETIC demo server)
@pytest.fixture()
def ath(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Health record (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Rower'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P01', 'module_id': 'biomarkers', 'baselines': 2},
        {'pipeline_id': 'P05', 'module_id': 'recovery_blood', 'baselines': 2}], 'note': ''}).json()['link']
    return cli, aid, link[link.index('/drop/'):]


def blood(c, aid):
    return sorted((t['pipeline_id'], t['module_id'], t['role'], t['date'])
                  for t in c.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['trials'])


def connect_fhir(c, drop):
    html = c.get(drop).text
    assert f'href="{drop}/apps/fhir"' in html and 'Health record (US)' in html
    pick = c.get(f'{drop}/apps/fhir?q=demo')
    assert pick.status_code == 200 and 'SYNTHETIC Demo Health' in pick.text and 'Anthropic' in pick.text
    go = c.get(f'{drop}/apps/fhir/go?sys=demo', follow_redirects=False)
    assert go.status_code == 303
    u = urlparse(go.headers['location'])
    assert u.path == '/api/v3/connectors/fhir/callback'
    back = c.get(u.path + '?' + u.query)
    assert back.status_code == 200, back.text
    return back


def test_athlete_connects_and_results_land_on_the_planned_shelves(ath):
    c, aid, drop = ath
    connect_fhir(c, drop)
    got = blood(c, aid)
    p01 = [x for x in got if x[1] == 'biomarkers']
    p05 = [x for x in got if x[1] == 'recovery_blood']
    assert len(p01) == 4 and len(p05) == 4 and not [x for x in got if x[0] == 'P09']      # P09 not in the plan
    for rows in (p01, p05):
        rows.sort(key=lambda x: x[3])
        assert [r[2] for r in rows] == ['baseline', 'baseline', 'baseline', 'testing']    # oldest are baselines, newest the test
    files = c.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['files']
    assert any(f['filename'].startswith('recovery_blood_entry_') for f in files)
    assert any(f['filename'].startswith('health_record_labs_') for f in files)
    assert c.get('/api/v3/connectors/new').json()['athletes'][aid] >= 1               # the coach's Import sees them
    with db() as con:
        a = con.execute("SELECT * FROM connector_accounts WHERE provider='fhir'").fetchone()
        consent = json.loads(a['consent'])
        assert 'Anthropic' in ' '.join(consent['text']) and consent['via'] == 'athlete_page'
        assert a['tokens'].startswith('v1:') and 'syn-fhir-token' not in a['tokens']   # sealed with ATLAS_CONNECTOR_KEY
        note = json.loads(a['last_sync_note'])
        assert note['new'] == {'lab': 8} and any('15:30' in n for n in note['notes'])
    page = c.get(drop).text
    assert 'Connected: sends by itself' in page

    # the next check finds nothing new: each date goes once
    assert c.post(f'{drop}/apps/fhir/sync', follow_redirects=False).status_code == 303
    with db() as con:
        con.execute("UPDATE connector_accounts SET last_sync_at='2000-01-01T00:00:00+00:00' WHERE provider='fhir'")
        con.commit()
    c.post(f'/api/v3/connectors/athletes/{aid}/fhir/sync')
    assert len(blood(c, aid)) == 8


def test_expired_access_is_renewed_with_the_refresh_token(ath):
    c, aid, drop = ath
    connect_fhir(c, drop)
    from backend.atlas.connectors import vault
    with db() as con:
        a = con.execute("SELECT * FROM connector_accounts WHERE provider='fhir'").fetchone()
        t = vault.open_(a['tokens'], a['id'])
        t['expires_at'] = 1.0
        t['access_token'] = 'old'
        con.execute('UPDATE connector_accounts SET tokens=?, last_sync_at=NULL WHERE id=?', (vault.seal(t, a['id']), a['id']))
        con.commit()
    r = c.post(f'/api/v3/connectors/athletes/{aid}/fhir/sync').json()
    assert 'error' not in r or not r.get('error'), r
    with db() as con:
        a = con.execute("SELECT * FROM connector_accounts WHERE provider='fhir'").fetchone()
        assert a['status'] == 'connected' and vault.open_(a['tokens'], a['id'])['access_token'] == 'syn-fhir-token'


def test_unknown_health_system_is_refused(ath):
    c, aid, drop = ath
    r = c.get(f'{drop}/apps/fhir/go?sys=https://evil.example/fhir', follow_redirects=False)
    assert r.status_code == 400 and 'Choose your health system' in r.text


def test_jwks_is_published(cli):  # noqa: F811
    k = cli.get('/api/v3/connectors/fhir/jwks.json').json()['keys'][0]
    assert k['kty'] == 'RSA' and k['alg'] == 'RS384' and 'd' not in k
    assert cli.get('/api/v3/connectors/fhir/jwks.json').json()['keys'][0]['kid'] == k['kid']
    setup = cli.get('/api/v3/connectors/setup').json()['apps']['fhir']
    assert setup['jwks_url'].startswith('http') and setup['callback_url'].endswith('/api/v3/connectors/fhir/callback')


def test_pkce_and_aud_are_sent_to_a_real_style_authorize_endpoint(monkeypatch):
    monkeypatch.setenv('ATLAS_EPIC_CLIENT_ID', 'epic-client')
    p = fhir.SmartFhir()
    url = p.authorize_for({'authorization_endpoint': 'https://ehr.example/oauth2/authorize'}, 'https://ehr.example/fhir/R4',
                          'epic', 'https://atlas.example/api/v3/connectors/fhir/callback', 'st', 'chal')
    q = parse_qs(urlparse(url).query)
    assert q['aud'] == ['https://ehr.example/fhir/R4'] and q['code_challenge_method'] == ['S256'] and q['code_challenge'] == ['chal']
    assert 'offline_access' in q['scope'][0] and 'patient/Observation.read' in q['scope'][0] and q['client_id'] == ['epic-client']


def test_refused_sign_in_logs_the_code_and_nothing_else(monkeypatch, capsys):
    """Epic sandbox 2026-12-31: the token request was refused and the log did not say why."""
    import httpx
    from backend.atlas.connectors.base import ConnectorError
    monkeypatch.setenv('ATLAS_EPIC_NONPROD_CLIENT_ID', 'id-kept-out')
    monkeypatch.setenv('ATLAS_EPIC_AUTH', 'public')
    p = fhir.SmartFhir()
    for body, want in (({'error': 'invalid_client', 'error_description': 'secret-text'}, '400 invalid_client'),
                       ({'error': 'secret-text'}, '400 other error code'), (['secret-text'], '400 no error code')):
        monkeypatch.setattr(p, 'http', lambda b=body: httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(400, json=b))))
        with pytest.raises(ConnectorError):
            p._token('epic-sandbox', 'https://ehr.example/token', {'code': 'code-kept-out'}, 'the sign-in')
        out = capsys.readouterr().out
        assert want in out and 'client auth public' in out
        assert not any(x in out for x in ('secret-text', 'id-kept-out', 'code-kept-out'))
