"""Whole-account exports (owner 2026-12-08, option 2): Apple Health, Garmin export + .FIT, Fitbit Takeout, WHOOP, Oura.

Every file here is SYNTHETIC and built to the publicly described layout (synthetic_exports.py). None of these readers
has been checked against a real account's export yet.
"""
import datetime as dt
import io
import json
import sqlite3
from pathlib import Path

import pytest

from backend.atlas.connectors import exports
from backend.atlas.connectors import synthetic_exports as se

from test_atlas_api import cli, wait  # noqa: F401

TODAY = dt.date(2026, 11, 25)


def _read(tmp_path, name, data, tz='Europe/Berlin'):
    p = tmp_path / name
    p.write_bytes(data)
    return exports.read(p, name, tz)


def _by(items, kind):
    return sorted([i for i in items if i.kind == kind], key=lambda i: i.date)


# ---------------------------------------------------------------- readers, known answers
def test_apple_health_nights_workouts_weights(tmp_path):
    r = _read(tmp_path, 'SYNTHETIC_export.zip', se.apple_zip(TODAY))
    assert r['source'] == 'apple_health' and r['ai_allowed'] and r['synthetic']
    nights = _by(r['items'], 'sleep')
    assert len(nights) == 21
    n = nights[-1].summary
    assert n['sleep_h'] == pytest.approx((150 + 70 + 95 + 100) / 60, abs=0.01)     # core + deep + REM, the awake 6 min excluded
    assert n['latency_min'] == 12 and n['awakenings'] == 1 and n['time_in_bed_h'] == 8.0
    acts = _by(r['items'], 'activity')
    assert len(acts) == 7 and all(a.summary['sport'] == 'running' and a.summary['distance_m'] == 5000 for a in acts)   # both layouts
    assert any(a.summary['avg_hr'] == 152 for a in acts)                    # iOS 16+ WorkoutStatistics
    assert not any(a.summary['source_sport'] == 'Yoga' for a in acts)       # no P11 sport: not offered
    w = _by(r['items'], 'weight')
    assert len(w) == 6 and all(11 < x.summary['body_fat_pct'] < 15 for x in w)  # fraction 0.13 -> 13 %
    assert len(_by(r['items'], 'hrv')) == 21


def test_apple_health_plain_xml_and_oura_nights_are_no_ai(tmp_path):
    r = _read(tmp_path, 'export.xml', se.apple_xml(TODAY, nights=10, oura_nights=3))
    nights = _by(r['items'], 'sleep')
    assert sum(n.summary['no_ai'] for n in nights) == 3 and not r['ai_allowed']
    assert any('Oura' in x for x in r['notes'])


def test_garmin_export_units_timezone_and_nested_fit(tmp_path):
    r = _read(tmp_path, 'SYNTHETIC_garmin.zip', se.garmin_zip(TODAY))
    assert r['source'] == 'garmin_export'
    nights = _by(r['items'], 'sleep')
    assert len(nights) == 21
    n = nights[0].summary
    assert (n['bed_local'], n['wake_local']) == ('22:50', '07:00')          # 21:50 GMT -> Berlin (+1 h in November)
    assert n['sleep_h'] == 7.5                                              # deep + light + REM seconds
    runs = [a for a in _by(r['items'], 'activity') if a.summary['sport'] == 'running']
    assert len(runs) == 7 and all(a.summary['distance_m'] == 5000 for a in runs)   # 500000 cm
    assert all(1400 < a.summary['time_s'] < 1600 for a in runs)                 # milliseconds
    row = [a for a in _by(r['items'], 'activity') if a.summary['sport'] == 'rowing']
    assert len(row) == 1 and row[0].summary['distance_m'] == 2000 and row[0].summary['time_s'] == 445.3
    assert row[0].summary['start_local'] == '17:00'                         # FIT local_timestamp offset (+1 h)
    w = _by(r['items'], 'weight')
    assert len(w) == 3 and all(71 < x.summary['body_mass_kg'] < 73 for x in w)     # grams


def test_single_fit_file_and_its_crc(tmp_path):
    import fitdecode
    data = se.fit_activity('running', dt.datetime(2026, 11, 20, 7, 0, tzinfo=dt.timezone.utc), 1502.4, 5000, 151)
    with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.RAISE) as fr:
        assert any(isinstance(f, fitdecode.FitDataMessage) and f.name == 'session' for f in fr)
    r = _read(tmp_path, 'SYNTHETIC_run.fit', data)
    (a,) = r['items']
    assert a.summary == {**a.summary, 'sport': 'running', 'distance_m': 5000.0, 'time_s': 1502.4, 'avg_hr': 151, 'start_local': '08:00'}
    with pytest.raises(exports.ExportError):
        _read(tmp_path, 'broken.fit', b'not a fit file at all')


def test_fitbit_takeout(tmp_path):
    r = _read(tmp_path, 'SYNTHETIC_takeout.zip', se.fitbit_zip(TODAY))
    assert r['source'] == 'fitbit_takeout'
    nights = _by(r['items'], 'sleep')
    assert len(nights) == 14 and nights[0].summary['sleep_h'] == pytest.approx(412 / 60, abs=0.01) and nights[0].summary['latency_min'] == 9
    acts = _by(r['items'], 'activity')
    assert len(acts) == 4 and acts[0].summary['distance_m'] == 5000 and acts[0].summary['time_s'] == 1480
    assert not _by(r['items'], 'weight')                                    # unit not stated in the file: not read


def test_whoop_export_skips_naps(tmp_path):
    r = _read(tmp_path, 'SYNTHETIC_whoop.zip', se.whoop_zip(TODAY))
    assert r['source'] == 'whoop'
    nights = _by(r['items'], 'sleep')
    assert len(nights) == 14 and nights[0].summary['sleep_h'] == pytest.approx(431 / 60, abs=0.01)
    acts = _by(r['items'], 'activity')
    assert len(acts) == 5 and acts[0].summary['sport'] == 'cycling' and acts[0].summary['distance_m'] == 20000
    hrv = _by(r['items'], 'hrv')
    assert len(hrv) == 14 and hrv[0].summary['hrv_metric'] == 'RMSSD'


def test_oura_export_is_no_ai_and_skips_naps(tmp_path):
    r = _read(tmp_path, 'SYNTHETIC_oura.zip', se.oura_zip(TODAY))
    nights = _by(r['items'], 'sleep')
    assert len(nights) == 14 and all(n.summary['no_ai'] for n in nights)
    assert nights[0].summary['sleep_h'] == pytest.approx((7 * 3600 + 600) / 3600, abs=0.01) and nights[0].summary['latency_min'] == 12
    assert not r['ai_allowed'] and exports.OURA_NOTE in r['notes']


def test_old_oura_one_file_csv(tmp_path):
    text = 'date,Bedtime Start,Bedtime End,Total Sleep Duration,Sleep Latency\n2026-11-02,2026-11-01T23:30:00+01:00,2026-11-02T07:15:00+01:00,25200,600\n'
    r = _read(tmp_path, 'SYNTHETIC_oura_trends.csv', text.encode())
    (n,) = r['items']
    assert n.summary['sleep_h'] == 7.0 and n.summary['bed_local'] == '23:30' and n.summary['no_ai']


def test_unknown_files_are_refused(tmp_path):
    with pytest.raises(exports.ExportError, match='Not a recognised export'):
        _read(tmp_path, 'notes.csv', b'a,b\n1,2\n')
    buf = io.BytesIO()
    import zipfile
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('readme.txt', 'hello')
    with pytest.raises(exports.ExportError):
        _read(tmp_path, 'x.zip', buf.getvalue())


# ---------------------------------------------------------------- API: drop the export, list, file, compare
@pytest.fixture()
def acli(cli, monkeypatch):     # noqa: F811
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', 'a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=')
    return cli


def _athlete(c):
    team = c.post('/api/v3/teams', json={'name': 'Exports (SYNTHETIC)'}).json()['id']
    return c.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Export athlete'}).json()['id']


def _upload(c, aid, name, data):
    r = c.post(f'/api/v3/connectors/athletes/{aid}/exports', files={'upload': (name, data)}, data={'tz': 'Europe/Berlin'})
    assert r.status_code == 201, r.text
    return r.json()


def test_api_apple_export_to_p05_comparison_and_file_not_kept(acli, tmp_path):
    aid = _athlete(acli)
    up = _upload(acli, aid, 'SYNTHETIC_export.zip', se.apple_zip())
    assert up['counts'] == {'sleep': 21, 'activity': 7, 'weight': 6, 'hrv': 21} and up['synthetic']
    import os
    data_dir = Path(os.environ['NEUROBUDDY_DATA_DIR'])
    assert not list(data_dir.rglob('*.upload'))                             # the file itself is not kept
    eid = up['export_id']
    items = acli.get(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/items?kind=sleep').json()['items']
    assert items[0]['title'].startswith('SYNTHETIC')
    r = acli.post(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/import',
                  json={'kind': 'sleep', 'role': 'baseline', 'item_ids': [i['id'] for i in items[1:4]], 'setting': 'home'})
    assert r.status_code == 201 and len(r.json()['created']) == 3
    t = acli.post(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/import',
                  json={'kind': 'sleep', 'role': 'testing', 'item_ids': [items[0]['id']]}).json()['created'][0]
    again = acli.get(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/items?kind=sleep').json()['items']
    assert sum(bool(i['imported']) for i in again) == 4
    job = acli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': aid, 'pipeline_id': 'P05', 'module_id': 'sleep',
                                          'test_shelf_id': t['shelf_id'], 'params': {}}).json()
    assert wait(acli, f'/api/v3/jobs/{job["id"]}', timeout=120)['status'] == 'completed'
    hrv = acli.get(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/items?kind=hrv').json()
    assert hrv['items'] and not hrv['filable'] and 'recording' in hrv['why_not']
    assert acli.post(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/import',
                     json={'kind': 'activity', 'role': 'baseline', 'item_ids': ['x']}).status_code == 422   # needs the event


def test_api_oura_sessions_stay_out_of_the_ai_analysis(acli):
    aid = _athlete(acli)
    eid = _upload(acli, aid, 'SYNTHETIC_oura.zip', se.oura_zip())['export_id']
    items = acli.get(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/items?kind=sleep').json()['items']
    made = acli.post(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/import',
                     json={'kind': 'sleep', 'role': 'baseline', 'item_ids': [i['id'] for i in items[1:3]]}).json()['created']
    t = acli.post(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/import',
                  json={'kind': 'sleep', 'role': 'testing', 'item_ids': [items[0]['id']]}).json()['created'][0]
    assert all(m['label'].endswith('no AI') for m in made + [t])
    import os
    db = next(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('coach.sqlite3'))
    with sqlite3.connect(db) as con:
        prov = json.loads(con.execute('SELECT provenance FROM atlas_shelves WHERE id=?', (t['shelf_id'],)).fetchone()[0])
    assert prov['ai_allowed'] is False and prov['via'] == 'export' and 'Oura' in prov['ai_note']
    job = acli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': aid, 'pipeline_id': 'P05', 'module_id': 'sleep',
                                          'test_shelf_id': t['shelf_id'], 'params': {}}).json()
    rid = wait(acli, f'/api/v3/jobs/{job["id"]}', timeout=120)['report_ids'][0]
    r = acli.post('/api/v3/ai/preview', json={'items': [{'kind': 'athlete', 'id': aid}]})
    body = r.json()
    excluded = body['detail']['excluded'] if r.status_code == 422 else body['excluded']
    assert any(e['report_id'] == rid and 'AI use' in e['reason'] for e in excluded)


def test_api_refuses_unknown_files_and_expired_exports(acli):
    aid = _athlete(acli)
    r = acli.post(f'/api/v3/connectors/athletes/{aid}/exports', files={'upload': ('x.csv', b'a,b\n1,2')})
    assert r.status_code == 422 and 'Not a recognised export' in r.json()['detail']
    eid = _upload(acli, aid, 'SYNTHETIC_whoop.zip', se.whoop_zip())['export_id']
    import os
    db = next(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('coach.sqlite3'))
    with sqlite3.connect(db) as con:
        con.execute("UPDATE connector_exports SET expires_at='2000-01-01'")
    assert acli.get(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/items?kind=sleep').status_code == 404


# ---------------------------------------------------------------- athlete drop link (owner 2026-12-08)
def _drop(c, aid, **body):
    r = c.post(f'/api/v3/connectors/droplinks/{aid}', json={'tz': 'Europe/Berlin', **body})
    assert r.status_code == 201, r.text
    link = r.json()['link']
    return link[link.index('/drop/'):]


def test_drop_link_page_upload_lands_in_incoming_and_files(acli):
    aid = _athlete(acli)
    assert acli.get(f'/api/v3/connectors/droplinks/{aid}').json()['link'] is None
    path = _drop(acli, aid)
    page = acli.get(path)
    assert page.status_code == 200 and 'SYNTHETIC' in page.text and 'type="file"' in page.text
    csp = page.headers['content-security-policy']
    assert "script-src" not in csp and "default-src 'none'" in csp and "form-action 'self'" in csp
    assert '<script' not in page.text
    man = acli.get(path + '/manifest.webmanifest').json()
    assert man['share_target']['action'] == path and man['share_target']['params']['files'][0]['name'] == 'upload'
    r = acli.post(path, files=[('upload', ('SYNTHETIC_export.zip', se.apple_zip())),
                               ('upload', ('SYNTHETIC_oura.zip', se.oura_zip())),
                               ('upload', ('notes.txt', b'hello'))])
    assert r.status_code == 201 and r.text.count('<b>Received</b>') == 2 and 'Not received' in r.text
    assert '21 nights of sleep' in r.text                                             # what was received, not the data itself
    inc = acli.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming']
    assert {i['source'] for i in inc} == {'apple_health', 'oura'}
    apple = next(i for i in inc if i['source'] == 'apple_health')
    assert apple['counts']['sleep'] == 21 and apple['fits']['sleep'] == 'P05 Sleep' and apple['filed'] == 0
    assert apple['expires_at'][:10] > apple['received_at'][:10]
    oura = next(i for i in inc if i['source'] == 'oura')
    assert oura['ai_allowed'] is False
    eid = apple['export_id']                                                 # filed the same way as a coach's file
    items = acli.get(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/items?kind=sleep').json()['items']
    acli.post(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/import',
              json={'kind': 'sleep', 'role': 'baseline', 'item_ids': [i['id'] for i in items[1:3]]})
    assert acli.post(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/import',     # 1 testing per round
                     json={'kind': 'sleep', 'role': 'testing', 'item_ids': [items[0]['id'], items[3]['id']]}).status_code == 422
    inc = acli.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming']
    assert next(i for i in inc if i['export_id'] == eid)['filed'] == 2


def test_drop_link_new_link_revokes_old_and_coach_can_switch_off(acli):
    aid = _athlete(acli)
    old = _drop(acli, aid)
    new = _drop(acli, aid)
    assert old != new
    assert acli.get(old).status_code == 410
    assert acli.post(old, files={'upload': ('SYNTHETIC_whoop.zip', se.whoop_zip())}).status_code == 410
    assert acli.get(new).status_code == 200
    assert acli.delete(f'/api/v3/connectors/droplinks/{aid}').json()['revoked'] == 1
    assert acli.get(new).status_code == 410
    assert acli.get('/drop/not-a-token').status_code == 410
    assert acli.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming'] == []


def test_drop_link_limits(acli, monkeypatch):
    aid = _athlete(acli)
    path = _drop(acli, aid)
    many = [('upload', (f'SYNTHETIC_{n}.fit', se.fit_activity('running', dt.datetime(2026, 11, 1 + n, 7, tzinfo=dt.timezone.utc), 1800, 5000, 150)))
            for n in range(6)]
    r = acli.post(path, files=many)                                          # 6 > 5 files per send
    assert r.status_code == 400 and 'Up to 5 files' in r.text
    r = acli.post(path, files={'upload': ('SYNTHETIC_run.exe', b'MZ')})
    assert r.status_code == 422 and 'Only .zip' in r.text
    r = acli.post(path, content=b'x' * 10, headers={'content-type': 'multipart/form-data; boundary=x', 'content-length': str(3 * 1024 ** 3)})
    assert r.status_code == 413
    import os
    db = next(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('coach.sqlite3'))
    with sqlite3.connect(db) as con:
        h = con.execute('SELECT token_hash FROM connector_drop_links WHERE revoked_at IS NULL').fetchone()[0]
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        con.executemany('INSERT INTO connector_drop_log VALUES(?,?,?,?,?,?)', [(f'x{i}', h, now, 'f', 1, '') for i in range(200)])
        assert con.execute('SELECT token FROM connector_drop_links').fetchone()[0].startswith('v1:')   # token sealed at rest
    r = acli.post(path, files={'upload': ('SYNTHETIC_run.fit', many[0][1][1])})
    assert r.status_code == 422 and '200 files a day' in r.text


# ---------------------------------------------------------------- the athlete's folder with pipeline shelves (owner 2026-12-08)
def test_athlete_folder_shelves_and_per_part_upload(acli):
    import hashlib
    aid = _athlete(acli)
    path = _drop(acli, aid)
    page = acli.get(path).text
    assert 'SYNTHETIC Export athlete' in page and '>Athlete<' in page
    for pid in ('P01', 'P02', 'P03', 'P04', 'P05', 'P06', 'P07', 'P08', 'P09', 'P11'):
        assert f'<span class="pid">{pid}</span>' in page
    assert 'P10' not in page                                                 # AI analysis is not a shelf
    assert f'action="{path}/P01/biomarkers"' in page and f'action="{path}/P05/wellness"' not in page   # typed: no +
    assert 'Garmin Connect' in page and 'Where to get it' in page
    pdf = b'%PDF-1.4 SYNTHETIC lab report'
    r = acli.post(path + '/P01/biomarkers', files={'upload': ('SYNTHETIC_labs.pdf', pdf)})
    assert r.status_code == 201 and 'Received' in r.text
    r = acli.post(path + '/P01/biomarkers', files={'upload': ('SYNTHETIC_run.fit', b'x')})
    assert r.status_code == 422 and 'takes .pdf' in r.text
    assert acli.post(path + '/P05/wellness', files={'upload': ('a.json', b'{}')}).status_code == 404
    assert acli.post(path + '/P05/sleep', files={'upload': ('SYNTHETIC_export.zip', se.apple_zip())}).status_code == 201
    assert '1 sent' in acli.get(path).text
    inb = acli.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P01&module_id=biomarkers').json()
    assert len(inb['files']) == 1 and inb['exports'] == [] and inb['waiting'] == {'P01/biomarkers': 1}
    f = inb['files'][0]
    got = acli.get(f'/api/v3/connectors/athletes/{aid}/inbox/{f["id"]}/file')
    assert got.content == pdf and f['sha256'] == hashlib.sha256(pdf).hexdigest()
    sl = acli.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P05&module_id=sleep').json()
    assert sl['files'] == [] and sl['exports'][0]['fits_here'] == 21
    assert acli.post(f'/api/v3/connectors/athletes/{aid}/inbox/{f["id"]}/imported', json={'role': 'baseline'}).status_code == 200
    assert acli.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['waiting'] == {}
    assert acli.delete(f'/api/v3/connectors/athletes/{aid}/inbox/{f["id"]}').json()['deleted']
    assert acli.get(f'/api/v3/connectors/athletes/{aid}/inbox/{f["id"]}/file').status_code == 404
    other = _athlete(acli)                                                   # one athlete's link never reaches another's folder
    assert acli.get(f'/api/v3/connectors/athletes/{other}/inbox').json()['files'] == []


def test_athlete_trials_baseline_and_testing_with_dates(acli):
    aid = _athlete(acli)
    path = _drop(acli, aid)
    page = acli.get(path).text
    assert 'name="role" value="baseline"' in page and 'name="role" value="testing"' in page and 'type="date"' in page
    send = lambda role, date, files: acli.post(path + '/P02/eeg', data={'role': role, 'date': date}, files=files)
    assert send('baseline', '2026-11-01', [('upload', ('SYNTHETIC_b1.set', b'a')), ('upload', ('SYNTHETIC_b1.fdt', b'b'))]).status_code == 201
    assert send('baseline', '2026-11-08', [('upload', ('SYNTHETIC_b2.edf', b'c'))]).status_code == 201
    assert send('testing', '2026-11-22', [('upload', ('SYNTHETIC_t1.edf', b'd'))]).status_code == 201
    assert send('testing', '2999-01-01', [('upload', ('x.edf', b'd'))]).status_code == 422          # no future dates
    assert send('maybe', '2026-11-22', [('upload', ('x.edf', b'd'))]).status_code == 422
    page = acli.get(path).text
    assert 'Baseline 2 · 2026-11-08' in page and 'Test 1 · 2026-11-22' in page and 'Uploaded, not imported yet' in page and 'SYNTHETIC_b1.set, SYNTHETIC_b1.fdt' in page
    inb = acli.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P02&module_id=eeg').json()
    tr = inb['trials']
    assert [(t['role'], t['number'], t['date'], len(t['files'])) for t in tr] == [
        ('baseline', 1, '2026-11-01', 2), ('baseline', 2, '2026-11-08', 1), ('testing', 1, '2026-11-22', 1)]
    assert inb['waiting'] == {'P02/eeg': 3}
    acli.post(f'/api/v3/connectors/athletes/{aid}/inbox/{tr[0]["files"][1]["id"]}/imported', json={'role': 'baseline'})
    tr = acli.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P02&module_id=eeg').json()['trials']
    assert tr[0]['imported_at'] and all(f['imported_at'] for f in tr[0]['files']) and not tr[1]['imported_at']



def test_new_files_over_the_season_only_lists_what_was_not_imported(acli):
    """Owner 2026-12-08: the athlete keeps sending trials through the year; the coach is offered only the new ones."""
    aid = _athlete(acli)
    path = _drop(acli, aid)
    send = lambda role, date, name: acli.post(path + '/P02/eeg', data={'role': role, 'date': date},
                                              files=[('upload', (name, b'x'))]).status_code
    for role, date, name in [('baseline', '2026-01-10', 'SYNTHETIC_b1.edf'), ('baseline', '2026-01-17', 'SYNTHETIC_b2.edf'),
                             ('testing', '2026-02-01', 'SYNTHETIC_t1.edf')]:
        send(role, date, name)
    new = acli.get(f'/api/v3/connectors/athletes/{aid}/new').json()
    assert new['total'] == 3 and new['last_import_at'] is None
    assert [(p['pipeline_id'], p['baseline'], p['testing']) for p in new['parts']] == [('P02', ['2026-01-10', '2026-01-17'], ['2026-02-01'])]
    assert acli.get('/api/v3/connectors/new').json()['athletes'] == {aid: 3}
    assert acli.get('/api/v3/connectors/new').json()['pipelines'] == {aid: {'P02': 3}}   # shown per pipeline on the Input side
    trials = acli.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P02&module_id=eeg').json()['trials']
    for t in trials:
        r = acli.post(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/imported', json={'role': t['role']}).json()
        assert r == {'imported': True, 'already': False}
    # importing again is refused as a no-op, so a trial is never filed twice
    again = acli.post(f'/api/v3/connectors/athletes/{aid}/inbox/{trials[0]["files"][0]["id"]}/imported', json={'role': 'testing'}).json()
    assert again['already'] is True and again['role'] == 'baseline'
    new = acli.get(f'/api/v3/connectors/athletes/{aid}/new').json()
    assert new['total'] == 0 and new['parts'] == [] and new['last_import_at']
    assert acli.get('/api/v3/connectors/new').json()['athletes'] == {}
    assert acli.get('/api/v3/connectors/new').json()['pipelines'] == {}
    # months later: one more baseline and the next test; only those two are new
    send('baseline', '2026-05-02', 'SYNTHETIC_b3.edf')
    send('testing', '2026-05-20', 'SYNTHETIC_t2.edf')
    new = acli.get(f'/api/v3/connectors/athletes/{aid}/new').json()
    assert new['total'] == 2 and new['parts'][0]['baseline'] == ['2026-05-02'] and new['parts'][0]['testing'] == ['2026-05-20']
    rows = acli.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id=P02&module_id=eeg').json()['files']
    wait = {f['filename']: f for f in rows}
    # a waiting file is kept up to a year; an imported one 30 days after the import
    import datetime as dt
    left = lambda f: (dt.datetime.fromisoformat(f['expires_at']) - dt.datetime.fromisoformat(f['received_at'])).days
    assert left(wait['SYNTHETIC_b3.edf']) >= 365 and left(wait['SYNTHETIC_b1.edf']) <= 30


def test_coach_instructions_saved_sent_and_shown_in_the_folder(acli):
    aid = _athlete(acli)
    body = {'items': [{'pipeline_id': 'P01', 'module_id': 'lactate', 'baselines': 3, 'conditions': 'Same ergometer and step protocol'},
                      {'pipeline_id': 'P05', 'module_id': 'sleep', 'baselines': 7, 'conditions': ''}], 'note': 'Thanks!', 'tz': 'Europe/Berlin'}
    assert acli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={**body, 'items': [{**body['items'][0], 'baselines': 1}]}).status_code == 422
    assert acli.post(f'/api/v3/connectors/athletes/{aid}/instructions',
                     json={**body, 'items': [{'pipeline_id': 'P05', 'module_id': 'ai_analysis', 'baselines': 2}]}).status_code == 422   # not a part (typed parts are on the athlete's form since 2026-12-11)
    r = acli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    assert '/drop/' in out['link'] and 'P01 Lactate: 3 baseline trials + 1 testing trial. Conditions: Same ergometer' in out['text']
    assert out['delivery']['sent'] is False                                   # no SMTP in tests: the coach copies it
    page = acli.get(out['link'][out['link'].index('/drop/'):]).text
    assert 'What your coach asks you to send' in page and 'asked by your coach' in page and 'Sent so far: 0 baseline, 0 testing' in page
    assert acli.get(f'/api/v3/connectors/athletes/{aid}/instructions').json()['instructions']['items'][1]['baselines'] == 7
    again = acli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json=body).json()
    assert again['link'] == out['link']                                       # the same folder link, not a new one


def test_instructions_carry_each_athletes_own_folder_link_and_id(acli):
    """Owner 2026-12-08: the instructions include the athlete's own folder link and an ID the connector reads it by;
    every athlete gets their own."""
    a1, a2 = _athlete(acli), _athlete(acli)
    body = {'items': [{'pipeline_id': 'P05', 'module_id': 'sleep', 'baselines': 2}], 'note': ''}
    o1 = acli.post(f'/api/v3/connectors/athletes/{a1}/instructions', json=body).json()
    o2 = acli.post(f'/api/v3/connectors/athletes/{a2}/instructions', json=body).json()
    assert o1['folder_id'] == a1 and o2['folder_id'] == a2 and o1['link'] != o2['link']
    assert f'Your folder: {o1["link"]}' in o1['text'] and f'Your folder ID: {a1}' in o1['text']
    assert o1['connector'] == f'/api/v3/connectors/athletes/{a1}/inbox' and acli.get(o1['connector']).status_code == 200
    assert acli.get(f'/api/v3/connectors/droplinks/{a1}').json()['folder_id'] == a1
    assert acli.post(f'/api/v3/connectors/droplinks/{a2}', json={}).json()['folder_id'] == a2
    page = acli.get(o1['link'][o1['link'].index('/drop/'):]).text
    assert f'Folder ID: <code>{a1}</code>' in page and a2 not in page


def test_athlete_weigh_ins_fill_p07_days_and_are_recorded_once(acli):
    """Walkthrough 2026-12-08: the athlete's scale / watch export is asked for on the P07 shelf, so the chat must offer
    its weigh-ins; a weigh-in used for a saved P07 day is recorded and not offered again."""
    aid = _athlete(acli)
    path = _drop(acli, aid)
    assert acli.post(path + '/P07/intake', files=[('upload', ('SYNTHETIC_garmin_export.zip', se.garmin_zip()))]).status_code == 201
    new = acli.get(f'/api/v3/connectors/athletes/{aid}/new').json()
    p07 = next(p for p in new['parts'] if p['pipeline_id'] == 'P07')
    assert p07['exports'][0]['kind'] == 'weight' and p07['exports'][0]['n'] == 3
    eid = acli.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming'][0]['export_id']
    w = acli.get(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/items?kind=weight&days=3650').json()['items']
    assert len(w) == 3 and w[0]['summary']['body_mass_kg'] and not w[0]['imported']
    shelf = acli.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P07', 'module_id': 'intake', 'role': 'baseline',
                                               'protocol': 'day', 'label': 'SYNTHETIC day', 'measurement_date': w[2]['date']}).json()
    used = lambda **b: acli.post(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/used', json={'item_id': w[2]['id'], 'shelf_id': shelf['id'], 'role': 'baseline', **b})
    assert used().status_code == 201 and used().status_code == 201                    # twice: recorded once
    w2 = acli.get(f'/api/v3/connectors/athletes/{aid}/exports/{eid}/items?kind=weight&days=3650').json()['items']
    assert [bool(i['imported']) for i in w2] == [False, False, True]
    inc = acli.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming'][0]
    assert inc['unfiled']['weight'] == 2 and inc['filed'] == 1
    other = acli.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P05', 'module_id': 'sleep', 'role': 'baseline', 'protocol': 'night_home'}).json()
    assert used(shelf_id=other['id']).status_code == 422                             # only a P07 day
    assert used(item_id='nope').status_code == 404


def test_same_export_sent_twice_waits_once(acli):
    """Walkthrough 2026-12-08: the athlete sent one Garmin export on the P07 and on the P11 shelf; its nights were
    listed twice as 'not imported yet'."""
    aid = _athlete(acli)
    path = _drop(acli, aid)
    z = se.garmin_zip()
    for shelf in ('/P07/intake', '/P11/event'):
        assert acli.post(path + shelf, files=[('upload', ('SYNTHETIC_garmin_export.zip', z))]).status_code == 201
    inc = acli.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming']
    assert len(inc) == 2 and sum(bool(e['unfiled']) for e in inc) == 1
    new = acli.get(f'/api/v3/connectors/athletes/{aid}/new').json()
    sleep = next(p for p in new['parts'] if p['module_id'] == 'sleep')
    assert len(sleep['exports']) == 1 and new['total'] == 1


def test_instructions_arrive_as_a_message_on_the_athletes_page_and_the_athlete_can_reply(acli):
    """Owner 2026-12-09: no email; the athlete receives the instructions on their own page and the two can message."""
    aid = _athlete(acli)
    out = acli.post(f'/api/v3/connectors/athletes/{aid}/instructions',
                    json={'items': [{'pipeline_id': 'P01', 'module_id': 'lactate', 'baselines': 3}], 'note': ''}).json()
    path = out['link'][out['link'].index('/drop/'):]
    m = acli.get(f'/api/v3/connectors/athletes/{aid}/messages').json()
    assert len(m['messages']) == 1 and m['messages'][0]['sender'] == 'coach' and 'P01 Lactate: 3 baseline trials' in m['messages'][0]['body']
    assert '/drop/' not in m['messages'][0]['body']                           # no link to the page the athlete is on
    page = acli.get(path).text
    assert 'id="messages"' in page and 'P01 Lactate: 3 baseline trials' in page and f'action="{path}/message"' in page
    r = acli.post(path + '/message', data={'body': 'Got it, <b>thanks</b>'}, follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'].endswith('#messages')
    m = acli.get(f'/api/v3/connectors/athletes/{aid}/messages?mark_read=true').json()
    assert m['unread'] == 1 and m['messages'][-1]['sender'] == 'athlete'
    assert acli.get(f'/api/v3/connectors/athletes/{aid}/messages').json()['unread'] == 0
    assert '&lt;b&gt;thanks&lt;/b&gt;' in acli.get(path).text                 # escaped on the page
    assert acli.post(f'/api/v3/connectors/athletes/{aid}/messages', json={'body': 'Send the test by Friday'}).status_code == 201
    assert 'Send the test by Friday' in acli.get(path).text
    assert acli.post('/drop/nope/message', data={'body': 'x'}).status_code == 410


def test_wellness_check_in_is_linked_on_the_athletes_page_and_files_in_p06(acli):
    """Owner 2026-12-09: the P06 wellness survey is in the athlete's Atlas page, no email; answers land in P06."""
    from backend.atlas import checkin
    aid = _athlete(acli)
    out = acli.post(f'/api/v3/connectors/athletes/{aid}/instructions',
                    json={'items': [{'pipeline_id': 'P06', 'module_id': 'checkin', 'baselines': 2}], 'note': ''}).json()
    path = out['link'][out['link'].index('/drop/'):]
    assert '2 baseline check-ins on different days, then 1 testing check-in' in out['text']
    page = acli.get(path).text
    assert f'href="{path}/checkin"' in page and 'baseline check-in 1 of 2' in page
    r = acli.get(path + '/checkin', follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'].startswith('/checkin/')
    again = acli.get(path + '/checkin', follow_redirects=False).headers['location']
    assert again == r.headers['location']                                     # the same open check-in, not a new one
    form = acli.get(r.headers['location'])
    assert form.status_code == 200 and 'check-in' in form.text.lower()
    answers = {**{k: '1' for k in checkin.ALL_SCALED}, 'open_workload': 'Busy but fine (SYNTHETIC).', 'open_coach': ''}
    assert acli.post(r.headers['location'], data=answers).status_code == 200
    req = acli.get(f'/api/v3/checkins?athlete_id={aid}').json()['checkins'][0]
    assert req['status'] == 'answered' and req['role'] == 'baseline' and req['email'] == '' and req['shelf_id']
    shelves = acli.get(f'/api/v3/shelves?athlete_id={aid}&module_id=checkin').json()['shelves']
    assert len(shelves) == 1 and shelves[0]['pipeline_id'] == 'P06' and shelves[0]['role'] == 'baseline'
    page = acli.get(path).text
    assert "You filled in today's check-in" in page and f'href="{path}/checkin"' not in page
    assert acli.get(path + '/checkin', follow_redirects=False).headers['location'].startswith(path)   # one a day
    # after the instructed baselines, the next one is the test
    acli.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P06', 'module_id': 'checkin', 'role': 'baseline', 'protocol': 'atlas_checkin_v1'})
    assert acli.get('/drop/nope/checkin').status_code == 410


def test_wellness_check_in_turns_into_the_test_after_the_instructed_baselines(acli):
    aid = _athlete(acli)
    out = acli.post(f'/api/v3/connectors/athletes/{aid}/instructions',
                    json={'items': [{'pipeline_id': 'P06', 'module_id': 'checkin', 'baselines': 2}], 'note': ''}).json()
    path = out['link'][out['link'].index('/drop/'):]
    for _ in range(2):
        acli.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P06', 'module_id': 'checkin', 'role': 'baseline', 'protocol': 'atlas_checkin_v1'})
    assert 'Next: the testing check-in' in acli.get(path).text
    acli.get(path + '/checkin', follow_redirects=False)
    assert acli.get(f'/api/v3/checkins?athlete_id={aid}').json()['checkins'][0]['role'] == 'testing'


def test_coach_sees_the_athletes_atlas_read_only_in_the_connector(acli):
    """Owner 2026-12-09: the connector shows the athlete's Atlas as the athlete sees it; the coach cannot send from it."""
    aid = _athlete(acli)
    out = acli.post(f'/api/v3/connectors/athletes/{aid}/instructions',
                    json={'items': [{'pipeline_id': 'P01', 'module_id': 'lactate', 'baselines': 2}], 'note': ''}).json()
    token = out['link'].split('/drop/')[1]
    r = acli.get(f'/api/v3/connectors/athletes/{aid}/atlas-view')
    assert r.status_code == 200 and "Coach view of the athlete's Atlas" in r.text and 'P01 Lactate: 2 baseline trials' in r.text
    assert '<form' not in r.text and token not in r.text                      # nothing to send, no private link
    assert "frame-ancestors 'self'" in r.headers['content-security-policy'] and "form-action 'none'" in r.headers['content-security-policy']
    assert acli.get('/api/v3/connectors/athletes/nope/atlas-view').status_code == 404


def test_athletes_and_teams_with_an_atlas_can_be_deleted(acli):
    """Owner 2026-12-09: teams, athletes, reports and AI reports must all be deletable. An athlete with instructions,
    messages and files in their Atlas used to block the team delete (foreign keys)."""
    team = acli.post('/api/v3/teams', json={'name': 'Delete me (SYNTHETIC)'}).json()['id']
    a1 = acli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC One'}).json()['id']
    a2 = acli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Two'}).json()['id']
    paths = {}
    for a in (a1, a2):
        out = acli.post(f'/api/v3/connectors/athletes/{a}/instructions',
                        json={'items': [{'pipeline_id': 'P01', 'module_id': 'lactate', 'baselines': 2}], 'note': ''}).json()
        paths[a] = out['link'][out['link'].index('/drop/'):]
        acli.post(paths[a] + '/message', data={'body': 'hi'})
        r = acli.post(paths[a] + '/P01/lactate', files=[('upload', ('SYNTHETIC_lactate.csv', b'stage,power_w,lactate_mmol\n1,100,1.0\n'))],
                      data={'role': 'baseline', 'date': '2026-11-01'})
        assert r.status_code == 201, r.text
    r = acli.delete(f'/api/v3/athletes/{a1}')
    assert r.status_code == 200 and r.json()['athletes'] == 1 and r.json()['athlete_files'] == 1
    assert acli.get(paths[a1]).status_code == 410                              # their Atlas link stops working
    assert acli.get(f'/api/v3/connectors/athletes/{a1}/messages').status_code == 404
    assert acli.get(paths[a2]).status_code == 200                              # the other athlete is untouched
    r = acli.delete(f'/api/v3/teams/{team}')
    assert r.status_code == 200, r.text
    assert r.json()['athletes'] == 1 and acli.get(paths[a2]).status_code == 410
    assert acli.delete(f'/api/v3/athletes/{a1}').status_code == 404


def test_team_connector_shows_every_athlete_pipeline_by_pipeline(acli):
    """Owner 2026-12-09: the team conversation's Connector shows Team > each athlete > data for each pipeline."""
    team = acli.post('/api/v3/teams', json={'name': 'Team view (SYNTHETIC)'}).json()['id']
    a1 = acli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Ann'}).json()['id']
    acli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Bo'})
    out = acli.post(f'/api/v3/connectors/athletes/{a1}/instructions',
                    json={'items': [{'pipeline_id': 'P01', 'module_id': 'lactate', 'baselines': 2}], 'note': ''}).json()
    path = out['link'][out['link'].index('/drop/'):]
    r = acli.post(path + '/P01/lactate', files=[('upload', ('SYNTHETIC_lactate.csv', b'stage,power_w,lactate_mmol\n1,100,1.0\n'))],
                  data={'role': 'baseline', 'date': '2026-11-01'})
    assert r.status_code == 201, r.text
    r = acli.get(f'/api/v3/connectors/teams/{team}/atlas-view')
    assert r.status_code == 200 and 'Team view (SYNTHETIC)' in r.text
    t = r.text
    assert t.index('SYNTHETIC Ann') < t.index('SYNTHETIC_lactate.csv') < t.index('SYNTHETIC Bo')   # each athlete's own data
    assert '1 new' in t and 'Nothing sent yet' in t and 'P01' in t
    assert '<form' not in t and path.split('/drop/')[1] not in t                # read only, no private link
    assert "frame-ancestors 'self'" in r.headers['content-security-policy']
    assert acli.get('/api/v3/connectors/teams/nope/atlas-view').status_code == 404


def test_athletes_join_a_team_with_its_id_and_get_the_team_instructions(acli):
    """Owner 2026-12-09: the coach gives the team ID; athletes join by themselves; the team's answer (how many
    baselines) reaches everyone, also athletes who join later."""
    team = acli.post('/api/v3/teams', json={'name': 'Join (SYNTHETIC)'}).json()['id']
    j = acli.get(f'/api/v3/teams/{team}/join-code').json()
    assert j['active'] and len(j['code']) == 9 and j['code'][4] == '-'
    assert acli.get(f'/api/v3/teams/{team}/join-code').json()['code'] == j['code']           # stable until replaced
    early = acli.post('/api/v3/join', json={'code': j['code'].lower().replace('-', ' '), 'name': 'SYNTHETIC Early'})
    assert early.status_code == 201 and early.json()['team'] == 'Join (SYNTHETIC)' and not early.json()['instructions']
    eid = early.json()['athlete_id']
    assert acli.get(early.json()['link'][early.json()['link'].index('/drop/'):]).status_code == 200
    assert acli.get(f'/api/v3/connectors/athletes/{eid}/instructions').json()['instructions'] is None
    # the coach answers the team question: every athlete gets the instructions, as a message in their Atlas
    r = acli.post(f'/api/v3/teams/{team}/plan', json={'baselines': 3}).json()
    assert [s['name'] for s in r['sent']] == ['SYNTHETIC Early'] and r['parts'] > 5
    plan = acli.get(f'/api/v3/connectors/athletes/{eid}/instructions').json()['instructions']
    assert plan and all(i['baselines'] == 3 for i in plan['items'])
    late = acli.post('/api/v3/join', json={'code': j['code'], 'name': 'SYNTHETIC Early'}).json()   # same name: a new athlete
    assert late['athlete_id'] != eid and late['instructions'] is True
    msgs = acli.get(f'/api/v3/connectors/athletes/{late["athlete_id"]}/messages').json()['messages']
    assert msgs and msgs[0]['sender'] == 'coach' and 'baseline' in msgs[0]['body']
    names = [a['name'] for t in acli.get('/api/v3/directory?pipeline_id=P01').json()['teams'] if t['id'] == team for a in t['athletes']]
    assert names == ['SYNTHETIC Early', 'SYNTHETIC Early']
    assert acli.get(f'/api/v3/teams/{team}/join-code').json()['joined'] == 2
    # a new ID replaces the old one; switched off, nobody can join
    new = acli.post(f'/api/v3/teams/{team}/join-code').json()['code']
    assert new != j['code'] and acli.post('/api/v3/join', json={'code': j['code'], 'name': 'X'}).status_code == 404
    acli.delete(f'/api/v3/teams/{team}/join-code')
    assert acli.post('/api/v3/join', json={'code': new, 'name': 'X'}).status_code == 404
    assert acli.get(f'/api/v3/teams/{team}/join-code').json()['active'] is False          # stays off
    assert acli.post('/api/v3/join', json={'code': 'ab', 'name': 'X'}).status_code == 422
    assert acli.delete(f'/api/v3/teams/{team}').status_code == 200                           # deletable with its ID and plan


def test_team_email_contacts_and_log(acli):
    """Owner 2026-12-09: a CRM-like team email. Addresses per athlete (coach or the athlete when joining), a record of
    who was emailed; the email itself goes from the coach's own mailbox."""
    team = acli.post('/api/v3/teams', json={'name': 'Email (SYNTHETIC)'}).json()['id']
    code = acli.get(f'/api/v3/teams/{team}/join-code').json()['code']
    j = acli.post('/api/v3/join', json={'code': code, 'name': 'SYNTHETIC Mail One', 'email': 'one@example.com'}).json()
    two = acli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Mail Two'}).json()['id']
    c = acli.get(f'/api/v3/teams/{team}/contacts').json()['athletes']
    assert [(x['name'], x['email'], x['email_from'], x['joined_with_team_id']) for x in c] == [
        ('SYNTHETIC Mail One', 'one@example.com', 'athlete', True), ('SYNTHETIC Mail Two', None, None, False)]
    assert acli.put(f'/api/v3/athletes/{two}/contact', json={'email': 'bad address'}).status_code == 422
    assert acli.post('/api/v3/join', json={'code': code, 'name': 'X', 'email': 'nope'}).status_code == 422
    assert acli.put(f'/api/v3/athletes/{two}/contact', json={'email': 'two@example.com'}).json()['email'] == 'two@example.com'
    assert acli.post(f'/api/v3/teams/{team}/emails', json={'athlete_ids': [j['athlete_id'], two, 'other'], 'subject': 'Join',
                                                          'kind': 'invite', 'via': 'gmail'}).json()['logged'] == 2
    c = acli.get(f'/api/v3/teams/{team}/contacts').json()['athletes']
    assert all(x['last_emailed_at'] and x['last_subject'] == 'Join' for x in c)
    acli.put(f'/api/v3/athletes/{two}/contact', json={'email': ''})
    assert acli.get(f'/api/v3/teams/{team}/contacts').json()['athletes'][1]['email'] is None
    assert acli.delete(f'/api/v3/teams/{team}').status_code == 200                     # contacts and log go with the team


def test_team_invites_by_address_before_anyone_joined(acli):
    """Owner 2026-12-09: right after the team is made the coach emails every athlete the link and the team ID. Nobody has
    joined yet, so the coach pastes addresses; an athlete who joins with that address shows as joined."""
    team = acli.post('/api/v3/teams', json={'name': 'Invite (SYNTHETIC)'}).json()['id']
    code = acli.get(f'/api/v3/teams/{team}/join-code').json()['code']
    r = acli.post(f'/api/v3/teams/{team}/invites', json={'emails': ['Ann@Example.com', 'bo@example.com', 'ann@example.com', 'not an address'],
                                                         'subject': 'Join', 'via': 'gmail'})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out['added'] == ['ann@example.com', 'bo@example.com'] and out['rejected'] == ['not an address']
    assert [(i['email'], i['joined']) for i in out['invites']] == [('ann@example.com', False), ('bo@example.com', False)]
    again = acli.post(f'/api/v3/teams/{team}/invites', json={'emails': ['bo@example.com']}).json()['invites']
    assert [i['times'] for i in again] == [1, 2]                                        # a reminder counts, no duplicate
    j = acli.post('/api/v3/join', json={'code': code, 'name': 'SYNTHETIC Ann', 'email': 'ANN@example.com'}).json()
    inv = acli.get(f'/api/v3/teams/{team}/invites').json()['invites']
    assert inv[0]['joined'] and inv[0]['athlete_id'] == j['athlete_id'] and inv[0]['athlete_name'] == 'SYNTHETIC Ann'
    assert not inv[1]['joined']
    # deleting the athlete leaves the address invited, not joined; deleting an invite; the team takes its invites along
    assert acli.delete(f'/api/v3/athletes/{j["athlete_id"]}').status_code == 200
    inv = acli.get(f'/api/v3/teams/{team}/invites').json()['invites']
    assert not inv[0]['joined']
    assert len(acli.delete(f'/api/v3/teams/{team}/invites/{inv[1]["id"]}').json()['invites']) == 1
    assert acli.delete(f'/api/v3/teams/{team}/invites/nope').status_code == 404
    assert acli.delete(f'/api/v3/teams/{team}').status_code == 200
    assert acli.get(f'/api/v3/teams/{team}/invites').status_code == 404
