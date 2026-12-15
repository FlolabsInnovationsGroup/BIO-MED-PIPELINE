"""More app file formats on the athlete side (owner 2026-12-11): TCX and GPX activity files (Polar Flow, Strava, Suunto,
Garmin) and the Concept2 logbook CSV. Every file here is SYNTHETIC, written in this test."""
import datetime as dt
import math
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from backend.atlas.connectors import exports, sorter

UTC = ZoneInfo('UTC')

TCX = b'''<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
 <Activities><Activity Sport="Running"><Id>2026-11-03T07:00:00Z</Id>
  <Lap StartTime="2026-11-03T07:00:00Z"><TotalTimeSeconds>600</TotalTimeSeconds><DistanceMeters>2500</DistanceMeters>
   <AverageHeartRateBpm><Value>150</Value></AverageHeartRateBpm></Lap>
  <Lap StartTime="2026-11-03T07:10:00Z"><TotalTimeSeconds>300</TotalTimeSeconds><DistanceMeters>1300</DistanceMeters>
   <AverageHeartRateBpm><Value>165</Value></AverageHeartRateBpm></Lap>
 </Activity></Activities></TrainingCenterDatabase>'''


def gpx(typ='running', n=11, step_deg=0.001, step_s=30):
    pts = ''.join(f'<trkpt lat="{50 + i * step_deg:.6f}" lon="4.0"><time>2026-11-04T06:{i * step_s // 60:02d}:{i * step_s % 60:02d}Z</time>'
                  f'<extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>{140 + i}</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions></trkpt>'
                  for i in range(n))
    return (f'<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1" '
            f'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1"><trk><name>SYNTHETIC</name>'
            f'{"<type>" + typ + "</type>" if typ else ""}<trkseg>{pts}</trkseg></trk></gpx>').encode()


C2 = ('"Log ID","Date","Description","Work Time (Formatted)","Work Time (Seconds)","Rest Time (Formatted)","Rest Time (Seconds)",'
      '"Work Distance","Rest Distance","Stroke Rate/Cadence","Stroke Count","Pace","Avg Watts","Cal/Hour","Total Cal","Avg Heart Rate",'
      '"Drag Factor","Age","Weight","Type","Ranked","Comments","Date Entered"\n'
      '101,"2026-11-05 07:10:00","2000m row","7:00.0",420.0,"0:00.0",0,2000,0,30,210,"1:45.0",302,1400,49,168,120,30,80,"RowErg","No","SYNTHETIC",""\n'
      '102,"2026-11-06 07:00:00","5000m ski","22:00.0",1320.0,"0:00.0",0,5000,0,40,880,"2:12.0",150,900,330,,110,30,80,"SkiErg","No","SYNTHETIC",""\n')


def test_tcx_known_answer():
    it = exports.read_tcx(TCX, 'run.tcx', UTC)
    assert len(it) == 1
    s = it[0].summary
    assert it[0].date == '2026-11-03' and s['sport'] == 'running' and s['time_s'] == 900 and s['distance_m'] == 3800
    assert s['avg_hr'] == round((150 * 600 + 165 * 300) / 900)               # time-weighted lap average = 155


def test_gpx_known_answer_and_no_type():
    it = exports.read_gpx(gpx(), 'run.gpx', UTC)
    s = it[0].summary
    expect = 10 * 2 * 6371008.8 * math.asin(math.sin(math.radians(0.001) / 2))   # 10 steps of 0.001 deg latitude
    assert s['sport'] == 'running' and s['time_s'] == 300 and s['distance_m'] == pytest.approx(expect, abs=0.2)
    assert s['avg_hr'] == 145
    assert exports.read_gpx(gpx(typ=''), 'x.gpx', UTC) == []                    # no sport type: not filed
    assert exports.read_gpx(gpx(typ='9'), 'x.gpx', UTC) == []                   # numeric app code: not trusted


def test_concept2_csv_known_answer():
    it = exports.read_concept2_csv('concept2-season-2026.csv', C2, UTC)
    a, b = it
    assert (a.date, a.summary['sport'], a.summary['time_s'], a.summary['distance_m'], a.summary['avg_hr']) == \
        ('2026-11-05', 'rowing', 420.0, 2000.0, 168)
    assert b.summary['sport'] == 'other_timed' and b.summary['avg_hr'] is None


def test_read_and_sort_the_new_formats(tmp_path):
    for name, data, src in (('SYNTHETIC_run.tcx', TCX, 'tcx'), ('SYNTHETIC_ride.gpx', gpx('cycling'), 'gpx'),
                            ('SYNTHETIC_concept2.csv', C2.encode(), 'concept2_csv')):
        p = tmp_path / name
        p.write_bytes(data)
        r = exports.read(p, name, 'UTC')
        assert r['source'] == src and r['items'] and r['synthetic'] and r['ai_allowed']
        assert sorter.classify(name, data[:4096])['kind'] == 'export'
    z = tmp_path / 'SYNTHETIC_polar.zip'                                       # a zip of TCX sessions (Polar Flow "zip")
    import zipfile
    with zipfile.ZipFile(z, 'w') as zf:
        zf.writestr('a.tcx', TCX)
        zf.writestr('b.gpx', gpx())
    assert {i.summary['sport'] for i in exports.read(z, z.name, 'UTC')['items']} == {'running'}
    assert len(exports.read(z, z.name, 'UTC')['items']) == 2
    bad = tmp_path / 'x.gpx'
    bad.write_bytes(b'<!DOCTYPE x [<!ENTITY a "b">]><gpx/>')
    with pytest.raises(exports.ExportError):
        exports.read(bad, 'x.gpx', 'UTC')


from test_any_file import ath, send  # noqa: E402,F401
from test_atlas_api import cli  # noqa: E402,F401


def test_athlete_drops_tcx_and_concept2_csv(ath):  # noqa: F811
    c, aid, path = ath
    for name, data in (('SYNTHETIC_run.tcx', TCX), ('SYNTHETIC_concept2.csv', C2.encode())):
        r = send(c, path, name, data)
        assert r.status_code == 201, r.text
    inc = c.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming']
    assert {e['source_name'] for e in inc} >= {'TCX activity file', 'Concept2 Logbook export'}
    assert sum(e['counts'].get('activity', 0) for e in inc) == 3
