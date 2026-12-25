"""Age question and a parent's written agreement (owner 2026-12-24 and 25). SYNTHETIC people."""
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

import pytest

from backend.atlas import age_gate, privacy
from test_atlas_api import cli  # noqa: F401
from test_connector_autosync import _demo_env, connect  # noqa: F401
from test_face_lock import ANN, ANN2

ENROL = {'descriptors': [ANN, ANN2, ANN], 'consent': True}


def con():
    c = sqlite3.connect(next(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('coach.sqlite3')))
    c.row_factory = sqlite3.Row
    return c


@pytest.fixture()
def kid(cli, monkeypatch):  # noqa: F811
    """An athlete whose page is new, with the age check on."""
    monkeypatch.setenv('ATLAS_AGE_CHECK', '1')
    team = cli.post('/api/v3/teams', json={'name': 'Age (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Kim'}).json()['id']
    link = cli.post(f'/api/v3/connectors/droplinks/{aid}', json={'email': 'kim@example.org'}).json()['link']
    return cli, aid, link[link.index('/drop/'):]


def born(years):
    d = dt.date.today()
    return {'month': str(d.month), 'year': str(d.year - years - 1)}         # turned this age some time in the last year


def status(c, aid):
    return c.get(f'/api/v3/athletes/{aid}/age').json()['status']


def paper(c, aid, **change):
    """The company talked with the parent, decided yes and has the signed paper; ai and face are the choices on it."""
    return c.put(f'/api/v3/athletes/{aid}/age/agreement', json={
        'received': True, 'company_agreed': True, 'company_has_paper': True, 'talked_with': 'SYNTHETIC Parent',
        'talked_by': 'SYNTHETIC Staff', 'talked_on': dt.date.today().isoformat(), 'parent_name': 'SYNTHETIC Parent', 'relation': 'parent',
        'signed_on': dt.date.today().isoformat(), 'states': [], **change})


def taken_back(c, aid):
    return c.put(f'/api/v3/athletes/{aid}/age/agreement', json={'received': False})


# ------------------------------------------------------------------ the age itself
def test_age_known_answers():
    on = dt.date(2026, 12, 24)
    assert age_gate.age_from('2008-11', on) == 18
    assert age_gate.age_from('2008-12', on) == 17             # the day is not known: 18 only once the month is over
    assert age_gate.age_from('2008-12', dt.date(2027, 1, 1)) == 18
    assert age_gate.age_from('2013-11', on) == 13 and age_gate.age_from('2013-12', on) == 12


@pytest.mark.parametrize('month, year', [('', '2000'), ('13', '2000'), ('0', '2000'), ('5', '20'), ('5', '1850'), ('5', '2999'), ('x', 'y')])
def test_nonsense_dates_are_asked_again(month, year):
    with pytest.raises(ValueError):
        age_gate.clean_birth(month, year)


# ------------------------------------------------------------------ the athlete's page
def test_page_asks_first_and_opens_for_an_adult(kid):
    c, aid, drop = kid
    page = c.get(drop).text
    assert 'When were you born?' in page and 'My athlete folder' not in page and '18' not in page.split('</style>')[-1]
    assert c.post(f'{drop}/P11/event', files=[('upload', ('a.csv', b'x'))]).status_code == 403
    assert c.get(f'{drop}/apps/polar/go', follow_redirects=False).status_code == 403
    assert c.post(f'{drop}/age', data={'month': '5', 'year': 'abcd'}).status_code == 422
    c.post(f'{drop}/age', data=born(18))
    assert status(c, aid) == 'adult' and 'My athlete folder' in c.get(drop).text
    c.post(f'{drop}/age', data=born(15))                                    # answered once
    assert status(c, aid) == 'adult'


def test_no_fixed_minimum_age_and_under_13_the_birth_month_is_not_kept(kid):
    c, aid, drop = kid
    c.post(f'{drop}/age', data=born(8))
    a = c.get(f'/api/v3/athletes/{aid}/age').json()
    assert a['status'] == 'waiting' and a['under_13'] is True and a['age'] is None and 'min_age' not in a
    assert 'We need to talk with a parent first' in c.get(drop).text
    with con() as db:
        assert db.execute('SELECT birth_month FROM athlete_age').fetchone()[0] is None
    c.post(f'{drop}/age', data=born(20))                                    # answered once
    assert status(c, aid) == 'waiting'
    d = dt.date.today()
    for bad in ('', '2015', 'x-y', f'{d.year - 30}-01', '2999-01'):         # it has to come from the paper, and be under 18
        assert paper(c, aid, birth_month=bad).status_code == 422, bad
    got = paper(c, aid, birth_month=f'{d.year - 9}-{d.month:02d}').json()
    assert got['status'] == 'agreed' and got['age'] == 8 and 'My athlete folder' in c.get(drop).text
    assert c.delete(f'/api/v3/athletes/{aid}/age').json()['reset'] is True and status(c, aid) == 'unknown'


def test_under_18_waits_for_the_conversation_the_decision_and_the_signed_paper(kid):
    c, aid, drop = kid
    assert paper(c, aid).status_code == 409                                 # the age is not known yet
    c.post(f'{drop}/age', data=born(15))
    page = c.get(drop).text
    assert 'We need to talk with a parent first' in page and privacy.COMPANY in page and status(c, aid) == 'waiting'
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    for bad in ({'company_has_paper': False}, {'company_agreed': False}, {'talked_with': ''}, {'talked_by': ' '}, {'talked_on': ''},
                {'talked_on': tomorrow}, {'parent_name': ' '}, {'relation': 'coach'}, {'signed_on': ''}, {'signed_on': '25/12/2026'},
                {'signed_on': tomorrow}, {'signed_on': '1990-01-01'}):
        assert paper(c, aid, **bad).status_code == 422, bad
    assert status(c, aid) == 'waiting' and c.get(drop).text == page

    got = paper(c, aid).json()
    assert got['status'] == 'agreed' and got['signed_on'] == dt.date.today().isoformat() and got['face_ok'] is False
    assert (got['talked_with'], got['talked_by'], got['talked_on']) == ('SYNTHETIC Parent', 'SYNTHETIC Staff', dt.date.today().isoformat())
    assert got['age'] == 15 and got['under_13'] is False
    assert 'My athlete folder' in c.get(drop).text
    ai = c.get(f'/api/v3/athletes/{aid}/privacy').json()
    assert ai['ai_off'] is True and ai['set_by'] == 'parent'                # no yes to AI on the paper
    assert c.post(f'{drop}/privacy', data={'ai': 'on'}).status_code == 409 and 'can only change with a newer agreement' in c.get(drop).text
    assert c.put(f'/api/v3/athletes/{aid}/privacy', json={'ai_off': False}).status_code == 409
    paper(c, aid, ai=True)                                                  # a newer paper
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is False
    with con() as db:
        kept = json.loads(db.execute('SELECT consent FROM athlete_age').fetchone()[0])
    assert kept['version'] == age_gate.CONSENT_VERSION and kept['ai'] is True and kept['company_has_paper'] is True and kept['talked_with'] == 'SYNTHETIC Parent'

    assert taken_back(c, aid).json()['status'] == 'declined' and 'Your page is closed' in c.get(drop).text
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is True
    assert paper(c, aid).json()['status'] == 'agreed'
    no = c.put(f'/api/v3/athletes/{aid}/age/agreement', json={'received': False, 'refused_by': 'company'}).json()
    assert no['status'] == 'declined' and no['refused_by'] == 'company' and 'Your page is closed' in c.get(drop).text


def test_no_agreement_for_an_adult(kid):
    c, aid, drop = kid
    c.post(f'{drop}/age', data=born(18))
    assert paper(c, aid).status_code == 409 and taken_back(c, aid).status_code == 409


def test_the_athlete_cannot_record_it_and_the_parent_has_no_page(kid, monkeypatch):
    c, aid, drop = kid
    c.post(f'{drop}/age', data=born(15))
    assert c.post(f'{drop}/parent', data={'email': 'x@example.org'}).status_code in (403, 404, 405)
    assert c.get('/parent/' + 'x' * 43).status_code == 404
    monkeypatch.setenv('ATLAS_COACH_GATE', 'device')
    assert paper(c, aid).status_code == 401 and c.get(f'/api/v3/athletes/{aid}/age').status_code == 401
    monkeypatch.setenv('ATLAS_COACH_GATE', '')
    assert status(c, aid) == 'waiting'


def test_nothing_new_is_added_while_held(kid):
    c, aid, drop = kid
    shelf = {'athlete_id': aid, 'pipeline_id': 'P01', 'module_id': 'vo2max', 'role': 'baseline', 'protocol': 'ramp_cycle'}
    old = c.post('/api/v3/shelves', json=shelf)
    assert old.status_code == 201                                           # never asked: the coach works as before
    c.post(f'{drop}/age', data=born(18)); connect(c, drop, 'polar')
    c.delete(f'/api/v3/athletes/{aid}/age')
    c.post(f'{drop}/age', data=born(15))
    assert c.post('/api/v3/shelves', json=shelf).status_code == 409
    assert c.post(f'/api/v3/shelves/{old.json()["id"]}/fixture', json={'fixture_id': 'cpet_A'}).status_code == 409
    assert c.post(f'/api/v3/connectors/athletes/{aid}/polar/start', json={'consent': True}).status_code == 409
    with con() as db:
        assert privacy.ai_off(db, aid) and aid in privacy.left_out(db)
        before = db.execute("SELECT last_sync_at FROM connector_accounts WHERE provider='polar'").fetchone()[0]
    c.post(f'/api/v3/connectors/athletes/{aid}/polar/sync')
    with con() as db:
        assert db.execute("SELECT last_sync_at FROM connector_accounts WHERE provider='polar'").fetchone()[0] == before
    paper(c, aid, ai=True)
    assert c.post('/api/v3/shelves', json=shelf).status_code == 201
    with con() as db:
        assert not privacy.ai_off(db, aid) and aid not in privacy.left_out(db)


def test_turning_18_ends_it(kid, monkeypatch):
    c, aid, drop = kid
    c.post(f'{drop}/age', data=born(15))
    taken_back(c, aid)
    later = dt.date.today() + dt.timedelta(days=4 * 366)
    monkeypatch.setattr(age_gate, 'today', lambda: later)
    assert status(c, aid) == 'adult' and 'My athlete folder' in c.get(drop).text
    assert paper(c, aid).status_code == 409
    c.post(f'{drop}/privacy', data={'ai': 'on'})                            # now the athlete decides about AI
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is False


# ------------------------------------------------------------------ other pages
def test_emailed_check_in_asks_the_age_too(kid):
    c, aid, drop = kid
    with con() as db:
        cols = [x[1] for x in db.execute('PRAGMA table_info(atlas_checkin_requests)')]
        row = dict.fromkeys(cols, '') | {'id': 'r1', 'athlete_id': aid, 'token': 't' * 43, 'status': 'sent', 'role': 'baseline',
                                         'protocol': 'weekly', 'expires_at': '2999-01-01T00:00:00+00:00', 'created_at': '2026-12-24T00:00:00+00:00'}
        db.execute(f'INSERT INTO atlas_checkin_requests({",".join(cols)}) VALUES({",".join("?" * len(cols))})', [row[k] for k in cols])
    url = '/checkin/' + 't' * 43
    assert 'When were you born?' in c.get(url).text and c.post(url, data={}).status_code == 403
    c.post(f'{url}/age', data=born(18))
    assert 'When were you born?' not in c.get(url).text


# ------------------------------------------------------------------ face scan
def test_face_scan_needs_the_parents_own_yes(kid, monkeypatch):
    c, aid, drop = kid
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', 'a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=')
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    assert 'When were you born?' in c.get(drop).text                        # before the face scan
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 403
    c.post(f'{drop}/age', data=born(15))
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 403
    pin = {'pin': '482915', 'again': '482915'}
    assert c.post(f'{drop}/pin/set', data=pin).status_code == 403
    paper(c, aid)                                                           # yes to the app, no to the face scan: a PIN is the only way
    page = c.get(drop).text
    assert 'Choose a PIN to open your page' in page and 'Use a face scan' not in page and 'My athlete folder' not in page
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 403
    page = c.post(f'{drop}/pin/set', data=pin).text
    assert 'My athlete folder' in page and 'Opened with your face scan' not in page and 'Face scan:' not in page
    paper(c, aid, face=True)
    c.post(f'{drop}/pin/change')
    assert 'Use a face scan' in c.get(drop).text and c.post(f'{drop}/face/enrol', json=ENROL).status_code == 201
    assert 'My athlete folder' in c.get(drop).text
    taken_back(c, aid)
    with con() as db:
        assert db.execute('SELECT COUNT(*) FROM athlete_faces').fetchone()[0] == 0


def test_a_stranger_cannot_answer_for_an_athlete_with_a_face_scan(kid, monkeypatch):
    c, aid, drop = kid
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', 'a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=')
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    monkeypatch.setenv('ATLAS_AGE_CHECK', '0')
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 201      # set up before the age question existed
    monkeypatch.setenv('ATLAS_AGE_CHECK', '1')
    assert 'When were you born?' in c.get(drop).text
    c.cookies.clear()
    assert 'Scan your face to open' in c.get(drop).text and c.post(f'{drop}/age', data=born(18)).status_code == 401
    assert status(c, aid) == 'unknown'


# ------------------------------------------------------------------ the rest
def test_goes_with_the_athlete(kid):
    c, aid, drop = kid
    c.post(f'{drop}/age', data=born(15)); paper(c, aid)
    assert c.delete(f'/api/v3/athletes/{aid}').status_code == 200
    with con() as db:
        assert db.execute('SELECT COUNT(*) FROM athlete_age').fetchone()[0] == 0


def test_coach_screen_has_it():
    js = (Path(__file__).resolve().parents[2] / 'v2' / 'atlas.js').read_text()
    assert 'Check with your lawyer before you say yes' in js                 # under 13
    assert "label: 'Age and parent'" in js and '/age/agreement' in js and 'parent-link' not in js
