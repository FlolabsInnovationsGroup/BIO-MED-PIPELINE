"""Reading the form of the six exercises in clear and in poor footage (pose_looks.py, exercise_form.py). All clips and bodies are SYNTHETIC drawings."""
import os
from pathlib import Path

import numpy as np
import pytest

from backend.atlas import body_motion as bm, exercise_form as ef, gait, pose_looks as pl, sport_form, synthetic_form_video as sv
from backend.atlas.adapter_base import AdapterInputError

from test_body_motion import body, clock, runner

MODELS = Path(os.environ.get('ATLAS_POSE_MODEL_DIR') or Path.home() / '.atlas-models')
BODY = [0, *range(11, 17), *range(23, 33)]


def drawn(exercise, n=4):
    """The track of a drawn lift with perfect tracking, and its phase."""
    t = np.arange(int((3 + n * 2.6) * 30)) / 30
    ps = [sv.pose(exercise, float(k)) for k in sv.when(exercise, t, n=n)]
    xy = {k: np.array([p[k] for p in ps]) for k in ps[0] if k not in ('ears', 'bar')}
    return {'fps': 30.0, 't': t, 'xy': xy, 'vis': {k: np.full(len(t), 0.95) for k in xy}, 'meta': {}, 'form': 'SYNTHETIC', 'video': None}


def values(track, name, sport='weightlifting'):
    out = bm.measure(track, sport, name)
    return {k: out['values'][bm.metric_id(sport, k)] for k, *_ in bm.KEYS[sport]}, out


# ------------------------------------------------------------------ the exercises
def test_every_exercise_is_found_by_its_name_and_others_are_left_alone():
    want = {'lift_back_squat': 'back_squat', 'back_squat_100kg': 'back_squat', 'lift_squat': 'back_squat', 'lift_bench_press': 'bench_press', 'Bench': 'bench_press',
            'lift_overhead_press': 'overhead_press', 'OHP': 'overhead_press', 'lift_bent_over_row': 'bent_over_row', 'Barbell Row': 'bent_over_row',
            'lift_front_squat': None, 'lift_deadlift': None, 'incline bench press': None, 'seated shoulder press': None, 'row': None, 'lift_unnamed': None, None: None}
    assert {k: ef.find('weightlifting', k) for k in want} == want
    assert ef.find('running', 'sprint') == 'sprint' and ef.find('running', 'treadmill_easy_run') == ef.find('running', None) == 'endurance' and ef.find('cycling', 'x') is None


def test_every_value_an_exercise_asks_for_exists():
    for form, f in ef.FORMS.items():
        known = {k for k, *_ in bm.KEYS[f['sport']]}
        assert set(ef.keys(form)) <= known, form
        assert all(p[2] in ef.POINTS for p in f['parts']) and f['phases'] and f['not_seen'] and f['film']


@pytest.mark.parametrize('name, want', [
    ('back_squat', {'reps': 4, 'knee_bottom_deg': 127, 'hip_bottom_deg': 133, 'trunk_most_deg': 38, 'shin_most_deg': 32, 'depth_pct': 100 * np.cos(np.radians(95)), 'hips_first_deg': 0,
                    'shoulder_drift_pct': 23.0}),
    ('bench_press', {'reps': 4, 'elbow_top_deg': 19.2, 'arm_elbow_max_deg': 131.6, 'hand_stack_pct': 4, 'hip_travel_pct': 0}),
    ('overhead_press', {'reps': 4, 'elbow_top_deg': 19.7, 'trunk_back_deg': 10, 'knee_range_deg': 0, 'hand_stack_pct': 0}),
    ('bent_over_row', {'reps': 4, 'trunk_most_deg': 55, 'trunk_range_deg': 4, 'elbow_behind_deg': 30.4, 'hip_travel_pct': 0})])
def test_the_values_of_a_drawn_lift_are_the_angles_it_was_drawn_with(name, want):
    v, out = values(drawn(name), f'lift_{name}')
    assert {k: v[k] for k in want} == {k: pytest.approx(x, abs=1.5) for k, x in want.items()}
    assert out['form'] == name and f'Form of the exercise: {ef.FORMS[name]["title"]}' in bm.html(out)


def test_hips_that_rise_before_the_chest_are_seen():
    t = clock(14.4)
    k = sv.when('x', t, n=4)
    up = np.r_[0, np.diff(k)] < 0
    late = np.where(up, 20 * np.sin(np.pi * np.clip(k, 0, 1) ** 4), 0)          # the trunk tips forward as the way up begins
    track = body(t, trunk=5 + 30 * k + late, upper=20.0, elbow=100.0, thigh=5 + 80 * k, knee=5 + 100 * k)
    track['xy'] = {n: p + np.column_stack([0 * k, 150 * k]) for n, p in track['xy'].items()}
    v, _ = values(track, 'lift_back_squat')
    assert v['reps'] == 4 and v['hips_first_deg'] == pytest.approx(float(np.max(5 + 30 * k + late)) - 35, abs=2)


def test_knee_lift_step_rate_and_a_shrinking_arm_swing_of_a_runner():
    v, out = values(runner(seconds=14), 'sprint', 'running')
    assert v['thigh_front_deg'] == pytest.approx(40, abs=1.5) and v['thigh_back_deg'] == pytest.approx(20, abs=1.5) and v['step_rate_spm'] == pytest.approx(120 / 0.7, abs=2)
    assert v['trunk_forward_deg'] == pytest.approx(8, abs=1) and abs(v['arm_change_pct']) < 2 and out['form'] == 'sprint'
    t = clock(14)
    w = (1 - 0.3 * t / 14) * np.sin(2 * np.pi * t / 0.7)
    v, _ = values(body(t, trunk=8.0, upper=-10 + 30 * w, elbow=90.0, thigh=10 - 30 * w), 'endurance', 'running')
    assert -27 < v['arm_change_pct'] < -13


# ------------------------------------------------------------------ impossible readings
def test_a_body_position_the_exercise_does_not_have_is_not_used():
    good = drawn('back_squat')
    v0, _ = values(good, 'lift_back_squat')
    bad = drawn('back_squat')
    for i in range(20, 400, 97):                                               # the tracker turns the body upside down for a moment, as in the first real squat clip
        for side in ('left', 'right'):
            for p in ('shoulder', 'hip'):
                bad['xy'][f'{side}_{p}'][i:i + 3] = good['xy'][f'{side}_{"hip" if p == "shoulder" else "shoulder"}'][i:i + 3]
    v, out = values(bad, 'lift_back_squat')
    assert v['trunk_most_deg'] == pytest.approx(v0['trunk_most_deg'], abs=2) and out['wrong_pct'] == round(100 * 12 / 402)


def test_shaking_is_not_repetitions():
    t = clock(12)
    rng = np.random.default_rng(3)
    size = np.repeat(rng.uniform(0.4, 2.2, 13), 30)[:len(t)]
    track = body(t, trunk=5.0)
    for p in track['xy'].values():
        p[:, 1] += 80 * size * np.sin(2 * np.pi * 1.6 * t)
    assert values(track, 'lift_back_squat')[0]['reps'] is None


# ------------------------------------------------------------------ two looks
def look(n=60, seed=0, noise=0.0, move=0.0):
    """(n, 33, 3) of a standing body: trunk 200 px."""
    p = body(np.arange(n) / 30, upper=10.0, elbow=20.0, thigh=5.0, knee=10.0)
    out = np.full((n, 33, 3), 0.9)
    for k, j in gait.LANDMARKS.items():
        out[:, j, :2] = p['xy'][k] + move
    for j in (2, 5, 9, 10):
        out[:, j, :2] = out[:, 0, :2]
    out[..., :2] += np.random.default_rng(seed).normal(0, noise, (n, 33, 2)) if noise else 0
    return out


def test_joints_count_only_where_two_looks_agree():
    t, a, b = np.arange(60) / 30, look(noise=1), look(seed=1, noise=1)
    b[:, 25, 0] += 60                                                          # the left knee is somewhere else in the second look
    a[:, 27, 2] = b[:, 27, 2] = 0.3                                            # neither look is sure of the left ankle
    a[10:20], b[30:40] = np.nan, b[30:40] + [300, 0, 0]                        # nobody found; another body
    out, how = pl.combine(t, a, b, 30.0)
    fine = np.r_[0:10, 20:30, 40:60]
    assert (out[fine, 13, 2] > 0.5).all() and np.allclose(out[fine, 13, :2], (a[fine, 13, :2] + b[fine, 13, :2]) / 2)
    assert (out[:, 25, 2] == 0).all() and (out[:, 27, 2] == 0).all() and (out[10:20, :, 2] == 0).all() and (out[30:40, :, 2] == 0).all()
    assert how['off_pct'] == 33 and 55 < how['agree_pct'] < 75


def test_a_body_that_jumps_or_shrinks_is_left_out_but_running_past_is_not():
    t, a = np.arange(60) / 30, look()
    a[20:23, :, 0] += 250
    a[40:43, :, :2] = a[40:43, 23:24, :2] + 0.3 * (a[40:43, :, :2] - a[40:43, 23:24, :2])
    out, _ = pl.combine(t, a, a.copy(), 30.0)
    assert set(np.flatnonzero(out[:, 11, 2] == 0)) == {20, 21, 22, 40, 41, 42}
    past = look()
    past[..., 0] += (1500 * t)[:, None]                                         # 7.5 trunk lengths a second
    assert (pl.combine(t, past, past.copy(), 30.0)[0][:, BODY, 2] > 0.5).all()


def test_mirroring_twice_changes_nothing_and_swaps_left_and_right():
    a = np.random.default_rng(0).random((33, 3)) * 100
    m = pl.unmirror(a, 640)
    assert np.allclose(pl.unmirror(m, 640), a) and np.allclose(m[11], [640 - a[12, 0], *a[12, 1:]]) and np.allclose(m[0], [640 - a[0, 0], *a[0, 1:]])


def test_values_on_which_the_looks_disagree_are_not_given():
    t = drawn('back_squat')
    k = np.asarray(sv.when('back_squat', t['t'], n=4))
    other = {n: p.copy() for n, p in t['xy'].items()}
    for side in ('left', 'right'):                                              # the second look bends the knee much less
        other[f'{side}_knee'] = other[f'{side}_knee'] - np.column_stack([150 * k, 0 * k])
    v, out = values(t | {'looks': [t['xy'], other]}, 'lift_back_squat')
    assert v['knee_bottom_deg'] is None and out['sure']['knee_bottom_deg']['level'] == 'no' and v['trunk_most_deg'] == pytest.approx(38, abs=1)
    assert out['sure']['trunk_most_deg'] == {'level': 'agree', 'apart': pytest.approx(0, abs=0.1)}
    page = bm.html(out)
    assert 'the two looks at the clip disagree' in page and 'looks agree' in page


# ------------------------------------------------------------------ the picture
def test_light_grain_and_blur_of_a_picture():
    import cv2
    img = np.full((sv.H, sv.W, 3), (205, 210, 212), np.uint8)
    sv._figure(cv2, img, sv.pose('back_squat', 0.5), 0)
    rng = np.random.default_rng(0)
    q = {how: (*pl.light(p := sv.spoil(img, how, rng, 3)), *pl.texture(p)) for how in sv.SPOILS}
    rate = {h: pl.poor({'picture': {'levels': x[1], 'grain_pct': 100 * x[2] / x[1], 'blur': x[3]}}) for h, x in q.items()}
    assert rate['clear'] == rate['backlight'] == [] and rate['blurred'] == rate['moving_camera_blur'] == ['blurred'] and rate['grainy'] == ['grainy']
    assert 'dark' in rate['dark'] and 'dark' in rate['very_dark'] and q['very_dark'][1] < pl.TOO_DARK < q['dark'][1]
    assert pl.brighten(img, q['clear'][0]) is img and pl.light(pl.brighten(sv.spoil(img, 'dark', rng), q['dark'][0]))[0] > 180
    assert pl.poor(None) == pl.poor({}) == [] and pl.notes(None) == []


def test_running_in_poor_footage_gives_the_rhythm_but_not_the_size_of_a_swing():
    clip = runner(seconds=10) | {'video': {'picture': {'levels': 20.0, 'grain_pct': 8.0, 'blur': 0.1, 'brightened': True, 'people': 1, 'unclear': False, 'off_pct': 0}}}
    v, out = values(clip, 'sprint', 'running')
    assert v['step_rate_spm'] == pytest.approx(120 / 0.7, abs=2) and v['trunk_forward_deg'] is not None and v['arm_swing_deg'] is None and v['knee_swing_deg'] is None
    assert 'fast movement comes out too small' in bm.html(out)
    vals, notes, _ = sport_form.movement(clip, 'running')
    assert 'vid.run_knee_flex_peak_deg' not in vals and any('dark' in n for n in notes)
    lift = drawn('back_squat') | {'video': clip['video']}
    assert values(lift, 'lift_back_squat')[0]['knee_bottom_deg'] == pytest.approx(127, abs=1.5)           # slow movement holds up


def person(x, size, moves, n=12):
    out = []
    for i in range(n):
        b = np.full((33, 3), 0.9)
        b[:, :2] = [x, 600]
        b[[11, 12], 1] -= size
        b[13:29, 0] += np.tile([-0.3, 0.3], 8) * size
        b[[13, 14, 15, 16, 25, 26, 27, 28], 1] += size * (0.5 + moves * np.sin(i))
        out.append(b)
    return out


def test_the_athlete_is_the_one_who_moves_not_the_one_who_stands_nearer():
    small, big = person(200, 100, 0.5), person(550, 180, 0.0)
    who = pl.athlete([[a, b] for a, b in zip(big, small)])
    assert who['people'] == 2 and not who['unclear'] and all(b[11, 0] == 200 for b in who['bodies'])
    x0, y0, x1, y1 = pl.part_of(who['bodies'], 720, 1280)
    assert x0 <= 110 and 250 < x1 < 400 and y0 < 400
    assert pl.athlete([[a, b] for a, b in zip(person(200, 100, 0.5), person(550, 100, 0.5))])['unclear']
    assert pl.athlete([[], [small[0]]])['people'] == 1 and pl.part_of([small[0]], 720, 1280) is None


def passing(x, size=100, phase=0.0):
    b = person(x, size, 0.0, n=1)[0]
    b[13:29, 0] += np.tile([-0.3, 0.3], 8) * size * np.sin(phase)
    return b


@pytest.mark.parametrize('speed', [-8, -4, -2, 1, 2, 3, 4, 6, 8])
def test_a_runner_who_crosses_the_picture_is_followed_not_the_one_who_stands_there(speed):
    per_look = speed * 200 / pl.SCOUT_FPS                                       # trunk 0.5 m = 100 px
    start = 60 if speed > 0 else 2340
    scout = [[passing(start + per_look * i, phase=2.1 * i), passing(1150, 90)] for i in range(int(min(12, 2280 / abs(per_look))))]
    who = pl.athlete(scout)
    assert not who['unclear'] and len({b[23, 0] for b in who['bodies']}) == len(scout)
    box = pl.part_of(who['bodies'], 2400, 1080)
    hips = [b[23, 0] for b in who['bodies']]
    assert box is None or box[0] <= max(0, min(hips) - abs(per_look)) and box[2] >= min(2400, max(hips) + abs(per_look))


def test_frames_on_somebody_else_are_left_out():
    at = np.arange(12) / pl.SCOUT_FPS
    who = pl.athlete([[passing(100 + 100 * i, phase=2.1 * i), passing(600, 90)] for i in range(12)])
    t = np.arange(0, 2.75, 1 / 30)
    right = np.array([passing(100 + 400 * x) for x in t])
    swapped = right.copy()
    swapped[60:] = passing(600, 90)
    part = pl.moving_part(who, list(at), 1280, 800)
    boxes = [part(x) for x in t]
    assert len({(b[2] - b[0], b[3] - b[1]) for b in boxes}) <= 4 and all(b[0] <= 100 + 400 * x - 30 and 100 + 400 * x + 30 <= b[2] for b, x in zip(boxes, t))
    pl.follow(t, [right, swapped], who, list(at))
    assert np.isfinite(right).all() and np.isfinite(swapped[:60]).all() and np.isnan(swapped[60:]).all()


def seen_from_the_end(i, shorter=1.0):
    """On one spot, the trunk pointing at the camera: shoulders 200 px wide, and the trunk looks long and short in turn."""
    b = person(500, 260 if i % 2 else 260 * shorter, 0.3, n=i + 1)[i]
    b[11, 0], b[12, 0] = 600, 400
    return b


def test_a_lifter_whose_trunk_looks_short_now_and_then_is_not_lost():
    scout = [[seen_from_the_end(i, 0.3), person(900, 120, 0.0, n=1)[0]] for i in range(24)]
    who = pl.athlete(scout)
    assert not who['unclear'] and who['at'] == list(range(24)) and who['there_pct'] == 100
    x = np.array([seen_from_the_end(i, 0.3) for i in range(24)])
    assert pl.follow(np.arange(24) / 4, [x], who, list(np.arange(24) / 4)) == 0 and np.isfinite(x).all()


def test_frames_are_kept_when_only_the_scouting_lost_the_athlete():
    at, t = list(np.arange(24) / 4), np.arange(0, 6, 1 / 30)
    scout = [[*([person(300, 200, 0.5, n=24)[i]] if i < 6 or i > 15 else []), person(900, 120, 0.0, n=1)[0]] for i in range(24)]
    who = pl.athlete(scout)
    x = np.array([person(300, 200, 0.0, n=1)[0]] * len(t))
    x[80:100] = person(900, 120, 0.0, n=1)[0]                                    # here the tracker went over to the other person
    assert who['bodies'][0][[23, 24], 0].mean() == 300 and pl.follow(t, [x], who, at) == 11
    assert np.isnan(x[80:100]).all() and np.isfinite(x[:80]).all() and np.isfinite(x[100:]).all()


def test_somebody_who_was_hardly_found_is_not_taken_for_the_athlete():
    scout = [[*([person(300, 200, 0.5, n=24)[i]] if i < 5 else []), *([person(900, 60, 0.0, n=1)[0]] if i % 2 else [])] for i in range(24)]
    assert pl.athlete(scout)['unclear']


def test_two_looks_are_compared_with_the_size_of_the_body_not_with_a_trunk_that_looks_short():
    t = np.arange(60) / 30
    a = np.array([seen_from_the_end(0, 0.4)] * 60)                              # the trunk looks 104 px long, the body is 260
    b = a + [30, 0, 0]
    out, how = pl.combine(t, a, b, 30.0)
    assert how['off_pct'] == 0 and (out[:, 11, 2] >= 0.5).all()
    assert (pl.combine(t, a, a + [60, 0, 0], 30.0)[0][:, 11, 2] == 0).all()


def test_a_clip_that_was_not_filmed_from_the_side_gives_counts_and_times_only():
    good, off = drawn('back_squat'), drawn('back_squat')
    off['xy']['left_shoulder'] = off['xy']['left_shoulder'] + [110, 0]
    off['xy']['right_shoulder'] = off['xy']['right_shoulder'] - [110, 0]
    assert not bm.askew(good) and bm.askew(off)
    v = values(off, 'lift_back_squat')[0]
    assert v['reps'] == values(good, 'lift_back_squat')[0]['reps'] and v['rep_down_s'] and {k for k, x in v.items() if x is not None} <= bm.FROM_ANYWHERE
    vals, notes, extra = sport_form.movement(off, 'weightlifting', 'lift_back_squat')
    assert all(x is None for k, x in vals.items() if k.startswith('vid.')) and notes.count(bm.NOT_SIDE) == 1 and not extra['body']['series']
    assert 'not filmed from the side' in bm.html(extra['body']) and all(r['knee'] is None for r in extra['body']['reps'])


def test_a_row_is_counted_by_the_shoulders_when_the_plate_hides_the_arm():
    t = clock(12)
    y = body(t, trunk=60 + 9 * np.cos(2 * np.pi * t / 2.4), upper=40.0, elbow=20.0)
    for s in ('left', 'right'):
        for k in ('elbow', 'wrist'):
            y['vis'][f'{s}_{k}'] = np.zeros(len(t))
    v = values(y, 'lift_bent_over_row')[0]
    assert v['reps'] in (3, 4, 5) and v['trunk_range_deg'] == pytest.approx(18, abs=1.5) and v['arm_elbow_range_deg'] is None


def test_the_athlete_found_again_after_a_gap_is_not_somebody_else():
    at, t = list(np.arange(64) / 4), np.arange(0, 16, 1 / 30)
    x_at = lambda s: 300 if s < 11 else 700  # noqa: E731
    scout = [[*([person(x_at(s), 200, 0.5, n=64)[i]] if not 11 <= s < 12.5 else []), person(1500, 120, 0.0, n=1)[0]] for i, s in enumerate(at)]
    x = np.array([person(x_at(s), 200, 0.0, n=1)[0] for s in t])
    who = pl.athlete(scout)
    assert not who['unclear'] and len(who['others']) == 64 and pl.follow(t, [x], who, at) <= 2      # only the moment of the jump itself
    assert pl.part_of(who['bodies'] + who['maybe'], 2400, 1280)[2] > 760


def test_a_short_turn_to_the_camera_does_not_make_a_side_view_askew():
    turned = drawn('back_squat')
    for s, dx in (('left', 110), ('right', -110)):
        turned['xy'][f'{s}_shoulder'] = turned['xy'][f'{s}_shoulder'].copy()
        turned['xy'][f'{s}_shoulder'][:45, 0] += dx
    turned['vis']['left_shoulder'] = np.where(np.arange(len(turned['t'])) < 45, 0.9, 0.3)
    assert not bm.askew(turned)


def test_a_few_dips_before_the_lift_are_not_the_lift():
    t = clock(24)
    dip = np.where((t > 1) & (t < 7), (1 - np.cos(np.pi * (t - 1))) / 2, 0)
    curl = np.where((t > 11) & (t < 21), (1 - np.cos(2 * np.pi * (t - 11) / 2.5)) / 2, 0)
    y = body(t, upper=0.0, elbow=5 + 120 * curl)
    for k in y['xy']:
        y['xy'][k] = y['xy'][k] + np.column_stack([0 * dip, 60 * dip])
    v = values(y, 'lift_curl')[0]
    assert v['reps'] == 4 and v['arm_elbow_range_deg'] > 100


def test_a_bright_clip_is_not_called_dark():
    assert pl.poor({'picture': {'levels': 20.0, 'bright': 60}}) == ['dark']
    assert pl.poor({'picture': {'levels': 20.0, 'bright': 210}}) == ['washed out']
    assert pl.poor({'picture': {'levels': 90.0, 'bright': 210}}) == []


def test_poor_footage_holds_the_curves_tables_and_p04_values_back_too(tmp_path, monkeypatch):
    from backend.atlas import perf_common, synthetic_gait
    track = gait.parse_pose_csv(synthetic_gait.pose_csv('SR01', 1))
    monkeypatch.setattr(gait.ADAPTER, '_video_track', lambda path, params: track)
    size = {'width': 720, 'height': 1280, 'fps': 60.0, 'duration_s': 10, 'analysed_frames': 600, 'analysed_s': 10, 'frames_with_pose': 600, 'model': 'SYNTHETIC', 'model_sha256': 'x' * 20}
    fine = {'levels': 180.0, 'bright': 200, 'grain_pct': 0.5, 'blur': 0.2, 'brightened': False, 'people': 1, 'unclear': False, 'off_pct': 0}
    for picture, held in ((fine, False), (fine | {'grain_pct': 8.0}, True)):
        track['video'] = size | {'picture': picture}
        a = gait.ADAPTER.analyze(tmp_path, ['x.mp4'], gait.ADAPTER.default_params | {'exercise': 'sprint'})
        page = gait.ADAPTER.values_html(a)
        assert all((x in page) != held for x in ('Knee flexion over the gait cycle', 'Knee flexion over time', 'Knee at contact', 'Knee bend, '))
        assert (a['detail']['strike'] is None) == held and (not a['sessions'][0]['detail']['curves']) == held and 'Trunk lean' in page
        v = perf_common.video_analysis(tmp_path, 'x.mp4', {})
        assert v['tracking_ok'] and v['values']['gait.cadence_spm.pose2d'] > 100
        assert all((v['values'][f'gait.{k}.pose2d'] is None) == held for k in ('knee_flex_peak_deg', 'foot_angle_contact_deg', 'contact_time_ms'))
        assert any('grainy' in n for n in v['notes']) == held


def test_the_older_lift_values_pass_the_same_checks():
    t = drawn('back_squat')
    k = np.asarray(sv.when('back_squat', t['t'], n=4))
    other = {n: p.copy() for n, p in t['xy'].items()}
    for s in ('left', 'right'):
        other[f'{s}_knee'] = other[f'{s}_knee'] - np.column_stack([150 * k, 0 * k])
    good = sport_form.movement(t, 'weightlifting', 'lift_back_squat')[0]
    vals, notes, extra = sport_form.movement(t | {'looks': [t['xy'], other]}, 'weightlifting', 'lift_back_squat')
    assert good['vid.lift_knee_max_deg'] > 90 and vals['vid.lift_knee_max_deg'] is None and any('two looks at the clip disagree' in n for n in notes)
    assert vals['vid.lift_trunk_max_deg'] == pytest.approx(good['vid.lift_trunk_max_deg'])
    assert extra['body']['reps'] and all(r['knee'] is None and r['trunk'] is not None for r in extra['body']['reps'])
    assert not any(k.startswith('Knee') for k in extra['body']['series']) and 'None' not in bm.html(extra['body'])
    over = drawn('back_squat')                                                   # upside down now and then: not a trunk lean of 160 degrees
    for i in range(20, 320, 40):
        for s in ('left', 'right'):
            for a, b in (('shoulder', 'hip'), ('hip', 'shoulder')):
                over['xy'][f'{s}_{a}'][i:i + 3] = t['xy'][f'{s}_{b}'][i:i + 3]
    assert sport_form.movement(over, 'weightlifting', 'lift_back_squat')[0]['vid.lift_trunk_max_deg'] == pytest.approx(good['vid.lift_trunk_max_deg'], abs=3)


def test_an_arm_that_passes_overhead_is_not_behind_the_trunk():
    t = clock(14.4)
    k = sv.when('overhead_press', t, n=4)
    v, _ = values(body(t, trunk=3.0, upper=40 + 146 * k, elbow=100 * (1 - k) + 5), 'lift_overhead_press')
    assert v['reps'] >= 3 and v['elbow_behind_deg'] is None


def test_looks_that_count_differently_do_not_agree():
    assert [bm._level_of(x, max(x), 'count') for x in ((4, 4), (3, 4), (3, 6), (8, 11))] == ['agree', 'roughly', 'no', 'no']


@pytest.mark.parametrize('sport, name, form', [
    ('running', '100m', 'sprint'), ('running', '60m dash', 'sprint'), ('running', '400 m hurdles', 'sprint'), ('running', '1500 m', 'endurance'), ('running', 'Sprint triathlon', 'endurance'),
    ('weightlifting', 'squat_clean', None), ('weightlifting', 'zercher_squat', None), ('weightlifting', 'dumbbell_bench_press', None), ('weightlifting', 'db_shoulder_press', None),
    ('weightlifting', 'lift_bench_press', 'bench_press'), ('weightlifting', 'lift_back_squat', 'back_squat'), ('weightlifting', 'lift_barbell_row', 'bent_over_row')])
def test_only_the_exercise_itself_gets_its_table(sport, name, form):
    assert ef.find(sport, name) == form


# ------------------------------------------------------------------ the whole way with the real pose model
@pytest.mark.skipif(not (MODELS / 'pose_landmarker_full_full.task').is_file(), reason='MediaPipe pose model not available offline')
def test_a_drawn_squat_in_the_dark_is_read_and_a_too_dark_one_is_refused(tmp_path, monkeypatch):
    pytest.importorskip('cv2')
    monkeypatch.setattr(gait, 'MODEL_DIR', MODELS)
    params = gait.ADAPTER.default_params | {'max_seconds': 12, 'pose_model': 'full'}
    sv.write(tmp_path / 'SYNTHETIC dark.mp4', 'back_squat', how='dark', reps=3)
    track = gait.ADAPTER._video_track(tmp_path / 'SYNTHETIC dark.mp4', params)
    again = gait.ADAPTER._video_track(tmp_path / 'SYNTHETIC dark.mp4', params)                          # from the kept points
    assert len(again['looks']) == 2 and all(np.allclose(track['xy'][k], again['xy'][k], atol=0.01, equal_nan=True) for k in track['xy'])
    v, out = values(again, 'lift_back_squat')
    assert v['reps'] == 3 and v['trunk_most_deg'] == pytest.approx(38, abs=8) and v['hip_bottom_deg'] == pytest.approx(133, abs=15)
    assert again['video']['picture']['brightened'] and 'dark' in ' '.join(pl.notes(again['video']))
    sv.write(tmp_path / 'SYNTHETIC black.mp4', 'back_squat', how='very_dark', reps=1)
    with pytest.raises(AdapterInputError, match='too dark'):
        gait.ADAPTER._video_track(tmp_path / 'SYNTHETIC black.mp4', params)
