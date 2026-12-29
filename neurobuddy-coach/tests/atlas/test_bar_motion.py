"""Repetitions counted from the movement in the picture (owner 2026-12-28). SYNTHETIC curves and drawn clips whose repetitions are known."""
import json

import numpy as np
import pytest

from backend.atlas import bar_motion as bar, body_motion as bm, gait
from backend.atlas.connectors import start_align

FPS = 10.0


def curve(starts, seconds=50, size=10.0, out=1.2, hold=0.4, back=1.2, sign=1, drift=0.0, noise=0.05, before=()):
    """A bar that rests, goes out by `size`, holds and comes back. before: (from, to, how far) movements that are not repetitions. Down is positive."""
    t = np.arange(0.1, seconds, 1 / FPS)
    ease = lambda x: (1 - np.cos(np.pi * np.clip(x, 0, 1))) / 2  # noqa: E731
    z = np.random.default_rng(3).normal(0, noise, len(t)) + drift * t
    for s in starts:
        z += sign * size * (ease((t - s) / out) - ease((t - s - out - hold) / back))
    for a, b, far in before:
        z += far * ease((t - a) / (b - a))
    return {'t': t, 'z': z, 'shaky': 0.0}


@pytest.mark.parametrize('way, sign', [('down', 1), ('up', -1)])
@pytest.mark.parametrize('starts', [[10, 14, 18], [10, 13, 16, 19, 22], [8, 14, 21, 27, 37], [5 + 2.9 * k for k in range(12)]])
def test_every_repetition_is_counted_once_at_its_time(way, sign, starts):
    for noise in (0.0, 0.15):
        got = bar.steady(curve(starts, sign=sign, noise=noise), way)
        assert [r[0] for r in got['reps']] == pytest.approx(starts, abs=0.45) and got['first'] == way and got['alone']
        assert [r[2] - r[0] for r in got['reps']] == pytest.approx([2.8] * len(starts), abs=0.7)
        ten = 1.2 * (np.arccos(1 - 0.2) - 0) / np.pi                                          # a tenth of the way, of this shape
        down = [m[1] - m[0] for m in got['moments']]
        assert down == pytest.approx([1.2 - 2 * ten] * len(starts), abs=0.25)


def test_walking_in_unracking_and_putting_away_are_not_repetitions():
    """Into the first way out and out of the last way back the bar goes on without a stop, or rests at the shoulders in between. A squat and a press."""
    walk = [(0, 3, -30), (4, 6, 12)]
    squat = curve([12, 16, 20, 24], before=[*walk, (28, 30, 5), (33, 36, -35)])
    assert [r[0] for r in bar.steady(squat, 'down')['reps']] == pytest.approx([12, 16, 20, 24], abs=0.45)
    press = curve([15, 20, 25, 30], sign=-1, before=[(1, 3, 20), (11, 13, -14), (35, 38, 25)])
    assert [r[0] for r in bar.steady(press, 'up')['reps']] == pytest.approx([15, 20, 25, 30], abs=0.45)


def test_a_slow_drift_of_the_body_does_not_hide_a_row():
    got = bar.steady(curve([8 + 2.6 * k for k in range(7)], size=5, out=0.8, hold=0.1, back=1.1, sign=-1, drift=0.35, before=[(29, 31, -40)]), 'up')
    assert len(got['reps']) == 7


def test_the_last_repetition_counts_when_the_weight_goes_straight_on_to_the_floor():
    """Seen in real workouts (2026-12-28): the last row or press is made, and from its top the weight goes down in one movement, without a stop where the others end."""
    got = bar.steady(curve([8, 11, 14, 17], sign=-1, before=[(20, 21.2, -10), (21.6, 24, 32)]), 'up')
    assert [r[0] for r in got['reps']] == pytest.approx([8, 11, 14, 17, 20], abs=0.45) and not got['maybe'] and got['last']
    half = bar.steady(curve([8, 11, 14, 17], sign=-1, before=[(20, 21.2, -5), (21.6, 24, 27)]), 'up')          # half the way up is not a repetition
    assert len(half['reps']) == 4 and not half['last']


def test_picking_the_weight_up_before_the_set_is_said_and_not_counted():
    got = bar.steady(curve([8, 11, 14, 17], sign=-1, before=[(3.5, 5, -25), (5.4, 6.6, 10)]), 'up')
    assert len(got['reps']) == 4 and got['maybe'] and got['maybe_s'] == pytest.approx(3.5, abs=0.5)


def test_a_first_or_last_movement_that_is_not_sure_gives_no_number_unless_the_body_shows_the_same(monkeypatch):
    """SYNTHETIC: a set after the weight was picked up, and one that ends with the weight being put away. The clip is measured from the doubtful movement on, so that the doubt is seen there too."""
    first = curve([8, 11, 14, 17], sign=-1, before=[(3.5, 5, -25), (5.4, 6.6, 10)])
    last = curve([8, 11, 14, 17], sign=-1, before=[(20, 21, -8), (21, 24, 40)])
    nobody = {'state': 'none', 'start_s': None, 'end_s': None, 'count': None, 'why': 'x'}
    for c, words, from_s in ((first, 'between 4 and 5', 3.5), (last, 'between 4 and 5', None)):
        got = bm.measure(unseen(25) | {'bar': c}, 'weightlifting', 'lift_bent_over_row')
        assert got['values']['body.lift_reps.pose2d'] is None and any(words in n for n in got['notes'])
        monkeypatch.setattr(bar, 'curve', lambda *a, c=c, **k: c)
        kept = start_align._bar('x.mp4')
        alone = start_align.with_lift(nobody | {'bar': kept}, 'lift_bent_over_row')
        assert alone['count'] is None and alone.get('look_from_s') == (from_s and pytest.approx(from_s, abs=0.5))
        n, at = kept['up']['count'], kept['up']['start_s']
        body = {'state': 'found', 'start_s': at, 'end_s': at + 10, 'count': n, 'read_s': 25.0, 'why': None, 'bar': kept}
        assert (sure := start_align.with_lift(body, 'lift_bent_over_row'))['state'] == 'found' and sure['count'] == n


def test_a_hitch_or_a_flicker_does_not_cut_a_long_set_in_two():
    starts = [5 + 3 * k for k in range(9)]
    c = curve(starts, sign=-1)
    c['z'][170:200:4] += 3.0                                                                    # single pictures that jump
    assert len(bar.steady(c, 'up')['reps']) == 9
    slow = curve([5, 8, 11, 14], sign=-1)['z'] + curve([25, 28, 31, 34], sign=-1)['z'] + curve([18], out=3.2, sign=-1)['z']      # one that takes more than twice as long on the way up
    got = bar.steady({'t': c['t'], 'z': slow, 'shaky': 0.0}, 'up')
    assert len(got['reps']) == 9 and got['alone']


def test_one_repetition_more_or_less_is_settled_by_the_body_or_not_at_all():
    out = {'values': {bm.metric_id('weightlifting', k): 1.0 for k, *_ in bm.KEYS['weightlifting']}, 'sure': {}, 'sides': [{'side': 'left'}], 'reps': [{'n': i} for i in range(9)], 'series': {}, 'notes': [], 'any': True}
    out['bar'] = {'maybe': True, 'last': False}
    bm._one_more(out)
    assert out['values'][bm.metric_id('weightlifting', 'reps')] is None and out['reps'] == [] and 'between 9 and 10' in out['notes'][-1]


def test_no_set_no_answer():
    still = curve([])
    assert bar.steady(still, 'down') is None and bar.steady(None, 'down') is None
    assert bar.steady(curve([10, 14]), 'down') is None                                         # two are not a set
    uneven = curve([10], before=[(16, 17, 25), (18, 19, -25), (25, 26, 3), (27, 28, -3)])
    assert bar.steady(uneven, 'down') is None
    assert bar.steady(curve([10, 14, 18, 22]) | {'shaky': 0.6}, 'down') is None                # a phone that is carried
    r = np.random.default_rng(5)
    found = sum(bar.steady({'t': still['t'], 'z': np.cumsum(np.repeat(r.normal(0, 1, 50), 10)[:len(still['t'])]), 'shaky': 0.0}, 'down') is not None for _ in range(100))
    assert found <= 25, found                                                                  # moving about without a plan: seldom a set, and only a clip named as a lift is asked


def test_two_sets_are_said():
    got = bar.steady(curve([3, 6, 9, 32, 36, 40, 44], seconds=60), 'down')
    assert len(got['reps']) == 4 and not got['alone']


def test_which_way_a_lift_goes():
    assert [bar.way_of(x) for x in ('lift_back_squat', 'lift_bench_press', 'lift_overhead_press', 'lift_bent_over_row', 'lift_deadlift')] == ['down', 'down', 'up', 'up', 'up']
    assert [bar.way_of(x) for x in (None, 'lifting_unnamed', 'lift_dumbbell_curl')] == [None, None, None]


@pytest.fixture(scope='module')
def clip(tmp_path_factory):
    """SYNTHETIC: a textured disc before a textured wall goes down and up four times, from second 2 on, every 2.5 s."""
    import cv2
    path = tmp_path_factory.mktemp('bar') / 'SYNTHETIC bar.mp4'
    r = np.random.default_rng(1)
    wall, disc = (cv2.normalize(cv2.GaussianBlur(r.integers(0, 255, (320, 240, 3), np.uint8), (0, 0), 9), None, 0, 255, cv2.NORM_MINMAX) for _ in range(2))
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 30, (240, 320))
    for i in range(30 * 14):
        s = i / 30 - 2
        y = 110 + (70 * (1 - np.cos(2 * np.pi * (s % 2.5) / 2)) / 2 if 0 <= s < 10 and s % 2.5 < 2 else 0)
        img, mask = wall.copy(), np.zeros((320, 240), np.uint8)
        cv2.circle(mask, (120, int(round(y))), 45, 255, -1)
        moved = np.roll(disc, int(round(y)), axis=0)
        img[mask > 0] = moved[mask > 0]
        w.write(img)
    w.release()
    return path


def test_a_drawn_clip_is_counted_and_kept_beside_the_video(clip):
    c = bar.of(clip, {'max_seconds': 20})
    got = bar.steady(c, 'down')
    assert [r[0] for r in got['reps']] == pytest.approx([2, 4.5, 7, 9.5], abs=0.5) and [r[1] for r in got['reps']] == pytest.approx([3, 5.5, 8, 10.5], abs=0.3)
    kept = list(clip.parent.glob('.bar-*.json'))
    assert len(kept) == 1 and bar.of(clip, {'max_seconds': 20})['z'].tolist() == json.loads(kept[0].read_text())['z']
    assert bar.of(clip, {'max_seconds': 20, 'start_s': 13.5}) is None                          # nothing is left to read: the report goes on without it
    seen = start_align.with_lift({'state': 'none', 'start_s': None, 'end_s': None, 'count': None, 'why': 'x', 'bar': start_align._bar(clip)}, 'lift_bench_press')
    assert seen['state'] == 'found' and seen['count'] == 4 and seen['start_s'] == pytest.approx(2, abs=0.5) and seen['end_s'] == pytest.approx(11.6, abs=0.6)
    assert start_align.with_lift({'state': 'none', 'bar': {}}, 'lift_bench_press') == {'state': 'none', 'bar': {}} and start_align.with_lift(None, 'lift_bench_press') is None


def unseen(seconds):
    t = np.arange(0, seconds, 1 / 30)
    return {'fps': 30.0, 't': t, 'xy': {k: np.full((len(t), 2), np.nan) for k in gait.LANDMARKS}, 'vis': {k: np.zeros(len(t)) for k in gait.LANDMARKS}, 'video': {'duration_s': seconds}}


def test_a_set_that_no_tracker_can_follow_still_has_its_count_and_times():
    out = bm.measure(unseen(50) | {'bar': curve([10, 14, 18, 28])}, 'weightlifting', 'lift_bench_press')
    v = {k.split('.')[1]: x for k, x in out['values'].items() if x is not None}
    assert v['lift_reps'] == 4 and set(v) == {'lift_reps', 'lift_rep_down_s', 'lift_rep_up_s', 'lift_rep_turn_s'} and out['any']
    assert [r['start_s'] for r in out['reps']] == pytest.approx([10, 14, 18, 28], abs=0.5) and out['sure']['reps']['level'] == 'bar_only'
    page = bm.html(out)
    assert 'counted from the bar' in page and 'cannot follow the set' in ' '.join(out['notes'])
    assert not bm.measure(unseen(50) | {'bar': curve([10, 14, 18, 28])}, 'weightlifting', 'lifting_unnamed')['any']      # which way it goes is not known


def test_a_set_that_goes_on_after_the_part_that_was_read_has_no_count():
    track = unseen(20) | {'bar': curve([3, 7, 11, 15.9], seconds=20)}
    track['video'] = {'duration_s': 60.0}
    out = bm.measure(track, 'weightlifting', 'lift_bench_press')
    assert out['values']['body.lift_reps.pose2d'] is None and any('may go on' in n for n in out['notes'])


def test_the_bar_that_loses_a_part_of_the_set_does_not_overrule_the_body():
    """SYNTHETIC: eight squats, and the picture shows only the first four of them evenly."""
    from test_body_motion import squat
    body = squat(8, 2.5)
    starts = [r['start_s'] for r in bm.measure(body, 'weightlifting', 'lift_back_squat')['reps']]
    assert len(starts) == 8
    half = curve(starts[:4], seconds=float(body['t'][-1]), out=0.9, hold=0.1, back=0.9)
    assert len(bar.steady(half, 'down')['reps']) == 4
    alone = bm.measure({**body, 'bar': half}, 'weightlifting', 'lift_back_squat')              # one tracker only: nobody says which is right
    assert alone['values']['body.lift_reps.pose2d'] is None and alone['reps'] == [] and any('no number and no times' in n for n in alone['notes'])
    assert alone['values']['body.lift_knee_range_deg.pose2d'] is not None
    both = bm.measure({**body, 'bar': half, 'looks': [body['xy'], body['xy']]}, 'weightlifting', 'lift_back_squat')
    assert both['values']['body.lift_reps.pose2d'] == 8 and any('only 4 of the 8' in n for n in both['notes'])


def test_a_movement_that_is_hardly_seen_counts_only_together_with_the_body():
    """SYNTHETIC: somebody far away. The picture shows four of six squats, or six, or nobody can be followed."""
    from test_body_motion import squat
    body = squat(6, 2.5)
    starts = [r['start_s'] for r in bm.measure(body, 'weightlifting', 'lift_back_squat')['reps']]
    far = lambda k: curve(starts[:k], seconds=float(body['t'][-1]), out=0.9, hold=0.1, back=0.9, size=0.35, noise=0.003)  # noqa: E731
    assert bar.steady(far(4), 'down')['weak'] and not bar.steady(curve(starts), 'down')['weak']
    n = lambda track: bm.measure(track, 'weightlifting', 'lift_back_squat')['values']['body.lift_reps.pose2d']  # noqa: E731
    looks = {**body, 'looks': [body['xy'], body['xy']]}
    assert n({**looks, 'bar': far(4)}) == 6 and n({**looks, 'bar': far(6)}) == 6
    assert n(unseen(20) | {'bar': far(4)}) is None
    seen = {'down': {'start_s': 4.0, 'end_s': 16.0, 'count': 4, 'alone': True, 'weak': True, 'read_s': 299.0}}
    found = {'state': 'found', 'start_s': 2.8, 'end_s': 30.0, 'count': 6, 'read_s': 299.0, 'why': None, 'bar': seen}
    nobody = {'state': 'none', 'start_s': None, 'end_s': None, 'count': None, 'why': 'x', 'bar': seen}
    assert start_align.with_lift(found, 'lift_back_squat') == found
    later = found | {'start_s': 100.0, 'end_s': 120.0, 'count': 4}                                            # as many, but another moment
    assert start_align.with_lift(later, 'lift_back_squat') == later
    alone = start_align.with_lift(nobody, 'lift_back_squat')
    assert (alone['state'], alone['start_s'], alone['count']) == ('unsure', 4.0, None)


def test_the_start_is_certain_only_when_the_bar_and_the_body_show_the_same_set():
    seen = lambda start, count: {'down': {'start_s': start, 'end_s': start + 12, 'count': count, 'alone': True, 'read_s': 299.0}}  # noqa: E731
    body = {'state': 'found', 'start_s': 2.8, 'end_s': 30.0, 'count': 8, 'read_s': 299.0, 'why': None}
    far = start_align.with_lift(body | {'bar': seen(200.0, 3)}, 'lift_back_squat')
    assert (far['state'], far['start_s'], far['count'], far['why']) == ('unsure', 2.8, 8, start_align.NOT_THE_SAME)
    near = start_align.with_lift(body | {'bar': seen(4.0, 8)}, 'lift_back_squat')
    assert (near['state'], near['start_s'], near['count']) == ('found', 4.0, 8)
    nobody = {'state': 'none', 'start_s': None, 'end_s': None, 'count': None, 'why': 'x'}
    assert [start_align.with_lift(nobody | {'bar': seen(20.0, n)}, 'lift_back_squat')['state'] for n in (3, 5)] == ['unsure', 'found']
