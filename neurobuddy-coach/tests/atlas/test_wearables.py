"""Wearable gateway: 72-device registry, originals, normalization, consent, sharing, phone, H10 stream, Strava limits.
Every record here is SYNTHETIC (generated files, demo provider answers, a simulated strap). No real device or account."""
import datetime as dt
import gzip
import hashlib
import io
import json
import re
import zipfile

import pytest

from backend.atlas.connectors import base, canonical, device_registry, gateway, recordings, strava, synthetic_exports as se, vault
from backend.atlas.connectors.registry import CONNECTORS, PROVIDERS

from test_atlas_api import cli  # noqa: F401
from test_connectors import _athlete, _connect, _db, _demo_env, dcli  # noqa: F401

START = dt.datetime(2026, 12, 1, 7, 0, tzinfo=dt.timezone.utc)
API = '/api/v3/connectors'


def ride(n=60, skip=(), **kw):
    rows = [{'t': i, 'hr': 140 + i % 3, 'power': 200, 'cadence': 85, 'distance': i * 3.0} for i in range(n) if i not in skip]
    return se.fit_recording(START, rows, utc_offset_s=3600, **kw)


def upload(c, aid, data, name='SYNTHETIC_ride.fit'):
    return c.post(f'{API}/athletes/{aid}/exports', files={'upload': (name, data)}, data={'tz': 'Europe/Lisbon'})


def page_of(c, aid):
    """The athlete's own page (PIN set, as the athlete would)."""
    link = c.post(f'{API}/droplinks/{aid}', json={}).json()['link']
    drop = '/drop/' + link.rsplit('/drop/', 1)[1]
    return drop


def share(c, aid, *domains, allow=True):
    """What the athlete's page does when they press Share."""
    con = _db(c)
    for d in domains:
        con.execute('INSERT INTO connector_consents VALUES(hex(randomblob(16)),?,?,?,?,?,?,?,?)',
                    (aid, '*', d, 'share_coach', int(allow), 'test', 't', dt.datetime.now(dt.timezone.utc).isoformat()))
    con.commit()


def values(c, aid, **q):
    return c.get(f'{API}/athletes/{aid}/measurements', params=q).json()


# ---------------------------------------------------------------- registry
def test_registry_holds_all_72_rows_as_written(cli):  # noqa: F811
    doc = device_registry.load()
    assert [d['row'] for d in doc['devices']] == list(range(1, 73)) and len({d['device_id'] for d in doc['devices']}) == 72
    for d in doc['devices']:
        assert set(d['original']) == set(doc['columns']) and d['original']['Model'] == d['model']
        assert d['manufacturer'] and d['category'] and d['recommended_connection'] and d['priority'] and d['evidence']
        assert d['implementation_status'] in base.STATUSES and not d['unmapped_measures']
        # documentation evidence is never presented as an implementation
        assert d['connector_coded'] or d['implementation_status'] == 'Research-listed'
        assert not d['connector_coded'] or d['connector_id'] in CONNECTORS or d['connector_id'] == 'eeg_file'
        assert d['implementation_status'] not in ('Sandbox tested', 'Device tested', 'Production ready')
    body = cli.get(f'{API}/devices').json()
    assert body['total'] == len(body['devices']) == 72 and sum(body['by_status'].values()) == 72
    assert [d['row'] for d in cli.get(f'{API}/devices?priority=1').json()['devices']] == [1, 2, 3, 6, 8, 16]
    one = cli.get(f'{API}/devices/{body["devices"][0]["device_id"]}').json()
    assert one['original']['Manufacturer'] == 'Garmin' and one['connector']['operations']['historical_sync']['supported'] is False
    assert cli.get(f'{API}/devices/nope').status_code == 404


def test_every_connector_declares_every_operation(cli):  # noqa: F811
    body = cli.get(f'{API}/registry').json()
    assert {c['id'] for c in body['connectors']} == set(CONNECTORS)
    for c in body['connectors']:
        assert set(c['operations']) == set(base.OPERATIONS) and c['status'] in base.STATUSES and c['waiting_for']
        assert all(o['supported'] or o['why'] for o in c['operations'].values())
        assert c['authentication'] and c['sync'] and isinstance(c['raw_signals'], list) and [d['row'] for d in c['devices']] == c['device_rows']
        assert c['status'] in ('In development', 'Degraded / suspended')          # nothing was tested on a sandbox or a device
    assert [c['id'] for c in body['connectors'] if c['operations']['live_streaming']['supported']] == ['polar_h10', 'polar_sense', 'movesense']


def test_a_real_device_is_linked_to_its_row_only_by_product_or_model():
    m = device_registry.match
    assert m(base.Device('garmin fr965', product='fr965')) == 1 and m(base.Device('x', product='fenix8')) == 2
    assert m(base.Device('Polar H10')) == 16 and m(base.Device("Ann's Apple Watch", hardware='Watch7,5')) == 3
    assert m(base.Device('my watch')) is None and m(base.Device('garmin fr255', product='fr255')) is None


# ---------------------------------------------------------------- units and known answers
def test_unit_conversion_known_answers():
    c = canonical.convert
    assert c(72500, 'g', 'kg') == 72.5 and c(36, 'km/h', 'm/s') == pytest.approx(10) and c(1.5, 'mV', 'uV') == 1500
    assert c(98.6, 'F', 'degC') == pytest.approx(37.0) and c(100, 'lb', 'kg') == pytest.approx(45.359237) and c(0.97, 'fraction', '%') == 97
    assert c(5.5, 'mmol/L', 'mg/dL') == pytest.approx(99.0858) and c(9.80665, 'm/s2', 'g') == pytest.approx(1) and c(6.5, 'cm', 'mm') == 65
    with pytest.raises(canonical.UnitError):
        c(5, 'mmol/L', 'kg')
    assert canonical.iso_seconds('PT1H2M3.5S') == 3723.5 and canonical.iso_seconds('rubbish') is None


def test_missing_is_never_zero_and_impossible_is_rejected_not_hidden():
    from backend.atlas.connectors.registry import get
    item = get('polar')._recharge({'date': '2026-12-01', 'heart_rate_variability_avg': 61, 'heart_rate_avg': None})
    got = {v.metric: v for v in canonical.values_of('polar', item)}
    assert set(got) == {'hrv.rmssd'} and got['hrv.rmssd'].value == 61
    bad = canonical.standardize(canonical.Value('heart_rate', 'hr', 400, 'bpm'))
    assert bad.quality == 'rejected' and bad.value == 400 and 'outside' in bad.flags[0]


def test_gaps_known_answer():
    assert gateway.find_gaps([0, 1000, 2000, 5000, 6000]) == [{'after_ms': 2000, 'until_ms': 5000, 'missing': 2}]
    assert gateway.find_gaps([0, 10, 20], 10) == [] and gateway.find_gaps([5]) == []


# ---------------------------------------------------------------- sealed files
def test_sealed_file_round_trip_and_tamper(tmp_path, monkeypatch):
    vault.init(tmp_path)
    monkeypatch.setattr(vault, 'FILE_BLOCK', 1000)
    for data in (b'', b'x' * 999, b'y' * 1000, bytes(range(256)) * 20):
        p = tmp_path / 'f.sealed'
        assert vault.seal_file(io.BytesIO(data), p, 'a') == len(data) and vault.read_file(p, 'a') == data
        assert not data or data[:50] not in p.read_bytes()
    raw = p.read_bytes()
    with pytest.raises(Exception):
        vault.read_file(p, 'other')
    one = 13 + 4 + 1016
    for broken in (raw[:one], raw[:13] + raw[one:], raw[:-1] + bytes([raw[-1] ^ 1]), raw[:13]):        # cut, first block removed, changed, empty
        p.write_bytes(broken)
        with pytest.raises(Exception):
            vault.read_file(p, 'a')


# ---------------------------------------------------------------- files: Garmin, COROS, Polar, TCX, GPX
@pytest.mark.parametrize('maker,product,connector,row', [(1, 4315, 'garmin', 1), (1, 4536, 'garmin', 2), (1, 4426, 'garmin', 2), (294, 1, 'coros', None),
                                                         (123, 1, 'polar', None), (23, 1, 'activity_file', None)])
def test_fit_goes_to_the_connector_of_its_maker(maker, product, connector, row):
    f = recordings.read(ride(maker=maker, product=product), 'SYNTHETIC.fit', True)
    assert f.connector == connector and device_registry.match(f.device) == row and f.device.key.endswith(':3999000001')


def test_file_keeps_original_samples_gaps_and_device(cli):  # noqa: F811
    aid, data = _athlete(cli), ride(skip=(20, 21), rr_s=[0.8, 0.81, 0.79], strap=(1, 4130, 777))
    assert upload(cli, aid, data).status_code == 201
    share(cli, aid, 'performance', 'biomedical')
    got = {m['metric']: m for m in values(cli, aid)['measurements']}
    assert got['heart_rate.mean']['value'] == 141 and got['heart_rate.mean']['source'] == {'metric': 'session.avg_heart_rate', 'value': '141', 'unit': 'bpm'}
    assert got['activity.distance']['value'] == 177.0 and got['activity.duration']['value'] == 59 and got['activity.duration']['measured_at'] == START.isoformat()
    o = cli.get(f'{API}/athletes/{aid}/wearables').json()
    assert {(d['registry_row'], d['identified']) for d in o['devices']} == {(1, 1), (18, 1)}
    # the original comes back byte for byte, and is not readable on disk or in the database
    orig = cli.get(f'{API}/athletes/{aid}/originals').json()['originals'][0]
    back = cli.get(f'{API}/athletes/{aid}/originals/{orig["id"]}')
    assert back.content == data and orig['sha256'] == hashlib.sha256(data).hexdigest()
    assert data.hex()[:200] not in _db(cli).execute('SELECT body FROM connector_originals').fetchone()['body']
    sig = {s['metric']: s for s in cli.get(f'{API}/athletes/{aid}/signals').json()['signals']}
    assert sig['heart_rate']['samples'] == 58 and sig['heart_rate']['gaps'] == [{'after_ms': 19000, 'until_ms': 22000, 'missing': 2}]
    csv = cli.get(f'{API}/athletes/{aid}/signals/{sig["heart_rate"]["id"]}').text.splitlines()
    assert 't_ms,heart_rate' in csv and '19000,141' in csv and not any(x.startswith(('20000,', '21000,')) for x in csv) and 'SYNTHETIC' in csv[0]
    rr = cli.get(f'{API}/athletes/{aid}/signals/{sig["rr_interval"]["id"]}').text.splitlines()
    assert rr[-4:] == ['rr_ms', '800', '810', '790']


def test_same_file_twice_is_stored_once(cli):  # noqa: F811
    aid = _athlete(cli)
    for _ in range(2):
        assert upload(cli, aid, ride()).status_code == 201
    con = _db(cli)
    assert [con.execute(f'SELECT COUNT(*) FROM connector_{t}').fetchone()[0] for t in ('originals', 'sessions')] == [1, 1]
    n = con.execute('SELECT COUNT(*) FROM connector_measurements').fetchone()[0]
    assert n == con.execute('SELECT COUNT(DISTINCT metric) FROM connector_measurements').fetchone()[0]
    assert json.loads(con.execute('SELECT counts FROM connector_sync_runs ORDER BY started_at DESC, rowid DESC').fetchone()[0])['duplicates'] == 1


def test_broken_file_goes_to_quarantine_with_a_reason(cli):  # noqa: F811
    aid, data = _athlete(cli), bytearray(ride())
    data[60] ^= 0xFF                       # the checksum no longer fits
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('good.fit', ride(maker=294, product=1))
        z.writestr('bad.fit', bytes(data))
    assert upload(cli, aid, buf.getvalue(), 'SYNTHETIC_two.zip').status_code == 201
    o = cli.get(f'{API}/athletes/{aid}/wearables').json()
    assert [q['name'] for q in o['quarantine']] == ['bad.fit'] and 'FIT' in o['quarantine'][0]['reason']
    assert {c['connector_id'] for c in o['counts']} == {'coros'}
    assert upload(cli, aid, b'not a recording', 'x.fit').status_code == 422
    assert len(cli.get(f'{API}/athletes/{aid}/wearables').json()['quarantine']) == 2


def test_tcx_and_gpx_samples(cli):  # noqa: F811
    pt = lambda i: f'<Trackpoint><Time>2026-12-01T07:00:0{i}Z</Time><DistanceMeters>{i * 3}</DistanceMeters><HeartRateBpm><Value>{120 + i}</Value></HeartRateBpm></Trackpoint>'  # noqa: E731
    tcx = ('<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"><Activities><Activity Sport="Running"><Id>2026-12-01T07:00:00Z</Id>'
           '<Lap StartTime="2026-12-01T07:00:00Z"><TotalTimeSeconds>5</TotalTimeSeconds><DistanceMeters>15</DistanceMeters><Track>'
           + ''.join(map(pt, range(6))) + '</Track></Lap></Activity></Activities></TrainingCenterDatabase>').encode()
    f = recordings.read(gzip.compress(tcx), 'SYNTHETIC.tcx.gz', True)
    r = f.recordings[0]
    assert {v.metric: v.value for v in r.values} == {'activity.duration': 5, 'activity.distance': 15}
    assert next(s for s in r.series if s.metric == 'heart_rate').values == [120, 121, 122, 123, 124, 125]
    gpx = ('<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><type>running</type><trkseg>'
           + ''.join(f'<trkpt lat="38.7{i}" lon="-9.1"><ele>10</ele><time>2026-12-01T07:00:0{i}Z</time></trkpt>' for i in range(3)) + '</trkseg></trk></gpx>').encode()
    r = recordings.read(gpx, 'SYNTHETIC.gpx', True).recordings[0]
    assert r.values == [] and next(s for s in r.series if s.metric == 'position.latitude').values == [38.7, 38.71, 38.72]      # no totals are made up


# ---------------------------------------------------------------- provider connections
def test_sync_records_with_original_units_and_only_once(dcli):  # noqa: F811
    aid = _athlete(dcli)
    _connect(dcli, aid, 'garmin')
    share(dcli, aid, 'performance', 'biomedical')
    mass = values(dcli, aid, metric='body.mass')['measurements']
    assert mass and all(m['unit'] == 'kg' and m['source']['unit'] == 'g' and float(m['source']['value']) / 1000 == pytest.approx(m['value']) for m in mass)
    before = _db(dcli).execute('SELECT COUNT(*) FROM connector_measurements').fetchone()[0]
    con = _db(dcli)
    con.execute('UPDATE connector_accounts SET last_sync_at=NULL')
    con.commit()
    assert dcli.post(f'{API}/athletes/{aid}/garmin/sync').status_code == 200
    con = _db(dcli)
    assert con.execute('SELECT COUNT(*) FROM connector_measurements').fetchone()[0] == before
    assert con.execute("SELECT status FROM connector_sync_runs ORDER BY started_at DESC, rowid DESC").fetchone()[0] == 'ok'
    h = dcli.get(f'{API}/athletes/{aid}/garmin/health').json()
    assert h['connected'] and h['test']['ok'] is True and h['runs']
    assert dcli.post(f'{API}/athletes/{aid}/garmin/history', json={'start': '2026-11-01', 'end': '2026-11-30'}).status_code == 422       # push only


def test_a_corrected_record_supersedes_and_the_older_value_stays(dcli):  # noqa: F811
    from backend.atlas.connectors.registry import get
    aid = _athlete(dcli)
    con = _db(dcli)
    root = next(iter(con.execute('PRAGMA database_list')))['file']
    import threading
    from pathlib import Path
    gw = gateway.Gateway(database=lambda: _db(dcli), lock=threading.RLock(), now=lambda: dt.datetime.now(dt.timezone.utc).isoformat(), root=Path(root).parent)
    p = get('garmin')
    gw.set_consent(aid, 'garmin', ['biomedical', 'performance'], 'collect', True, 'test')
    rec = {'summaryId': 'w1', 'weightInGrams': 70000, 'measurementTimeInSeconds': 1764572400, 'measurementTimeOffsetInSeconds': 0}
    assert gw.take_items(aid, p, None, [p._weight(rec)])['measurements'] == 1
    assert gw.take_items(aid, p, None, [p._weight(rec)]) == {'duplicates': 1}
    assert gw.take_items(aid, p, None, [p._weight({**rec, 'weightInGrams': 71000})])['measurements'] == 1
    rows = _db(dcli).execute("SELECT value, superseded_at IS NOT NULL AS old FROM connector_measurements WHERE metric='body.mass' ORDER BY value").fetchall()
    assert [tuple(r) for r in rows] == [(70.0, 1), (71.0, 0)]
    assert _db(dcli).execute('SELECT COUNT(*) FROM connector_originals').fetchone()[0] == 2
    oid = _db(dcli).execute('SELECT id FROM connector_originals ORDER BY rowid DESC').fetchone()[0]
    assert gw.reprocess(aid, oid, p)['measurements'] == 0            # the same rules give the same values


def test_one_workout_from_two_sources_counts_once(dcli):  # noqa: F811
    from backend.atlas.connectors.registry import get
    import threading
    from pathlib import Path
    aid = _athlete(dcli)
    root = next(iter(_db(dcli).execute('PRAGMA database_list')))['file']
    gw = gateway.Gateway(database=lambda: _db(dcli), lock=threading.RLock(), now=lambda: dt.datetime.now(dt.timezone.utc).isoformat(), root=Path(root).parent)
    p = get('polar')
    gw.set_consent(aid, 'polar', ['biomedical', 'performance'], 'collect', True, 'test')
    x = {'id': 'E1', 'start_time': '2026-12-01T08:00:20', 'start_time_utc_offset': 60, 'duration': 'PT1M', 'distance': 180.0, 'sport': 'RUNNING',
         'heart_rate': {'average': 139, 'maximum': 150}, 'device': 'Polar Vantage V3', 'device_id': 'ABC', 'synthetic': True}
    gw.take_items(aid, p, None, [p._exercise(x)])
    assert upload(dcli, aid, ride()).status_code == 201            # the same minute, recorded by a Garmin watch
    share(dcli, aid, 'performance', 'biomedical')
    m = values(dcli, aid, metric='activity.distance')['measurements']
    assert [(v['connector_id'], v['also_from']) for v in m] == [('garmin', ['polar'])]                       # the full recording first
    assert len(values(dcli, aid, metric='activity.distance', every_source=True)['measurements']) == 2          # nothing was merged away
    assert dcli.put(f'{API}/athletes/{aid}/source-order', json={'domain': 'performance', 'connector_id': 'polar'}).status_code == 200
    assert values(dcli, aid, metric='activity.distance')['measurements'][0]['value'] == 180.0
    dev = next(d for d in gw.overview(aid)['devices'] if d['connector_id'] == 'polar')
    assert dev['registry_row'] == 8 and dev['identified'] == 1
    dur = next(v for v in values(dcli, aid, metric='activity.duration')['measurements'] if v['connector_id'] == 'polar')
    assert dur['value'] == 60 and dur['source'] == {'metric': 'duration', 'value': 'PT1M', 'unit': 'ISO 8601'} and dur['measured_at'] == '2026-12-01T07:00:20+00:00'


def test_backoff_and_rate_limit(dcli, monkeypatch):  # noqa: F811
    from backend.atlas.connectors.polar import Polar
    aid = _athlete(dcli)
    _connect(dcli, aid, 'polar')
    calls = []

    def limited(self, *a, **k):
        calls.append(1)
        raise base.RateLimited('Polar rate limit reached.', 900)
    monkeypatch.setattr(Polar, 'list_items', limited)
    con = _db(dcli)
    cursor = con.execute('SELECT last_sync_at FROM connector_accounts').fetchone()[0]
    con.execute("UPDATE connector_accounts SET last_sync_at='2026-12-20T00:00:00+00:00'")
    con.commit()
    assert cursor
    dcli.post(f'{API}/athletes/{aid}/polar/sync')
    assert len(calls) == 1                                          # the other kinds are not asked after a refusal
    assert 'waiting' in dcli.post(f'{API}/athletes/{aid}/polar/sync').json()['skipped'] and len(calls) == 1
    con = _db(dcli)
    assert con.execute('SELECT last_sync_at FROM connector_accounts').fetchone()[0].startswith('2026-12-20')       # the cursor did not move
    assert con.execute("SELECT status FROM connector_sync_runs ORDER BY started_at DESC, rowid DESC").fetchone()[0] == 'failed'
    st = dcli.get(f'{API}/status').json()
    assert st['connections'][0]['next_try_at'] and st['failed_last_24h'] == {'polar': 1}


def test_error_kinds_match_the_messages_the_connectors_write():
    import httpx
    p, kinds = PROVIDERS['polar'](), {}
    for code in (401, 403, 429, 500):
        with pytest.raises(base.ConnectorError) as e:
            p._check(httpx.Response(code), 'exercises')
        kinds[code] = base.error_kind(str(e.value))
    assert kinds == {401: 'sign_in', 403: 'sign_in', 429: 'rate_limit', 500: 'request'} and base.error_kind(None) == 'request'


def test_monitor_known_answers(cli):  # noqa: F811
    """Four finished runs, one skipped: 3 of 4 worked = 75 %; 2, 4, 6 and 8 seconds = median 5."""
    aid, con = _athlete(cli), _db(cli)
    now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    rows = [(2, 'ok', {'gateway': {'measurements': 5, 'duplicates': 1}, 'sleep': 9}, None), (4, 'partial', {'stored': 3, 'refused': 2}, 'Polar answered 500 for sleep.'),
            (6, 'ok', {'measurements': 1, 'signals': 1, 'rejected': 1}, None), (8, 'failed', {}, 'Polar rate limit reached while reading sleep.'),
            (99, 'skipped', {}, 'waiting')]
    for i, (secs, status, counts, err) in enumerate(rows):
        a = now + dt.timedelta(minutes=i)
        con.execute('INSERT INTO connector_sync_runs VALUES(?,?,?,?,?,?,?,?,?,?)', (f'r{i}', aid, 'polar', None, 'poll', a.isoformat(),
                                                                                (a + dt.timedelta(seconds=secs)).isoformat(), status, json.dumps(counts), err))
    con.commit()
    m, = cli.get(f'{API}/status').json()['monitor']
    assert (m['runs'], m['success_rate_pct'], m['median_seconds']) == (4, 75.0, 5.0)
    assert (m['records_stored'], m['records_rejected'], m['duplicates']) == (10, 3, 1)              # "sleep": 9 is the shelf count, not a stored record
    assert (m['rate_limits'], m['request_failures'], m['sign_in_failures']) == (1, 1, 0)
    assert m['last_success_at'] == (now + dt.timedelta(minutes=2, seconds=6)).isoformat()


def test_monitor_counts_missing_samples(cli):  # noqa: F811
    aid = _athlete(cli)
    upload(cli, aid, ride(100, skip=range(50, 60)))                   # 10 of 100 seconds are missing in every signal
    import time
    for _ in range(50):
        got = [m for m in cli.get(f'{API}/status').json()['monitor'] if m.get('missing_samples_pct') is not None]
        if got:
            break
        time.sleep(0.1)
    assert [m['missing_samples_pct'] for m in got] == [10.0]


def test_alerts_name_what_a_person_should_look_at(dcli):  # noqa: F811
    aid = _athlete(dcli)
    _connect(dcli, aid, 'polar')
    assert dcli.get(f'{API}/status').json()['alerts'] == []
    con = _db(dcli)
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=49)).isoformat()
    acc = con.execute('SELECT id FROM connector_accounts').fetchone()[0]
    con.execute('UPDATE connector_accounts SET last_sync_at=?', (old,))
    con.execute("INSERT OR REPLACE INTO connector_backoff VALUES(?,3,?,0)", (acc, old))
    con.commit()
    assert [a['kind'] for a in dcli.get(f'{API}/status').json()['alerts']] == ['repeated_failures', 'stale']
    con.execute("UPDATE connector_accounts SET status='expired'")
    con.commit()
    assert [a['kind'] for a in dcli.get(f'{API}/status').json()['alerts']] == ['sign_in_again', 'repeated_failures']


def test_suspended_connector_takes_nothing(dcli, monkeypatch):  # noqa: F811
    aid = _athlete(dcli)
    _connect(dcli, aid, 'polar')
    monkeypatch.setenv('ATLAS_CONNECTOR_SUSPEND', 'polar')
    con = _db(dcli)
    con.execute("UPDATE connector_accounts SET last_sync_at='2026-12-20T00:00:00+00:00'")
    con.commit()
    assert 'switched off' in dcli.post(f'{API}/athletes/{aid}/polar/sync').json()['skipped']
    rows = {d['row']: d['implementation_status'] for d in dcli.get(f'{API}/devices').json()['devices']}
    assert rows[8] == 'Degraded / suspended' and rows[1] == 'In development'


# ---------------------------------------------------------------- consent, sharing, deleting
def test_a_coach_sees_nothing_until_the_athlete_shares(cli):  # noqa: F811
    aid = _athlete(cli)
    upload(cli, aid, ride())
    v = values(cli, aid)
    assert v['measurements'] == [] and v['not_shared'] == ['performance', 'biomedical', 'neuro']
    assert cli.get(f'{API}/athletes/{aid}/originals').json() == {'originals': [], 'not_shared': 1}
    con = _db(cli)
    oid, gid = (con.execute(f'SELECT id FROM connector_{t}').fetchone()[0] for t in ('originals', 'signals'))
    assert cli.get(f'{API}/athletes/{aid}/originals/{oid}').status_code == cli.get(f'{API}/athletes/{aid}/signals/{gid}').status_code == 403
    share(cli, aid, 'performance')
    assert {m['domain'] for m in values(cli, aid)['measurements']} == {'performance'}
    assert cli.get(f'{API}/athletes/{aid}/originals/{oid}').status_code == 403          # it also holds heart rate
    share(cli, aid, 'performance', allow=False)
    assert values(cli, aid)['measurements'] == []
    other = _athlete(cli, 'SYNTHETIC other')
    share(cli, other, 'performance', 'biomedical')
    assert cli.get(f'{API}/athletes/{other}/originals/{oid}').status_code == cli.get(f'{API}/athletes/{other}/signals/{gid}').status_code == 404


def test_athlete_page_controls_storing_sharing_and_deleting(cli):  # noqa: F811
    aid = _athlete(cli)
    drop = page_of(cli, aid)
    go = lambda what, **f: cli.post(f'{drop}/wearables/{what}/set', data=f, follow_redirects=False)  # noqa: E731
    first = cli.get(f'{drop}/wearables')
    assert first.status_code == 200, first.text[:300]
    assert 'Your coach cannot see it' in first.text and '<script' not in first.text
    assert go('collect', domain='biomedical', allow='0').status_code == 303
    upload(cli, aid, ride())
    assert go('share', domain='performance', allow='1').status_code == 303
    assert {m['domain'] for m in values(cli, aid)['measurements']} == {'performance'}
    con = _db(cli)
    assert con.execute("SELECT COUNT(*) FROM connector_measurements WHERE domain='biomedical'").fetchone()[0] == 0
    assert con.execute('SELECT COUNT(*) FROM connector_originals').fetchone()[0] == 0        # the file holds heart rate, which may not be kept
    assert 'Deleted' in go('forget', connector='garmin').text
    assert _db(cli).execute('SELECT COUNT(*) FROM connector_measurements').fetchone()[0] == 0
    assert go('nonsense').status_code == 404


def test_deleting_the_athlete_removes_files_and_rows(cli):  # noqa: F811
    import os
    from pathlib import Path
    aid = _athlete(cli)
    upload(cli, aid, ride())
    files = list(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('*.sealed'))
    assert files
    assert cli.delete(f'/api/v3/athletes/{aid}').status_code == 200
    assert not any(f.exists() for f in files)
    con = _db(cli)
    assert all(con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] == 0 for t in gateway.TABLES)


# ---------------------------------------------------------------- phone
def pair(c, aid):
    drop = page_of(c, aid)
    code = re.search(r'([A-Z2-9]{4}-[A-Z2-9]{4})</b>', c.post(f'{drop}/wearables/phone/set', data={}).text).group(1)
    r = c.post(f'{API}/phone/pair', json={'code': code, 'label': 'SYNTHETIC phone'})
    assert r.status_code == 201, r.text
    assert c.post(f'{API}/phone/pair', json={'code': code}).status_code == 401          # works once
    return {'Authorization': f'Bearer {r.json()["key"]}'}


def apple(uuid, kind, start, secs=0, **kw):
    return {'uuid': uuid, 'type': kind, 'start': start.isoformat(), 'end': (start + dt.timedelta(seconds=secs)).isoformat(), 'utc_offset_min': 0,
            'device': {'name': 'SYNTHETIC Apple Watch', 'hardware': 'Watch7,5', 'manufacturer': 'Apple Inc.'}, **kw}


def test_apple_health_batches(cli):  # noqa: F811
    aid = _athlete(cli)
    key = pair(cli, aid)
    q = 'HKQuantityTypeIdentifier'
    batch = {'connector': 'applehealth', 'batch_id': 'batch-0001', 'synthetic': True, 'samples': [
        apple('hr-000001', q + 'HeartRate', START, value=62, unit='count/min'),
        apple('spo2-0001', q + 'OxygenSaturation', START, value=0.97, unit='fraction'),
        apple('spo2-0002', q + 'OxygenSaturation', START, value=0.97, unit='%'),
        apple('hrv-00001', q + 'HeartRateVariabilitySDNN', START, value=55.5, unit='ms'),
        apple('sleep-001', 'HKCategoryTypeIdentifierSleepAnalysis', START, 1800, category='asleepDeep'),
        apple('workout-1', 'HKWorkoutType', START, 3600, value=3500, distance_m=10000, label='running'),
        apple('odd-00001', q + 'BloodGlucose', START, value=5, unit='mmol/L')]}
    r = cli.post(f'{API}/phone/batches', json=batch, headers=key).json()
    assert r['stored'] == 6 and [x['uuid'] for x in r['refused']] == ['spo2-0002', 'odd-00001']
    assert cli.post(f'{API}/phone/batches', json=batch, headers=key).json()['stored'] == 0            # sent again: nothing new
    share(cli, aid, 'biomedical', 'performance')
    m = {x['metric']: x for x in values(cli, aid)['measurements']}
    assert m['spo2']['value'] == 97 and m['spo2']['source']['value'] == '0.97' and m['hrv.sdnn']['value'] == 55.5
    assert m['sleep.deep']['value'] == 1800 and m['activity.duration']['value'] == 3500 and m['heart_rate']['device'] == 'SYNTHETIC Apple Watch'
    gone = {'connector': 'applehealth', 'batch_id': 'batch-0002', 'deleted': ['hr-000001']}
    assert cli.post(f'{API}/phone/batches', json=gone, headers=key).json()['deleted'] == 1
    assert 'heart_rate' not in {x['metric'] for x in values(cli, aid)['measurements']}
    dev = cli.get(f'{API}/athletes/{aid}/wearables').json()['devices'][0]
    assert dev['registry_row'] == 3 and dev['identified'] == 0            # Apple gives no serial number


def test_phone_key_belongs_to_one_athlete_and_can_be_removed(cli, monkeypatch):  # noqa: F811
    aid = _athlete(cli)
    key = pair(cli, aid)
    ok = {'connector': 'applehealth', 'batch_id': 'batch-0001', 'samples': []}
    assert cli.post(f'{API}/phone/batches', json=ok).status_code == 401
    assert cli.post(f'{API}/phone/batches', json={**ok, 'athlete_id': 'someone else'}, headers=key).status_code == 422       # the key decides, never the message
    assert cli.post(f'{API}/phone/batches', json=ok, headers=key).status_code == 200
    # with the coach gate on, a phone and a provider still get through to their own checks
    monkeypatch.setenv('ATLAS_COACH_GATE', 'device')
    assert cli.get(f'{API}/devices').status_code == 401 and 'X-Atlas-Gate' in cli.get(f'{API}/devices').headers
    assert cli.post(f'{API}/phone/batches', json=ok, headers=key).status_code == 200
    r = cli.post(f'{API}/garmin/push/wrong-key', json={})
    assert r.status_code == 401 and 'Garmin' in r.json()['detail']
    assert cli.get(f'{API}/withings/notify').status_code == 200
    assert cli.request('DELETE', f'{API}/phone', headers=key).json() == {'unpaired': 1}
    assert cli.post(f'{API}/phone/batches', json=ok, headers=key).status_code == 401


# ---------------------------------------------------------------- Polar H10, simulated
def strap(rec, pieces, **kw):
    return {'connector': 'polar_h10', 'batch_id': f'batch-{rec}', 'synthetic': True, 'device': {'name': 'Polar H10', 'id': 'SYNTH123', 'manufacturer': 'Polar'},
            'recording': {'recording_id': rec, 'start': START.isoformat(), 'utc_offset_min': 0, 'ecg_hz': 130, 'units': {'ecg': 'uV', 'rr': 'ms'}, 'synthetic': True},
            'pieces': pieces, **kw}


def ecg_piece(rec, seq, n=130):
    return {'recording_id': rec, 'signal': 'ecg', 'seq': seq, 'start_ms': seq * 1000.0, 'values': [float((seq * n + i) % 700) for i in range(n)]}


def test_h10_stream_repeats_late_pieces_and_gaps(cli):  # noqa: F811
    aid = _athlete(cli)
    key, rec = pair(cli, aid), 'recording-0001'
    post = lambda b: cli.post(f'{API}/phone/batches', json=b, headers=key)  # noqa: E731
    assert post(strap(rec, [ecg_piece(rec, i) for i in (0, 1)])).json()['pieces'] == 2
    assert post(strap(rec, [ecg_piece(rec, i) for i in (1, 4)])).json() == {'pieces': 1, 'repeated': 1, 'not_permitted': 0}
    changed = ecg_piece(rec, 1)
    changed['values'][0] += 1
    assert post(strap(rec, [changed])).status_code == 409
    rr = [{'recording_id': rec, 'signal': 'rr', 'seq': 0, 'values': [800, 810.5, 795]}]
    closed = post(strap(rec, rr, close={'ecg': 6, 'rr': 1})).json()['closed']
    assert closed == {'signals': 2, 'missing_pieces': {'ecg': [2, 3, 5]}}
    share(cli, aid, 'biomedical')
    sig = {s['metric']: s for s in cli.get(f'{API}/athletes/{aid}/signals').json()['signals']}
    assert sig['ecg']['samples'] == 390 and sig['ecg']['nominal_hz'] == 130 and [g['missing'] for g in sig['ecg']['gaps']] == [260] and '3 of 6' in sig['ecg']['note']
    url = f'{API}/athletes/{aid}/signals/{sig["ecg"]["id"]}'
    assert cli.get(url).status_code == 409 and cli.get(url, params={'part': 2}).status_code == 404            # a gap is never closed in silence
    a, b = (cli.get(url, params={'part': i}).text.splitlines() for i in (0, 1))
    assert '# fs_hz: 130' in a and sum(not x.startswith('#') for x in a) == 261 and sum(not x.startswith('#') for x in b) == 131
    # the late pieces arrive: a new version without the gap, the older one marked
    again = post(strap(rec, [ecg_piece(rec, i) for i in (2, 3, 5)], close={'ecg': 6, 'rr': 1})).json()['closed']
    assert again == {'signals': 2, 'missing_pieces': {}}
    new = next(s for s in cli.get(f'{API}/athletes/{aid}/signals').json()['signals'] if s['metric'] == 'ecg')
    assert new['samples'] == 780 and new['gaps'] == [] and new['note'] is None
    assert _db(cli).execute("SELECT COUNT(*) FROM connector_signals WHERE metric='ecg'").fetchone()[0] == 2
    dev = cli.get(f'{API}/athletes/{aid}/wearables').json()['devices'][0]
    assert dev['registry_row'] == 16 and dev['identified'] == 1


def test_h10_rr_and_ecg_open_in_the_hrv_pipeline(cli, tmp_path):  # noqa: F811
    """The exported CSV goes through the existing P01 HRV reader, for beat intervals and for the raw ECG."""
    from backend.atlas import hrv
    aid = _athlete(cli)
    key, rec = pair(cli, aid), 'recording-0002'
    beats = [800 + (20 if i % 2 else -20) for i in range(400)]                # each step is 40 ms, so RMSSD is 40 ms
    peaks, t = set(), 0.0
    while t < 90_000:                                                         # a beat every 1000 ms, drawn as a narrow peak
        peaks.add(round(t * 130 / 1000))
        t += 1000
    wave = [1000.0 if i in peaks else 250.0 if i - 1 in peaks or i + 1 in peaks else 0.0 for i in range(90 * 130)]
    pieces = [{'recording_id': rec, 'signal': 'ecg', 'seq': s, 'start_ms': s * 1000.0, 'values': wave[s * 130:(s + 1) * 130]} for s in range(90)]
    cli.post(f'{API}/phone/batches', json=strap(rec, [{'recording_id': rec, 'signal': 'rr', 'seq': 0, 'values': beats}, *pieces], close={'rr': 1, 'ecg': 90}), headers=key)
    share(cli, aid, 'biomedical')
    sig = {s['metric']: s['id'] for s in cli.get(f'{API}/athletes/{aid}/signals').json()['signals']}
    for metric, name in (('rr_interval', 'rr.csv'), ('ecg', 'ecg.csv')):
        (tmp_path / name).write_text(cli.get(f'{API}/athletes/{aid}/signals/{sig[metric]}').text)
    params = hrv.clean_params({})
    rr = hrv.analyze(tmp_path, ['rr.csv'], params)
    assert rr['features']['values']['hrv.rmssd_ms'] == pytest.approx(40, abs=0.01), rr['features']
    ecg = hrv.ecg_beats(tmp_path / 'ecg.csv', 'ecg.csv')
    assert 85 <= len(ecg['series']) <= 91, len(ecg['series'])


# ---------------------------------------------------------------- Strava
def test_strava_workflows_are_off_until_allowed(dcli, monkeypatch):  # noqa: F811
    assert 'strava' in PROVIDERS and PROVIDERS['strava'].ai_allowed is False
    monkeypatch.setenv('ATLAS_STRAVA_WORKFLOWS', 'athlete_list,ai,analysis,coach_view,store_originals')
    w = strava.workflows()
    assert [k for k, v in w.items() if v['enabled']] == ['connect', 'athlete_list']           # no switch opens what the policy forbids
    monkeypatch.delenv('ATLAS_STRAVA_WORKFLOWS')
    aid = _athlete(dcli)
    drop = page_of(dcli, aid)
    go = dcli.get(f'{drop}/apps/strava/go', follow_redirects=False)
    from urllib.parse import urlparse
    u = urlparse(go.headers['location'])
    assert 'is connected' in dcli.get(u.path + '?' + u.query).text
    con = _db(dcli)
    assert con.execute("SELECT COUNT(*) FROM connector_cache").fetchone()[0] == 0 and 'Morning ride' not in dcli.get(f'{drop}/wearables').text
    monkeypatch.setenv('ATLAS_STRAVA_WORKFLOWS', 'athlete_list')
    con.execute("UPDATE connector_accounts SET last_sync_at='2026-12-20T00:00:00+00:00'")
    con.commit()
    dcli.post(f'{drop}/apps/strava/sync')
    assert 'Morning ride' in dcli.get(f'{drop}/wearables').text and '30.25 km' in dcli.get(f'{drop}/wearables').text
    # not for the coach, not in the unified data, and without the fields that are not shown
    assert dcli.get(f'{API}/athletes/{aid}/strava/items?kind=activity').status_code == 422
    con = _db(dcli)
    assert all(con.execute(f'SELECT COUNT(*) FROM connector_{t}').fetchone()[0] == 0 for t in ('originals', 'sessions', 'measurements', 'exports'))
    r = con.execute('SELECT id, record FROM connector_cache').fetchone()
    assert set(vault.open_(r['record'], r['id'])) == {*strava.SHOWN, 'synthetic'}
    con.execute("UPDATE connector_cache SET received_at='2026-01-01T00:00:00+00:00'")
    con.commit()
    assert 'Morning ride' not in dcli.get(f'{drop}/wearables').text and _db(dcli).execute('SELECT COUNT(*) FROM connector_cache').fetchone()[0] == 0


def test_strava_webhook_believes_only_strava_itself(dcli, monkeypatch):  # noqa: F811
    from backend.atlas.connectors.strava import Strava
    aid = _athlete(dcli)
    drop = page_of(dcli, aid)
    from urllib.parse import urlparse
    u = urlparse(dcli.get(f'{drop}/apps/strava/go', follow_redirects=False).headers['location'])
    dcli.get(u.path + '?' + u.query)
    note = dcli.get(f'{API}/setup').json()['apps']['strava']['note']
    token = re.search(r'verify_token (\S+),', note).group(1)
    ask = {'hub.mode': 'subscribe', 'hub.challenge': 'abc', 'hub.verify_token': token}
    assert dcli.get(f'{API}/strava/webhook', params=ask).json() == {'hub.challenge': 'abc'}
    assert dcli.get(f'{API}/strava/webhook', params={**ask, 'hub.verify_token': 'x'}).status_code == 403
    leave = {'object_type': 'athlete', 'aspect_type': 'update', 'owner_id': 909, 'updates': {'authorized': 'false'}}
    dcli.post(f'{API}/strava/webhook', json=leave)
    status = lambda: _db(dcli).execute('SELECT status, tokens IS NULL AS gone FROM connector_accounts').fetchone()  # noqa: E731
    assert status()['status'] == 'connected'                          # a forged event changes nothing: Strava says the key still works
    monkeypatch.setattr(Strava, 'grant_active', lambda self, t: False)
    dcli.post(f'{API}/strava/webhook', json=leave)
    assert tuple(status()) == ('revoked', 1)


# ---------------------------------------------------------------- the phone app speaks the same language
def test_ios_message_fields_match_the_server():
    """The server refuses unknown fields, so a renamed field in the Swift source would lose every message."""
    import re
    from pathlib import Path
    from backend.atlas.connectors import phone as ph
    ios = Path(__file__).parents[3] / 'mobile/ios/Sources/AtlasPhone'
    src = (ios / 'Wire.swift').read_text()
    for swift, model in (('PhoneDevice', ph.PhoneDevice), ('PhoneSample', ph.Sample), ('PhonePiece', ph.Piece), ('PhoneRecording', ph.Recording), ('PhoneBatch', ph.Batch)):
        body = re.search(r'struct %s: .*?\n}' % swift, src, re.S).group(0)
        optional = {n: bool(q) for n, q in re.findall(r'public var (\w+): [^\n=]*?(\?)?(?: = .*)?$', body, re.M)}
        fields = set(re.findall(r'public var (\w+)', body))
        assert fields <= set(model.model_fields), (swift, fields - set(model.model_fields))
        required = {n for n, f in model.model_fields.items() if f.is_required()}
        assert required <= fields and not any(optional.get(n) for n in required), swift
    health = (ios / 'HealthBridge.swift').read_text()
    assert {v for v in ph.SLEEP} == set(re.findall(r'out\.category = "(\w+)"', health))
    units = {n[0].upper() + n[1:]: u for n, u in re.findall(r'\(\.(\w+), .*?, "([^"]+)"\)', health)}
    assert {k.removeprefix('HKQuantityTypeIdentifier') for k in ph.APPLE} == set(units)
    assert all(units[k.removeprefix('HKQuantityTypeIdentifier')] in allowed for k, (_, allowed) in ph.APPLE.items())
