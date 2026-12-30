"""Heart rate, power and training load kept on imported workouts, gzip-compressed activity files (TrainingPeaks'
Workout Files export) and Intervals.icu named on the athlete's page (owner 2026-12-23, 2026-12-26). Every file here is SYNTHETIC."""
import datetime as dt
import gzip
import io
import json
import re
import struct
import zipfile

import pytest

from backend.atlas.competition import ADAPTER
from backend.atlas.connectors import exports, mapping, sorter, synthetic_exports as se
from backend.atlas.connectors.base import workout_values
from backend.atlas.connectors.intervals import Intervals
from test_connector_autosync import _demo_env, ath, connect, live  # noqa: F401
from test_app_file_formats import TCX, gpx
from test_atlas_api import cli, wait  # noqa: F401

KEPT = {'avg_hr_bpm': 142.0, 'max_hr_bpm': 171.0, 'avg_power_w': 200.0, 'weighted_power_w': 210.0, 'tss': 70.6}


def ride_fit() -> bytes:
    """One hour, 30 km, with the FIT session fields 16/17 (heart rate), 20 (power), 34 (normalized power), 35 (TSS x 10)."""
    start = dt.datetime(2026, 12, 20, 8, tzinfo=dt.timezone.utc)
    t0 = int((start - se.FIT_EPOCH).total_seconds())
    b = bytearray()

    def define(local, glob, fields):
        b.extend(struct.pack('<BBBHB', 0x40 | local, 0, 0, glob, len(fields)))
        for f in fields:
            b.extend(struct.pack('<BBB', *f))
    define(0, 0, [(0, 1, 0), (1, 2, 0x84), (4, 4, 0x86)])
    b.extend(struct.pack('<BBHI', 0, 4, 294, t0))
    define(1, 18, [(253, 4, 0x86), (2, 4, 0x86), (7, 4, 0x86), (8, 4, 0x86), (9, 4, 0x86), (5, 1, 0), (6, 1, 0),
                   (16, 1, 2), (17, 1, 2), (20, 2, 0x84), (34, 2, 0x84), (35, 2, 0x84)])
    b.extend(struct.pack('<BIIIIIBBBBHHH', 1, t0 + 3600, t0, 3600_000, 3600_000, 3_000_000, 2, 0, 142, 171, 200, 210, 706))
    head = struct.pack('<BBHI4s', 14, 0x20, 2132, len(b), b'.FIT')
    data = head + struct.pack('<H', se.fit_crc(head)) + bytes(b)
    return data + struct.pack('<H', se.fit_crc(data))


def zipped(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


def read(tmp_path, name, data):
    (tmp_path / 'f').write_bytes(data)
    return exports.read(tmp_path / 'f', name, 'UTC')


@pytest.mark.parametrize('name,data', [
    ('SYNTHETIC_ride.fit', ride_fit()),
    ('SYNTHETIC_ride.fit.gz', gzip.compress(ride_fit())),
    ('SYNTHETIC_ride.FIT.GZ', gzip.compress(ride_fit())),
    ('SYNTHETIC_WorkoutFileExport.zip', zipped({'ride.fit.gz': gzip.compress(ride_fit())})),
    ('SYNTHETIC_nested.zip', zipped({'inner.zip': zipped({'ride.fit.gz': gzip.compress(ride_fit())})})),
])
def test_values_from_the_file_reach_the_p11_report(tmp_path, name, data):
    it, = read(tmp_path, name, data)['items']
    entry, _, _ = mapping.build('activity', it, {'event': '30 km ride'}, {'provider_name': 'file'}, 'p11.event')
    assert {k: entry[k] for k in KEPT} == KEPT and 'icu_load' not in entry
    (tmp_path / 'event_entry.json').write_text(json.dumps(entry))
    s = ADAPTER.analyze(tmp_path, ['event_entry.json'], {})['sessions'][0]['values']
    assert {k: s[f'comp.{k}'] for k in KEPT} == KEPT
    assert s['comp.icu_load'] is None and s['comp.time_s'] == 3600


def test_values_are_shown_never_flagged():
    cfg = {m.metric_id: m for m in ADAPTER.metrics}
    assert all(cfg[f'comp.{k}'].descriptive for k in (*KEPT, 'icu_load'))


def test_other_compressed_activity_files(tmp_path):
    r = read(tmp_path, 'SYNTHETIC_mix.zip', zipped({'a.tcx.gz': gzip.compress(TCX), 'b.gpx.gz': gzip.compress(gpx())}))
    assert sorted(i.id.split(':')[0] for i in r['items']) == ['gpx', 'tcx']


def test_bad_and_oversized_gzip_are_refused(tmp_path, monkeypatch):
    whole = gzip.compress(ride_fit())
    for bad in (b'not gzip', whole[:len(whole) // 2]):
        with pytest.raises(exports.ExportError):
            exports._gunzip(bad, 'x.fit.gz')
    r = read(tmp_path, 'SYNTHETIC.zip', zipped({'bad.fit.gz': b'not gzip', 'good.fit.gz': whole}))
    assert len(r['items']) == 1 and any('bad.fit.gz' in n for n in r['notes'])       # one bad file does not lose the rest
    monkeypatch.setattr(exports, 'MAX_SMALL_BYTES', 1000)
    with pytest.raises(exports.ExportError, match='once unpacked'):
        exports._gunzip(gzip.compress(b'0' * 1001), 'x.fit.gz')
    assert sorter.classify('ride.fit.gz', b'')['kind'] == 'export'
    assert sorter.classify('brain.nii.gz', b'')['kind'] == 'unknown'


def test_implausible_or_missing_values_are_left_out():
    assert workout_values({'avg_hr_bpm': 0, 'max_hr_bpm': 255, 'avg_power_w': 65535, 'tss': None, 'icu_load': True}) == {}
    assert workout_values({'avg_hr': 151}) == {'avg_hr_bpm': 151.0}                    # the older readers' name


def test_intervals_values_and_separate_training_load():
    a = Intervals()._activity({'id': 'i1', 'start_date_local': '2026-12-20T09:00:00', 'type': 'Ride', 'moving_time': 3600,
                               'distance': 30000.0, 'average_heartrate': 142, 'max_heartrate': 171, 'icu_average_watts': 200,
                               'icu_weighted_avg_watts': 210, 'icu_training_load': 71, 'device_name': 'COROS PACE 3', 'source': 'COROS'})
    entry, _, _ = mapping.build('activity', a, {'event': '30 km ride'}, {'provider_name': 'Intervals.icu'}, 'p11.event')
    assert entry['icu_load'] == 71 and 'tss' not in entry                              # never presented as TSS
    assert {k: entry[k] for k in KEPT if k != 'tss'} == {k: v for k, v in KEPT.items() if k != 'tss'}


def test_athlete_page_names_intervals_first_and_takes_trainingpeaks_files(ath):
    c, aid, drop = ath
    page = c.get(drop).text
    assert re.search(r'id="app-(\w+)"', page).group(1) == 'intervals'                    # first app on the list
    row = page.split('id="app-intervals"')[1].split('id="app-')[0]
    assert 'Intervals.icu (Suunto, Zwift and many other apps)' in row and 'Connect Intervals.icu</a>' in row
    assert 'link your apps under Settings' in row
    assert 'copies from another training site cannot come through, and Garmin ones may stop' in row      # not promised
    r = c.post(f'{drop}/auto', files={'upload': ('SYNTHETIC_ride.fit.gz', gzip.compress(ride_fit()), 'application/gzip')})
    assert r.status_code == 201 and '1 workout' in r.text
    connect(c, drop, 'intervals')
    e = live(c, aid, 'intervals')
    items = c.get(f"/api/v3/connectors/athletes/{aid}/exports/{e['export_id']}/items?kind=activity&days=60").json()['items']
    rides = [i['id'] for i in items if i['summary']['sport'] == 'cycling'][:3]
    for role, ids in (('testing', rides[:1]), ('baseline', rides[1:])):
        r = c.post(f"/api/v3/connectors/athletes/{aid}/exports/{e['export_id']}/import",
                   json={'kind': 'activity', 'item_ids': ids, 'role': role, 'event': '20 km ride'})
        assert r.status_code == 201, r.text
    job = c.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': aid, 'pipeline_id': 'P11', 'module_id': 'event',
                                       'params': {'protocol': r.json()['created'][0]['protocol']}})
    assert job.status_code < 300, job.text
    done = wait(c, f"/api/v3/jobs/{job.json()['id']}")
    assert done['status'] == 'completed', done
    ev = {x['metric_id']: x for x in c.get(f"/api/v3/reports/{done['report_ids'][0]}/evidence").json()['evidence']}
    assert 196 <= ev['comp.avg_power_w']['value'] <= 200 and 56 <= ev['comp.icu_load']['value'] <= 60
    assert {ev[k]['flag'] for k in ('comp.avg_power_w', 'comp.icu_load', 'comp.avg_hr_bpm')} == {'descriptive'}
