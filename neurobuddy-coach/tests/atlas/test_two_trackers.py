"""RF-DETR as the main tracker with MediaPipe as the cross-check (pose_rfdetr.py, pose_looks.settle). All bodies and clips are SYNTHETIC."""
import hashlib
import os
from pathlib import Path

import numpy as np
import pytest

from backend.atlas import gait, pose_looks as pl, pose_rfdetr as rf, synthetic_form_video as sv
from backend.atlas.adapter_base import AdapterInputError

MODELS = Path(os.environ.get('ATLAS_POSE_MODEL_DIR') or Path.home() / '.atlas-models')
FPS, TRUNK = 60.0, 200.0
T = np.arange(int(6 * FPS)) / FPS
AT = np.arange(0, len(T), 4)                    # the main tracker reads 15 of the 60 pictures a second
BODY = list(pl.MAIN) + list(pl.FEET)


def bodies(wrist_hz=2.0):
    """A standing SYNTHETIC body whose left wrist swings. (n, 33, 2) in pixels."""
    xy = np.zeros((len(T), 33, 2)) + [400.0, 300.0]
    for j, p in {0: (400, 240), 7: (405, 240), 8: (395, 240), 11: (430, 300), 12: (370, 300), 13: (440, 390), 14: (360, 390), 15: (450, 470), 16: (350, 470), 23: (420, 500), 24: (380, 500),
                 25: (420, 640), 26: (380, 640), 27: (420, 780), 28: (380, 780), 29: (410, 800), 30: (370, 800), 31: (460, 805), 32: (420, 805)}.items():
        xy[:, j] = p
    xy[:, 15, 0] += 0.5 * TRUNK * np.sin(2 * np.pi * wrist_hz * T)
    return xy


def looks(xy, off=(0, 0)):
    seen = np.full((*xy.shape[:2], 1), 0.95)
    return np.concatenate([xy + off, seen], axis=2)


def main(xy, off=0.03):
    """RF-DETR, which expects to be off by this part of the trunk. It has no heels and toes."""
    out = np.concatenate([xy[AT], np.full((len(AT), 33, 1), 0.99), np.full((len(AT), 33, 1), off * TRUNK)], axis=2)
    out[:, [1, 3, 4, 6, 9, 10, *range(17, 23), *pl.FEET], 2] = 0
    return out


def test_the_joints_are_where_the_main_tracker_has_them_and_a_fast_swing_keeps_its_size():
    xy = bodies()
    a, b = looks(xy, (12, 0)), looks(xy, (8, 0))                               # MediaPipe is 8 to 12 pixels off everywhere
    out, alone, how = pl.settle(T, a, b, AT, main(xy))
    k = slice(0, AT[-1] + 1)
    assert np.abs(out[k][:, BODY, :2] - xy[k][:, BODY]).max() < 1e-6 and (out[k][:, BODY, 2] >= 0.5).all()
    assert how == {'agree_pct': 100, 'alone_pct': 0, 'off_pct': 0}
    assert np.allclose(alone[0][k][:, pl.MAIN], xy[k][:, pl.MAIN] + [10, 0])   # MediaPipe alone keeps its own error, so the two can be compared
    assert np.abs(alone[1][k][:, pl.MAIN] - xy[k][:, pl.MAIN]).max() < 0.02 * TRUNK     # RF-DETR alone: a curve through its pictures


def test_who_counts_when_the_two_trackers_disagree():
    xy = bodies()
    wrong = xy.copy()
    wrong[:, [13, 25]] += [0.5 * TRUNK, 0]                                     # MediaPipe has the left elbow and the left knee somewhere else
    m = main(xy)
    m[:, 25, 3] = 0.15 * TRUNK                                                 # of the knee the main tracker is only fairly sure, of the elbow very sure
    m[:, 26, 3] = 0.15 * TRUNK                                                 # the other knee: fairly sure, and MediaPipe has it there too
    m[:, 16, 3] = 0.30 * TRUNK                                                 # not sure: does not count, although both agree
    m[:, 14, 2] = 0.2                                                          # cannot be placed
    out, alone, how = pl.settle(T, looks(wrong), looks(wrong), AT, m)
    counts = (out[: AT[-1] + 1, :, 2] >= 0.5).all(axis=0)
    never = (out[:, :, 2] < 0.5).all(axis=0)
    assert counts[13] and counts[26] and never[25] and never[16] and never[14]
    k = slice(0, AT[-1] + 1)
    assert np.abs(out[k, 13, :2] - xy[k, 13]).max() < 1e-6
    assert np.allclose(alone[0][k][:, 13], wrong[k][:, 13])                     # MediaPipe asked alone says what it says, so the conflict shows in the values
    unsure = looks(wrong)
    unsure[:, 13, 0] += 0.5 * TRUNK                                             # its two looks do not agree with each other either: it says nothing
    assert np.isnan(pl.settle(T, looks(wrong), unsure, AT, m)[1][0][:, 13]).all()
    assert how['alone_pct'] > 0 and how['agree_pct'] < 100


def test_between_two_pictures_a_look_that_leaves_the_way_is_not_used():
    xy = bodies()
    a, b = looks(xy), looks(xy)
    between = np.setdiff1d(np.arange(AT[-1] + 1), AT)
    b[between, 25, :2] += [TRUNK, 0]                                           # one look has the left knee elsewhere, but only where the main tracker does not read
    out, *_ = pl.settle(T, a, b, AT, main(xy))
    assert np.abs(out[between, 25, :2] - xy[between, 25]).max() < 1e-6
    a[between, :, :2] += [TRUNK, 0]
    b[between, :, :2] += [TRUNK, 0]                                            # and both are on another body
    out, *_ = pl.settle(T, a, b, AT, main(xy))
    assert np.abs(out[between][:, pl.MAIN, :2] - xy[between][:, pl.MAIN]).max() < 0.02 * TRUNK


def test_a_foot_hangs_only_on_an_ankle_that_is_right():
    xy = bodies()
    a, b = looks(xy, (6, 0)), looks(xy, (6, 0))
    b[:, 27, :2] += [0.5 * TRUNK, 0]                                           # one look has the left ankle wrong, but both have heel and toe
    out, alone, _ = pl.settle(T, a, b, AT, main(xy))
    k = slice(0, AT[-1] + 1)
    assert (out[k][:, [29, 31], 2] >= 0.5).all() and np.abs(out[k][:, [29, 31], :2] - xy[k][:, [29, 31]]).max() < 1e-6
    assert np.abs(alone[1][k][:, 29] - xy[k][:, 29]).max() < 0.02 * TRUNK


def test_a_value_on_which_the_two_trackers_differ_is_not_given():
    from backend.atlas import body_motion as bm
    from test_body_motion import runner
    track = runner(seconds=14)
    names, n = list(gait.LANDMARKS.items()), len(track['t'])
    a = np.zeros((n, 33, 3))
    for k, j in names:
        a[:, j] = np.column_stack([track['xy'][k], np.full(n, 0.95)])
    a[:, :, 2] = np.where(np.isfinite(a[:, :, 0]) & (a[:, :, 0] != 0), 0.95, 0)
    at = np.arange(0, n, 2)
    truth = np.concatenate([a[at, :, :2], a[at, :, 2:], np.full((len(at), 33, 1), 1.0)], axis=2)
    off = a.copy()
    for j in (25, 26):                                                         # MediaPipe draws the knees too far forward when they are in front
        off[:, j, 0] += 0.9 * (off[:, j, 0] - (off[:, 23, 0] + off[:, 24, 0]) / 2)

    def read(looks_of):
        out, alone, how = pl.settle(track['t'], looks_of, looks_of, at, truth)
        points = lambda x: {k: x[:, j, :2] for k, j in names}  # noqa: E731
        return bm.measure({**track, 'xy': points(out), 'vis': {k: out[:, j, 2] for k, j in names}, 'looks': [points(x) for x in alone]}, 'running', 'sprint')
    same, apart = read(a), read(off)
    key = bm.metric_id('running', 'thigh_range_deg')
    assert same['values'][key] == pytest.approx(60, abs=2) and same['sure']['thigh_range_deg']['level'] == 'agree'
    assert apart['values'][key] is None and apart['sure']['thigh_range_deg']['level'] == 'no'


def test_heels_and_toes_need_both_looks_of_mediapipe_and_the_ankle():
    xy = bodies()
    a, b = looks(xy), looks(xy)
    b[:, 31, :2] += [0.4 * TRUNK, 0]                                           # the two looks have the left toe in different places
    a[:, 28, :2] += [0.5 * TRUNK, 0]
    b[:, 28, :2] += [0.5 * TRUNK, 0]                                           # and MediaPipe has the whole right ankle wrong
    out, *_ = pl.settle(T, a, b, AT, main(xy))
    assert (out[: AT[-1] + 1, 29, 2] >= 0.5).all() and (out[:, [31, 30, 32], 2] < 0.5).all() and (out[: AT[-1] + 1, 28, 2] >= 0.5).all()


def test_gaps_jumps_and_nobody_are_not_filled_in():
    xy, m = bodies(), main(bodies())
    m[20:30] = np.nan                                                          # nobody found from second 1.33 to 1.93
    m[50, :, :2] += [3 * TRUNK, 0]                                             # and once somebody else
    out, _, how = pl.settle(T, looks(xy), looks(xy), AT, m)
    seen = (out[:, 11, 2] >= 0.5)
    assert not seen[AT[19] + 1:AT[30]].any() and seen[AT[30]:AT[-1]].all() and how['off_pct'] == 12
    assert np.abs(out[AT[49]:AT[51] + 1, 11, :2] - xy[AT[49]:AT[51] + 1, 11]).max() < 1e-6      # one picture on somebody else is bridged, not used
    assert not seen[AT[-1] + 1:].any()                                         # after its last picture nothing is guessed
    none = np.full_like(m, np.nan)
    out, alone, how = pl.settle(T, looks(xy), looks(xy), AT, none)
    assert (out[..., 2] == 0).all() and np.isnan(alone).all() and how['off_pct'] == 100
    assert pl.settle(T, looks(xy), looks(xy), AT[:0], m[:0])[2]['off_pct'] == 100


def test_a_long_pause_between_two_pictures_is_not_bridged():
    xy = bodies()
    at = np.r_[AT[:30], AT[45:]]
    out, *_ = pl.settle(T, looks(xy), looks(xy), at, main(xy)[np.r_[0:30, 45:len(AT)]])
    assert not (out[AT[29] + 1:AT[45], 11, 2] >= 0.5).any() and (out[AT[45]:AT[-1], 11, 2] >= 0.5).all()


def test_the_athlete_is_picked_among_several():
    me, other = main(bodies())[0], main(bodies() + [600, 0])[0]
    other[:, :2] = (other[:, :2] - other[:, :2].mean(axis=0)) * 1.4 + other[:, :2].mean(axis=0)          # nearer to the phone
    who = {'people': 2, 'unclear': False, 'bodies': [me[:, :3], me[:, :3]], 'at': [0, 4]}
    pick = lambda *a, **k: 'me' if pl.pick(*a, **k) is me else 'other'  # noqa: E731
    assert pick([other, me], 0.5, who, [0, .25, .5, .75, 1.0]) == 'me'
    assert pick([other, me], 0.5, who | {'unclear': True}, []) == 'other' and pick([other, me], 0.5, who | {'unclear': True}, [], last=me) == 'me'
    assert pl.pick([], 0.5, who, []) is None


# ------------------------------------------------------------------ the numbers of the model
def test_decoding_against_numbers_worked_out_by_hand():
    boxes, labels = np.array([[.5, .5, .5, .8], [.2, .5, .1, .2], [.5, .5, 1, 1]]), np.array([[9., 0.], [9., 2.], [0., -3.]])
    points = np.zeros((3, 34, 8))
    points[:, :17, :2] = 0.99                                                   # the slots of the other class must not be read
    points[:, 17:, :2] = [0.25, 0.5]
    points[:, 17:, 4], points[:, 17:, 5], points[:, 17:, 6] = np.log(20), 5.0, np.log(10)
    out = rf.decode(boxes, labels, points, 200, 400)
    assert len(out) == 2                                                        # the third is no person: 1 / (1 + e^3) = 0.05
    # variance in x = area (1 + (5/10)^2) / 20^2 * 200^2, in y = area / 10^2 * 400^2; the surer person has area 0.02, the other 0.4
    for body, area in zip(out, (0.02, 0.4)):
        assert np.allclose(body[11], [50, 200, 0.5, np.sqrt(area * (1.25 / 400 * 40000 + 1600))])
    assert (out[0][[17, 18, 29, 30, 31, 32], 2] == 0).all() and np.allclose(out[0][29, :2], out[0][27, :2])


def test_the_expected_error_is_that_of_the_gaussian_the_model_was_trained_with():
    """The training loss is 0.5 |U d|^2 / area - log det U with U = [[a, c], [0, d]]: draw errors from it and compare their spread."""
    a, c, d, area = 30.0, -12.0, 18.0, 0.3
    errors = np.sqrt(area) * np.linalg.solve(np.array([[a, c], [0, d]]), np.random.default_rng(1).normal(size=(2, 200_000))) * [[640], [360]]
    points = np.zeros((1, 34, 8))
    points[0, 17:, 4:7] = [np.log(a), c, np.log(d)]
    body = rf.decode(np.array([[.5, .5, .5, .6]]), np.array([[0., 5.]]), points, 640, 360)[0]
    assert body[11, 3] == pytest.approx(np.sqrt((errors ** 2).sum(axis=0).mean()), rel=0.01)


# ------------------------------------------------------------------ the file of the model
def test_only_the_checked_model_file_is_opened(tmp_path, monkeypatch):
    monkeypatch.setattr(rf, '__file__', str(tmp_path / 'app' / 'backend' / 'atlas' / 'x.py'))
    assert rf.tracker(tmp_path) is None
    (tmp_path / rf.FILE).write_bytes(b'something else')
    assert rf.model_file(tmp_path) is None and rf.tracker(tmp_path) is None
    monkeypatch.setattr(rf, 'SHA256', hashlib.sha256(b'something else').hexdigest())
    assert rf.model_file(tmp_path) == tmp_path / rf.FILE


def test_a_tracker_that_does_not_start_is_not_used_and_one_that_stops_says_so(tmp_path, monkeypatch):
    ort = pytest.importorskip('onnxruntime')
    monkeypatch.setattr(rf, 'SHA256', hashlib.sha256(b'no model').hexdigest())
    monkeypatch.setattr(gait, 'MODEL_DIR', tmp_path)
    monkeypatch.delenv('ATLAS_POSE_MODEL_DIR', raising=False)
    (tmp_path / rf.FILE).write_bytes(b'no model')
    assert rf.tracker(tmp_path) is None and gait.main_tracker() == ''           # the right file by its number, but ONNX Runtime cannot read it

    class Stops:
        def run(self, *a):
            raise RuntimeError('no memory')
    monkeypatch.setattr(rf, '_ready', {})
    monkeypatch.setattr(ort, 'InferenceSession', lambda *a, **k: Stops())
    read = rf.tracker(tmp_path)
    assert gait.main_tracker() == rf.SHA256[:12] and os.environ['ORT_DISABLE_TELEMETRY'] == '1'
    with pytest.raises(AdapterInputError, match='RF-DETR'):
        read(np.zeros((40, 40, 3), np.uint8))


def test_a_clip_is_read_again_when_the_main_tracker_arrives(tmp_path, monkeypatch):
    from backend.atlas import body_motion as bm
    clip, reads = tmp_path / 'SYNTHETIC.mp4', []
    clip.write_bytes(b'SYNTHETIC')
    xy = {k: np.zeros((3, 2)) for k in gait.LANDMARKS}
    monkeypatch.setattr(gait, 'video_landmarks', lambda *a, **k: reads.append(k['model']) or {'fps': 30.0, 't': np.arange(3) / 30, 'xy': xy, 'vis': {k: np.ones(3) for k in xy}, 'form': 'SYNTHETIC', 'video': {}})
    params = gait.ADAPTER.clean_params({})
    monkeypatch.setattr(gait, 'main_tracker', lambda: '')
    before = bm.reading()
    gait.ADAPTER._video_track(clip, params)
    gait.ADAPTER._video_track(clip, params)
    assert reads == [gait.BEST] and before.startswith(bm.VERSION) and 'rfdetr' not in before
    monkeypatch.setattr(gait, 'main_tracker', lambda: 'abc')
    gait.ADAPTER._video_track(clip, params)
    gait.ADAPTER._video_track(clip, params | {'pose_model': 'full'})
    assert reads == [gait.BEST, gait.BEST, 'full'] and bm.reading() != before


def test_the_report_says_which_trackers_read_the_clip():
    q = {'bright': 80, 'levels': 30.0, 'brightened': True, 'too_dark': False, 'grain_pct': 1.0, 'blur': 0.2, 'people': 1, 'unclear': False, 'part': None, 'off_pct': 20, 'agree_pct': 80}
    old, new = ' '.join(pl.notes({'picture': q, 'main_missing': True})), ' '.join(pl.notes({'picture': q | {'alone_pct': 12}}))
    assert 'RF-DETR) is not installed' in old and 'two separate looks agreed' in old
    assert 'not installed' not in new and 'main tracker was very sure' in new and 'suddenly larger or smaller' in new
    assert gait.ADAPTER.default_params['pose_model'] == gait.BEST == gait.ADAPTER.clean_params({})['pose_model']


def test_the_athlete_is_not_mixed_up_with_somebody_small_behind():
    """Found on a public clip of a squat: a person far behind stood where the athlete's hips go, and a fifth of the frames was thrown away."""
    me, small = main(bodies())[0], main(bodies())[0]
    small[:, :2] = (small[:, :2] - small[23:25, :2].mean(axis=0)) * 0.2 + [400, 600]
    down = me.copy()
    down[:, 1] += 250
    seen = [[me[:, :3], small[:, :3]]] * 11 + [[small[:, :3]]] * 7 + [[me[:, :3], small[:, :3]]] * 2
    who, at = pl.athlete(seen), [i / 4 for i in range(20)]
    assert not who['unclear'] and all(pl._trunk(b)[1] < 100 for _, b in who['others'])
    path = np.stack([looks(bodies())[0]] * 70)
    path[50:57, :, 1] += 250                                                    # the athlete goes down past the place of the other one
    assert pl.follow(np.arange(70) / 15, [path], who, at) == 0
    assert pl.pick([small], 1.0, who, at) is None and pl.pick([small, down], 1.0, who, at) is down


def test_one_person_who_is_given_several_times_counts_once():
    boxes, labels = np.array([[.5, .5, .2, .6]] * 3 + [[.8, .5, .2, .6]]), np.array([[0., 2.0], [0., 3.0], [0., -1.4], [0., 1.0]])
    points = np.zeros((4, 34, 8))
    shape = np.column_stack([np.linspace(-.1, .1, 17), np.linspace(-.3, .3, 17)])
    points[:, 17:, :2] = boxes[:, None, :2] + shape
    points[0, 17:, 0] += 0.01
    out = rf.decode(boxes, labels, points, 1000, 1000)
    assert len(out) == 2 and np.allclose(sorted(b[11, 0] for b in out), sorted(1000 * (x + shape[5, 0]) for x in (.5, .8)))      # the surer of the two answers stays
    assert len(rf.decode(boxes[2:3], labels[2:3], points[2:3], 1000, 1000)) == 0 and len(rf.decode(boxes[2:3], labels[2:3], points[2:3], 1000, 1000, rf.HIDDEN)) == 1


@pytest.mark.skipif(not (MODELS / 'pose_landmarker_heavy_heavy.task').is_file(), reason='MediaPipe heavy not available offline')
def test_a_clip_the_main_tracker_sees_nobody_in_is_read_by_mediapipe_and_says_so(tmp_path, monkeypatch):
    pytest.importorskip('cv2')
    monkeypatch.setattr(gait, 'MODEL_DIR', MODELS)
    monkeypatch.setattr(rf, 'tracker', lambda folder: lambda img, least=0.3: [])
    sv.write(tmp_path / 'SYNTHETIC squat.mp4', 'back_squat', reps=1, fps=15.0)
    track = gait.video_landmarks(tmp_path / 'SYNTHETIC squat.mp4', model=gait.BEST, max_seconds=4, looks=2)
    assert track['video']['main_lost'] and 'main' not in track['video'] and 'MediaPipe alone' in ' '.join(pl.notes(track['video']))
    assert (track['vis']['right_hip'] >= 0.5).mean() > 0.9


@pytest.mark.skipif(not (MODELS / 'pose_landmarker_heavy_heavy.task').is_file(), reason='MediaPipe heavy not available offline')
def test_the_points_of_the_main_tracker_land_in_the_same_picture_as_those_of_mediapipe(tmp_path, monkeypatch):
    """Whatever the picture is cut and scaled to: with the drawn joints as the answer of the main tracker, they come back out."""
    pytest.importorskip('cv2')
    monkeypatch.setattr(gait, 'MODEL_DIR', MODELS)
    path = tmp_path / 'SYNTHETIC squat.mp4'
    true = sv.write(path, 'back_squat', reps=1, fps=15.0)
    first = {k: np.asarray(v)[0] for k, v in true['xy'].items() if k in gait.LANDMARKS}      # the clip starts standing still

    def drawn(img, least=0.3):
        body = np.zeros((33, 4))
        for k, j in gait.LANDMARKS.items():
            body[j] = [*first.get(k, (0, 0)), 0.99, 5.0]
        cut = sizes.setdefault(img.shape, len(sizes)) > 0                       # the search sees the whole picture first, the reading then only a part of it
        body[:, :2] = (body[:, :2] - (box[:2] if cut else 0)) * img.shape[1] / ((box[2] - box[0]) if cut else sv.W)
        return [body]
    box, sizes = (100, 60, 100 + sv.W // 2, sv.H - 20), {}
    monkeypatch.setattr(pl, 'part_of', lambda *a: box)
    monkeypatch.setattr(rf, 'tracker', lambda folder: drawn)
    track = gait.video_landmarks(path, model=gait.BEST, max_seconds=1.0, looks=2)
    k = track['video']['resized_width'] / sv.W
    assert track['form'].startswith('video (RF-DETR') and track['video']['main_sha256'] == rf.SHA256
    for name in ('right_shoulder', 'right_hip', 'right_knee'):
        assert np.abs(np.median(track['xy'][name], axis=0) - first[name] * k).max() < 1.0 and (track['vis'][name] >= 0.5).mean() > 0.9


def test_the_main_tracker_alone_gives_times_in_pixels_of_the_whole_picture(tmp_path, monkeypatch):
    """What the search for the start of an exercise reads (gait.main_track): rough points count, for a time and not for an angle."""
    pytest.importorskip('cv2')
    path = tmp_path / 'SYNTHETIC squat.mp4'
    true = sv.write(path, 'back_squat', reps=1, fps=15.0)
    first = {k: np.asarray(v)[0] for k, v in true['xy'].items() if k in gait.LANDMARKS}
    trunk = float(np.linalg.norm(first['right_shoulder'] - first['right_hip']))
    off = {'right_wrist': 0.5, 'right_knee': 0.3}                               # of the trunk

    def drawn(img, least=0.3):
        body = np.zeros((33, 4))
        for k, j in gait.LANDMARKS.items():
            body[j] = [*first.get(k, (0, 0)), 0.99, off.get(k, 0.02) * trunk]
        body[:, [0, 1, 3]] *= img.shape[1] / sv.W
        return [body]
    monkeypatch.setattr(rf, 'tracker', lambda folder: drawn)
    track = gait.main_track(path, max_seconds=2.0, sample_fps=5.0)
    assert 9 <= len(track['t']) <= 11 and track['video']['duration_s'] > 2
    assert np.allclose(track['xy']['right_hip'], first['right_hip'], atol=0.5)
    assert (track['vis']['right_hip'] > 0.9).all() and (track['vis']['right_knee'] > 0.9).all() and (track['vis']['right_wrist'] == 0).all()
    monkeypatch.setattr(rf, 'tracker', lambda folder: lambda img, least=0.3: [])
    assert gait.main_track(path, max_seconds=2.0, sample_fps=5.0) is None       # nobody seen
    monkeypatch.setattr(rf, 'tracker', lambda folder: None)
    assert gait.main_track(path, max_seconds=2.0, sample_fps=5.0) is None       # not installed


def _somebody(x, y, size=200.0, sure=0.9):
    """A SYNTHETIC body of the main tracker with its hips at x, y and a trunk of this size."""
    b = np.zeros((33, 4)) + [x, y, sure, 0.02 * size]
    b[[11, 12], 1] -= size
    b[[25, 26], 1] += 0.7 * size
    b[[27, 28], 1] += 1.4 * size
    return b


def test_an_unsure_clip_keeps_the_athlete_and_not_the_coat_on_the_wall():
    """A squat of 100 pixels in front of a coat that never moves and that is the surest answer in every other picture."""
    t = np.arange(0, 20, 1 / 15)
    y = 600 + 50 * (1 - np.cos(2 * np.pi * t / 4))
    people = []
    for i, v in enumerate(y):
        athlete, coat = _somebody(500, v), _somebody(505, 480, sure=0.95)
        people.append([] if i % 10 == 0 else [athlete] if i % 7 == 0 else [coat, athlete] if i % 2 else [athlete, coat])
    got = pl.path(people, 15)
    assert [g is None for g in got] == [i % 10 == 0 for i in range(len(t))]            # nothing is filled in
    assert max(abs(g[23, 1] - v) for g, v in zip(got, y) if g is not None) == 0
    alone = [[_somebody(500, 600)] if i != 30 else [_somebody(900, 200)] for i in range(60)]
    assert [i for i, g in enumerate(pl.path(alone, 15)) if g is None] == [30]              # one picture somewhere else is left out, not followed
    assert pl.path([], 15) == [] and pl.path([[], []], 15) == [None, None]


def test_the_main_tracker_looks_again_where_it_did_see_the_athlete():
    seen = [[_somebody(540, 1200 + 30 * (i % 4))] if i % 3 == 0 else [] for i in range(60)]
    x0, y0, x1, y1 = pl.nearer(seen, 1080, 1920)
    assert x0 < 540 - 150 and x1 > 540 + 150 and y0 < 1000 - 100 and y1 > 1290 + 280 + 100   # everybody it saw, with room
    assert (x1 - x0) >= 0.74 * (y1 - y0) and (x1 - x0) * (y1 - y0) < 0.7 * 1080 * 1920
    assert pl.nearer([[_somebody(540, 1200)] for _ in range(60)], 1080, 1920) is None   # seen all the time: nothing to improve
    assert pl.nearer(seen[:12], 1080, 1920) is None                                     # too little to know where
    assert pl.roomy((400, 100, 600, 900), 1080, 1920) == (200, 100, 800, 900) and pl.roomy((0, 100, 200, 900), 1080, 1920) == (0, 100, 600, 900) and pl.roomy(None, 1080, 1920) is None


@pytest.mark.parametrize('fps, every', [(15, 4.0), (7.5, 4.0), (7.5, 1.0)])
def test_the_way_of_the_athlete_goes_on_after_a_gap_past_a_spotter_and_in_fast_repetitions(fps, every):
    """Nobody is seen for 2.5 s. A spotter stands still beside the athlete all the time, and so moves less."""
    t = np.arange(0, 40, 1 / fps)
    y = 600 + 100 * (1 - np.cos(2 * np.pi * t / every))
    gone = (t > 17) & (t < 19.5)
    people = [[] if g else [_somebody(900, 600, size=190), _somebody(450, v)] for v, g in zip(y, gone)]
    step = round(fps / 4)
    who = pl.athlete([[b[:, :3] for b in x] for x in people[::step]])
    assert who['people'] == 2
    who |= {'unclear': False, 'bodies': [x[1][:, :3] for x in people[::step] if x]}          # the scout knows who lifts
    got = pl.path(people, fps, who)
    assert all((g is None) == bool(n) for g, n in zip(got, gone)) and max(abs(g[23, 1] - v) + abs(g[23, 0] - 450) for g, v in zip(got, y) if g is not None) == 0


def test_the_duty_factor_is_given_only_together_with_the_contact_time(monkeypatch):
    """The duty factor is the contact time as a part of the stride: when the two looks disagree on one of them, neither is given."""
    from backend.atlas import body_motion
    contact, duty, cadence = 'gait.contact_time_ms.pose2d', 'gait.duty_factor_pct.pose2d', 'gait.cadence_spm.pose2d'
    for one in (contact, duty):
        monkeypatch.setattr(gait, 'analyze_track', lambda track: {'values': {contact: 220.0, duty: 31.0, cadence: 170.0}, 'notes': [], 'detail': {'curves': {}, 'legs': {}}})
        monkeypatch.setattr(body_motion, 'possible', lambda track, *_: track)
        monkeypatch.setattr(body_motion, 'askew', lambda track: False)
        monkeypatch.setattr(body_motion, 'disagree', lambda *a, one=one: {one})
        res = gait.read_run({'t': np.arange(3), 'fps': 60.0, 'xy': {}, 'vis': {}})
        assert (res['values'][contact], res['values'][duty], res['values'][cadence]) == (None, None, 170.0)
