"""Face scan lock for the athlete's Atlas (owner 2026-12-10). SYNTHETIC descriptors: unit vectors made from seeds,
not real faces. The browser part (face-api) is checked in the browser walkthrough."""
import math
import random
import sqlite3
from pathlib import Path

import pytest

from backend.atlas.connectors import face_lock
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
    assert r.status_code == 200 and 'Set up your face scan' in r.text and 'I agree' in r.text
    assert "camera=(self)" in r.headers['permissions-policy'] and "script-src 'self'" in r.headers['content-security-policy']
    assert 'unsafe-eval\'' not in r.headers['content-security-policy'].replace('wasm-unsafe-eval', '')
    # locked: no files, no messages, no check-in
    up = c.post(path + '/P01/lactate', files=[('upload', ('SYNTHETIC.csv', b'stage,power_w,lactate_mmol\n1,100,1\n'))], data={'role': 'baseline', 'date': '2026-11-01'})
    assert up.status_code == 401 and 'Scan your face first' in up.text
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
    assert 'Set up your face scan' in c.get(path).text
    assert c.get(f'/api/v3/athletes/{aid}/face-scan').json()['set_up'] is False


def test_the_athlete_can_delete_their_face_scan_and_it_goes_with_the_athlete(lk, tmp_path):
    c, aid, path = lk
    c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True})
    assert c.post(path + '/face/forget').status_code == 200
    c.cookies.clear()
    assert 'Set up your face scan' in c.get(path).text
    assert c.post(path + '/face/forget').status_code == 401
    c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True})
    assert c.delete(f'/api/v3/athletes/{aid}').status_code == 200
    db = next(Path(tmp_path).rglob('*.sqlite3'), None) or next(Path(tmp_path).rglob('*.db'))
    with sqlite3.connect(db) as con:
        assert [con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('athlete_faces', 'athlete_face_sessions', 'athlete_face_tries')] == [0, 0, 0]


def test_lock_off_keeps_the_page_open(cli, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_FACE_LOCK', '0')
    team = cli.post('/api/v3/teams', json={'name': 'Open (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Bo'}).json()['id']
    link = cli.post(f'/api/v3/connectors/droplinks/{aid}', json={'email': None}).json()['link']
    r = cli.get(link[link.index('/drop/'):])
    assert 'My athlete folder' in r.text and 'Log out' not in r.text
