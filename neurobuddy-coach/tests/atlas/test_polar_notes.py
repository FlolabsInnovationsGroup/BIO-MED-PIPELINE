"""Lifts typed in the notes of a Polar Flow workout (owner 2027-01-01), over Polar's v4 API. SYNTHETIC answers in the shape of the manual."""
import base64
import datetime as dt
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from backend.atlas.connectors import demo
from backend.atlas.connectors.base import ConnectorError, TokenSet
from backend.atlas.connectors.polarnotes import PolarNotes
from test_connector_autosync import _demo_env, ath, connect, db  # noqa: F401
from test_atlas_api import cli  # noqa: F401

TODAY = dt.date(2027, 1, 1)


@pytest.fixture()
def on(monkeypatch):
    for k, v in (('ATLAS_POLAR_NOTES', '1'), ('ATLAS_POLAR_CLIENT_ID', '12345'), ('ATLAS_POLAR_CLIENT_SECRET', 'verySecret')):
        monkeypatch.setenv(k, v)


def test_requests_as_in_polars_manual(on):
    asked = []

    def polar(r):
        asked.append(r)
        return httpx.Response(200, json={'access_token': 'a', 'expires_in': 43199} if r.method == 'POST' else {'trainingSessions': demo.polar_notes(TODAY)})
    p = PolarNotes(httpx.MockTransport(polar))
    u = urlsplit(p.authorize_url('https://x/cb', 'st', None))
    assert f'{u.netloc}{u.path}' == 'auth.polar.com/oauth/authorize' and {k: v[0] for k, v in parse_qs(u.query).items()} == {
        'client_id': '12345', 'response_type': 'code', 'scope': 'training_sessions:read', 'redirect_uri': 'https://x/cb', 'state': 'st'}
    t = p.refresh(TokenSet('old', 'again'))
    assert asked[0].headers['authorization'] == 'Basic ' + base64.b64encode(b'12345:verySecret').decode() == 'Basic MTIzNDU6dmVyeVNlY3JldA=='
    assert t.refresh_token == 'again' and not t.expired()                       # Polar gave no new one: the old one stays
    got = p.lift_sessions(t, TODAY, TODAY)
    q = parse_qs(asked[1].url.query.decode())
    assert q == {'from': ['2026-12-02T00:00:00'], 'to': ['2027-01-03T00:00:00']} and asked[1].url.path == '/v4/data/training-sessions/list'
    assert [(s['date'], s['text']) for s in got] == [('2026-12-29', 'Squat 100 kg x 5, Bench 80 kg x 8'), ('2026-12-30', 'Felt good, knee a bit sore')]


def test_odd_answers_and_a_refusal(on):
    for body in ({}, [], {'trainingSessions': None}, {'trainingSessions': [None, 3, {'note': 'Squat 100 kg x 5'}, {'note': 5, 'identifier': {'id': 'x'}}]}):
        assert PolarNotes(httpx.MockTransport(lambda r, b=body: httpx.Response(200, json=b))).lift_sessions(TokenSet('a'), TODAY, TODAY) == []
    with pytest.raises(ConnectorError, match='answered 400'):
        PolarNotes(httpx.MockTransport(lambda r: httpx.Response(400, json={'errorMessage': 'bad date'}))).lift_sessions(TokenSet('a'), TODAY, TODAY)
    with pytest.raises(ConnectorError):
        PolarNotes(httpx.MockTransport(lambda r: httpx.Response(403))).lift_sessions(TokenSet('a'), TODAY, TODAY)


def test_off_until_switched_on(ath, monkeypatch):  # noqa: F811
    c, _, drop = ath
    monkeypatch.setenv('ATLAS_POLAR_CLIENT_ID', 'x')
    monkeypatch.setenv('ATLAS_POLAR_CLIENT_SECRET', 'y')
    assert 'id="app-polarnotes"' not in c.get(drop).text and not PolarNotes().configured()


@pytest.mark.parametrize('form', ['0', '1'])
def test_lifts_in_a_note_wait_for_a_person_then_reach_p04(ath, on, monkeypatch, form):  # noqa: F811
    c, aid, drop = ath
    monkeypatch.setenv('ATLAS_ATHLETE_FORM', form)
    html = c.get(drop).text
    assert 'Connect Polar notes' in html and 'Notes without lifts are not kept' in html
    connect(c, drop, 'polarnotes')
    url = f'/api/v3/connectors/athletes/{aid}/lifts'
    w, = c.get(url).json()['waiting']                                          # the note of the run is not kept
    assert w['synthetic'] and w['text'].startswith('Squat') and [x['exercise'] for x in w['lifts']] == ['back_squat', 'bench_press']
    with db() as con:
        assert con.execute("SELECT last_error FROM connector_accounts WHERE provider='polarnotes'").fetchone()[0] is None
        n = lambda: con.execute("SELECT COUNT(*) FROM athlete_inbox WHERE athlete_id=? AND pipeline_id='P04' AND deleted_at IS NULL", (aid,)).fetchone()[0]  # noqa: E731
        assert n() == 0 and 'correct the text in the app' in c.get(drop).text
        r = c.post(url, json={'provider': 'polarnotes', 'item_id': w['item_id'], 'digest': w['digest'], 'use': True, 'unit': None})
        assert r.status_code == 200 and n() == 2
        assert con.execute("SELECT record FROM lift_sessions WHERE provider='polarnotes'").fetchone()[0] == ''        # the text is erased
    assert c.post(f'{drop}/apps/polarnotes/disconnect', follow_redirects=False).status_code == 303
