"""Agreement at sign-up, with a signed section for Washington and Illinois (owner 2026-12-25). SYNTHETIC people."""
import datetime as dt
import html
import re

import pytest

from backend.atlas import age_gate, privacy, signup
from test_age_gate import born, con, kid, paper  # noqa: F401
from test_atlas_api import cli  # noqa: F401
from test_face_lock import ANN, ANN2

ENROL = {'descriptors': [ANN, ANN2, ANN], 'consent': True}
NAME = 'SYNTHETIC Kim Lee'


@pytest.fixture()
def adult(kid, monkeypatch):  # noqa: F811
    """18 or over, with the sign-up on: the age question is answered, nothing is agreed yet."""
    monkeypatch.setenv('ATLAS_SIGNUP', '1')
    c, aid, drop = kid
    c.post(f'{drop}/age', data=born(30))
    return c, aid, drop


def text(r):
    return html.unescape(r.text)


def where(c, drop, live, **train):
    return c.post(f'{drop}/signup/where', data={'live': live, **train})


def agree(c, drop, live, train=(), **answers):
    places = {'live': live, **{f'train_{t}': 'yes' for t in train}}
    page = where(c, drop, **places).text
    return c.post(f'{drop}/signup', data={**places, 'digest': re.search(r'name="digest" value="(\w+)"', page)[1], **answers}, follow_redirects=False)


WA = {'box_WA_0': 'yes', 'box_WA_1': 'yes', 'sign_WA': NAME}


def state(c, aid):
    return c.get(f'/api/v3/athletes/{aid}/signup').json()


def test_page_stays_closed_until_the_athlete_agrees(adult):
    c, aid, drop = adult
    assert 'Where do you live?' in text(c.get(drop)) and 'My athlete folder' not in c.get(drop).text
    assert c.post(f'{drop}/P11/event', files=[('upload', ('a.csv', b'x'))]).status_code == 403
    assert where(c, drop, '').status_code == 422 and where(c, drop, 'XX').status_code == 422
    page = where(c, drop, 'TX')
    assert ' checked' not in page.text and signup.coach_box() in text(page) and signup.ai_box() in text(page)
    assert 'Washington' not in page.text and 'Illinois' not in page.text
    no = agree(c, drop, 'TX', ai='yes')                                     # the AI yes is not a yes to the coach
    assert no.status_code == 422 and 'Without sharing with your coach the app cannot work' in no.text and state(c, aid)['status'] == 'none'
    assert agree(c, drop, 'TX', coach='yes').status_code == 303
    assert 'My athlete folder' in c.get(drop).text and state(c, aid)['status'] == 'joined' and state(c, aid)['places'] == ['Texas']


def test_no_to_the_ai_leaves_the_rest_open_and_only_the_athlete_changes_it(adult):
    c, aid, drop = adult
    agree(c, drop, 'UK', coach='yes')
    p = c.get(f'/api/v3/athletes/{aid}/privacy').json()
    assert p['ai_off'] is True and p['set_by'] == 'athlete' and p['held'] is None
    assert c.put(f'/api/v3/athletes/{aid}/privacy', json={'ai_off': False}).status_code == 409
    assert 'My athlete folder' in c.get(drop).text
    c.post(f'{drop}/privacy', data={'ai': 'on'})
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is False
    with con() as db:
        assert [r['event'] for r in signup.rows(db, aid)] == ['joined', 'ai_on']
    agree(c, drop, 'UK', coach='yes', ai='yes')
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is False


@pytest.mark.parametrize('missing', ['box_WA_0', 'box_WA_1', 'sign_WA'])
def test_washington_needs_both_boxes_and_the_name(adult, missing):
    c, aid, drop = adult
    r = agree(c, drop, 'WA', **{k: v for k, v in WA.items() if k != missing})
    assert r.status_code == 422 and state(c, aid)['status'] == 'none' and 'My athlete folder' not in c.get(drop).text


def test_washington_text_is_shown_and_the_signature_is_kept(adult):
    c, aid, drop = adult
    page = text(where(c, drop, 'WA'))
    s = signup.state_text('WA')
    assert len(s['boxes']) == 2 and all(b in page for b in s['boxes']) and s['title'] in page and s['sign'] in page
    assert signup.coach_box() not in page and 'name="coach"' not in page      # the same thing is not asked twice
    assert '[Box' not in page and ' checked' not in page
    assert agree(c, drop, 'WA', **WA).status_code == 303
    a = state(c, aid)
    assert a['signed'] == [{'state': 'Washington', 'name': NAME, 'version': s['version']}] and a['ai_at_signup'] is False
    with con() as db:
        row, = signup.rows(db, aid)
        x = row['record']['signed'][0]
        assert x['paragraphs'] == s['paragraphs'] and x['boxes'] == s['boxes'] and row['at'][:10] == dt.datetime.now(dt.timezone.utc).date().isoformat()
    for r in (c.get(f'{drop}/signup/record'), c.get(f'/api/v3/athletes/{aid}/signup/record')):
        assert r.status_code == 200 and NAME in r.text and s['boxes'][0] in text(r) and 'Not agreed:' in text(r)


def test_training_in_a_state_counts_and_two_states_need_two_signatures(adult):
    c, aid, drop = adult
    page = text(where(c, drop, 'OR', train_WA='yes', train_IL='yes'))
    assert signup.state_text('WA')['title'] in page and signup.state_text('IL')['title'] in page
    assert agree(c, drop, 'OR', ('WA', 'IL'), **WA).status_code == 422
    assert agree(c, drop, 'OR', ('WA', 'IL'), **WA, sign_IL=NAME).status_code == 303
    assert [s['state'] for s in state(c, aid)['signed']] == ['Washington', 'Illinois']


def test_illinois_signs_before_any_face_scan_and_the_pin_stays_a_choice(adult, monkeypatch):
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    c, aid, drop = adult
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 403
    assert agree(c, drop, 'IL', coach='yes').status_code == 422
    assert agree(c, drop, 'IL', coach='yes', sign_IL=NAME).status_code == 303
    page = c.get(drop).text
    assert 'Use a PIN' in page and 'Use a face scan' in page
    c.post(f'{drop}/pin/set', data={'pin': '482915', 'again': '482915'})
    assert 'My athlete folder' in c.get(drop).text
    with con() as db:
        assert db.execute('SELECT COUNT(*) FROM athlete_faces').fetchone()[0] == 0


def test_illinois_a_face_scan_from_before_the_signature_is_deleted(adult, monkeypatch):
    c, aid, drop = adult
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    monkeypatch.setenv('ATLAS_SIGNUP', '0')
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 201
    monkeypatch.setenv('ATLAS_SIGNUP', '1')
    assert agree(c, drop, 'IL', coach='yes', sign_IL=NAME).status_code == 303
    assert c.get(f'/api/v3/athletes/{aid}/face-scan').json()['way'] is None


def test_a_link_without_the_pin_cannot_sign_or_take_back(adult, monkeypatch):
    c, aid, drop = adult
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    agree(c, drop, 'TX', coach='yes')
    c.post(f'{drop}/pin/set', data={'pin': '482915', 'again': '482915'})
    c.cookies.clear()
    assert where(c, drop, 'TX').status_code == 401 and c.post(f'{drop}/signup', data={'live': 'TX'}).status_code == 401
    assert c.post(f'{drop}/signup/leave').status_code == 401 and c.get(f'{drop}/signup/record').status_code == 401
    assert state(c, aid)['status'] == 'joined'


def test_taking_it_back_deletes_the_face_scan_and_keeps_the_pin(adult, monkeypatch):
    c, aid, drop = adult
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    agree(c, drop, 'TX', coach='yes')
    assert c.post(f'{drop}/face/enrol', json=ENROL).status_code == 201
    c.post(f'{drop}/signup/leave')
    assert c.get(f'/api/v3/athletes/{aid}/face-scan').json()['way'] is None
    agree(c, drop, 'IL', coach='yes', sign_IL=NAME)
    c.post(f'{drop}/pin/set', data={'pin': '482915', 'again': '482915'})
    c.post(f'{drop}/signup/leave')
    assert 'You took back your agreement' in c.get(drop).text and c.get(f'/api/v3/athletes/{aid}/face-scan').json()['way'] == 'pin'


def test_held_until_agreed_and_after_taking_it_back(adult):
    c, aid, drop = adult
    shelf = {'athlete_id': aid, 'pipeline_id': 'P11', 'module_id': 'event', 'role': 'baseline', 'protocol': 'x', 'label': 'x'}
    held = c.post('/api/v3/shelves', json=shelf)
    assert held.status_code == 409 and signup.NOT_YET in held.json()['detail']
    with con() as db:
        assert privacy.ai_off(db, aid) and aid in privacy.left_out(db)
    agree(c, drop, 'TX', coach='yes', ai='yes')
    assert signup.NOT_YET not in c.post('/api/v3/shelves', json=shelf).text
    with con() as db:
        assert not privacy.ai_off(db, aid)
    assert 'Take back my agreement' in c.get(drop).text
    c.post(f'{drop}/signup/leave')
    assert state(c, aid)['status'] == 'left' and 'You took back your agreement' in c.get(drop).text
    assert signup.LEFT in c.post('/api/v3/shelves', json=shelf).json()['detail']
    with con() as db:
        assert privacy.ai_off(db, aid) and aid in privacy.left_out(db) and len(signup.rows(db, aid)) == 2
    agree(c, drop, 'TX', coach='yes')
    assert 'My athlete folder' in c.get(drop).text and state(c, aid)['agreements'] == 3


def test_an_athlete_who_was_never_asked_is_not_held(kid, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_SIGNUP', '1')
    c, aid, _ = kid
    with con() as db:
        assert age_gate.held(db, aid) is None and signup.held_ids(db) == set()
        assert privacy.ai_off(db, aid) and aid in privacy.left_out(db)       # but the AI waits for their own yes
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['held'] == signup.AI_WAITS
    assert c.put(f'/api/v3/athletes/{aid}/privacy', json={'ai_off': False}).status_code == 409


def test_a_new_text_version_is_read_again_and_an_old_page_is_refused(adult, monkeypatch):
    c, aid, drop = adult
    old = where(c, drop, 'TX').text
    agree(c, drop, 'TX', coach='yes')
    monkeypatch.setattr(signup, 'TEXT_VERSION', 'atlas-signup/2')
    monkeypatch.setattr(signup, 'coach_box', lambda: 'I agree to something new.')
    assert state(c, aid)['status'] == 'renew' and 'Our terms changed' in c.get(drop).text
    with con() as db:
        assert signup.held(db, aid) is None
    r = c.post(f'{drop}/signup', data={'live': 'TX', 'coach': 'yes', 'digest': re.search(r'name="digest" value="(\w+)"', old)[1]})
    assert r.status_code == 422 and 'changed while you were reading' in r.text
    assert agree(c, drop, 'TX', coach='yes').status_code == 303 and state(c, aid)['status'] == 'joined'
    assert 'I agree to something new.' in c.get(f'{drop}/signup/record').text and signup.TEXT_VERSION in c.get(f'{drop}/signup/record').text


def test_under_18_the_parent_signs_the_state_page_on_paper(kid, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_SIGNUP', '1')
    c, aid, drop = kid
    assert where(c, drop, 'WA').status_code == 403                           # the age question comes first
    c.post(f'{drop}/age', data=born(15))
    assert where(c, drop, 'WA').status_code == 403
    assert paper(c, aid, states=None).status_code == 422
    no = paper(c, aid, states=['WA', 'IL'])
    assert no.status_code == 422 and 'page for Washington and Illinois' in no.json()['detail']
    assert paper(c, aid, states=['WA'], state_pages_signed=True).json()['states'] == ['WA']
    assert 'My athlete folder' in c.get(drop).text and 'Take back my agreement' not in c.get(drop).text
    assert where(c, drop, 'WA').status_code == 409 and state(c, aid)['status'] == 'paper'


def test_names_are_escaped_and_the_record_goes_with_the_athlete(adult):
    c, aid, drop = adult
    agree(c, drop, 'IL', coach='yes', sign_IL='<script>x</script>')
    assert '<script>' not in c.get(f'{drop}/signup/record').text
    assert c.delete(f'/api/v3/athletes/{aid}').status_code == 200
    with con() as db:
        assert db.execute('SELECT COUNT(*) FROM athlete_signups').fetchone()[0] == 0


def test_coach_screen_can_read_but_not_sign():
    from pathlib import Path
    js = (Path(__file__).parents[2] / 'v2' / 'atlas.js').read_text(encoding='utf-8')
    assert "label: 'Sign-up agreement'" in js and 'state_pages_signed' in js and "/signup`, {method" not in js
