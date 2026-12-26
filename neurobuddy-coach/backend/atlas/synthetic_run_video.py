"""SYNTHETIC side video of a drawn runner, for trying the whole path from video to timeline without filming anyone.

The body follows the landmark tracks of synthetic_gait.py, whose cadence and angles are known, so what the pose model finds
can be compared with what was drawn. It is a drawing: it shows that the path works, not how exact pose tracking is on people.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import synthetic_gait

SKIN, SHIRT, SHORTS, SHOE, HAIR = (150, 180, 225), (170, 90, 40), (60, 45, 40), (50, 60, 210), (35, 45, 60)      # BGR


def _limb(cv2, img, a, b, ra, rb, colour):
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = b - a
    n = np.array([-d[1], d[0]]) / (np.linalg.norm(d) or 1)
    cv2.fillConvexPoly(img, np.int32([a + n * ra, b + n * rb, b - n * rb, a - n * ra]), colour, cv2.LINE_AA)
    for p, r in ((a, ra), (b, rb)):
        cv2.circle(img, tuple(np.int32(p)), int(r), colour, -1, cv2.LINE_AA)


def write(path: Path, *, runner: str = 'SR01', k: int = 1, seconds: float | None = None, flash_s: float | None = None, scale: float = 1.0) -> dict:
    """Draw session k of a synthetic runner as MP4, or as WebM, which a browser can play. flash_s: a light that comes on at that moment, the event to sync with.
    -> what was drawn: {fps, seconds, cadence}"""
    import cv2
    s = synthetic_gait.session(runner, k, seconds)
    w, h = int(1280 * scale), int(720 * scale)
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*('VP80' if Path(path).suffix == '.webm' else 'mp4v')), s['fps'], (w, h))
    if not out.isOpened():
        raise RuntimeError('This server cannot write this kind of video.')
    xy, L = s['xy'], synthetic_gait.LEG
    room = np.full((720, 1280, 3), (205, 210, 212), np.uint8)
    ground = int(np.median([xy[f'{x}_heel'][:, 1].max() for x in ('left', 'right')])) + 12
    room[ground:] = (120, 125, 128)
    shade = lambda c, f: tuple(int(x * f) for x in c)  # noqa: E731
    for i, t in enumerate(s['t']):
        img = room.copy()
        p = {n: xy[n][i] for n in synthetic_gait.LM}
        sh, hip = (p['left_shoulder'] + p['right_shoulder']) / 2, (p['left_hip'] + p['right_hip']) / 2
        for side, far in (('left', True), ('right', False)):
            f = 0.72 if far else 1.0
            if not far:                                                      # the trunk is between the two sides
                _limb(cv2, img, sh + [0, 0.05 * L], hip, 0.15 * L, 0.125 * L, SHIRT)
                _limb(cv2, img, sh - [0, 0.05 * L], p['nose'] - [14, -6], 0.05 * L, 0.05 * L, SKIN)
                head = (p['left_ear'] + p['right_ear']) / 2 + [8, 0]
                cv2.ellipse(img, tuple(np.int32(head)), (int(0.105 * L), int(0.135 * L)), 0, 0, 360, SKIN, -1, cv2.LINE_AA)
                cv2.ellipse(img, tuple(np.int32(head - [6, 0.05 * L])), (int(0.115 * L), int(0.1 * L)), 0, 160, 350, HAIR, -1, cv2.LINE_AA)
                cv2.circle(img, tuple(np.int32(p['nose'] - [2, 0])), int(0.022 * L), shade(SKIN, 0.92), -1, cv2.LINE_AA)
                cv2.circle(img, tuple(np.int32(p['nose'] - [14, 8])), 3, (40, 40, 40), -1, cv2.LINE_AA)
            _limb(cv2, img, p[f'{side}_hip'], p[f'{side}_knee'], 0.1 * L, 0.065 * L, shade(SKIN, f))
            mid = p[f'{side}_hip'] * 0.45 + p[f'{side}_knee'] * 0.55
            _limb(cv2, img, p[f'{side}_hip'], mid, 0.115 * L, 0.1 * L, shade(SHORTS, f))
            _limb(cv2, img, p[f'{side}_knee'], p[f'{side}_ankle'], 0.062 * L, 0.036 * L, shade(SKIN, f))
            _limb(cv2, img, p[f'{side}_heel'] - [0, 6], p[f'{side}_foot_index'] - [0, 5], 0.045 * L, 0.03 * L, shade(SHOE, f))
            # the arm swings against the leg of its own side
            knee = p[f'{side}_knee'] - p[f'{side}_hip']
            swing = -np.arctan2(knee[0], knee[1]) * 0.9
            s0 = p[f'{side}_shoulder'] + [0, 0.04 * L]
            elbow = s0 + 0.3 * L * np.array([np.sin(swing - 0.25), np.cos(swing - 0.25)])
            hand = elbow + 0.27 * L * np.array([np.sin(swing + 1.3), np.cos(swing + 1.3)])
            _limb(cv2, img, s0, elbow, 0.052 * L, 0.04 * L, shade(SKIN, f))
            _limb(cv2, img, elbow, hand, 0.038 * L, 0.028 * L, shade(SKIN, f))
            cv2.circle(img, tuple(np.int32(hand)), int(0.042 * L), shade(SKIN, f), -1, cv2.LINE_AA)
        if flash_s is not None and flash_s <= t < flash_s + 0.3:
            cv2.circle(img, (120, 120), 45, (60, 240, 255), -1, cv2.LINE_AA)
        cv2.putText(img, 'SYNTHETIC', (30, 700), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
        out.write(img if scale == 1 else cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA))
    out.release()
    return {'fps': s['fps'], 'seconds': len(s['t']) / s['fps'], 'cadence': s['cadence_model']}
