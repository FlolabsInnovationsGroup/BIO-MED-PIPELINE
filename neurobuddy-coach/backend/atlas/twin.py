"""Digital twin motion (owner 2026-12-21 21:11Z): the 3D Analysis Buddy's body moves through the athlete's own running,
lifting, cycling or swimming, replaying the pose track P03 (training) or P11 (competition) already measured.

Purely additive and OFF unless ATLAS_TWIN=1 (twin_routes.py installs nothing otherwise). Plan: "Moving 3D body:
architecture plan" and "Athlete digital twins plan" (choice B: mirror now, predictive later; body settings Regular
Model / CT scan).

What is calculated here, and only here (the browser draws, it does not measure):
- segment angles per frame from the 2D landmarks of ONE side camera: each body segment's angle in the plane of the
  video (the sagittal plane), measured from straight down (limbs, foot) or straight up (torso, head), positive towards
  the direction of travel. Same convention as gait._ang. Nothing sideways (frontal or transverse plane) is seen by one
  side camera, so nothing sideways is moved.
- the pelvis rising and falling (running only), as a fraction of the athlete's leg length in the video.
Landmarks are cleaned as in gait._clean (visibility >= 0.5, gaps up to 0.15 s bridged, 2nd-order Butterworth low-pass,
zero lag) but without its rule that the whole leg must be tracked, so a swimmer's arm still moves while the legs,
lost under water, are not invented: a segment that is not tracked keeps its resting pose relative to its parent.

The body is the Human Atlas reference body (BodyParts3D, CC BY 4.0). REST_JOINTS below are its joint centres, read
from the bounds of its bones (femur, tibia, talus, calcaneus, metatarsals, humerus, radius, ulna, metacarpals,
vertebrae, skull) on 2026-12-21; the model's left side is +x and it faces +z. Each body part is attached to the
segment of its bone or, for soft tissue, to the nearest segment (v2/twin.js); bones are rigid, so the rig moves them
as one piece. This is a DISPLAY of measured angles, not a musculoskeletal simulation: muscles do not bulge, joints do
not carry forces, and nothing is predicted.
"""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

import numpy as np

from . import exercise_form, gait, twin_pose
from .perf_common import is_pose_csv

ENGINE_VERSION = 'atlas-twin-motion/1.3.0'
MAX_FPS = 60.0                  # frames sent to the browser (a 120 fps clip is sent at 60)
GAP_S = 0.15                    # gaps bridged, as in gait._clean
MIN_RUN = 12                    # samples needed before a stretch is low-pass filtered

# (pipeline, module) -> sport of the movement model (sport_form.SPORTS); P11 reads the sport from its entry
SPORT_OF_MODULE = {('P03', 'gait'): 'running', ('P03', 'lifting'): 'weightlifting', ('P03', 'cycling'): 'cycling',
                   ('P03', 'swimming'): 'swimming'}
MODULES = tuple(SPORT_OF_MODULE) + (('P11', 'event'),)
SPORT_LABEL = {'running': 'Running', 'weightlifting': 'Lifting', 'cycling': 'Cycling', 'swimming': 'Swimming'}

# How the body is placed each frame (the video gives no absolute position):
#   bounce: running in place, the pelvis rising and falling as tracked;
#   ground: the lower foot stays on the floor (lifting);
#   seated: the pelvis stays where it is (cycling on a fixed bike; the bike is not drawn);
#   bench:  the body lies on a bench, the height set so that the feet reach the floor;
#   prone:  the body lies face down along the direction of travel (swimming; the body position is assumed).
PLACEMENT = {'running': 'bounce', 'weightlifting': 'ground', 'cycling': 'seated', 'swimming': 'prone'}

# segment -> (parent, proximal landmark(s), distal landmark(s), 'down' | 'up')
SEGMENTS = {
    'torso': (None, ('left_hip', 'right_hip'), ('left_shoulder', 'right_shoulder'), 'up'),
    'head': ('torso', ('left_shoulder', 'right_shoulder'), ('left_ear', 'right_ear'), 'up'),
    **{f'{seg}_{s[0]}': (par if par == 'torso' else f'{par}_{s[0]}', (f'{s}_{a}',), (f'{s}_{b}',), 'down')
       for s in ('left', 'right')
       for seg, par, a, b in (('thigh', 'torso', 'hip', 'knee'), ('shank', 'thigh', 'knee', 'ankle'),
                              ('foot', 'shank', 'heel', 'foot_index'), ('upperarm', 'torso', 'shoulder', 'elbow'),
                              ('forearm', 'upperarm', 'elbow', 'wrist'))},
}

POINTS = ('nose', 'left_ear', 'right_ear', 'left_shoulder', 'right_shoulder', 'left_elbow', 'right_elbow', 'left_wrist',
          'right_wrist', 'left_hip', 'right_hip', 'left_knee', 'right_knee', 'left_ankle', 'right_ankle', 'left_heel',
          'right_heel', 'left_foot_index', 'right_foot_index')

# Joint centres of the Human Atlas body in its own metres (left side; the right side is the mirror, x -> -x)
REST_JOINTS = {
    'hip_mid': (0.0, 0.885, -0.015), 'shoulder_mid': (0.0, 1.385, -0.025), 'neck': (0.0, 1.45, -0.045), 'ear_mid': (0.0, 1.587, -0.015), 'head_top': (0.0, 1.72, 0.0),
    'hip': (0.085, 0.885, -0.015), 'knee': (0.072, 0.455, -0.012), 'ankle': (0.070, 0.064, -0.022),
    'heel': (0.073, 0.012, -0.072), 'toe': (0.095, 0.015, 0.135),
    'shoulder': (0.175, 1.385, -0.025), 'elbow': (0.215, 1.120, -0.020), 'wrist': (0.255, 0.890, 0.000),
    'fingertip': (0.275, 0.732, 0.085),
}
# segment kind -> pivot joint, the two joints whose direction is matched to the video's (same landmarks as SEGMENTS),
# and the capsule (a line with a radius, in m) that claims soft tissue for the segment
RIG = {
    'torso': {'pivot': 'hip_mid', 'dir': ('hip_mid', 'shoulder_mid'), 'capsule': ('hip_mid', 'neck'), 'radius': 0.17},
    'head': {'pivot': 'neck', 'dir': ('shoulder_mid', 'ear_mid'), 'capsule': ('neck', 'head_top'), 'radius': 0.11},
    'thigh': {'pivot': 'hip', 'dir': ('hip', 'knee'), 'capsule': ('hip', 'knee'), 'radius': 0.085},
    'shank': {'pivot': 'knee', 'dir': ('knee', 'ankle'), 'capsule': ('knee', 'ankle'), 'radius': 0.055},
    'foot': {'pivot': 'ankle', 'dir': ('heel', 'toe'), 'capsule': ('heel', 'toe'), 'radius': 0.045},
    'upperarm': {'pivot': 'shoulder', 'dir': ('shoulder', 'elbow'), 'capsule': ('shoulder', 'elbow'), 'radius': 0.05},
    'forearm': {'pivot': 'elbow', 'dir': ('elbow', 'wrist'), 'capsule': ('elbow', 'fingertip'), 'radius': 0.045},
}
# bones are attached whole to one segment, by their name (soft tissue is assigned per vertex in the browser)
BONE_RULES = [   # (segment kind, words in the bone's name), first match wins; anything else on the trunk -> torso
    ('head', ('skull', 'cranium', 'mandible', 'maxilla', 'tooth', 'hyoid', 'atlas', 'axis', 'first cervical', 'second cervical',
              'third cervical', 'fourth cervical', 'fifth cervical', 'sixth cervical', 'frontal bone', 'parietal', 'occipital',
              'temporal bone', 'sphenoid', 'ethmoid', 'zygomatic', 'nasal', 'lacrimal', 'palatine', 'vomer', 'concha', 'ossicle',
              'malleus', 'incus', 'stapes')),
    ('thigh', ('femur', 'patella')),
    ('shank', ('tibia', 'fibula')),
    ('foot', ('talus', 'calcaneus', 'navicular', 'cuboid', 'cuneiform', 'metatarsal', 'of toe', 'toe', 'hallux', 'sesamoid bone of foot')),
    ('upperarm', ('humerus',)),
    ('forearm', ('radius', 'ulna', 'scaphoid', 'lunate', 'triquetrum', 'pisiform', 'trapezium', 'trapezoid', 'capitate', 'hamate',
                 'metacarpal', 'finger', 'thumb', 'of hand')),
]

# How the hand is turned. NOT MEASURED: the tracker gives the wrist but nothing reliable about the palm, so this is a
# display assumption per exercise. The reference body rests with its palms forward (anatomical position), and a side
# view only swings the arm, so without this the palms face backwards as soon as the arms are overhead. Degrees of
# pronation from that rest: 0 = palms as at rest (underhand), 90 = thumbs forward (neutral), 180 = overhand.
OVERHAND, NEUTRAL, UNDERHAND = 180.0, 90.0, 0.0
_NOT_MEASURED = 'How the hand is turned is not measured (the tracker sees the wrist, not the palm). '


def hands(sport: str, exercise: str | None = None) -> dict:
    """{pronation_deg, grip, note} for the arms of one clip, from the sport and the name of its condition."""
    low = re.sub(r'[^a-z0-9]+', '_', (exercise or '').lower())
    if sport == 'swimming':
        return {'pronation_deg': OVERHAND, 'grip': 'overhand', 'note': _NOT_MEASURED + 'It is drawn palm down when the arm reaches forward, as in front crawl.'}
    if sport == 'weightlifting':
        if re.search(r'underhand|supinated|reverse_grip', low):
            return {'pronation_deg': UNDERHAND, 'grip': 'underhand', 'note': _NOT_MEASURED + 'It is drawn with an underhand grip, from the name of the exercise.'}
        if exercise_form.find(sport, exercise):
            return {'pronation_deg': OVERHAND, 'grip': 'overhand', 'note': _NOT_MEASURED + 'It is drawn with an overhand grip, the usual one for this barbell lift.'}
        return {'pronation_deg': NEUTRAL, 'grip': 'neutral', 'note': _NOT_MEASURED + 'The usual grip for this lift is not known here, so the palms are drawn facing each other.'}
    return {'pronation_deg': NEUTRAL, 'grip': 'neutral', 'note': _NOT_MEASURED + 'The palms are drawn facing each other.'}


def enabled() -> bool:
    return os.environ.get('ATLAS_TWIN', '').strip() == '1'


def segment_kind(segment: str) -> str:
    return segment.rsplit('_', 1)[0] if segment.endswith(('_l', '_r')) else segment


def _joint(name: str, side: str | None) -> tuple[float, float, float]:
    x, y, z = REST_JOINTS[name]
    return (-x, y, z) if side == 'r' else (x, y, z)


def rest_angle(segment: str) -> float:
    """The segment's angle in the rest pose, same convention as the video angles (y up, travel = +z)."""
    kind, side = segment_kind(segment), (segment[-1] if segment.endswith(('_l', '_r')) else None)
    a, b = RIG[kind]['dir']
    pa, pb = _joint(a, side), _joint(b, side)
    dy, dz = pb[1] - pa[1], pb[2] - pa[2]
    return math.degrees(math.atan2(dz, dy if SEGMENTS[segment][3] == 'up' else -dy))


def rig() -> dict:
    """The rig the browser builds: segments, parents, pivots, capsules (rest pose of the Human Atlas body)."""
    segs = {}
    for seg, (parent, _p, _d, way) in SEGMENTS.items():
        kind = segment_kind(seg)
        side = seg[-1] if seg.endswith(('_l', '_r')) else None
        g = RIG[kind]
        segs[seg] = {'parent': parent, 'kind': kind, 'side': side, 'way': way, 'pivot': _joint(g['pivot'], side),
                     'capsule': [_joint(j, side) for j in g['capsule']], 'radius': g['radius'],
                     'rest_deg': round(rest_angle(seg), 3)}
        if kind == 'forearm':      # the hand turns about the line elbow -> wrist, so the measured wrist stays where it is
            segs[seg]['twist_end'] = _joint('wrist', side)
        if kind in ('upperarm', 'forearm'):
            segs[seg]['end'] = _joint('elbow' if kind == 'upperarm' else 'wrist', side)
    return {'version': ENGINE_VERSION, 'segments': segs, 'bone_rules': [[k, list(w)] for k, w in BONE_RULES],
            'model': 'Human Atlas (BodyParts3D 4.0, CC BY 4.0), adult male reference body', 'travel': '+z', 'left': '+x'}


def bone_segment(name: str) -> str | None:
    """Which segment kind a bone moves with (None = the trunk: torso)."""
    low = name.lower()
    for kind, words in BONE_RULES:
        if any(re.search(rf'\b{re.escape(w)}\b', low) for w in words):
            return kind
    return None


# ------------------------------------------------------------------ tracks

def read_cache(path: Path) -> dict:
    """A P03 pose cache (.pose-<key>.json beside the video, written by gait.GaitAdapter._video_track)."""
    c = json.loads(path.read_text())
    return {'fps': float(c['fps']), 't': np.asarray(c['t'], float),
            'xy': {k: np.asarray(v, float).reshape(-1, 2) for k, v in c['xy'].items()},
            'vis': {k: np.asarray(v, float) for k, v in c['vis'].items()}, 'meta': {}, 'form': c.get('form', 'video'),
            'video': c.get('video')}


def sport_of(pipeline_id: str, module_id: str, folder: Path, names: list[str]) -> str | None:
    """The movement model of a shelf: fixed per P03 part; P11 reads the sport typed in its entry."""
    if (pipeline_id, module_id) in SPORT_OF_MODULE:
        return SPORT_OF_MODULE[(pipeline_id, module_id)]
    if (pipeline_id, module_id) != ('P11', 'event'):
        return None
    for n in sorted(names):
        if n.lower().endswith('.json') and (folder / n).is_file():
            try:
                doc = json.loads((folder / n).read_text(encoding='utf-8', errors='replace'))
            except (ValueError, OSError):
                continue
            sport = str((doc or {}).get('sport') or '').strip().lower() if isinstance(doc, dict) else ''
            return sport if sport in PLACEMENT else None
    return None


def exercise_of(sport: str, protocol: str | None, folder: Path, names: list[str]) -> str:
    """The name of the condition; for a swim with the stroke typed in its entry behind it."""
    out = protocol or ''
    for n in sorted(names) if sport == 'swimming' else []:
        if n.lower().endswith('.json') and (folder / n).is_file():
            try:
                doc = json.loads((folder / n).read_text(encoding='utf-8', errors='replace'))
            except (ValueError, OSError):
                continue
            if isinstance(doc, dict) and doc.get('stroke'):
                return f"{out} {str(doc['stroke']).strip().lower()}".strip()
    return out


def find_track(folder: Path, names: list[str]) -> tuple[dict | None, str]:
    """The pose track of a shelf: the newest pose cache of its video, else a pose landmark CSV. -> (track, why not)."""
    vids = [n for n in names if n.lower().endswith(gait.VIDEO_SUFFIXES)]
    caches = sorted(folder.glob('.pose-*.json'), key=lambda p: p.stat().st_mtime, reverse=True) if folder.is_dir() else []
    if caches:
        try:
            return read_cache(caches[0]), ''
        except (ValueError, KeyError, OSError):
            return None, 'The stored pose track could not be read; run the comparison again.'
    for n in sorted(names):
        if n.lower().endswith(('.csv', '.txt')) and (folder / n).is_file():
            text = (folder / n).read_text(encoding='utf-8', errors='replace')
            if is_pose_csv(text):
                try:
                    return gait.parse_pose_csv(text), ''
                except Exception as exc:  # noqa: BLE001 (an adapter input error: the file is not usable)
                    return None, f'{n}: {exc}'
    if vids:
        return None, 'The video has not been pose-tracked yet: run this part\'s comparison once, then the body can move.'
    return None, 'No video or pose track on this shelf.'


def _uniform(track: dict) -> tuple[np.ndarray, float, dict]:
    """Landmarks on a uniform clock at <= MAX_FPS, gaps <= 0.15 s bridged, low-pass filtered per tracked stretch."""
    from scipy.signal import butter, filtfilt
    t = np.asarray(track['t'], float)
    fps = float(track['fps'])
    if len(t) < 2:
        raise ValueError('The track is too short.')
    out_fps = fps if fps <= MAX_FPS else fps / math.ceil(fps / MAX_FPS)
    tu = t[0] + np.arange(int(math.floor((t[-1] - t[0]) * out_fps + 1e-9)) + 1) / out_fps
    gap = GAP_S
    cutoff = min(8.0, 0.4 * out_fps)
    bb, aa = butter(2, cutoff / (out_fps / 2.0))
    res = {}
    for k in gait.LANDMARKS:
        xy = np.asarray(track['xy'].get(k, np.full((len(t), 2), np.nan)), float).reshape(-1, 2)
        vis = np.asarray(track['vis'].get(k, np.zeros(len(t))), float)
        ok = np.isfinite(xy).all(axis=1) & (vis >= gait.VIS_OK)
        r = np.full((len(tu), 2), np.nan)
        if ok.sum() >= 2:
            tk = t[ok]
            for c in range(2):
                r[:, c] = np.interp(tu, tk, xy[ok, c], left=np.nan, right=np.nan)
            # no bridging over gaps longer than GAP_S: distance to the nearest real sample on each side
            idx = np.searchsorted(tk, tu)
            prev = tk[np.clip(idx - 1, 0, len(tk) - 1)]
            nxt = tk[np.clip(idx, 0, len(tk) - 1)]
            exact = np.isclose(prev, tu) | np.isclose(nxt, tu)
            r[~exact & ((nxt - prev) > gap + 1e-9)] = np.nan
            # filter each finite stretch
            fin = np.isfinite(r).all(axis=1)
            i = 0
            while i < len(fin):
                if not fin[i]:
                    i += 1
                    continue
                j = i
                while j < len(fin) and fin[j]:
                    j += 1
                if j - i > MIN_RUN:
                    r[i:j] = np.column_stack([filtfilt(bb, aa, r[i:j, c]) for c in range(2)])
                i = j
        res[k] = r
    return tu, out_fps, res


def _facing(seg: dict, sport: str | None = None, form: str | None = None) -> int:
    """+1 when the athlete travels to the right of the image, -1 to the left (nose ahead of the ears, else toes ahead of heels).
    A swimmer lies along the direction of travel with the toes pointed BACK, so there the shoulders ahead of the hips decide.
    On a bench the athlete lies face up and the nose points at the ceiling: the side the hips are on decides."""
    if sport == 'swimming' or form == 'bench_press':
        body = _point(seg, ('left_shoulder', 'right_shoulder'))[:, 0] - _point(seg, ('left_hip', 'right_hip'))[:, 0]
        if np.isfinite(body).any() and abs(np.nanmedian(body)) > 1:
            return 1 if (np.nanmedian(body) > 0) == (sport == 'swimming') else -1
    ear = (seg['left_ear'] + seg['right_ear']) / 2
    v = np.nanmedian(seg['nose'][:, 0] - ear[:, 0]) if np.isfinite(seg['nose']).any() and np.isfinite(ear).any() else np.nan
    if not np.isfinite(v) or abs(v) < 1e-6:
        toe = np.concatenate([seg[f'{s}_foot_index'][:, 0] - seg[f'{s}_heel'][:, 0] for s in ('left', 'right')])
        v = np.nanmedian(toe) if np.isfinite(toe).any() else 1.0
    return 1 if (not np.isfinite(v) or v >= 0) else -1


def _point(seg: dict, names: tuple[str, ...]) -> np.ndarray:
    pts = [seg[n] for n in names]
    out = pts[0].copy()
    if len(pts) > 1:   # mid-point; if one side is lost, the other side alone
        a, b = pts
        both = np.isfinite(a).all(axis=1) & np.isfinite(b).all(axis=1)
        out = np.where(both[:, None], (a + b) / 2, np.where(np.isfinite(a).all(axis=1)[:, None], a, b))
    return out


def segment_angle(v: np.ndarray, d: int, way: str) -> np.ndarray:
    """Angle of 2D image vectors (x right, y down): from straight down ('down') or straight up ('up'), positive towards
    the direction of travel d (+1 right, -1 left), in degrees."""
    return np.degrees(np.arctan2(d * v[:, 0], v[:, 1] if way == 'down' else -v[:, 1]))


JOINTS = {   # joint angle = difference of two segment angles (degrees, sagittal plane), 0 in the standing rest pose
    'trunk': ('Trunk lean (forward +)', None),
    'hip_l': ('Left hip flexion', ('thigh_l', 'torso', 1)), 'hip_r': ('Right hip flexion', ('thigh_r', 'torso', 1)),
    'knee_l': ('Left knee flexion', ('thigh_l', 'shank_l', -1)), 'knee_r': ('Right knee flexion', ('thigh_r', 'shank_r', -1)),
    'ankle_l': ('Left ankle dorsiflexion', ('foot_l', 'shank_l', -1)), 'ankle_r': ('Right ankle dorsiflexion', ('foot_r', 'shank_r', -1)),
    'shoulder_l': ('Left shoulder flexion', ('upperarm_l', 'torso', 1)), 'shoulder_r': ('Right shoulder flexion', ('upperarm_r', 'torso', 1)),
    'elbow_l': ('Left elbow bend', ('forearm_l', 'upperarm_l', -1)), 'elbow_r': ('Right elbow bend', ('forearm_r', 'upperarm_r', -1)),
}
SWIM_ARM = 'arm round the shoulder (0 along the body, 90 down, 180 reaching forward, 270 up)'


def joint_label(key: str, sport: str | None = None) -> str:
    if sport == 'swimming' and key.startswith('shoulder'):
        return ('Left ' if key.endswith('_l') else 'Right ') + SWIM_ARM
    return JOINTS[key][0]


def _wrap(x):
    return (np.asarray(x, float) + 180.0) % 360.0 - 180.0


def joints(angles: dict, sport: str | None = None) -> dict:
    """Joint angles from segment angles. Down segments (thigh, shank, foot, arm) are measured from straight down and the
    torso from straight up, forward positive, so: hip = thigh + torso; knee = thigh - shank; ankle = foot - shank - 90;
    shoulder = upper arm + torso; elbow = |forearm - upper arm| (a side view cannot tell which way an elbow bends, as the
    arm can be turned). Wrapped to -180..180. Swimming: the arm turns full circles, so the shoulder is given as the arm's
    position round the shoulder, 0..360 (0 along the body towards the feet, 180 reaching forward)."""
    out = {}
    for key, (_label, rule) in JOINTS.items():
        if rule is None:
            out[key] = np.asarray(angles['torso'], float)
            continue
        a, b, sign = rule
        v = np.asarray(angles[a], float) + sign * np.asarray(angles[b], float)
        if key.startswith('ankle'):
            v = v - 90.0
        if sport == 'swimming' and key.startswith('shoulder'):
            out[key] = np.mod(v, 360.0)
        elif key.startswith('elbow'):
            out[key] = np.abs(_wrap(v))
        else:
            out[key] = _wrap(v)
    return out


def motion(track: dict, sport: str, exercise: str | None = None) -> dict:
    """Segment angles per frame for the browser rig. Known-answer tested in tests/atlas/test_twin.py."""
    if sport not in PLACEMENT:
        raise ValueError(f'No movement model for {sport}.')
    tu, fps, seg = _uniform(track)
    form = exercise_form.find(sport, exercise)
    d = _facing(seg, sport, form)
    angles, coverage = {}, {}
    for name, (_parent, prox, dist, way) in SEGMENTS.items():
        a = segment_angle(_point(seg, dist) - _point(seg, prox), d, way)
        angles[name] = a
        coverage[name] = round(float(np.isfinite(a).mean()), 3)
    assumed = []
    if sport == 'swimming':
        # the hips and legs are lost under water: the body is laid face down along the direction of travel, and
        # only the arms (tracked above the water) move. Stated on screen.
        angles['torso'] = np.full(len(tu), 90.0)
        assumed.append('torso')
        for name in list(angles):
            if segment_kind(name) in ('thigh', 'shank', 'foot'):
                angles[name] = np.full(len(tu), np.nan)
        angles['head'] = np.full(len(tu), np.nan)
    # what is drawn (twin_pose.py): holes and jumps bridged, hands on the bar, the full swim stroke. Never fed back into a report
    draw = twin_pose.drawn(angles, seg, sport, form, fps, d, REST_JOINTS, exercise)
    on_bar = sport == 'weightlifting' and form in twin_pose.BAR
    if sport == 'running':                 # a frame in which the tracker slipped, e.g. put both legs on one leg, has no angle
        for name, wrong in draw['dropped'].items():
            angles[name] = np.where(wrong, np.nan, angles[name])
    lift = None
    if PLACEMENT[sport] == 'bounce':
        pel = _point(seg, ('left_hip', 'right_hip'))
        legs = []
        for s in ('left', 'right'):
            th = np.linalg.norm(seg[f'{s}_knee'] - seg[f'{s}_hip'], axis=1)
            sh = np.linalg.norm(seg[f'{s}_ankle'] - seg[f'{s}_knee'], axis=1)
            legs.append(th + sh)
        leg = np.nanmedian(np.concatenate(legs))
        if np.isfinite(leg) and leg > 0 and np.isfinite(pel[:, 1]).any():
            lift = -(pel[:, 1] - np.nanmedian(pel[:, 1])) / leg      # + up, fraction of leg length

    def r(x):
        return [None if not np.isfinite(v) else round(float(v), 2) for v in x]
    jt = joints(angles, sport)
    if on_bar:           # the elbows point towards the camera: the angle in the picture is not the angle of the arm
        for k in jt:
            if k.startswith(('elbow', 'shoulder')):
                jt[k] = np.full(len(tu), np.nan)
    ranges = {}
    for k, v in jt.items():
        ok = v[np.isfinite(v)]
        ranges[k] = {'label': joint_label(k, sport), 'min': round(float(ok.min()), 1) if ok.size else None,
                     'max': round(float(ok.max()), 1) if ok.size else None, 'coverage': round(float(np.isfinite(v).mean()), 3),
                     'assumed': k == 'trunk' and 'torso' in assumed,
                     'side_on': on_bar and k.startswith(('elbow', 'shoulder'))}
    frames = {'t': [round(float(x - tu[0]), 4) for x in tu], 'angles': {k: r(v) for k, v in angles.items()},
              'joints': {k: r(v) for k, v in jt.items()}}
    frames['draw'] = {k: None if v is None else r(v) for k, v in draw['angles'].items()}
    if draw['arms']:
        frames['arms'] = {k: np.round(v, 3).tolist() for k, v in draw['arms'].items()}
    frames['estimated'] = {k: v.astype(int).tolist() for k, v in draw['estimated'].items()}
    if lift is not None:
        frames['lift'] = [None if not np.isfinite(v) else round(float(v), 4) for v in lift]
    # the tracked landmarks themselves (smoothed, on the same clock), so the page can draw the pose over the video or,
    # with no video, on its own beside the body
    frames['points'] = {k: [None if not np.isfinite(p).all() else [round(float(p[0]), 1), round(float(p[1]), 1)] for p in seg[k]]
                        for k in POINTS}
    hand = hands(sport, exercise)
    meta = track.get('meta') or {}
    video = track.get('video') if isinstance(track.get('video'), dict) else {}
    coord_w = _num(video.get('resized_width')) or _num(meta.get('frame_width')) or _num(video.get('width'))
    coord_h = (_num(video.get('height')) * coord_w / _num(video.get('width'))) if (coord_w and _num(video.get('width'))
                                                                                   and _num(video.get('height'))) else _num(meta.get('frame_height'))
    return {'engine_version': ENGINE_VERSION, 'sport': sport, 'sport_label': SPORT_LABEL[sport], 'placement': 'bench' if draw['scene'].get('bench') else PLACEMENT[sport],
            'fps': round(fps, 3), 'source_fps': round(float(track['fps']), 3), 'n_frames': len(tu),
            'duration_s': round(float(tu[-1] - tu[0]), 3), 'facing': 'right' if d > 0 else 'left',
            'coverage': coverage, 'assumed': assumed, 'joint_ranges': ranges, 'frames': frames,
            'hands': {**hand, 'assumed': True}, 'scene': draw['scene'],
            'limits': [*draw['notes'], hand['note'], *limits(sport)],
            'synthetic': str(meta.get('synthetic', '')).lower() == 'true',
            'video_t0': round(float(tu[0]), 4), 'coords': {'width': coord_w, 'height': coord_h}}


def _num(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def limits(sport: str) -> list[str]:
    common = ['One side camera: only movement in the plane of the video is replayed. Sideways movement (knee in or out, '
              'pelvic drop, trunk twist) is not seen and not moved.',
              'The body is the reference body (Regular Model), not this athlete\'s shape. Its segments turn to the measured '
              'angles; muscles do not bulge or stretch, and no forces are shown.',
              'This replays what was measured. It does not predict, diagnose or judge injury risk.']
    return {
        'running': ['Running is replayed in place, with the pelvis rising and falling as tracked.'],
        'weightlifting': ['The lower foot is kept on the floor. A bar or bench is only drawn to show the position; its size and weight are not the real ones.'],
        'cycling': ['The pelvis is held still, as on a saddle. The bike is not drawn.'],
        'swimming': ['The arms are tracked only while the camera can see them. The body is laid face down along the direction of travel '
                     '(assumed, not measured) and the head keeps its resting pose. The legs are not measured: a kick, where one is drawn, is an estimate.'],
    }[sport] + common
