"""Arms, trunk and legs in one exercise video (owner 2026-12-27: "read the arm patterns of the lifting videos and the run videos - focus on
the lower body patterns, movement of the body and arm movement of all exercises"). Shared by P03 training and P11 competition.

Why a second reading next to gait.py and sport_form.py: those need one side of the body, legs included, without a break of 3 s. A phone clip
often cuts off the feet, and then nothing was measured at all. Here every body part is read by itself, only from frames in which its own points
were seen, so arms and trunk are measured when the ankles are not. A part that was not followed gets no value and says so.

Input: the pose track of gait.py (MediaPipe Pose, 2D, one camera, not calibrated). Points below visibility 0.5 are left out, holes up to 0.15 s
are bridged, every unbroken stretch is low-pass filtered (8 Hz, or 0.4 x fps, zero lag). Angles are as they look in the picture:
- elbow = 180 - (shoulder, elbow, wrist): 0 is a straight arm. knee = 180 - (hip, knee, ankle).
- upper arm = between the upper arm and the line from the same shoulder to the same hip: 0 is hanging along the trunk, 180 is overhead. In
  running, and for how far it moves in a lift, it has a sign: + is the elbow in front of the trunk, - behind it, so passing the trunk is counted through.
- trunk = the line from hip to shoulder against the vertical. thigh = the line from hip to knee against the vertical.
- ankle = between shin and foot (heel to toe). Only its range is reported.
Lengths are in % of the trunk (hip to shoulder) as it looks in the picture, because there is no scale.

Running and cycling: one cycle is from one forward (top) turning point of the upper arm or thigh to the next. Values are the median over the
cycles in which the part was seen from start to end; at least 5 cycles.
Lifting: a repetition is one of at least 3 regular movements of alike size (hips, shoulders, or hands or elbows against the shoulders: the rule of
connectors/start_align.py; when that finds nothing, a quarter of the trunk length is enough for hips and shoulders, because in a row they move less). The first way is timed from 10 % to 90 % of its height, the second from 90 % back to 10 %, and what lies between is the pause
at the turning point; the joint movement is that of the whole repetition. A lift from the floor is counted at the top, because the bend to the bar looks like
a repetition. Values are the median over the repetitions.
Swimming: only the turn of the arm above the water (sport_form.py), here how even it is.

How sure (clips that were read with two looks, pose_looks.py): every value is also worked out from each look alone. Close together is "agree", apart is "roughly", and
far apart means the value is not given (SURE). It says how repeatable the reading is, not how right. Movements that differ more than IRREGULAR from one to the next are not read as strides or repetitions of one
exercise, and frames in which the trunk leans further than the exercise allows (exercise_form.py) are left out.

None of these values was compared with a motion-capture system, so they are shown and compared, never flagged. The limits in this file
(5 cycles, 3 repetitions, sizes) were chosen before any real video was seen.
"""
from __future__ import annotations

import re

import numpy as np

from . import exercise_form, pose_looks, render
from .adapter_base import KIND_BY_METRIC
from .baseline import MetricConfig
from .render import esc

VERSION = 'atlas-body-motion/7'  # a clip that went in by itself is measured again when this changes (connectors/autofile.py)
MIN_SEEN_S, MIN_CYCLES, MIN_REPS = 3.0, 5, 3
STRIDE_S = (0.45, 1.0)          # 120 to 267 steps per minute
PEDAL_S = (0.4, 1.5)            # 40 to 150 turns per minute
BOUNCE = 0.01                   # of the trunk length: hips or shoulders that go up and down less than this (half the way) do not tell the step
PACE_OFF = 0.08                 # arms or legs must keep the pace of the bounce this closely, or it is not a bounce of the body
STRIDE_OFF = 0.2                # a stride may be this much shorter or longer than the bounce of the body says
SWING, THIGH = 8.0, 12.0        # degrees between two turning points that count as a movement
MOVES = 20.0                    # degrees both arms must move before left and right are compared
POINTS = {'elbow': ('shoulder', 'elbow', 'wrist'), 'hand': ('shoulder', 'wrist'), 'elbow_high': ('shoulder', 'elbow'), 'trunk': ('shoulder', 'hip'), 'lean': ('shoulder', 'hip'),
          'thigh': ('hip', 'knee'), 'knee': ('hip', 'knee', 'ankle')}
FROM_FLOOR = re.compile(r'(?<!romanian_)(?<!stiff_leg_)(?<!stiff_legged_)deadlift|clean|snatch')
FAR = 'arm_lr_diff_pct'                 # never given from one phone: from the side the body hides the far arm. Against motion capture (Zenodo 18377667, CC BY 4.0: runners on a treadmill, body
                                        # points that the study's own tracker read from a phone at their side) the difference was wrong by 20 to 55 points in 5 of the 6 runners in whom it was read
FAST = {'arm_elbow_deg', 'arm_elbow_range_deg', 'arm_swing_deg', 'arm_back_deg', 'arm_swing_cv_pct', 'arm_change_pct', 'arm_lr_diff_pct', 'thigh_front_deg', 'thigh_back_deg',
        'thigh_range_deg', 'knee_range_deg', 'knee_swing_deg', 'ankle_range_deg'}     # running values that come out too small in poor footage
OBLIQUE = 0.4                   # shoulders this far apart (of the trunk length): more than about 30 degrees off a true side view
ASKEW = 0.5                     # about 40 degrees off (shoulders are 0.77 of the trunk wide): angles and lengths in the picture are wrong by a fifth and more, so only counts and times are given
FROM_ANYWHERE = {'reps', 'rep_down_s', 'rep_up_s', 'rep_turn_s', 'rep_size_cv_pct', 'arm_rate_cpm', 'step_rate_spm', 'cadence_rpm', 'arm_cycle_cv_pct'}
COUNTED, COUNT_HOLE_S = ('reps', 'rep_down_s', 'rep_up_s', 'rep_turn_s', 'rep_size_cv_pct'), 0.75      # what the main tracker may say alone, and how long it may lose the athlete, such as at the bottom of a squat
READ_AT_MOST = (20.0, 45.0)      # seconds: where the reading of a clip stops by itself (autofile.READ_S, SET_S)
BODY_SIZE = 0.25                # of the trunk length: when no larger movement was found, hips or shoulders that move this far, at least 3 times alike, are a repetition
SIDES = ('left', 'right')
IRREGULAR = 30.0                # % difference (CV) in size from one movement to the next: more is not one exercise repeated, or the tracking jumps
JOINT_APART = 10.0              # degrees or %: the middle half of the repetitions may be this far apart, or IRREGULAR of the value, when the bar gives the count
REP_LEAST_S = 0.8               # from rest to rest: no loaded repetition is faster
SURE = {'deg': (5.0, 15.0, 0.0, 0.0), 's': (0.1, 0.3, 0.0, 0.0), 'count': (0.0, 1.0, 0.0, 0.20), '': (3.0, 8.0, 0.10, 0.35)}     # unit: good up to, given up to; the same as a part of the value
PER_REP = {'elbow': 'arm_elbow_range_deg', 'upper': 'arm_upper_range_deg', 'trunk': 'trunk_range_deg', 'hip': 'hip_range_deg', 'knee': 'knee_range_deg'}
CURVE = (('Elbow', 'arm_elbow_range_deg'), ('Elbow', 'arm_elbow_max_deg'), ('Elbow', 'arm_elbow_deg'), ('Upper', 'arm_upper_range_deg'), ('Upper', 'arm_swing_deg'), ('Knee', 'knee_range_deg'),
         ('Knee', 'knee_bottom_deg'), ('Hip', 'hip_range_deg'), ('Hip', 'hip_bottom_deg'), ('Thigh', 'thigh_range_deg'), ('Trunk', 'trunk_range_deg'), ('Trunk', 'trunk_most_deg'))
NAME = {'running': 'run', 'cycling': 'cyc', 'weightlifting': 'lift', 'swimming': 'swim'}
ARMS, TRUNK, LEGS = 'Arms', 'Trunk and whole body', 'Lower body'

_ANKLE = ('ankle_range_deg', LEGS, 'Ankle movement', 'deg')
KEYS = {   # sport -> (key, group, label, unit)
    'running': [
        ('arm_elbow_deg', ARMS, 'Elbow bend while running', 'deg'),
        ('arm_elbow_range_deg', ARMS, 'Elbow opening and closing per stride', 'deg'),
        ('arm_swing_deg', ARMS, 'Upper arm swing per stride, front to back', 'deg'),
        ('arm_back_deg', ARMS, 'Upper arm furthest behind the trunk', 'deg'),
        ('arm_rate_cpm', ARMS, 'Arm swings, back and forth', 'per min'),
        ('arm_swing_cv_pct', ARMS, 'Arm swing, difference from stride to stride (CV)', '%'),
        (FAR, ARMS, 'Arm swing, left minus right', '%'),
        ('arm_change_pct', ARMS, 'Arm swing, last third of the strides against the first', '%'),
        ('trunk_forward_deg', TRUNK, 'Trunk lean forward while running', 'deg'),
        ('shoulder_bounce_pct', TRUNK, 'Shoulder up and down per stride', '% trunk length'),
        ('hip_bounce_pct', TRUNK, 'Hip up and down per stride', '% trunk length'),
        ('thigh_front_deg', LEGS, 'Thigh furthest in front per stride (knee lift)', 'deg'),
        ('thigh_back_deg', LEGS, 'Thigh furthest behind per stride', 'deg'),
        ('step_rate_spm', LEGS, 'Steps per minute, from the thigh', 'steps/min'),
        ('thigh_range_deg', LEGS, 'Thigh swing per stride', 'deg'),
        ('knee_range_deg', LEGS, 'Knee movement per stride', 'deg'),
        ('knee_swing_deg', LEGS, 'Deepest knee bend per stride (leg in the air)', 'deg'), _ANKLE],
    'cycling': [
        ('arm_elbow_deg', ARMS, 'Elbow bend on the bike', 'deg'),
        ('arm_reach_deg', ARMS, 'Upper arm away from the trunk', 'deg'),
        ('trunk_lean_deg', TRUNK, 'Trunk lean on the bike', 'deg'),
        ('trunk_sway_deg', TRUNK, 'Trunk rocking per pedal turn', 'deg'),
        ('shoulder_bounce_pct', TRUNK, 'Shoulder up and down per pedal turn', '% trunk length'),
        ('hip_bounce_pct', TRUNK, 'Hip up and down per pedal turn', '% trunk length'),
        ('cadence_rpm', LEGS, 'Pedalling rate', 'turns/min'),
        ('thigh_range_deg', LEGS, 'Thigh movement per pedal turn', 'deg'),
        ('knee_range_deg', LEGS, 'Knee movement per pedal turn', 'deg'), _ANKLE],
    'weightlifting': [
        ('arm_elbow_max_deg', ARMS, 'Deepest elbow bend per repetition', 'deg'),
        ('arm_elbow_range_deg', ARMS, 'Elbow movement per repetition', 'deg'),
        ('elbow_top_deg', ARMS, 'Elbow bend left at the straightest point', 'deg'),
        ('elbow_behind_deg', ARMS, 'Upper arm furthest behind the trunk', 'deg'),
        ('arm_upper_range_deg', ARMS, 'Upper arm movement per repetition', 'deg'),
        ('arm_hand_travel_pct', ARMS, 'Hand up and down per repetition', '% trunk length'),
        ('arm_hand_drift_pct', ARMS, 'Hand forward and back per repetition', '% trunk length'),
        ('hand_stack_pct', ARMS, 'Hand in front of or behind the shoulder at the highest point', '% trunk length'),
        (FAR, ARMS, 'Elbow movement, left minus right', '%'),
        ('reps', TRUNK, 'Repetitions seen', ''),
        ('rep_down_s', TRUNK, 'Way down, time per repetition', 's'),
        ('rep_up_s', TRUNK, 'Way up, time per repetition', 's'),
        ('rep_turn_s', TRUNK, 'At the turning point, time per repetition', 's'),
        ('rep_size_cv_pct', TRUNK, 'Size of the movement, difference between repetitions (CV)', '%'),
        ('trunk_range_deg', TRUNK, 'Trunk movement per repetition', 'deg'),
        ('trunk_most_deg', TRUNK, 'Largest trunk lean per repetition, from upright', 'deg'),
        ('trunk_back_deg', TRUNK, 'Furthest lean backwards per repetition', 'deg'),
        ('hips_first_deg', TRUNK, 'Extra trunk lean as the way up begins (hips rise before the chest)', 'deg'),
        ('shoulder_drift_pct', TRUNK, 'Shoulder forward and back per repetition', '% trunk length'),
        ('hip_travel_pct', TRUNK, 'Hip up and down per repetition', '% trunk length'),
        ('depth_pct', LEGS, 'Hip above the knee at the lowest point (0 = level, minus = below)', '% thigh length'),
        ('hip_bottom_deg', LEGS, 'Deepest hip bend per repetition', 'deg'),
        ('knee_bottom_deg', LEGS, 'Deepest knee bend per repetition', 'deg'),
        ('shin_most_deg', LEGS, 'Shin furthest forward per repetition', 'deg'),
        ('hip_range_deg', LEGS, 'Hip movement per repetition', 'deg'),
        ('knee_range_deg', LEGS, 'Knee movement per repetition', 'deg'), _ANKLE],
    'swimming': [('arm_cycle_cv_pct', ARMS, 'Arm cycle time, difference between cycles (CV)', '%')],
}


METHOD = {
    'running': 'each part is measured from the frames in which its points were seen, as the median over at least 5 strides or arm swings.',
    'cycling': 'each part is measured from the frames in which its points were seen; movements are the median over at least 5 pedal turns.',
    'weightlifting': 'each part is measured from the frames in which its points were seen, as the median over at least 3 repetitions. The way '
                     'up and down is timed between 10 % and 90 % of its height; the time beyond 90 % is the turning point.',
    'swimming': 'only how even the arm cycles are (standard deviation / mean of the cycle time, at least 5 cycles).'}


ARM_KEYS = {k for ks in KEYS.values() for k, group, *_ in ks if group == ARMS}


def metric_id(sport: str, key: str) -> str:
    return f'body.{NAME[sport]}_{key}.pose2d'


def metrics(sport: str) -> list[MetricConfig]:
    """Descriptive: shown with the change against the athlete's own baseline, never flagged."""
    return [MetricConfig(metric_id(sport, k), f'{label} (video)', unit, pct_meaningful=False, descriptive=True) for k, _, label, unit in KEYS[sport]]


KIND_BY_METRIC.update({m.metric_id: 'video-derived' for s in KEYS for m in metrics(s)})


# ------------------------------------------------------------------ points and angles
def _stretches(ok) -> list[tuple[int, int]]:
    e = np.flatnonzero(np.diff(np.r_[0, np.asarray(ok, int), 0]))
    return list(zip(e[::2], e[1::2]))


def _points(track: dict):
    """Every point on an even clock; what was not seen stays empty."""
    from scipy.signal import butter, filtfilt
    from . import gait                                                       # gait.py lists the metrics of this file, so it is imported here
    t, fps = np.asarray(track['t'], float), float(track['fps'])
    if len(t) < 2 or t[-1] - t[0] < MIN_SEEN_S:
        return None, {}
    u = t[0] + np.arange(int(round((t[-1] - t[0]) * fps)) + 1) / fps
    b, a = butter(2, min(8.0, 0.4 * fps) / (fps / 2))
    out = {}
    for k in gait.LANDMARKS:
        xy = np.asarray(track['xy'][k], float)
        ok = np.isfinite(xy).all(axis=1) & (np.asarray(track['vis'][k]) >= gait.VIS_OK)
        p = np.full((len(u), 2), np.nan)
        if ok.sum() >= 2:
            seen, i = t[ok], np.searchsorted(t[ok], u).clip(1, ok.sum() - 1)
            keep = (u >= seen[0]) & (u <= seen[-1]) & (seen[i] - seen[i - 1] <= track.get('hole_s', 0.15 + 1.5 / fps))
            for m, n in _stretches(keep):
                if n - m > 12:                                               # shorter than the filter needs: too little to read a movement from
                    p[m:n] = np.column_stack([filtfilt(b, a, np.interp(u[m:n], seen, xy[ok, c])) for c in (0, 1)])
        out[k] = p
    return u, out


def _between(a, b):
    """Angle between two lines, 0 to 180 degrees."""
    return np.degrees(np.arctan2(np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]), np.sum(a * b, axis=1)))


def _signals(p: dict, d: int, track: dict) -> dict:
    from . import gait
    s, seen = {}, lambda side, *names: float(np.mean([np.nan_to_num(track['vis'][f'{side}_{k}']) for k in names]))  # noqa: E731
    s['clear'] = {name: {side: seen(side, *names) for side in SIDES} for name, names in POINTS.items()}
    for side in SIDES:
        sh, el, wr, hip, knee, ank, heel, toe = (p[f'{side}_{k}'] for k in ('shoulder', 'elbow', 'wrist', 'hip', 'knee', 'ankle', 'heel', 'foot_index'))
        down = hip - sh
        s[f'elbow_{side}'] = _between(el - sh, wr - el)
        s[f'upper_{side}'] = _between(el - sh, down)
        s[f'swing_{side}'] = (gait._ang(el - sh, d) - gait._ang(down, d) + 180) % 360 - 180
        s[f'trunk_{side}'] = gait._ang(-(sh - hip), -d)                       # + is leaning the way the athlete faces
        s[f'lean_{side}'] = _between(sh - hip, np.tile([0.0, -1.0], (len(sh), 1)))
        s[f'thigh_{side}'] = gait._ang(knee - hip, d)
        s[f'hip_{side}'] = 180 - _between(sh - hip, knee - hip)
        s[f'knee_{side}'] = _between(knee - hip, ank - knee)
        s[f'ankle_{side}'] = _between(knee - ank, toe - heel)
        s[f'hand_{side}'] = wr[:, 1] - sh[:, 1]
        s[f'elbow_high_{side}'] = el[:, 1] - sh[:, 1]
        s[f'stack_{side}'] = np.abs(wr[:, 0] - sh[:, 0])
        s[f'shin_{side}'] = gait._ang(-(knee - ank), -d)                      # + is the knee in front of the ankle
        s[f'above_{side}'] = 100 * (knee[:, 1] - hip[:, 1]) / _full(knee - hip)
        s[f'arm_way_{side}'] = _through(s[f'swing_{side}'])
        s[f'hip_way_{side}'] = _through(gait._ang(knee - hip, d) - gait._ang(down, d))
    return s


def _full(v):
    """The length of a body part as it looks when it lies in the plane of the picture."""
    length = np.linalg.norm(v, axis=1)
    return float(np.nanpercentile(length, 90)) if np.isfinite(length).any() else np.nan


def _through(y):
    """A signed angle without the jump from 180 to -180, so that a movement past it is counted through."""
    y = y.copy()
    for a, b in _stretches(np.isfinite(y)):
        y[a:b] = np.unwrap(y[a:b], period=360)
    return y


def _facing(p: dict):
    """1: to the right of the picture, -1: to the left, None: not clear."""
    for v in (p['nose'][:, 0] - (p['left_ear'][:, 0] + p['right_ear'][:, 0]) / 2,
              np.concatenate([p[f'{s}_foot_index'][:, 0] - p[f'{s}_heel'][:, 0] for s in SIDES])):
        v = v[np.isfinite(v)]
        if len(v) > 10 and abs(np.median(v)) > 1:
            return 1 if np.median(v) > 0 else -1
    return None


def _clearer(s: dict, name: str) -> str:
    """The side nearer to the camera: of the sides that were followed about equally long, the one the tracker is surer of."""
    n = {x: np.isfinite(s[f'{name}_{x}']).sum() for x in SIDES}
    return max(SIDES, key=lambda x: (n[x] >= 0.8 * max(n.values()), s['clear'][name][x]))


# ------------------------------------------------------------------ cycles and repetitions
def _cycles(y, fps, period, size) -> list[tuple[int, int]]:
    """From one highest point to the next, without a hole and at a possible pace."""
    from scipy.signal import find_peaks
    out = []
    for i, j in _stretches(np.isfinite(y)):
        k = i + find_peaks(y[i:j], prominence=size, distance=max(1, int(0.8 * period[0] * fps)))[0]
        out += [(int(a), int(b)) for a, b in zip(k, k[1:]) if period[0] <= (b - a) / fps <= period[1]]
    return out


def _stride_s(p, fps, trunk) -> float | None:
    """How long a stride takes, from the bounce of the body: hips and shoulders go down once per step, and left and right cannot be mixed up there. None when they do not say the same or do not bounce."""
    found = []
    for name in ('hip', 'shoulder'):
        for side in SIDES:
            y = p[f'{side}_{name}'][:, 1]
            ok = np.isfinite(y)
            if ok.mean() < 0.5 or ok.sum() < 5 * fps:
                continue
            y = np.interp(np.arange(len(y)), np.flatnonzero(ok), y[ok])
            n = 8 * len(y)
            power, f = np.abs(np.fft.rfft((y - y.mean()) * np.hanning(len(y)), n)) * 4 / len(y), np.fft.rfftfreq(n, 1 / fps)      # height of the wave in pixels
            step = (f >= 2 / STRIDE_S[1]) & (f <= 2 / STRIDE_S[0])
            if step.any() and power[step].max() >= max(BOUNCE * trunk, power[(f > 0.5) & (f < 5)].max()):
                found.append(2 / float(f[step][power[step].argmax()]))
    return float(np.median(found)) if len(found) >= 2 and max(found) - min(found) <= 0.05 * min(found) else None


def _whole(windows, stride, fps):
    """Only the strides that last as long as a stride: where the tracker took one leg for the other, half a stride or one and a half look like a whole one."""
    return [w for w in windows if abs((w[1] - w[0]) / fps - stride) <= STRIDE_OFF * stride] if stride else windows


def _per(windows, *series, of=np.ptp) -> list[float]:
    """One value per cycle or repetition, only where the part was seen from start to end."""
    return [float(of(*(y[a:b + 1] for y in series))) for a, b in windows if all(np.isfinite(y[a:b + 1]).all() for y in series)]


def _level(y):
    """Without the slow drift of a runner who comes closer or a camera that moves."""
    return float(np.ptp(y - np.linspace(y[0], y[-1], len(y))))


def _median(xs, least):
    return float(np.median(xs)) if len(xs) >= least else None


def _cv(xs, least):
    return 100 * float(np.std(xs, ddof=1) / np.mean(xs)) if len(xs) >= least and np.mean(xs) > 0 else None


def _reps(t, p, s, trunk, way):
    """-> ([(six moments of _phases)], 'down' or 'up' for the first half, other groups in the clip) or None."""
    from .connectors.start_align import REP_SIZE
    return _reps_of(t, p, s, trunk, way, REP_SIZE, ('hip', 'shoulder', 'hand', 'elbow')) or _reps_of(t, p, s, trunk, way, BODY_SIZE, ('hip', 'shoulder'))


def _reps_of(t, p, s, trunk, way, size, names):
    from .connectors.start_align import REP_S, _alike, _peaks, _smooth
    fs, best, groups = 1 / (t[1] - t[0]), None, []
    height = lambda k: p[f'{_clearer(s, "trunk")}_{k}'][:, 1]  # noqa: E731
    against = {'hand': 'hand', 'elbow': 'elbow_high'}                         # against the shoulder. The elbow says it when the hands leave the picture, as at the bottom of a row
    by = None
    for n in names:
        y = s[f'{against[n]}_{_clearer(s, against[n])}'] if n in against else height(n)
        if np.isfinite(y).sum() < MIN_SEEN_S * fs or n == 'elbow' and by == 'hip':              # a squat: the elbows only tremble
            continue
        y, mine = _smooth(y / trunk, fs, 2.0), None
        for z, first in ((y, 'down'), (-y, 'up')):     # a squat turns at the bottom, a press at the top
            if way not in (None, first):                                       # picking the bar up is a low point too, but not one of a row
                continue
            for g in _alike(t, z, _peaks(z, size, REP_S[0] * fs)):
                reps = _phases(z, g, int(4 * fs))
                if len(reps) < MIN_REPS:
                    continue
                groups.append((reps[0][0], reps[-1][3]))
                if mine is None or len(reps) > len(mine[0]) or len(reps) == len(mine[0]) and reps[0][0] < mine[0][0][0]:
                    mine = (reps, first)
        if mine and (best is None or len(mine[0]) > len(best[0]) + 1):          # hips first: hands that also move must be clearly better
            best, by = mine, n
    if best is None:
        return None
    a, b = best[0][0][0], best[0][-1][3]
    return *best, any(x > b or y < a for x, y in groups)


def _phases(z, turns, reach):
    """[(10 % out, 90 % out, 90 % back, 10 % back, from, to)]: the first four for the times, from and to where the movement comes to rest, for how
    far the joints move (the last 10 % of the way up from a squat is a quarter of the knee angle). A repetition that the tracking lost halfway is left out."""
    from scipy.signal import find_peaks
    out = []
    between = [z[a:b + 1] for a, b in zip(turns, turns[1:])]
    rest = float(np.median([np.nanmin(w) for w in between]))                  # where the movement comes back to between two repetitions
    full = float(np.median(z[turns])) - rest
    for n, k in enumerate(turns):
        lo = turns[n - 1] if n else max(0, k - reach)
        hi = turns[n + 1] if n + 1 < len(turns) else min(len(z) - 1, k + reach)
        ends = []
        for w, edge in ((z[lo:k + 1][::-1], n == 0), (z[k:hi + 1], n + 1 == len(turns))):      # outwards from the turning point, up to the first hole
            hole = np.flatnonzero(~np.isfinite(w))
            w = w[:hole[0]] if len(hole) else w
            low = max(float(np.min(w)), rest) if edge else float(np.min(w))                       # walking in or out is not part of the repetition
            if w[0] - low >= 0.7 * full:
                ends.append([int(np.flatnonzero(w <= low + part * (w[0] - low))[0]) for part in (0.9, 0.1, 0)])
        if len(ends) == 2:
            (a90, a10, a0), (b90, b10, b0) = ends
            if len(find_peaks(z[k - a0:k + b0 + 1], prominence=0.5 * full)[0]) <= 1:                       # one there and back, not every second wobble of a fast shaking
                out.append(tuple(int(x) for x in (k - a10, k - a90, k + b90, k + b10, k - a0, k + b0)))
    return out


# ------------------------------------------------------------------ one clip
def measure(track: dict, sport: str, lift: str | None = None) -> dict:
    """lift: the name of the lift or the run, when it is known (the condition of the clip).
    -> {'sport', 'form', 'values': {metric id: value or None}, 'sure': {key: {'level', 'apart'}}, 'parts', 'sides', 'reps', 'series', 'notes', 'any'}"""
    form = exercise_form.find(sport, lift)
    track, wrong = _possible(track, form)
    out, chosen = _measure(track, sport, lift)
    plain, short, counts = {**track, 'bar': None}, 0, ()
    if sport == 'weightlifting' and out['bar']:
        shown = len(out['reps'])
        without, side = _measure(plain, sport, lift)
        counts = len(without['reps']), _counted(without, plain, lift, form)
        if out['bar']['weak'] and shown not in counts:                         # somebody small in the picture: the tracker says it, or nobody does
            track, out, chosen = plain, without, side
        elif max(counts) > shown:      # somebody walked past, or the last repetitions went less far: the bar lost a part of the set
            track, out, chosen, short = plain, without, side, shown
    out |= {'form': form, 'sure': {}, 'wrong_pct': wrong}
    if track.get('looks') and out['any']:
        alone = [_measure({**track, 'xy': xy, 'looks': None}, sport, lift)[0] for xy in track['looks']]
        _sureness(out, chosen, alone, sport)
    if sport == 'weightlifting' and out.get('bar') and (out['bar']['maybe'] or out['bar']['last']) and len(out['reps']) not in counts:
        _one_more(out)
    elif sport == 'weightlifting' and out.get('bar'):
        _by_bar(out, *counts)
    elif short:
        _against_bar(out, short)
    elif sport == 'weightlifting' and out['values'][metric_id(sport, 'reps')] is None and out['sure'].get('reps', {}).get('level') != 'no':      # 'no': the two trackers counted differently
        _count(out, track, lift, form)
    if sport == 'weightlifting':
        _cut_off(out, track)
    if out['values'].get(metric_id(sport, FAR)) is not None:
        out['sure'][FAR] = {'level': 'far', 'apart': None}
        out['values'][metric_id(sport, FAR)] = None
        out['any'] = any(x is not None for x in out['values'].values())
    if sport == 'running' and (bad := pose_looks.poor(track.get('video'))):
        for key in FAST:
            if out['values'][metric_id(sport, key)] is not None:
                out['sure'][key] = {'level': 'poor', 'apart': None}
                out['values'][metric_id(sport, key)] = None
                for x in out['sides']:
                    x.pop(key, None)
        out['any'] = any(x is not None for x in out['values'].values())
        out['poor'] = bad
        out['series'] = {k: y for k, y in out['series'].items() if k.startswith('Trunk')}
    if sport != 'swimming' and out['any'] and askew(track):
        for key, *_ in KEYS[sport]:
            if key not in FROM_ANYWHERE and out['values'][metric_id(sport, key)] is not None:
                out['sure'][key] = {'level': 'askew', 'apart': None}
                out['values'][metric_id(sport, key)] = None
        out['sides'] = [{k: y for k, y in x.items() if k == 'side' or k in FROM_ANYWHERE} for x in out['sides']]
        out['reps'] = [r | dict.fromkeys(PER_REP) for r in out['reps']]
        out['series'] = {}
        out['any'] = any(x is not None for x in out['values'].values())
        out['notes'] = [n for n in out['notes'] if not n.startswith('The two shoulders are far apart')] + [NOT_SIDE]
    if wrong >= 5:
        out['notes'].append(f'In {wrong} % of the frames the trunk was further over than this exercise has it. Either the athlete did something else, such as picking up the bar, or the tracker was wrong. Those frames are not used.')
    return out


def _by_bar(out, alone, rough):
    """Say where the count comes from, and what the body tracker alone would have counted (never more: see measure): alone from the confirmed joints, rough from the main tracker's points."""
    n = len(out['reps'])
    same = n in (alone, rough)
    for key in COUNTED:
        if out['values'][metric_id('weightlifting', key)] is not None:
            out['sure'][key] = {'level': 'bar' if same else 'bar_only', 'apart': None}
    if alone != n:
        _only_close(out)
    out['notes'].append(BY_BAR + (' The body tracker alone counts the same.' if same else
                                  f' The body tracker alone counts {alone}, because it loses the athlete for a part of the set.' if alone else ' The body tracker alone cannot follow the set.'))


def _only_close(out):
    """A tracker that lost a part of the set is believed on a joint only where both looks agree closely."""
    for key, x in out['sure'].items():
        if key not in COUNTED and x['level'] == 'roughly':
            x['level'] = 'no'
    _withhold(out, 'weightlifting')


def _one_more(out):
    """The first or the last movement of the weight may be picking it up or putting it away, and the body tracker does not settle it."""
    n, before, last = len(out['reps']), out['bar']['maybe'], out['bar']['last']
    for key in COUNTED:
        out['sure'][key] = {'level': 'count', 'apart': None}
    _only_close(out)
    what = [x for x, y in (('one before them that may also be the weight being picked up', before), ('the last of them may also be the weight being put away', last)) if y]
    out['notes'].append(f'The movement of the bar shows {n} repetitions, and {", and ".join(what)}. So no number and no times are given: it is between {n - last} and {n + before}.')


def _against_bar(out, shown):
    """The body tracker counts more than the bar shows. Its number stays only when both looks agree on it: then two of three say the same."""
    n = len(out['reps'])
    if out['values'][metric_id('weightlifting', 'reps')] is not None and out['sure'].get('reps', {}).get('level') == 'agree':
        out['notes'].append(f'The movement of the bar in the picture shows only {shown} of the {n} repetitions that were followed on the body.')
        return
    for key in COUNTED:
        out['sure'][key] = {'level': 'count', 'apart': None}
    _withhold(out, 'weightlifting')
    out['notes'].append(f'The movement of the bar shows {shown} repetitions and the body tracker counts more, so no number and no times are given.')


def _counted(out, track, lift, form) -> int:
    """How many repetitions the main tracker alone finds in two ways (_count), without changing out."""
    trial = {**out, 'values': {**out['values'], metric_id('weightlifting', 'reps'): None}, 'sure': {}, 'notes': [], 'reps': []}
    _count(trial, track, lift, form)
    return len(trial['reps'])


def _count(out, track, lift, form=None):
    """Only the number and the times of the repetitions, from the main tracker alone. In a dark or cluttered picture the second tracker confirms too few joints for an angle, but the height of
    the hips, shoulders or hands is seen all the same. Given only when two ways of counting, this file's and start_align's, find the same number of even repetitions in one group."""
    from .connectors import start_align
    rough = track.get('rough')
    if not rough or len(rough['t']) < 20:
        return
    rough = _possible(rough, form)[0]
    clip = {**rough, 'fps': 1 / float(np.median(np.diff(rough['t']))), 'video': track.get('video'), 'hole_s': COUNT_HOLE_S}
    got, _ = _measure(clip, 'weightlifting', lift)
    reps = got['values'][metric_id('weightlifting', 'reps')]
    seen = start_align.in_video(clip, 'strength', float(rough['t'][-1]), way=_way(re.sub(r'[^a-z0-9]+', '_', (lift or '').lower())))
    if reps is None or seen['count'] != reps or seen['several']:
        return
    for key in COUNTED:
        mid = metric_id('weightlifting', key)
        out['values'][mid] = got['values'][mid]
        out['sure'][key] = {'level': 'roughly', 'apart': None}
    out['reps'] = [r | dict.fromkeys(PER_REP) for r in got['reps']]
    out['notes'] = [n for n in out['notes'] if not n.startswith(('No three repetitions', 'Movements were found'))] + [COUNT_ONLY]
    out['any'] = True


def _cut_off(out, track):
    """No number of repetitions when the part that was read stops in the middle of a set: the clip goes on, and the last repetition was not followed by a rest."""
    mid, video, reps = metric_id('weightlifting', 'reps'), track.get('video') or {}, out['reps']
    if out['values'][mid] is None or len(reps) < 2 or not video.get('duration_s'):
        return
    end = float(track['t'][-1])
    starts = [r['start_s'] for r in reps]
    every = float(np.median(np.diff(starts)))
    long = sum(reps[-1][k] or 0 for k in ('down_s', 'turn_s', 'up_s'))
    read = end - float(track['t'][0])
    rest = every if any(abs(read - x) < 0.7 for x in READ_AT_MOST) else 1.0          # stopped by the limit, or a second after the set
    if video['duration_s'] - end > 1.5 and end - starts[-1] - long < rest:
        out['notes'].append(f'The set may go on after the part that was read ({len(reps)} repetitions until {end:.0f} s), so no number of repetitions is given.')
        out['values'][mid] = None
        out['sure'].pop('reps', None)
        out['any'] = any(x is not None for x in out['values'].values())


def askew(track: dict) -> bool:
    """Filmed so far from the side that angles in the picture are not the angles of the body."""
    from . import gait
    p = {k: np.where((np.asarray(track['vis'][k]) >= gait.VIS_OK)[:, None], np.asarray(track['xy'][k], float), np.nan) for k in ('left_shoulder', 'right_shoulder', 'left_hip', 'right_hip')}
    wide = np.linalg.norm(p['left_shoulder'] - p['right_shoulder'], axis=1)
    long = np.linalg.norm(p['left_shoulder'] + p['right_shoulder'] - p['left_hip'] - p['right_hip'], axis=1) / 2
    ok = np.isfinite(wide) & np.isfinite(long)
    body = np.any([np.isfinite(p[f'{s}_shoulder'][:, 0]) & np.isfinite(p[f'{s}_hip'][:, 0]) for s in SIDES], axis=0)
    # from the side the far shoulder is often hidden, and a short turn to the camera says nothing about the rest
    return bool(ok.sum() >= max(track['fps'], body.sum() / 2) and np.median(wide[ok]) > ASKEW * np.percentile(long[ok], 75))      # a bend towards the camera makes the trunk look short for a while


def reading() -> str:
    """How a clip is read on this server now. A clip that went in by itself is measured again when this changes."""
    from . import bar_motion, gait
    return f'{VERSION}+{bar_motion.VERSION}+track{gait.TRACKING}' + (f'+{gait.main_tracker()}' if gait.main_tracker() else '')


def possible(track: dict, sport: str, name: str | None) -> dict:
    return _possible(track, exercise_form.find(sport, name))[0]


def disagree(values: dict, track: dict, read, units: dict) -> set:
    """The values that come out differently when only one of the two looks is used, by the same limits as in _sureness. read: track -> {key: value}"""
    from .adapter_base import AdapterInputError
    alone = []
    for xy in track.get('looks') or []:
        try:
            alone.append(read({**track, 'xy': xy, 'looks': None}))
        except AdapterInputError:                                              # one look alone was not enough: nothing to compare
            return set()
    if len(alone) < 2:
        return set()
    return {k for k, v in values.items() if v is not None and None not in (each := [x.get(k) for x in alone]) and _level_of(each, v, units.get(k)) == 'no'}


def not_given(labels: list[str]) -> str:
    return f'Not given, because the two looks at the clip disagree: {"; ".join(labels)}.'


def _level_of(each, val, unit) -> str:
    good, most, part_good, part_most = SURE.get(unit, SURE[''])
    apart = abs(each[0] - each[1])
    return 'agree' if apart <= max(good, part_good * abs(val)) else 'roughly' if apart <= max(most, part_most * abs(val)) else 'no'


def _possible(track: dict, form: str | None):
    """Without the frames in which the trunk leans further than the exercise allows. -> (track, % of the frames with a body that were left out)"""
    most = form and exercise_form.FORMS[form]['max_lean']
    if not most or not len(track['t']):
        return track, 0
    from . import gait
    xy, vis = track['xy'], track['vis']
    bad, seen = np.zeros(len(track['t']), bool), np.zeros(len(track['t']), bool)
    for side in SIDES:
        up = np.asarray(xy[f'{side}_shoulder'], float) - np.asarray(xy[f'{side}_hip'], float)
        ok = np.isfinite(up).all(axis=1) & (np.asarray(vis[f'{side}_shoulder']) >= gait.VIS_OK) & (np.asarray(vis[f'{side}_hip']) >= gait.VIS_OK)
        seen |= ok
        bad |= ok & (_between(up, np.tile([0.0, -1.0], (len(up), 1))) > most)
    if not bad.any():
        return track, 0
    return {**track, 'vis': {k: np.where(bad, 0.0, np.asarray(v, float)) for k, v in vis.items()}}, round(100 * bad.sum() / seen.sum())


def _sureness(out, chosen, alone, sport):
    """How far the value moves when only one of the two looks is used."""
    units = {k: unit for k, _, _, unit in KEYS[sport]}
    for key, side in chosen.items():
        mid, val = metric_id(sport, key), out['values'][metric_id(sport, key)]
        if val is None:
            continue
        each = [next((x.get(key) for x in a['sides'] if x['side'] == side), None) if side else a['values'][mid] for a in alone]
        if None in each:
            out['sure'][key] = {'level': 'roughly', 'apart': None}
            continue
        level = _level_of(each, val, 'count' if key == 'reps' else units[key])
        out['sure'][key] = {'level': level, 'apart': float(abs(each[0] - each[1]))}
    _withhold(out, sport)


def _withhold(out, sport):
    """What is not sure enough disappears everywhere: from the values, both sides, the table of the repetitions and the curves."""
    for key in (k for k, x in out['sure'].items() if x['level'] in ('no', 'count')):
        out['values'][metric_id(sport, key)] = None
        for x in out['sides']:
            x.pop(key, None)
    gone = {k for k, x in out['sure'].items() if x['level'] in ('no', 'count')}
    if 'reps' in gone:
        out['reps'] = []
    for r in out['reps']:                                                      # nor in the table of the repetitions and in the curves
        r |= {col: None for col, key in PER_REP.items() if key in gone}
    out['series'] = {k: y for k, y in out['series'].items() if not any(k.startswith(name) and key in gone for name, key in CURVE)}
    out['any'] = any(v is not None for k, v in out['values'].items())


def _measure(track: dict, sport: str, lift: str | None = None) -> tuple[dict, dict]:
    """The values of one set of points -> (what measure returns, {key: the side it was taken from or None})"""
    from . import bar_motion
    out = {'bar': bar_motion.steady(track.get('bar'), bar_motion.way_of(lift)) if sport == 'weightlifting' and track.get('bar') and bar_motion.way_of(lift) else None,
           'sport': sport, 'values': {metric_id(sport, k): None for k, *_ in KEYS[sport]}, 'parts': [], 'sides': [], 'reps': [], 'series': {}, 'notes': [], 'any': False}
    t, p = _points(track)
    if t is None and out['bar'] and len(track['t']) > 1:                       # nobody could be followed, but the set is seen
        t, p = np.asarray(track['t'], float), {k: np.full((len(track['t']), 2), np.nan) for k in track['xy']}
    if t is None:
        return out, {}
    fps, d = float(track['fps']), _facing(p)
    s = _signals(p, d or 1, track)
    for part, name in (('Arm: shoulder, elbow, wrist', 'elbow'), ('Trunk: shoulder, hip', 'trunk'), ('Thigh: hip, knee', 'thigh'),
                       ('Leg: hip, knee, ankle', 'knee'), ('Foot: ankle, heel, toe', 'ankle')):
        for side in SIDES:
            out['parts'].append({'part': part, 'side': side, 'seen_pct': round(100 * float(np.isfinite(s[f'{name}_{side}']).mean()))})
    if sport == 'swimming':
        out['parts'] = [x for x in out['parts'] if x['part'].startswith('Arm')]
        return out, {}                                                         # the arm cycle is read by sport_form.swim_stroke, which knows the water
    v, sides = {}, {side: {} for side in SIDES}
    trunk = float(np.nanmedian(length)) if np.isfinite(length := np.linalg.norm(p[f'{(near := _clearer(s, "trunk"))}_shoulder'] - p[f'{near}_hip'], axis=1)).any() else np.nan
    if sport == 'weightlifting':
        wide = np.linalg.norm(p['left_shoulder'] - p['right_shoulder'], axis=1)
        if np.isfinite(wide).sum() > fps:                                      # a trunk that points at the camera looks short
            trunk = max(trunk, pose_looks.WIDTHS * float(np.nanmedian(wide)))
        _lift(out, v, sides, t, p, s, trunk, near, re.sub(r'[^a-z0-9]+', '_', (lift or '').lower()), d)
    else:
        _rhythm(out, v, sides, fps, p, s, trunk, near, sport, d)
    filled = lambda x, is_arm: sum((k in ARM_KEYS) == is_arm and val is not None for k, val in sides[x].items())  # noqa: E731
    arm, leg = (max(SIDES, key=lambda x: (filled(x, is_arm), x == _clearer(s, name))) for name, is_arm in (('elbow', True), ('thigh', False)))
    chosen = {k: None for k in v}
    for side in SIDES:
        mine = {k: val for k, val in sides[side].items() if side == (arm if k in ARM_KEYS else leg)}
        v |= mine
        chosen |= dict.fromkeys(mine, side)
    out['values'] |= {metric_id(sport, k): val for k, val in v.items() if val is not None}
    out['any'] = any(x is not None for x in out['values'].values()) and (sport != 'cycling' or v.get('cadence_rpm') is not None)     # sitting still is not cycling
    out['sides'] = [{'side': x, **{k: val for k, val in sides[x].items() if val is not None}} for x in SIDES]
    if out['any']:
        out['notes'].append(f'Arm values come from the {arm} arm and leg values from the {leg} leg, the sides that were followed best. Both sides are in the report where both were seen.')
        wide = np.linalg.norm(p['left_shoulder'] - p['right_shoulder'], axis=1) / trunk
        if np.isfinite(wide).sum() > fps and np.nanmedian(wide) > OBLIQUE:
            out['notes'].append('The two shoulders are far apart in the picture, so this clip was not filmed straight from the side. Angles look smaller or larger '
                                'than they are: compare only with clips filmed from the same place.')
    out['series'] = _series(t, s, arm, leg, sport)
    return out, chosen


BY_BAR = 'The repetitions are counted from the movement of the bar and the body in the picture, which is also seen when a plate hides the arms.'
COUNT_ONLY = ('Only the number and the times of the repetitions are given. They come from the main tracker alone: the second tracker could not confirm enough joints in this picture to give angles. '
              'More light, light clothes and a clear background help.')
NOT_SIDE = ('This clip was filmed more from the front, from behind or along the body than from the side: the shoulders look too far apart for a side view. Angles and lengths in such a '
            'picture are not those of the body, so only counts and times are given. Put the phone straight to the side of the athlete.')


def too_poor(bad: list[str]) -> str:
    return (f'The picture is {" and ".join(bad)}. In such a clip fast limbs are followed too slowly and every swing and bend comes out too small, so for running only the rhythm '
            'and the trunk are given. Film with more light and hold the phone still.')


def partly(why) -> str:
    return f'Only a part of the body could be measured. The usual values of the legs and trunk are missing: {why}'


def _lr(sides, key):
    from . import gait
    a, b = (sides[x].get(key) for x in SIDES)
    return gait.si(a, b) if a is not None and b is not None and min(a, b) >= MOVES else None      # two still joints differ only by tracking noise


def _rhythm(out, v, sides, fps, p, s, trunk, near, sport, d):
    """Running and cycling."""
    run = sport == 'running'
    period = STRIDE_S if run else PEDAL_S
    med = lambda xs: _median(xs, MIN_CYCLES)  # noqa: E731
    clocks, stride = [], _stride_s(p, fps, trunk) if run else None
    limbs = [_cycles(s[f'{name}_{side}'], fps, period, size) for name, size in (('thigh', THIGH), ('swing', SWING)) for side in SIDES] if run else []
    limbs = [float(np.median([(j - i) / fps for i, j in w])) for w in limbs if len(w) >= MIN_CYCLES]
    unclear = bool(stride and limbs) and not any(abs(x - stride) <= PACE_OFF * stride for x in limbs)      # a phone that moves up and down looks like a bounce too
    if unclear:
        stride = None
        out['notes'].append('The body goes up and down at another pace than the arms and legs, for example because the phone moved, so no step rate is given.')
    for side in SIDES:
        w = _whole(_cycles(s[f'thigh_{side}'], fps, period, THIGH), stride, fps)
        x = sides[side]
        x['thigh_range_deg'] = med(_per(w, s[f'thigh_{side}']))
        x['knee_range_deg'], x['ankle_range_deg'] = med(_per(w, s[f'knee_{side}'])), med(_per(w, s[f'ankle_{side}']))
        clocks.append(w)
        if run:
            x['knee_swing_deg'] = med(_per(w, s[f'knee_{side}'], of=np.max))
            a = _whole(_cycles(s[f'swing_{side}'], fps, period, SWING), stride, fps)
            size = _per(a, s[f'swing_{side}'])
            if (_cv(size, MIN_CYCLES) or 0) > IRREGULAR:                           # not one steady swing: the tracking jumps, or the athlete does something else
                out['notes'].append(f'The {side} arm swing differed too much from stride to stride ({_cv(size, MIN_CYCLES):.0f} %), so no arm values are given for it.')
                a, size = [], []
            third = max(2, len(size) // 3)
            x['arm_change_pct'] = 100 * (float(np.median(size[-third:])) / float(np.median(size[:third])) - 1) if len(size) >= 9 else None
            x['thigh_front_deg'], x['thigh_back_deg'] = (med(_per(w, s[f'thigh_{side}'], of=np.max)), med(_per(w, s[f'thigh_{side}'], of=lambda y: -np.min(y)))) if d else (None, None)
            x['step_rate_spm'] = 120 / (stride or med([(j - i) / fps for i, j in w])) if len(w) >= MIN_CYCLES and not unclear else None      # over the whole run: single strides are counted in whole pictures
            x |= {'arm_swing_deg': med(size), 'arm_swing_cv_pct': _cv(size, MIN_CYCLES), 'arm_elbow_deg': med(_per(a, s[f'elbow_{side}'], of=np.mean)),
                  'arm_elbow_range_deg': med(_per(a, s[f'elbow_{side}'])), 'arm_rate_cpm': 60 / med([(j - i) / fps for i, j in a]) if len(a) >= MIN_CYCLES else None,
                  'arm_back_deg': med(_per(a, s[f'swing_{side}'], of=lambda y: -np.min(y))) if d else None}
            clocks.append(a)
        else:
            x['cadence_rpm'] = 60 / med([(j - i) / fps for i, j in w]) if len(w) >= MIN_CYCLES else None
            for key, name in (('arm_elbow_deg', 'elbow'), ('arm_reach_deg', 'upper')):
                y = s[f'{name}_{side}']
                x[key] = float(np.nanmedian(y)) if np.isfinite(y).sum() >= MIN_SEEN_S * fps else None
    if run and stride and not limbs:                  # neither thigh nor arm can be followed, but the body bounces once per step
        steps = _cycles(p[f'{near}_shoulder'][:, 1], fps, tuple(x / 2 for x in STRIDE_S), 2 * BOUNCE * trunk)
        clocks.append(_whole([(a, d) for (a, b), (c, d) in zip(steps[::2], steps[1::2]) if b == c], stride, fps))
        if len(clocks[-1]) >= MIN_CYCLES:
            for side in SIDES:
                sides[side]['step_rate_spm'] = 120 / stride
            out['notes'].append('The step rate comes from the bounce of hips and shoulders: legs and arms could not be followed.')
    clock = max(clocks, key=len)                                               # the trunk has no turning points of its own: it is read per stride
    v['shoulder_bounce_pct'] = med([100 * y / trunk for y in _per(clock, p[f'{near}_shoulder'][:, 1], of=_level)])
    v['hip_bounce_pct'] = med([100 * y / trunk for y in _per(clock, p[f'{near}_hip'][:, 1], of=_level)])
    if unclear:                                                                # it would be the shaking of the phone
        v['shoulder_bounce_pct'] = v['hip_bounce_pct'] = None
    if run:
        v[FAR] = _lr(sides, 'arm_swing_deg')
        v['trunk_forward_deg'] = med(_per(clock, s[f'trunk_{near}'], of=np.mean)) if d else None
    else:
        v['trunk_sway_deg'] = med(_per(clock, s[f'trunk_{near}']))
        if np.isfinite(lean := s[f'lean_{near}']).sum() >= MIN_SEEN_S * fps:
            v['trunk_lean_deg'] = float(np.nanmedian(lean))
    out['notes'].append(f'{len(clock)} {"strides" if run else "pedal turns"} could be told apart in the best followed part of the body.' if len(clock) >= MIN_CYCLES else
                        f'Fewer than {MIN_CYCLES} {"arm swings or strides" if run else "pedal turns"} in a row could be told apart, so nothing is reported per {"stride" if run else "turn"}.')


def _way(lift):
    """'down' or 'up': which way a repetition of this lift goes first. None: not needed, both are tried."""
    return 'up' if FROM_FLOOR.search(lift) else exercise_form.TURNS.get(exercise_form.find('weightlifting', lift))


def _lift(out, v, sides, t, p, s, trunk, near, lift, d):
    seen = out['bar']                                                          # the set as the picture itself shows it (bar_motion.py): it is also there when a plate hides the arms
    if seen:
        at = [[int(np.clip(np.searchsorted(t, x), 0, len(t) - 1)) for x in m] for m in seen['moments']]
        got = at, seen['first'], not seen['alone']
    else:
        got = _reps(t, p, s, trunk, _way(lift)) if trunk > 0 else None
    if got is None:
        out['notes'].append('No three repetitions of alike size were found, so nothing is reported per repetition.')
        return
    reps, first, more = got
    reps = [x for x in reps if t[x[5]] - t[x[4]] >= REP_LEAST_S]
    w = [x[4:] for x in reps]
    way = {k: _per(w, y) for k, y in (('hip', p[f'{near}_hip'][:, 1]), ('shoulder', p[f'{near}_shoulder'][:, 1]), ('hand', p[f'{_clearer(s, "hand")}_wrist'][:, 1]))}
    uneven = _cv(max(way.values(), key=lambda xs: _median(xs, MIN_REPS) or 0), MIN_REPS)
    if seen and (uneven or 0) > IRREGULAR:                                     # the bar goes evenly, so the tracker jumps: the count stays, and each joint has to be even by itself (steady)
        uneven = None
    elif len(reps) < MIN_REPS or (uneven or 0) > IRREGULAR:
        out['notes'].append('Movements were found, but they were too quick or too different in size to be repetitions of one lift, so nothing is reported per repetition.')
        return

    def med(xs):
        """The bar says how many there are, so nothing else has checked yet that a joint does the same in each of them."""
        apart = float(np.subtract(*np.percentile(xs, (75, 25)))) if len(xs) >= MIN_REPS else 0
        return None if seen and apart > max(JOINT_APART, IRREGULAR / 100 * abs(float(np.median(xs)))) else _median(xs, MIN_REPS)
    for side in SIDES:
        x, wr = sides[side], p[f'{side}_wrist']
        x |= {'arm_elbow_max_deg': med(_per(w, s[f'elbow_{side}'], of=np.max)), 'arm_elbow_range_deg': med(_per(w, s[f'elbow_{side}'])),
              'arm_upper_range_deg': med(_per(w, s[f'arm_way_{side}'])), 'arm_hand_travel_pct': med([100 * y / trunk for y in _per(w, wr[:, 1])]),
              'arm_hand_drift_pct': med([100 * y / trunk for y in _per(w, wr[:, 0])]), 'hip_range_deg': med(_per(w, s[f'hip_way_{side}'])),
              'knee_range_deg': med(_per(w, s[f'knee_{side}'])), 'ankle_range_deg': med(_per(w, s[f'ankle_{side}'])),
              'elbow_top_deg': med(_per(w, s[f'elbow_{side}'], of=np.min)), 'elbow_behind_deg': med([y for y in _per(w, s[f'swing_{side}'], of=lambda y: -np.min(y) if np.abs(y).max() < 150 else np.nan) if y == y]) if d else None,   # overhead there is no behind
              'hand_stack_pct': med([100 * y / trunk for y in _per(w, wr[:, 1], s[f'stack_{side}'], of=lambda h, off: off[int(np.argmin(h))])]),
              'depth_pct': med(_per(w, s[f'above_{side}'], of=np.min)), 'hip_bottom_deg': med(_per(w, s[f'hip_{side}'], of=np.max)),
              'knee_bottom_deg': med(_per(w, s[f'knee_{side}'], of=np.max)), 'shin_most_deg': med(_per(w, s[f'shin_{side}'], of=np.max)) if d else None}
    out_s, turn_s, back_s = ([float(t[x[i + 1]] - t[x[i]]) for x in reps] for i in range(3))
    down, up = (out_s, back_s) if first == 'down' else (back_s, out_s)
    v |= {'reps': float(len(reps)), 'rep_down_s': med(down), 'rep_up_s': med(up), 'rep_turn_s': med(turn_s), 'trunk_range_deg': med(_per(w, s[f'trunk_{near}'])),
          FAR: _lr(sides, 'arm_elbow_range_deg')}
    lean, way_up = s[f'lean_{near}'], [((x[1] + x[2]) // 2, x[3]) for x in reps]           # from the lowest point
    v |= {'rep_size_cv_pct': uneven, 'trunk_most_deg': med(_per(w, lean, of=np.max)),
          'trunk_back_deg': med(_per(w, s[f'trunk_{near}'], of=lambda y: max(0.0, -float(np.min(y))))) if d else None,
          'hips_first_deg': med(_per(way_up, lean, of=lambda y: float(np.max(y) - y[0]))) if first == 'down' else None,
          'shoulder_drift_pct': med([100 * y / trunk for y in _per(w, p[f'{near}_shoulder'][:, 0])]), 'hip_travel_pct': med([100 * y / trunk for y in way['hip']])}
    e, k = (_clearer(s, n) for n in ('elbow', 'thigh'))
    for i, (a, *_) in enumerate(reps):
        one = lambda y: next(iter(_per(w[i:i + 1], y)), None)  # noqa: B023, E731
        out['reps'].append({'n': i + 1, 'start_s': float(t[a]), 'down_s': down[i], 'turn_s': turn_s[i], 'up_s': up[i], 'elbow': one(s[f'elbow_{e}']), 'upper': one(s[f'arm_way_{e}']),
                            'trunk': one(s[f'trunk_{near}']), 'hip': one(s[f'hip_way_{k}']), 'knee': one(s[f'knee_{k}'])})
    if not lift or lift.endswith('unnamed'):
        out['notes'].append('Nobody named this lift. If it starts from the floor, the bend down to the bar can be counted as a repetition.')
    if more:
        out['notes'].append('The clip shows more than one group of repetitions. The longest group is measured.')


def _series(t, s, arm, leg, sport):
    """For the charts: about 15 points a second, holes stay holes."""
    step = max(1, int(round((1 / (t[1] - t[0])) / 15)))
    pick = {f'Elbow bend, {arm}': s[f'elbow_{arm}'], f'Knee bend, {leg}': s[f'knee_{leg}'],
            **({f'Upper arm, + in front of the trunk, {arm}': s[f'swing_{arm}'], f'Thigh, + in front, {leg}': s[f'thigh_{leg}']} if sport == 'running' else
               {f'Upper arm to trunk, {arm}': s[f'arm_way_{arm}'], f'Hip bend, {leg}': s[f'hip_{leg}']}),
            'Trunk lean': s[f'lean_{_clearer(s, "lean")}']}
    return {k: [(round(float(a), 2), round(float(b), 1)) if np.isfinite(b) else None for a, b in zip(t[::step], y[::step])]
            for k, y in pick.items() if np.isfinite(y).mean() >= 0.2}


def even_cycles(t, offset, period_s):
    """Swimming: how even the arm cycles are. t, offset: the frames in which the arm was seen, wrist minus shoulder along the lane. The moment the
    hand passes the shoulder in the air can be seen well, unlike its turning points at the water, and comes once per cycle."""
    best = []
    for y in (offset, -offset):
        k = np.flatnonzero((y[:-1] < 0) & (y[1:] >= 0) & (np.diff(t) <= 0.15))
        at = t[k] - y[k] * (t[k + 1] - t[k]) / (y[k + 1] - y[k])
        gaps = [float(x) for x in np.diff(at) if 0.6 * period_s <= x <= 1.5 * period_s]
        best = max(best, gaps, key=len)
    return _cv(best, MIN_CYCLES)


# ------------------------------------------------------------------ report
def _one(x) -> str:
    """One decimal: more would look more exact than a phone video is."""
    return f'{x + 0.0:.0f}' if abs(x) >= 100 or float(x).is_integer() else f'{x:.1f}'


OLD = {'arm_elbow_max_deg', 'arm_elbow_range_deg', 'arm_upper_range_deg', 'arm_hand_travel_pct', 'arm_hand_drift_pct', 'trunk_range_deg', 'hip_range_deg', 'knee_range_deg', 'ankle_range_deg'}


def _form_html(body: dict, form: str) -> str:
    """Body part by body part: what the exercise asks of it, what was read, how sure that is, and why something is missing."""
    f, sport, sure = exercise_form.FORMS[form], body['sport'], body.get('sure') or {}
    names = {k: (label, unit) for k, _, label, unit in KEYS[sport]}
    seen = {part: max((x['seen_pct'] for x in body['parts'] if x['part'].startswith(part)), default=0) for part in exercise_form.POINTS}
    rows = []
    for part, moves, needs, keys in f['parts']:
        cell = f'<strong>{esc(part)}</strong><br><span class="note">{esc(moves)}</span>'
        got = [k for k in keys if body['values'].get(metric_id(sport, k)) is not None]
        for k in got:
            label, unit = names[k]
            x = sure.get(k)
            how = '-' if x is None else 'counted from the bar, and the body tracker counts the same' if x['level'] == 'bar' else 'counted from the bar; the body tracker lost a part of the set' if x['level'] == 'bar_only' else 'one of the two looks alone was not enough for it' if x['apart'] is None else f'{"looks agree" if x["level"] == "agree" else "looks roughly agree"} ({_one(x["apart"])} apart)'
            rows.append([cell, esc(label), f'{_one(body["values"][metric_id(sport, k)])} {esc(unit)}', how])
            cell = ''
        gone = [k for k in keys if k not in got]
        apart = [names[k][0] for k in gone if (sure.get(k) or {}).get('level') == 'no']
        if apart:
            rows.append([cell, esc('; '.join(apart)), 'not given', 'the two looks at the clip disagree'])
            cell = ''
        unsure = [names[k][0] for k in gone if (sure.get(k) or {}).get('level') == 'count']
        if unsure:
            rows.append([cell, esc('; '.join(unsure)), 'not given', 'the number of repetitions is not sure, see the note'])
            cell = ''
        held = [names[k][0] for k in gone if (sure.get(k) or {}).get('level') == 'poor']
        if held:
            rows.append([cell, esc('; '.join(held)), 'not given', f'the picture is {" and ".join(body.get("poor") or [])}: fast movement comes out too small'])
            cell = ''
        far = [names[k][0] for k in gone if (sure.get(k) or {}).get('level') == 'far']
        if far:
            rows.append([cell, esc('; '.join(far)), 'not given', 'from one side the body hides the far arm'])
            cell = ''
        off = [names[k][0] for k in gone if (sure.get(k) or {}).get('level') == 'askew']
        if off:
            rows.append([cell, esc('; '.join(off)), 'not given', 'not filmed from the side'])
            cell = ''
        rest = [names[k][0] for k in gone if names[k][0] not in apart + unsure + held + far + off]
        if rest:
            rows.append([cell, esc('; '.join(rest)), 'not measured', f'{exercise_form.POINTS[needs]} followed in {seen[needs]} % of the clip' if seen[needs] < 60 else
                         'followed, but no steady movement was found, or the direction the athlete faces was not clear'])
    return (f'<h3>Form of the exercise: {esc(f["title"])}</h3><p>Phases: {esc(", ".join(f["phases"]))}.</p>'
            + render.table(['Body part', 'What is read', 'Result', 'How sure'], rows)
            + '<p class="note">How sure: every clip is read twice (by two different trackers, or by one of them as filmed and mirrored; see the method), and a value on which the two looks disagree is not given. Two looks that agree can still share an '
              'error. In drawn clips with known angles, deep bends of knee, ankle and elbow were read 5 to 15 degrees too small, and a joint that was held still seemed to move up to 15 degrees.</p>'
            + '<p><strong>Not read from this clip:</strong> ' + esc('; '.join(f'{what} ({need})' for what, need in f['not_seen'])) + '.</p>'
            + f'<p><strong>What the clip has to show:</strong> {esc(f["film"])}</p>')


def html(body: dict | None) -> str:
    if not body:
        return ''
    sport, v = body['sport'], body['values']
    out = ['<h3>Arms, trunk and legs</h3>']
    parts = [(name, {x['side']: x['seen_pct'] for x in body['parts'] if x['part'] == name}) for name in dict.fromkeys(x['part'] for x in body['parts'])]
    if parts:
        out.append(render.table(['Body part (points it needs)', 'Left: seen in', 'Right: seen in'], [[esc(n), *(f'{x[side]} % of the clip' for side in SIDES)] for n, x in parts]))
    if sport == 'swimming':
        out.append('<p class="note">Only the arm above the water is read. Trunk, legs and joint angles are not measured in water.</p>')
    form = body.get('form')
    if form:
        out.insert(0, _form_html(body, form))
    mine = exercise_form.keys(form) if form else None
    for group in (ARMS, TRUNK, LEGS):
        keys = [k for k in KEYS[sport] if k[1] == group and (mine is None or k[0] in mine or v.get(metric_id(sport, k[0])) is not None and k[0] in OLD)]
        if not keys:
            continue
        rows = []
        for key, _, label, unit in keys:
            val = v.get(metric_id(sport, key))
            both = [x.get(key) for x in body['sides']]
            rows.append([esc(label), f'{_one(val)} {esc(unit)}' if val is not None else 'not measured',
                         *(_one(x) if x is not None else '-' for x in (both or [None, None]))])
        if all(r[1] == 'not measured' for r in rows):
            out.append(f'<h4>{group}</h4><p>Not measured in this clip: the points were not followed long enough, or no regular movement was found.</p>')
        else:
            out.append(f'<h4>{group}</h4>' + render.table(['Value', 'Result', 'Left', 'Right'], rows))
    if body['reps']:
        out.append('<h4>Each repetition</h4>' + render.table(
            ['Repetition', 'Starts at (s)', 'Way down (s)', 'Turning point (s)', 'Way up (s)', 'Elbow (deg)', 'Upper arm (deg)', 'Trunk (deg)', 'Hip (deg)', 'Knee (deg)'],
            [[str(r['n']), _one(r['start_s']), _one(r['down_s']), _one(r['turn_s']), _one(r['up_s']), *(_one(r[k]) if r[k] is not None else '-' for k in ('elbow', 'upper', 'trunk', 'hip', 'knee'))]
             for r in body['reps']]) + '<p class="note">Degrees: how far the joint moved in that repetition. - = not seen from start to end, or the two looks disagree.</p>')
    for title, names in (('Arm over time', ('Elbow', 'Upper')), ('Leg and trunk over time', ('Knee', 'Hip', 'Thigh', 'Trunk'))):
        lines = []
        for (name, pts), color in zip([x for x in body['series'].items() if x[0].startswith(names)], ('#7fb2ff', '#ffb36b', '#8fe3b0')):
            run = []
            for pt in [*pts, None]:                                            # a hole in the tracking is a gap in the line
                if pt is not None:
                    run.append(pt)
                elif run:
                    lines.append({'points': run, 'label': name if name not in [x['label'] for x in lines] else '', 'color': color})
                    run = []
        if lines:
            out.append(render.multi_line_svg(lines, title=title, x_label='Time in the video (s)', y_label='deg'))
    out.append('<p class="note">From the side, the body hides the far arm and leg for a part of every movement, so their values are less sure. Do not read a difference between left and right from one clip.</p>')
    out.append('<p class="note">Angles as they look from one camera, and lengths in % of the trunk (hip to shoulder), because a phone video has no scale. '
               'These values are shown and compared with the athlete\'s own earlier clips, but never flagged: they were not checked against a motion-capture system. '
               'An arm angle from a phone video can be off by several degrees all the time. There is no single right value. A joint that is held still '
               'can show several degrees of movement, because the points tremble.</p>')
    return ''.join(out)
