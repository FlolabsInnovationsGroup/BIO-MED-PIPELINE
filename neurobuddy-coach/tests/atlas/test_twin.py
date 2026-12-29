"""Digital twin (owner 2026-12-21 21:11Z): the switch (off = nothing installed), known-answer segment and joint angles
read back from the SYNTHETIC MS01 generator, the angle conventions, bone rules, track finding, and the routes."""
import importlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.atlas import gait, synthetic_p11 as sp, twin, twin_bench

ROOT = Path(__file__).resolve().parents[2]


def _motion(tmp_path, pid, k, sport):
    p = tmp_path / f'{pid}-{k}.csv'
    p.write_text(sp.multi_pose_csv(pid, k))
    track, why = twin.find_track(tmp_path, [p.name])
    assert track is not None, why
    m = twin.motion(track, sport)
    p.unlink()
    return m


def _arr(xs):
    return np.array([np.nan if x is None else x for x in xs], float)


# ------------------------------------------------------------------ conventions
def test_rest_angles_follow_the_convention():
    """Limbs from straight down, torso and head from straight up, forward (+z, the way the body faces) positive."""
    seg = twin.rig()['segments']
    assert set(seg) == set(twin.SEGMENTS) and len(seg) == 12
    # the Human Atlas body stands nearly straight: every rest angle within 6 degrees of its axis, the foot at ~90 (forward)
    for name, g in seg.items():
        want = 90 if g['kind'] == 'foot' else 0
        assert abs(g['rest_deg'] - want) < 6, (name, g['rest_deg'])
    assert -seg['thigh_r']['pivot'][0] == seg['thigh_l']['pivot'][0] > 0          # left = +x, right mirrors
    assert seg['shank_l']['parent'] == 'thigh_l' and seg['torso']['parent'] is None


@pytest.mark.parametrize('vec, way, d, want', [
    ((0.0, 1.0), 'down', 1, 0.0),              # image y points down: a limb hanging straight down
    ((1.0, 1.0), 'down', 1, 45.0),             # distal end forward of the joint (athlete faces +x in the video)
    ((1.0, 1.0), 'down', -1, -45.0),           # same picture, athlete faces the other way: now it is backward
    ((1.0, -1.0), 'up', 1, 45.0),              # torso leaning forward
    ((0.0, -1.0), 'up', 1, 0.0),
])
def test_segment_angle_known_answers(vec, way, d, want):
    assert twin.segment_angle(np.array([vec]), d, way)[0] == pytest.approx(want)


def test_joint_angles_known_answers():
    one = {k: np.array([0.0]) for k in twin.SEGMENTS}
    one.update(torso=np.array([30.0]), thigh_l=np.array([70.0]), shank_l=np.array([-40.0]), foot_l=np.array([80.0]),
               upperarm_l=np.array([-50.0]), forearm_l=np.array([150.0]))
    j = {k: float(v[0]) for k, v in twin.joints(one).items()}
    assert j['trunk'] == 30 and j['hip_l'] == 100 and j['knee_l'] == 110          # hip = thigh + torso; knee = thigh - shank
    assert j['ankle_l'] == pytest.approx(30)                                       # foot - shank - 90
    assert j['shoulder_l'] == -20 and j['elbow_l'] == pytest.approx(160)           # |150 - (-50)| wrapped = 160
    assert j['knee_r'] == 0 and j['hip_r'] == 30
    swim = {k: float(v[0]) for k, v in twin.joints({**one, 'torso': np.array([90.0]), 'upperarm_l': np.array([-120.0])}, 'swimming').items()}
    assert swim['shoulder_l'] == pytest.approx(330)                               # 0..360 round the shoulder
    assert 'round the shoulder' in twin.joint_label('shoulder_l', 'swimming')


@pytest.mark.parametrize('name, want', [
    ('Left femur', 'thigh'), ('Right patella', 'thigh'), ('Left tibia', 'shank'), ('Right fibula', 'shank'),
    ('Left tibialis anterior', None), ('Right fibularis longus', None), ('Left iliotibial tract', None),
    ('Proximal phalanx of right big toe', 'foot'), ('Left talus', 'foot'), ('Right humerus', 'upperarm'),
    ('Left radius', 'forearm'), ('Middle phalanx of left ring finger', 'forearm'), ('Occipital bone', 'head'),
    ('Left upper central secondary incisor tooth', 'head'), ('Third lumbar vertebra', None), ('Right seventh rib', None),
])
def test_bone_rules_use_whole_words(name, want):
    """Muscles filed under the skeletal system (tibialis, fibularis, iliotibial tract) must not move as bones."""
    assert twin.bone_segment(name) == want


# ------------------------------------------------------------------ known answers from the SYNTHETIC generator
@pytest.mark.parametrize('k', [1, 5])
def test_lifting_angles_known_answer(tmp_path, k):
    """Generator: knee flexion s*depth with the shank at 0.4 of it and the thigh at -0.6 (image convention), trunk lean
    s*38 (sessions 1-4) or s*33 (session 5); s runs 0..1..0 every 4 s."""
    m = _motion(tmp_path, 'MS01lift', k, 'weightlifting')
    depth = sp.MULTI['MS01lift']['depth'][k - 1]
    a, j = m['frames']['angles'], m['frames']['joints']
    assert np.nanmax(_arr(a['thigh_l'])) == pytest.approx(0.6 * depth, abs=1.5)
    assert np.nanmin(_arr(a['shank_l'])) == pytest.approx(-0.4 * depth, abs=1.5)
    assert np.nanmax(_arr(a['torso'])) == pytest.approx(38.0 if k < 5 else 33.0, abs=1.0)
    assert np.nanmax(_arr(j['knee_l'])) == pytest.approx(depth, abs=2.5)            # same as P03's vid.lift_knee_max_deg
    assert m['joint_ranges']['knee_l']['max'] == pytest.approx(depth, abs=2.5)
    assert m['placement'] == 'ground' and m['synthetic'] is True and m['facing'] == 'right'


def test_cycling_angles_known_answer(tmp_path):
    """Generator: trunk fixed at 45 degrees; knee most extended at the bottom = the session's bottom-dead-centre flexion."""
    for k in (1, 5):
        m = _motion(tmp_path, 'MS01cyc', k, 'cycling')
        assert np.nanmedian(_arr(m['frames']['angles']['torso'])) == pytest.approx(45.0, abs=0.5)
        assert m['joint_ranges']['knee_l']['min'] == pytest.approx(sp.MULTI['MS01cyc']['bdc'][k - 1], abs=2.5)
        assert m['placement'] == 'seated' and 'lift' not in m['frames']


def test_swimming_is_laid_face_down_and_says_so(tmp_path):
    m = _motion(tmp_path, 'MS01swim', 1, 'swimming')
    a = m['frames']['angles']
    assert m['assumed'] == ['torso'] and set(_arr(a['torso'])) == {90.0}
    for s in ('thigh_l', 'shank_r', 'foot_l', 'head'):
        assert all(v is None for v in a[s])
    assert 0.3 < m['coverage']['upperarm_l'] < 0.7                                # only above the water
    assert m['joint_ranges']['trunk']['assumed'] is True
    assert any('face down' in x for x in m['limits'])


def test_running_bounces_with_the_pelvis(tmp_path):
    m = _motion(tmp_path, 'MS01run', 1, 'running')
    lift = _arr(m['frames']['lift'])
    assert m['placement'] == 'bounce' and np.nanmedian(lift) == pytest.approx(0, abs=1e-6)
    assert 0.005 < np.nanmax(lift) - np.nanmin(lift) < 0.3                      # a few percent of leg length
    assert m['coverage']['upperarm_l'] == 0                                       # SR01 has no arm landmarks


def test_frames_are_resampled_to_at_most_60_per_second(tmp_path):
    m = _motion(tmp_path, 'MS01cyc', 1, 'cycling')
    t = m['frames']['t']
    assert m['fps'] <= twin.MAX_FPS and t[0] == 0 and len(t) == m['n_frames']
    assert all(len(v) == len(t) for v in m['frames']['angles'].values())
    assert set(m['frames']['joints']) == set(twin.JOINTS)


def test_unknown_sport_is_refused(tmp_path):
    p = tmp_path / 'x.csv'
    p.write_text(sp.multi_pose_csv('MS01cyc', 1))
    track, _ = twin.find_track(tmp_path, [p.name])
    with pytest.raises(ValueError):
        twin.motion(track, 'rowing')


# ------------------------------------------------------------------ tracks and sports
def test_find_track_prefers_the_pose_cache_and_explains_when_missing(tmp_path):
    assert twin.find_track(tmp_path, [])[0] is None
    (tmp_path / 'clip.mp4').write_bytes(b'not really a video')
    track, why = twin.find_track(tmp_path, ['clip.mp4'])
    assert track is None and 'pose-tracked' in why
    (tmp_path / 'lift.csv').write_text(sp.multi_pose_csv('MS01lift', 1))
    track, why = twin.find_track(tmp_path, ['clip.mp4', 'lift.csv'])
    assert track is not None and track['fps'] == pytest.approx(30.0) and len(track['t']) == 360
    cache = {'fps': 25.0, 't': [0.0, 0.04], 'xy': {n: [[1.0, 2.0], [None, None]] for n in gait.LANDMARKS},
             'vis': {n: [0.9, 0.0] for n in gait.LANDMARKS}, 'form': 'video', 'video': 'clip.mp4'}
    (tmp_path / '.pose-abc.json').write_text(json.dumps(cache))
    track, why = twin.find_track(tmp_path, ['clip.mp4', 'lift.csv'])
    assert track is not None and track['fps'] == 25.0                           # the video's pose cache wins


def test_sport_of_reads_p11_entries(tmp_path):
    assert twin.sport_of('P03', 'gait', tmp_path, []) == 'running'
    assert twin.sport_of('P03', 'swimming', tmp_path, []) == 'swimming'
    files = sp.files('event', 'MS01cyc', 1)
    for name, data in files:
        (tmp_path / name).write_bytes(data)
    assert twin.sport_of('P11', 'event', tmp_path, [n for n, _ in files]) == 'cycling'
    assert twin.sport_of('P05', 'sleep', tmp_path, []) is None


# ------------------------------------------------------------------ switch and routes
def _client(tmp_path, monkeypatch, on):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('NEUROBUDDY_AI_API_URL', raising=False)
    monkeypatch.delenv('NEUROBUDDY_AI_PROVIDER', raising=False)
    if on:
        monkeypatch.setenv('ATLAS_TWIN', '1')
    else:
        monkeypatch.delenv('ATLAS_TWIN', raising=False)
    sys.modules.pop('backend.app', None)
    return TestClient(importlib.import_module('backend.app').app)


def test_switch_off_installs_nothing(tmp_path, monkeypatch):
    cli = _client(tmp_path, monkeypatch, on=False)
    assert cli.get('/api/v3/twin/status').status_code == 404
    assert cli.get('/api/v3/twin/rig').status_code == 404
    assert cli.get('/api/v3/health').status_code in (200, 404)        # the rest of the app is untouched


def test_routes_replay_a_p03_and_a_p11_recording(tmp_path, monkeypatch):
    cli = _client(tmp_path, monkeypatch, on=True)
    s = cli.get('/api/v3/twin/status').json()
    assert s['enabled'] is True and s['engine_version'] == twin.ENGINE_VERSION
    assert len(cli.get('/api/v3/twin/rig').json()['segments']) == 12
    team = cli.post('/api/v3/teams', json={'name': 'Twin team'}).json()['id']
    ath = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'Synthetic MS01'}).json()['id']

    def shelf(pipeline, module, protocol, files):
        sh = cli.post('/api/v3/shelves', json={'athlete_id': ath, 'pipeline_id': pipeline, 'module_id': module, 'role': 'baseline',
                                               'protocol': protocol, 'label': f'{module} 1', 'measurement_date': '2026-09-10'}).json()
        r = cli.post(f'/api/v3/shelves/{sh["id"]}/files', files=[('uploads', (n, d, 'application/octet-stream')) for n, d in files])
        assert r.status_code == 201, r.text
        return sh['id']

    lift = shelf('P03', 'lifting', 'back_squat', [('lift1.csv', sp.multi_pose_csv('MS01lift', 1).encode())])
    event = shelf('P11', 'event', 'cycling_20_km_time_trial', sp.files('event', 'MS01cyc', 1))
    hrv = cli.post('/api/v3/shelves', json={'athlete_id': ath, 'pipeline_id': 'P01', 'module_id': 'hrv', 'role': 'baseline',
                                            'protocol': 'resting', 'label': 'hrv'}).json()['id']
    a = cli.get(f'/api/v3/twin/athletes/{ath}').json()
    recs = {r['shelf_id']: r for r in a['recordings']}
    assert set(recs) == {lift, event}                                     # P01 has no movement
    assert recs[lift]['sport'] == 'weightlifting' and recs[lift]['ready'] and recs[lift]['synthetic']
    assert recs[event]['sport'] == 'cycling' and recs[event]['ready']
    assert a['settings']['regular']['available'] is True and a['settings']['ct_scan']['available'] is False
    assert a['prediction']['available'] is False

    m = cli.get(f'/api/v3/twin/shelves/{lift}/motion').json()
    assert m['sport'] == 'weightlifting' and m['shelf_id'] == lift
    assert m['joint_ranges']['knee_l']['max'] == pytest.approx(sp.MULTI['MS01lift']['depth'][0], abs=2.5)
    assert cli.get(f'/api/v3/twin/shelves/{event}/motion').json()['placement'] == 'seated'
    assert cli.get(f'/api/v3/twin/shelves/{hrv}/motion').status_code == 404

    empty = cli.post('/api/v3/shelves', json={'athlete_id': ath, 'pipeline_id': 'P03', 'module_id': 'swimming', 'role': 'baseline',
                                              'protocol': 'freestyle_100m', 'label': 'no files yet'}).json()['id']
    r = cli.get(f'/api/v3/twin/shelves/{empty}/motion')
    assert r.status_code == 409 and 'No video or pose track' in r.json()['detail']
    assert cli.get('/api/v3/twin/athletes/00000000-0000-0000-0000-000000000000').status_code == 404


def test_page_loads_the_twin_after_the_body_and_stays_inert_without_the_switch():
    idx = (ROOT / 'Index.html').read_text()
    assert idx.index('v2/body3d.js') < idx.index('v2/twin.js')
    js = (ROOT / 'v2' / 'twin.js').read_text()
    assert "api('/v3/twin/status')" in js and 'if (!s?.enabled) return;' in js
    rig = (ROOT / 'v2' / 'twin-rig.js').read_text()
    assert 'three-atlas' not in rig and 'document' not in rig                 # the rig file runs without three.js or a page


# ------------------------------------------------------------------ benchmarks (owner 2026-12-21 22:30Z)


@pytest.mark.parametrize('value, bench, want_value, want_text', [
    (175.0, {'kind': 'mean_sd', 'mean': 166.8, 'sd': 10.7}, 8.2, 'within 1 SD'),
    (190.0, {'kind': 'mean_sd', 'mean': 166.8, 'sd': 10.7}, 23.2, 'more than 2 SD above'),
    (24.0, {'kind': 'range', 'low': 30.0, 'high': 40.0}, -6.0, '6.0 below the range'),
    (35.0, {'kind': 'range', 'low': 30.0, 'high': 40.0}, 0.0, 'inside the range'),
    (43.5, {'kind': 'range', 'low': 30.0, 'high': 40.0}, 3.5, '3.5 above the range'),
    (70.3, {'kind': 'at_least', 'line': 90.0}, -19.7, '19.7 short of the line'),
    (95.0, {'kind': 'at_least', 'line': 90.0}, 5.0, 'past the line'),
    (12.0, {'kind': 'none'}, None, 'no published ideal'),
])
def test_distance_from_the_benchmark_known_answers(value, bench, want_value, want_text):
    d = twin_bench.distance(value, bench)
    assert d['value'] == (pytest.approx(want_value) if want_value is not None else None)
    assert want_text in d['text']


def test_benchmarks_read_back_the_synthetic_stories(tmp_path):
    """Cycling: saddle raised before session 5 -> knee at the bottom 24 deg, below the 30-40 deg pedalling range;
    lifting: the squat depth line is 90 deg; running: the published cohort values are exactly P03's."""
    def bench(pid, k, sport):
        p = tmp_path / f'{pid}-{k}.csv'
        p.write_text(sp.multi_pose_csv(pid, k))
        track, _ = twin.find_track(tmp_path, [p.name])
        b = twin_bench.benchmarks(track, sport, twin.motion(track, sport))
        p.unlink()
        return {r['key']: r for r in b['rows']}, b
    cyc1, _ = bench('MS01cyc', 1, 'cycling')
    cyc5, b = bench('MS01cyc', 5, 'cycling')
    assert cyc1['knee_bdc']['distance']['value'] == 0.0
    assert cyc5['knee_bdc']['value'] == pytest.approx(sp.MULTI['MS01cyc']['bdc'][4], abs=2.5)
    assert cyc5['knee_bdc']['distance']['value'] < 0 and 'below the range' in cyc5['knee_bdc']['distance']['text']
    assert {'ferrer_roca', 'holmes', 'bini'} <= set(b['sources']) and all(s['short'] for s in b['sources'].values())
    assert cyc5['knee_tdc']['compared'] is False
    lift, _ = bench('MS01lift', 1, 'weightlifting')
    assert lift['thigh_depth']['value'] == pytest.approx(0.6 * sp.MULTI['MS01lift']['depth'][0], abs=1.5)
    assert lift['thigh_depth']['distance']['value'] == pytest.approx(lift['thigh_depth']['value'] - 90, abs=0.01)
    assert lift['knee_max']['compared'] is False                          # no single ideal for training
    run, b = bench('MS01run', 1, 'running')
    assert run['cadence_spm']['benchmark']['mean'] == gait.LITERATURE['cadence_spm'][0] == 166.8
    assert run['cadence_spm']['compared'] is True                         # SR01 runs at 11 km/h, inside 9-13
    assert run['vertical_osc_pct_leg']['compared'] is False               # no comparable number published
    swim, b = bench('MS01swim', 1, 'swimming')
    assert swim['stroke_rate']['compared'] is False and 'single ideal' in b['note']


def test_running_outside_the_cohort_speed_is_not_compared(tmp_path):
    p = tmp_path / 'run.csv'
    p.write_text(sp.multi_pose_csv('MS01run', 1))
    track, _ = twin.find_track(tmp_path, [p.name])
    track['meta'] = {**track['meta'], 'speed_kmh': '16'}               # the cohort ran 10-12 km/h
    rows = {r['key']: r for r in twin_bench.benchmarks(track, 'running')['rows']}
    assert rows['cadence_spm']['compared'] is False and '16 km/h' in rows['cadence_spm']['distance']['text']


def test_reference_footage_column_known_answer():
    rows = [{'key': 'cadence_spm', 'value': 180.0}, {'key': 'trunk_lean_deg', 'value': 6.0}]
    refs = [{'label': 'A', 'values': {'cadence_spm': 170.0, 'trunk_lean_deg': 5.9}},
            {'label': 'B', 'values': {'cadence_spm': 172.0}}]
    out = {r['key']: r['reference'] for r in twin_bench.with_reference(rows, refs)}
    assert out['cadence_spm']['mean'] == 171.0 and out['cadence_spm']['n'] == 2
    assert out['cadence_spm']['z'] == pytest.approx((180 - 171) / 2.0)             # SD 1.41 floored at gait's 2.0
    assert 'outside' in out['cadence_spm']['text']
    assert out['trunk_lean_deg']['z'] is None and out['trunk_lean_deg']['n'] == 1


def test_motion_carries_the_pose_and_the_video_clock(tmp_path):
    m = _motion(tmp_path, 'MS01lift', 1, 'weightlifting')
    pts = m['frames']['points']
    assert set(pts) == set(twin.POINTS) and all(len(v) == m['n_frames'] for v in pts.values())
    assert m['video_t0'] == 0.0 and m['coords']['width'] == 1280.0 and m['coords']['height'] == 720.0


def test_routes_serve_the_video_and_the_benchmarks(tmp_path, monkeypatch):
    cli = _client(tmp_path, monkeypatch, on=True)
    team = cli.post('/api/v3/teams', json={'name': 'Twin team'}).json()['id']
    ath = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'Synthetic MS01'}).json()['id']

    def shelf(role, label, files, module='gait', protocol='treadmill'):
        sh = cli.post('/api/v3/shelves', json={'athlete_id': ath, 'pipeline_id': 'P03', 'module_id': module, 'role': role,
                                               'protocol': protocol, 'label': label}).json()
        r = cli.post(f'/api/v3/shelves/{sh["id"]}/files', files=[('uploads', (n, d, 'application/octet-stream')) for n, d in files])
        assert r.status_code == 201, r.text
        return sh['id']
    run = shelf('baseline', 'run 1', [('run1.csv', sp.multi_pose_csv('MS01run', 1).encode())])
    shelf('reference', 'ref A', [('run4.csv', sp.multi_pose_csv('MS01run', 4).encode())])
    shelf('reference', 'ref B', [('run5.csv', sp.multi_pose_csv('MS01run', 5).encode())])
    m = cli.get(f'/api/v3/twin/shelves/{run}/motion').json()
    rows = {r['key']: r for r in m['benchmarks']['rows']}
    assert rows['cadence_spm']['reference']['n'] == 2 and rows['cadence_spm']['benchmark']['mean'] == 166.8
    assert m['video']['available'] is False and 'pose file only' in m['video']['note']
    assert cli.get(f'/api/v3/twin/shelves/{run}/video').status_code == 404
    # a video file on a shelf is served (byte ranges, so the page can seek)
    vid = tmp_path / 'clip.webm'
    if subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=black:s=64x48:d=5', '-r', '10',
                       '-c:v', 'libvpx', str(vid)], capture_output=True).returncode != 0:
        pytest.skip('ffmpeg with libvpx not available')
    lift = shelf('baseline', 'lift', [('lift.webm', vid.read_bytes()), ('lift.csv', sp.multi_pose_csv('MS01lift', 1).encode())],
                 module='lifting', protocol='back_squat')
    m = cli.get(f'/api/v3/twin/shelves/{lift}/motion').json()
    assert m['video']['available'] is True and m['video']['overlay'] is False      # pose came from the CSV
    r = cli.get(m['video']['url'], headers={'Range': 'bytes=0-9'})
    assert r.status_code == 206 and len(r.content) == 10 and r.headers['content-type'] == 'video/webm'


# ------------------------------------------------------------------ hands, viewing side, swimming direction (owner 2026-12-29)
@pytest.mark.parametrize('sport, exercise, grip', [
    ('weightlifting', 'lift_overhead_press', 'overhand'), ('weightlifting', 'lift_bench_press_side', 'overhand'),
    ('weightlifting', 'lift_squat', 'overhand'), ('weightlifting', 'lift_bent_over_row', 'overhand'),
    ('weightlifting', 'underhand_barbell_row', 'underhand'), ('weightlifting', 'dumbbell_bench_press', 'neutral'),
    ('weightlifting', None, 'neutral'), ('running', 'sprint', 'neutral'), ('cycling', None, 'neutral'), ('swimming', 'swim_freestyle', 'overhand'),
])
def test_the_grip_is_an_assumption_per_exercise(sport, exercise, grip):
    h = twin.hands(sport, exercise)
    assert h['grip'] == grip and h['pronation_deg'] == {'overhand': 180, 'neutral': 90, 'underhand': 0}[grip]
    assert 'not measured' in h['note']


def test_the_assumed_grip_is_stated_and_changes_no_angle(tmp_path):
    p = tmp_path / 'lift.csv'
    p.write_text(sp.multi_pose_csv('MS01lift', 1))
    track, _ = twin.find_track(tmp_path, [p.name])
    press, plain = twin.motion(track, 'weightlifting', 'overhead_press'), twin.motion(track, 'weightlifting')
    assert press['hands']['assumed'] is True and press['hands']['note'] in press['limits']
    assert press['frames']['angles'] == plain['frames']['angles'] and press['frames']['points'] == plain['frames']['points']
    side_on = {k for k, v in press['joint_ranges'].items() if v['side_on']}      # with a bar the elbows point at the camera: not measured
    assert side_on == {'shoulder_l', 'shoulder_r', 'elbow_l', 'elbow_r'} and not any(v['side_on'] for v in plain['joint_ranges'].values())
    for k, v in press['joint_ranges'].items():
        assert v['min'] is None if k in side_on else v == plain['joint_ranges'][k]


def _node(script):
    out = subprocess.run(['node', '--input-type=module', '-e', script], capture_output=True, text=True, cwd=ROOT / 'v2')
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_palms_face_the_right_way_known_answers():
    """The fingers curl towards the palm, so the fingertip lies on the palm side of the forearm line. Known answers, for
    both hands: arms straight up with an overhand grip = palms FORWARD (+z); without the turn they faced backwards.
    Arms hanging, neutral = palms towards the body. The wrist, which is measured, must not move."""
    rig = json.dumps(twin.rig())
    r = _node(f"""
import * as R from './twin-rig.js';
const rig = {rig}, seq = R.order(rig), J = {json.dumps({'tip': twin.REST_JOINTS['fingertip']})}, out = {{}};
for (const side of ['l', 'r']) for (const [name, arm, turn] of [['up_overhand', 180, 180], ['up_rest', 180, 0], ['down_neutral', 0, 90], ['down_overhand', 0, 180]]) {{
  const f = 'forearm_' + side, g = rig.segments[f], P = R.pose(rig, seq, {{['upperarm_' + side]: arm, [f]: arm}});
  const m = side === 'r' ? -1 : 1, a = R.twistAngle(g, turn), tip = [m * J.tip[0], J.tip[1], J.tip[2]];
  const wrist = R.place(rig, f, P, R.twist(g, a, g.twist_end)), same = R.place(rig, f, P, g.twist_end), end = R.place(rig, f, P, R.twist(g, a, tip));
  out[name + '_' + side] = {{dx: (end[0] - wrist[0]) * m, dz: end[2] - wrist[2], dy: end[1] - wrist[1], moved: Math.hypot(...wrist.map((v, i) => v - same[i]))}};
}}
console.log(JSON.stringify(out));""")
    for s in 'lr':
        assert r[f'up_overhand_{s}']['dz'] > 0.05 and r[f'up_overhand_{s}']['dy'] > 0.1      # fingers up, palm forward
        assert r[f'up_rest_{s}']['dz'] < -0.05                                                # the fault that was reported
        assert r[f'down_neutral_{s}']['dx'] < -0.03             # towards the body on both sides (7 cm of palm side less 3 cm, as the arm hangs a little outwards)
        assert r[f'down_overhand_{s}']['dz'] < -0.05                                          # row: palms towards the legs
        assert all(v['moved'] < 1e-9 for k, v in r.items())


def test_the_camera_stands_on_the_side_that_was_filmed():
    """Seen from side s (x), screen right is -s along z; the body faces +z, so it must face the way the athlete faces."""
    r = _node("import {cameraSide} from './twin-rig.js'; console.log(JSON.stringify([cameraSide('right'), cameraSide('left'), cameraSide(undefined)]))")
    assert r == [-1, 1, 1]
    js = (ROOT / 'v2' / 'twin.js').read_text()
    assert js.count('T.view.fit(') == 2 and "T.view.fit('three-quarter', m)" in js and 'T.view.fit(v.dataset.twview, T.motion)' in js      # opening, camera buttons
    assert 'R.cameraSide(m?.facing)' in js


@pytest.mark.parametrize('way', [1, -1])
def test_a_swimmer_faces_the_way_the_body_lies_not_the_pointed_toes(way):
    """Shoulders ahead of the hips; pointed toes trail behind the heels; only one ear seen. The arm reaching ahead of the
    shoulder is 180 deg (reaching forward) whichever way the swimmer goes."""
    n = 60
    at = {'left_hip': 300, 'right_hip': 300, 'left_shoulder': 400, 'right_shoulder': 400, 'left_elbow': 430, 'left_wrist': 460,
          'left_heel': 150, 'left_foot_index': 130, 'nose': 420, 'left_ear': 425}
    track = {'fps': 30.0, 't': np.arange(n) / 30, 'meta': {},
             'xy': {k: np.full((n, 2), (500 + way * x, 200.0)) for k, x in at.items()}, 'vis': {k: np.ones(n) for k in at}}
    m = twin.motion(track, 'swimming')
    assert m['facing'] == ('right' if way > 0 else 'left')
    assert m['joint_ranges']['shoulder_l']['min'] == m['joint_ranges']['shoulder_l']['max'] == 180.0
