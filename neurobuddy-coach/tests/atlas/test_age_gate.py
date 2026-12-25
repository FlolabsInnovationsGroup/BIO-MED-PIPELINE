"""Age question and a parent's agreement (owner 2026-12-24). SYNTHETIC people; no email leaves the machine."""
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

import pytest

from backend.atlas import age_gate, mailer, privacy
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
    """An athlete whose page is new, with the age check on. sent: the emails that would have gone out."""
    monkeypatch.setenv('ATLAS_AGE_CHECK', '1')
    team = cli.post('/api/v3/teams', json={'name': 'Age (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Kim'}).json()['id']
    link = cli.post(f'/api/v3/connectors/droplinks/{aid}', json={'email': 'kim@example.org'}).json()['link']
    sent = []
    monkeypatch.setattr(mailer, 'send', lambda m: sent.append(m) or {'mode': 'smtp', 'sent': True, 'error': None})
    return cli, aid, link[link.index('/drop/'):], sent


def born(years):
    d = dt.date.today()
    return {'month': str(d.month), 'year': str(d.year - years - 1)}         # turned this age some time in the last year


def status(c, aid):
    return c.get(f'/api/v3/athletes/{aid}/age').json()['status']


def ask(c, drop, sent, email='parent@example.org'):
    c.post(f'{drop}/age', data=born(15))
    r = c.post(f'{drop}/parent', data={'email': email})
    text = sent[-1].get_content()
    return r, '/parent/' + text.split('/parent/')[1].split()[0]


YES = {'answer': 'yes', 'name': 'SYNTHETIC Parent', 'relation': 'parent', 'sure': '1'}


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


def test_minimum_age_is_never_under_13(monkeypatch):
    for raw, want in (('', 13), ('16', 16), ('8', 13), ('40', 18), ('x', 13)):
        monkeypatch.setenv('ATLAS_MIN_AGE', raw)
        assert age_gate.min_age() == want


# ------------------------------------------------------------------ the athlete's page
def test_page_asks_first_and_opens_for_an_adult(kid):
    c, aid, drop, sent = kid
    page = c.get(drop).text
    assert 'When were you born?' in page and 'My athlete folder' not in page and '18' not in page.split('</style>')[-1]
    assert c.post(f'{drop}/P11/event', files=[('upload', ('a.csv', b'x'))]).status_code == 403
    assert c.get(f'{drop}/apps/polar/go', follow_redirects=False).status_code == 403
    assert c.post(f'{drop}/age', data={'month': '5', 'year': 'abcd'}).status_code == 422
    c.post(f'{drop}/age', data=born(18))
    assert status(c, aid) == 'adult' and 'My athlete folder' in c.get(drop).text and sent == []
    c.post(f'{drop}/age', data=born(15))                                    # answered once
    assert status(c, aid) == 'adult'


def test_too_young_stays_closed_and_the_birth_month_is_not_kept(kid):
    c, aid, drop, _ = kid
    c.post(f'{drop}/age', data=born(11))
    assert status(c, aid) == 'too_young' and 'aged 13 and over' in c.get(drop).text
    with con() as db:
        assert db.execute('SELECT birth_month FROM athlete_age').fetchone()[0] is None
    c.post(f'{drop}/age', data=born(20))
    assert status(c, aid) == 'too_young'
    assert c.delete(f'/api/v3/athletes/{aid}/age').json()['reset'] is True and status(c, aid) == 'unknown'


def test_under_18_waits_for_the_parent_who_can_say_yes_and_take_it_back(kid):
    c, aid, drop, sent = kid
    c.post(f'{drop}/age', data=born(15))
    assert 'A parent needs to agree first' in c.get(drop).text and status(c, aid) == 'need_parent'
    assert c.post(f'{drop}/parent', data={'email': 'KIM@example.org'}).status_code == 422       # the athlete's own address
    r, link = ask(c, drop, sent)
    assert r.status_code == 200 and status(c, aid) == 'waiting' and sent[-1]['To'] == 'parent@example.org'
    assert link not in r.text and link not in json.dumps(c.get(f'/api/v3/athletes/{aid}/age').json())    # never shown to the athlete
    assert c.post(f'{drop}/parent', data={'email': 'other@example.org'}).status_code == 429

    page = c.get(link).text
    assert privacy.COMPANY in page and privacy.POLICY_URL in page and 'code in place of the name' in page
    assert ' checked' not in page.split('</style>')[-1]                     # nothing is ticked for the parent
    assert c.post(link, data={**YES, 'sure': ''}).status_code == 422 and c.post(link, data={**YES, 'name': ''}).status_code == 422
    assert status(c, aid) == 'waiting'
    assert 'Saved.' in c.post(link, data=YES).text
    assert status(c, aid) == 'agreed' and 'My athlete folder' in c.get(drop).text
    ai = c.get(f'/api/v3/athletes/{aid}/privacy').json()
    assert ai['ai_off'] is True and ai['set_by'] == 'parent'                # AI was not ticked
    assert c.post(f'{drop}/privacy', data={'ai': 'on'}).status_code == 409 and 'Only they can change this' in c.get(drop).text
    assert c.put(f'/api/v3/athletes/{aid}/privacy', json={'ai_off': False}).status_code == 409
    c.post(link, data={**YES, 'ai': '1'})
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is False
    with con() as db:
        kept = json.loads(db.execute('SELECT consent FROM athlete_age').fetchone()[0])
    assert kept['version'] == age_gate.CONSENT_VERSION and kept['ai'] is True and kept['text']

    c.post(link, data={'answer': 'no'})
    assert status(c, aid) == 'declined' and 'Your page is closed' in c.get(drop).text
    assert c.post(link, data=YES).status_code == 200 and status(c, aid) == 'agreed'


def test_nothing_new_is_added_while_held(kid):
    c, aid, drop, sent = kid
    shelf = {'athlete_id': aid, 'pipeline_id': 'P01', 'module_id': 'vo2max', 'role': 'baseline', 'protocol': 'ramp_cycle'}
    old = c.post('/api/v3/shelves', json=shelf)
    assert old.status_code == 201                                           # never asked: the coach works as before
    c.post(f'{drop}/age', data=born(18)); connect(c, drop, 'polar')
    c.delete(f'/api/v3/athletes/{aid}/age')
    _, link = ask(c, drop, sent)
    assert c.post('/api/v3/shelves', json=shelf).status_code == 409
    assert c.post(f'/api/v3/shelves/{old.json()["id"]}/fixture', json={'fixture_id': 'cpet_A'}).status_code == 409
    assert c.post(f'/api/v3/connectors/athletes/{aid}/polar/start', json={'consent': True}).status_code == 409
    with con() as db:
        assert privacy.ai_off(db, aid) and aid in privacy.left_out(db)
        before = db.execute("SELECT last_sync_at FROM connector_accounts WHERE provider='polar'").fetchone()[0]
    c.post(f'/api/v3/connectors/athletes/{aid}/polar/sync')
    with con() as db:
        assert db.execute("SELECT last_sync_at FROM connector_accounts WHERE provider='polar'").fetchone()[0] == before
    c.post(link, data={**YES, 'ai': '1'})
    assert c.post('/api/v3/shelves', json=shelf).status_code == 201
    with con() as db:
        assert not privacy.ai_off(db, aid) and aid not in privacy.left_out(db)


def test_turning_18_ends_it(kid, monkeypatch):
    c, aid, drop, sent = kid
    _, link = ask(c, drop, sent)
    c.post(link, data={'answer': 'no'})
    later = dt.date.today() + dt.timedelta(days=4 * 366)
    monkeypatch.setattr(age_gate, 'today', lambda: later)
    assert status(c, aid) == 'adult' and 'My athlete folder' in c.get(drop).text
    assert 'No agreement needed any more' in c.get(link).text
    c.post(f'{drop}/privacy', data={'ai': 'on'})                            # now the athlete decides about AI
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is False


# ------------------------------------------------------------------ links
def test_parent_links_expire_and_a_new_one_stops_the_old(kid, monkeypatch):
    c, aid, drop, sent = kid
    _, link = ask(c, drop, sent)
    r = c.post(f'/api/v3/athletes/{aid}/age/parent-link', json={'email': 'mum@example.org'}).json()
    assert r['link'] is None and sent[-1]['To'] == 'mum@example.org'
    assert c.get(link).status_code == 410 and c.post(link, data=YES).status_code == 410
    new = '/parent/' + sent[-1].get_content().split('/parent/')[1].split()[0]
    with con() as db:
        db.execute("UPDATE athlete_age SET link_expires='2026-01-01T00:00:00+00:00'")
    assert c.get(new).status_code == 410
    monkeypatch.setattr(mailer, 'send', lambda m: {'mode': 'dev', 'sent': False, 'error': None})
    r = c.post(f'/api/v3/athletes/{aid}/age/parent-link', json={}).json()   # no email set up: the coach passes it on
    assert r['email'] == 'mum@example.org' and '/parent/' in r['link']
    assert c.get('/parent/' + 'x' * 43).status_code == 410


def test_emailed_check_in_asks_the_age_too(kid):
    c, aid, drop, sent = kid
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
    c, aid, drop, sent = kid
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', 'a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=')
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    assert 'When were you born?' in c.get(drop).text                        # before the face scan
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 403
    _, link = ask(c, drop, sent)
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 403
    c.post(link, data=YES)                                                  # yes to the app, no to the face scan
    assert 'My athlete folder' in c.get(drop).text and c.post(f'{drop}/face/enrol', json=ENROL).status_code == 403
    c.post(link, data={**YES, 'face': '1'})
    assert 'Set up your face scan' in c.get(drop).text and c.post(f'{drop}/face/enrol', json=ENROL).status_code == 201
    assert 'My athlete folder' in c.get(drop).text
    c.post(link, data={'answer': 'no'})
    with con() as db:
        assert db.execute('SELECT COUNT(*) FROM athlete_faces').fetchone()[0] == 0


def test_a_stranger_cannot_answer_for_an_athlete_with_a_face_scan(kid, monkeypatch):
    c, aid, drop, _ = kid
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
def test_goes_with_the_athlete_and_the_parent_page_is_public(kid, monkeypatch):
    c, aid, drop, sent = kid
    _, link = ask(c, drop, sent)
    monkeypatch.setenv('ATLAS_COACH_GATE', 'device')
    assert c.get(link).status_code == 200 and c.get(f'/api/v3/athletes/{aid}/age').status_code == 401
    monkeypatch.setenv('ATLAS_COACH_GATE', '')
    assert c.delete(f'/api/v3/athletes/{aid}').status_code == 200
    with con() as db:
        assert db.execute('SELECT COUNT(*) FROM athlete_age').fetchone()[0] == 0
    assert c.get(link).status_code == 410


def test_coach_screen_has_it():
    js = (Path(__file__).resolve().parents[2] / 'v2' / 'atlas.js').read_text()
    assert "label: 'Age and parent'" in js and '/age/parent-link' in js
