"""Muse + Mind Monitor EEG connector (owner 2026-12-11): a Mind Monitor CSV (or zip) sent through Dropbox or the
any-file box becomes an EDF on the P02 EEG / P09 resting EEG shelf. SYNTHETIC recordings only."""
import datetime as dt
import io
import zipfile
from pathlib import Path

import pytest

from backend.atlas.connectors import demo, mindmonitor, sorter
from backend.atlas.injury import InjuryEegAdapter
from test_atlas_api import cli  # noqa: F401
from test_connector_autosync import _demo_env, connect  # noqa: F401

START = dt.datetime(2026, 12, 10, 7, 30)


def test_csv_to_edf_known_answers(tmp_path):
    raw = demo.mind_monitor_csv(START, seconds=120)
    assert mindmonitor.is_mind_monitor('mindMonitor_2026-12-10--07-30-00.csv', raw[:65536])
    edf, name, facts = mindmonitor.to_edf('mindMonitor_2026-12-10--07-30-00.csv', raw)
    assert name.endswith('.edf') and facts == {'fs_hz': 256, 'seconds': 120, 'start': '2026-12-10T07:30:00',
                                               'channels': ['TP9', 'AF7', 'AF8', 'TP10']}
    c = sorter.classify(name, edf[:65536])
    assert c['parts'] == ['P02/eeg', 'P09/injury_eeg'] and c['date'] == '2026-12-10'
    (tmp_path / name).write_bytes(edf)
    s = InjuryEegAdapter().analyze(tmp_path, [name], {})['sessions'][0]        # the P09 engine reads it unchanged
    assert s['date'] == '2026-12-10' and s['quality'] == 'valid' and s['detail']['fs'] == 256.0
    assert s['detail']['kept'] == s['detail']['epochs'] == 60                  # 120 s in 2-s segments, none over 150 uV
    assert abs(s['values']['eeg.alpha_peak_hz'] - 10.0) < 0.1                 # the SYNTHETIC 10 Hz alpha
    assert s['values']['eeg.rel_alpha'] > 80


def test_zip_and_the_one_second_interval():
    raw = demo.mind_monitor_csv(START, seconds=60)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('mindMonitor_2026-12-10--07-30-00.csv', raw)
    data = buf.getvalue()
    assert mindmonitor.is_mind_monitor('mindMonitor_2026-12-10--07-30-00.zip', data)
    assert mindmonitor.to_edf('mindMonitor_2026-12-10--07-30-00.zip', data)[2]['seconds'] == 60
    slow = demo.mind_monitor_csv(START, seconds=600, fs=1)                       # the app's default 1 s interval
    with pytest.raises(mindmonitor.MindMonitorError, match='Constant'):
        mindmonitor.to_edf('mindMonitor.csv', slow)


def test_dropped_on_the_athlete_page_it_lands_on_the_eeg_shelf(cli):  # noqa: F811
    team = cli.post('/api/v3/teams', json={'name': 'Muse (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Muse'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P02', 'module_id': 'eeg', 'baselines': 2}], 'note': ''}).json()['link']
    drop = link[link.index('/drop/'):]
    r = cli.post(drop + '/auto', files=[('upload', ('mindMonitor_2026-12-10--07-30-00.csv', demo.mind_monitor_csv(START, seconds=90)))])
    assert r.status_code == 201, r.text
    t = [x for x in cli.get(f'/api/v3/connectors/athletes/{aid}/inbox').json()['trials'] if x['pipeline_id'] == 'P02']
    assert len(t) == 1 and t[0]['module_id'] == 'eeg' and t[0]['date'] == '2026-12-10' and t[0]['role'] == 'baseline'
    bad = cli.post(drop + '/auto', files=[('upload', ('mindMonitor_slow.csv', demo.mind_monitor_csv(START, seconds=300, fs=1)))])
    assert bad.status_code == 422 and 'Constant' in bad.text
