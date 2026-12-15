"""The box for any file on the athlete's page (owner 2026-12-10). SYNTHETIC files only."""
import datetime as dt
import struct
from pathlib import Path

import pytest

from backend.atlas import edf_io, synthetic_p05
from backend.atlas.connectors import athlete_folder, sorter
from backend.atlas.connectors import synthetic_exports as se
from test_atlas_api import cli  # noqa: F401

FX = Path(__file__).resolve().parents[2] / 'backend' / 'atlas' / 'fixtures'
RR = b'rr_ms\n' + b'\n'.join(str(800 + (i % 7) * 5).encode() for i in range(300)) + b'\n'


def mp4(day: dt.date) -> bytes:
    secs = int((dt.datetime(day.year, day.month, day.day, 9) - dt.datetime(1904, 1, 1)).total_seconds())
    return b'\x00\x00\x00\x18ftypisom' + b'\x00' * 12 + b'\x00\x00\x00\x6cmvhd' + b'\x00\x00\x00\x00' + struct.pack('>II', secs, secs) + b'\x00' * 92


@pytest.fixture()
def ath(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Any file (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Sorter'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P01', 'module_id': 'lactate', 'baselines': 2},
        {'pipeline_id': 'P05', 'module_id': 'morning_hr', 'baselines': 2},
        {'pipeline_id': 'P04', 'module_id': 'sprint', 'baselines': 2}], 'note': ''}).json()['link']
    return cli, aid, link[link.index('/drop/'):]


def send(c, path, name, data):
    return c.post(path + '/auto', files=[('upload', (name, data))])


def trials(c, aid):
    out = {}
    for t in c.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['trials']:
        out.setdefault(f"{t['pipeline_id']}/{t['module_id']}", []).append((t['role'], t['date']))
    return out


def test_classify_known_answers():
    assert sorter.classify('a.csv', (FX / 'lactate' / 'lactate_cycle_A.csv').read_bytes())['parts'] == ['P01/lactate']
    assert sorter.classify('hr.csv', (FX / 'cardio' / 'hr_test_A.csv').read_bytes())['parts'] == ['P01/cardio_response']
    assert sorter.classify('lab.csv', (FX / 'biomarkers' / 'lab_panel_baseline_fixture.csv').read_bytes())['parts'] == ['P01/biomarkers']
    assert sorter.classify('rr.txt', b'812\n799\n805\n')['parts'] == ['P01/hrv', 'P05/morning_hr']
    assert sorter.classify('hyp.csv', b'epoch,stage\n1,W\n2,N1\n3,N2\n')['parts'] == ['P05/sleep_study']
    assert sorter.classify('sleeps.csv', b'Cycle start time,Sleep onset\n2026-11-01 22:00,2026-11-01 22:10\n')['kind'] == 'export'
    assert sorter.classify('x.csv', b'foo,bar\n1,2\n')['kind'] == 'unknown'
    assert sorter.classify('run.mp4', mp4(dt.date(2026, 11, 3)))['date'] == '2026-11-03'
    night = edf_io.write_signal_edf(dt.datetime(2026, 11, 2, 22), 300, 30.0, [('EEG C4-A1', 'uV', 1), ('EOG ROC-A1', 'uV', 1), ('EMG Chin', 'uV', 1)])
    c = sorter.classify('night.edf', night[:4096])
    assert c['parts'] == ['P05/sleep_study'] and c['date'] == '2026-11-02'
    rest = edf_io.write_signal_edf(dt.datetime(2026, 11, 4, 9), 60, 5.0, [('EEG Fp1', 'uV', 1), ('EEG Fp2', 'uV', 1)])
    assert sorter.classify('rest.edf', rest[:4096])['parts'] == ['P02/eeg', 'P09/injury_eeg']
    pdf = synthetic_p05.lab_pdf('RC03', 1)
    c = sorter.classify('lab.pdf', pdf[:4096], whole=lambda: pdf)
    assert c['parts'][0] == 'P05/recovery_blood' and c['date']
    assert sorter.choose(['P01/hrv', 'P05/morning_hr'], {'P05/morning_hr': {'baselines': 2}}, {}) == 'P05/morning_hr'
    assert sorter.role_for('P01/lactate', {'P01/lactate': {'baselines': 2}}, {'P01/lactate': {'baseline': 2}}) == 'testing'


def test_any_file_goes_on_the_right_shelf_as_baseline_then_test(ath):
    c, aid, path = ath
    for i, f in enumerate(('lactate_cycle_A.csv', 'lactate_cycle_B.csv', 'lactate_cycle_C.csv')):
        r = send(c, path, f, (FX / 'lactate' / f).read_bytes())
        assert r.status_code == 201 and 'Put on P01 Lactate' in r.text, r.text
    assert [x[0] for x in trials(c, aid)['P01/lactate']] == ['baseline', 'baseline', 'testing']
    assert 'baseline 2 of 2' not in r.text and 'as the test' in r.text
    # RR: the coach asked for P05 morning HR, so it goes there; one tap moves it to P01 HRV
    r = send(c, path, 'morning_rr.csv', RR)
    assert 'Put on P05 Morning' in r.text and 'Move to P01' in r.text
    iid = r.text.split('/move/')[1].split('"')[0]
    m = c.post(f'{path}/move/{iid}', data={'to': 'P01/hrv'}, follow_redirects=False)
    assert m.status_code == 303 and m.headers['location'].endswith('#P01-hrv')
    assert trials(c, aid)['P01/hrv'] == [('baseline', dt.date.today().isoformat())]
    assert c.post(f'{path}/move/{iid}', data={'to': 'P01/lactate'}, follow_redirects=False).status_code == 409   # .csv fits, but…
    # a video with its own date; nothing the Atlas can tell
    r = send(c, path, 'sprint.mp4', mp4(dt.date(2026, 11, 20)))
    assert 'Put on P04 Sprint' in r.text and '2026-11-20 (from the file)' in r.text and 'Move to P03' in r.text
    r = send(c, path, 'notes.csv', b'foo,bar\n1,2\n')
    assert r.status_code == 422 and 'could not tell' in r.text
    # a whole watch export is read as before, and says where it goes
    r = send(c, path, 'garmin.zip', se.garmin_zip())
    assert r.status_code == 201 and 'P05 Sleep' in r.text and 'P11 Event' in r.text


def test_page_has_the_box_and_platforms_for_every_pipeline(ath):
    c, aid, path = ath
    page = c.get(path).text
    assert 'Add any file: the Atlas puts it on the right shelf' in page and f'{path}/auto' in page
    for sh in athlete_folder.shelves():
        for x in sh['parts']:
            assert x['platforms'] or x['no_file'], x['module_id']
    names = {x['module_id']: [p['name'] for p in x['platforms']] for sh in athlete_folder.shelves() for x in sh['parts']}
    assert 'Oura' not in names['intake'] and 'Fitbit (Google Takeout)' not in names['intake']   # no weight in those exports
    assert 'Polar Flow (.fit)' not in names['sleep'] and 'Oura' in names['sleep']
    assert page.count('class="plats"') >= 9


def test_one_lab_report_fills_every_blood_shelf_that_uses_its_markers(ath):
    """Owner 2026-12-14: all blood markers through one connector. One SYNTHETIC lab PDF goes on every blood shelf
    that uses at least one of its markers, and no move buttons are offered."""
    from backend.atlas import labpdf
    c, aid, drop = ath
    full = labpdf.synthetic_lab_pdf('us_table', dt.date(2026, 11, 2), 'male', {
        'ferritin': 80, 'haemoglobin': 15.1, 'creatine_kinase': 210, '25_oh_vitamin_d': 32, 'c_reactive_protein': 1.2,
        'cortisol': 15, 'testosterone': 600, 'urea_nitrogen': 15})
    r = send(c, drop, 'labs_full.pdf', full)
    assert r.status_code == 201 and 'P05 Recovery blood' in r.text and 'P09 Blood markers' in r.text, r.text[-800:]
    assert set(trials(c, aid)) == {'P01/biomarkers', 'P05/recovery_blood', 'P09/injury_blood'}
    iron = labpdf.synthetic_lab_pdf('us_table', dt.date(2026, 11, 9), 'male', {'ferritin': 75, 'haemoglobin': 14.9})
    cl = sorter.classify('iron.pdf', iron[:4096], whole=lambda: iron)
    assert sorted(cl['parts']) == ['P01/biomarkers', 'P09/injury_blood'] and cl['every']   # no P05 marker -> not on P05
