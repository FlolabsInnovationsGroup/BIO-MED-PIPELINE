"""How many repetitions, counted from the movement in the picture itself (owner 2026-12-28: "Make sure that the videos can be ready accurately!").

A big plate hides hands, elbows and, on a bench, half of the body. The body trackers then lose a set that anybody can count by eye, because the
bar, the plates and the body still go up and down together. This file reads only that: how far everything in the picture moves up or down from one
picture to the next (dense optical flow, OpenCV's calcOpticalFlowFarneback, Farneback 2003), added up over time. A repetition is one way out and back.

It gives the number and the times of the repetitions, never an angle or a distance: the unit has no meaning outside one clip. It does not know what
moves. So a set must be steady to count (steady() below), and people walking by, a hand-held phone or a clip without a lift give no answer.
The limits were chosen on drawn clips, on four sets the owner filmed on 2026-12-28, and on real gym sets with a known count (MM-Fit, see docs/VIDEO_PAIRING.md "Real footage").
"""
from __future__ import annotations

import hashlib
import json
import re

import numpy as np

from . import exercise_form
from .adapter_base import AdapterInputError

VERSION = 'atlas-bar/2'
FPS, LONG_PX, CELL = 10.0, 480, 16      # pictures a second that are compared, their longer side, and the size of the squares that are averaged
LEAST = 0.2                             # smallest way of a repetition (the middle one of a set), as pixels averaged over the whole picture; each single one is looked for from EVEN of it on
WEAK = 0.45                             # a set whose repetitions go less far than this is not seen well enough to be counted here alone: on real sets with a known count, 3 of 3 below it
                                        # were wrong (somebody far away with small dumbbells) and 23 of 24 above it right, the last one said "or one more"
STILL_PX = 0.5                          # from one picture to the next: slower is noise
MIN_REPS, REP_S, PAUSE_S = 3, (0.8, 9.0), 20.0
EVEN = 0.6                              # each way out and back is at least this part of the middle one, and at most as much longer
STANDS = 0.35                           # share of the time in which most of the picture may move at once: more is a phone that is carried
SAME_WAY, SAME_WAY_MORE, SAME_TIME = 0.25, 0.35, 1.75      # the ways themselves differ by at most this part (a set of only MIN_REPS has less to show for itself than a longer one), and take at most this many times as long
ODD = 0.2                               # in a long set one repetition in this many may be different: a hitch, or a flicker in the picture
CALM = 5                                # pictures in the running middle that takes such a flicker out
REST_S = 0.4                            # so long the bar stands still between leaving the rack and the first repetition
PARTS = (0.03, 0.05, 0.08, 0.12, 0.18, 0.27, 0.4, 0.6)      # of the whole range: smallest movement that is looked at, tried one after the other


def curve(path, *, start_s: float = 0.0, max_seconds: float = 300.0) -> dict | None:
    """{'t': seconds, 'z': how far everything has moved, down is positive, 'shaky': share of the time the whole picture moved}. None when nothing can be read."""
    import cv2

    from . import gait
    info = gait.probe_video(path)
    cap, last, t, z, shaky = gait._open_at(path, info, start_s), None, [], [], []
    try:
        for t_ms, img in gait._frames(cap, info, start_s, max_seconds, FPS):
            k = LONG_PX / max(img.shape[:2])
            img = cv2.cvtColor(cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            if last is not None:
                flow = cv2.calcOpticalFlowFarneback(last, img, None, 0.5, 3, 21, 3, 5, 1.1, 0)[..., 1]
                shaky.append(abs(float(np.median(flow))) > STILL_PX)
                cells = cv2.resize(flow - np.median(flow), (max(1, img.shape[1] // CELL), max(1, img.shape[0] // CELL)), interpolation=cv2.INTER_AREA)
                t.append(t_ms / 1000.0)
                z.append(float(np.where(np.abs(cells) > STILL_PX, cells, 0).mean()))
            last = img
    except cv2.error as exc:
        raise AdapterInputError('The movement in the video could not be read.') from exc
    finally:
        cap.release()
    return {'t': np.asarray(t), 'z': np.cumsum(z), 'shaky': float(np.mean(shaky))} if len(t) >= 3 * FPS else None


def of(path, params: dict) -> dict | None:
    """curve for the part of a clip that a report is about, kept next to the video. It never stops a report: without it the trackers count alone."""
    start, long = float(params.get('start_s') or 0), float(params.get('max_seconds') or 20)
    with open(path, 'rb') as fh:                                              # in blocks: a video can be large
        digest = hashlib.file_digest(fh, 'sha256').hexdigest()
    kept = path.with_name(f'.bar-{hashlib.sha256(f"{digest}|{start:g}|{long:g}|{VERSION}".encode()).hexdigest()[:16]}.json')
    if kept.is_file():
        c = json.loads(kept.read_text())
        return c and {**c, 't': np.asarray(c['t'], float), 'z': np.asarray(c['z'], float)}
    try:
        c = curve(path, start_s=start, max_seconds=long)
    except AdapterInputError:
        return None
    tmp = kept.with_suffix('.part')
    tmp.write_text(json.dumps(c and {**c, 't': c['t'].tolist(), 'z': c['z'].tolist()}))
    tmp.replace(kept)
    return c


def way_of(lift: str | None) -> str | None:
    """'down', 'up', or None for a lift whose way is not known: it is not counted here."""
    from .body_motion import FROM_FLOOR
    low = re.sub(r'[^a-z0-9]+', '_', (lift or '').lower())
    return 'up' if FROM_FLOOR.search(low) else exercise_form.GOES.get(exercise_form.find('weightlifting', low))


def steady(c: dict | None, first: str | None = None) -> dict | None:
    """The set in a curve. first: 'down' (squat, bench press), 'up' (press, row) or None when the lift is not known.
    -> {'reps': [(starts, turns, ends)], 'moments': [(10 % out, 90 % out, 90 % back, 10 % back, from, to)] as in body_motion._phases, 'first', 'alone': no other set that is half as large, 'maybe': the movement before the first one may be a repetition too, and 'maybe_s' when it began,
        'last': the last one may be the weight being put away,
        'weak': the movement is so small that the count holds only when the body tracker finds the same} or None."""
    if c is None or c['shaky'] > STANDS or np.ptp(c['z']) <= 0:
        return None
    c = {**c, 'z': _calm(c['z'])}
    sets = [(sum(size), reps, way, doubt) for way in ('down', 'up') if first in (None, way) for part in PARTS
            for reps, size, doubt in _sets(c['t'], c['z'] if way == 'down' else -c['z'], max(EVEN * LEAST, part * np.ptp(c['z'])))]
    if not sets:
        return None
    most, reps, way, doubt = max(sets, key=lambda x: x[0])
    a, b = reps[0][0], reps[-1][3]
    at = c['z'][np.searchsorted(c['t'], [r[:2] for r in reps])]
    weak = float(np.median(np.abs(at[:, 1] - at[:, 0]))) < WEAK
    other = any(total >= 0.5 * most and (r[0][0] >= b - 1 or r[-1][3] <= a + 1) for total, r, *_ in sets)
    return {'reps': [(r[0], (r[1] + r[2]) / 2, r[3]) for r in reps], 'moments': reps, 'first': way, 'alone': not other, 'maybe': doubt['before'] is not None, 'maybe_s': doubt['before'], 'last': doubt['last'], 'weak': weak}


def _calm(y):
    """The running middle of CALM pictures."""
    return np.median(np.lib.stride_tricks.sliding_window_view(np.pad(y, CALM // 2, mode='edge'), CALM), axis=1)


def _turns(y, least):
    """Highest and lowest points in turn, each at least `least` from the one before. -> [(index, is it a highest point)]"""
    out, lo, hi, up = [], 0, 0, None
    for i, v in enumerate(y):
        if v > y[hi]:
            hi = i
        if v < y[lo]:
            lo = i
        if up is not False and y[hi] - v >= least:              # it went up to hi and is on the way down
            out.append((hi, True))
            up, lo, hi = False, i, i
        elif up is not True and v - y[lo] >= least:
            out.append((lo, False))
            up, lo, hi = True, i, i
    return out + ([(hi, True)] if up else [(lo, False)] if up is False else [])


def _sets(t, y, least):
    """Runs of at least MIN_REPS ways out and back, alike in size, at a possible pace. -> [([(starts, turns, ends)], [size of each], what is not sure: {'before': when a movement began that may be one more, or None, 'last': may the last one be the weight being put away})]"""
    k = _turns(y, least)
    one = [(a, b, c) for (a, _), (b, top), (c, _) in zip(k, k[1:], k[2:]) if top]
    out, i = [], 0
    while i < len(one):
        j = i + 1
        while j < len(one) and _pace(t, one[j - 1], one[j]) and _alike(y, one[i:j + 1]):
            j += 1
        if j - i >= MIN_REPS - 1:
            mid = _middle(y, one[i:j])
            # Taking the bar out of the rack goes straight over into the first way out, and putting it away into the last way back. Such a repetition counts when the movement rests in between.
            before = i > 0 and _pace(t, one[i - 1], one[i]) and _ends_at_rest(t, y, one[i - 1], mid, out=True)
            # Without that rest the picture cannot tell. At the end it is most often a repetition from whose top the weight goes straight to the floor, so it counts, and at the start most often
            # somebody who picks the bar up and bends down with it, so it does not. Either way it is said, and the number holds only when the body tracker finds the same.
            follows = j < len(one) and _pace(t, one[j - 1], one[j])
            rests = follows and _ends_at_rest(t, y, one[j], mid, out=False)
            after = rests or follows and _goes_over(y, one[j], mid, out=False)
            maybe = not before and i > 0 and _pace(t, one[i - 1], one[i]) and _goes_over(y, one[i - 1], mid, out=True)
            run = one[i - bool(before):j + bool(after)]
            times = [_edges(t, y, *x, *mid) for x in run]
            if len(run) >= MIN_REPS and max(mid) >= LEAST and all(REP_S[0] <= e - s <= REP_S[1] for s, _, _, e, *_ in times) and _one_exercise(t, y, times):
                out.append((times, [min(y[b] - y[a], mid[0]) for a, b, _ in run], {'before': _leaves(t, y, *one[i - 1][:2]) if maybe else None, 'last': bool(after and not rests)}))
        i = max(i + 1, j - 1)
    return out


def _one_exercise(t, y, times):
    """Between a tenth and nine tenths of the way, where the start and the end of the set cannot blur it: the same distance and about the same time in every repetition."""
    at = lambda x: y[np.searchsorted(t, x)]  # noqa: E731
    far = np.array([[at(m[1]) - at(m[0]), at(m[2]) - at(m[3])] for m in times])
    long = np.array([[m[1] - m[0], m[3] - m[2]] for m in times]) + 1 / FPS
    same = (np.abs(far / np.median(far, axis=0) - 1) <= (SAME_WAY if len(times) <= MIN_REPS else SAME_WAY_MORE)) & (long <= SAME_TIME * np.median(long, axis=0)) & (long >= np.median(long, axis=0) / SAME_TIME)
    return bool((~same.all(axis=1)).sum() <= ODD * len(times))


def _pace(t, one, two):
    return REP_S[0] <= t[two[1]] - t[one[1]] <= PAUSE_S


def _middle(y, xs):
    return float(np.median([y[b] - y[a] for a, b, _ in xs])), float(np.median([y[b] - y[c] for _, b, c in xs]))


def _alike(y, xs):
    """The ways out like each other, the ways back like each other: a slow way back looks shorter than a fast way out."""
    out, back = mid = _middle(y, xs)
    even = all(EVEN * m <= w <= m / EVEN for a, b, c in xs for w, m in zip((y[b] - y[a], y[b] - y[c]), mid))
    return even and EVEN ** 2 <= out / back <= 1 / EVEN ** 2


def _goes_over(y, x, mid, out):
    """The inner way is one of the set, and the outer one goes on without a stop."""
    a, b, c = x
    inner, outer = ((y[b] - y[c], mid[1]), (y[b] - y[a], mid[0]))[::1 if out else -1]
    return abs(inner[0] / inner[1] - 1) <= SAME_WAY and outer[0] >= EVEN * outer[1]


def _ends_at_rest(t, y, x, mid, out):
    """The inner way is like the others, and on the longer outer way the movement stands still for a moment where the others begin or end."""
    a, b, c = x
    inner, outer = ((y[b] - y[c], mid[1]), (y[b] - y[a], mid[0]))[::1 if out else -1]
    if not EVEN * inner[1] <= inner[0] <= inner[1] / EVEN or outer[0] < EVEN * outer[1]:
        return False
    span = slice(a, b + 1) if out else slice(b, c + 1)
    way, at = y[b] - y[span], t[span]
    near = (way >= EVEN * outer[1]) & (way <= outer[1] / EVEN)
    for n in range(len(at)):                                                    # REST_S within a tenth of a repetition
        m = (at >= at[n]) & (at <= at[n] + REST_S)
        if at[-1] >= at[n] + REST_S and near[m].all() and np.ptp(way[m]) <= 0.1 * outer[1]:
            return True
    return False


def _leaves(t, y, a, b):
    """When a way out begins, a tenth of all of it: it can stand still for long before."""
    return float(t[a + int(np.flatnonzero(y[a:b + 1] <= y[a] + 0.1 * (y[b] - y[a]))[-1])])


def _edges(t, y, a, b, c, way_out, way_back):
    """When the movement has left the place where it rests, comes to its turning point, leaves that, and is nearly back: a tenth of the way each. Then from and to where it rests."""
    from_, to = max(y[a], y[b] - way_out), max(y[c], y[b] - way_back)
    out = a + int(np.flatnonzero(y[a:b + 1] <= from_ + 0.1 * (y[b] - from_))[-1])
    back = b + int(np.flatnonzero(y[b:c + 1] <= to + 0.1 * (y[b] - to))[0])
    near = np.flatnonzero(y[out:back + 1] >= y[b] - 0.1 * (y[b] - max(from_, to))) + out
    first, last = out, back                                                      # to where it really rests, at most a second further
    while first > a and y[first - 1] < y[first] and t[out] - t[first - 1] <= 1:
        first -= 1
    while last < c and y[last + 1] < y[last] and t[last + 1] - t[back] <= 1:
        last += 1
    return tuple(float(t[i]) for i in (out, near[0], near[-1], back, first, last))
