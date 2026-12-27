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
Lifting: a repetition is one of at least 3 regular movements of alike size (hips, shoulders, or hands against the shoulders: the rule of
connectors/start_align.py). The first way is timed from 10 % to 90 % of its height, the second from 90 % back to 10 %, and what lies between is the pause
at the turning point; the joint movement is that of the whole repetition. A lift from the floor is counted at the top, because the bend to the bar looks like
a repetition. Values are the median over the repetitions.
Swimming: only the turn of the arm above the water (sport_form.py), here how even it is.

None of these values was compared with a motion-capture system, so they are shown and compared, never flagged. The limits in this file
(5 cycles, 3 repetitions, sizes) were chosen before any real video was seen.
"""
from __future__ import annotations

import re

import numpy as np

from . import render
from .adapter_base import KIND_BY_METRIC
from .baseline import MetricConfig
from .render import esc

VERSION = 'atlas-body-motion/1'  # a clip that went in by itself is measured again when this changes (connectors/autofile.py)
MIN_SEEN_S, MIN_CYCLES, MIN_REPS = 3.0, 5, 3
STRIDE_S = (0.45, 1.0)          # 120 to 267 steps per minute
PEDAL_S = (0.4, 1.5)            # 40 to 150 turns per minute
SWING, THIGH = 8.0, 12.0        # degrees between two turning points that count as a movement
MOVES = 20.0                    # degrees both arms must move before left and right are compared
POINTS = {'elbow': ('shoulder', 'elbow', 'wrist'), 'hand': ('shoulder', 'wrist'), 'trunk': ('shoulder', 'hip'), 'lean': ('shoulder', 'hip'),
          'thigh': ('hip', 'knee'), 'knee': ('hip', 'knee', 'ankle')}
FROM_FLOOR = re.compile(r'(?<!romanian_)(?<!stiff_leg_)(?<!stiff_legged_)deadlift|clean|snatch')
OBLIQUE = 0.4                   # shoulders this far apart (of the trunk length): more than about 30 degrees off a true side view
SIDES = ('left', 'right')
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
        ('arm_lr_diff_pct', ARMS, 'Arm swing, left minus right', '%'),
        ('trunk_sway_deg', TRUNK, 'Trunk rocking per stride', 'deg'),
        ('shoulder_bounce_pct', TRUNK, 'Shoulder up and down per stride', '% trunk length'),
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
        ('arm_upper_range_deg', ARMS, 'Upper arm movement per repetition', 'deg'),
        ('arm_hand_travel_pct', ARMS, 'Hand up and down per repetition', '% trunk length'),
        ('arm_hand_drift_pct', ARMS, 'Hand forward and back per repetition', '% trunk length'),
        ('arm_lr_diff_pct', ARMS, 'Elbow movement, left minus right', '%'),
        ('reps', TRUNK, 'Repetitions seen', ''),
        ('rep_down_s', TRUNK, 'Way down, time per repetition', 's'),
        ('rep_up_s', TRUNK, 'Way up, time per repetition', 's'),
        ('rep_turn_s', TRUNK, 'At the turning point, time per repetition', 's'),
        ('rep_size_cv_pct', TRUNK, 'Size of the movement, difference between repetitions (CV)', '%'),
        ('trunk_range_deg', TRUNK, 'Trunk movement per repetition', 'deg'),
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
            keep = (u >= seen[0]) & (u <= seen[-1]) & (seen[i] - seen[i - 1] <= 0.15 + 1.5 / fps)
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
        s[f'arm_way_{side}'] = _through(s[f'swing_{side}'])
        s[f'hip_way_{side}'] = _through(gait._ang(knee - hip, d) - gait._ang(down, d))
    return s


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


def _reps(t, p, s, trunk, floor):
    """-> ([(six moments of _phases)], 'down' or 'up' for the first half, other groups in the clip) or None."""
    from .connectors.start_align import REP_S, REP_SIZE, _alike, _peaks, _smooth
    fs, best, groups = 1 / (t[1] - t[0]), None, []
    height = lambda k: p[f'{_clearer(s, "trunk")}_{k}'][:, 1]  # noqa: E731
    for y in (height('hip'), height('shoulder'), s[f'hand_{_clearer(s, "hand")}']):
        if np.isfinite(y).sum() < MIN_SEEN_S * fs:
            continue
        y, mine = _smooth(y / trunk, fs, 2.0), None
        for z, first in ((-y, 'up'),) if floor else ((y, 'down'), (-y, 'up')):     # a squat turns at the bottom, a press at the top
            for g in _alike(t, z, _peaks(z, REP_SIZE, REP_S[0] * fs)):
                reps = _phases(z, g, int(4 * fs))
                if len(reps) < MIN_REPS:
                    continue
                groups.append((reps[0][0], reps[-1][3]))
                if mine is None or len(reps) > len(mine[0]) or len(reps) == len(mine[0]) and reps[0][0] < mine[0][0][0]:
                    mine = (reps, first)
        if mine and (best is None or len(mine[0]) > len(best[0]) + 1):          # hips first: hands that also move must be clearly better
            best = mine
    if best is None:
        return None
    a, b = best[0][0][0], best[0][-1][3]
    return *best, any(x > b or y < a for x, y in groups)


def _phases(z, turns, reach):
    """[(10 % out, 90 % out, 90 % back, 10 % back, from, to)]: the first four for the times, from and to where the movement comes to rest, for how
    far the joints move (the last 10 % of the way up from a squat is a quarter of the knee angle). A repetition that the tracking lost halfway is left out."""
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
            out.append(tuple(int(x) for x in (k - a10, k - a90, k + b90, k + b10, k - a0, k + b0)))
    return out


# ------------------------------------------------------------------ one clip
def measure(track: dict, sport: str, lift: str | None = None) -> dict:
    """lift: the name of the lift, when it is known (the condition of the clip).
    -> {'sport', 'values': {metric id: value or None}, 'parts', 'sides', 'reps', 'series', 'notes', 'any'}"""
    out = {'sport': sport, 'values': {metric_id(sport, k): None for k, *_ in KEYS[sport]}, 'parts': [], 'sides': [], 'reps': [], 'series': {}, 'notes': [], 'any': False}
    t, p = _points(track)
    if t is None:
        return out
    fps, d = float(track['fps']), _facing(p)
    s = _signals(p, d or 1, track)
    for part, name in (('Arm: shoulder, elbow, wrist', 'elbow'), ('Trunk: shoulder, hip', 'trunk'), ('Thigh: hip, knee', 'thigh'),
                       ('Leg: hip, knee, ankle', 'knee'), ('Foot: ankle, heel, toe', 'ankle')):
        for side in SIDES:
            out['parts'].append({'part': part, 'side': side, 'seen_pct': round(100 * float(np.isfinite(s[f'{name}_{side}']).mean()))})
    if sport == 'swimming':
        out['parts'] = [x for x in out['parts'] if x['part'].startswith('Arm')]
        return out                                                             # the arm cycle is read by sport_form.swim_stroke, which knows the water
    v, sides = {}, {side: {} for side in SIDES}
    trunk = float(np.nanmedian(length)) if np.isfinite(length := np.linalg.norm(p[f'{(near := _clearer(s, "trunk"))}_shoulder'] - p[f'{near}_hip'], axis=1)).any() else np.nan
    if sport == 'weightlifting':
        _lift(out, v, sides, t, p, s, trunk, near, re.sub(r'[^a-z0-9]+', '_', (lift or '').lower()))
    else:
        _rhythm(out, v, sides, fps, p, s, trunk, near, sport, d)
    filled = lambda x, is_arm: sum(k.startswith('arm_') == is_arm and val is not None for k, val in sides[x].items())  # noqa: E731
    arm, leg = (max(SIDES, key=lambda x: (filled(x, is_arm), x == _clearer(s, name))) for name, is_arm in (('elbow', True), ('thigh', False)))
    for side in SIDES:
        v |= {k: val for k, val in sides[side].items() if side == (arm if k.startswith('arm_') else leg)}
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
    return out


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
    clocks = []
    for side in SIDES:
        w = _cycles(s[f'thigh_{side}'], fps, period, THIGH)
        x = sides[side]
        x['thigh_range_deg'] = med(_per(w, s[f'thigh_{side}']))
        x['knee_range_deg'], x['ankle_range_deg'] = med(_per(w, s[f'knee_{side}'])), med(_per(w, s[f'ankle_{side}']))
        clocks.append(w)
        if run:
            x['knee_swing_deg'] = med(_per(w, s[f'knee_{side}'], of=np.max))
            a = _cycles(s[f'swing_{side}'], fps, period, SWING)
            size = _per(a, s[f'swing_{side}'])
            x |= {'arm_swing_deg': med(size), 'arm_swing_cv_pct': _cv(size, MIN_CYCLES), 'arm_elbow_deg': med(_per(a, s[f'elbow_{side}'], of=np.mean)),
                  'arm_elbow_range_deg': med(_per(a, s[f'elbow_{side}'])), 'arm_rate_cpm': 60 / med([(j - i) / fps for i, j in a]) if len(a) >= MIN_CYCLES else None,
                  'arm_back_deg': med(_per(a, s[f'swing_{side}'], of=lambda y: -np.min(y))) if d else None}
            clocks.append(a)
        else:
            x['cadence_rpm'] = 60 / med([(j - i) / fps for i, j in w]) if len(w) >= MIN_CYCLES else None
            for key, name in (('arm_elbow_deg', 'elbow'), ('arm_reach_deg', 'upper')):
                y = s[f'{name}_{side}']
                x[key] = float(np.nanmedian(y)) if np.isfinite(y).sum() >= MIN_SEEN_S * fps else None
    clock = max(clocks, key=len)                                               # the trunk has no turning points of its own: it is read per stride
    v['trunk_sway_deg'] = med(_per(clock, s[f'trunk_{near}']))
    v['shoulder_bounce_pct'] = med([100 * y / trunk for y in _per(clock, p[f'{near}_shoulder'][:, 1], of=_level)])
    if run:
        v['arm_lr_diff_pct'] = _lr(sides, 'arm_swing_deg')
    else:
        v['hip_bounce_pct'] = med([100 * y / trunk for y in _per(clock, p[f'{near}_hip'][:, 1], of=_level)])
        if np.isfinite(lean := s[f'lean_{near}']).sum() >= MIN_SEEN_S * fps:
            v['trunk_lean_deg'] = float(np.nanmedian(lean))
    out['notes'].append(f'{len(clock)} {"strides" if run else "pedal turns"} could be told apart in the best followed part of the body.' if len(clock) >= MIN_CYCLES else
                        f'Fewer than {MIN_CYCLES} {"arm swings or strides" if run else "pedal turns"} in a row could be told apart, so nothing is reported per {"stride" if run else "turn"}.')


def _lift(out, v, sides, t, p, s, trunk, near, lift):
    got = _reps(t, p, s, trunk, FROM_FLOOR.search(lift)) if trunk > 0 else None
    if got is None:
        out['notes'].append('No three repetitions of alike size were found, so nothing is reported per repetition.')
        return
    reps, first, more = got
    w = [x[4:] for x in reps]
    med = lambda xs: _median(xs, MIN_REPS)  # noqa: E731
    for side in SIDES:
        x, wr = sides[side], p[f'{side}_wrist']
        x |= {'arm_elbow_max_deg': med(_per(w, s[f'elbow_{side}'], of=np.max)), 'arm_elbow_range_deg': med(_per(w, s[f'elbow_{side}'])),
              'arm_upper_range_deg': med(_per(w, s[f'arm_way_{side}'])), 'arm_hand_travel_pct': med([100 * y / trunk for y in _per(w, wr[:, 1])]),
              'arm_hand_drift_pct': med([100 * y / trunk for y in _per(w, wr[:, 0])]), 'hip_range_deg': med(_per(w, s[f'hip_way_{side}'])),
              'knee_range_deg': med(_per(w, s[f'knee_{side}'])), 'ankle_range_deg': med(_per(w, s[f'ankle_{side}']))}
    out_s, turn_s, back_s = ([float(t[x[i + 1]] - t[x[i]]) for x in reps] for i in range(3))
    down, up = (out_s, back_s) if first == 'down' else (back_s, out_s)
    v |= {'reps': float(len(reps)), 'rep_down_s': med(down), 'rep_up_s': med(up), 'rep_turn_s': med(turn_s), 'trunk_range_deg': med(_per(w, s[f'trunk_{near}'])),
          'arm_lr_diff_pct': _lr(sides, 'arm_elbow_range_deg')}
    way = {k: _per(w, y) for k, y in (('hip', p[f'{near}_hip'][:, 1]), ('shoulder', p[f'{near}_shoulder'][:, 1]), ('hand', p[f'{_clearer(s, "hand")}_wrist'][:, 1]))}
    v['rep_size_cv_pct'] = _cv(max(way.values(), key=lambda xs: _median(xs, MIN_REPS) or 0), MIN_REPS)
    e, k = (_clearer(s, n) for n in ('elbow', 'thigh'))
    for i, (a, *_) in enumerate(reps):
        one = lambda y: next(iter(_per([w[i]], y)), None)  # noqa: B023, E731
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
    for group in (ARMS, TRUNK, LEGS):
        keys = [k for k in KEYS[sport] if k[1] == group]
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
            [[str(r['n']), _one(r['start_s']), _one(r['down_s']), _one(r['turn_s']), _one(r['up_s']), *(_one(r[k]) if r[k] is not None else 'not seen' for k in ('elbow', 'upper', 'trunk', 'hip', 'knee'))]
             for r in body['reps']]) + '<p class="note">Degrees: how far the joint moved in that repetition.</p>')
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
    out.append('<p class="note">Angles as they look from one camera, and lengths in % of the trunk (hip to shoulder), because a phone video has no scale. '
               'These values are shown and compared with the athlete\'s own earlier clips, but never flagged: they were not checked against a motion-capture system. '
               'An arm angle from a phone video can be off by several degrees all the time. There is no single right value. A joint that is held still '
               'can show several degrees of movement, because the points tremble.</p>')
    return ''.join(out)
