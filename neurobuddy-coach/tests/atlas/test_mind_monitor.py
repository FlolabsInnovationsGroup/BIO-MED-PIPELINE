"""Muse + Mind Monitor EEG (owner 2026-12-11): a Mind Monitor CSV (or zip) sent through Dropbox or the any-file box
becomes an EDF, the Atlas reads which kind of EEG it is from the contents (owner's definitions: motor imagery =
exercise, oddball = distinct task blocks) and files it on every pipeline it fits. SYNTHETIC recordings only."""
import datetime as dt
import io
import tempfile
import zipfile
from pathlib import Path

import pytest

from backend.atlas.connectors import demo, mindmonitor, sorter
from backend.atlas.injury import InjuryEegAdapter
from neurobuddy_v2.events import load_events
from neurobuddy_v2.intake import discover, load_eeg
from neurobuddy_v2.routing import decide
from test_atlas_api import cli  # noqa: F401

START = dt.datetime(2026, 12, 10, 7, 30)
NAME = 'mindMonitor_2026-12-10--07-30-00.csv'


def test_csv_to_edf_known_answers(tmp_path):
    raw = demo.mind_monitor_csv(START, seconds=120)
    assert mindmonitor.is_mind_monitor(NAME, raw[:65536])
    edf, name, facts = mindmonitor.to_edf(NAME, raw)
    assert name == 'mindMonitor_2026-12-10--07-30-00_task-unspecified_eeg.edf'
    assert (facts['fs_hz'], facts['seconds'], facts['start']) == (256, 120, '2026-12-10T07:30:00')
    assert sorter.classify(name, edf[:65536])['date'] == '2026-12-10'
    (tmp_path / name).write_bytes(edf)
    s = InjuryEegAdapter().analyze(tmp_path, [name], {})['sessions'][0]        # the P09 engine reads it unchanged
    assert s['quality'] == 'valid' and s['detail']['fs'] == 256.0
    assert s['detail']['kept'] == s['detail']['epochs'] == 60                  # 120 s in 2-s segments, none over 150 uV
    assert abs(s['values']['eeg.alpha_peak_hz'] - 10.0) < 0.1                 # the SYNTHETIC 10 Hz alpha


@pytest.mark.parametrize('kw, kind, parts, family', [
    ({'seconds': 180}, 'unspecified', ['P02/eeg', 'P09/injury_eeg'], 'GENERAL'),
    ({'seconds': 180, 'moving': True}, 'motor_imagery', ['P02/eeg'], 'MOTOR'),
    ({'seconds': 240, 'markers': ((60, 1), (120, 2), (180, 3))}, 'oddball', ['P02/eeg'], 'ODDBALL'),
])
def test_kind_from_contents_and_neuro_buddy_agrees(kw, kind, parts, family):
    edf, name, facts = mindmonitor.to_edf(NAME, demo.mind_monitor_csv(START, **kw))
    k = facts['kind']
    assert (k['type'], k['parts']) == (kind, parts) and k['why']
    d = Path(tempfile.mkdtemp())
    (d / name).write_bytes(edf)
    b = discover(d)[0]
    raw = load_eeg(b)
    ev, w = load_events(b, raw)
    assert decide(b, ev, w).task_family == family                              # P02's own router reads the same kind
    if kind == 'oddball':
        assert list(raw.annotations.description) == ['task_block_1', 'task_block_2', 'task_block_3']


def test_classify_rules():
    c = mindmonitor.classify
    assert c(8 * 3600, [], 0.03)['type'] == 'sleep' and c(8 * 3600, [], 0.03)['parts'] == ['P02/eeg', 'P05/sleep_study']
    assert c(8 * 3600, [], 0.5)['type'] == 'unspecified'                     # long but moving: not sleep
    assert c(600, [(100, '1'), (300, '2')], 0.9)['type'] == 'unspecified'      # exercise AND task blocks: unclear
    assert c(600, [(5, '1')], 0.0)['type'] == 'unspecified'                    # one marker, no 2 blocks of 30 s
    assert c(600, [], None)['type'] == 'unspecified'                           # no accelerometer: no exercise call
    assert c(60, [], 1.0)['type'] == 'unspecified'                             # moving but under 2 minutes


def test_zip_and_the_one_second_interval():
    raw = demo.mind_monitor_csv(START, seconds=60)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr(NAME, raw)
    data = buf.getvalue()
    assert mindmonitor.is_mind_monitor(NAME[:-4] + '.zip', data)
    assert mindmonitor.to_edf(NAME[:-4] + '.zip', data)[2]['seconds'] == 60
    slow = demo.mind_monitor_csv(START, seconds=600, fs=1)                       # the app's default 1 s interval
    with pytest.raises(mindmonitor.MindMonitorError, match='Constant'):
        mindmonitor.to_edf(NAME, slow)


def test_dropped_on_the_athlete_page_it_goes_on_every_fitting_shelf(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Muse (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Muse'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P02', 'module_id': 'eeg', 'baselines': 2}], 'note': ''}).json()['link']
    drop = link[link.index('/drop/'):]

    def shelves():
        return sorted((t['pipeline_id'], t['module_id']) for t in cli.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['trials'])
    r = cli.post(drop + '/auto', files=[('upload', (NAME, demo.mind_monitor_csv(START, seconds=90)))])
    assert r.status_code == 201, r.text
    assert 'read as unspecified' in r.text and 'P02' in r.text and 'P09' in r.text
    assert shelves() == [('P02', 'eeg'), ('P09', 'injury_eeg')]                # resting-like: Neuro-Buddy + P09
    r = cli.post(drop + '/auto', files=[('upload', ('mindMonitor_run.csv', demo.mind_monitor_csv(START, seconds=150, moving=True)))])
    assert r.status_code == 201 and 'motor imagery (exercise)' in r.text
    assert shelves() == [('P02', 'eeg'), ('P02', 'eeg'), ('P09', 'injury_eeg')]
    bad = cli.post(drop + '/auto', files=[('upload', ('mindMonitor_slow.csv', demo.mind_monitor_csv(START, seconds=300, fs=1)))])
    assert bad.status_code == 422 and 'Constant' in bad.text
