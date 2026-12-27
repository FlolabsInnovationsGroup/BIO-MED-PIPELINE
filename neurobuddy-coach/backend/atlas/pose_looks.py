"""Reading the body in real footage: dark, not sharp, or with other people in the picture (owner 2026-12-27: "You need to have the ability to read
footage even if it is in a dark place, or its not fully clear - because real data is like that!").

What happens to a clip before anything is measured (gait.video_landmarks with looks=2):
1. Scouting. About four pictures a second are searched for up to 4 people, one after the other. The athlete is the one who is large, is there for most of the clip and moves.
   When the athlete stays in a part of the picture, only that part is read, so the athlete is seen larger and others are left out. When the athlete moves past other people, the
   part goes along. With other people in the picture, frames in which the tracker was on somebody else are left out (follow).
2. Light. A dark picture is made brighter: a light smoothing against grain, then the bright end is lifted to a normal level. A picture that is
   bright enough is not touched. Local contrast tricks (CLAHE) were tried and left out: they did not make the joints more exact.
3. Two looks. Every frame is read as filmed and once more mirrored. The tracker works through a mirrored picture on its own, so where a joint is really
   visible both looks land on the same place, and where it guesses they often do not.
4. A joint counts in a frame only when both looks put it within AGREE of the trunk length of each other and at least one of them is sure of it
   (visibility 0.5). The middle of the two is used. When they do not even agree on the trunk, the whole frame is left out.
5. A frame in which the trunk is suddenly much shorter or longer, or jumps to another place, is left out: there the tracker was on something else.

Brightening does not add information. For everything that is measured, a joint that is found in a brightened picture has to pass the same two looks, and a clip whose picture
holds fewer than TOO_DARK grey levels between dark and light is refused, because there both looks go wrong in the same way (30 to 45 % of the joints in drawn clips).
Only the start of the exercise (connectors/start_align.py), which is a time and not an angle, is read with one look.

6. The picture itself is rated: grey levels, grain, blur. In drawn clips the lifts, which are slow, were read about as well in dark, grainy and blurred copies as in the
   clear one. Running was not: the tracker cannot keep up with fast limbs in such a picture and draws every swing too small, by a quarter to a half, and both looks do so
   alike. So in poor footage of running only the rhythm and the trunk are given, never the size of a swing or a bend (poor, FAST).

Two looks that agree are not a proof: both come from the same model, so an error they share stays unseen. The limits were set with drawn SYNTHETIC clips
(synthetic_form_video.py) with known joints. They have not been checked on people against a motion-capture system.
"""
from __future__ import annotations

import numpy as np

AGREE = 0.20                    # of the trunk length
TRUNK_AGREE = 0.35              # shoulders and hips further apart than this: the looks are not on the same body
TOO_DARK = 12.0                 # grey levels (0 to 255) between the dark and the light parts of the picture
BRIGHT = 140.0                  # the light parts of a picture that needs no brightening
POOR_LEVELS, POOR_GRAIN, POOR_SOFT = 40.0, 3.0, 0.60     # fewer levels, more grain (% of the levels) or more blur (0 to 1) than this: poor footage
SCOUT_FPS, PEOPLE = 4.0, 4
LINK, LINK_NEW = 1.5, 6.0       # trunk lengths between two scouted pictures: from where a person was heading, and before that is known (a sprinter covers about 5)
CROP_BELOW = 0.70               # only a part of the picture is read when that part is smaller than this
LENGTH = (0.5, 1.5)             # of the usual trunk length
JUMP, JUMP_S = 0.6, 0.5         # trunk lengths away from where the hips are in the half second around
SHOULDER, HIP = (11, 12), (23, 24)


def light(img) -> tuple[float, float]:
    """(level of the light parts, grey levels between dark and light)"""
    import cv2
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    k = min(1.0, 240 / max(g.shape))
    dark, bright = np.percentile(cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), [2, 95])
    return float(bright), float(bright - dark)


def texture(img) -> tuple[float, float]:
    """(grain in grey levels, blur from 0 to 1). Grain: Immerkaer 1996. Blur: how little a further blur takes away (Crete et al. 2007)."""
    import cv2
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    grain = float(np.abs(cv2.filter2D(g, -1, np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32))).mean() * np.sqrt(np.pi / 2) / 6)
    soft = []
    for size, axis in (((9, 1), 1), ((1, 9), 0)):
        d, e = np.abs(np.diff(g, axis=axis)), np.abs(np.diff(cv2.blur(g, size), axis=axis))
        soft.append(1 - float(np.maximum(0, d - e).sum()) / max(float(d.sum()), 1e-6))
    return grain, max(soft)


def poor(video: dict | None) -> list[str]:
    """What is wrong with the picture: 'dark', 'grainy', 'blurred'."""
    q = (video or {}).get('picture') or {}
    pale, is_dark = q.get('levels', 255) < POOR_LEVELS, q.get('bright', 0) < BRIGHT
    return [name for name, bad in (('dark', pale and is_dark), ('washed out', pale and not is_dark), ('grainy', q.get('grain_pct', 0) > POOR_GRAIN), ('blurred', q.get('blur', 0) > POOR_SOFT)) if bad]


def brighten(img, bright: float):
    """Only for a dark picture: smoothed a little, then every value times the same factor."""
    import cv2
    if bright >= BRIGHT:
        return img
    return cv2.convertScaleAbs(cv2.GaussianBlur(img, (0, 0), 1.5), alpha=215 / max(bright, 4.0))


def everyone(img, find) -> list[np.ndarray]:
    """All people in one picture. The model tends to report only the largest person, so whoever was found is painted over and it looks again.
    find: picture -> bodies, (33, 3) in its pixels."""
    out, left = [], img.copy()
    for _ in range(PEOPLE):
        new = find(left)
        out += new
        if not new or len(out) >= PEOPLE:
            break
        paint = np.median(img.reshape(-1, img.shape[2])[::97], axis=0)
        for b in new:
            (x0, y0), (x1, y1), room = b[:, :2].min(axis=0), b[:, :2].max(axis=0), 0.35 * _trunk(b)[1]
            left[max(0, int(y0 - room)):max(0, int(y1 + room)), max(0, int(x0 - room)):max(0, int(x1 + room))] = paint
    return out[:PEOPLE]


def _trunk(row):
    """(middle of the hips, trunk length) of one body: (33, 3) x, y, visibility."""
    sh, hip = row[list(SHOULDER), :2].mean(axis=0), row[list(HIP), :2].mean(axis=0)
    return hip, float(np.linalg.norm(sh - hip))


def athlete(scout: list[list[np.ndarray]]) -> dict:
    """scout: per picture the bodies that were found, each (33, 3) in pixels.
    -> {'bodies': of the athlete, 'at': the pictures they are from, 'people': the most in one picture, 'unclear'}"""
    most = max((len(x) for x in scout), default=0)
    if most <= 1:
        return {'bodies': [b for x in scout for b in x], 'at': [i for i, x in enumerate(scout) for _ in x], 'people': most, 'unclear': False}
    tracks: list[list[tuple[int, np.ndarray]]] = []
    for i, found in enumerate(scout):
        pairs = sorted((cost, n, m) for n, tr in enumerate(tracks) for m, b in enumerate(found) if (cost := _link(tr, i, b)) is not None)
        old, new = set(), set()
        for _, n, m in pairs:                                                 # the best fits first: somebody who stands still keeps the own place
            if n not in old and m not in new:
                tracks[n].append((i, found[m]))
                old.add(n)
                new.add(m)
        tracks += [[(i, b)] for m, b in enumerate(found) if m not in new]
    ranked = sorted(tracks, key=lambda tr: _weight([b for _, b in tr]), reverse=True)
    first, second = (_weight([b for _, b in tr]) for tr in (ranked + ranked)[:2])
    return {'bodies': [b for _, b in ranked[0]], 'at': [i for i, _ in ranked[0]], 'people': most, 'unclear': first <= 0 or len(ranked) > 1 and second > 0.6 * first}


def _link(tr, i, b) -> float | None:
    """How badly body b in picture i continues this person's way, in trunk lengths. None: not the same person."""
    (hip, size), (last, was) = _trunk(b), _trunk(tr[-1][1])
    if min(size, was) <= 0 or not 0.6 < size / was < 1.67:
        return None
    limit = LINK_NEW if i - tr[-1][0] == 1 else LINK
    if len(tr) > 1:
        limit, step = LINK, tr[-1][0] - tr[-2][0]
        if step <= 2:                                                         # nobody is followed further than half a second without being seen
            last = last + (last - _trunk(tr[-2][1])[0]) / step * min(i - tr[-1][0], 2)
    off = float(np.linalg.norm(hip - last)) / was
    return off + abs(np.log(size / was)) if off < limit else None


def moving_part(who: dict, at_s: list[float], w: int, h: int):
    """For an athlete who moves past other people: a part of the picture of one size that goes along with the athlete. -> time in s -> (x0, y0, x1, y1), or None."""
    if who['people'] <= 1 or who['unclear'] or len(who['bodies']) < 3:
        return None
    hips, size = (np.array(x) for x in zip(*(_trunk(b) for b in who['bodies'])))
    ts, size = np.array([at_s[i] for i in who['at']]), float(np.median(size))
    rel = np.concatenate([b[b[:, 2] >= 0.5, :2] - hip for b, hip in zip(who['bodies'], hips)])
    if len(rel) < 20 or size <= 0:
        return None
    (x0, y0), (x1, y1) = np.percentile(rel, 1, axis=0) - [size, 1.3 * size], np.percentile(rel, 99, axis=0) + size
    wide, high = min(w, max(160, x1 - x0)), min(h, max(160, y1 - y0))

    def at(t):
        x, y = np.interp(t, ts, hips[:, 0]) + x0, np.interp(t, ts, hips[:, 1]) + y0
        x, y = min(max(0, x), w - wide), min(max(0, y), h - high)              # always the same size, so the athlete is always seen equally large
        return tuple(int(v) for v in (x, y, x + wide, y + high))
    return at


def follow(t, looks: list[np.ndarray], who: dict, at_s: list[float]) -> None:
    """Empties the frames in which the tracker was not on the athlete but on somebody else, or on nobody the scouting saw. at_s: when the scouted pictures were taken.
    Only when others are in the picture and it is clear who the athlete is. looks and who: in the same pixels."""
    if who['people'] <= 1 or who['unclear'] or len(who['bodies']) < 2:
        return
    ts = np.array([at_s[i] for i in who['at']])
    hips, size = (np.array(x) for x in zip(*(_trunk(b) for b in who['bodies'])))
    t = np.asarray(t, float)
    way = np.column_stack([np.interp(t, ts, hips[:, c]) for c in (0, 1)])
    near = np.abs(t[:, None] - ts).min(axis=1) <= 0.6
    for x in looks:
        with np.errstate(invalid='ignore'):
            x[~(near & (np.linalg.norm(x[:, list(HIP), :2].mean(axis=1) - way, axis=1) < 0.8 * np.interp(t, ts, size)))] = np.nan


def _weight(tr) -> float:
    """How long the person is there x how large x how much the body moves."""
    size = float(np.median([_trunk(b)[1] for b in tr]))
    if len(tr) < 2 or size <= 0:
        return 0.0
    rel = np.array([(b[:, :2] - _trunk(b)[0]) / size for b in tr])[:, 11:29]
    place = np.array([_trunk(b)[0] for b in tr]) / size
    moves = float(np.percentile(rel.std(axis=0).sum(axis=1), 75) + place.std(axis=0).sum())      # in a bench press only the arms move
    return len(tr) * size * (0.1 + min(moves, 1.0))


def part_of(bodies: list[np.ndarray], w: int, h: int):
    """The part of the picture the athlete moves in, with room around it: (x0, y0, x1, y1), or None when it is nearly the whole picture.
    Whoever moves through the picture gets as much more room as is covered between two scouted pictures."""
    if len(bodies) < 3:
        return None
    pts = np.concatenate([b[b[:, 2] >= 0.5, :2] for b in bodies])
    size = float(np.median([_trunk(b)[1] for b in bodies]))
    if len(pts) < 20 or size <= 0:
        return None
    (x0, y0), (x1, y1) = pts.min(axis=0), pts.max(axis=0)
    step = np.abs(np.diff([_trunk(b)[0] for b in bodies], axis=0))
    dx, dy = 0.7 * size + 1.5 * np.percentile(step, 90, axis=0)
    x0, y0, x1, y1 = max(0, x0 - dx), max(0, y0 - dy - 0.6 * size), min(w, x1 + dx), min(h, y1 + dy)
    box = tuple(int(round(v)) for v in (x0, y0, x1, y1))
    area = (box[2] - box[0]) * (box[3] - box[1])
    return box if min(box[2] - box[0], box[3] - box[1]) >= 160 and area < CROP_BELOW * w * h else None


MIRROR = [0, 4, 5, 6, 1, 2, 3, 8, 7, 10, 9, *(i + (1 if i % 2 else -1) for i in range(11, 33))]     # left and right change places


def unmirror(row, width: float):
    out = row[MIRROR].copy()
    out[:, 0] = width - out[:, 0]
    return out


def combine(t, a, b, fps: float):
    """a, b: the two looks, (n, 33, 3) pixels and visibility. -> (n, 33, 3): the middle where they agree, elsewhere the first look with visibility 0;
    and how it went: {'agree_pct': of the joints one look was sure of, 'off_pct': of the frames that were left out as a whole}"""
    dist = lambda x: np.linalg.norm(x, axis=-1)  # noqa: E731
    mid = lambda x, ij: x[:, list(ij), :2].mean(axis=1)  # noqa: E731
    out = a.copy()
    found = np.isfinite(a[:, 0, 0]) & np.isfinite(b[:, 0, 0])
    length = (dist(mid(a, SHOULDER) - mid(a, HIP)) + dist(mid(b, SHOULDER) - mid(b, HIP))) / 2
    if found.sum() < 3:
        out[..., 2] = 0
        return out, {'agree_pct': 0, 'off_pct': 100}
    trunk = float(np.nanmedian(length[found]))
    with np.errstate(invalid='ignore'):
        same = found & (dist(mid(a, SHOULDER) - mid(b, SHOULDER)) < TRUNK_AGREE * trunk) & (dist(mid(a, HIP) - mid(b, HIP)) < TRUNK_AGREE * trunk)
        if same.any():
            trunk = float(np.median(length[same]))
        same &= (length > LENGTH[0] * trunk) & (length < LENGTH[1] * trunk)
        hip = (mid(a, HIP) + mid(b, HIP)) / 2
        same &= ~_jumps(np.asarray(t, float), hip, same, trunk)
        sure = np.fmax(a[..., 2], b[..., 2]) >= 0.5
        ok = same[:, None] & sure & (dist(a[..., :2] - b[..., :2]) < AGREE * trunk)
    out[ok, :2] = (a[ok, :2] + b[ok, :2]) / 2
    out[..., 2] = np.where(ok, np.fmax(a[..., 2], b[..., 2]), 0.0)
    body = [0, *range(11, 17), *range(23, 33)]
    seen = sure[:, body] & (np.isfinite(a[:, body, 0]) | np.isfinite(b[:, body, 0]))
    return out, {'agree_pct': round(100 * float(ok[:, body].sum() / max(1, seen.sum()))), 'off_pct': round(100 * float(1 - same.mean()))}


def _jumps(t, hip, use, trunk):
    """Frames in which the hips are far from where they are just before and after. Even running through the picture is not a jump."""
    out = np.zeros(len(t), bool)
    k = np.flatnonzero(use)
    for i in k:
        w = k[np.abs(t[k] - t[i]) <= JUMP_S / 2]
        a, b = w[w < i], w[w > i]
        if min(len(a), len(b)) >= 3:
            ta, tb = np.median(t[a]), np.median(t[b])                             # on the line between where they were and where they will be
            at = np.median(hip[a], axis=0) + (t[i] - ta) / (tb - ta) * (np.median(hip[b], axis=0) - np.median(hip[a], axis=0))
            out[i] = np.linalg.norm(hip[i] - at) > JUMP * trunk
    return out


def notes(video: dict | None) -> list[str]:
    """What the coach has to know about how this clip could be read."""
    q = (video or {}).get('picture') or {}
    if not q:
        return []
    out = []
    if q['brightened']:
        out.append(f'The clip is dark (only {q["levels"]:.0f} grey levels between dark and light, 150 or more is normal), so the picture was made brighter before reading it. '
                   'Joints count only where two separate looks agreed.')
    elif bad := poor(video):
        out.append(f'The picture is {" and ".join(bad)}. Joints count only where two separate looks agreed.')
    if (q['people'] or 0) > 1:
        out.append(f'Up to {q["people"]} people are in the picture. ' + ('It is not clear who the athlete is: check in the video that the right person was followed.' if q['unclear'] else
                                                                        'The one who is largest, there the longest and moving the most was followed.'))
    if q['off_pct'] >= 10:
        out.append(f'In {q["off_pct"]} % of the frames nobody was found, the two looks were not on the same body, or the body jumped. Those frames are not used.')
    return out
