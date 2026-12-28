"""The start of the exercise in the video and on the watch (owner 2026-12-27). SYNTHETIC body tracks and watch samples whose start is known."""
import numpy as np
import pytest

from backend.atlas.connectors import start_align as sa

FPS, TRUNK = 15.0, 150.0


def body(seconds, noise=1.5, seed=1):
    """Someone standing still, seen from behind. -> (t, {point: (n, 2)}), y down, in pictures of 1080 x 1920."""
    t = np.arange(0, seconds, 1 / FPS)
    r = np.random.default_rng(seed)
    at = {'shoulder': 700, 'hip': 700 + TRUNK, 'wrist': 880, 'ankle': 1180}
    xy = {f'{s}_{k}': np.column_stack([np.full(len(t), 500.0 + (40 if s == 'left' else -40)), np.full(len(t), float(y))]) + r.normal(0, noise, (len(t), 2))
          for k, y in at.items() for s in ('left', 'right')}
    return t, xy


def track(t, xy, gone=()):
    vis = {k: np.ones(len(t)) for k in xy}
    for a, b in gone:
        for v in vis.values():
            v[(t >= a) & (t < b)] = 0.0
    return {'t': t, 'xy': xy, 'vis': vis}


def stride(t, xy, start, stop, spm, lift=45):
    """Steps from start to stop: the feet rise in turn, the body bounces with every step."""
    on = (t >= start) & (t < stop)
    ph = np.pi * spm / 60 * (t - start)
    for s, sign in (('left', 1), ('right', -1)):
        xy[f'{s}_ankle'][on, 1] -= np.maximum(0, sign * np.sin(ph[on])) * lift
        for k in ('hip', 'shoulder', 'wrist'):
            xy[f'{s}_{k}'][on, 1] += 8 * np.cos(2 * ph[on])


def reps(t, xy, points, start, n, every, size):
    for k in range(n):
        on = (t >= start + k * every) & (t < start + (k + 0.8) * every)
        for p in points:
            for s in ('left', 'right'):
                xy[f'{s}_{p}'][on, 1] += size * np.sin(np.pi * (t[on] - start - k * every) / (0.8 * every))


def running(walk=(3, 9), start=12.0, stop=52.0, seconds=60, spm=170, gone=()):
    t, xy = body(seconds)
    if walk:
        stride(t, xy, *walk, 105, lift=20)
    stride(t, xy, start, stop, spm)
    return track(t, xy, gone), seconds


@pytest.mark.parametrize('spm', [140, 170, 200, 230])
def test_the_first_running_step_is_found_not_the_walk_to_the_treadmill(spm):
    got = sa.in_video(running(spm=spm)[0], 'running', 60)
    assert got['state'] == 'found' and abs(got['start_s'] - 12) <= 0.6 and abs(got['end_s'] - 52) <= 0.6
    assert abs(got['count'] - 40 * spm / 60) <= 3


def test_video_that_begins_or_ends_during_the_run():
    got = sa.in_video(running(walk=None, start=0, stop=60)[0], 'running', 60)
    assert got['state'] == 'unsure' and 'already going on' in got['why'] and got['end_s'] is None
    got = sa.in_video(running(gone=[(0, 13)])[0], 'running', 60)
    assert got['state'] == 'unsure' and 'not visible' in got['why']
    assert sa.in_video(running(gone=[(30, 31.5)])[0], 'running', 60)['end_s'] == pytest.approx(52, abs=0.6)        # lost for a moment, one run


def test_no_running_is_not_a_start():
    t, xy = body(40)
    assert sa.in_video(track(t, xy), 'running', 40)['state'] == 'none'
    stride(t, xy, 5, 35, 108, lift=20)
    assert sa.in_video(track(t, xy), 'running', 40)['state'] == 'none'                                              # walking
    t, xy = body(40)
    stride(t, xy, 5, 8, 170)
    assert sa.in_video(track(t, xy), 'running', 40)['state'] == 'none'                                              # three seconds of steps
    assert 'body' in sa.in_video(track(t, xy, [(0, 40)]), 'running', 40)['why']


@pytest.mark.parametrize('points, size, n', [(('hip', 'shoulder', 'wrist'), 110, 5), (('wrist',), -120, 8), (('shoulder', 'wrist'), 90, 6)])
def test_the_first_repetition_of_a_lift(points, size, n):
    """A squat (hips down), a press (hands up) and a row or deadlift (trunk)."""
    t, xy = body(50)
    stride(t, xy, 2, 6, 105, lift=20)
    reps(t, xy, points, 15, n, 3.0, size)
    got = sa.in_video(track(t, xy), 'strength', 50)
    assert got['state'] == 'found' and abs(got['start_s'] - 15) <= 0.7 and got['count'] == n
    assert abs(got['end_s'] - (15 + 3 * (n - 1) + 2.4)) <= 0.7


def test_two_movements_are_not_a_set():
    t, xy = body(40)
    reps(t, xy, ('hip', 'shoulder', 'wrist'), 10, 2, 3.0, 110)
    assert sa.in_video(track(t, xy), 'strength', 40)['state'] == 'none'


# ---------------------------------------------------------------- the watch
def watch(start=9, stop=49, length=52, per_min=85, speed=3.5):
    t = [1000 * i for i in range(length)]
    on = [start <= i <= stop for i in range(length)]
    return (t, [speed * x for x in on]), (t, [per_min * x for x in on]), length


@pytest.mark.parametrize('per_min', [85, 170])
def test_watch_start_in_strides_or_steps(per_min):
    got = sa.in_watch('running', *watch(per_min=per_min))
    assert (got['state'], got['start_s'], got['end_s'], got['by']) == ('found', 9.0, 49.0, 'cadence')


def test_watch_walk_before_the_run_and_no_cadence():
    s, (t, c), n = watch()
    c = [52 if i < 9 else x for i, x in enumerate(c)]                       # walking, 104 steps per minute
    assert sa.in_watch('running', s, (t, c), n)['start_s'] == 9.0
    got = sa.in_watch('running', s, ([], []), n)
    assert (got['start_s'], got['by']) == (9.0, 'speed')
    assert sa.in_watch('running', ([], []), ([], []), n)['state'] == 'none'
    assert sa.in_watch('running', *watch(start=0))['state'] == 'unsure'
    assert sa.in_watch('running', *watch(stop=51))['end_s'] is None
    got = sa.in_watch('strength', *watch())
    assert got['state'] == 'none' and 'heart rate' in got['why']


# ---------------------------------------------------------------- both together
def seen(a, b, state='found'):
    return {'state': state, 'start_s': a, 'end_s': b, 'count': None, 'why': None if state == 'found' else 'x'}


def test_start_and_stop_must_agree():
    got = sa.compare(seen(14, 57), seen(9, 51))
    assert (got['state'], got['gap_ms'], got['u_ms'], got['reasons']) == ('aligned', -5000, 6000, [])
    assert sa.compare(seen(14, 57), seen(9, 51))['state'] == 'aligned'
    assert sa.compare(seen(14, 57), seen(9, 51))['state'] == 'aligned'
    for v, w in ((seen(14, 57), seen(9, 40)), (seen(14, 57, 'unsure'), seen(9, 51))):
        got = sa.compare(v, w)
        assert got['state'] == 'check' and got['gap_ms'] == -5000 and got['reasons']
    # one recording stops during the run: the starts are lined up, and it is said that the end could not check them
    got = sa.compare(seen(14, None) | {'read_s': 50}, seen(9, 51), 60)
    assert (got['state'], got['gap_ms'], got['u_ms'], len(got['reasons'])) == ('aligned', -5000, 6000, 1)
    assert sa.compare(seen(14, 57), seen(9, None), 52)['state'] == 'aligned'
    assert sa.compare(seen(14, 57), seen(9, None), 90)['state'] == 'check'               # 81 s on the watch, 43 s in the video


def test_a_lift_starts_with_the_watch_by_agreement_and_only_when_that_can_be():
    lift = sa.in_watch('strength', *watch())
    got = sa.compare(seen(14, 57), lift, 60)
    assert (got['state'], got['gap_ms'], got['u_ms']) == ('assumed', -14_000, None) and 'heart rate' in got['reasons'][0]
    for v, length in ((seen(14, 57), 600), (seen(14, 57), 20), (seen(14, 57), None), (seen(14, 57, 'unsure'), 60)):     # a session, too short, unknown, unclear
        assert sa.compare(v, lift, length)['state'] == 'video_only'
    still = sa.in_watch('running', ([1000 * i for i in range(60)], [0.8] * 60), ([1000 * i for i in range(60)], [40] * 60), 60)
    assert still['state'] == 'none' and sa.compare(seen(14, 57), still, 60)['state'] == 'video_only'      # it recorded, and shows no running
    quiet = sa.in_watch('running', ([], []), ([], []), 60)
    assert sa.compare(seen(14, 57), quiet, 60)['state'] == 'assumed'


def test_nothing_seen_in_the_video():
    assert sa.compare(sa._none('no'), seen(9, 51))['state'] == 'none'


# ---------------------------------------------------------------- more than one run, pauses, long walks (independent review 2026-12-27)
def test_two_runs_are_never_lined_up_by_themselves():
    t, xy = body(150)
    stride(t, xy, 10, 53, 170)
    stride(t, xy, 100, 140, 170)
    v = sa.in_video(track(t, xy), 'running', 150)
    assert v['state'] == 'unsure' and 'more than one' in v['why']
    assert sa.compare(v, seen(10, 50))['state'] == 'check'
    n = list(range(80))
    w = sa.in_watch('running', ([], []), ([1000 * i for i in n], [85 * (5 <= i <= 15 or 40 <= i <= 44) for i in n]), 80)
    assert w['state'] == 'unsure' and 'more than one' in w['why']


def test_a_short_run_needs_a_closer_stop():
    assert sa.compare(seen(3, 9), seen(5, 15))['state'] == 'check'
    assert sa.compare(seen(3, 9), seen(5, 12))['state'] == 'aligned'


def test_a_pause_of_the_watch_is_not_running():
    t = [1000 * i for i in range(5, 26)] + [1000 * i for i in range(86, 107)] + [110_000]
    w = sa.in_watch('running', ([], []), (t, [85] * 42 + [0]), 111)
    assert w['state'] == 'unsure' and w['end_s'] - w['start_s'] == 20
    t = [1000 * i for i in range(0, 60, 4)]                                                    # smart recording: a sample every few seconds
    assert sa.in_watch('running', ([], []), (t, [85 * (8 <= x / 1000 <= 48) for x in t]), 60)['start_s'] == 8


@pytest.mark.parametrize('walk, run', [(52, 85), (112, 170)])
def test_a_long_walk_before_a_short_run(walk, run):
    t = [1000 * i for i in range(350)]
    w = sa.in_watch('running', ([], []), (t, [walk if i < 300 else run if i < 340 else 0 for i in range(350)]), 350)
    assert (w['state'], w['start_s'], w['end_s']) == ('found', 300, 339)


def test_a_warm_up_before_the_set_is_said():
    t, xy = body(70)
    reps(t, xy, ('wrist',), 3, 6, 2.0, -120)
    reps(t, xy, ('hip', 'shoulder', 'wrist'), 30, 5, 3.0, 110)
    v = sa.in_video(track(t, xy), 'strength', 70)
    assert v['state'] == 'unsure' and 'warm-up' in v['why']


def press(t, xy, start, n, every=3.0, up=230):
    """The hands wait at the shoulders and go up n times."""
    for s in ('left', 'right'):
        xy[f'{s}_wrist'][t >= start - 3, 1] = xy[f'{s}_shoulder'][t >= start - 3, 1] - 10
    reps(t, xy, ('wrist',), start, n, every, -up)


def test_a_press_whose_hands_are_hidden_at_the_shoulders_is_found():
    """Found with a drawn press and on a real one: the hands are seen only above the shoulders, so the way up to the first and the way down from the last repetition is partly missing."""
    t, xy = body(40)
    press(t, xy, 15, 3)
    clip = track(t, xy)
    whole = sa.in_video(clip, 'strength', 40)
    assert whole['state'] == 'found' and whole['count'] == 3 and abs(whole['start_s'] - 15) <= 0.7
    up = np.mean([xy[f'{s}_shoulder'][:, 1] - xy[f'{s}_wrist'][:, 1] for s in ('left', 'right')], axis=0)
    away = (t < 15.7) | (t > 22.7)                                                                                  # seen again in the middle of the first way up, gone in the middle of the last way down
    for s in ('left', 'right'):
        clip['vis'][f'{s}_wrist'][away] = 0.0
    assert up[~away][0] > 0.35 * TRUNK
    got = sa.in_video(clip, 'strength', 40)
    assert got['count'] == 3 and got['state'] == 'unsure' and 'hands' in got['why'] and 15 <= got['start_s'] <= 16


def test_setting_up_and_standing_between_squats_are_not_repetitions():
    """Found on a public clip of a squat: taking the bar out of the rack 6 s earlier counted as the first repetition, and standing between the squats as one more."""
    t, xy = body(40)
    points = ('hip', 'shoulder', 'wrist')
    reps(t, xy, points, 8, 1, 3.0, 60)
    reps(t, xy, points, 15.5, 4, 2.7, 200)
    got = sa.in_video(track(t, xy), 'strength', 40)
    assert got['count'] == 4 and abs(got['start_s'] - 15.5) <= 0.7


def test_the_main_tracker_looks_again_only_when_the_quick_look_finds_nothing(monkeypatch):
    from backend.atlas import gait
    asked = []
    still, moving = body(40), body(40)
    reps(*moving, ('hip', 'shoulder', 'wrist'), 12, 5, 3.0, 110)
    quick, slow = {}, {}
    monkeypatch.setattr(gait, 'video_landmarks', lambda path, **k: track(*quick['clip']) | {'video': {'duration_s': 40.0}})
    monkeypatch.setattr(gait, 'main_track', lambda path, **k: asked.append(k) or slow['clip'] and track(*slow['clip']))
    quick['clip'], slow['clip'] = moving, still
    assert sa.read('SYNTHETIC.mp4', 'strength')['state'] == 'found' and not asked
    quick['clip'], slow['clip'] = still, moving
    got = sa.read('SYNTHETIC.mp4', 'strength')
    assert got['state'] == 'found' and abs(got['start_s'] - 12) <= 0.7 and got['version'] == sa.VERSION and asked == [{'max_seconds': sa.SECOND_READ_S, 'sample_fps': sa.SECOND_FPS['strength']}]
    for slow['clip'] in (None, still):                                                                              # no main tracker on this server, or it finds nothing either
        got = sa.read('SYNTHETIC.mp4', 'strength')
        assert got['state'] == 'none' and 'repeated' in got['why'] and got['version'] == sa.VERSION
    monkeypatch.setattr(sa, 'in_video', lambda clip, kind, length, usual=sa.in_video: usual(clip, kind, length) | ({'state': 'unsure', 'count': 3} if 'quick' in clip else {}))
    monkeypatch.setattr(gait, 'video_landmarks', lambda path, **k: track(*still) | {'quick': 1, 'video': {'duration_s': 40.0}})
    slow['clip'] = moving
    assert sa.read('SYNTHETIC.mp4', 'strength')['count'] == 5                                                        # an unsure quick look is checked too


def test_elbows_that_tremble_do_not_beat_the_hips_of_a_squat_but_count_a_row_with_hidden_hands():
    t, xy = body(60)
    xy |= {f'{s}_elbow': xy[f'{s}_shoulder'] + [0, 90] for s in ('left', 'right')}
    reps(t, xy, ('hip', 'shoulder', 'elbow'), 20, 5, 4.0, 110)
    for s in ('left', 'right'):
        xy[f'{s}_elbow'][:, 1] += 45 * np.sin(2 * np.pi * t / 2.5)
    got = sa.in_video(track(t, xy), 'strength', 60)
    assert got['state'] == 'found' and got['count'] == 5 and abs(got['start_s'] - 20) <= 0.7

    t, xy = body(60)
    xy |= {f'{s}_elbow': xy[f'{s}_shoulder'] + [0, 90] for s in ('left', 'right')}
    reps(t, xy, ('elbow',), 20, 8, 2.5, -90)
    row = track(t, xy)
    for s in ('left', 'right'):
        row['vis'][f'{s}_wrist'][:] = 0.0
    got = sa.in_video(row, 'strength', 60)
    assert got['state'] == 'found' and got['count'] == 8 and abs(got['start_s'] - 20) <= 0.7


def test_a_close_look_at_a_part_of_a_long_clip_or_one_that_fails_does_not_replace_what_was_seen(monkeypatch):
    from backend.atlas import gait
    t, xy = body(260)
    points = ('hip', 'shoulder', 'wrist')
    reps(t, xy, points, 60, 4, 3.0, 110)
    reps(t, xy, points, 200, 8, 3.0, 110)
    early = t < sa.SECOND_READ_S
    monkeypatch.setattr(gait, 'video_landmarks', lambda path, **k: track(t, xy) | {'video': {'duration_s': 260.0}})
    monkeypatch.setattr(gait, 'main_track', lambda path, **k: track(t[early], {k: v[early] for k, v in xy.items()}))
    got = sa.read('SYNTHETIC.mp4', 'strength')
    assert got['state'] == 'unsure' and got['count'] == 8 and abs(got['start_s'] - 200) <= 0.7

    def stops(path, **k):
        raise sa.AdapterInputError('SYNTHETIC: it stopped')
    monkeypatch.setattr(gait, 'main_track', stops)
    assert sa.read('SYNTHETIC.mp4', 'strength')['count'] == 8


def test_a_repetition_after_a_longer_rest_under_the_bar_belongs_to_the_set():
    """Found on a real squat: 10 s of rest before the last repetition ended the set for the Atlas. Putting the bar away after such a rest, which goes less far, still ends it."""
    points = ('hip', 'shoulder', 'wrist')
    for rest, size, want in ((10, 110, 5), (10, 75, 4), (30, 110, 4)):
        t, xy = body(80)
        reps(t, xy, points, 10, 4, 5.0, 110)
        reps(t, xy, points, 29 + rest, 1, 5.0, size)
        assert sa.in_video(track(t, xy), 'strength', 80)['count'] == want, (rest, size)


def test_moving_away_during_the_rest_ends_the_set():
    t, xy = body(80)
    points = ('hip', 'shoulder', 'wrist')
    reps(t, xy, points, 10, 4, 5.0, 110)
    reps(t, xy, points, 39, 1, 5.0, 110)
    assert sa.in_video(track(t, xy, gone=[(32, 36)]), 'strength', 80)['count'] == 4                                 # not seen in between: nobody knows


def bench(t, xy):
    """The same body lying on its back: the trunk runs along the picture, the hands are above the shoulders."""
    for s in ('left', 'right'):
        xy[f'{s}_hip'][:, 1] = xy[f'{s}_shoulder'][:, 1] + 10
        xy[f'{s}_hip'][:, 0] = xy[f'{s}_shoulder'][:, 0] - 3 * TRUNK
        xy[f'{s}_wrist'][:, 1] = xy[f'{s}_shoulder'][:, 1] - 320


def test_on_a_bench_only_the_hands_count():
    """The height of a lying trunk is near 0, so every tremble looked like a repetition. The lift is read from the hands, and shuffling onto the bench is not a set."""
    t, xy = body(50)
    bench(t, xy)
    reps(t, xy, ('hip', 'shoulder'), 3, 5, 2.0, 60)
    assert sa.in_video(track(t, xy), 'strength', 50)['state'] == 'none'
    reps(t, xy, ('wrist',), 20, 4, 3.5, 280)
    got = sa.in_video(track(t, xy), 'strength', 50)
    assert got['count'] == 4 and abs(got['start_s'] - 20) <= 0.7


def test_what_a_clip_without_a_workout_shows(monkeypatch):
    from backend.atlas import gait
    run = running()[0]
    t, xy = body(60)
    reps(t, xy, ('hip', 'shoulder', 'wrist'), 20, 5, 4.0, 110)
    squat, still = track(t, xy), track(*body(60))
    t, xy = body(60)
    for s, sign in (('left', 1), ('right', -1)):                                                                    # pedals at 80 turns per minute: the feet go like steps, the body stays
        xy[f'{s}_ankle'][:, 1] += sign * 60 * np.sin(2 * np.pi * 80 / 60 * t)
    ride = track(t, xy)
    assert sa.in_video(ride, 'running', 60)['state'] != 'none' and [sa.shown(x) for x in (run, squat, still, ride)] == ['running', 'strength', None, None]
    monkeypatch.setattr(gait, 'main_track', lambda path, **k: None)
    for clip, kind, state in ((run, 'running', 'found'), (squat, 'strength', 'found'), (ride, None, 'none')):
        monkeypatch.setattr(gait, 'video_landmarks', lambda path, clip=clip, **k: clip | {'video': {'duration_s': 60.0}})
        got = sa.read_any('SYNTHETIC.mp4')
        assert (got['kind'], got['state'], got['version']) == (kind, state, sa.VERSION)
