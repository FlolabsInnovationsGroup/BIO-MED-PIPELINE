"""What the digital twin DRAWS, made from what was measured (owner 2026-12-29: "bench press is entirely off, sprinting is
off, swimming is not functional").

twin.motion measures segment angles in the picture. Drawn as they are, they go wrong in four ways, and this module repairs
the drawing. It never changes a report or a benchmark, and it marks every frame of a limb that is
estimated ('estimated'), so the page can say so.
- A limb the tracker loses fell back to its resting pose (a leg shooting out on the bench). Now it is carried over the gap.
- Running: for a few frames the tracker can put both legs on one leg. A limb that is briefly more than OUTLIER_DEG away from
  the same limb at the same point of the strides around it, and shows that the tracker slipped (_slips), is taken from those
  strides instead. An unusual stride alone is kept as measured.
- Barbell lifts: the elbows point sideways, towards the camera, and one picture cannot show that; the angle in the
  picture is then not the angle of the arm. What the picture does show is the bar: the middle of the two wrists against
  the middle of the two shoulders (the sideways parts of left and right cancel). Both hands are put there, at an ASSUMED
  grip width, and the elbows follow from the arm lengths of the reference body and an ASSUMED way to point.
  Both legs follow the leg that is seen better, as a rule the nearer one, and the feet are flat (assumed).
- Front crawl: an arm is seen only while it pulls under water. The strokes that are seen give the rhythm and the pull;
  the way back over the water is NOT seen and is drawn as an even turn.
"""
from __future__ import annotations

import math
import re

import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter

OUTLIER_DEG = 15.0                # beyond what the same limb does within SLIP of a stride earlier or later
SLIP = 0.05
SHORT = 0.6                       # a slip lasts at most this part of a stride (assumed)
QUICK = 2.0                       # and is this much quicker than the limb's own usual top speed (assumed)
SHAKY = 0.03                      # a leg that slips in more of the clip than this: every brief outlier is drawn from the strides
TOO_FAST = 1800.0                 # degrees per second: no limb segment turns this fast in a run, the tracker slipped (assumed)
SIDES = (('l', 'left'), ('r', 'right'))
GROUPS = {'left arm': ('upperarm_l', 'forearm_l'), 'right arm': ('upperarm_r', 'forearm_r'),
          'left leg': ('thigh_l', 'shank_l'), 'right leg': ('thigh_r', 'shank_r'), 'left foot': ('foot_l',), 'right foot': ('foot_r',)}
GROUPS_OF = tuple(s for parts in GROUPS.values() for s in parts)
# half the distance between the hands (m, on the reference body, whose shoulders are 0.175 m from the middle), and the way
# the elbow points: (sideways, up, forward), of the world for bench, press and row and of the trunk for the squat
BAR = {'bench_press': (0.30, (0.75, -0.60, 0.35)), 'overhead_press': (0.25, (0.55, -0.70, 0.45)),
       'bent_over_row': (0.25, (0.35, 0.80, -0.45)), 'back_squat': (0.31, (0.30, -0.90, -0.30))}
SQUAT_HANDS = (0.02, -0.10)       # up and forward of the shoulder joint, along the trunk: a bar on the upper back
PULL = (-0.42, 0.28)              # the part of a stroke under water, in strokes around SWIM_MARK (assumed: about 70 %)
WHOLE = 0.8                        # both arms seen in this share of the clip: drawn as seen
ARMS_SEEN = 0.45                  # share of the clip in which both arms must be seen to be shown without a rhythm
MIN_PULLS = 6                      # with fewer the rhythm is a guess
KICKS = 3                         # downward kicks of each leg in one full turn of the arms: the usual six-beat kick (assumed)
KICK_AT = 0.59                    # part of a kick, counted from the pull mark of the arm on the same side, at which the foot is deepest
#                                   (read by eye from one example clip; other swimmers may differ)
KICK_HIP, KICK_KNEE = (9.0, 10.0), 30.0      # degrees: thigh around the line of the trunk (middle, swing), largest bend of the knee (assumed)
KICK_ANKLE = 25.0                 # the toes point back, this far from the line of the shank (assumed)
SWIM_MARK = 60.0                  # degrees from straight down, forward: where in the pull a stroke is timed


def _carry(x):
    """Bridge gaps in a straight line, hold the ends. None when nothing was seen."""
    x = np.asarray(x, float)
    ok = np.isfinite(x)
    if not ok.any():
        return None
    y = x.copy()
    y[ok] = np.degrees(np.unwrap(np.radians(x[ok])))
    i = np.arange(len(x))
    return np.interp(i, i[ok], y[ok])


# ------------------------------------------------------------------ running
def stride_phase(thigh_l, thigh_r, fps):
    """Strides counted along the clip (1.0 per stride), from the thighs swinging against each other; None if there is no
    steady swing. A few swapped frames do not move it: only the slow rhythm is used."""
    from scipy.signal import butter, filtfilt, hilbert
    a, b = _carry(thigh_l), _carry(thigh_r)
    if a is None or b is None or len(a) < 2 * fps:
        return None
    x = (a - b) - np.mean(a - b)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), 8 * len(x)))
    f = np.fft.rfftfreq(8 * len(x), 1 / fps)
    band = (f >= 0.7) & (f <= 2.6)
    if len(x) <= 15 or not band.any():
        return None
    f0 = f[band][np.argmax(spec[band])]
    lo, hi = 0.6 * f0 / (fps / 2), min(1.5 * f0 / (fps / 2), 0.95)
    if lo >= hi:
        return None
    phase = np.unwrap(np.angle(hilbert(filtfilt(*butter(2, (lo, hi), 'band'), x)))) / (2 * math.pi)
    # the filter is not reliable in the first and last stride: the rhythm next to it is carried on
    k, i = int(round(fps / f0)), np.arange(len(x))
    if len(x) > 6 * k:
        for part, fit in ((slice(0, k), slice(k, 3 * k)), (slice(len(x) - k, None), slice(len(x) - 3 * k, len(x) - k))):
            slope = np.polyfit(i[fit], phase[fit], 1)[0]
            phase[part] = phase[k] + slope * (i[part] - k) if part.start == 0 else phase[len(x) - k - 1] + slope * (i[part] - (len(x) - k - 1))
    return np.maximum.accumulate(phase - phase[0]) if phase[-1] - phase[0] >= 3 else None


def _same_point(x, phase, span=4):
    """For each frame the median of x at the same point of the strides around it (up to `span` before and after)."""
    n, i = len(x), np.arange(len(x))
    ph = phase + i * 1e-9
    out = np.full((2 * span, n), np.nan)
    for row, k in enumerate([k for k in range(-span, span + 1) if k]):
        at = np.interp(ph + k, ph, i, left=np.nan, right=np.nan)
        ok = np.isfinite(at)
        out[row, ok] = x[np.round(at[ok]).astype(int)]
    seen = np.isfinite(out).sum(axis=0)
    med = np.full(n, np.nan)
    if (seen >= 3).any():
        med[seen >= 3] = np.nanmedian(out[:, seen >= 3], axis=0)
    return med


def _slips(x, want, away, other, other_want, phase, fps, all_brief=False):
    """Frames in which the tracker slipped. Being unusual is not enough (a higher or longer stride is real): the limb must be
    off only briefly, and either lie where the other leg or arm is while it should not, or get there faster than it can turn. all_brief: take every brief one (a clip in which the tracker is known to slip often)."""
    off = np.isfinite(x) & (away > OUTLIER_DEG)
    out = np.zeros(len(x), bool)
    edge = np.flatnonzero(np.diff(np.concatenate([[0], off.astype(int), [0]])))
    stride = 1 / max(float(np.median(np.diff(phase))), 1e-6)
    speed = np.abs(np.diff(x, prepend=x[:1])) * fps
    usual = np.nanpercentile(np.abs(np.diff(want)) * fps, 98) if np.isfinite(np.diff(want)).any() else np.inf
    pad = max(1, int(round(0.05 * fps)))
    for a, b in zip(edge[::2], edge[1::2]):
        if b - a > SHORT * stride:
            continue
        apart = np.abs(want - other_want)[a:b] > 25
        on_other = apart & ((np.abs(x - other)[a:b] < 12) | (np.abs(x - other_want)[a:b] < 12))
        quick = np.nanmax(speed[max(0, a - pad):b + pad], initial=0) > QUICK * usual
        out[a:b] = all_brief or quick or on_other.mean() > 0.5
    return out


def from_strides(x, phase, fps, other=None, shaky=False):
    """-> (values without holes and slips, frames that are estimated, frames in which the tracker is shown to have slipped).
    other: the same limb of the other side; shaky: the tracker slips often in this clip."""
    x = np.asarray(x, float)
    if np.isfinite(x).any():                         # no step of 360 degrees: a running limb swings around its own middle
        rad = np.radians(x[np.isfinite(x)])
        mid = np.degrees(np.arctan2(np.sin(rad).mean(), np.cos(rad).mean()))
        x = mid + (x - mid + 180) % 360 - 180
    plain = _carry(x)
    if plain is None or phase is None:
        return plain, ~np.isfinite(x), np.zeros(len(x), bool)
    want = _same_point(x, phase)
    i = np.arange(len(x))
    ph, have = phase + i * 1e-9, np.isfinite(want)
    if have.sum() < 5:
        return plain, ~np.isfinite(x), np.zeros(len(x), bool)
    slid = np.array([np.interp(np.interp(ph + k, ph, i), i[have], want[have]) for k in np.linspace(-SLIP, SLIP, 5)])
    away = np.maximum(slid.min(axis=0) - x, x - slid.max(axis=0))
    away[~have] = 0
    speed = np.abs(np.diff(x, prepend=x[:1])) * fps
    fast = (speed > TOO_FAST) | (np.append(speed[1:], 0) > TOO_FAST)
    if other is None:
        other = np.full(len(x), np.nan)
    jump = np.isfinite(x) & (_slips(x, want, away, other, _same_point(np.asarray(other, float), phase), phase, fps, shaky) | fast)
    bad = ~np.isfinite(x) | jump
    pad = max(1, int(round(0.05 * fps)))             # the smoothing smears a jump into its neighbours
    near = np.convolve(jump, np.ones(2 * pad + 1), 'same') > 0
    bad |= near & ((away > OUTLIER_DEG / 5) | (np.convolve(fast, np.ones(2 * pad + 1), 'same') > 0))
    good = ~bad
    if good.sum() < 5:
        return plain, ~np.isfinite(x), np.zeros(len(x), bool)
    base = np.where(np.isfinite(want), want, np.interp(i, i[good], x[good]))
    left_over = np.interp(i, i[good], (x - base)[good])        # joins the estimate to the frames on both sides
    y = np.where(good, x, base + left_over)
    # the estimate comes from a few strides, so it is a little rough: smoothed there, eased into the measured frames beside it
    soft = gaussian_filter1d(median_filter(y, 2 * pad + 1, mode='nearest'), 0.03 * fps, mode='nearest')
    w = np.clip(np.convolve(bad, np.ones(2 * pad + 1), 'same') / (pad + 1), 0, 1)
    return y + w * (soft - y), bad, bad & np.isfinite(x)


# ------------------------------------------------------------------ the bar
def bar_path(seg, d, near):
    """Middle of the wrists against the middle of the shoulders, (forward, up) in metres of the reference body, and the
    frames in which both wrists were seen. With one wrist hidden the near one stands in, set right by how the two differ
    in the frames that show both."""
    mid = lambda j: (seg[f'left_{j}'] + seg[f'right_{j}']) / 2
    trunk = np.linalg.norm(mid('shoulder') - mid('hip'), axis=1)
    if not np.isfinite(trunk).any():                          # the far shoulder or hip is never seen: the near side alone
        trunk = np.linalg.norm(seg[f'{near}_shoulder'] - seg[f'{near}_hip'], axis=1)
    if not np.isfinite(trunk).any():
        return None, None
    px_m = np.nanmedian(trunk) / 0.5                          # hip to shoulder on the reference body: 0.5 m
    both = mid('wrist') - mid('shoulder')
    one = seg[f'{near}_wrist'] - seg[f'{near}_shoulder']
    seen = np.isfinite(both).all(axis=1)
    out = both.copy()
    pair = seen & np.isfinite(one).all(axis=1)
    rest = ~seen & np.isfinite(one).all(axis=1)
    if rest.any():
        if pair.sum() >= 30:
            A = np.column_stack([one[pair], np.ones(pair.sum())])
            coef = np.linalg.lstsq(A, both[pair], rcond=None)[0]
            out[rest] = np.column_stack([one[rest], np.ones(rest.sum())]) @ coef
        else:
            out[rest] = one[rest]
    ok = np.isfinite(out).all(axis=1)
    if ok.sum() < 5:
        return None, None
    i = np.arange(len(out))
    return np.column_stack([np.interp(i, i[ok], d * out[ok, 0]), np.interp(i, i[ok], -out[ok, 1])]) / px_m, seen


def two_bones(target, pole, upper, fore):
    """Unit directions of upper arm and forearm that bring the wrist to `target` (from the shoulder), elbow towards `pole`.
    target: n x 3; pole: 3 or n x 3. A target out of reach is moved in along its line."""
    t = np.asarray(target, float)
    D = np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-6)
    u = t / D
    D = np.clip(D, abs(upper - fore) + 0.03, 0.995 * (upper + fore))
    p = np.broadcast_to(np.asarray(pole, float), t.shape)
    p = p - (p * u).sum(axis=1, keepdims=True) * u
    p = p / np.maximum(np.linalg.norm(p, axis=1, keepdims=True), 1e-6)
    a = (upper ** 2 - fore ** 2 + D ** 2) / (2 * D)
    elbow = a * u + np.sqrt(np.maximum(upper ** 2 - a ** 2, 0)) * p
    wrist = D * u
    return elbow / upper, (wrist - elbow) / fore


def arms_on_the_bar(lift, path, trunk_deg, bones):
    """{segment: n x 3 directions, x = the athlete's left, y = up, z = forward}. bones: joints of the left arm at rest."""
    half, pole = BAR[lift]
    sh, el, wr = (np.array(bones[k]) for k in ('shoulder', 'elbow', 'wrist'))
    upper, fore = np.linalg.norm(el - sh), np.linalg.norm(wr - el)
    a = np.radians(trunk_deg)
    if lift == 'back_squat':
        turn = lambda up, fwd: (up * np.cos(a) - fwd * np.sin(a), up * np.sin(a) + fwd * np.cos(a))
        up, fwd = turn(*SQUAT_HANDS)
        pu, pf = turn(pole[1], pole[2])
    else:
        fwd, up = path[:, 0].copy(), path[:, 1].copy()
        pu, pf = np.full(len(up), pole[1]), np.full(len(up), pole[2])
        if lift == 'bench_press':
            up = np.maximum(up, 0.11)                         # the chest is in the way
        if lift == 'overhead_press':                          # the bar goes past the face, not through it
            up = np.maximum(up, 0.0)
            fwd = np.maximum(fwd, 0.16 * np.clip((0.42 - up) / 0.12, 0, 1))
    out = {}
    for s, m in (('l', 1.0), ('r', -1.0)):
        t = np.column_stack([np.full(len(up), m * (half - sh[0])), up, fwd])
        out[f'upperarm_{s}'], out[f'forearm_{s}'] = two_bones(t, np.column_stack([np.full(len(up), m * pole[0]), pu, pf]), upper, fore)
    return out


# ------------------------------------------------------------------ front crawl
def _pulls(w, fps):
    """Times (in frames) at which the arm swings back past SWIM_MARK while it is followed."""
    out = []
    for i in range(1, len(w)):
        a, b = w[i - 1], w[i]
        if np.isfinite(a) and np.isfinite(b) and a >= SWIM_MARK > b and a - b < 60:
            t = i - 1 + (a - SWIM_MARK) / (a - b)
            if not out or t - out[-1] > 0.5 * fps:
                out.append(t)
    return np.array(out)


def crawl(angles, wrist, fps):
    """The full turn of both arms, from the pulls that were seen -> ({segment: angle}, {segment: estimated}, info,
    strokes counted along the clip per side, do the arms take turns) or None.
    wrist: {'l','r'}: angle of the wrist about the shoulder, from straight down, forward positive."""
    marks = {s: _pulls(wrist[s], fps) for s in 'lr'}
    lead = max('lr', key=lambda s: len(marks[s]))
    other = 'l' if lead == 'r' else 'r'
    m, n = marks[lead], len(wrist['l'])
    if len(m) < MIN_PULLS:
        return None
    # the time of one stroke: the one that fits the pauses between the pulls of the same arm
    steps = np.concatenate([np.diff(marks[s]) for s in 'lr'])
    tries = np.arange(1.0 * fps, 2.6 * fps, 0.05)
    whole = lambda T: np.maximum(np.round(steps / T), 1)
    T = float(tries[int(np.argmin([np.median(np.abs(steps / T - whole(T))) + np.mean(np.abs(steps / T - whole(T))) + 0.02 * np.mean(whole(T)) for T in tries]))])
    count = np.concatenate([[0], np.cumsum(np.maximum(np.round(np.diff(m) / T), 1))])
    line = np.polyfit(count, m, 1)
    T = float(line[0])
    if np.max(np.abs(m - np.polyval(line, count))) > 0.25 * T:
        return None
    i = np.arange(n, dtype=float)
    turn = np.interp(i, m, count)                             # strokes since the first pull, following each one seen
    turn = np.where(i < m[0], (i - m[0]) / T, np.where(i > m[-1], count[-1] + (i - m[-1]) / T, turn))
    shift = 0.5                                               # crawl arms take turns
    if len(marks[other]) >= 3:
        z = np.mean(np.exp(2j * np.pi * np.interp(marks[other], i, turn)))
        if abs(z) > 0.8:
            shift = (np.angle(z) / (2 * np.pi)) % 1.0
    ph = {lead: turn, other: turn - shift}
    # one stroke, from both arms: upper arm (from straight down, forward positive, falling through the pull) and elbow bend
    P, U, B = [], [], []
    for s in 'lr':
        u, f = np.asarray(angles[f'upperarm_{s}'], float), np.asarray(angles[f'forearm_{s}'], float)
        q = (ph[s] + 0.5) % 1.0 - 0.5
        ok = np.isfinite(u) & np.isfinite(f) & (q >= PULL[0]) & (q <= PULL[1])      # while one arm is out of the water the tracker often takes the other for it
        q = q[ok]
        P.append(q)
        U.append((u[ok] + 360 * q + 180) % 360 - 180 - 360 * q)        # the turn nearest to an even one
        B.append(np.clip((f[ok] - u[ok] + 180) % 360 - 180, -10, 120))
    P, U, B = map(np.concatenate, (P, U, B))
    grid, knots = np.arange(-0.5, 0.5, 0.04), []
    for g in grid:
        near = np.abs(P - g) <= 0.03
        if near.sum() >= max(4, 0.05 * fps * 2):
            knots.append((g, np.median(U[near]), np.median(B[near])))
    while len(knots) > 1 and abs(knots[-1][1] - knots[-2][1]) > 45:        # a stray point where the arm leaves the water
        knots.pop()
    if len(knots) < 4:
        return None
    k = np.array(knots)
    k[1:-1, 1:] = (k[:-2, 1:] + 2 * k[1:-1, 1:] + k[2:, 1:]) / 4
    k[:, 1] = np.minimum.accumulate(k[:, 1])                  # the arm only turns one way
    g3 = np.concatenate([k[:, 0] - 1, k[:, 0], k[:, 0] + 1])
    u3 = np.concatenate([k[:, 1] + 360, k[:, 1], k[:, 1] - 360])
    b3 = np.tile(k[:, 2], 3)
    out, est = {}, {}
    for s in 'lr':
        q = (ph[s] + 0.5) % 1.0 - 0.5
        u, b = np.interp(q, g3, u3), np.interp(q, g3, b3)
        for name, val in ((f'upperarm_{s}', u), (f'forearm_{s}', u + b)):
            x = np.asarray(angles[name], float)
            diff = (x - val + 180) % 360 - 180
            ok = np.isfinite(diff) & (np.abs(diff) < 30) & (q >= PULL[0]) & (q <= PULL[1])
            fade = np.zeros(n)
            if ok.any():                                      # follow what was seen, and ease back to the stroke within 0.15 s
                at = np.where(ok)[0]
                j = np.clip(np.searchsorted(at, i), 0, len(at) - 1)
                jj = np.maximum(j - 1, 0)
                nearest = np.where(np.abs(at[j] - i) <= np.abs(at[jj] - i), at[j], at[jj])
                fade = diff[nearest] * np.clip(1 - np.abs(nearest - i) / (0.15 * fps), 0, 1)
            out[name] = (val + fade + 180) % 360 - 180
            est[name] = ~ok
    clock = {s: turn - (0.0 if s == lead else 0.5) for s in 'lr'}          # for the kick: the legs take turns exactly
    return out, est, {'strokes_seen': int(len(m)), 'rate_cpm': round(60 * fps / T, 1)}, clock, abs(shift - 0.5) < 0.2


def kick(clock, torso):
    """A usual six-beat flutter kick in time with the arms -> {segment: angle}. Nothing here is measured: the legs of a swimmer are hidden
    by foam and by each other. clock: {'l','r'}: strokes counted along the clip, for the arm on that side. torso: angle of the trunk.
    The thigh leads; the knee bends as the thigh starts down and is straight when the foot is deepest and on the way up."""
    out = {}
    for s in 'lr':
        w = 2 * np.pi * (KICKS * clock[s] - KICK_AT)                          # 0: the foot is deepest
        thigh = torso - 180 + KICK_HIP[0] + KICK_HIP[1] * np.cos(w + np.pi / 6)
        bend = KICK_KNEE * ((1 - np.cos(w - np.pi / 6)) / 2) ** 2
        out[f'thigh_{s}'], out[f'shank_{s}'] = thigh, thigh - bend
        out[f'foot_{s}'] = thigh - bend + KICK_ANKLE
    return out


# ------------------------------------------------------------------ all together
def drawn(angles, seg, sport, lift, fps, d, bones, exercise=None):
    """-> {'angles': {segment: values or None}, 'arms': {...} or None, 'estimated': {limb: bool array}, 'dropped': {segment: bool array}, 'notes': [...],
    'scene': {...}}. Angles are the measured ones wherever a limb was followed and nothing above applies."""
    n = len(angles['torso'])
    show, est, dropped, notes, arms, scene = {}, {}, {}, [], None, {}
    phase = stride_phase(angles['thigh_l'], angles['thigh_r'], fps) if sport == 'running' else None
    for name, x in angles.items():
        x = np.asarray(x, float)
        if sport == 'running' and name not in ('torso', 'head'):
            other = np.asarray(angles[name[:-1] + ('r' if name.endswith('l') else 'l')], float)
            show[name], est[name], dropped[name] = from_strides(x, phase, fps, other)
            if name.startswith(('thigh', 'shank')) and dropped[name].mean() > SHAKY:      # only the drawing; the measured angles keep the rest
                show[name], est[name], _ = from_strides(x, phase, fps, other, True)
        else:
            show[name], est[name] = _carry(x), ~np.isfinite(x)

    if sport == 'running':
        notes.append('When the tracker loses a leg or an arm, or puts both legs on one leg for a moment, it is drawn from the same limb in the strides around it.')
    elif sport == 'weightlifting' and lift in BAR:
        near, side = ('r', 'right') if d > 0 else ('l', 'left')
        far = 'l' if near == 'r' else 'r'
        cover = {s: min(np.isfinite(angles[f'{part}_{s}']).mean() for part in ('thigh', 'shank')) for s in 'lr'}
        if cover[near] < min(0.4, cover[far] - 0.2):                      # the near leg is hidden (a plate, a rack): follow the other
            near, far = far, near
        for part in ('thigh', 'shank'):
            if show[f'{part}_{near}'] is not None:
                show[f'{part}_{far}'], est[f'{part}_{far}'] = show[f'{part}_{near}'], np.ones(n, bool)
        for s in 'lr':
            show[f'foot_{s}'], est[f'foot_{s}'] = np.full(n, 90.0), np.ones(n, bool)
        if lift == 'bench_press' and show['torso'] is not None:
            show['torso'], show['head'] = np.full(n, float(np.median(show['torso']))), None
            scene['bench'] = True
        for s in 'lr':                                          # elbows towards the camera: never drawn from the picture
            for part in ('upperarm', 'forearm'):
                show[f'{part}_{s}'], est[f'{part}_{s}'] = None, np.ones(n, bool)
        path, seen = (None, None) if lift == 'back_squat' else bar_path(seg, d, side)
        if show['torso'] is not None and (lift == 'back_squat' or path is not None):
            arms = arms_on_the_bar(lift, path, show['torso'], bones)
            scene['bar'] = 'back' if lift == 'back_squat' else 'hands'
            notes.append('The hands are drawn on a bar on the upper back; neither the hands nor the elbows are measured.' if lift == 'back_squat' else
                         'The height of the bar over the shoulders is measured. The width of the grip and the way the elbows point are assumed: '
                         'they point towards the camera, which one side view cannot measure.')
        else:
            notes.append('The hands or shoulders were seen too seldom to follow the bar, so the arms are left at rest.')
        notes.append('Both legs follow the leg that is seen better (as a rule the one nearer to the camera) and the feet are drawn flat, so a difference between left and right is not shown.')
    elif sport == 'swimming':
        wrist = {}
        for s, long in SIDES:
            v = seg[f'{long}_wrist'] - seg[f'{long}_shoulder']
            wrist[s] = np.degrees(np.arctan2(d * v[:, 0], v[:, 1]))
        seen = [np.isfinite(angles[f'{part}_{s}']).mean() for part in ('upperarm', 'forearm') for s in 'lr']
        other = re.search(r'back|butterfly|breast|medley', (exercise or '').lower())
        stroke = None if other else crawl(angles, wrist, fps)
        got = stroke if min(seen) < WHOLE else None              # a stroke seen whole needs no model, only its rhythm for the legs
        for s in 'lr':
            show[f'foot_{s}'] = np.full(n, -65.0)              # toes pointed back
        if got:
            show.update(got[0])
            est.update(got[1])
            scene['stroke'] = got[2]
            notes.append(f'The arms are followed only while they pull under water ({got[2]["strokes_seen"]} pulls of one arm seen). The rest of each turn, '
                         'over the water, is drawn as an even turn. The roll of the body is not measured and not drawn.')
        elif min(seen) >= ARMS_SEEN:
            for s in 'lr':
                for part in ('upperarm', 'forearm'):
                    show[f'{part}_{s}'] = np.asarray(angles[f'{part}_{s}'], float)
            notes.append('The arms are drawn as they are seen; while they are hidden they rest beside the body.')
        else:
            for s in 'lr':
                for part in ('upperarm', 'forearm'):
                    show[f'{part}_{s}'], est[f'{part}_{s}'] = None, np.ones(n, bool)
            notes.append('The arms were seen too seldom to draw the stroke, so the body is held still.')
        legs = [f'{part}_{s}' for part in ('thigh', 'shank', 'foot') for s in 'lr']
        if stroke and stroke[4] and max(np.isfinite(angles[x]).mean() for x in legs[:4]) < ARMS_SEEN:
            show.update(kick(stroke[3], show['torso'] if show['torso'] is not None else np.full(n, 90.0)))
            est.update({x: np.ones(n, bool) for x in legs})
            scene['kick'] = {'estimated': True, 'beats_per_stroke': 2 * KICKS}
            notes.append('The kick is an estimate, not a measurement: the legs are hidden by foam and by each other, so a usual kick (six beats for each '
                         'full turn of the arms) is drawn in time with the arms. Its size, its timing and the number of beats are not this swimmer\'s own.')
        elif all(show[x] is None for x in legs[:4]):
            notes.append('The legs are not measured' + ('' if other else ' and no rhythm of the arms was found to time a kick with') + ', so they are held still.')
    for name in GROUPS_OF:                                       # nothing to draw is not a measurement
        if show[name] is None:
            est[name] = np.ones(n, bool)
    limbs = {g: np.any([est[x] for x in parts], axis=0) for g, parts in GROUPS.items()}
    return {'angles': show, 'arms': arms, 'estimated': limbs, 'dropped': dropped, 'notes': notes, 'scene': scene}
