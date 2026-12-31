"""Face scan lock for the athlete's Atlas (owner 2026-12-10: "the athlete will use facial recognition ... first to open
the link and then to log out").

The scan runs in the athlete's browser (@vladmandic/face-api, MIT): it turns a camera frame into a face descriptor of
128 numbers. No photo or video frame is sent or stored. The server keeps the athlete's enrolment descriptors (a face
template: biometric data, GDPR Art. 9, kept only with the athlete's explicit consent) sealed with AES-256-GCM, and
compares each new scan with them here, so the template never goes back to the browser.

Limits, said plainly to the owner: there is no liveness check, so a good photo or video of the athlete may pass; a
descriptor computed elsewhere can be sent instead of a live scan. The lock adds a face check to the secret link; it is
not bank-grade authentication.
"""
from __future__ import annotations

import math
import os

DIM = 128
ENROL_SCANS = 3


def threshold() -> float:
    """Largest Euclidean distance that counts as the same face. face-api's FaceMatcher uses 0.6; the Atlas is stricter."""
    try:
        v = float(os.environ.get('ATLAS_FACE_MATCH_MAX', '0.5'))
    except ValueError:
        v = 0.5
    return min(max(v, 0.3), 0.6)


def keep_days() -> int:
    """Days a face template is kept without use. ATLAS_FACE_KEEP_DAYS can shorten it, never lengthen it: the privacy
    policy promises 12 months at most."""
    try:
        v = int(os.environ.get('ATLAS_FACE_KEEP_DAYS', '') or 365)
    except ValueError:
        v = 365
    return min(max(v, 1), 365)


def enabled() -> bool:
    return os.environ.get('ATLAS_FACE_LOCK', '1').strip().lower() not in ('0', 'false', 'off', 'no')


def off_for(aid: str) -> bool:
    """ATLAS_LOCK_OFF_FOR: whole athlete ids, separated by commas, whose page opens with the link alone (owner 2026-12-31, for
    their own test athletes on the test version). Everyone else keeps the face scan or PIN. Empty = nobody. Anyone who has the
    link can open such a page, so this is not for real athletes."""
    return str(aid) in {x.strip() for x in os.environ.get('ATLAS_LOCK_OFF_FOR', '').split(',') if x.strip()}


def clean(d) -> list[float] | None:
    """A descriptor as sent by the browser: 128 finite numbers of a plausible size, else None."""
    if not isinstance(d, (list, tuple)) or len(d) != DIM:
        return None
    try:
        v = [float(x) for x in d]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(x) and abs(x) < 2 for x in v):
        return None
    n = math.sqrt(sum(x * x for x in v))
    if not 0.2 < n < 3:                       # face-api descriptors are close to unit length; zeros or noise are not
        return None
    return v


def distance(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def best(template: list[list[float]], d: list[float]) -> float:
    return min(distance(t, d) for t in template)


def consistent(scans: list[list[float]]) -> bool:
    """The enrolment scans must be the same face (every pair within the threshold)."""
    lim = threshold()
    return all(distance(a, b) <= lim for i, a in enumerate(scans) for b in scans[i + 1:])
