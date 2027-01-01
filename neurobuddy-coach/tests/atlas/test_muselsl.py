"""Muse recordings made on a computer (owner 2026-12-31): a muselsl CSV saved into the Atlas folder in Dropbox becomes an EDF, goes
into P02 EEG by itself and is analysed. SYNTHETIC recordings only, laid out like the CSV muselsl 2.5.3 writes."""
import datetime as dt
import json
import math
import random
import time

import numpy as np
import pytest

from backend.atlas.connectors import demo, muselsl
from backend.atlas.connectors.mindmonitor import MindMonitorError
from neurobuddy_v2.intake import discover, load_eeg
from test_atlas_api import cli  # noqa: F401
from test_connector_autosync import _demo_env, connect, db  # noqa: F401
from test_connector_dropbox import sign

NAME = 'SYNTHETIC muse.csv'
T0 = dt.datetime(2026, 12, 11, 2, 30, tzinfo=dt.timezone.utc).timestamp()      # still 10 December in New York


def recording(seconds=60, start=T0, lost=(), hz=10.0, seed=1, fs=256):
    """lost: numbers of 12-sample packets that never arrived; muselsl then skips two packets more in its timestamps."""
    r, out, slip = random.Random(seed), [',TP9,AF7,AF8,TP10,Right AUX,timestamps'], 0
    for p in range(seconds * fs // 12):
        if p in lost:
            slip += 24
            continue
        for i in range(p * 12, p * 12 + 12):
            a = 20 * math.sin(2 * math.pi * hz * i / fs)
            v = [a * k + r.gauss(0, 4) for k in (1, .5, .5, 1, 0)]
            out.append(f'{len(out) - 1},' + ','.join(f'{x:.3f}' for x in v) + f',{start + (i + slip) / fs:.3f}')
    return ('\n'.join(out) + '\n').encode()


def test_known_answers(tmp_path):
    data = recording(60)
    assert muselsl.which(NAME, data[:65536]) == 'direct'
    edf, name, f = muselsl.to_edf(NAME, data, 'America/New_York')
    assert name == 'SYNTHETIC muse_task-unspecified_eeg.edf'
    assert (f['fs_hz'], f['seconds'], f['start'], f['drops']) == (256, 60, '2026-12-10T21:30:00', 0)
    assert f['kind']['parts'] == ['P02/eeg']
    (tmp_path / name).write_bytes(edf)
    raw = load_eeg(discover(tmp_path)[0])
    assert raw.info['sfreq'] == 256 and [c[-4:].strip() for c in raw.ch_names] == ['TP9', 'AF7', 'AF8', 'TP10']
    x = raw.get_data()[0] * 1e6
    sent = np.array([float(row.split(',')[1]) for row in data.decode().splitlines()[1:]])
    assert np.abs(x - sent[:len(x)]).max() < 0.05                              # microvolts in, the same microvolts out (0.06 uV per step)
    spec = np.abs(np.fft.rfft(x))
    assert np.fft.rfftfreq(len(x), 1 / 256)[spec.argmax()] == pytest.approx(10, abs=0.02)


def test_a_dropped_connection_is_never_joined_or_filled():
    f = muselsl.to_edf(NAME, recording(120, lost=(640, 641, 1000)))[2]          # drops at 30 s and at 47 s
    assert f['drops'] == 2 and f['seconds'] == 73 and '73 s of 119 s' in ' '.join(f['kind']['why'])
    with pytest.raises(MindMonitorError, match='no stretch of 30 seconds'):
        muselsl.to_edf(NAME, recording(60, lost=(500, 900, 200)))


@pytest.mark.parametrize('head, kind, says', [
    ('timestamps,TP9,AF7,AF8,TP10,Right AUX', 'stream', 'instead of "muselsl record"'),
    ('Timestamp (ms),TP9 (left ear),AF7 (left forehead),AF8 (right forehead),TP10 (right ear)', 'eeg_recorder', 'loses samples'),
])
def test_files_that_cannot_be_measured_say_why(head, kind, says):
    data = (head + '\n' + '0,1,2,3,4,5\n' * 20000).encode()
    assert muselsl.which(NAME, data[:65536]) == kind
    with pytest.raises(MindMonitorError, match=says):
        muselsl.to_edf(NAME, data)


def test_short_cut_off_slow_and_other_files():
    for data, says in ((recording(20), 'shorter than 30'), (recording(60)[:-9] + b'\n', 'jump|incomplete|Bluetooth|read'),
                       (recording(120, fs=128), '128 samples'), (recording(60, start=5000.0), 'no time of day')):
        if says.startswith('jump'):
            try:
                assert muselsl.to_edf(NAME, data)[2]['seconds'] <= 60               # a cut last line never adds a value
            except MindMonitorError:
                pass
            continue
        with pytest.raises(MindMonitorError, match=says):
            muselsl.to_edf(NAME, data)
    assert muselsl.which('x.csv', b'rr_ms\n900\n') is None
    assert muselsl.which('x.csv', demo.mind_monitor_csv(dt.datetime(2026, 1, 1), 1)[:65536]) is None


def test_from_the_dropbox_folder_to_a_finished_report_without_a_press(cli, monkeypatch):  # noqa: F811
    """Three recordings appear in Dropbox one after another: filed in P02, compared by the real engine, report made."""
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE_WAIT_S', '0')
    team = cli.post('/api/v3/teams', json={'name': 'Muse on a computer (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Laptop'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P02', 'module_id': 'eeg', 'baselines': 2}], 'note': ''}).json()['link']
    drop, clips = link[link.index('/drop/'):], []
    monkeypatch.setattr(demo, 'dropbox_files', lambda today=None: list(clips))
    monkeypatch.setenv('ATLAS_DROPBOX_CLIENT_ID', 'syn-id')
    monkeypatch.setenv('ATLAS_DROPBOX_CLIENT_SECRET', 'syn-secret')
    connect(cli, drop, 'dropbox')
    for n in range(3):
        clips.append({'.tag': 'file', 'id': f'id:SYNTHETIC-{n}', 'name': f'SYNTHETIC muse {n}.csv', 'content_hash': f'h{n}',
                      'client_modified': '2026-12-11T00:00:00Z', '_bytes': recording(60, T0 + n * 86400, seed=n)})
        body = json.dumps({'list_folder': {'accounts': ['dbid:SYNTHETIC']}, 'delta': {'users': [n]}}).encode()       # Dropbox says: something new
        assert cli.post('/api/v3/connectors/dropbox/webhook', content=body, headers={'X-Dropbox-Signature': sign(body, 'syn-secret')}).status_code == 200
    end, job = time.time() + 90, None
    while time.time() < end and not (job and job['status'] in ('completed', 'failed')):
        cli.get(f'/api/v3/connectors/athletes/{aid}/filings')
        with db() as con:
            row = con.execute("SELECT * FROM jobs WHERE mode<>'single'").fetchone()
            job = dict(row) if row else None
        time.sleep(0.2)
    lib = [a for t in cli.get('/api/v2/library').json()['teams'] for a in t['athletes'] if a['id'] == aid][0]['recordings']
    assert sorted(x['classification'] for x in lib) == ['baseline'] * 2 + ['testing'], lib
    assert job and job['status'] == 'completed', job
    with db() as con:
        assert json.loads(con.execute("SELECT last_sync_note FROM connector_accounts WHERE provider='dropbox'").fetchone()[0])['errors'] == []
