"""Face scan lock for the athlete's Atlas (owner 2026-12-10). SYNTHETIC descriptors: unit vectors made from seeds,
not real faces. The browser part (face-api) is checked in the browser walkthrough."""
import datetime as dt
import json
import math
import random
import sqlite3
from pathlib import Path

import pytest

from backend.atlas.connectors import drop_page, face_lock, pin_lock
from test_atlas_api import cli  # noqa: F401


def face(seed, noise=0.0, base=None):
    rnd = random.Random(seed)
    v = list(base) if base else [rnd.gauss(0, 1) for _ in range(128)]
    if not base:
        n = math.sqrt(sum(x * x for x in v)); v = [x / n for x in v]
    if noise:
        v = [x + rnd.gauss(0, noise) for x in v]
    return v


ANN = face(1)
ANN2 = face(11, 0.01, ANN)            # the same face, another frame (distance ~0.11)
OTHER = face(2)                       # someone else (distance ~1.4)


@pytest.fixture()
def lk(cli, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', 'a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=')
    monkeypatch.setenv('ATLAS_FACE_LOCK', '1')
    team = cli.post('/api/v3/teams', json={'name': 'Face (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Ann'}).json()['id']
    link = cli.post(f'/api/v3/connectors/droplinks/{aid}', json={'email': None}).json()['link']
    return cli, aid, link[link.index('/drop/'):]


def test_known_answers():
    assert face_lock.distance([0.0] * 127 + [1.0], [0.0] * 127 + [0.5]) == 0.5
    assert face_lock.distance(ANN, ANN2) < 0.2 < 1.0 < face_lock.distance(ANN, OTHER)
    assert face_lock.clean([0.0] * 128) is None and face_lock.clean([0.1] * 127) is None and face_lock.clean(['x'] * 128) is None
    assert face_lock.clean([float('nan')] + ANN[1:]) is None and face_lock.clean(ANN) == ANN
    assert face_lock.consistent([ANN, ANN2, face(12, 0.01, ANN)]) and not face_lock.consistent([ANN, OTHER, ANN2])
    assert face_lock.threshold() == 0.5


def test_first_visit_sets_up_the_face_scan_then_every_visit_needs_it(lk, tmp_path):
    c, aid, path = lk
    r = c.get(path)
    assert r.status_code == 200 and 'Choose how you open your page' in r.text and 'I agree' in r.text
    assert "camera=(self)" in r.headers['permissions-policy'] and "script-src 'self'" in r.headers['content-security-policy']
    assert 'unsafe-eval\'' not in r.headers['content-security-policy'].replace('wasm-unsafe-eval', '')
    # locked: no files, no messages, no check-in
    up = c.post(path + '/P01/lactate', files=[('upload', ('SYNTHETIC.csv', b'stage,power_w,lactate_mmol\n1,100,1\n'))], data={'role': 'baseline', 'date': '2026-11-01'})
    assert up.status_code == 401 and 'Open your page first' in up.text
    assert c.post(path + '/message', data={'body': 'hi'}).status_code == 401
    assert c.get(path + '/checkin', follow_redirects=False).status_code == 401
    # consent and 3 matching scans are needed
    assert c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': False}).status_code == 422
    assert c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2], 'consent': True}).status_code == 422
    assert c.post(path + '/face/enrol', json={'descriptors': [ANN, OTHER, ANN2], 'consent': True}).status_code == 422
    r = c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, face(12, 0.01, ANN)], 'consent': True})
    assert r.status_code == 201 and 'atlas_face' in r.cookies
    page = c.get(path)
    assert 'Log out (scan your face)' in page.text and 'My athlete folder' in page.text
    up = c.post(path + '/P01/lactate', files=[('upload', ('SYNTHETIC.csv', b'stage,power_w,lactate_mmol\n1,100,1\n'))], data={'role': 'baseline', 'date': '2026-11-01'})
    assert up.status_code == 201, up.text
    assert c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True}).status_code == 409   # once
    # the template is sealed: no numbers in the database
    db = next(Path(tmp_path).rglob('*.sqlite3'), None) or next(Path(tmp_path).rglob('*.db'))
    with sqlite3.connect(db) as con:
        tpl = con.execute('SELECT template FROM athlete_faces').fetchone()[0]
    assert tpl.startswith('v1:') and str(round(ANN[0], 4))[2:] not in tpl
    # logging out takes a matching scan
    assert c.post(path + '/face/logout', json={'descriptors': [OTHER]}).status_code == 403
    assert 'Log out' in c.get(path).text
    assert c.post(path + '/face/logout', json={'descriptors': [face(13, 0.01, ANN)]}).status_code == 200
    c.cookies.clear()
    assert 'Scan your face to open your Atlas' in c.get(path).text
    # opening again: someone else's face does not open it, the athlete's does
    assert c.post(path + '/face/unlock', json={'descriptors': [OTHER]}).status_code == 403
    r = c.post(path + '/face/unlock', json={'descriptors': [face(14, 0.01, ANN)]})
    assert r.status_code == 200 and 'Log out' in c.get(path).text
    st = c.get(f'/api/v3/athletes/{aid}/face-scan').json()
    assert st['set_up'] and st['open_sessions'] == 1 and st['last_match_at']


def test_too_many_failed_scans_wait_and_the_coach_can_reset(lk):
    c, aid, path = lk
    c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True})
    c.cookies.clear()
    for _ in range(9):
        assert c.post(path + '/face/unlock', json={'descriptors': [OTHER]}).status_code == 403
    assert c.post(path + '/face/unlock', json={'descriptors': [OTHER]}).status_code == 403
    assert c.post(path + '/face/unlock', json={'descriptors': [ANN]}).status_code == 429      # even the right face waits
    assert c.delete(f'/api/v3/athletes/{aid}/face-scan').json()['reset'] is True
    assert 'Choose how you open your page' in c.get(path).text
    assert c.get(f'/api/v3/athletes/{aid}/face-scan').json()['set_up'] is False


def test_the_athlete_can_delete_their_face_scan_and_it_goes_with_the_athlete(lk, tmp_path):
    c, aid, path = lk
    c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True})
    assert c.post(path + '/face/forget').status_code == 200
    c.cookies.clear()
    assert 'Choose how you open your page' in c.get(path).text
    assert c.post(path + '/face/forget').status_code == 401
    c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True})
    assert c.delete(f'/api/v3/athletes/{aid}').status_code == 200
    db = next(Path(tmp_path).rglob('*.sqlite3'), None) or next(Path(tmp_path).rglob('*.db'))
    with sqlite3.connect(db) as con:
        assert [con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('athlete_faces', 'athlete_face_sessions', 'athlete_face_tries', 'athlete_verify_choices')] == [0, 0, 0, 0]


def test_lock_off_keeps_the_page_open(cli, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_FACE_LOCK', '0')
    team = cli.post('/api/v3/teams', json={'name': 'Open (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Bo'}).json()['id']
    link = cli.post(f'/api/v3/connectors/droplinks/{aid}', json={'email': None}).json()['link']
    r = cli.get(link[link.index('/drop/'):])
    assert 'My athlete folder' in r.text and 'Log out' not in r.text


# ------------------------------------------------------------------ the PIN, for athletes who do not want a face scan (owner 2026-12-25)
PIN = {'pin': '482915', 'again': '482915'}


def rows(tmp_path, sql):
    db = next(Path(tmp_path).rglob('*.sqlite3'), None) or next(Path(tmp_path).rglob('*.db'))
    with sqlite3.connect(db) as con:
        return con.execute(sql).fetchall()


def test_pin_known_answers():
    kept = pin_lock.make('482915')
    assert pin_lock.matches(kept, '482915') and pin_lock.matches(kept, ' 482915 ') and '482915' not in json.dumps(kept)
    assert not any(pin_lock.matches(kept, x) for x in ('482916', '', None, '4829150', '48291a', '٤٨٢٩١٥'))
    assert pin_lock.make('482915')['hash'] != kept['hash']                  # salted
    for bad in ('', '12345', '1234567', 'abcdef', '111111', '123456', '654321', '789012', '٤٨٢٩١٥'):
        with pytest.raises(ValueError):
            pin_lock.clean(bad, bad)
    with pytest.raises(ValueError):
        pin_lock.clean('482915', '482916')


def test_the_face_scan_is_a_free_choice(lk, tmp_path):
    c, aid, path = lk
    page = c.get(path).text
    assert 'You do not have to use the face scan' in page and 'Use a PIN' in page and 'Use a face scan' in page
    assert ' checked' not in page and drop_page.FACE_CONSENT in page and 'only to check that it is you' in page
    assert 'Need another way' in page
    c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True})
    choice, consent = rows(tmp_path, 'SELECT choice, consent FROM athlete_verify_choices')[0]
    assert choice == 'face' and json.loads(consent)['text'] == drop_page.FACE_CONSENT and json.loads(consent)['kept'] == drop_page.face_facts()
    assert c.post(path + '/pin/set', data=PIN).status_code == 409           # one way at a time
    c.post(path + '/face/forget')                                           # consent taken back: the PIN gives the same page
    assert [x[0] for x in rows(tmp_path, 'SELECT choice FROM athlete_verify_choices ORDER BY at')] == ['face', 'face_withdrawn']
    assert rows(tmp_path, 'SELECT COUNT(*) FROM athlete_faces') == [(0,)]
    assert 'My athlete folder' in c.post(path + '/pin/set', data=PIN).text


def test_a_pin_opens_the_same_page_without_any_face_data(lk, tmp_path):
    c, aid, path = lk
    assert c.post(path + '/pin/set', data={'pin': '123456', 'again': '123456'}).status_code == 422
    r = c.post(path + '/pin/set', data=PIN)
    assert 'My athlete folder' in r.text and 'Opened with your PIN' in r.text and 'face scan is kept' in r.text and 'id="face"' not in r.text
    csv = {'files': [('upload', ('SYNTHETIC.csv', b'stage,power_w,lactate_mmol\n1,100,1\n'))], 'data': {'role': 'baseline', 'date': '2026-11-01'}}
    assert c.post(path + '/P01/lactate', **csv).status_code == 201
    kept = rows(tmp_path, 'SELECT pin FROM athlete_pins')[0][0]
    assert kept.startswith('v1:') and '482915' not in kept and rows(tmp_path, 'SELECT COUNT(*) FROM athlete_faces') == [(0,)]
    st = c.get(f'/api/v3/athletes/{aid}/face-scan').json()
    assert st['way'] == 'pin' and st['set_up'] is False and st['pin_at'] and st['open_sessions'] == 1
    assert 'Type your PIN' in c.post(path + '/pin/logout').text
    assert c.post(path + '/P01/lactate', **csv).status_code == 401
    assert c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True}).status_code == 409     # a stranger with the link
    assert c.post(path + '/pin/set', data=PIN).status_code == 409 and 'Type your PIN' in c.post(path + '/pin/change').text
    assert c.post(path + '/pin/open', data={'pin': '000000'}).status_code == 403
    assert 'My athlete folder' in c.post(path + '/pin/open', data={'pin': '482915'}).text
    assert 'Choose how you open your page' in c.post(path + '/pin/change').text
    assert c.post(path + '/pin/open', data={'pin': '482915'}).status_code == 409


def test_wrong_pins_wait_and_the_coach_can_reset(lk, tmp_path):
    c, aid, path = lk
    c.post(path + '/pin/set', data=PIN)
    c.cookies.clear()
    for _ in range(pin_lock.TRIES_SHORT):
        assert c.post(path + '/pin/open', data={'pin': '000000'}).status_code == 403
    r = c.post(path + '/pin/open', data={'pin': '482915'})
    assert r.status_code == 429 and 'Wait 15 minutes' in r.text             # even the right PIN waits
    db = next(Path(tmp_path).rglob('*.sqlite3'), None) or next(Path(tmp_path).rglob('*.db'))
    with sqlite3.connect(db) as con:                                        # an hour later it opens; 20 wrong ones in a day do not
        hour_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat()
        con.execute('UPDATE athlete_face_tries SET at=?', (hour_ago,))
    assert c.post(path + '/pin/open', data={'pin': '482915'}).status_code == 200
    with sqlite3.connect(db) as con:
        con.executemany("INSERT INTO athlete_face_tries VALUES(?,?,?,0,'pin')", [(f'x{i}', aid, hour_ago) for i in range(15)])
    r = c.post(path + '/pin/open', data={'pin': '482915'})
    assert r.status_code == 429 and 'tomorrow' in r.text
    assert c.delete(f'/api/v3/athletes/{aid}/face-scan').json()['reset'] is True
    assert 'Choose how you open your page' in c.get(path).text and rows(tmp_path, 'SELECT COUNT(*) FROM athlete_pins') == [(0,)]


def test_the_pin_goes_with_the_athlete_and_needs_the_lock_on(lk, tmp_path, monkeypatch):
    c, aid, path = lk
    c.post(path + '/pin/set', data=PIN)
    assert c.delete(f'/api/v3/athletes/{aid}').status_code == 200
    assert rows(tmp_path, 'SELECT (SELECT COUNT(*) FROM athlete_pins) + (SELECT COUNT(*) FROM athlete_verify_choices)') == [(0,)]
    assert c.post(path + '/pin/open', data={'pin': '482915'}).status_code == 410
    monkeypatch.setenv('ATLAS_FACE_LOCK', '0')
    assert c.post(path + '/pin/set', data=PIN).status_code == 404


def test_lock_off_for_named_athletes_only(lk, monkeypatch):
    """ATLAS_LOCK_OFF_FOR opens the named athlete's page with the link alone; everyone else keeps the lock (owner 2026-12-31)."""
    c, aid, path = lk
    assert c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, face(12, 0.01, ANN)], 'consent': True}).status_code == 201
    team = c.post('/api/v3/teams', json={'name': 'Face 2 (SYNTHETIC)'}).json()['id']
    other = c.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Bo'}).json()['id']
    link = c.post(f'/api/v3/connectors/droplinks/{other}', json={'email': None}).json()['link']
    path2 = link[link.index('/drop/'):]
    c.cookies.clear()
    assert 'My athlete folder' not in c.get(path).text                       # a new browser: locked
    for off in ('', aid[:8], '*', ',', other[:-1]):                          # only a whole id counts
        monkeypatch.setenv('ATLAS_LOCK_OFF_FOR', off)
        assert 'My athlete folder' not in c.get(path).text
        assert c.post(path + '/message', data={'body': 'hi'}).status_code == 401
    monkeypatch.setenv('ATLAS_LOCK_OFF_FOR', f'{aid}, 00000000-0000-0000-0000-000000000000')
    page = c.get(path)
    assert page.status_code == 200 and 'My athlete folder' in page.text and 'Log out (scan your face)' not in page.text
    assert c.get(path + '/apps/coros').status_code != 401
    assert 'Choose how you open your page' in c.get(path2).text              # the other athlete is still locked
    assert c.post(path2 + '/message', data={'body': 'hi'}).status_code == 401
    assert c.get(path2 + '/apps/coros').status_code == 401
    assert c.get(f'/api/v3/athletes/{aid}/face-scan').json()['lock_on'] is False
    assert c.get(f'/api/v3/athletes/{other}/face-scan').json()['lock_on'] is True
    monkeypatch.setenv('ATLAS_LOCK_OFF_FOR', '')                             # taken off the list: the kept face scan locks again
    assert 'My athlete folder' not in c.get(path).text
