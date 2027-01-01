"""IDUN Guardian earbuds (owner 2027-01-01): the athlete pastes a key once, finished recordings go into P02 EEG by themselves.
SYNTHETIC recordings and a simulated IDUN server only."""
import datetime as dt
import io
import json
import time

import httpx
import numpy as np
import pytest

from backend.atlas.connectors import demo, idun
from backend.atlas.connectors.base import ConnectorError, TokenSet
from backend.atlas.connectors.mindmonitor import MindMonitorError
from neurobuddy_v2.intake import discover, load_eeg
from test_atlas_api import cli  # noqa: F401
from test_connector_autosync import _demo_env, db  # noqa: F401

NAME = 'IDUN 2026-12-11 02-30-00 UTC.csv'
T0 = dt.datetime(2026, 12, 11, 2, 30, tzinfo=dt.timezone.utc).timestamp()      # still 10 December in New York
KEY = 'SYNTHETIC-key-0123456789'


def edf(data, name=NAME, tz=None):
    return idun.to_edf(name, io.BytesIO(data), tz)


# ------------------------------------------------------------------ the file
def test_known_answers(tmp_path):
    data = demo.idun_csv(T0, 60)
    out, name, f = edf(data, tz='America/New_York')
    assert name == 'IDUN 2026-12-11 02-30-00 UTC_task-unspecified_eeg.edf'
    assert (f['fs_hz'], f['seconds'], f['start'], f['gaps'], f['kind']['parts']) == (250, 60, '2026-12-10T21:30:00', 0, ['P02/eeg'])
    (tmp_path / name).write_bytes(out)
    raw = load_eeg(discover(tmp_path)[0])
    assert raw.info['sfreq'] == 250 and len(raw.ch_names) == 1
    x = raw.get_data()[0] * 1e6
    sent = np.array([float(r.split(',')[1]) for r in data.decode().splitlines()[1:]])
    assert len(x) == len(sent) and np.abs(x - sent).max() < 0.05                # microvolts in, the same microvolts out
    spec = np.abs(np.fft.rfft(x)) / (len(x) / 2)
    k = spec.argmax()
    assert np.fft.rfftfreq(len(x), 1 / 250)[k] == pytest.approx(10, abs=0.02) and spec[k] == pytest.approx(20, abs=0.3)


def test_a_large_offset_is_not_clipped(tmp_path):
    rows = demo.idun_csv(T0, 40).decode().splitlines()
    data = '\n'.join([rows[0]] + [f'{r.split(",")[0]},{float(r.split(",")[1]) + 9000:.3f}' for r in rows[1:]]).encode()
    out, name, _ = edf(data)
    (tmp_path / name).write_bytes(out)
    x = load_eeg(discover(tmp_path)[0]).get_data()[0] * 1e6
    sent = np.array([float(r.split(',')[1]) for r in data.decode().splitlines()[1:]])
    assert np.abs(x - sent).max() < 0.2


def test_gaps_and_empty_values_are_never_joined_or_filled():
    f = edf(demo.idun_csv(T0, 120, lost=(400, 1000)))[2]                         # one packet lost at 32 s and one at 80 s
    assert f['gaps'] == 2 and f['seconds'] == 47 and '47 s of 119 s' in ' '.join(f['kind']['why'])
    rows = demo.idun_csv(T0, 90).decode().splitlines()
    rows[10001] = rows[10001].split(',')[0] + ','                                # an empty value 40 s in
    f = edf('\n'.join(rows).encode())[2]
    assert f['seconds'] == 49 and f['start'] == '2026-12-11T02:30:40.004000'
    with pytest.raises(MindMonitorError, match='no stretch of 30 seconds'):
        edf(demo.idun_csv(T0, 60, lost=(300, 600)))


def test_files_that_cannot_be_measured_say_why():
    good = demo.idun_csv(T0, 60)
    for data, says in ((demo.idun_csv(T0, 20), 'shorter than 30'), (demo.idun_csv(T0, 60, fs=200), '200 samples'),
                       (demo.idun_csv(5000.0, 60), 'no time of day'), (b'', 'columns'), (b'<html>no</html>', 'columns'),
                       (good.replace(b'ch1', b'acc_x'), 'columns'), (good + b'x,y\n', 'columns')):
        with pytest.raises(MindMonitorError, match=says):
            edf(data)
    rows = good.decode().splitlines()
    for scale in (1e-6, 1e4):                                                    # volts, or raw counts
        with pytest.raises(MindMonitorError, match='not microvolts'):
            edf('\n'.join([rows[0]] + [f'{r.split(",")[0]},{float(r.split(",")[1]) * scale:.9f}' for r in rows[1:]]).encode())


def test_sleep_is_taken_from_idun():
    f = edf(demo.idun_csv(T0, 40), 'IDUN x sleep.csv')
    assert f[1].endswith('_task-sleep_eeg.edf') and f[2]['kind']['type'] == 'sleep' and f[2]['kind']['parts'] == ['P02/eeg']


# ------------------------------------------------------------------ IDUN's server
class Server:
    """Answers like api.idun.cloud, as far as IDUN's SDKs show it, and remembers every request."""

    def __init__(self, who='SYNTHETIC-A', key=KEY):
        self.who, self.key, self.items, self.files, self.seen, self.page, self.link = who, key, [], {}, [], 2, 'https://files.invalid/'

    def add(self, when, status='COMPLETED', data=None, **more):
        rid = int(when * 1000)
        self.items.append({'recordingId': rid, 'status': status, **more})
        self.files[rid] = data if data is not None else demo.idun_csv(when, 60, seed=str(rid))
        return rid

    def __call__(self, req):
        self.seen.append(req)
        if req.url.host == 'files.invalid':
            return httpx.Response(200, content=self.files[int(req.url.path[1:])])
        if req.headers.get('authorization') != self.key:
            return httpx.Response(401, json={})
        p = req.url.path
        if p == '/api/user-info':
            return httpx.Response(200, json={'idun_id': self.who})
        if p == '/api/recording':
            a = int(req.url.params.get('lastEvaluatedKey') or 0)
            b = a + self.page
            return httpx.Response(200, json={'items': self.items[a:b], 'lastEvaluatedKey': str(b) if b < len(self.items) else None})
        return httpx.Response(200, json={'url': self.link + p.split('/')[3]})


@pytest.fixture()
def server(monkeypatch):
    s = Server()
    monkeypatch.setattr(idun.Idun, 'http', lambda self: httpx.Client(transport=httpx.MockTransport(s)))
    return s


def test_lists_every_page_and_only_finished_recordings(server):
    now = time.time()
    t = idun.Idun().exchange_code(f' {KEY}\n', '', None)
    assert (t.access_token, t.user_id) == (KEY, 'SYNTHETIC-A')
    ids = [server.add(now - d * 86400) for d in (1, 2, 3, 4, 29)]
    server.add(now - 40 * 86400)                                                # before the 30 days
    for status in ('ONGOING', 'PROCESSING', 'FAILED', 'NOT_STARTED'):
        server.add(now - 3600, status)
    sleep = server.add(now - 7200, metadata={'experimentName': 'sleep'})
    got = idun.Idun().list_files(t)
    assert [f['id'] for f in got] == [str(i) for i in (*reversed(ids), sleep)]   # oldest first
    assert got[-1]['name'].endswith(' UTC sleep.csv')
    asked = [r for r in server.seen if r.url.path == '/api/recording']
    assert all(r.url.params['status'] == 'COMPLETED' and r.url.host == 'api.idun.cloud' for r in asked) and len(asked) == 6


def test_the_key_never_goes_to_the_download_link(server):
    rid = server.add(time.time() - 600)
    fh = io.BytesIO()
    idun.Idun().download(TokenSet(KEY), str(rid), fh)
    assert fh.getvalue() == server.files[rid]
    last = server.seen[-1]
    assert last.url.host == 'files.invalid' and KEY not in str(last.url) and KEY not in str(last.headers)
    server.link = 'http://files.invalid/'
    with pytest.raises(ConnectorError, match='not secure'):
        idun.Idun().download(TokenSet(KEY), str(rid), io.BytesIO())


# ------------------------------------------------------------------ the athlete's page
def athlete(c, name):
    team = c.post('/api/v3/teams', json={'name': f'IDUN {name} (SYNTHETIC)'}).json()['id']
    aid = c.post('/api/v3/athletes', json={'team_id': team, 'name': f'SYNTHETIC {name}'}).json()['id']
    link = c.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P02', 'module_id': 'eeg', 'baselines': 2}], 'note': ''}).json()['link']
    return aid, link[link.index('/drop/'):]


@pytest.fixture()
def real(monkeypatch, server):
    """Not the demo: the same path as with a real account, against the simulated server."""
    monkeypatch.delenv('ATLAS_CONNECTORS_DEMO')
    monkeypatch.setenv('ATLAS_IDUN', '1')
    return server


def test_off_unless_the_server_switches_it_on(cli, monkeypatch):  # noqa: F811
    monkeypatch.delenv('ATLAS_CONNECTORS_DEMO')
    _, drop = athlete(cli, 'Off')
    assert 'app-idun' not in cli.get(drop).text
    assert cli.get(f'{drop}/apps/idun').status_code == 409
    assert cli.post(f'{drop}/apps/idun/key', data={'key': KEY}, follow_redirects=False).status_code == 303
    with db() as con:
        assert con.execute("SELECT COUNT(*) FROM connector_accounts WHERE provider='idun'").fetchone()[0] == 0


def test_a_wrong_key_connects_nothing_and_is_never_shown(cli, real):  # noqa: F811
    aid, drop = athlete(cli, 'Wrong key')
    page = cli.get(f'{drop}/apps/idun')
    assert page.status_code == 200 and 'type="password"' in page.text and "form-action 'self'" in page.headers['content-security-policy']
    for bad in ('SYNTHETIC-not-the-key', 'short', 'two words here', 'line\nbreak-in-key', ''):
        r = cli.post(f'{drop}/apps/idun/key', data={'key': bad})
        assert r.status_code == (502 if bad else 400) and (not bad or bad not in r.text)
    assert cli.get(f'/api/v3/connectors/athletes/{aid}').json()['accounts'] == []
    assert cli.get(f'/api/v3/connectors/idun/callback?code={KEY}&state=x').status_code == 404


def test_one_account_belongs_to_one_athlete_and_the_key_is_sealed(cli, real):  # noqa: F811
    aid, drop = athlete(cli, 'First')
    r = cli.post(f'{drop}/apps/idun/key', data={'key': KEY})
    assert r.status_code == 200 and f'{drop}#apps' in r.text
    other, drop2 = athlete(cli, 'Second')
    assert cli.post(f'{drop2}/apps/idun/key', data={'key': KEY}).status_code == 409
    assert cli.get(f'/api/v3/connectors/athletes/{other}').json()['accounts'] == []
    with db() as con:
        assert KEY not in '\n'.join(con.iterdump())
    assert KEY not in cli.get(drop).text and KEY not in cli.get(f'/api/v3/connectors/athletes/{aid}').text
    assert cli.post(f'{drop}/apps/idun/disconnect', follow_redirects=False).status_code == 303
    with db() as con:
        assert con.execute("SELECT COUNT(*) FROM connector_accounts WHERE provider='idun'").fetchone()[0] == 0


def note(aid):
    with db() as con:
        return json.loads(con.execute("SELECT last_sync_note FROM connector_accounts WHERE provider='idun' AND athlete_id=?", (aid,)).fetchone()[0])


def test_from_a_recording_in_idun_to_a_finished_report_without_a_press(cli, real, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    monkeypatch.setenv('ATLAS_AUTO_FILE_WAIT_S', '0')
    aid, drop = athlete(cli, 'Ear')
    now = time.time()
    real.add(now - 3 * 86400)
    assert cli.post(f'{drop}/apps/idun/key', data={'key': KEY}).status_code == 200
    with db() as con:
        acc = con.execute("SELECT id FROM connector_accounts WHERE provider='idun'").fetchone()[0]

    def check():                                     # what the hourly check does
        with db() as con:
            con.execute('UPDATE connector_accounts SET last_sync_at=NULL WHERE id=?', (acc,))
        assert cli.post(f'/api/v3/connectors/athletes/{aid}/idun/sync').status_code == 200
        return note(aid)
    until = time.time() + 20
    while time.time() < until and real.files and not any(r.url.host == 'files.invalid' for r in real.seen):
        time.sleep(0.1)
    real.add(now - 2 * 86400)
    open_one = real.add(now - 86400, 'ONGOING')
    assert check()['errors'] == []
    next(x for x in real.items if x['recordingId'] == open_one)['status'] = 'COMPLETED'
    assert check()['new'] == {'file': 1}             # taken when it is finished
    assert check()['new'] == {}                      # and only once
    got = [r.url.path for r in real.seen if r.url.host == 'files.invalid']
    assert len(got) == len(set(got)) == 3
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


def test_a_bad_recording_is_named_and_a_lost_key_says_what_to_do(cli, real):  # noqa: F811
    aid, drop = athlete(cli, 'Problems')
    real.add(time.time() - 3600, data=demo.idun_csv(time.time() - 3600, 10))
    cli.post(f'{drop}/apps/idun/key', data={'key': KEY})
    assert 'shorter than 30 seconds' in note(aid)['errors'][0] and 'shorter than 30 seconds' in cli.get(drop).text
    real.key = 'SYNTHETIC-deleted'
    with db() as con:
        con.execute('UPDATE connector_accounts SET last_sync_at=NULL')
    cli.post(f'/api/v3/connectors/athletes/{aid}/idun/sync')
    assert 'Make a new API key' in note(aid)['errors'][0]


def test_the_demo_account_sends_its_recordings(cli):  # noqa: F811
    aid, drop = athlete(cli, 'Demo')
    assert 'app-idun' in cli.get(drop).text and f'{drop}/apps/idun"' in cli.get(drop).text
    assert cli.get(f'{drop}/apps/idun/go', follow_redirects=False).headers['location'] == f'{drop}/apps/idun'
    assert cli.post(f'{drop}/apps/idun/key', data={'key': KEY}).status_code == 200
    assert note(aid)['new'] == {'file': 3} and note(aid)['errors'] == []
