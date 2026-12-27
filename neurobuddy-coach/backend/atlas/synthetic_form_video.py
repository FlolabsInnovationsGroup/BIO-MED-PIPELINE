"""SYNTHETIC side videos of a drawn athlete doing the exercises of exercise_form.py, clear or spoiled the way a phone clip in a gym is.

Every joint angle that is drawn is known, so what the pose model and the measurements make of the clip can be compared with it, also when the same
clip is dark, blurred or grainy. It is a drawing: it shows whether the reading holds up when the picture gets worse, not how exact it is on people.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .synthetic_run_video import HAIR, SHIRT, SHOE, SHORTS, SKIN, _limb

W, H = 720, 1280
TRUNK, UPPER, FORE, THIGH, SHIN, FOOT = 250.0, 150.0, 125.0, 215.0, 210.0, 105.0      # px, the proportions of an adult
EXERCISES = ('back_squat', 'bench_press', 'overhead_press', 'bent_over_row')          # a drawn runner: synthetic_run_video.py
SPOILS = ('clear', 'dim', 'dark', 'very_dark', 'blurred', 'grainy', 'moving_camera_blur', 'backlight', 'dark_and_blurred')
STEEL, PLATE = (150, 150, 155), (45, 45, 50)
rad = np.radians


def _dir(a):
    """Unit vector a degrees from straight down, + to the right."""
    return np.array([np.sin(rad(a)), np.cos(rad(a))])


def _elbow(sh, hand, side):
    """The elbow between a shoulder and a hand (two-link arm), on the given side of the line between them."""
    v = hand - sh
    r = float(np.clip(np.linalg.norm(v), 30, UPPER + FORE - 0.5))
    a = np.arccos(np.clip((UPPER ** 2 + r ** 2 - FORE ** 2) / (2 * UPPER * r), -1, 1))
    c, s = np.cos(side * a), np.sin(side * a)
    u = v / (np.linalg.norm(v) or 1)
    return sh + UPPER * np.array([c * u[0] - s * u[1], s * u[0] + c * u[1]]), sh + r * u


def pose(exercise: str, k: float) -> dict:
    """The points of one moment. k: 0 at rest, 1 at the turning point of a repetition. The athlete faces right."""
    p = {}
    if exercise == 'back_squat':
        ank = np.array([330.0, 1090.0])
        shin, thigh, trunk = 5 + 27 * k, 5 + 90 * k, 5 + 33 * k                       # shin forward, thigh back from the knee, trunk forward
        knee = ank - SHIN * _dir(-shin)
        hip = knee - THIGH * _dir(thigh)
        sh = hip - TRUNK * _dir(-trunk)
        hand = sh + [18, 12]
        el, hand = _elbow(sh, hand + [30, 10], 1)
        bar = sh + [-14, -14]
    elif exercise == 'bench_press':
        hip, sh = np.array([420.0, 800.0]), np.array([420.0 - TRUNK, 790.0])
        knee, ank = hip + THIGH * _dir(75), hip + THIGH * _dir(75) + SHIN * _dir(-8)
        el, hand = _elbow(sh, sh + np.array([10 + 55 * k, -(UPPER + FORE - 4) * (1 - k) - 95 * k]), 1)
        bar = hand
    elif exercise == 'overhead_press':
        ank = np.array([350.0, 1130.0])
        knee, trunk = ank - SHIN * _dir(0), -2 - 8 * np.sin(np.pi * k)
        hip = knee - THIGH * _dir(0)
        sh = hip - TRUNK * _dir(-trunk)
        el, hand = _elbow(sh, sh + np.array([45 * (1 - k), -30 - (UPPER + FORE - 34) * k]), 1)
        bar = hand
    elif exercise == 'bent_over_row':
        ank, trunk = np.array([330.0, 1090.0]), 55 - 4 * k
        knee = ank - SHIN * _dir(-12)
        hip = knee - THIGH * _dir(28)
        sh = hip - TRUNK * _dir(-trunk)
        el, hand = _elbow(sh, sh + np.array([5 - 75 * k, (UPPER + FORE - 4) * (1 - k) + 120 * k]), 1)
        bar = hand
    else:
        raise ValueError(exercise)
    heel = ank + [-24, 26]
    for side, off in (('left', np.array([14.0, -8.0])), ('right', np.zeros(2))):              # the right side is nearer to the camera
        p |= {f'{side}_shoulder': sh + off, f'{side}_elbow': el + off, f'{side}_wrist': hand + off, f'{side}_hip': hip + off, f'{side}_knee': knee + off,
              f'{side}_ankle': ank + off, f'{side}_heel': heel + off, f'{side}_foot_index': heel + off + [FOOT, 6]}
    up = (sh - hip) / np.linalg.norm(sh - hip)
    front = np.array([-up[1], up[0]])
    if exercise == 'bent_over_row':                                                       # looks a little ahead, not straight down
        up = np.array([up[0] * 0.8 + 0.1, up[1] - 0.35])
        up /= np.linalg.norm(up)
        front = np.array([-up[1], up[0]])
    p['ears'], p['nose'], p['bar'] = sh + 78 * up + 4 * front, sh + 74 * up + 48 * front, bar
    p['left_ear'] = p['right_ear'] = p['ears']
    return p


def when(exercise, t, start=1.5, rep_s=2.6, n=5):
    """0 at rest, 1 at the turning point: n repetitions with rest before and after."""
    x = np.clip(np.asarray(t, float) - start, 0, n * rep_s)
    return (1 - np.cos(2 * np.pi * x / rep_s)) / 2


def _figure(cv2, img, p, plates):
    shade = lambda c, f: tuple(int(x * f) for x in c)  # noqa: E731
    sh, hip = p['right_shoulder'], p['right_hip']
    up = (sh - hip) / np.linalg.norm(sh - hip)
    for side in ('left', 'right'):
        f = 0.7 if side == 'left' else 1.0
        q = {k: p[f'{side}_{k}'] for k in ('shoulder', 'elbow', 'wrist', 'hip', 'knee', 'ankle', 'heel', 'foot_index')}
        if side == 'right':
            _limb(cv2, img, sh - 6 * up, hip, 52, 46, SHIRT)
            _limb(cv2, img, sh + 14 * up, p['ears'] - 20 * up, 20, 20, SKIN)
            angle = float(np.degrees(np.arctan2(up[0], -up[1])))
            head = p['ears'] + 0.18 * (p['nose'] - p['ears'])
            cv2.ellipse(img, tuple(np.int32(head)), (38, 48), angle, 0, 360, SKIN, -1, cv2.LINE_AA)
            cv2.ellipse(img, tuple(np.int32(head + 16 * up - 6 * (p['nose'] - p['ears']) / 48)), (41, 36), angle, 165, 350, HAIR, -1, cv2.LINE_AA)
            cv2.circle(img, tuple(np.int32(p['nose'] - 0.1 * (p['nose'] - p['ears']))), 8, shade(SKIN, 0.92), -1, cv2.LINE_AA)
            cv2.circle(img, tuple(np.int32(p['nose'] - 0.35 * (p['nose'] - p['ears']) + 14 * up)), 4, (40, 40, 40), -1, cv2.LINE_AA)
            cv2.circle(img, tuple(np.int32(p['ears'])), 8, shade(SKIN, 0.8), -1, cv2.LINE_AA)
        _limb(cv2, img, q['hip'], q['knee'], 38, 25, shade(SKIN, f))
        _limb(cv2, img, q['hip'], q['hip'] * 0.45 + q['knee'] * 0.55, 43, 36, shade(SHORTS, f))
        _limb(cv2, img, q['knee'], q['ankle'], 23, 13, shade(SKIN, f))
        _limb(cv2, img, q['heel'] + [0, -8], q['foot_index'] + [0, -5], 16, 11, shade(SHOE, f))
        _limb(cv2, img, q['shoulder'], q['elbow'], 21, 16, shade(SKIN, f))
        _limb(cv2, img, q['elbow'], q['wrist'], 15, 11, shade(SKIN, f))
        cv2.circle(img, tuple(np.int32(q['wrist'])), 15, shade(SKIN, f), -1, cv2.LINE_AA)
        if side == 'left' and plates:
            cv2.circle(img, tuple(np.int32(p['bar'] + [14, -8])), plates, PLATE, -1, cv2.LINE_AA)
    cv2.circle(img, tuple(np.int32(p['bar'])), 9, STEEL, -1, cv2.LINE_AA)


def spoil(img, how: str, rng, i: int = 0):
    """The same picture as a phone would film it in bad conditions. Darkness: less light, then the grain of the sensor, then 8 bits."""
    import cv2
    if how == 'clear':
        return img
    if how in ('dim', 'dark', 'very_dark', 'dark_and_blurred'):
        light, grain = {'dim': (0.35, 3), 'dark': (0.12, 5), 'very_dark': (0.05, 5), 'dark_and_blurred': (0.12, 5)}[how]
        if how == 'dark_and_blurred':
            img = cv2.GaussianBlur(img, (0, 0), 5)
        return np.clip(img * light + rng.normal(0, grain, img.shape), 0, 255).astype(np.uint8)
    if how == 'blurred':
        return cv2.GaussianBlur(img, (0, 0), 8)
    if how == 'grainy':
        return np.clip(img + rng.normal(0, 40, img.shape), 0, 255).astype(np.uint8)
    if how == 'moving_camera_blur':
        size = 31
        m = cv2.warpAffine(np.diag(np.full(size, 1.0)), cv2.getRotationMatrix2D((15, 15), 23.0 * i, 1), (size, size))
        return cv2.filter2D(img, -1, m / m.sum())
    if how == 'backlight':                                                                  # a bright window behind a dark athlete
        dark = np.clip(img * 0.18 + rng.normal(0, 4, img.shape), 0, 255)
        wall = (np.abs(img.astype(int) - np.array([205, 210, 212])).sum(axis=2) < 12)[..., None]
        return np.where(wall, 250, dark).astype(np.uint8)
    raise ValueError(how)


def write(path: Path, exercise: str, *, how: str = 'clear', fps: float = 30.0, reps: int = 5, rep_s: float = 2.6, plates: int = 0, seed: int = 1) -> dict:
    """-> what was drawn: {'t', 'k', 'xy': {point: (n, 2)}}"""
    import cv2
    t = np.arange(int((3 + reps * rep_s) * fps)) / fps
    k = when(exercise, t, n=reps, rep_s=rep_s)
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), fps, (W, H))
    if not out.isOpened():
        raise RuntimeError('This server cannot write this kind of video.')
    room = np.full((H, W, 3), (205, 210, 212), np.uint8)
    room[1125 if exercise != 'overhead_press' else 1165:] = (120, 125, 128)
    if exercise == 'bench_press':
        room[845:875, 60:470] = (60, 60, 70)
        room[875:1125, 110:130] = room[875:1125, 400:420] = (90, 90, 95)
    rng, seen = np.random.default_rng(seed), []
    for i, x in enumerate(k):
        p = pose(exercise, float(x))
        img = room.copy()
        _figure(cv2, img, p, plates)
        cv2.putText(img, 'SYNTHETIC', (20, 1260), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
        out.write(spoil(img, how, rng, i))
        seen.append(p)
    out.release()
    return {'fps': fps, 't': t, 'k': k, 'xy': {n: np.array([p[n] for p in seen]) for n in seen[0] if n not in ('ears', 'bar')}}
