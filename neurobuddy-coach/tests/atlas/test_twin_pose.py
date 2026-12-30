"""What the twin draws (owner 2026-12-29: "bench press is entirely off, sprinting is off, swimming is not functional").
Known answers on SYNTHETIC movements: the bar path, the arms that reach it, a leg the tracker puts on the other leg, a
crawl seen only under water, and the skin that belongs to each limb. The measured angles themselves must not change."""
import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from backend.atlas import twin, twin_pose as tp

ROOT = Path(__file__).resolve().parents[2]
FPS = 60.0
UPPER, FORE = (float(np.linalg.norm(np.subtract(twin.REST_JOINTS[a], twin.REST_JOINTS[b]))) for a, b in (('elbow', 'shoulder'), ('wrist', 'elbow')))


def _gap(a, b):
    return np.abs((np.asarray(a) - np.asarray(b) + 180) % 360 - 180)


def _node(script):
    out = subprocess.run(['node', '--input-type=module', '-e', script], capture_output=True, text=True, cwd=ROOT / 'v2')
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# ------------------------------------------------------------------ the bar
def test_two_bones_reach_the_wrist_with_unchanged_lengths():
    t = np.array([[0.1, 0.4, 0.1], [0.12, 0.15, 0.1], [0.05, -0.3, 0.05], [0.2, 0.0, 0.2]])
    u, f = tp.two_bones(t, (0.7, -0.6, 0.3), UPPER, FORE)
    assert np.allclose(np.linalg.norm(u, axis=1), 1) and np.allclose(np.linalg.norm(f, axis=1), 1)
    assert np.allclose(UPPER * u + FORE * f, t, atol=1e-9)
    far, _ = tp.two_bones(np.array([[0.0, 5.0, 0.0]]), (0.7, -0.6, 0.3), UPPER, FORE)       # out of reach: nearly straight, along the line
    assert far[0, 1] > 0.98


def _lying(d=1, hide_far=False):
    """A bench press from a slanted camera: 200 px trunk, the far side 60 px higher and 40 px to the side, elbows flared
    towards the camera (so they hang BELOW the shoulders in the picture), bar 0.40 -> 0.12 -> 0.40 m over the shoulders."""
    n = 240
    up = 0.26 + 0.14 * np.cos(2 * np.pi * np.arange(n) / 120)
    seg = {}
    for side, off in (('left', (0, 0)) if d < 0 else ('left', (40, -60)), ('right', (40, -60)) if d < 0 else ('right', (0, 0))):
        o = np.array(off, float)
        put = lambda x, y: np.column_stack([np.full(n, 0.0) + d * np.asarray(x), np.full(n, 0.0) + y]) + [d * o[0] + 1000, o[1] + 500]
        spread = 30 if off == (0, 0) else -30                         # the hands are wider apart than the shoulders
        seg[f'{side}_shoulder'], seg[f'{side}_hip'] = put(0, 0), put(200, 0)
        seg[f'{side}_wrist'] = put(0.1 * 400 - spread * 0.5, -up * 400 + spread)
        seg[f'{side}_elbow'] = put(10, spread + 20)
    if hide_far:
        far = 'left' if d > 0 else 'right'
        seg[f'{far}_wrist'][60:120] = np.nan
    return seg, up


@pytest.mark.parametrize('d', [1, -1])
@pytest.mark.parametrize('hide', [False, True])
def test_the_bar_path_cancels_the_slant_of_the_camera(d, hide):
    seg, up = _lying(d, hide)
    path, seen = tp.bar_path(seg, d, 'right' if d > 0 else 'left')
    assert np.allclose(path[:, 0], 0.1, atol=0.005) and np.allclose(path[:, 1], up, atol=0.005)
    assert seen.sum() == (180 if hide else 240)


def test_bench_arms_hold_the_bar_over_the_chest_and_elbows_go_out():
    up = np.linspace(0.12, 0.45, 20)
    arms = tp.arms_on_the_bar('bench_press', np.column_stack([np.full(20, 0.1), up]), np.full(20, -90.0), twin.REST_JOINTS)
    half = tp.BAR['bench_press'][0]
    for s, m in (('l', 1), ('r', -1)):
        wrist = UPPER * arms[f'upperarm_{s}'] + FORE * arms[f'forearm_{s}'] + [m * twin.REST_JOINTS['shoulder'][0], 0, 0]
        assert np.allclose(wrist, np.column_stack([np.full(20, m * half), up, np.full(20, 0.1)]), atol=0.02)
        assert (m * arms[f'upperarm_{s}'][:10, 0] > 0.4).all()                 # out to the side
        assert (arms[f'forearm_{s}'][:, 1] > 0.75).all()                       # the forearm stands up under the bar


def test_a_bench_press_lies_on_a_bench_and_a_lost_leg_does_not_shoot_out():
    seg, _ = _lying()
    n = 240
    a = {k: np.full(n, np.nan) for k in twin.SEGMENTS}
    a['torso'] = np.full(n, -88.0)
    a['thigh_r'], a['shank_r'] = np.full(n, 85.0), np.full(n, -5.0)
    a['thigh_r'][100:140] = a['shank_r'][90:150] = np.nan                       # the near leg is lost for a while
    a['thigh_l'], a['shank_l'] = np.full(n, 88.0), np.full(n, 60.0)            # the far ankle is put on the bench by mistake
    r = tp.drawn(a, seg, 'weightlifting', 'bench_press', FPS, 1, twin.REST_JOINTS)
    assert r['scene'] == {'bench': True, 'bar': 'hands'}
    for s in 'lr':
        assert np.allclose(r['angles'][f'thigh_{s}'], 85) and np.allclose(r['angles'][f'shank_{s}'], -5) and (r['angles'][f'foot_{s}'] == 90).all()
    assert r['estimated']['left leg'].all() and r['estimated']['right leg'][100:140].all() and not r['estimated']['right leg'][:90].any()
    assert r['estimated']['left arm'].all() and any('one side view cannot measure' in x for x in r['notes'])


# ------------------------------------------------------------------ running
def _run(n=720, hz=1.5):
    ph = 2 * np.pi * hz * np.arange(n) / FPS
    a = {k: np.zeros(n) for k in twin.SEGMENTS}
    for s, o in (('l', 0), ('r', np.pi)):
        a[f'thigh_{s}'] = 12 + 32 * np.cos(ph + o)
        a[f'shank_{s}'] = -35 + 40 * np.cos(ph + o - 1.2)
        a[f'foot_{s}'] = a[f'shank_{s}'] + 90
        a[f'upperarm_{s}'] = -15 - 30 * np.cos(ph + o)
        a[f'forearm_{s}'] = a[f'upperarm_{s}'] + 95
    return a


def test_a_clean_run_is_drawn_exactly_as_measured():
    a = _run()
    r = tp.drawn(a, {}, 'running', None, FPS, 1, twin.REST_JOINTS)
    assert not any(v.any() for v in r['estimated'].values())
    assert all(np.allclose(r['angles'][k], a[k]) for k in a)


def test_both_legs_on_one_leg_and_holes_are_put_right():
    true, a = _run(), _run()
    bad = np.zeros(720, bool)
    for at in (130, 290, 455):                                                  # 6 frames each with the left leg on the right one
        a['thigh_l'][at:at + 6], a['shank_l'][at:at + 6] = true['thigh_r'][at:at + 6], true['shank_r'][at:at + 6]
        bad[at:at + 6] = True
    a['shank_r'][350:365] = np.nan
    assert np.abs(a['thigh_l'] - true['thigh_l']).max() > 40
    keep = {k: v.copy() for k, v in a.items()}
    r = tp.drawn(a, {}, 'running', None, FPS, 1, twin.REST_JOINTS)
    for k in ('thigh_l', 'shank_l', 'shank_r', 'thigh_r'):
        assert np.abs(r['angles'][k] - true[k]).max() < 10, k          # the fault was over 40; under OUTLIER_DEG it cannot be told apart
    assert r['estimated']['right leg'][350:365].all() and not r['estimated']['right leg'][:300].any()
    assert r['estimated']['left leg'].mean() < 0.08
    assert all(np.array_equal(a[k], keep[k], equal_nan=True) for k in a)        # what was measured is not touched


def test_the_rhythm_of_the_strides():
    a = _run(hz=1.3)
    ph = tp.stride_phase(a['thigh_l'], a['thigh_r'], FPS)
    assert ph[-1] == pytest.approx(1.3 * 719 / 60, abs=0.15)
    assert tp.stride_phase(np.full(300, 10.0), np.full(300, 10.0), FPS) is None


def test_an_unusual_stride_is_real_and_stays_as_measured():
    """One higher knee lift (35 degrees more, as over a hurdle) in a clean run is a movement, not a tracker slip."""
    a = _run()
    peak = 360                                                                  # the left thigh is furthest forward here
    a['thigh_l'] = a['thigh_l'] + 35 * np.exp(-0.5 * ((np.arange(720) - peak) / 6.0) ** 2)
    r = tp.drawn(a, {}, 'running', None, FPS, 1, twin.REST_JOINTS)
    assert np.allclose(r['angles']['thigh_l'], a['thigh_l']) and not r['dropped']['thigh_l'].any()


@pytest.mark.parametrize('n, fps', [(12, 5.0), (9, 4.0), (14, 6.0), (15, 7.0), (20, 1.0), (40, 1.0), (3, 60.0)])
def test_short_and_slow_clips_still_open(n, fps):
    rng = np.random.default_rng(1)
    a = {k: 20 * rng.standard_normal(n) for k in twin.SEGMENTS}
    r = tp.drawn(a, {}, 'running', None, fps, 1, twin.REST_JOINTS)
    assert np.isfinite(r['angles']['thigh_l']).all()


# ------------------------------------------------------------------ front crawl
def _swim(hz=0.64, n=1200, seen=0.35):
    """Both arms turning evenly, half a stroke apart, tracked only for part of the pull, and not in every stroke."""
    rng = np.random.default_rng(3)
    a, true, wrist = {}, {}, {}
    for s, o in (('l', 0.0), ('r', 0.5)):
        ph = hz * np.arange(n) / FPS + o
        u = (60 - 360 * ph + 180) % 360 - 180
        q = (ph + 0.5) % 1 - 0.5
        shown = np.isin(np.floor(ph + 0.5), np.where(rng.random(40) < 0.75)[0]) & (q > -seen / 2) & (q < seen / 2)
        true[s] = u
        a[f'upperarm_{s}'] = np.where(shown, u, np.nan)
        a[f'forearm_{s}'] = np.where(shown, u + 20, np.nan)
        wrist[s] = np.where(shown, u + 9, np.nan)
    return a, true, wrist


def test_the_whole_crawl_stroke_from_the_pulls_that_were_seen():
    a, true, wrist = _swim()
    out, est, info, _, turns = tp.crawl(a, wrist, FPS)
    assert info['rate_cpm'] == pytest.approx(38.4, abs=0.6) and turns
    for s in 'lr':
        u, seen = out[f'upperarm_{s}'], np.isfinite(a[f'upperarm_{s}'])
        assert np.median(_gap(u, true[s])[seen]) < 5
        assert np.percentile(_gap(u, true[s]), 95) < 40                          # the unseen part: an even turn
        step = (np.diff(u) + 180) % 360 - 180
        assert np.degrees(np.radians(step)).max() < 6 and step.sum() == pytest.approx(-360 * 0.64 * 1199 / 60, rel=0.05)      # always the same way round
        assert est[f'upperarm_{s}'][~seen].all()
    assert np.median(_gap(out['upperarm_l'], out['upperarm_r'])) > 140          # the arms take turns


def test_too_few_pulls_hold_the_swimmer_still_and_say_so():
    a = {k: np.full(300, np.nan) for k in twin.SEGMENTS}
    a['torso'] = np.full(300, 90.0)
    seg = {f'{s}_{j}': np.full((300, 2), np.nan) for s in ('left', 'right') for j in ('shoulder', 'wrist')}
    r = tp.drawn(a, seg, 'swimming', None, FPS, 1, twin.REST_JOINTS)
    assert r['angles']['upperarm_l'] is None and 'stroke' not in r['scene'] and any('held still' in x for x in r['notes'])


@pytest.mark.parametrize('stroke', ['swim_breaststroke', 'swim butterfly', '100m backstroke'])
def test_only_front_crawl_gets_the_crawl_stroke(stroke):
    a, _, wrist = _swim()
    a = {**{k: np.full(1200, np.nan) for k in twin.SEGMENTS}, **a, 'torso': np.full(1200, 90.0)}
    seg = {f'{long}_shoulder': np.zeros((1200, 2)) for long in ('left', 'right')}
    for s, long in tp.SIDES:
        seg[f'{long}_wrist'] = 100 * np.column_stack([np.sin(np.radians(wrist[s])), np.cos(np.radians(wrist[s]))])
    assert 'stroke' in tp.drawn(a, seg, 'swimming', None, FPS, 1, twin.REST_JOINTS, 'swim_freestyle')['scene']
    r = tp.drawn(a, seg, 'swimming', None, FPS, 1, twin.REST_JOINTS, stroke)
    assert 'stroke' not in r['scene'] and r['angles']['upperarm_l'] is None


def _crawler(stroke='swim_freestyle', **more):
    a, true, wrist = _swim()
    a = {**{k: np.full(1200, np.nan) for k in twin.SEGMENTS}, **a, 'torso': np.full(1200, 90.0), **more}
    seg = {f'{long}_shoulder': np.zeros((1200, 2)) for long in ('left', 'right')}
    for s, long in tp.SIDES:
        seg[f'{long}_wrist'] = 100 * np.column_stack([np.sin(np.radians(wrist[s])), np.cos(np.radians(wrist[s]))])
    return a, tp.drawn(a, seg, 'swimming', None, FPS, 1, twin.REST_JOINTS, stroke)


def test_the_kick_is_six_beats_in_time_with_the_arms_and_always_an_estimate():
    a, r = _crawler()
    g, t = r['angles'], np.arange(1200) / FPS
    for s in 'lr':
        thigh, shank, foot = g[f'thigh_{s}'], g[f'shank_{s}'], g[f'foot_{s}']
        power = np.abs(np.fft.rfft((thigh - thigh.mean()) * np.hanning(1200), 24000))
        assert np.fft.rfftfreq(24000, 1 / FPS)[power.argmax()] == pytest.approx(3 * 0.64, rel=0.02)      # 3 kicks of each leg per stroke
        assert -110 < thigh.min() < thigh.max() < -65                          # small, around the line of the trunk (-90)
        bend = thigh - shank
        assert bend.min() >= -1e-9 and 25 < bend.max() < 45                    # a knee only bends backwards
        depth = np.cos(np.radians(thigh)) + np.cos(np.radians(shank))          # towards the floor of the pool, in thigh lengths
        low = depth > np.percentile(depth, 97)
        assert bend[low].max() < 6                                             # straight when the foot is deepest
        assert 0.25 < depth.max() - depth.min() < 1.1
        assert np.allclose(foot - shank, 25)                                   # toes pointed back
        assert np.isnan(a[f'thigh_{s}']).all()
    assert np.corrcoef(g['thigh_l'], g['thigh_r'])[0, 1] < -0.95               # one leg down, the other up
    assert r['estimated']['left leg'].all() and r['estimated']['right leg'].all()
    assert r['scene']['kick'] == {'estimated': True, 'beats_per_stroke': 6}
    assert any('estimate, not a measurement' in x for x in r['notes'])


def test_the_foot_is_deepest_where_the_example_clip_shows_it():
    t = np.arange(0, 2, 0.001)
    g = tp.kick({'l': t - 0.5, 'r': t}, np.full(len(t), 90.0))
    for s, clock in (('l', t - 0.5), ('r', t)):
        depth = np.cos(np.radians(g[f'thigh_{s}'])) + np.cos(np.radians(g[f'shank_{s}']))
        off = (3 * clock[depth.argmax()] - tp.KICK_AT + 0.5) % 1 - 0.5
        assert abs(off) < 0.06


def test_no_kick_for_other_strokes_without_a_rhythm_or_over_measured_legs():
    for stroke in ('swim_breaststroke', 'swim butterfly', '100m backstroke'):
        _, r = _crawler(stroke)
        assert r['angles']['thigh_l'] is None and 'kick' not in r['scene'] and any('held still' in x for x in r['notes'])
    seen = np.full(1200, -80.0)
    _, r = _crawler(**{f'{p}_{s}': seen for p in ('thigh', 'shank') for s in 'lr'})
    assert np.array_equal(r['angles']['thigh_l'], seen) and 'kick' not in r['scene']


def test_the_typed_stroke_is_read(tmp_path):
    (tmp_path / 'e.json').write_text(json.dumps({'stroke': 'Breaststroke'}))
    assert twin.exercise_of('swimming', 'freestyle set', tmp_path, ['e.json']) == 'freestyle set breaststroke'
    assert twin.exercise_of('running', 'sprint', tmp_path, ['e.json']) == 'sprint' and twin.exercise_of('swimming', None, tmp_path, []) == ''


# ------------------------------------------------------------------ a side view hides the far side
def _press(hidden=(), nose=(6, -60)):
    n = 240
    up = 100 + 90 * np.cos(2 * np.pi * np.arange(n) / 120)
    fixed = {'shoulder': (0, -200), 'hip': (0, 0), 'knee': (0, 180), 'ankle': (0, 350), 'heel': (-10, 360), 'foot_index': (45, 362)}
    xy = {'nose': np.tile([500 + nose[0], 300 + nose[1]], (n, 1)).astype(float)}
    for s, o in (('left', 12), ('right', 0)):
        for k, (x, y) in fixed.items():
            xy[f'{s}_{k}'] = np.tile([500.0 + x + o, 500.0 + y], (n, 1))
        xy[f'{s}_wrist'] = np.column_stack([np.full(n, 530.0 + o), 300 - up])
        xy[f'{s}_elbow'] = np.column_stack([np.full(n, 540.0 + o), np.full(n, 330.0)])
        xy[f'{s}_ear'] = np.tile([500.0 - 15, 240.0], (n, 1))
    vis = {k: np.zeros(n) if k in hidden else np.ones(n) for k in xy}
    return {'fps': FPS, 't': np.arange(n) / FPS, 'meta': {}, 'xy': xy, 'vis': vis}


@pytest.mark.parametrize('hidden', [(), ('left_shoulder',), ('left_hip',), ('left_wrist',), ('left_wrist', 'right_wrist')])
def test_arms_on_a_bar_are_never_called_measured(hidden):
    m = twin.motion(_press(hidden), 'weightlifting', 'overhead_press')
    assert all(m['joint_ranges'][k]['side_on'] and m['joint_ranges'][k]['min'] is None for k in ('elbow_l', 'elbow_r', 'shoulder_r'))
    assert all(m['frames']['estimated']['right arm']) and all(m['frames']['estimated']['right foot']) and not any(m['frames']['estimated']['right leg'])
    assert ('bar' in m['scene']) is (len(hidden) < 2)                           # with one side hidden the bar is still followed
    assert (m['frames']['draw']['upperarm_r'] is None)


@pytest.mark.parametrize('nose', [-10, 10])
def test_a_bench_presser_lies_face_up_whatever_way_the_head_tilts(nose):
    track = _press()
    for k, p in track['xy'].items():                                            # turned on the back: head left, feet right
        track['xy'][k] = np.column_stack([500 + (p[:, 1] - 300), 300 - (p[:, 0] - 500)])
    track['xy']['nose'] = track['xy']['left_ear'] + [nose, -20]
    m = twin.motion(track, 'weightlifting', 'bench_press')
    assert m['facing'] == 'right' and np.median(m['frames']['draw']['torso']) == pytest.approx(-90, abs=2)


def test_a_hidden_near_leg_follows_the_other_one():
    n = 480
    a = {k: np.zeros(n) for k in twin.SEGMENTS}
    a['thigh_l'], a['shank_l'] = 50 + 45 * np.sin(np.arange(n) / 20), -10 - 10 * np.sin(np.arange(n) / 20)
    a['shank_r'][20:] = np.nan
    seg, _ = _lying()
    r = tp.drawn(a, seg, 'weightlifting', 'back_squat', FPS, 1, twin.REST_JOINTS)
    assert np.allclose(r['angles']['thigh_r'], a['thigh_l']) and r['estimated']['right leg'].all() and not r['estimated']['left leg'].any()


# ------------------------------------------------------------------ the viewer
def test_the_viewer_puts_the_hands_on_the_bar_and_the_bar_level():
    """pose() with the arm directions: the wrists land where the arm lengths say; both fists hold one level bar, and the
    knuckles lie along it; with angles only, pose() is the plain turn about the left-right axis."""
    up = np.array([0.12, 0.3, 0.45])
    arms = tp.arms_on_the_bar('bench_press', np.column_stack([np.full(3, 0.1), up]), np.full(3, -90.0), twin.REST_JOINTS)
    r = _node(f"""
import * as R from './twin-rig.js';
const rig = {json.dumps(twin.rig())}, arms = {json.dumps({k: v.tolist() for k, v in arms.items()})}, seq = R.order(rig), out = [];
for (let i = 0; i < 3; i++) {{
  const P = R.pose(rig, seq, {{torso: -90}}, Object.fromEntries(Object.entries(arms).map(([k, v]) => [k, v[i]]))), turns = {{}}, o = {{}};
  for (const s of ['l', 'r']) {{ const f = 'forearm_' + s, g = rig.segments[f]; turns[f] = R.gripAngle(g, P[f].R, true);
    o['wrist_' + s] = R.place(rig, f, P, g.twist_end); o['shoulder_' + s] = P['upperarm_' + s].world;
    const [x, y, z] = R.FINGERS.grip; o['fist_' + s] = R.place(rig, f, P, R.twist(g, turns[f], [s === 'r' ? -x : x, y, z])); }}
  o.bar = R.barCentre(rig, P, turns); out.push(o);
}}
const plain = R.pose(rig, seq, {{thigh_l: 30, shank_l: -20}});
console.log(JSON.stringify({{out, foot: plain.foot_l.world, knee: plain.shank_l.world, hip: plain.thigh_l.world}}));""")
    for i, o in enumerate(r['out']):
        mid = (np.array(o['shoulder_l']) + o['shoulder_r']) / 2
        for s, m in (('l', 1), ('r', -1)):
            assert np.allclose(np.array(o[f'wrist_{s}']) - mid, [m * 0.30, up[i], 0.1], atol=0.02)
        assert np.allclose(np.array(o['fist_l'])[1:], np.array(o['fist_r'])[1:], atol=1e-6)      # level, and square to the body
        assert abs(o['bar'][0]) < 1e-6 and o['bar'][1] > o['wrist_l'][1] + 0.03                   # held in the fists, over the wrists
    hip, knee, foot = (np.array(r[k]) for k in ('hip', 'knee', 'foot'))
    assert np.degrees(np.arctan2(*(knee - hip)[[2, 1]] * [1, -1])) == pytest.approx(30, abs=1e-2)
    assert np.degrees(np.arctan2(*(foot - knee)[[2, 1]] * [1, -1])) == pytest.approx(-20, abs=1e-2)


def test_hip_skin_beside_the_hand_stays_with_the_body():
    """A sheet of trunk and thigh skin passing right next to the resting hand, and the arm as a second strip that joins it
    at the shoulder (the patch of hip near the hand is much smaller than the arm, as on the real body): no corner of the hip sheet may belong to the arm, and no triangle may join hip and hand."""
    r = _node(f"""
import * as R from './twin-rig.js';
const rig = {json.dumps(twin.rig())}, names = Object.keys(rig.segments), pos = [], idx = [], kind = [];
const el = rig.segments.forearm_l.pivot, sh = rig.segments.upperarm_l.pivot, tip = rig.segments.forearm_l.capsule[1];
const strip = (n, at, k) => {{ const s = pos.length / 3; for (let i = 0; i < n; i++) for (const z of [-0.02, 0.02]) {{ const p = at(i / (n - 1)); pos.push(p[0], p[1], p[2] + z); kind.push(k); }}
  for (let i = 0; i < n - 1; i++) {{ const a = s + 2 * i; idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2); }} return s; }};
const body = strip(120, t => [tip[0] - 0.045 - 0.03 * t, 1.40 - 1.0 * t, tip[2]], 'body');
const mix = (a, b, t) => a.map((c, i) => c + (b[i] - c) * t);
const arm = strip(400, t => t < 0.5 ? mix(sh, el, t * 2) : mix(el, tip, t * 2 - 1), 'arm');
idx.push(body, body + 1, arm);
const n = pos.length / 3, A = new Uint8Array(n), B = new Uint8Array(n), W = new Uint8Array(n), before = new Uint8Array(n), P = Float32Array.from(pos), I = Uint32Array.from(idx);
R.assignPart(rig, names, {{name: 'Skin', system: 'integumentary'}}, P, before, B, W, 0);
R.assignPart(rig, names, {{name: 'Skin', system: 'integumentary'}}, P, A, B, W, 0, I);
const arms = new Set(['upperarm_l', 'forearm_l']), low = seg => kind.filter((k, v) => k === 'body' && pos[v * 3 + 1] < 1.0 && arms.has(names[seg[v]])).length;
const hand = kind.filter((k, v) => k === 'arm' && pos[v * 3 + 1] < 0.95 && names[A[v]] !== 'forearm_l').length;
console.log(JSON.stringify({{before: low(before), after: low(A), hand, tris: I.length / 3, kept: R.keepTriangles(rig, names, I, A).length / 3,
  odd: R.keepTriangles(rig, names, Uint32Array.from([0, 1, 2]), Uint8Array.from(['forearm_l', 'torso', 'torso'].map(s => names.indexOf(s)))).length}}));""")
    assert r['before'] > 0 and r['after'] == 0 and r['hand'] == 0
    assert r['odd'] == 0 and r['kept'] >= r['tris'] - 3


def test_the_page_says_what_is_estimated():
    js = (ROOT / 'v2' / 'twin.js').read_text()
    assert 'Estimated, not measured, at this moment' in js and 'cannot be measured from the side' in js
