"""Reading the body in real footage: dark, not sharp, or with other people in the picture (owner 2026-12-27: "You need to have the ability to read
footage even if it is in a dark place, or its not fully clear - because real data is like that!").

What happens to a clip before anything is measured (gait.video_landmarks with looks=2):
1. Scouting. About four pictures a second are searched for up to 4 people, one after the other. The athlete is the one who is large, is there for most of the clip and moves.
   When the athlete stays in a part of the picture, only that part is read, so the athlete is seen larger and others are left out. When the athlete moves past other people, the
   part goes along. With other people in the picture, frames in which the tracker was on somebody else are left out (follow), but never only because the
   scouting lost sight of the athlete: that took most of the frames away from the first real lifting clips.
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

With the main tracker (pose_rfdetr.py, "Two trackers" in the settings) the two looks of MediaPipe are the cross-check and settle() decides instead of 4: RF-DETR reads READ_FPS pictures a
second and gives the place of the joints; a joint counts when RF-DETR is very sure of it (SURE), or fairly sure and MediaPipe has it at the same place (FAIR and AGREE). Between those pictures the
movement comes from MediaPipe, shifted to where RF-DETR has the joint, as long as it stays near the way of RF-DETR, so nothing is cut off a fast swing. Heels and toes exist only in MediaPipe: they count when its two looks
agree on them and RF-DETR confirms the ankle. SURE and FAIR were set on 1 third of 334 photos of people with hand-marked joints and checked on the other two thirds.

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
WIDTHS = 1.3                    # trunk length / shoulder width, from the usual proportions of a body
SHAPE = 0.75                    # the shorter side of the part of the picture that the main tracker reads, of the longer one
ENOUGH = 0.9                    # of the pictures with somebody in it: below this the main tracker looks once more, only where it did find somebody (nearer)
LEFT_OUT, ODD, WINDOW = 10.0, 1.0, 150     # path: what a second without the athlete costs, what an unusual size costs, both in trunk lengths of movement; how many pictures with an answer it looks back
LEAST = 0.5                     # of the pictures with people: an athlete on one spot who was found less often was not really followed
SHOULDER, HIP = (11, 12), (23, 24)
READ_FPS = 15.0                 # pictures a second for the main tracker: it is slow, and MediaPipe carries the movement between them
SURE, FAIR = 0.08, 0.20         # error the main tracker expects of itself, of the trunk length: counts alone up to SURE, together with MediaPipe up to FAIR
ROUGH = 0.35                    # the same for when something moves (placed): a repetition moves a joint by at least this much of the trunk (start_align.REP_SIZE)
BRIDGE_S = 0.2                  # longest time between two pictures in which the main tracker has a joint that is carried over: one missed picture, not two
MAIN = (0, 7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28)     # what is used of the main tracker: nose, ears, arms, hips, legs down to the ankle
FEET = {29: 27, 30: 28, 31: 27, 32: 28}                               # heel and toe -> the ankle they hang on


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


def _size(x):
    """How large a body is in the picture, (..., 33, 3) -> trunk lengths in pixels. A trunk that points at the camera (a bench filmed from its end, a bend towards
    the phone) looks short, so the width of the shoulders counts too: a trunk is about WIDTHS times as long as the shoulders are wide."""
    sh, hip = x[..., list(SHOULDER), :2], x[..., list(HIP), :2]
    return np.maximum(np.linalg.norm(sh.mean(axis=-2) - hip.mean(axis=-2), axis=-1), WIDTHS * np.linalg.norm(sh[..., 0, :] - sh[..., 1, :], axis=-1))


def _trunk(row):
    """(middle of the hips, size) of one body: (33, 3) x, y, visibility."""
    return row[list(HIP), :2].mean(axis=0), float(_size(row))


def athlete(scout: list[list[np.ndarray]]) -> dict:
    """scout: per picture the bodies that were found, each (33, 3) in pixels.
    -> {'bodies': of the athlete, 'at': the pictures they are from, 'others': (picture, body) of everybody else, 'maybe': bodies that can be the athlete after a gap, 'people': the most in one picture, 'unclear'}"""
    most = max((len(x) for x in scout), default=0)
    if most <= 1:
        return {'bodies': [b for x in scout for b in x], 'at': [i for i, x in enumerate(scout) for _ in x], 'others': [], 'maybe': [], 'people': most, 'unclear': False}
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
    bodies, at = [b for _, b in ranked[0]], [i for i, _ in ranked[0]]
    hips, size = (np.array(x) for x in zip(*(_trunk(b) for b in bodies)))
    there = len(at) / sum(bool(x) for x in scout)
    on_one_spot = float(np.ptp(hips, axis=0).max()) < 3 * float(np.median(size))
    others = _somebody_else(ranked, float(np.median(size)))
    known = {id(b) for _, b in others}
    return {'bodies': bodies, 'at': at, 'others': others, 'maybe': [b for tr in ranked[1:] for _, b in tr if id(b) not in known], 'people': most, 'there_pct': round(100 * there),
            'unclear': first <= 0 or len(ranked) > 1 and second > 0.6 * first or on_one_spot and there < LEAST}


def _somebody_else(ranked, size) -> list[tuple[int, np.ndarray]]:
    """(picture, body) of the people who are certainly not the athlete: seen in the same picture as the athlete, or later on at the place of somebody who was.
    A piece that never shares a picture with the athlete can be the athlete, found again after a gap."""
    mine, place = {i for i, _ in ranked[0]}, lambda tr: np.median([_trunk(b)[0] for _, b in tr], axis=0)
    proven = [tr for tr in ranked[1:] if mine & {i for i, _ in tr}]
    big = lambda tr: float(np.median([_trunk(b)[1] for _, b in tr]))  # noqa: E731
    spots = [(place(tr), big(tr)) for tr in proven]
    same = [tr for tr in ranked[1:] if not mine & {i for i, _ in tr} and any(np.linalg.norm(place(tr) - x) < 0.8 * size and _alike(big(tr), y) for x, y in spots)]
    return [x for tr in proven + same for x in tr]


def _alike(size, other):
    """Can be the same person by size: somebody far behind the athlete is at the same place in the picture, but much smaller."""
    return (size > 0.6 * other) & (size < 1.67 * other)


def _link(tr, i, b) -> float | None:
    """How badly body b in picture i continues this person's way, in trunk lengths. None: not the same person."""
    (hip, size), (last, was) = _trunk(b), _trunk(tr[-1][1])
    if min(size, was) <= 0 or not _alike(size, was):
        return None
    limit = LINK_NEW if i - tr[-1][0] == 1 else LINK
    if len(tr) > 1:
        limit, step = LINK, tr[-1][0] - tr[-2][0]
        if step <= 2:                                                         # nobody is followed further than half a second without being seen
            ahead = last + (last - _trunk(tr[-2][1])[0]) / step * min(i - tr[-1][0], 2)
            stays = float(np.linalg.norm(hip - last)) / was + 0.5             # or stopped there: a lifter at the turning point
            off = min(float(np.linalg.norm(hip - ahead)) / was, stays)
            return off + abs(np.log(size / was)) if off < limit else None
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


def follow(t, looks: list[np.ndarray], who: dict, at_s: list[float]) -> int:
    """Empties the frames in which the tracker was on somebody else. at_s: when the scouted pictures were taken. looks and who: in the same pixels.
    A frame goes only for a reason: another person was seen at that place, or the athlete was seen somewhere else at that moment. That the scouting missed the athlete
    for a while is no reason. Only when others are in the picture and it is clear who the athlete is. -> % of the found frames that were emptied"""
    if who['people'] <= 1 or who['unclear'] or len(who['bodies']) < 2:
        return 0
    t, at_s = np.asarray(t, float), np.asarray(at_s, float)
    ts = at_s[who['at']]
    hips, size = (np.array(x) for x in zip(*(_trunk(b) for b in who['bodies'])))
    way, big = np.column_stack([np.interp(t, ts, hips[:, c]) for c in (0, 1)]), np.interp(t, ts, size)
    near = np.abs(t[:, None] - ts).min(axis=1) <= 0.6
    there, when = np.array([_trunk(b)[0] for _, b in who['others']]).reshape(-1, 2), at_s[[i for i, _ in who['others']]]
    their = np.array([_trunk(b)[1] for _, b in who['others']])
    had = gone = 0
    for x in looks:
        hip = x[:, list(HIP), :2].mean(axis=1)
        with np.errstate(invalid='ignore'):
            own = np.linalg.norm(hip - way, axis=1) / big
            far = np.where((np.abs(t[:, None] - when) <= 0.6) & _alike(_size(x)[:, None], their), np.linalg.norm(hip[:, None] - there, axis=2), np.inf) / big[:, None]
            other = far.min(axis=1, initial=np.inf)
            bad = (own >= 0.8) & (near | (other < 0.8))
        found = np.isfinite(hip[:, 0])
        had, gone = had + int(found.sum()), gone + int((bad & found).sum())
        x[bad] = np.nan
    return round(100 * gone / max(1, had))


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


def roomy(part, w: int, h: int):
    """The same part, not narrower than SHAPE of its length. The main tracker presses every picture into a square: in a narrow strip a body becomes so wide that the deepest part of a squat was lost."""
    if part is None:
        return None
    x0, y0, x1, y1 = part
    wide, high = min(w, max(x1 - x0, round(SHAPE * (y1 - y0)))), min(h, max(y1 - y0, round(SHAPE * (x1 - x0))))
    x0, y0 = (min(max(0, round((a + b - size) / 2)), most - size) for a, b, size, most in ((x0, x1, wide, w), (y0, y1, high, h)))
    return x0, y0, x0 + wide, y0 + high


def nearer(people: list[list[np.ndarray]], w: int, h: int):
    """Where to look again when the main tracker missed the athlete in many pictures: the part of the picture around everybody it did find. It brings every picture to one small size, so
    an athlete who fills a quarter of an upright phone picture is lost, and found again when only that part is read. Whoever is much larger or smaller than usual does not
    count: that is the athlete on the way to the phone, close to it. -> (x0, y0, x1, y1), or None: enough was seen, or there is no smaller part"""
    if not people or np.mean([bool(x) for x in people]) >= ENOUGH:
        return None
    bodies = [b for x in people for b in x if _trunk(b)[1] > 0]
    if len(bodies) < 5:
        return None
    hips, sizes = (np.array(x) for x in zip(*(_trunk(b) for b in bodies)))
    usual = _alike(sizes, size := float(np.median(sizes)))
    spot = usual & (np.linalg.norm(hips - np.median(hips[usual], axis=0), axis=1) < 3 * size)
    if spot.sum() < 0.7 * usual.sum():                                        # moves through the picture
        return None
    pts = np.concatenate([b[b[:, 2] >= 0.5, :2] for b, ok in zip(bodies, spot) if ok])
    if len(pts) < 20:
        return None
    (x0, y0), (x1, y1) = np.percentile(pts, 2, axis=0) - 0.8 * size, np.percentile(pts, 98, axis=0) + 0.8 * size
    x0, y0, x1, y1 = (int(round(v)) for v in (max(0, x0), max(0, y0), min(w, x1), min(h, y1)))
    x0, y0, x1, y1 = roomy((x0, y0, x1, y1), w, h)
    return (x0, y0, x1, y1) if min(x1 - x0, y1 - y0) >= 160 and (x1 - x0) * (y1 - y0) < CROP_BELOW * w * h else None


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
    length = (_size(a) + _size(b)) / 2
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


def pick(found: list[np.ndarray], when: float, who: dict, at_s: list[float], last=None):
    """The athlete among the people the main tracker found in one picture: nearest to the way that was scouted; when it is not clear who the athlete is,
    whoever continues the last one, else the largest. found, who and last: in the same pixels. -> body or None"""
    if not found:
        return None
    if who and who['people'] > 1 and not who['unclear'] and len(who['bodies']) >= 2:
        ts = np.asarray(at_s, float)[who['at']]
        x, y, size = (float(np.interp(when, ts, v)) for v in zip(*((*_trunk(b)[0], _trunk(b)[1]) for b in who['bodies'])))
        found = [b for b in found if _alike(_trunk(b)[1], size)]                # somebody small in the background is not taken for the athlete
        off = lambda b: float(np.linalg.norm(_trunk(b)[0] - (x, y)))  # noqa: E731
        near = min(found, key=off, default=None)
        seen = float(np.abs(ts - when).min()) <= 0.6                            # scouted at about this moment: whoever is elsewhere is somebody else
        return None if near is None or seen and off(near) > LINK * size else near
    if len(found) > 1 and last is not None:
        near = min(found, key=lambda b: float(np.linalg.norm(_trunk(b)[0] - _trunk(last)[0])))
        if np.linalg.norm(_trunk(near)[0] - _trunk(last)[0]) < _trunk(last)[1]:
            return near
    return max(found, key=lambda b: _trunk(b)[1])


def path(people: list[list[np.ndarray]], fps: float, who: dict | None = None) -> list:
    """The athlete in every picture of a clip in which the main tracker is unsure: of all its answers the row that moves least from picture to picture. A coat on the wall is an answer too, now and
    then even the surest one, but the athlete does not jump there and back. Everything is weighed for the whole clip at once; a picture may also be left out, and one without any answer costs nothing.
    fps: pictures a second. who: what athlete() found; when it knows the athlete among other people, answers elsewhere are not used, because somebody who stands still moves even less. -> body or None per picture"""
    size = float(np.median([_trunk(b)[1] for x in people for b in x] or [1.0])) or 1.0
    if who and who['people'] > 1 and not who['unclear'] and len(who['bodies']) >= 2:
        hips, size = np.array([_trunk(b)[0] for b in who['bodies']]), float(np.median([_trunk(b)[1] for b in who['bodies']])) or 1.0
        low, high = np.percentile(hips, 5, axis=0) - LINK * size, np.percentile(hips, 95, axis=0) + LINK * size
        near = lambda b: bool(((_trunk(b)[0] >= low) & (_trunk(b)[0] <= high)).all() and _alike(_trunk(b)[1], size))  # noqa: E731
    else:
        near = lambda b: True  # noqa: E731
    left = LEFT_OUT / fps
    spot = lambda b: np.concatenate([b[list(HIP), :2].mean(axis=0), b[list(SHOULDER), :2].mean(axis=0)]) / size  # noqa: E731
    kept = [(i, f) for i, x in enumerate(people) if (f := [b for b in x if near(b)])]
    before: list = []                                                         # per picture with an answer: (cost up to here, picture, body, the one before it, its number among the pictures with an answer, place)
    for n, (i, found) in enumerate(kept):
        new = []
        for b in found:
            x, big = spot(b), _trunk(b)[1] / size
            odd = ODD * abs(float(np.log(max(big, 0.05))))                    # somebody much larger or smaller than usual
            best = min(((c[0] + left * (n - c[4] - 1) + float(np.linalg.norm(x - c[5])), c) for row in before[-WINDOW:] for c in row), key=lambda c: c[0], default=None)
            new.append((odd + best[0], i, b, best[1], n, x) if best and best[0] < left * n else (odd + left * n, i, b, None, n, x))
        before.append(new)
    out: list = [None] * len(people)
    node = min((c for row in before for c in row), key=lambda c: c[0] + left * (len(kept) - 1 - c[4]), default=None)
    while node:
        out[node[1]] = node[2]
        node = node[3]
    return out


def settle(t, a, b, at, main):
    """Two trackers. a, b: the two looks of MediaPipe, (n, 33, 3). main: RF-DETR in the frames with the numbers at, (m, 33, 4): x, y, how likely the point can be placed, expected
    error in pixels; empty where nobody was found. All in the same pixels.
    -> (n, 33, 3) points, visibility 0 where a joint does not count; [MediaPipe alone, RF-DETR alone], for how far a value moves from one tracker to the other; and how it went:
    {'agree_pct': of the joints the main tracker could place, 'alone_pct': of those that count, without MediaPipe, 'off_pct': of its pictures that were left out as a whole}"""
    from scipy.interpolate import CubicSpline
    t, at, n = np.asarray(t, float), np.asarray(at, int), len(t)
    out, one, two = a.copy(), np.full((n, 33, 2), np.nan), np.full((n, 33, 2), np.nan)
    out[..., 2] = 0
    size = _size(main) if len(main) else np.zeros(0)
    good = np.isfinite(size) & (size > 0)
    if good.sum() < 3:
        return out, [one, two], {'agree_pct': 0, 'alone_pct': 0, 'off_pct': 100}
    trunk = float(np.median(size[good]))
    with np.errstate(invalid='ignore'):
        good &= (size > LENGTH[0] * trunk) & (size < LENGTH[1] * trunk)
        good &= ~_jumps(t[at], main[:, list(HIP), :2].mean(axis=1), good, trunk)
        same = [np.linalg.norm(x[at, :, :2] - main[..., :2], axis=-1) < AGREE * trunk for x in (a, b)]
        placed = good[:, None] & (main[..., 2] >= 0.5)
        ok = placed & ((main[..., 3] < SURE * trunk) | (main[..., 3] < FAIR * trunk) & (same[0] | same[1]))
    mutual = np.linalg.norm(a[..., :2] - b[..., :2], axis=-1) < AGREE * trunk   # the two looks of MediaPipe with each other
    steps, ankles = np.arange(n), {}
    for j in MAIN:
        good_at = np.flatnonzero(ok[:, j])
        if not len(good_at):
            continue
        xy, frames = main[good_at, j, :2], at[good_at]
        left = np.searchsorted(frames, steps, side='right') - 1                # the pictures with this joint just before and after each frame
        right = np.minimum(left + (frames[np.maximum(left, 0)] != steps), len(frames))
        use = (left >= 0) & (right < len(frames))
        left, right = np.where(use, left, 0), np.where(use, right, 0)
        span = t[frames[right]] - t[frames[left]]
        use &= span <= BRIDGE_S
        part = np.where(span > 0, (t - t[frames[left]]) / np.where(span > 0, span, 1), 0.0)[:, None]
        for run in np.split(np.arange(len(frames)), np.flatnonzero(np.diff(t[frames]) > BRIDGE_S) + 1):
            k = np.flatnonzero(use & (left >= run[0]) & (right <= run[-1]))
            two[k, j] = CubicSpline(t[frames[run]], xy[run])(t[k]) if len(run) >= 4 else np.column_stack([np.interp(t[k], t[frames[run]], xy[run, c]) for c in (0, 1)])
        moved = []
        for x, agree in zip((a, b), same):
            shift = np.where(agree[good_at, j, None], xy - x[frames, j, :2], np.nan)
            y = x[:, j, :2] + shift[left] + part * (shift[right] - shift[left])           # empty unless this look has the joint in the pictures before and after
            with np.errstate(invalid='ignore'):                                 # and between them it may not leave the way of the main tracker
                y[~(use & (np.linalg.norm(y - two[:, j], axis=1) < AGREE * trunk))] = np.nan
            moved.append(y)
        mine = [np.where(np.isfinite(y), x[:, j, :2], np.nan) for x, y in zip((a, b), moved)]
        # what MediaPipe says when it is asked alone: where its two looks agree, also when RF-DETR has the joint elsewhere, so that a real conflict shows in the values
        one[:, j] = np.where((use & mutual[:, j])[:, None], (a[:, j, :2] + b[:, j, :2]) / 2, _middle(mine))
        if j in FEET.values():
            ankles[j] = mine
        both = _middle(moved)
        out[use, j, :2] = np.where(np.isfinite(both), both, two[:, j])[use]
        out[use, j, 2] = np.minimum(main[good_at][left, j, 2], main[good_at][right, j, 2])[use]
    feet, _ = combine(t, a, b, 0)
    for j, ankle in FEET.items():
        if ankle not in ankles:
            continue
        soles = [x[:, j, :2] - y for x, y in zip((a, b), ankles[ankle])]        # the foot on its ankle, only from a look that has this ankle right
        sole = _middle(soles)
        use = (feet[:, j, 2] >= 0.5) & np.isfinite(sole).all(axis=1) & (out[:, ankle, 2] >= 0.5)
        first, second = np.where(np.isfinite(soles[0]), soles[0], sole), np.where(np.isfinite(soles[1]), soles[1], sole)
        one[use, j], two[use, j] = (one[:, ankle] + first)[use], (two[:, ankle] + second)[use]
        out[use, j, :2], out[use, j, 2] = (out[:, ankle, :2] + sole)[use], feet[use, j, 2]
    body = list(MAIN)
    alone = ok & ~(same[0] | same[1])
    return out, [one, two], {'agree_pct': round(100 * float(ok[:, body].sum() / max(1, placed[:, body].sum()))), 'alone_pct': round(100 * float(alone[:, body].sum() / max(1, ok[:, body].sum()))),
                             'off_pct': round(100 * float(1 - good.mean()))}


def placed(main) -> np.ndarray:
    """(n, 33) visibility of the main tracker's points when it reads alone: 0 where it cannot place the joint or expects to be off by more than ROUGH.
    Good enough for the time of a movement, not for an angle."""
    size = _size(main)
    trunk = float(np.nanmedian(size)) if np.isfinite(size).any() else np.nan
    with np.errstate(invalid='ignore'):
        return np.where(main[..., 3] < ROUGH * trunk, np.nan_to_num(main[..., 2]), 0.0)


def _middle(xs):
    """The mean of what is there: (n, 2) each."""
    has = np.array([np.isfinite(x) for x in xs])
    return np.where(has.any(axis=0), np.where(has, xs, 0).sum(axis=0) / np.maximum(has.sum(axis=0), 1), np.nan)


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
    rule = ('Joints count only where the main tracker was very sure, or fairly sure and the second tracker had them at the same place.' if 'alone_pct' in q else
            'Joints count only where two separate looks agreed.')
    if (video or {}).get('main_missing'):
        out.append('The main tracker (RF-DETR) is not installed on this server or does not start, so the clip was read by MediaPipe alone, twice. Expect fewer values, above all in dark or unclear clips.')
    if (video or {}).get('main_lost'):
        out.append('The main tracker (RF-DETR) did not see the athlete in most of the clip, so the clip was read by MediaPipe alone, twice. Check in the video that the right body was followed.')
    if q['brightened']:
        out.append(f'The clip is dark (only {q["levels"]:.0f} grey levels between dark and light, 150 or more is normal), so the picture was made brighter before reading it. ' + rule)
    elif bad := poor(video):
        out.append(f'The picture is {" and ".join(bad)}. ' + rule)
    if (q['people'] or 0) > 1:
        out.append(f'Up to {q["people"]} people are in the picture. ' + ('It is not clear who the athlete is: check in the video that the right person was followed.' if q['unclear'] else
                                                                        'The one who is largest, there the longest and moving the most was followed.'))
    if q.get('alone_pct', 0) >= 20:
        out.append(f'{q["alone_pct"]} % of the joints that count were found by the main tracker alone, because MediaPipe had them elsewhere or not at all. Values that rest on them were not confirmed by a second tracker.')
    if q['off_pct'] >= 10:
        out.append(f'In {q["off_pct"]} % of the frames nobody was found, {"the tracker was on somebody else, the body was suddenly larger or smaller" if "alone_pct" in q else "the two looks were not on the same body"}, or the body jumped. Those frames are not used.')
    return out
