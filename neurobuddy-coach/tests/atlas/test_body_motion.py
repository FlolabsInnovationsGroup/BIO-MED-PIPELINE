"""Arms, trunk and legs in an exercise video (body_motion.py). Every clip here is SYNTHETIC: a stick figure drawn from known angles."""
import numpy as np
import pytest

from backend.atlas import body_map, body_motion as bm, competition, gait, registry, sport_form, synthetic_gait, synthetic_p11 as sp, training_form as tf
from backend.atlas.adapter_base import AdapterInputError

from test_atlas_api import cli, wait  # noqa: F401 (cli is a fixture)

FEET = ('ankle', 'heel', 'foot_index')
rad = np.radians


def body(t, *, trunk=0.0, upper=0.0, elbow=0.0, thigh=0.0, knee=0.0, foot=0.0, hip=(500.0, 400.0), fps=30.0, face=1, wide=0.0, right=None):
    """SYNTHETIC. Angles in degrees over time: trunk from the vertical (+ = forward), upper arm from the trunk line (+ = in front), elbow and knee
    bend, thigh from the vertical (+ = in front), foot from the horizontal. right: other values for the right side. Trunk 200, arm 120 + 110 px."""
    n, ones = len(t), np.ones(len(t))
    at = lambda p, length, a: p + np.column_stack([face * length * np.sin(rad(a * ones)), length * np.cos(rad(a * ones))])  # noqa: E731, a from straight down
    hips = np.column_stack([hip[0] * ones, hip[1] * ones])
    xy = {}
    for side in ('left', 'right'):
        o = dict(upper=upper, elbow=elbow, thigh=thigh, knee=knee) | (right or {} if side == 'right' else {})
        sh = hips + np.column_stack([face * 200 * np.sin(rad(trunk * ones)), -200 * np.cos(rad(trunk * ones))]) + (np.array([wide, 0]) if side == 'right' else 0)
        el = at(sh, 120, o['upper'] - trunk)
        kn = at(hips, 150, o['thigh'])
        an = at(kn, 140, o['thigh'] - o['knee'])
        heel = an + [face * -10, 15]
        xy |= {f'{side}_shoulder': sh, f'{side}_elbow': el, f'{side}_wrist': at(el, 110, o['upper'] - trunk + o['elbow']), f'{side}_hip': hips.copy(), f'{side}_knee': kn,
               f'{side}_ankle': an, f'{side}_heel': heel, f'{side}_foot_index': heel + np.column_stack([face * 70 * np.cos(rad(foot * ones)), -70 * np.sin(rad(foot * ones))]),
               f'{side}_ear': sh + [0, -45]}
    xy['nose'] = xy['left_shoulder'] + [face * 25, -45]
    return {'fps': fps, 't': t, 'xy': xy, 'vis': {k: np.full(n, 0.95) for k in xy}, 'meta': {}, 'form': 'SYNTHETIC', 'video': None}


def hide(track, *points, sides=('left', 'right'), frames=slice(None)):
    """What is hidden is also moved far away, so a value that still used it would be clearly wrong."""
    for k in [f'{s}_{p}' for s in sides for p in points]:
        track['xy'][k][frames] += 700
        track['vis'][k][frames] = 0.2
    return track


def clock(seconds, fps=30.0):
    return np.arange(int(seconds * fps)) / fps


def runner(face=1, fps=30.0, seconds=10, stride=0.7, **over):
    """Arms swing 60 degrees (40 behind the trunk, 20 in front), elbow 80 to 100, thigh -20 to 40, knee 20 to 100."""
    t = clock(seconds, fps)
    w = np.sin(2 * np.pi * t / stride)
    return body(t, fps=fps, face=face, **(dict(trunk=8.0, upper=-10 + 30 * w, elbow=90 + 10 * w, thigh=10 - 30 * w, knee=60 + 40 * np.cos(2 * np.pi * t / stride),
                                               right=dict(upper=-10 - 24 * w, elbow=90 - 10 * w, thigh=10 + 30 * w)) | over))


def reps(n, rep_s, still=2.0, fps=30.0):
    """0 at rest, 1 at the turn, with rest before and after."""
    t = clock(2 * still + n * rep_s, fps)
    x = np.clip(t - still, 0, n * rep_s)
    return t, (1 - np.cos(2 * np.pi * x / rep_s)) / 2


def got(out, sport):
    return {k: out['values'][bm.metric_id(sport, k)] for k, *_ in bm.KEYS[sport]}


# ---------------------------------------------------------------- running
@pytest.mark.parametrize('face, fps', [(1, 30.0), (-1, 30.0), (1, 60.0)])
def test_arm_swing_and_legs_of_a_runner(face, fps):
    v = got(bm.measure(runner(face, fps), 'running'), 'running')
    want = {'arm_elbow_deg': 90, 'arm_elbow_range_deg': 20, 'arm_swing_deg': 60, 'arm_back_deg': 40, 'thigh_range_deg': 60, 'knee_range_deg': 80, 'knee_swing_deg': 100}
    assert {k: v[k] for k in want} == {k: pytest.approx(x, abs=1.5) for k, x in want.items()}
    assert v['arm_rate_cpm'] == pytest.approx(60 / 0.7, abs=1) and v['arm_lr_diff_pct'] is None      # calculated, but not given: from one side the far arm is hidden
    assert v['arm_swing_cv_pct'] < 3 and v['shoulder_bounce_pct'] < 1


def test_a_runner_without_feet_still_gives_arms_trunk_and_thighs():
    out = bm.measure(hide(runner(), *FEET), 'running')
    v = got(out, 'running')
    assert v['arm_swing_deg'] == pytest.approx(60, abs=1.5) and v['thigh_range_deg'] == pytest.approx(60, abs=1.5)
    assert v['knee_range_deg'] is None and v['knee_swing_deg'] is None and v['ankle_range_deg'] is None
    seen = {(x['part'].split(':')[0], x['side']): x['seen_pct'] for x in out['parts']}
    assert seen['Leg', 'left'] == 0 and seen['Arm', 'left'] == seen['Thigh', 'right'] == 100
    page = bm.html(out)
    assert 'Upper arm swing per stride' in page and 'not measured' in page and 'never flagged' in page


def test_a_hidden_arm_is_never_used():
    v = got(bm.measure(hide(runner(), 'elbow', 'wrist', sides=('left',)), 'running'), 'running')
    assert v['arm_swing_deg'] == pytest.approx(48, abs=1.5) and v['arm_lr_diff_pct'] is None
    v = got(bm.measure(hide(runner(), 'elbow', 'wrist'), 'running'), 'running')
    assert all(x is None for k, x in v.items() if k.startswith('arm_')) and v['thigh_range_deg'] == pytest.approx(60, abs=1.5)


def test_holes_in_the_tracking_are_not_filled():
    t = runner(seconds=12)
    gone = (t['t'] % 4) > 3
    v = got(bm.measure(hide(t, 'wrist', frames=gone), 'running'), 'running')
    assert v['arm_elbow_deg'] == pytest.approx(90, abs=2) and v['arm_swing_deg'] == pytest.approx(60, abs=1.5)
    t = runner(seconds=12)
    v = got(bm.measure(hide(t, 'wrist', 'elbow', frames=(t['t'] % 1.2) > 0.9), 'running'), 'running')       # never five whole swings
    assert v['arm_swing_deg'] is None and v['arm_elbow_deg'] is None


def test_standing_or_walking_is_not_running():
    t = clock(10)
    still = body(t, upper=5.0, elbow=20.0)
    assert not bm.measure(still, 'running')['any']
    assert got(bm.measure(runner(stride=1.15), 'running'), 'running')['arm_swing_deg'] is None
    assert not bm.measure({**still, 't': t[:60], 'xy': {k: x[:60] for k, x in still['xy'].items()}, 'vis': {k: x[:60] for k, x in still['vis'].items()}}, 'running')['any']


def test_the_shoulder_bounce_is_read_without_the_drift_of_the_camera():
    t = clock(10)
    v = got(bm.measure(runner(hip=(500 + 20 * t, 400 + 8 * t + 10 * np.sin(4 * np.pi * t / 0.7))), 'running'), 'running')
    assert v['shoulder_bounce_pct'] == pytest.approx(10, abs=1.5)              # 20 px of a 200 px trunk


# ---------------------------------------------------------------- lifting
def squat(n=5, rep_s=3.0):
    t, x = reps(n, rep_s)
    knee, thigh = 110 * x, 70 * x
    up = 150 * np.cos(rad(thigh)) + 140 * np.cos(rad(thigh - knee))            # the feet stay on the floor
    return body(t, trunk=5 + 30 * x, thigh=thigh, knee=knee, upper=-30.0, elbow=130.0, hip=(500.0, 700 - up))


def press(n=6, rep_s=2.0, face=1):
    """Standing press: the hands start at the shoulders (upper arm 40, elbow 140) and end overhead (170, 5)."""
    t, x = reps(n, rep_s)
    return body(t, face=face, upper=40 + 130 * x, elbow=140 - 135 * x)


def test_a_squat_is_read_per_repetition():
    out = bm.measure(squat(), 'weightlifting')
    v = got(out, 'weightlifting')
    assert v['reps'] == 5 and len(out['reps']) == 5
    want = {'knee_range_deg': 110, 'hip_range_deg': 100, 'trunk_range_deg': 30, 'arm_elbow_max_deg': 130}
    assert {k: v[k] for k in want} == {k: pytest.approx(x, abs=2.5) for k, x in want.items()}
    assert v['arm_elbow_range_deg'] < 1 and v['arm_lr_diff_pct'] is None and v['rep_size_cv_pct'] < 2
    y = squat()['xy']['left_hip'][:, 1]                                        # down from 10 % to 90 %, on the way the hip really made
    one = y[60:105] - y[60]
    assert v['rep_down_s'] == pytest.approx((np.argmax(one >= 0.9 * one.max()) - np.argmax(one >= 0.1 * one.max())) / 30, abs=0.1) and v['rep_up_s'] == pytest.approx(v['rep_down_s'], abs=0.1)


@pytest.mark.parametrize('face', [1, -1])
def test_a_press_is_read_from_the_arms_when_the_legs_are_out_of_the_picture(face):
    out = bm.measure(hide(press(face=face), 'knee', *FEET), 'weightlifting')
    v = got(out, 'weightlifting')
    assert v['reps'] == 6 and v['arm_elbow_max_deg'] == pytest.approx(140, abs=2) and v['arm_elbow_range_deg'] == pytest.approx(135, abs=2.5)
    assert v['arm_upper_range_deg'] == pytest.approx(130, abs=2.5) and v['trunk_range_deg'] < 1
    assert v['knee_range_deg'] is None and v['hip_range_deg'] is None and v['ankle_range_deg'] is None
    page = bm.html(out)
    assert 'Each repetition' in page and 'not seen' in page


def test_lowering_and_lifting_are_told_apart():
    """A press that goes up in about 1 s and down in 3 s, and a bench-like movement that starts at the top."""
    fps, t = 30.0, clock(24)
    phase = np.clip(t - 2, 0, 19.999) % 4
    x = np.where((t < 2) | (t > 22), 0, np.where(phase < 1, (1 - np.cos(np.pi * phase)) / 2, (1 + np.cos(np.pi * (phase - 1) / 3)) / 2))
    v = got(bm.measure(body(t, fps=fps, upper=40 + 130 * x, elbow=140 - 135 * x), 'weightlifting'), 'weightlifting')
    assert v['reps'] == 5 and v['rep_up_s'] < 1 and v['rep_down_s'] > 2 * v['rep_up_s']
    x = 1 - x
    v = got(bm.measure(body(t, fps=fps, upper=40 + 130 * x, elbow=140 - 135 * x), 'weightlifting'), 'weightlifting')
    assert v['reps'] == 5 and v['rep_down_s'] < 1 and v['rep_up_s'] > 2 * v['rep_down_s']


def test_the_walk_to_the_bar_and_a_lost_repetition_do_not_count():
    t = squat()
    before = t['t'] < 1
    for k in t['xy']:
        t['xy'][k][before, 1] -= 60 * (1 - t['t'][before])                      # comes closer to the camera first
    assert got(bm.measure(t, 'weightlifting'), 'weightlifting')['rep_down_s'] == pytest.approx(got(bm.measure(squat(), 'weightlifting'), 'weightlifting')['rep_down_s'], abs=0.1)
    lost = hide(squat(), 'shoulder', 'hip', 'wrist', frames=slice(110, 125))    # tracking is lost while coming up from the first repetition
    v = got(bm.measure(lost, 'weightlifting'), 'weightlifting')
    assert v['reps'] in (3, 4) and v['knee_range_deg'] == pytest.approx(110, abs=2.5)


@pytest.mark.parametrize('high, low, name', [(80, -25, 'bent_over_row'), (90, -20, 'bench_press'), (190, 40, 'overhead_press'), (25, -15, 'curl')])
def test_an_arm_that_passes_the_trunk_or_the_top_is_counted_through(high, low, name):
    t, x = reps(5, 2.0)
    # the hands must move enough to be a repetition: the elbow opens and closes along
    v = got(bm.measure(body(t, upper=low + (high - low) * x, elbow=130 - 120 * x if name != 'curl' else 130 * x), 'weightlifting', name), 'weightlifting')
    assert v['reps'] == 5 and v['arm_upper_range_deg'] == pytest.approx(high - low, abs=2.5)


def deadlift(n=5):
    """Stands, bends to the bar, n repetitions, puts the bar down and stands up again."""
    t, x = reps(n + 1, 3.0)
    return body(t, trunk=5 + 65 * x, thigh=45 * x, knee=60 * x, upper=5 + 60 * x, hip=(500.0, 700 - 150 * np.cos(rad(45 * x)) - 140 * np.cos(rad(15 * x))))


def test_the_bend_to_the_bar_is_not_a_deadlift():
    assert got(bm.measure(deadlift(), 'weightlifting', 'Deadlift 100 kg'), 'weightlifting')['reps'] == 5
    assert got(bm.measure(deadlift(), 'weightlifting', 'romanian_deadlift'), 'weightlifting')['reps'] == 6    # starts standing with the bar
    assert any('Nobody named this lift' in n for n in bm.measure(deadlift(), 'weightlifting', 'lifting_unnamed')['notes'])


def test_a_pause_at_the_bottom_is_neither_down_nor_up():
    fps, rng, down, up, turn = 30.0, np.random.default_rng(3), [], [], []
    t = clock(22)
    ph = np.clip(t - 1, 0, 19.999) % 5
    way = lambda q: (1 - np.cos(np.pi * np.clip(q, 0, 1))) / 2  # noqa: E731
    x = np.where((t < 1) | (t > 21), 0, way(ph) - way(ph - 3))                 # 1 s down, 2 s below, 1 s up, 1 s standing
    for _ in range(3):
        track = body(t, fps=fps, trunk=5 + 30 * x, thigh=70 * x, knee=110 * x, upper=-30.0, elbow=130.0, hip=(500.0, 700 - 150 * np.cos(rad(70 * x)) - 140 * np.cos(rad(40 * x))))
        for k in track['xy']:
            track['xy'][k] = track['xy'][k] + rng.normal(0, 2, track['xy'][k].shape)
        v = got(bm.measure(track, 'weightlifting', 'back_squat'), 'weightlifting')
        down, up, turn = [*down, v['rep_down_s']], [*up, v['rep_up_s']], [*turn, v['rep_turn_s']]
    assert max(down + up) < 0.9 and np.ptp(down + up) < 0.25 and min(turn) > 2


def test_the_side_near_the_camera_is_used():
    track = runner()
    for k in track['vis']:
        track['vis'][k][:] = 0.55 if k.startswith('left') else 0.97
    out = bm.measure(track, 'running')
    assert got(out, 'running')['arm_swing_deg'] == pytest.approx(48, abs=1.5) and any('right arm' in n and 'right leg' in n for n in out['notes'])


def test_sitting_still_is_not_cycling():
    track = hide(body(clock(12), upper=5.0, elbow=20.0), *FEET)
    with pytest.raises(AdapterInputError):
        sport_form.movement(track, 'cycling')


def test_no_repetitions_no_values():
    t = clock(10)
    out = bm.measure(body(t, upper=40.0, elbow=60.0), 'weightlifting')
    assert not out['any'] and any('No three repetitions' in n for n in out['notes'])
    assert got(bm.measure(squat(n=2), 'weightlifting'), 'weightlifting')['reps'] is None


def test_a_clip_that_is_not_filmed_from_the_side_says_so():
    said = lambda track: any('not filmed straight from the side' in n for n in bm.measure(track, 'weightlifting')['notes'])  # noqa: E731
    assert not said(squat())
    t, x = reps(5, 2.0)
    assert said(body(t, upper=40 + 130 * x, elbow=140 - 135 * x, wide=90.0))
    assert bm.NOT_SIDE in bm.measure(body(t, upper=40 + 130 * x, elbow=140 - 135 * x, wide=120.0), 'weightlifting')['notes']


# ---------------------------------------------------------------- cycling, swimming
def test_cycling_position_and_pedal_turns():
    t = clock(10)
    w = 2 * np.pi * t * 85 / 60
    track = body(t, trunk=45.0, upper=80.0, elbow=25.0, thigh=60 + 22 * np.sin(w), knee=70 + 38 * np.sin(w), foot=10 * np.sin(w))
    v = got(bm.measure(track, 'cycling'), 'cycling')
    want = {'arm_elbow_deg': 25, 'arm_reach_deg': 80, 'trunk_lean_deg': 45, 'cadence_rpm': 85, 'thigh_range_deg': 44, 'knee_range_deg': 76}
    assert {k: v[k] for k in want} == {k: pytest.approx(x, abs=1.5) for k, x in want.items()}
    v = got(bm.measure(hide(track, 'knee', *FEET), 'cycling'), 'cycling')
    assert v['arm_elbow_deg'] == pytest.approx(25, abs=1) and v['trunk_lean_deg'] == pytest.approx(45, abs=1) and v['cadence_rpm'] is None and v['knee_range_deg'] is None


def test_swimming_cycles_even_and_uneven():
    def cv(lengths):
        at = np.r_[0, np.cumsum(lengths)]
        t = np.arange(0, at[-1], 1 / 30)
        ph = 2 * np.pi * np.interp(t, at, np.arange(len(at)))
        air = np.cos(ph) > 0.05
        return bm.even_cycles(t[air], 190 * np.sin(ph)[air], float(np.mean(lengths)))
    assert cv([1.2] * 8) < 1
    assert cv([1.1, 1.3] * 5) == pytest.approx(100 * 0.1 * np.sqrt(9 / 8) / 1.2, abs=3)
    assert cv([1.2] * 4) is None


# ---------------------------------------------------------------- in the pipelines
@pytest.mark.parametrize('sport, ad', [('weightlifting', tf.LIFTING), ('running', gait.ADAPTER)])
def test_training_clip_with_legs_out_of_the_picture_is_measured_in_part(tmp_path, sport, ad):
    """Before, such a clip failed as a whole (P03 lifting and running)."""
    track = hide(press() if sport == 'weightlifting' else runner(), *FEET)
    (tmp_path / 'SYNTHETIC.csv').write_text(gait.pose_to_csv(track, {'synthetic': 'true'}))
    a = ad.analyze(tmp_path, ['SYNTHETIC.csv'], ad.clean_params({}))
    v = a['sessions'][0]['values']
    assert set(v) == {m.metric_id for m in ad.metrics_for([a])}
    assert v[bm.metric_id(sport, 'arm_elbow_range_deg')] is not None and a['sessions'][0]['quality'] == 'valid'
    assert all(x is None for k, x in v.items() if not k.startswith('body.')) and any('Only a part of the body' in n for n in a['notes'])
    assert 'Arms, trunk and legs' in ad.values_html(a) and ad.qc_rows(a)
    vals, notes, extra = sport_form.movement(track, sport)                     # P11 reads it with the same engine
    assert {k: x for k, x in vals.items() if k.startswith('body.')} == pytest.approx({k: x for k, x in v.items() if k.startswith('body.')}, abs=0.5, nan_ok=True)


def test_a_clip_with_nothing_to_measure_is_still_refused():
    t = body(clock(10), upper=5.0)
    for sport in ('running', 'weightlifting'):
        with pytest.raises(AdapterInputError):
            sport_form.movement(hide(t, *FEET), sport)


def test_the_usual_values_did_not_change_and_the_new_ones_are_never_flagged():
    track = gait.parse_pose_csv(synthetic_gait.pose_csv('SR01', 1))
    old = gait.analyze_track(track)['values']
    new, _, extra = sport_form.movement(track, 'running')
    assert new['vid.run_cadence_spm'] == old['gait.cadence_spm.pose2d']
    assert new['body.run_knee_swing_deg.pose2d'] == pytest.approx(max(0, new['body.run_knee_swing_deg.pose2d']))
    for sport in sport_form.SPORTS:
        for m in bm.metrics(sport):
            assert m.descriptive and m in sport_form.VIDEO_METRICS[sport] and m.metric_id in {x.metric_id for x in competition.METRICS}
    assert not any(m.metric_id.startswith('body.') for m in gait.METRICS)       # the published reference and the reference footage stay as they were
    assert registry.pipeline_of('gait') == 'P03'
    rule = lambda mid: next(parts for p, m, rx, parts, _ in body_map._RULES if p in ('*', 'P03') and m == '*' and rx.search(mid))  # noqa: E731
    assert rule('body.run_arm_swing_deg.pose2d') == ['arms'] and rule('body.lift_knee_range_deg.pose2d') == ['knees']
    assert rule('body.lift_rep_up_s.pose2d') == ['skin'] and rule('body.run_thigh_range_deg.pose2d') == ['legs']
    assert sp.MULTI                                                            # the four synthetic sports are checked in test_p03_training_form.py


# ---------------------------------------------------------------- seen by the main tracker only
def test_a_dark_set_gives_its_repetitions_but_no_angles():
    """The second tracker confirms nothing, the main tracker loses the athlete for a third of a second at the bottom of a repetition."""
    dark = hide(squat(), 'hip', 'shoulder', 'knee', 'elbow', 'wrist', *FEET)
    rough = squat()
    rough = {k: rough[k] for k in ('t', 'xy', 'vis')}
    lost = (rough['t'] > 6.34) & (rough['t'] < 6.66)
    for v in rough['vis'].values():
        v[lost] = 0.0
    assert got(bm.measure(dark, 'weightlifting', 'lift_back_squat'), 'weightlifting')['reps'] is None
    out = bm.measure({**dark, 'rough': rough}, 'weightlifting', 'lift_back_squat')
    v = {k: x for k, x in got(out, 'weightlifting').items() if x is not None}
    assert v['reps'] == 5 and set(v) <= set(bm.COUNTED) and bm.COUNT_ONLY in out['notes'] and out['any'] and len(out['reps']) == 5
    assert v['rep_down_s'] == pytest.approx(got(bm.measure(squat(), 'weightlifting'), 'weightlifting')['rep_down_s'], abs=0.15)
    assert 'Each repetition' in bm.html(out)                                   # the note itself stands with the other notes of the report


def test_a_row_whose_hands_leave_the_picture_is_counted_from_the_elbow():
    """Bent over, the arms hang and are pulled up 8 times. The hands are seen only at the top, the far arm hardly at all."""
    from backend.atlas.connectors import start_align
    t, x = reps(8, 2.5)
    track = hide(body(t, trunk=55.0, upper=55 - 95 * x, elbow=70 * x, thigh=15.0, knee=20.0), *FEET, 'knee')
    hide(track, 'wrist', frames=x < 0.6)
    hide(track, 'elbow', sides=('right',), frames=np.arange(len(t)) % 6 > 0)
    v = got(bm.measure(track, 'weightlifting', 'lift_barbell_row'), 'weightlifting')
    assert v['reps'] == 8 and v['arm_upper_range_deg'] == pytest.approx(95, abs=4)
    assert start_align.in_video(track, 'strength', 99)['count'] == 8


def test_picking_up_and_putting_down_the_bar_is_not_a_row():
    """The elbow is as low when the bar is taken from the floor and put back as between two of the 6 rows."""
    t, x = reps(6, 2.5, still=6.0)
    at = lambda a, b: np.clip(np.minimum(t - a, b - t) / 0.7, 0, 1)  # noqa: E731
    stand = np.maximum(at(-9, 1.5), np.maximum(at(3.0, 5.0), at(23.0, 99)))    # upright before, between picking up and the first row, and after the last
    track = hide(body(t, trunk=55 - 50 * stand, upper=(55 - 95 * x) * (1 - stand), elbow=70 * x, thigh=15.0, knee=20.0), *FEET, 'knee')
    assert got(bm.measure(track, 'weightlifting', 'lift_barbell_row'), 'weightlifting')['reps'] == 6


def test_two_counts_that_differ_give_nothing(monkeypatch):
    from backend.atlas.connectors import start_align
    dark, rough = hide(squat(), 'hip', 'shoulder', 'knee', 'elbow', 'wrist', *FEET), squat()
    seen = start_align.in_video(rough, 'strength', 99)
    for other in ({'count': 4}, {'several': True}):
        monkeypatch.setattr(start_align, 'in_video', lambda *a, other=other, **k: seen | other)
        assert got(bm.measure({**dark, 'rough': rough}, 'weightlifting', 'lift_back_squat'), 'weightlifting')['reps'] is None


def test_legs_that_are_mixed_up_do_not_change_the_step_rate():
    """Every third second the tracker takes one leg for the other. True rate 171.4 steps a minute (a stride of 0.7 s)."""
    t = clock(20)
    bounce = 400 + 8 * np.cos(4 * np.pi * t / 0.7)
    track = runner(seconds=20, hip=(500.0, bounce))
    swap = (t % 3) > 2
    for k in ('knee', *FEET):
        a, b = track['xy'][f'left_{k}'], track['xy'][f'right_{k}']
        a[swap], b[swap] = b[swap].copy(), a[swap].copy()
    v = got(bm.measure(track, 'running'), 'running')
    assert v['step_rate_spm'] == pytest.approx(120 / 0.7, rel=0.02) and v['thigh_range_deg'] == pytest.approx(60, abs=4)


def test_a_runner_without_legs_and_arms_still_gives_the_step_rate():
    """Only hips and shoulders can be followed. A step is 0.35 s, and the body goes 16 pixels up and down (8 % of the trunk)."""
    t = clock(20)
    track = hide(runner(seconds=20, hip=(500.0, 400 + 8 * np.cos(4 * np.pi * t / 0.7))), 'knee', 'elbow', 'wrist', *FEET)
    out = bm.measure(track, 'running')
    v = {k: x for k, x in got(out, 'running').items() if x is not None}
    assert v['step_rate_spm'] == pytest.approx(120 / 0.7, rel=0.01) and v['shoulder_bounce_pct'] == pytest.approx(8, abs=0.6) and v['trunk_forward_deg'] == pytest.approx(8, abs=1)
    assert not [k for k in v if k.startswith(('arm', 'thigh', 'knee'))] and any('comes from the bounce' in n for n in out['notes'])
    still = hide(runner(seconds=20), 'knee', 'elbow', 'wrist', *FEET)
    assert got(bm.measure(still, 'running'), 'running')['step_rate_spm'] is None            # no bounce, no rate


@pytest.mark.parametrize('hz', [2.2, 2.4, 2.6])
def test_a_phone_that_goes_up_and_down_is_not_a_step_rate(hz):
    """True rate 171.4 steps a minute. The picture shakes at another pace, and stronger than the runner bounces."""
    t = clock(20)
    track = runner(seconds=20, hip=(500.0, 400 + 4 * np.cos(4 * np.pi * t / 0.7)))
    for p in track['xy'].values():
        p[:, 1] += 6 * np.sin(2 * np.pi * hz * t)
    v = got(bm.measure(track, 'running'), 'running')
    assert v['step_rate_spm'] is None and v['thigh_range_deg'] == pytest.approx(60, abs=4)
    assert v['shoulder_bounce_pct'] is None and v['hip_bounce_pct'] is None                  # that would be the shaking


def test_a_count_on_which_the_trackers_differ_does_not_come_back(monkeypatch):
    track, eight = squat(), squat(8, 1.875)
    out = bm.measure({**track, 'looks': [track['xy'], eight['xy']], 'rough': {k: eight[k] for k in ('t', 'xy', 'vis')}}, 'weightlifting', 'lift_back_squat')
    assert got(out, 'weightlifting')['reps'] is None and bm.COUNT_ONLY not in out['notes']


def test_a_set_that_goes_on_after_the_part_that_was_read_has_no_count():
    whole = squat(15, 4.0)
    cut = whole['t'] <= 45
    part = {**whole, 't': whole['t'][cut], 'xy': {k: v[cut] for k, v in whole['xy'].items()}, 'vis': {k: v[cut] for k, v in whole['vis'].items()}}
    out = bm.measure({**part, 'video': {'duration_s': 64.0}}, 'weightlifting', 'lift_back_squat')
    v = got(out, 'weightlifting')
    assert v['reps'] is None and v['rep_down_s'] and any('may go on after' in n for n in out['notes'])
    assert got(bm.measure({**whole, 'video': {'duration_s': 80.0}}, 'weightlifting', 'lift_back_squat'), 'weightlifting')['reps'] == 15      # seen to its end
    assert got(bm.measure({**part, 'video': {'duration_s': 45.0}}, 'weightlifting', 'lift_back_squat'), 'weightlifting')['reps'] == 11       # the clip itself stops there
