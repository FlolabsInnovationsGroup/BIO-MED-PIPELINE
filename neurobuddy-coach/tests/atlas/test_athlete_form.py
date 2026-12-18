"""The athlete's form (owner 2026-12-11): typed parts and files from one page land on the right shelf. SYNTHETIC only."""
import datetime as dt
import json
from pathlib import Path

import pytest

from backend.atlas import adapters
from test_atlas_api import cli  # noqa: F401

FX = Path(__file__).resolve().parents[2] / 'backend' / 'atlas' / 'fixtures'
TODAY = dt.date.today()


def day(n):
    return (TODAY - dt.timedelta(days=n)).isoformat()


@pytest.fixture()
def ath(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Form (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Former'}).json()['id']
    r = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': p, 'module_id': m, 'baselines': 2} for p, m in
        (('P01', 'lactate'), ('P04', 'strength'), ('P04', 'sprint'), ('P05', 'wellness'), ('P07', 'intake'), ('P06', 'checkin'))], 'note': ''})
    assert r.status_code == 201, r.text
    link = r.json()['link']
    assert f'{link}/form' in r.json()['text']
    return cli, aid, link[link.index('/drop/'):]


def trials(c, aid, key):
    p, m = key.split('/')
    return c.get(f'/api/v3/connectors/athletes/{aid}/inbox?pipeline_id={p}&module_id={m}').json()['trials']


def entry_of(c, aid, t):
    f = next(x for x in t['files'] if x['filename'].endswith('.json'))
    return json.loads(c.get(f'/api/v3/connectors/athletes/{aid}/inbox/{f["id"]}/file').content)


def test_form_shows_only_the_plan_parts(ath):
    c, _, path = ath
    html = c.get(path + '/form').text
    for s in ('P01 Lactate', 'P04 Strength', 'P04 Sprint', 'P05 Wellness', 'P07', 'Fill in today'):
        assert s in html, s
    assert 'P09' not in html and 'P03' not in html and '<script' not in html
    assert 'at least 2 baselines' in html and 'name="role"' in html
    assert 'href="' + path + '/form"' in c.get(path).text          # linked from the athlete's folder


def test_typed_part_baselines_then_test_and_the_adapter_reads_it(ath, tmp_path):
    c, aid, path = ath
    for i, kg in enumerate((100, 102.5, 107.5)):
        r = c.post(f'{path}/form/P04/strength', data={'date': day(3 - i), 'exercise': 'back_squat', 'weight': str(kg), 'reps': '3'})
        assert r.status_code == 201, r.text
    assert 'as a test' in r.text          # no role sent: the suggested one (baselines first, then the test)
    ts = trials(c, aid, 'P04/strength')
    assert [t['role'] for t in ts] == ['baseline', 'baseline', 'testing']
    e = entry_of(c, aid, ts[-1])
    assert e['atlas_entry'] == 'p04.strength/1' and e['weight_kg'] == 107.5 and e['reps'] == 3 and e['date'] == day(1)
    assert e['atlas_form'] == {'protocol': 'back_squat', 'label': f'Back squat 107.5 kg {day(1)}', 'via': 'athlete_form'}
    # the coach's Import strips atlas_form and files the rest: the strength adapter reads it unchanged
    del e['atlas_form']
    (tmp_path / 'strength_entry.json').write_text(json.dumps(e))
    out = adapters.get('P04', 'strength').analyze(tmp_path, ['strength_entry.json'], {'protocol': 'back_squat'})
    assert out['sessions'][0]['date'] == day(1)


def test_wrong_answers_are_refused_with_a_reason(ath):
    c, aid, path = ath
    r = c.post(f'{path}/form/P05/wellness', data={'date': day(0), 'fatigue': '4', 'sleep_quality': '3'})
    assert r.status_code == 422 and 'Type muscle soreness' in r.text and 'selected' in r.text
    r = c.post(f'{path}/form/P05/wellness', data={'date': day(-1), **{k: '3' for k in ('fatigue', 'sleep_quality', 'soreness', 'stress', 'mood')}})
    assert r.status_code == 422 and 'future' in r.text
    r = c.post(f'{path}/form/P04/sprint', data={'date': day(0), 'distance': '30', 'time': '4.2'})
    assert r.status_code == 422 and 'Add the video' in r.text
    assert c.post(f'{path}/form/P09/injury_screen', data={'date': day(0)}).status_code == 404     # not in the plan
    assert trials(c, aid, 'P05/wellness') == [] and trials(c, aid, 'P04/sprint') == []
    r = c.post(f'{path}/form/P05/wellness', data={'date': day(0), **{k: '4' for k in ('fatigue', 'sleep_quality', 'soreness', 'stress', 'mood')}})
    assert r.status_code == 201 and entry_of(c, aid, trials(c, aid, 'P05/wellness')[0])['fatigue'] == 4


def test_video_part_keeps_the_entry_and_the_video_as_one_trial(ath):
    c, aid, path = ath
    r = c.post(f'{path}/form/P04/sprint', data={'date': day(0), 'distance': '30', 'time': '4.21'},
               files=[('upload', ('sprint.mp4', b'\x00\x00\x00\x18ftypisom' + b'\x00' * 64))])
    assert r.status_code == 201, r.text
    t = trials(c, aid, 'P04/sprint')[0]
    assert sorted(f['filename'] for f in t['files']) == ['sprint.mp4', f'sprint_entry_{day(0).replace("-", "")}.json']
    e = entry_of(c, aid, t)
    assert e['distance_m'] == 30 and e['time_s'] == 4.21 and e['atlas_form']['protocol'].startswith('30m_')


def test_food_is_matched_and_picked_before_saving(ath):
    c, aid, path = ath
    base = {'date': day(0), 'bm': '71.4', 'daytype': 'training', 'food0': 'banana', 'grams0': '120'}
    r = c.post(f'{path}/form/P07/intake', data=base)
    assert r.status_code == 200 and 'name="fdc0"' in r.text and 'Bananas, raw' in r.text
    assert trials(c, aid, 'P07/intake') == []                       # nothing saved until the athlete picks
    fdc = r.text.split('name="fdc0"')[1].split('value="')[1].split('"')[0]
    r = c.post(f'{path}/form/P07/intake', data={**base, 'fdc0': fdc})
    assert r.status_code == 201, r.text
    e = entry_of(c, aid, trials(c, aid, 'P07/intake')[0])
    assert e['foods'] == [{'fdc_id': fdc, 'name': 'Bananas, raw', 'grams': 120.0}] and e['body_mass_kg'] == 71.4
    r = c.post(f'{path}/form/P07/intake', data={**base, 'food0': 'zzqx unknownfood'})
    assert r.status_code == 422 and 'No food in the list matches' in r.text


def test_file_part_goes_on_its_shelf_with_its_date(ath):
    c, aid, path = ath
    r = c.post(f'{path}/form/P01/lactate', data={'date': day(5)},
               files=[('upload', ('lac.csv', (FX / 'lactate' / 'lactate_cycle_A.csv').read_bytes()))])
    assert r.status_code == 201, r.text
    assert [(t['role'], t['date']) for t in trials(c, aid, 'P01/lactate')] == [('baseline', day(5))]
    r = c.post(f'{path}/form/P01/lactate', data={'date': day(4)}, files=[('upload', ('lac.pdf', b'%PDF-1.4'))])
    assert r.status_code == 422 and 'takes' in r.text


def test_team_plan_includes_the_typed_parts(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Form team (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Teammate'}).json()['id']
    assert cli.post(f'/api/v3/teams/{team}/plan', json={'baselines': 2}).status_code == 201
    plan = cli.get(f'/api/v3/connectors/athletes/{aid}/instructions').json()['instructions']
    keys = {f"{i['pipeline_id']}/{i['module_id']}" for i in plan['items']}
    assert {'P04/strength', 'P05/wellness', 'P08/conditions', 'P01/lactate'} <= keys


def test_athlete_picks_the_role_and_each_import_makes_a_coach_test_folder(ath):
    c, aid, path = ath
    W = {k: '4' for k in ('fatigue', 'sleep_quality', 'soreness', 'stress', 'mood')}
    for i, role in enumerate(('baseline', 'testing', 'baseline', 'testing')):     # any order, as many as the coach asks
        r = c.post(f'{path}/form/P05/wellness', data={'date': day(9 - i), 'role': role, **W})
        assert r.status_code == 201 and ('a test' if role == 'testing' else 'a baseline') in r.text, r.text
    assert [t['role'] for t in trials(c, aid, 'P05/wellness')] == ['baseline', 'testing', 'baseline', 'testing']
    assert c.post(f'{path}/form/P05/wellness', data={'date': day(0), 'role': 'maybe', **W}).status_code == 422
    html = c.get(path).text
    assert 'Uploaded, not imported yet' in html and 'Coach test' not in html and html.count('>uploaded<') == 4
    # Import 1 takes in everything so far: one folder
    for t in trials(c, aid, 'P05/wellness'):
        c.post(f'/api/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/imported', json={'role': t['role'], 'batch': '2026-12-12T07:00:00'})
    c.post(f'{path}/form/P05/wellness', data={'date': day(1), 'role': 'testing', **W})     # after the import: outside the folder
    html = c.get(path).text
    assert 'Coach test 1 · imported 2026-12-12' in html and 'Uploaded, not imported yet' in html
    new = [t for t in trials(c, aid, 'P05/wellness') if not t['imported_at']]
    assert len(new) == 1
    c.post(f'/api/v3/connectors/athletes/{aid}/inbox/{new[0]["files"][0]["id"]}/imported', json={'role': 'testing', 'batch': '2026-12-13T07:00:00'})
    html = c.get(path).text
    assert 'Coach test 2 · imported 2026-12-13' in html and 'Compared with the baselines here and in Coach test 1.' in html
    assert 'Uploaded, not imported yet' not in html
    assert 'Coach test 2' in c.get(path + '/form').text          # the form shows the same folders


def test_parts_an_app_fills_stay_on_the_form_with_a_marker(cli, monkeypatch):  # noqa: F811
    """Owner 2026-12-13: the form still takes what a connected app can send (typed or as the app's export file), and
    says on each part what the app already sent."""
    import base64
    from test_connector_autosync import connect
    monkeypatch.setenv('ATLAS_CONNECTORS_DEMO', '1')
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', base64.b64encode(b'k' * 32).decode())
    team = cli.post('/api/v3/teams', json={'name': 'Form apps (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Linked'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': p, 'module_id': m, 'baselines': 2} for p, m in
        (('P05', 'sleep'), ('P11', 'event'), ('P04', 'sprint'), ('P02', 'eeg'), ('P04', 'strength'))], 'note': ''}).json()['link']
    drop = link[link.index('/drop/'):]
    html = cli.get(drop + '/form').text
    assert 'P05 Sleep' in html and 'Already sent by your app' not in html
    connect(cli, drop, 'polar')
    connect(cli, drop, 'dropbox')
    html = cli.get(drop + '/form').text

    def part(key):
        i = html.index(f'id="f-{key}"')
        return html[i:html.index('</section>', i)]
    sleep, event, sprint, eeg, strength = (part(k) for k in ('P05-sleep', 'P11-event', 'P04-sprint', 'P02-eeg', 'P04-strength'))
    assert 'Already sent by your app' in sleep and 'Polar: ' in sleep and 'nights' in sleep and 'name="bed"' in sleep
    assert 'Polar: ' in event and 'sessions' in event
    assert 'Dropbox: ' in sprint and 'from Dropbox' in sprint                    # marker + badge on each trial it sent
    assert 'Dropbox (Muse): 1 file' in eeg and 'from Dropbox (Muse)' in eeg
    assert 'Already sent' not in strength and 'export file' not in strength       # no app sends strength sets
    # the app's export file can go up from the form too; video stays on the typed send
    assert f'action="{drop}/P05/sleep"' in sleep and 'name="back" value="form"' in sleep
    acc = event[event.index('Choose the export file'):]
    assert '.fit' in acc[:400] and '.mp4' not in acc[:400]
    r = cli.post(f'{drop}/P05/sleep', data={'back': 'form'}, files={'upload': ('SYNTHETIC.gpx', b'<gpx></gpx>', 'application/gpx+xml')})
    assert f'href="{drop}/form"' in r.text


# ---------------------------------------------------------------- Health Flo part (owner 2026-12-15)
def test_health_flo_part_on_the_form(ath):
    from backend.atlas import biomarkers
    from backend.atlas.connectors import athlete_form as af
    c, aid, path = ath
    html = c.get(path + '/form').text
    assert 'id="f-health"' in html and 'Health Flo: my health' in html and 'not a medical diagnosis' in html
    assert f'{path}/health/labs/send' in html and f'{path}/health/measures/send' in html and '<script' not in html
    # lab report PDF: filed on the P01 biomarkers shelf as the athlete says (baseline / test)
    pdf = (FX / 'biomarkers' / 'health_panel_baseline_1_SYNTHETIC.pdf').read_bytes()
    r = c.post(f'{path}/health/labs/send', data={'date': day(9), 'role': 'baseline'},
               files={'upload': ('labs_SYNTHETIC.pdf', pdf, 'application/pdf')})
    assert r.status_code == 201 and 'Lab report' in r.text, r.text
    # typed measures become a P01 biomarkers CSV the pipeline reads with the Health Flo names
    bad = c.post(f'{path}/health/measures/send', data={'date': day(2), 'role': 'baseline', 'bp_sys': '118'})
    assert bad.status_code == 422 and 'both numbers' in bad.text
    bad = c.post(f'{path}/health/measures/send', data={'date': day(2), 'role': 'baseline', 'bp_sys': '70', 'bp_dia': '80'})
    assert bad.status_code == 422 and 'higher than the bottom' in bad.text
    r = c.post(f'{path}/health/measures/send', data={'date': day(2), 'role': 'baseline', 'bp_sys': '118', 'bp_dia': '76',
                                                'spo2': '98', 'waist': '81.5'})
    assert r.status_code == 201, r.text
    ts = trials(c, aid, 'P01/biomarkers')
    assert len(ts) == 2 and {t['role'] for t in ts} == {'baseline'}
    f = next(x for t in ts for x in t['files'] if x['filename'].endswith('.csv'))
    text = c.get(f'/api/v3/connectors/athletes/{aid}/inbox/{f["id"]}/file').text
    _, rows = biomarkers.parse(text)
    assert {x['key']: x['value'] for x in rows} == {'bp_systolic': 118, 'bp_diastolic': 76, 'spo2': 98, 'waist': 81.5}
    assert all(x['date'] == day(2) for x in rows)
    # medical history goes straight to the Health Flo profile, marked as from the athlete
    r = c.post(f'{path}/health/history/send', data={'birth_year': '1999', 'supplements': 'Iron (SYNTHETIC)', 'family_heart': 'no'})
    assert r.status_code == 201
    prof = c.get(f'/api/v3/health/athletes/{aid}/profile').json()
    assert prof['data']['supplements'] == 'Iron (SYNTHETIC)' and prof['source'] == 'athlete'
    assert 'Iron (SYNTHETIC)' in c.get(path + '/form').text                 # shown again for changes
    # documents: stored, never read
    r = c.post(f'{path}/health/documents/send', data={'kind': 'ecg', 'doc_date': day(5)},
               files={'upload': ('ecg_SYNTHETIC.pdf', b'%PDF-1.4 SYNTHETIC', 'application/pdf')})
    assert r.status_code == 201
    docs = c.get(f'/api/v3/health/athletes/{aid}').json()['documents']
    assert len(docs) == 1 and docs[0]['source'] == 'athlete' and docs[0]['kind'] == 'ecg'
    assert c.post(f'{path}/health/documents/send', data={'kind': 'ecg'},
                  files={'upload': ('x.exe', b'MZ', 'application/octet-stream')}).status_code == 422
    assert c.post(f'{path}/health/other/send', data={}).status_code == 404
    assert af.HEALTH_WHATS == ('labs', 'measures', 'history', 'documents')
