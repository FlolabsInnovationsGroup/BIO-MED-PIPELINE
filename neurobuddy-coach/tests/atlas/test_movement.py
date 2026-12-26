"""One session on one clock: laps, sync, video, weather, permissions, unified rows. Every record is SYNTHETIC."""
import datetime as dt
import io
import json
import math
import random
import struct
import time

import numpy as np
import pytest

from backend.atlas import environment, gait, places, synthetic_gait
from backend.atlas.connectors import movement, recordings, synthetic_exports as se, vault
from backend.atlas.connectors import movement_calc as calc

from test_atlas_api import cli  # noqa: F401
from test_connectors import _athlete, _db
from test_wearables import API, START, page_of, share, upload

LAT, LON = 38.7223, -9.1393


def run_samples(n=400, cadence=86.0, skip=()):
    """A runner going east at 3 m/s: 400 m flat, 400 m at +5 %, 400 m at -5 %. FIT writes the cadence of one leg."""
    out = []
    for t in range(n):
        d = 3.0 * t
        alt = 20 + (0 if d < 400 else 0.05 * (d - 400) if d < 800 else 20 - 0.05 * (d - 800))
        if t not in skip:
            out.append({'t': t, 'hr': 140 + t // 100, 'power': 250, 'cadence': cadence, 'distance': d, 'lat': LAT, 'alt': alt,
                        'lon': LON + math.degrees(d / (6371008.8 * math.cos(math.radians(LAT))))})
    return out


def run_fit(**kw):
    kw.setdefault('laps', [(0, 100, 300), (100, 160, 180), (160, 399, 717)])
    return se.fit_recording(START, run_samples(cadence=kw.pop('cadence', 86.0), skip=kw.pop('skip', ())), utc_offset_s=3600, **kw)


def allow(c, aid, what, purpose, yes=True):
    con = _db(c)
    con.execute('INSERT INTO connector_consents VALUES(hex(randomblob(16)),?,?,?,?,?,?,?,?)',
                (aid, what, 'performance', purpose, int(yes), 'test', 't', dt.datetime.now(dt.timezone.utc).isoformat()))
    con.commit()


@pytest.fixture(scope='module')
def clip(tmp_path_factory):
    """A real MP4 file, 12 s at 60 frames/s, of a moving block: enough for everything except pose tracking."""
    import cv2
    p = tmp_path_factory.mktemp('v') / 'SYNTHETIC_run.mp4'
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*'mp4v'), 60, (320, 180))
    for i in range(720):
        f = np.zeros((180, 320, 3), np.uint8)
        f[60:120, (i * 2) % 260:(i * 2) % 260 + 40] = 200
        w.write(f)
    w.release()
    return p.read_bytes()


def ready(c, *, video=True, route=False, fit=None):
    aid = _athlete(c)
    assert upload(c, aid, fit or run_fit(), 'SYNTHETIC_run.fit').status_code == 201
    share(c, aid, 'performance', 'biomedical')
    if video:
        allow(c, aid, movement.VIDEO, 'collect')
        allow(c, aid, movement.VIDEO, 'share_coach')
    if route:
        allow(c, aid, movement.ROUTE, 'share_coach')
    return aid, c.get(f'{API}/athletes/{aid}/sessions').json()['sessions'][0]['id']


def add(c, aid, sid, clip, name='SYNTHETIC_run.mp4', view='side'):
    return c.post(f'{API}/athletes/{aid}/sessions/{sid}/videos', files={'upload': (name, clip)}, data={'view': view, 'note': 'hip height, 5 m'})


def line(c, aid, sid):
    r = c.get(f'{API}/athletes/{aid}/sessions/{sid}/timeline')
    assert r.status_code == 200, r.text
    return r.json()


def fake_pose(monkeypatch, pid='SR01', at=0.0):
    """The landmark track of the SYNTHETIC runner in place of MediaPipe: its cadence is known."""
    def landmarks(path, *, model, max_seconds, start_s):
        assert path.stat().st_size > 1000
        t = gait.parse_pose_csv(synthetic_gait.pose_csv(pid, 1))
        t['t'] = t['t'] + at
        return {**t, 'video': {'width': 1280, 'height': 720, 'resized_width': 1280, 'model': 'SYNTHETIC landmarks', 'model_sha256': 'x'}}
    monkeypatch.setattr(gait, 'video_landmarks', landmarks)


def measured(c, aid, vid, status='done'):
    assert c.post(f'{API}/athletes/{aid}/videos/{vid}/pose', json={}).status_code == 202
    for _ in range(200):
        v = c.get(f'{API}/athletes/{aid}/videos/{vid}').json()
        if v['pose_status'] not in ('waiting', 'running'):
            break
        time.sleep(0.05)
    assert v['pose_status'] == status, v
    return v


# ---------------------------------------------------------------- sync, known answers
def ev(*rows):
    return [{'video_s': v, 'session_ms': s, 'u_ms': u} for v, s, u in rows]


def test_one_event_gives_the_offset_and_says_the_drift_is_not_known():
    s = calc.fit_sync(ev((2, 102_000, 500)), 60)
    assert s['a_ms'] == 100_000 and s['b'] == 1 and s['drift_ppm'] is None and s['status'] == 'aligned'
    assert calc.to_session(s, 10_000) == 110_000 and calc.to_video(s, 110_000) == 10_000
    assert calc.uncertainty_ms(s, 2000) == 500 and calc.uncertainty_ms(s, 60_000) == pytest.approx(math.hypot(500, 5.8))
    assert calc.fit_sync(ev((2, 102_000, 1500)), 60)['status'] == 'uncertain'


def test_a_real_drift_is_found_and_a_drift_inside_the_noise_is_not_used():
    s = calc.fit_sync(ev((0, 50_000, 20), (1800, 50_000 + 1_800_000 * 1.0002, 20), (3600, 50_000 + 3_600_000 * 1.0002, 20)), 3600)
    assert s['drift_ppm'] == pytest.approx(200, abs=0.01) and s['drift_used'] and max(map(abs, s['residuals_ms'])) < 0.1
    assert calc.to_session(s, 1_000_000) == pytest.approx(50_000 + 1_000_200)
    n = calc.fit_sync(ev((0, 50_000, 500), (10, 60_300, 500)), 12)                  # 300 ms in 10 s, but each event is only known to 500 ms
    assert n['b'] == 1 and not n['drift_used'] and n['a_ms'] == 50_150 and n['status'] == 'aligned'


def test_slow_motion_wrong_events_and_impossible_input_are_refused_or_marked():
    assert calc.fit_sync(ev((0, 0, 20), (40, 10_000, 20)), 60)['status'] == 'refused'          # 240 frames/s played at 60
    bad = calc.fit_sync(ev((0, 0, 200), (10, 10_000, 200), (11, 15_000, 200)), 12)
    assert bad['status'] in ('refused', 'uncertain')
    for rows in ([], ev((5, 5000, 0)), ev((70, 5000, 100)), ev((5, 5000, 100), (5, 6000, 100))):
        with pytest.raises(calc.SyncError):
            calc.fit_sync(rows, 60)


def test_sync_recovers_a_known_offset_within_its_uncertainty():
    """Events with whole-second watch stamps: the true offset lies inside the stated uncertainty in every one of 200 tries."""
    r = random.Random(7)
    for _ in range(200):
        true = r.uniform(0, 300_000)
        v = r.uniform(0, 60)
        s = calc.fit_sync(ev((v, round((true + v * 1000) / 1000) * 1000, 500)), 60)
        assert abs(s['a_ms'] - true) <= 500.001


def test_nearest_never_makes_up_a_sample():
    t = [0, 1000, 2000, 6000, 7000]
    assert calc.step_of(t) == 1000 and calc.nearest(t, 1400, 1000) == 1 and calc.nearest(t, 1501, 1000) == 2
    assert calc.nearest(t, 4000, 1000) is None and calc.nearest(t, 9000, 1000) is None and calc.nearest([], 0, 1000) is None
    assert calc.nearest([0, 10, 20], 14, 10) == 1 and calc.nearest([0, 3_600_000], 2_000_000, 3_600_000) == 1
    e = calc.envelope([0, 1, 2, 3], [5, 1, 9, 2], 2)
    assert e['low'] == [1, 2] and e['high'] == [5, 9]


# ---------------------------------------------------------------- calculations, known answers
def test_distance_speed_and_grade_known_answers():
    assert calc.haversine_m((0, 0), (0, 1)) == pytest.approx(111_195.08, abs=0.1)
    s = run_samples()
    t = [x['t'] * 1000 for x in s]
    got = calc.from_positions(t, [x['lat'] for x in s], [x['lon'] for x in s])
    assert got['distance'][1][-1] == pytest.approx(3 * 399, rel=1e-4) and got['speed'][1][50] == pytest.approx(3.0, rel=1e-4)
    g = calc.grade_segments((t, [x['distance'] for x in s]), (t, [x['alt'] for x in s]), {'heart_rate': (t, [x['hr'] for x in s])})
    assert [x['kind'] for x in g['segments']] == ['flat', 'uphill', 'downhill'] and g['left_out_m'] == 0
    up = g['segments'][1]
    assert up['grade_pct'] == pytest.approx(5, abs=0.05) and up['distance_m'] == pytest.approx(400, abs=6) and up['pace_s_per_km'] == pytest.approx(333.3, abs=0.5)
    gap = [x for x in s if not 182 <= x['t'] < 198]                                 # a hole inside the climb is left out, not bridged
    t = [x['t'] * 1000 for x in gap]
    h = calc.grade_segments((t, [x['distance'] for x in gap]), (t, [x['alt'] for x in gap]))
    assert h['left_out_m'] > 90 and [x['kind'] for x in h['segments']] == ['flat', 'uphill', 'uphill', 'downhill']
    assert calc.grade_segments(([], []), ([], []))['segments'] == []


def test_no_speed_across_a_gap():
    got = calc.from_positions([0, 1000, 2000, 9000, 10000], [0] * 5, [0, 1e-5, 2e-5, 9e-5, 10e-5])
    assert [t for t in got['speed'][0]] == [1000, 2000, 10000]


def test_cadence_comparison_known_answers():
    t = [i * 1000 for i in range(60)]
    go = lambda video, factor=2, a=5000, b=25_000, st='aligned': calc.compare_cadence((t, [86.0] * 60), factor, video, a, b, st)  # noqa: E731
    assert go(174.0)['result'] == 'within_limit' and go(174.0)['difference_spm'] == 2 and go(174.0)['watch_spm'] == 172
    assert go(176.0)['result'] == 'outside_limit'
    for r in (go(None), go(172, None), go(172, st='uncertain'), go(172, b=10_000)):
        assert r['result'] == 'not_comparable' and r['why'] and r['difference_spm'] is None
    assert calc.step_factor('a.fit', 'running') == 2 and calc.step_factor('a.gpx', 'running') is None and calc.step_factor('a.fit', 'cycling') is None


def test_the_time_in_a_video_header():
    t = dt.datetime(2026, 12, 1, 7, 1, 40, tzinfo=dt.timezone.utc)
    secs = int((t - calc.MP4_EPOCH).total_seconds())
    box = lambda kind, body: struct.pack('>I4s', 8 + len(body), kind) + body  # noqa: E731
    make = lambda s: box(b'ftyp', b'isom') + box(b'moov', box(b'mvhd', b'\0\0\0\0' + struct.pack('>II', s, s) + b'\0' * 88))  # noqa: E731
    assert calc.header_time(io.BytesIO(make(secs))) == t and calc.header_time(io.BytesIO(make(0))) is None
    for junk in (b'', b'abc', b'\0\0\0\x01moov', make(secs)[:30]):
        assert calc.header_time(io.BytesIO(junk)) is None


# ---------------------------------------------------------------- reading laps, pauses and cadence decimals
def test_fit_laps_pauses_and_cadence_decimals():
    data = run_fit(cadence=86.5, skip=range(200, 230), stops=[(200, 230)])
    r = recordings.read(data, 'SYNTHETIC_run.fit', True).recordings[0]
    laps = [m for m in r.marks if m.kind == 'lap']
    assert [(m.start_ms, m.end_ms, m.detail['trigger'], m.detail['distance_m']) for m in laps] == [
        (0, 100_000, 'manual', 300), (100_000, 160_000, 'manual', 180), (160_000, 399_000, 'manual', 717)]
    assert [(m.start_ms, m.end_ms) for m in r.marks if m.kind == 'pause'] == [(200_000, 230_000)]
    s = {x.metric: x for x in r.series}
    assert s['cadence'].values[0] == 86 and s['cadence.fraction'].values[0] == 0.5                 # both as the file writes them
    assert s['altitude'].values[0] == 20 and s['position.latitude'].values[0] == pytest.approx(LAT, abs=1e-6) and len(s['altitude'].values) == 370


def test_tcx_laps():
    p = '<Trackpoint><Time>2026-12-01T07:{}Z</Time><DistanceMeters>{}</DistanceMeters></Trackpoint>'
    lap = lambda at, secs, pts: f'<Lap StartTime="2026-12-01T07:{at}Z"><TotalTimeSeconds>{secs}</TotalTimeSeconds><DistanceMeters>200</DistanceMeters><TriggerMethod>Manual</TriggerMethod><Track>{pts}</Track></Lap>'  # noqa: E731
    xml = ('<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"><Activities><Activity Sport="Running"><Id>2026-12-01T07:00:00Z</Id>'
           + lap('00:00', 60, p.format('00:01', 3) + p.format('00:59', 200)) + lap('01:00', 60, p.format('01:00', 203) + p.format('02:00', 400)) + '</Activity></Activities></TrainingCenterDatabase>')
    r = recordings.read(xml.encode(), 'SYNTHETIC.tcx', True).recordings[0]
    assert [(m.start_ms, m.end_ms, m.detail['trigger']) for m in r.marks] == [(0, 59_000, 'manual'), (59_000, 119_000, 'manual')]       # clock starts at the first point


# ---------------------------------------------------------------- the sealed video, piece by piece
def test_any_piece_of_a_sealed_file(tmp_path, monkeypatch):
    vault.init(tmp_path)
    monkeypatch.setattr(vault, 'FILE_BLOCK', 1000)
    data = random.Random(1).randbytes(3500)
    p = tmp_path / 'v.sealed'
    vault.seal_file(io.BytesIO(data), p, 'a')
    get = lambda a, b, aad='a': b''.join(vault.read_range(p, aad, len(data), a, b))  # noqa: E731
    for a, b in ((0, 3499), (0, 0), (999, 1000), (1000, 1999), (3499, 3499), (1500, 3200)):
        assert get(a, b) == data[a:b + 1]
    with pytest.raises(ValueError):
        get(0, 3500)
    with pytest.raises(Exception):
        get(0, 10, 'b')


# ---------------------------------------------------------------- routes: permissions
def test_nothing_is_stored_or_shown_without_the_athletes_yes(cli, clip):  # noqa: F811
    aid = _athlete(cli)
    upload(cli, aid, run_fit(), 'SYNTHETIC_run.fit')
    assert cli.get(f'{API}/athletes/{aid}/sessions').json() == {'sessions': [], 'not_shared': ['performance']}
    sid = _db(cli).execute('SELECT id FROM connector_sessions').fetchone()[0]
    assert cli.get(f'{API}/athletes/{aid}/sessions/{sid}/timeline').status_code == 403
    share(cli, aid, 'performance')
    t = line(cli, aid, sid)
    assert t['route'] == {'state': 'not_shared'} and t['not_shared'] == ['biomedical'] and not any(s['metric'] == 'heart_rate' for s in t['streams'])
    assert str(LAT)[:6] not in json.dumps(t) and 'mean_heart_rate' not in t['segments']['segments'][0]
    assert add(cli, aid, sid, clip).status_code == 403                               # a video has its own yes
    allow(cli, aid, movement.VIDEO, 'collect')
    vid = add(cli, aid, sid, clip).json()['id']
    assert line(cli, aid, sid)['videos'] == [] and cli.get(f'{API}/athletes/{aid}/videos/{vid}/file').status_code == 403
    allow(cli, aid, movement.VIDEO, 'share_coach')
    assert len(line(cli, aid, sid)['videos']) == 1
    other = _athlete(cli)
    share(cli, other, 'performance')
    allow(cli, other, movement.VIDEO, 'share_coach')
    assert cli.get(f'{API}/athletes/{other}/sessions/{sid}/timeline').status_code == 404 and cli.get(f'{API}/athletes/{other}/videos/{vid}/file').status_code == 404


def test_the_route_has_its_own_yes_everywhere(cli):  # noqa: F811
    aid, sid = ready(cli, video=False)
    sig = lambda: cli.get(f'{API}/athletes/{aid}/signals').json()  # noqa: E731
    assert sig()['route_not_shared'] and not any(s['metric'].startswith('position') for s in sig()['signals'])
    gid = _db(cli).execute("SELECT id FROM connector_signals WHERE metric='position.latitude'").fetchone()[0]
    oid = cli.get(f'{API}/athletes/{aid}/originals').json()['originals'][0]['id']
    urls = [f'{API}/athletes/{aid}/signals/{gid}', f'{API}/athletes/{aid}/originals/{oid}']
    assert [cli.get(u).status_code for u in urls] == [403, 403]
    assert 'position.l' not in cli.get(f'{API}/athletes/{aid}/sessions/{sid}/samples.csv').text
    allow(cli, aid, movement.ROUTE, 'share_coach')
    assert [cli.get(u).status_code for u in urls] == [200, 200] and not sig()['route_not_shared']
    r = line(cli, aid, sid)['route']
    assert r['state'] == 'shown' and r['x_m'][0] == 0 and r['x_m'][-1] == pytest.approx(1197, rel=0.005) and max(map(abs, r['y_m'])) < 0.1
    assert 'position.latitude' in cli.get(f'{API}/athletes/{aid}/sessions/{sid}/samples.csv').text
    allow(cli, aid, movement.ROUTE, 'share_coach', False)
    assert cli.get(urls[0]).status_code == 403


def test_the_athletes_page_gives_and_takes_back(cli, clip):  # noqa: F811
    aid, sid = ready(cli, video=False)
    drop = page_of(cli, aid)
    assert 'No video of you is stored without your yes' in cli.get(f'{drop}/wearables').text
    cli.post(f'{drop}/wearables/video_collect/set', data={'allow': '1'})
    cli.post(f'{drop}/wearables/video_share/set', data={'allow': '1'})
    vid = add(cli, aid, sid, clip).json()['id']
    assert cli.get(f'{API}/athletes/{aid}/videos/{vid}').status_code == 200
    assert 'Deleted: 1 videos' in cli.post(f'{drop}/wearables/video_collect/set', data={'allow': '0'}).text
    assert cli.get(f'{API}/athletes/{aid}/videos/{vid}').status_code == 404 and add(cli, aid, sid, clip).status_code == 403


def test_real_recordings_wait_and_bad_files_are_refused(cli, clip, monkeypatch):  # noqa: F811
    aid, sid = ready(cli)
    assert add(cli, aid, sid, clip, 'IMG_0001.mp4').status_code == 403
    monkeypatch.setenv('ATLAS_MOVEMENT_REAL_DATA', '1')
    assert add(cli, aid, sid, clip, 'IMG_0001.mp4').status_code == 422                 # a real video never joins a synthetic session
    assert add(cli, aid, sid, b'not a video' * 100).status_code == 422 and add(cli, aid, sid, clip, 'SYNTHETIC.exe').status_code == 422
    assert add(cli, aid, sid, clip, view='above').status_code == 422
    assert _db(cli).execute('SELECT COUNT(*) FROM connector_videos').fetchone()[0] == 0


# ---------------------------------------------------------------- routes: video, sync, pose, moments
def test_video_is_kept_sealed_plays_in_pieces_and_is_deleted(cli, clip):  # noqa: F811
    aid, sid = ready(cli)
    got = add(cli, aid, sid, clip).json()
    assert got['new'] and add(cli, aid, sid, clip).json() == {'id': got['id'], 'new': False}
    v = line(cli, aid, sid)['videos'][0]
    assert v['fps'] == 60 and v['frames'] == 720 and v['duration_s'] == 12 and v['view'] == 'side' and v['note'] == 'hip height, 5 m'
    url = f'{API}/athletes/{aid}/videos/{got["id"]}/file'
    whole = cli.get(url)
    assert whole.content == clip and whole.headers['accept-ranges'] == 'bytes'
    r = cli.get(url, headers={'Range': 'bytes=100-199'})
    assert r.status_code == 206 and r.content == clip[100:200] and r.headers['content-range'] == f'bytes 100-199/{len(clip)}'
    assert cli.get(url, headers={'Range': 'bytes=-50'}).content == clip[-50:] and cli.get(url, headers={'Range': f'bytes={len(clip)}-'}).status_code == 416
    root = next(p for p in _root(cli).rglob('_connector_originals'))
    f = root / aid / f'{got["id"]}.sealed'
    assert f.is_file() and clip[:64] not in f.read_bytes()
    assert cli.delete(f'{API}/athletes/{aid}/videos/{got["id"]}').status_code == 200 and not f.exists() and cli.get(url).status_code == 404


def _root(c):
    from pathlib import Path
    row = _db(c).execute('PRAGMA database_list').fetchone()
    return Path(row[2]).parent


def test_old_videos_go_by_themselves(cli, clip):  # noqa: F811
    aid, sid = ready(cli)
    add(cli, aid, sid, clip)
    con = _db(cli)
    con.execute("UPDATE connector_videos SET delete_after='2026-01-01T00:00:00+00:00'")
    con.commit()
    assert line(cli, aid, sid)['videos'] == [] and _db(cli).execute('SELECT COUNT(*) FROM connector_videos').fetchone()[0] == 0


def test_sync_by_lap_press_and_moments_from_every_source(cli, clip, monkeypatch):  # noqa: F811
    cad = synthetic_gait.RUNNERS['SR01']['cadence'][0]
    aid, sid = ready(cli, route=True, fit=run_fit(cadence=cad / 2))
    vid = add(cli, aid, sid, clip).json()['id']
    fake_pose(monkeypatch)
    v = measured(cli, aid, vid)
    assert v['pose']['values']['cadence']['value'] == pytest.approx(cad, abs=1.5) and v['pose']['frames'] == 600 and v['pose']['model'] == 'SYNTHETIC landmarks'
    t = line(cli, aid, sid)
    assert not any(s['kind'] == 'video' for s in t['streams']) and t['videos'][0]['cadence_check'] is None       # measured, but not placed in time yet
    url = f'{API}/athletes/{aid}/videos/{vid}/sync'
    for bad in ({'video_s': 2}, {'video_s': 2, 'lap': 1, 'session_ms': 5}, {'video_s': 2, 'lap': 9}, {'video_s': 90, 'lap': 1}, {'video_s': 1, 'session_ms': 9e8},
                {'video_s': 1, 'utc': '2026-12-01T07:01:40'}):
        assert cli.post(url, json={'events': [bad]}).status_code == 422, bad
    s = cli.post(url, json={'events': [{'video_s': 2, 'lap': 1, 'uncertainty_ms': 20}], 'note': 'button press'}).json()
    assert s['status'] == 'aligned' and s['a_ms'] == 98_000 and s['events'][0]['u_ms'] == 500 and s['events'][0]['given_as'] == 'end of lap 1'
    t = line(cli, aid, sid)
    c = t['videos'][0]['cadence_check']
    assert c['result'] in ('within_limit', 'not_comparable') and (c['watch_spm'] is None or c['watch_spm'] == pytest.approx(cad, abs=0.1))
    knee = next(x for x in t['streams'] if x['metric'].startswith('video.knee'))
    assert knee['t_ms'][0] >= 98_000 and knee['kind'] == 'video' and knee['flag'] is None
    m = cli.get(f'{API}/athletes/{aid}/sessions/{sid}/moment', params={'t_ms': 103_000}).json()
    by = {x['metric']: x for x in m['values']}
    assert m['utc'] == (START + dt.timedelta(seconds=103)).isoformat() and by['heart_rate']['value'] == 141 and by['power']['kind'] == 'device'
    assert by[knee['metric']]['quality_flag'] == 'ok' and abs(by[knee['metric']]['away_ms']) <= 9
    f = m['videos'][0]
    assert f['video_s'] == 5 and f['inside'] and f['uncertainty_ms'] == pytest.approx(500, abs=1) and f['frame']['found'] and set(gait.CORE) <= set(f['frame']['landmarks'])
    far = cli.get(f'{API}/athletes/{aid}/sessions/{sid}/moment', params={'t_ms': 300_000}).json()
    assert next(x for x in far['values'] if x['metric'] == knee['metric'])['quality_flag'] == 'outside_recording' and not far['videos'][0]['inside']
    # a new sync replaces the old one, which stays on record; an unsure one marks every video value
    s = cli.post(url, json={'events': [{'video_s': 2, 'utc': '2026-12-01T07:01:40Z', 'uncertainty_ms': 3000}]}).json()
    assert s['status'] == 'uncertain' and line(cli, aid, sid)['videos'][0]['cadence_check']['result'] == 'not_comparable'
    m = cli.get(f'{API}/athletes/{aid}/sessions/{sid}/moment', params={'t_ms': 103_000}).json()
    assert {x['quality_flag'] for x in m['values'] if x['kind'] == 'video'} == {'sync_uncertain'}
    assert _db(cli).execute('SELECT COUNT(*) FROM connector_syncs').fetchone()[0] == 2


def test_the_time_in_the_file_is_only_a_guess(cli, clip):  # noqa: F811
    aid, sid = ready(cli)
    vid = add(cli, aid, sid, clip).json()['id']
    con = _db(cli)
    con.execute('UPDATE connector_videos SET header_utc=?', ((START + dt.timedelta(seconds=30)).isoformat(),))
    con.commit()
    y = line(cli, aid, sid)['videos'][0]['sync']
    assert y['a_ms'] == 30_000 and y['status'] == 'uncertain' and y['u_ms'] is None and y['method'] == 'file_header'
    con.execute('UPDATE connector_videos SET header_utc=?', ((START + dt.timedelta(hours=5)).isoformat(),))
    con.commit()
    assert line(cli, aid, sid)['videos'][0]['sync'] is None and vid


def test_no_angles_from_another_view_and_a_failure_is_said(cli, clip, monkeypatch):  # noqa: F811
    aid, sid = ready(cli)
    vid = add(cli, aid, sid, clip, view='front').json()['id']
    fake_pose(monkeypatch)
    p = measured(cli, aid, vid)['pose']
    assert p['values'] == {} and 'side view' in p['notes'][0] and p['frames_with_pose_pct'] == 100

    def broken(*a, **k):
        raise gait.AdapterInputError('No frames could be decoded from v.mp4.')
    monkeypatch.setattr(gait, 'video_landmarks', broken)
    v = measured(cli, aid, vid, 'failed')
    assert v['pose'] == {'error': 'No frames could be decoded from The video.'}


def test_missing_landmarks_and_missing_poses_are_reported():
    t = gait.parse_pose_csv(synthetic_gait.pose_csv('SR01', 1))
    t['xy']['left_heel'][:60] = np.nan
    t['vis']['left_heel'][:60] = 0
    for k in t['xy']:
        t['xy'][k][60:90] = np.nan
        t['vis'][k][60:90] = 0
    s, f = movement.measure(t, 'side', 60)
    assert s['frames_with_pose_pct'] == 95 and s['missing_by_landmark_pct']['left_heel'] == 15 and s['missing_by_landmark_pct']['left_knee'] == 5
    assert f['missing'][0] == ['left_heel'] and f['found'][60] is False and len(f['missing'][60]) == len(gait.CORE) and s['core_visible_pct'] == 85
    assert f['joints']['t_ms'][0] >= 1000                                            # angles only where the body was tracked without a break


def test_the_same_input_gives_the_same_numbers():
    go = lambda: movement.measure(gait.parse_pose_csv(synthetic_gait.pose_csv('SR02', 1)), 'side', 60)  # noqa: E731
    assert json.dumps(go()) == json.dumps(go())


# ---------------------------------------------------------------- the unified rows
def test_unified_rows_hold_every_recorded_sample_and_say_where_it_came_from(cli, clip, monkeypatch):  # noqa: F811
    aid, sid = ready(cli, route=True, fit=run_fit(skip=(50, 51)))
    vid = add(cli, aid, sid, clip).json()['id']
    fake_pose(monkeypatch)
    measured(cli, aid, vid)
    cli.post(f'{API}/athletes/{aid}/videos/{vid}/sync', json={'events': [{'video_s': 2, 'lap': 1}]})
    url = f'{API}/athletes/{aid}/sessions/{sid}/samples'
    b = cli.get(url, params={'metric': 'heart_rate'}).json()
    assert b['fields'] == list(movement.FIELDS) and len(b['rows']) == 398 and b['next'] is None
    r = b['rows'][0]
    assert set(r) == set(movement.FIELDS) and r['athlete_id'].startswith('ATH-') and aid not in json.dumps(b['rows']) and r['timestamp_utc'] == '2026-12-01T07:00:00.000+00:00'
    assert r['value'] == 140 and r['unit'] == '1/min' and r['stream_type'] == 'device' and 'heart_rate' in r['processing_method'] and r['quality_flag'] == 'ok'
    assert {x['timestamp_utc'][14:19] for x in b['rows']} & {'00:50', '00:51'} == set()         # the missing seconds stay missing
    src = b['sources']
    assert src['originals'][0]['sha256'] and src['videos'][0]['pose']['model'] and src['syncs'][0]['result']['status'] == 'aligned' and len(src['consents']) >= 4
    assert src['time']['utc_offset_min'] == 60 and src['originals'][0]['id'] == r['source_id'] and 'name' not in src['originals'][0]
    p = cli.get(url, params={'limit': 100}).json()
    assert len(p['rows']) == 100 and p['next'] == 100
    rows = cli.get(url + '.csv').text.splitlines()
    assert rows[0] == ','.join(movement.FIELDS) and {x.split(',')[4] for x in rows[1:]} == {'device', 'calculated', 'video'}           # the file has no speed, so that is calculated
    assert len({x.split(',')[2] for x in rows[1:]}) == len(rows) - 1                 # every sample has its own id
    assert _db(cli).execute('SELECT COUNT(*) FROM connector_marks').fetchone()[0] == 3


def test_a_foot_pod_with_its_own_clock_joins_the_session_marked(cli):  # noqa: F811
    aid, sid = ready(cli, video=False)
    from backend.atlas.connectors import canonical
    from backend.atlas.connectors.recordings import Series
    gw = _gateway(cli)
    n = 2000
    ses = canonical.Session('pod:1', 'recording', '2026-12-01', (START + dt.timedelta(seconds=10)).isoformat(), duration_s=n / 100, label='foot pod', synthetic=True)
    gw.record(aid, 'table_file', ses, [], [Series('acceleration.x', 'ax', 'g', [i * 10 for i in range(n)], [float(i % 5) for i in range(n)], None, 100.0)], None, by_file=True)
    x = next(s for s in line(cli, aid, sid)['streams'] if s['metric'] == 'acceleration.x')
    assert x['flag'] == 'clock_not_checked' and x['hz'] == 100 and x['samples'] == n and x['t_ms'][0] == 10_000            # its own rate is kept
    m = cli.get(f'{API}/athletes/{aid}/sessions/{sid}/moment', params={'t_ms': 10_034}).json()
    a = next(v for v in m['values'] if v['metric'] == 'acceleration.x')
    assert a['value'] == 3 and a['sample_ms'] == 10_030 and a['quality_flag'] == 'clock_not_checked'


def _gateway(c):
    import gc
    from backend.atlas.connectors.gateway import Gateway
    root = _root(c)
    return next(g for g in gc.get_objects() if isinstance(g, Gateway) and str(g.root).startswith(str(root)))


# ---------------------------------------------------------------- weather
@pytest.fixture
def towns(monkeypatch):
    """Two towns in place of the full GeoNames table, which is downloaded."""
    base = {'asciiname': '', 'country': 'PT', 'admin1': '', 'population': 1, 'elevation_m': 0, 'timezone': 'Europe/Lisbon'}
    t = {'1': {**base, 'geonameid': '1', 'name': 'Lisbon', 'lat': 38.7253, 'lon': -9.1500}, '2': {**base, 'geonameid': '2', 'name': 'Porto', 'lat': 41.1496, 'lon': -8.6109}}
    monkeypatch.setattr(places, 'table', lambda: (t, 'full'))


def test_weather_sends_only_the_towns_own_position(cli, monkeypatch, towns):  # noqa: F811
    asked = []

    def weather_at(pid, day, hhmm, **k):
        asked.append((places.get(pid)['name'], day, hhmm))
        return {'temp_c': 14.2, 'rh_pct': 71, 'wind_ms': 3.1, 'kind': 'observed', 'credit': 'Meteostat'}
    monkeypatch.setattr(environment, 'weather_at', weather_at)
    monkeypatch.setattr(environment, 'solar_hour', lambda p, h: {'solar_w_m2': 0.0, 'kind': 'model', 'source': 'nasa_power'})
    aid, sid = ready(cli, video=False)
    assert cli.post(f'{API}/athletes/{aid}/sessions/{sid}/weather').status_code == 422               # the route is not shared and no town is set
    allow(cli, aid, movement.ROUTE, 'share_coach')
    c = cli.post(f'{API}/athletes/{aid}/sessions/{sid}/weather').json()
    assert asked == [('Lisbon', '2026-12-01', '07:00')] and 'nearest listed town' in c['place_from'] and c['rows'][0]['kind'] == 'observed'
    s = {(x['metric'], x['context_kind']): x for x in line(cli, aid, sid)['streams'] if x['kind'] == 'context'}
    assert set(s) == {('environment.temperature', 'observed'), ('environment.humidity', 'observed'), ('environment.wind', 'observed'), ('environment.solar_radiation', 'model')}


def test_sunlight_is_read_with_the_unit_the_answer_states():
    class R(io.BytesIO):
        pass

    def answer(units, v=350.0):
        doc = {'properties': {'parameter': {'ALLSKY_SFC_SW_DWN': {'2026120112': v}}}, 'header': {'fill_value': -999.0}, 'parameters': {'ALLSKY_SFC_SW_DWN': {'units': units}}}
        return lambda *a, **k: json.dumps(doc).encode()
    hour, lisbon = dt.datetime(2026, 12, 1, 12, tzinfo=dt.timezone.utc), {'lat': 38.7, 'lon': -9.1}
    mp = pytest.MonkeyPatch()
    try:
        for units, v, want in (('Wh/m^2', 350.0, 350.0), ('MJ/m^2', 1.26, 350.0), ('sunny', 350.0, None), ('Wh/m^2', -999.0, None)):
            mp.setattr(environment, '_get', answer(units, v))
            got = environment.solar_hour(lisbon, hour)
            assert (got and got['solar_w_m2']) == want
    finally:
        mp.undo()


def test_nearest_town(towns):
    p, km = places.nearest(LAT, LON)
    assert p['name'] == 'Lisbon' and km < 5


# ---------------------------------------------------------------- deleting
def test_deleting_takes_everything_along(cli, clip, monkeypatch):  # noqa: F811
    aid, sid = ready(cli)
    vid = add(cli, aid, sid, clip).json()['id']
    fake_pose(monkeypatch)
    measured(cli, aid, vid)
    cli.post(f'{API}/athletes/{aid}/videos/{vid}/sync', json={'events': [{'video_s': 2, 'lap': 1}]})
    _gateway(cli).forget(aid, 'garmin')
    con = _db(cli)
    for t in ('connector_videos', 'connector_syncs', 'connector_marks', 'connector_context', 'connector_signals'):
        assert con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] == 0, t
    folder = _gateway(cli).root / aid
    assert not folder.exists() or not list(folder.iterdir())
