"""When does the exercise start, in the video and in the watch recording? (owner 2026-12-27: "analyzes the video that sees when the
activity starts on garmin vs when i start exercising")

The phone and the watch are never started at the same moment, and the athlete walks, sets up and rests before the first step or
repetition. The start of the exercise is the one moment both have. With it:

    watch_ms = video_ms + gap_ms        gap_ms = start on the watch - start in the video

Everything here is in seconds of the two recordings. The time of day is not used (owner 2026-12-27: "dont make the video recordings based
on the time, make them based on seconds"): a watch can be hours off.

Video (body points of MediaPipe, sampled about 15 times a second):
- running: the first step of a run of steps at 130 to 240 per minute that lasts 5 s or longer. Walking to the treadmill is slower.
- weight training: the first of at least three repeated movements of alike size (hips, shoulders or hands).
Watch:
- running: the same 130 steps per minute in the cadence, or, without cadence, the speed. It lags by some seconds (LAG_MS).
- weight training: nothing usable. Heart rate rises late, so it is never read as a start. The rule for a lift is therefore an agreement with
  the athlete: press start on the watch as the first repetition begins. Second 0 of the watch is then the first repetition in the video.
  It is shown as assumed, never as measured, and only when the watch recording is not much longer than the set.

A gap counts as aligned only when each recording has one clear start and the stop of the run, where both have it, gives the same gap.
Everything else is a suggestion for a person. The limits below were chosen before any real video was seen; they are not validated.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .. import bar_motion
from ..adapter_base import AdapterInputError

VERSION = 'atlas-start/9'       # 9: a movement of the bar that is hardly seen does not count alone; 8: a lift is also counted from the movement of the bar (bar_motion.py); a repetition after a longer rest under the bar belongs to the set; 7: a clip without a start is read again by the main tracker (RF-DETR), setting up is not the first repetition, and hands hidden at the shoulders do not hide a press; 5: somebody small in the background is no longer taken for the athlete (pose_looks.py)
RUN_SPM = (130.0, 240.0)
MIN_RUN_S, JOIN_S, EDGE_S = 5.0, 3.0, 1.0
SAMPLE_FPS, MAX_READ_S = 15.0, 300.0
SECOND_FPS, SECOND_READ_S = {'running': 12.0, 'strength': 8.0}, 150.0     # the main tracker is slow: about 0.2 s for a picture
STEP_SIZE, BOUNCE_SIZE, REP_SIZE = 0.15, 0.05, 0.35      # of the trunk length
REP_S, MIN_REPS = (0.8, 8.0), 3
PAUSE_S, SAME_WAY = 20.0, 0.15    # the longest rest inside a set, and how alike the repetition after it must be, as a part of the movement
SAME_START_S = 3.0              # the bar and the body tracker mean the same set when their starts are this close, or they overlap and count the same
MAYBE_FIRST = 'A movement before the first repetition may be one more, or the weight being picked up.'
TOO_SMALL = 'A repeated movement can be seen, but the athlete is too small in the picture to count it.'
NOT_THE_SAME = 'The bar and the body tracker do not show the same set.'
LYING = 0.4                      # height of the trunk in the picture against its length: below this it lies (a bench press); bent over for a row it is above
TURN = 0.1                      # of the trunk length: what is seen of the way to a turning point when the rest is hidden
HOLE_S, HOLE_PICTURES = 0.3, 6   # longest time without a point that is bridged, in seconds and in pictures of a slower look
LAG_MS = 6000.0                 # allowed for how late a watch shows a change of pace (users report about 6 s); an allowance, not measured here
AGREE_MS = 5000.0               # start and stop may give gaps this far apart, for a short run at most a quarter of it
OTHER_S = 2.0                   # another run this long means it is not clear which one both recordings have
PAUSE_MS = 10_000.0             # no samples for longer than this is a pause of the watch
MIN_SPEED = 1.5                 # m/s, only without cadence
REST_S = 60.0                   # a watch recording this much longer than the set did not start with the first repetition
KINDS = {'running': 'running', 'strength': 'strength'}
SEEN = ('found', 'unsure')


def _none(why: str) -> dict:
    return {'state': 'none', 'start_s': None, 'end_s': None, 'count': None, 'several': False, 'why': why}


# ---------------------------------------------------------------- video
def read_any(path) -> dict:
    """A clip that no workout names: what does it show? -> the answer of read with 'kind': 'running' | 'strength' | None. Running only when the hips or shoulders bounce at the pace of
    running steps for 5 s: turning pedals moves the feet at such a pace too, but not the body. Cycling and swimming are not told apart from nothing: kind None."""
    from .. import gait
    track = gait.video_landmarks(path, max_seconds=MAX_READ_S, sample_fps=SAMPLE_FPS, scout=True)
    kind = shown(track)
    if kind is None:
        try:
            second = gait.main_track(path, max_seconds=SECOND_READ_S, sample_fps=SECOND_FPS['running'])
        except AdapterInputError:
            second = None
        kind = second and shown(second)
    if kind is None:
        return _none('Neither running nor a repeated lift was found, and no workout says what this is.') | {'kind': None, 'version': VERSION}
    return read(path, kind, track) | {'kind': kind}


def shown(track: dict) -> str | None:
    """'running', 'strength' or None: what the movement in a track is."""
    t, p = _points(track)
    if t is None:
        return None
    if _running(t, p, bounce=True):
        return 'running'
    got = _lifting(t, p)
    return 'strength' if got and not got[3] else None


def _bar(path) -> dict:
    """The set as the bar shows it, for a lift that begins down and for one that begins up: which of them it is, the name of the workout says, and that can come or change later (with_lift)."""
    try:
        c = bar_motion.curve(Path(path), max_seconds=MAX_READ_S)
    except (AdapterInputError, OSError):
        return {}
    out = {}
    for way in ('down', 'up'):
        got = bar_motion.steady(c, way)
        if got:
            out[way] = {'start_s': round(got['reps'][0][0], 1), 'end_s': round(got['moments'][-1][5], 1), 'count': len(got['reps']), 'alone': got['alone'], 'weak': got['weak'], 'maybe_s': got['maybe_s'], 'last': got['last'], 'read_s': round(float(c['t'][-1]), 1)}
    return out


def with_lift(video: dict | None, lift: str | None) -> dict | None:
    """The answer of read, once the lift is known. The set that the bar shows comes before what the body tracker saw, but it is certain only when the body was seen moving then too, or in a longer set:
    in a clip of minutes something else can go up and down three times. Where the body tracker is certain of another set, nothing is, and the one with more repetitions is measured."""
    got = ((video or {}).get('bar') or {}).get(bar_motion.way_of(lift) or '')
    if not got:
        return video
    start, body = video.get('start_s'), video.get('state')
    meets = start is not None and start < got['end_s'] and (video.get('end_s') or math.inf) > got['start_s']
    settled = meets and video.get('count') == got['count']                     # the body went through the same set
    if got.get('weak') and not settled:                                        # too small in the picture to be counted from the movement alone
        return video if start is not None else video | {'state': 'unsure', 'start_s': got['start_s'], 'end_s': None, 'count': None, 'why': TOO_SMALL}
    same = settled or meets and abs(start - got['start_s']) <= SAME_START_S
    if body == 'found' and not same and (video.get('count') or 0) > got['count']:
        return video | {'state': 'unsure', 'why': NOT_THE_SAME}
    why = NOT_THE_SAME if body == 'found' and not same else None if meets or got['count'] > bar_motion.MIN_REPS else 'Only the bar shows three repetitions; the body could not be followed there.'
    why = why if got['alone'] else 'The video shows more than one group of repeated movements, such as a warm-up.'
    before = got.get('maybe_s')                                                # the first or the last movement may be picking the weight up or putting it away
    if not settled and before is not None:
        why = MAYBE_FIRST
    if got['start_s'] < EDGE_S:
        why = 'The exercise is already going on when the video begins.'
    return video | {'state': 'unsure' if why else 'found', 'start_s': got['start_s'], 'end_s': got['end_s'] if got['end_s'] < got['read_s'] - EDGE_S else None, 'read_s': max(got['read_s'], video.get('read_s') or 0),
                    'count': got['count'] if settled or before is None and not got.get('last') else None, 'several': not got['alone'], 'why': why} | (
        {} if before is None else {'look_from_s': round(before, 1)})           # whoever measures the set must see that movement too, or it looks certain


def read(path, kind: str, track: dict | None = None) -> dict:
    """The start of the exercise in a video file."""
    got = _read(path, kind, track)
    return got | {'bar': _bar(path)} if kind == 'strength' else got


def _read(path, kind: str, track: dict | None = None) -> dict:
    """The start of the exercise in a video file. Unless the quick look is certain, the slower main tracker looks once more and its answer counts: it also keeps the hands
    and hips when a plate hides a part, and it does not take setting up the rack for repetitions as easily."""
    from .. import gait
    track = track or gait.video_landmarks(path, max_seconds=MAX_READ_S, sample_fps=SAMPLE_FPS, scout=True)
    length = track['video'].get('duration_s') or float(track['t'][-1])
    got = in_video(track, kind, length) | {'read_s': round(float(track['t'][-1]), 1), 'version': VERSION}
    if got['state'] == 'found':
        return got
    try:
        second = gait.main_track(path, max_seconds=SECOND_READ_S, sample_fps=SECOND_FPS[kind])
    except AdapterInputError:                                                  # it stopped: what the quick look saw still counts
        second = None
    again = in_video(second, kind, length) if second else got
    if length > SECOND_READ_S + 1:                                             # it did not see the whole clip
        if got['state'] == 'unsure':
            return got
        if again['state'] == 'found':
            again |= {'state': 'unsure', 'why': f'Only the first {SECOND_READ_S:.0f} seconds were looked at closely.'}
    return again | {'read_s': round(float(second['t'][-1]), 1), 'version': VERSION} if again['state'] in SEEN else got


def in_video(track: dict, kind: str, length_s: float, way: str | None = None) -> dict:
    """track: t (s), xy {point: (n, 2) picture coordinates, y down}, vis {point: 0..1}. -> {state, start_s, end_s, count, why}
    state: found | unsure (why says what is missing) | none. end_s is None when the clip stops first."""
    t, p = _points(track)
    if t is None:
        return _none('Too little of the body is visible in the video.')
    got = _running(t, p) if kind == 'running' else _lifting(t, p, way)
    if got is None:
        return _none('No steady running steps of at least 5 seconds were found.' if kind == 'running' else 'No three repeated movements were found.')
    start, end, count, more, *hidden = got
    why = None
    if more:
        why = 'The video shows more than one run.' if kind == 'running' else 'The video shows more than one group of repeated movements, such as a warm-up.'
    elif start < t[0] + EDGE_S:
        why = 'The exercise is already going on when the video begins.'
    elif np.isfinite(p['hip'][(t >= start - 1.5) & (t < start)]).mean() < 0.7:
        why = 'The body is not visible just before the exercise starts.'
    elif any(hidden):
        why = 'The moving part, such as the hands in front of the shoulders, is hidden during a part of the repetitions or just before them.'
    return {'state': 'unsure' if why else 'found', 'start_s': round(float(start), 1), 'end_s': round(float(end), 1) if end < min(length_s, t[-1]) - EDGE_S else None,
            'count': int(count), 'several': bool(more), 'why': why}


def _points(track):
    """Heights on an even clock, in trunk lengths, down is positive. A hole up to HOLE_S or HOLE_PICTURES is bridged: at the bottom of a squat in the dark the body is lost for a moment, and a bridge makes that turning point flatter, never higher."""
    t = np.asarray(track['t'], float)
    if len(t) < 20 or t[-1] - t[0] < 3:
        return None, None
    fs = min(SAMPLE_FPS, 1 / float(np.median(np.diff(t))))
    hole = max(HOLE_S, HOLE_PICTURES / fs)
    u = np.arange(t[0], t[-1], 1 / fs)

    def height(*names, c=1):
        both = []
        for n in names:
            y = np.where(np.asarray(track['vis'][n]) >= 0.5, np.asarray(track['xy'][n], float)[:, c], np.nan)
            ok = np.isfinite(y)
            if ok.sum() < 10:
                both.append(np.full(len(u), np.nan))
                continue
            v = np.interp(u, t[ok], y[ok], left=np.nan, right=np.nan)
            i = np.searchsorted(t[ok], u).clip(1, ok.sum() - 1)
            v[(t[ok][i] - t[ok][i - 1]) > hole] = np.nan
            both.append(v)
        return both
    sides = {k: height(f'left_{k}', f'right_{k}') for k in ('ankle', 'hip', 'shoulder', 'wrist')}
    mid = {k: _mean(v) for k, v in sides.items()}
    elbows = height('left_elbow', 'right_elbow') if 'left_elbow' in track['xy'] and 'right_elbow' in track['xy'] else [np.full(len(u), np.nan)] * 2
    mid['elbow'] = max(elbows, key=lambda y: np.isfinite(y).sum())                      # of one arm: the far one comes and goes behind the body
    trunk = np.abs(mid['hip'] - mid['shoulder'])
    long = np.hypot(trunk, _mean(height('left_hip', 'right_hip', c=0)) - _mean(height('left_shoulder', 'right_shoulder', c=0)))
    lying = bool(np.isfinite(trunk).any() and np.nanmedian(trunk) < LYING * np.nanmedian(long))      # on a bench: its height says nothing about its size
    trunk = long if lying else trunk
    if np.isfinite(trunk).sum() < 3 * fs:
        return None, None
    half = int(4 * fs)                                   # bending forward shortens the trunk in the picture, so the longer values nearby count
    size = np.array([np.nanpercentile(w, 75) if np.isfinite(w := trunk[max(0, i - half):i + half + 1]).any() else np.nan for i in range(len(u))])
    size[~(size > 1e-6)] = np.nan
    return u, {**mid, 'size': size, 'lying': lying, 'feet': (sides['ankle'][0] - sides['ankle'][1]) / size}


def _mean(pair):
    a, b = pair
    return np.where(np.isfinite(a) & np.isfinite(b), (a + b) / 2, np.where(np.isfinite(a), a, b))


def _smooth(y, fs, cut):
    """Zero-lag low-pass over each unbroken stretch; the holes stay holes."""
    from scipy.signal import butter, filtfilt
    out, ok = np.full(len(y), np.nan), np.isfinite(y)
    b, a = butter(2, min(cut, 0.45 * fs) / (fs / 2))
    for i, j in _stretches(ok):
        if j - i > 12:
            out[i:j] = filtfilt(b, a, y[i:j])
    return out


def _stretches(ok) -> list[tuple[int, int]]:
    e = np.flatnonzero(np.diff(np.r_[0, np.asarray(ok, int), 0]))
    return list(zip(e[::2], e[1::2]))


def _peaks(y, size, apart) -> np.ndarray:
    from scipy.signal import find_peaks
    out = []
    for i, j in _stretches(np.isfinite(y)):
        out += [i + k for k in find_peaks(y[i:j], prominence=size, distance=max(1, int(apart)))[0]]
    return np.array(out, int)


def _running(t, p, bounce=False):
    """bounce: only what the hips and shoulders show."""
    fs = 1 / (t[1] - t[0])
    level = lambda y: y - np.convolve(np.nan_to_num(y, nan=np.nanmedian(y)), np.ones(k := int(fs) | 1) / k, 'same')  # noqa: E731
    best, size = None, p['size']
    # the feet against each other (each turn is a step), then the bounce of the hips and of the shoulders (each low point is a step)
    for y, least, turns in ((p['feet'], STEP_SIZE, True), (level(p['hip']) / size, BOUNCE_SIZE, False), (level(p['shoulder']) / size, BOUNCE_SIZE, False))[bounce:]:
        if np.isfinite(y).sum() < MIN_RUN_S * fs:
            continue
        y = _smooth(level(y), fs, 5.0)
        k = _peaks(y, least, 0.2 * fs)
        steps = t[np.sort(np.r_[k, _peaks(-y, least, 0.2 * fs)]).astype(int)] if turns else t[k]
        run = _steady(steps)
        if run and (best is None or run[2] > 1.5 * best[2]):     # the feet come first; another signal must be clearly better
            best = run
    return best


def _steady(steps):
    """The longest run of steps at running pace. -> (first, last, number of steps, is there another run) or None."""
    pace = (steps[2:] - steps[:-2]) / 2                 # over two steps: left and right are rarely even, and a picture is 0.07 s
    runs = []
    for i, j in _stretches((pace >= 60 / RUN_SPM[1] - 0.02) & (pace <= 60 / RUN_SPM[0] + 0.01)):
        if j - i < 4:
            continue
        a, b, n = steps[i], steps[j + 1], j - i + 2
        if runs and a - runs[-1][1] <= JOIN_S:
            last = runs.pop()
            a, n = last[0], n + last[2]
        runs.append((a, b, n))
    best = max((r for r in runs if r[1] - r[0] >= MIN_RUN_S), key=lambda r: r[1] - r[0], default=None)
    return best and (*best, any(r is not best and r[1] - r[0] >= OTHER_S for r in runs))


def _lifting(t, p, way=None):
    fs, best, groups = 1 / (t[1] - t[0]), None, []
    size = np.nanmedian(p['size'])                       # one size for the clip: a lift is done on one spot
    by = None
    for name, y in (('hip', p['hip'] / size), ('shoulder', p['shoulder'] / size), ('wrist', (p['wrist'] - p['shoulder']) / size), ('elbow', (p['elbow'] - p['shoulder']) / size)):
        # the elbow is for hands below the picture, as in a row. It also moves while the bar is loaded or held on the back, so it says nothing once the hips do, and must find many more otherwise
        # lying down the hips and shoulders stay where they are: when they move, the athlete is still getting onto the bench, or the tracker jumps
        if np.isfinite(y).sum() < 3 * fs or name == 'elbow' and by == 'hip' or p['lying'] and name in ('hip', 'shoulder'):
            continue
        s, mine, here = _smooth(y, fs, 2.0), None, []
        for z in {'down': (s,), 'up': (-s,)}.get(way, (s, -s)):      # a squat turns at the bottom, a press at the top
            (k, partly), usual = _turns(z, REP_SIZE, REP_S[0] * fs), np.nanmedian(z)
            for g in _alike(t, z, k):
                g = _without_set_up(t, g)
                n = len(g)
                if n < MIN_REPS or way is None and _is_rest(z, g, usual):
                    continue
                a = _leaves(z, g[0], int(4 * fs))
                back = _leaves(z[::-1], len(z) - 1 - g[-1], int(4 * fs))
                got = (t[a], t[len(z) - 1 - back], n, bool(partly & set(g)) or a > 0 and not np.isfinite(z[a - 1]))
                here.append(got)
                if mine is None or n > mine[2] or (n == mine[2] and got[0] < mine[0]):
                    mine = got
        if mine and (best is None or mine[2] > best[2] * (1.5 if name == 'elbow' else 1) + 1):         # hips and shoulders first, as in body_motion._reps_of: hands that also move must be clearly better
            best, by = mine, name
        elif name == 'elbow':
            continue
        groups += here
    return best and (*best[:3], any(g[0] > best[1] or g[1] < best[0] for g in groups), best[3])


def _alike(t, z, k):
    """Groups of at least MIN_REPS turning points at a regular pace and of alike height, with those that follow after a longer rest under the bar."""
    out, g = [], []
    for i in k:
        if g and not (REP_S[0] <= t[i] - t[g[-1]] <= REP_S[1]
                      and (len(g) < 2 or 1 / 2.5 <= (t[i] - t[g[-1]]) / float(np.median(np.diff(t[g]))) <= 2.5) and abs(z[i] - np.median(z[g])) <= 0.5):
            out.append(g)
            g = []
        g.append(i)
    return _after_a_rest(t, z, [*out, g])


def _after_a_rest(t, z, groups):
    """Before a hard repetition the athlete stands still for some seconds longer. A group of three or more goes on after such a rest when the body was seen all the time, stayed where it
    is between two repetitions, and then goes exactly as far as before: putting the bar away or picking something up does not."""
    done = []
    for g in groups:
        last = done[-1] if done else []
        if len(last) >= MIN_REPS and REP_S[1] < t[g[0]] - t[last[-1]] <= PAUSE_S:
            turn, rest = float(np.median(z[last])), float(np.median([np.nanmin(z[a:b + 1]) for a, b in zip(last, last[1:])]))
            near, between = SAME_WAY * (turn - rest), z[last[-1]:g[0] + 1]
            still = np.isfinite(between).all() and abs(float(between.min()) - rest) <= near and float(np.mean(between <= rest + near)) >= 0.4
            if still and all(abs(z[i] - turn) <= near for i in g):
                last += g
                continue
        done.append(list(g))
    return [x for x in done if len(x) >= MIN_REPS]


def _turns(z, size, apart) -> tuple[np.ndarray, set]:
    """_peaks for repetitions. Hands in front of the shoulders are often hidden before the first press and after the last one: where the view of the movement is cut off, the way on the
    other side of the turning point is enough. -> (all turning points, those seen from one side only: with one of them the answer is unsure)"""
    from scipy.signal import find_peaks
    out, partly = [], set()
    for i, j in _stretches(np.isfinite(z)):
        y = z[i:j]
        for k in find_peaks(y, prominence=TURN, distance=max(1, int(apart)))[0]:
            ways = []
            for side in (y[k::-1], y[k:]):
                higher = np.flatnonzero(side > y[k])
                ways.append((y[k] - side[:higher[0] if len(higher) else None].min(), not len(higher)))
            if all(way >= size or cut for way, cut in ways) and any(way >= size for way, _ in ways):
                out.append(i + k)
                if min(way for way, _ in ways) < size:
                    partly.add(i + k)
    return np.array(out, int), partly


def _without_set_up(t, g):
    """Taking the bar out of the rack also moves the body, some time before the first repetition: a first turning point that is further from the second than the pace of
    the others allows (_alike cannot know that pace yet) is not a repetition."""
    while len(g) >= MIN_REPS and t[g[1]] - t[g[0]] > 2.5 * float(np.median(np.diff(t[g[1:]]))):
        g = g[1:]
    return g


def _is_rest(z, g, usual):
    """Standing still between two squats is a turning point as well, but one at the usual height of the clip: it does not count, or setting up before the first squat would."""
    at = float(np.median(z[g]))
    return at - usual < 0.25 * (at - float(np.nanmin(z[g[0]:g[-1] + 1])))


def _leaves(z, peak, back):
    """The moment the movement towards this turning point begins: the last sample still within a tenth of the way."""
    lo = max(0, peak - back)
    w = z[lo:peak + 1]
    ok = np.isfinite(w)
    if not ok.all():
        lo, w = lo + int(np.flatnonzero(~ok)[-1]) + 1, w[int(np.flatnonzero(~ok)[-1]) + 1:]
    base = float(np.min(w))
    return lo + int(np.flatnonzero(w <= base + 0.1 * (w[-1] - base))[-1])


# ---------------------------------------------------------------- watch
def in_watch(kind: str, speed: tuple, cadence: tuple, length_s: float | None) -> dict:
    """speed, cadence: (ms after the start of the recording, values in m/s and per minute)."""
    if kind != 'running':
        return _none('For weight training the watch gives only heart rate, which rises late, so the start of the exercise cannot be read from it.') | {'silent': True}
    t, v = (np.asarray(x, float) for x in cadence)
    factor, by = _steps_factor(v), 'cadence'
    if factor:
        on = v * factor >= RUN_SPM[0]
    else:
        t, v = (np.asarray(x, float) for x in speed)
        by = 'speed'
        if not (v > 0).any():
            if factor is None and not (np.asarray(cadence[1], float) > 0).any():
                return _none('The watch recorded no cadence or speed for this workout.') | {'silent': True}
            return _none('The watch recorded no speed, and its cadence shows no clear running.')
        on = v >= max(MIN_SPEED, 0.6 * float(np.median(v[v > 0])))
    runs = []
    cuts = np.flatnonzero(np.diff(t) > PAUSE_MS) + 1
    for a, b in [(t[k[0]], t[k[-1]]) for i, j in _stretches(on) for k in np.split(np.arange(i, j), cuts[(cuts > i) & (cuts < j)] - i)]:
        if runs and a - runs[-1][1] <= 3000:
            a = runs.pop()[0]
        runs.append((a, b))
    runs = [r for r in runs if r[1] - r[0] >= OTHER_S * 1000]
    if not any(r[1] - r[0] >= MIN_RUN_S * 1000 for r in runs):
        return _none('The watch shows no steady running of at least 5 seconds.')
    a, b = max(runs, key=lambda r: r[1] - r[0])
    end = max(float(t[-1]), (length_s or 0) * 1000)
    why = 'The watch shows running from its first second, so its start is not in the recording.' if a <= 1000 * EDGE_S else \
        'The watch shows more than one stretch of running.' if len(runs) > 1 else None
    return {'state': 'unsure' if why else 'found', 'start_s': round(a / 1000, 1), 'end_s': round(b / 1000, 1) if b < end - 1500 else None, 'count': None, 'why': why, 'by': by}


def _steps_factor(v):
    """Strides of one leg or steps: the size of the running values tells which. Between the two: not usable."""
    if not (v > 0).any():
        return None
    top = float(np.percentile(v[v > 0], 95))              # a long walk before a short run must not decide it
    return 2 if 60 <= top <= 115 else 1 if 125 <= top <= 240 else None


# ---------------------------------------------------------------- both
def compare(video: dict, watch: dict, length_s: float | None = None) -> dict:
    """length_s: of the watch recording. -> {state: aligned | assumed | check | video_only | none, gap_ms, u_ms, reasons}"""
    out = {'state': 'none', 'gap_ms': None, 'u_ms': None, 'reasons': [x['why'] for x in (video, watch) if x['why']], 'version': VERSION}
    if video['state'] not in SEEN:
        return out
    if watch['state'] not in SEEN:
        last = video['end_s'] or video.get('read_s') or video['start_s']
        if watch.get('silent') and video['state'] == 'found' and length_s and -AGREE_MS / 1000 <= length_s - (last - video['start_s']) <= REST_S:
            return out | {'state': 'assumed', 'gap_ms': round(-video['start_s'] * 1000)}
        return out | {'state': 'video_only'}
    gap = (watch['start_s'] - video['start_s']) * 1000
    out.update(state='check', gap_ms=round(gap), u_ms=LAG_MS)
    if video['end_s'] is None or watch['end_s'] is None:
        out['reasons'].append('The end of the run is not in both recordings, so the start could not be checked against it.')
        # the run that a recording stopped in lasted at least until then, which must fit the other one
        least = [(end or 0) - x['start_s'] for x, end in ((video, video['end_s'] or video.get('read_s')), (watch, watch['end_s'] or length_s))]
        whole = [x['end_s'] and x['end_s'] - x['start_s'] for x in (video, watch)]
        stop = not any(b and not whole[1 - k] and least[1 - k] > b + AGREE_MS / 1000 for k, b in enumerate(whole))
        if not stop:
            out['reasons'].append('One recording shows running for longer than the whole run in the other.')
    else:
        off = abs((watch['end_s'] - video['end_s']) * 1000 - gap)
        shorter = 1000 * min(video['end_s'] - video['start_s'], watch['end_s'] - watch['start_s'])
        stop = off <= min(AGREE_MS, 0.25 * shorter)
        out['u_ms'] = max(LAG_MS, off)
        if not stop:
            out['reasons'].append(f'The run lasts {video["end_s"] - video["start_s"]:.0f} s in the video and {watch["end_s"] - watch["start_s"]:.0f} s on the watch.')
    if stop and video['state'] == watch['state'] == 'found':
        out['state'] = 'aligned'
    return out
