"""Muse headband straight into the Atlas (owner 2026-12-31), OFF by default. SYNTHETIC recordings only, no real headband.
test_in_a_real_browser runs the page and the unchanged web-muse code in Chromium against a simulated headband (tests/atlas/muse_browser.js)."""
import datetime as dt
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from backend.atlas.connectors import muse_live
from backend.atlas.connectors.muse_live import MuseLiveError, build
from neurobuddy_v2.intake import discover, load_eeg
from test_atlas_api import cli  # noqa: F401
from test_connector_autosync import db  # noqa: F401

T0 = dt.datetime(2026, 12, 11, 2, 30, tzinfo=dt.timezone.utc)       # still 10 December in New York
AMP = (100, 50, 25, 75)                                             # microvolts on TP9, AF7, AF8, TP10


def pieces(seconds=60, lost=(), hz=10.0, clock=1.0, moving=False, seed=1):
    """What v2/muse.js sends. lost: packet numbers, or (packet, channel) for one channel only."""
    rng, count, out = np.random.default_rng(seed), int(seconds * 256 / 12), []
    t = np.arange(count * 12) / 256
    sig = [np.round(a * np.sin(2 * np.pi * hz * t) / muse_live.UV).astype(int) for a in AMP]
    for a in range(0, count, 107):
        b = min(a + 107, count)
        eeg = [[p, c, *sig[c][p * 12:p * 12 + 12].tolist()] for p in range(a, b) for c in range(4) if p not in lost and (p, c) not in lost]
        acc = [[int(ms), *(1000 + (rng.normal(0, 300, 3) if moving else np.zeros(3))).astype(int).tolist()]
               for ms in np.arange(a * 12 / 256, b * 12 / 256, 3 / 52) * 1000]
        out.append({'eeg': eeg, 'acc': acc, 'last': [b - 1, int((b - 1) * 12 / 256 * 1000 * clock)]})
    return out


def signal(tmp_path, edf, name):
    (tmp_path / name).write_bytes(edf)
    raw = load_eeg(discover(tmp_path)[0])
    return raw, raw.get_data() * 1e6


def test_known_answers(tmp_path):
    edf, name, f = build(pieces(60), T0, 'America/New_York')
    assert (f['fs_hz'], f['seconds'], f['start'], f['lost']) == (256, 60, '2026-12-10T21:30:00', 0)
    assert name == 'Muse 2026-12-10 21-30-00_task-unspecified_eeg.edf' and 'P02/eeg' in f['kind']['parts']
    raw, x = signal(tmp_path, edf, name)
    assert raw.info['sfreq'] == 256 and [c[-4:].strip() for c in raw.ch_names] == ['TP9', 'AF7', 'AF8', 'TP10']
    want = np.array(AMP)[:, None] * np.sin(2 * np.pi * 10 * np.arange(x.shape[1]) / 256)
    assert np.abs(x - want).max() < 0.3                              # half a headband step (0.24 uV) + half an EDF step, on every channel


def test_losses_are_counted_and_never_joined_or_filled(tmp_path):
    edf, name, f = build(pieces(120, lost=(640, 641, (1000, 2))), T0)
    assert f['lost'] == 3 and f['seconds'] == 73 and f['start'].startswith('2026-12-11T02:30:46.9')            # from packet 1001 = 46.9 s
    assert '3 of 2560 Bluetooth packets were lost' in ' '.join(f['kind']['why'])
    x = signal(tmp_path, edf, name)[1]
    want = 100 * np.sin(2 * np.pi * 10 * (np.arange(x.shape[1]) + 1001 * 12) / 256)
    assert np.abs(x[0] - want).max() < 0.3                                                            # in phase: no sample moved
    # packets and pieces in any order, and a piece twice, give the same file
    p = pieces(120, lost=(640, 641, (1000, 2)))
    assert build([*reversed(p), p[3]], T0)[0] == edf


@pytest.mark.parametrize('made, says', [
    (dict(seconds=20), 'shorter than 30 seconds'), (dict(seconds=60, lost=(500, 900, 200)), 'Too much was lost'),
    (dict(seconds=60, clock=2), '128 samples a second')])
def test_what_cannot_be_measured_says_why(made, says):
    with pytest.raises(MuseLiveError, match=says):
        build(pieces(**made), T0)


def test_movement_and_bad_pieces():
    assert build(pieces(180, moving=True), T0)[2]['kind']['type'] == 'motor_imagery'
    assert build(pieces(180), T0)[2]['kind']['moving_share'] == 0
    good = pieces(5)[0]
    assert muse_live.check_piece(good) == good
    row = good['eeg'][0]
    for bad in (None, [], {}, {**good, 'eeg': []}, {**good, 'eeg': [row[:-1]]}, {**good, 'eeg': [[-1, *row[1:]]]}, {**good, 'eeg': [[0, 4, *row[2:]]]},
                {**good, 'eeg': [[0, 0, *[2048] * 12]]}, {**good, 'eeg': [[0, 0, *[0.5] * 12]]}, {**good, 'eeg': [[True, 0, *[1] * 12]]},
                {**good, 'eeg': [[muse_live.MAX_PACKETS, 0, *[0] * 12]]}, {**good, 'last': [0, float('nan')]}, {**good, 'acc': [[0, 1]]}):
        with pytest.raises(MuseLiveError):
            muse_live.check_piece(bad)


def athlete(c, name='SYNTHETIC Muse'):
    team = c.post('/api/v3/teams', json={'name': f'{name} team'}).json()['id']
    aid = c.post('/api/v3/athletes', json={'team_id': team, 'name': name}).json()['id']
    link = c.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P02', 'module_id': 'eeg', 'baselines': 2}], 'note': ''}).json()['link']
    return aid, link[link.index('/drop/'):]


def files(aid):
    with db() as con:
        return [dict(x) for x in con.execute('SELECT * FROM athlete_inbox WHERE athlete_id=? ORDER BY received_at', (aid,))]


def test_off_by_default(cli, monkeypatch):  # noqa: F811
    monkeypatch.delenv('ATLAS_MUSE_DIRECT', raising=False)
    drop = athlete(cli)[1]
    assert f'{drop}/muse' not in cli.get(drop).text
    assert cli.get(f'{drop}/muse').status_code == 404
    for path in ('start', 'x/0', 'x/finish'):
        assert cli.post(f'{drop}/muse/{path}', json={}).status_code == 404


def test_waiting_shows_a_button_that_does_nothing(cli, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_MUSE_DIRECT', 'waiting')
    drop = athlete(cli)[1]
    page = cli.get(drop).text
    part = page[page.index('id="muse"'):][:600]
    assert 'waiting for permission from Muse' in part and 'disabled' in part and f'{drop}/muse' not in page
    assert cli.get(f'{drop}/muse').status_code == 404
    for path in ('start', 'x/0', 'x/finish'):
        assert cli.post(f'{drop}/muse/{path}', json={}).status_code == 404


def test_pieces_become_one_file_for_the_right_athlete(cli, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_MUSE_DIRECT', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    (aid, drop), (other, drop2) = athlete(cli), athlete(cli, 'SYNTHETIC Other')
    front, page = cli.get(drop), cli.get(f'{drop}/muse')
    assert f'{drop}/muse"' in front.text and 'script-src' not in front.headers['content-security-policy'].replace("script-src 'self' 'wasm-unsafe-eval'", '')
    csp = page.headers['content-security-policy']
    assert "script-src 'self';" in csp and "connect-src 'self';" in csp and 'unsafe-eval' not in csp and "default-src 'none'" in csp
    rid = cli.post(f'{drop}/muse/start', json={}).json()['id']
    for n, p in enumerate(pieces(60, lost=(3,))):
        for _ in range(2):                                           # sent again after a lost answer
            assert cli.post(f'{drop}/muse/{rid}/{n}', json=p).json() == {'ended': None}
    assert cli.post(f'{drop2}/muse/{rid}/0', json=p).status_code == 404 and cli.post(f'{drop2}/muse/{rid}/finish', json={}).status_code == 404
    assert cli.post(f'{drop}/muse/{rid}/99', json={'eeg': 1}).status_code == 422
    assert cli.post(f'{drop}/muse/../{rid}/1', json=p).status_code >= 400 and cli.post(f'{drop}/muse/{rid}/99999', json=p).status_code == 422
    assert cli.post(f'{drop}/muse/{rid}/50', content=b' ' * (muse_live.PIECE_BYTES + 1)).status_code == 413
    done = cli.post(f'{drop}/muse/{rid}/finish', json={'reason': 'stop'}).json()
    assert done['ok'] and done['seconds'] == 59 and done['lost'] == 1 and 'P02' in done['where']
    assert cli.post(f'{drop}/muse/{rid}/finish', json={'reason': 'stop'}).json() == done              # asked twice, filed once
    assert cli.post(f'{drop}/muse/{rid}/70', json=p).json()['ended'] == done
    got = [x for x in files(aid) if x['pipeline_id'] == 'P02']
    assert [(x['filename'], x['source'], x['role']) for x in got] == [(done['name'], 'Muse headband', 'baseline')]
    assert files(other) == []
    home = Path(os.environ['NEUROBUDDY_DATA_DIR'])
    assert not list(home.rglob('_muse_live/*/*/p*.json')) and list(home.rglob(f'_muse_live/{aid}'))
    cli.delete(f'/api/v3/athletes/{aid}')
    assert not list(home.rglob(f'_muse_live/{aid}'))


def test_a_closed_tab_is_finished_later_and_only_once(cli, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_MUSE_DIRECT', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    aid, drop = athlete(cli)
    rid = cli.post(f'{drop}/muse/start', json={}).json()['id']
    for n, p in enumerate(pieces(60)[:10]):                          # 50 s arrived, then nothing more
        cli.post(f'{drop}/muse/{rid}/{n}', json=p)
    empty = cli.post(f'{drop}/muse/start', json={}).json()['id']
    sweep = cli.app.state.atlas_muse.sweep
    sweep()
    assert files(aid) == []                                          # still recording as far as the Atlas knows
    for _ in range(2):
        sweep(time.time() + muse_live.IDLE_S + 60)
    assert len([x for x in files(aid) if x['pipeline_id'] == 'P02']) == 1
    done = cli.post(f'{drop}/muse/{rid}/finish', json={'reason': 'stop'}).json()
    assert done['seconds'] == 50 and done['reason'] == 'closed'
    assert 'No EEG arrived' in cli.post(f'{drop}/muse/{empty}/finish', json={}).json()['error']
    sweep(time.time() + 8 * 86400)
    assert cli.post(f'{drop}/muse/{rid}/finish', json={}).status_code == 404


def _playwright():
    if not shutil.which('node'):
        return False
    return subprocess.run(['node', '-e', "require('playwright')"], capture_output=True).returncode == 0


@pytest.mark.skipif(not _playwright(), reason='needs Node with Playwright and Chromium')
def test_in_a_real_browser(cli, monkeypatch):  # noqa: F811
    """Connect, Record, Stop as the athlete presses them. The headband is simulated at the Bluetooth level, 40 times faster than real
    time on a clock that runs as fast; its counter passes 65,535, packets are lost, one answer of the server is lost, and in the
    second and third recording the headband goes away and the tab is closed."""
    import uvicorn
    monkeypatch.setenv('ATLAS_MUSE_DIRECT', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE_WAIT_S', '0')
    aid, drop = athlete(cli)
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(cli.app, host='127.0.0.1', port=port, log_level='error', lifespan='off'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.05)
        run = subprocess.run(['node', str(Path(__file__).with_name('muse_browser.js')), f'http://127.0.0.1:{port}{drop}', *filter(None, [os.environ.get('MUSE_SHOT')])],
                             capture_output=True, text=True, timeout=180)
        assert run.returncode == 0, run.stdout + run.stderr
        out = json.loads(run.stdout.strip().splitlines()[-1])
        assert out['errors'] == [] and out['unsupported'].startswith('This browser cannot connect')
        assert 'Muse S Athena' not in out['first'] and out['first'].startswith('Done.') and '% was lost' in out['first'], out
        assert out['second'].startswith('The headband disconnected, so the recording stopped. Done.'), out
        cli.app.state.atlas_muse.sweep(time.time() + muse_live.IDLE_S + 60)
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
        # the microvolts the simulated headband sent are the microvolts on file
        edf = next(p for p in Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('*.edf') if p.stat().st_size)
        x = load_eeg(discover(edf.parent)[0]).get_data() * 1e6
        for ch, amp in enumerate(AMP):
            spec = np.abs(np.fft.rfft(x[ch, :30 * 256])) * 2 / (30 * 256)
            assert spec.argmax() / 30 == pytest.approx(10, abs=0.01) and spec.max() == pytest.approx(amp, rel=0.01)
    finally:
        server.should_exit = True
        thread.join(10)
