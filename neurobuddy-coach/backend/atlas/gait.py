"""P03 Biomechanical / Gait and running: running footage or lab motion capture -> gait metrics per session.

Three input forms, each with its own metric IDs (never pooled in one baseline):

1. Running video (MP4, MOV, AVI, M4V, WEBM), filmed from the side (sagittal view), one runner in frame, treadmill or
   overground. MediaPipe Pose Landmarker (BlazePose GHUM, 33 landmarks, Apache-2.0 model) tracks the body in each
   frame; the analysed part is capped (default 20 s). The 2D landmarks are processed exactly like form 2.
2. Pose landmark CSV (same 2D landmarks, for example exported by a phone app or by Atlas itself): ``# fps:`` line,
   columns time_s and <landmark>_x, <landmark>_y in pixels, optional <landmark>_v (visibility 0-1).
3. Lab 3D motion capture summary (Running Injury Clinic JSON, CC BY 4.0): the descriptive variables that the
   dataset's own published MATLAB pipeline computed from marker data (Ferber et al., Sci Data 2024).

2D markerless method (forms 1-2), per frame after a 2nd-order zero-lag Butterworth low-pass (8 Hz, or 0.4 x fps):
- Direction of travel from the nose relative to the ears (or the toes relative to the heels).
- Foot contact: the coordinate method of Zeni, Richards & Higginson (Gait Posture 2008;27:710-4) finds each
  most-forward heel position relative to the pelvis; in running this comes slightly before touchdown (the swing
  leg pulls back first), so touchdown is the first frame after it where the lowest foot point (heel or toe) is
  within 2 % of leg length of the ground level, and toe-off is the first frame where it rises above that band.
  Ground level = 98th percentile of the lowest foot point within +-0.6 s of the frame (about one stride), and
  leg length is taken locally the same way, so a runner passing a still camera also works. If no foot-height
  contact follows a Zeni frame (camera panning or tilting fast), Zeni's frame is kept as the contact for cadence
  and angles, and that stride has no contact time. Zeni's toe-off (most backward toe) is not used: in running the foot keeps
  moving backward after it leaves the ground, so it would be late.
- Cadence (steps/min) = 60 / mean step time; stride time per leg; ground contact time = toe-off - contact and duty
  factor = contact / stride, only when the video has at least 50 frames/s (at 30 frames/s one frame is 33 ms,
  about 15 % of a running contact).
- Knee flexion = 180 deg - hip-knee-ankle angle: at contact and its peak during contact.
- Hip extension = largest angle of the thigh behind the trunk line (2D, relative to the trunk).
- Trunk forward lean = shoulder-midpoint to hip-midpoint line versus vertical (positive = forward).
- Foot angle at contact = heel-to-toe line versus horizontal (positive = toes up). Strike pattern by the
  thresholds of Altman & Davis (Gait Posture 2012;35:298-300): rearfoot > 8 deg, midfoot -1.6 to 8 deg,
  forefoot < -1.6 deg (approximate in 2D video: no standing reference, shoe shape included).
- Vertical oscillation of the pelvis per step, in % of leg length (the video is not calibrated, so no centimetres).
- Signed symmetry index (Robinson et al. 1987): SI = 100 x (left - right) / mean(left, right), for step time and
  peak knee flexion in contact; only when both legs are tracked with good visibility.
- Stride-to-stride variability (shown, not flagged): CV (SD n-1 / mean) of stride time, contact time (100+ fps) and
  peak knee flexion per leg, from 5+ strides; plus stride-by-stride left and right charts.
"""
from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import math
import os
import re
from pathlib import Path

import numpy as np

from . import body_motion, pose_looks, pose_rfdetr, render
from .adapter_base import Adapter, AdapterInputError, KIND_BY_METRIC, check_meta_date
from .baseline import MetricConfig
from .render import esc, num

ENGINE_VERSION = 'atlas-gait/1.2.0'             # body tracking and gait values: part of the key of every kept pose track
TRACKING = 2                    # how a clip is followed: kept points of another number are not used again
REPORT_VERSION = 'atlas-gait/1.4.0'             # 1.4: duty factor only together with contact time; 1.3: with two trackers (pose_rfdetr.py, pose_looks.py) and the form of the exercise (exercise_form.py)
VIDEO_SUFFIXES = ('.mp4', '.mov', '.avi', '.m4v', '.webm')
LANDMARKS = {'nose': 0, 'left_ear': 7, 'right_ear': 8, 'left_shoulder': 11, 'right_shoulder': 12, 'left_elbow': 13,
             'right_elbow': 14, 'left_wrist': 15, 'right_wrist': 16, 'left_hip': 23,
             'right_hip': 24, 'left_knee': 25, 'right_knee': 26, 'left_ankle': 27, 'right_ankle': 28, 'left_heel': 29,
             'right_heel': 30, 'left_foot_index': 31, 'right_foot_index': 32}
CORE = ('left_shoulder', 'right_shoulder', 'left_hip', 'right_hip', 'left_knee', 'right_knee', 'left_ankle',
        'right_ankle', 'left_heel', 'right_heel', 'left_foot_index', 'right_foot_index')
MODELS = {   # MediaPipe Pose Landmarker task files (Apache-2.0), pinned by SHA-256
    'full': ('https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_full/float16/1/pose_landmarker_full.task',
             '5134a3aad27a58b93da0088d431f366da362b44e3ccfbe3462b3827a839011b1'),
    'lite': ('https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task',
             '59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a'),
    'heavy': ('https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/1/pose_landmarker_heavy.task',
              '64437af838a65d18e5ba7a0d39b465540069bc8aae8308de3e318aad31fcbc7b'),
}
BEST = 'best'                      # two trackers: RF-DETR Keypoint reads the joints, MediaPipe heavy checks them and adds heels and toes
MODEL_DIR: Path | None = None      # set by api.install(); ATLAS_POSE_MODEL_DIR overrides
MIN_FPS_CONTACT = 50.0
VIS_OK = 0.5                       # a landmark is used in a frame only above this visibility
VIS_LEG = 0.6                      # both legs need this mean visibility for left/right symmetry
STRIKE = (8.0, -1.6)               # Altman & Davis 2012 foot strike angle thresholds (deg)


def _m(key, label, unit, method, pct=True):
    return MetricConfig(f'gait.{key}.{method}', label + (' (video 2D)' if method == 'pose2d' else ' (lab 3D)'), unit,
                        pct_meaningful=pct)


POSE_METRICS = [
    _m('cadence_spm', 'Cadence', 'steps/min', 'pose2d'),
    _m('stride_time_s', 'Stride time', 's', 'pose2d'),
    _m('contact_time_ms', 'Ground contact time', 'ms', 'pose2d'),
    _m('duty_factor_pct', 'Duty factor', '%', 'pose2d'),
    _m('knee_flex_contact_deg', 'Knee flexion at contact', 'deg', 'pose2d'),
    _m('knee_flex_peak_deg', 'Peak knee flexion in contact', 'deg', 'pose2d'),
    _m('hip_ext_peak_deg', 'Peak hip extension (relative to trunk)', 'deg', 'pose2d', pct=False),
    _m('trunk_lean_deg', 'Trunk forward lean', 'deg', 'pose2d', pct=False),
    _m('foot_angle_contact_deg', 'Foot angle at contact', 'deg', 'pose2d', pct=False),
    _m('vertical_osc_pct_leg', 'Vertical oscillation of the pelvis', '% leg length', 'pose2d'),
    _m('step_time_si_pct', 'Step time symmetry index (L-R)', '%', 'pose2d', pct=False),
    _m('knee_flex_si_pct', 'Knee flexion symmetry index (L-R)', '%', 'pose2d', pct=False),
]
LAB_METRICS = [
    _m('cadence_spm', 'Cadence', 'steps/min', 'mocap3d'),
    _m('stride_length_m', 'Stride length', 'm', 'mocap3d'),
    _m('contact_time_ms', 'Ground contact time', 'ms', 'mocap3d'),
    _m('duty_factor_pct', 'Duty factor', '%', 'mocap3d'),
    _m('knee_flex_peak_deg', 'Peak knee flexion in stance', 'deg', 'mocap3d'),
    _m('hip_ext_peak_deg', 'Peak hip extension', 'deg', 'mocap3d', pct=False),
    _m('foot_angle_contact_deg', 'Foot angle at touchdown', 'deg', 'mocap3d', pct=False),
    _m('vertical_osc_mm', 'Vertical oscillation of the pelvis', 'mm', 'mocap3d'),
    _m('hip_add_peak_deg', 'Peak hip adduction', 'deg', 'mocap3d', pct=False),
    _m('contact_si_pct', 'Contact time symmetry index (L-R)', '%', 'mocap3d', pct=False),
    _m('knee_flex_si_pct', 'Knee flexion symmetry index (L-R)', '%', 'mocap3d', pct=False),
]
METRICS = POSE_METRICS + LAB_METRICS
KIND_BY_METRIC.update({m.metric_id: 'measured-derived' for m in METRICS})
IN_POOR_FOOTAGE = ('cadence_spm', 'stride_time_s', 'trunk_lean_deg')      # the only ones that hold up in a dark, grainy or blurred clip (pose_looks.py)
BODY_METRICS = body_motion.metrics('running')       # arms, trunk and legs, each from the frames in which it was seen (body_motion.py)


def strike_pattern(angle):
    if angle is None:
        return None
    return 'rearfoot' if angle > STRIKE[0] else 'forefoot' if angle < STRIKE[1] else 'midfoot'


def si(left, right):
    if left is None or right is None or (left + right) == 0:
        return None
    return 100.0 * (left - right) / (0.5 * (left + right))


def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


VAR_MIN_STRIDES = 5


def cv_pct(xs):
    """Coefficient of variation (SD with n-1 / mean x 100) of 5+ finite values, else None."""
    xs = [float(x) for x in xs if x is not None and math.isfinite(x)]
    if len(xs) < VAR_MIN_STRIDES or not np.mean(xs):
        return None
    return float(np.std(xs, ddof=1) / np.mean(xs) * 100.0)


def stride_variability(legs: dict, contact_ok: bool) -> list[dict]:
    """Stride-to-stride variability per leg: CV of stride time, contact time (only at 100+ fps) and peak knee flexion.
    Shown, not flagged: 2D video has no published norms for these CVs."""
    rows = []
    for key, label, ok in (('stride_s', 'Stride time', True), ('contact_s', 'Ground contact time', contact_ok),
                           ('knee_peak', 'Peak knee flexion in contact', True)):
        if not ok:
            continue
        rows.append({'what': label, **{s: cv_pct([x.get(key) for x in legs[s]['strides']]) for s in ('left', 'right')},
                     'n': {s: len(legs[s]['strides']) for s in ('left', 'right')}})
    return rows


def _mean(xs):
    xs = [x for x in xs if x is not None and math.isfinite(x)]
    return float(np.mean(xs)) if xs else None


# ------------------------------------------------------------------ inputs -> 2D landmark tracks
def read_meta(text: str):
    meta, body = {}, []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith('#'):
            m = re.match(r'^#\s*([A-Za-z_]\w{0,40})\s*:\s*(.{0,300})$', s)
            if m:
                meta[m.group(1).lower()] = m.group(2).strip()
            continue
        body.append(s)
    return meta, body


def parse_pose_csv(text: str) -> dict:
    meta, body = read_meta(text)
    check_meta_date(meta)
    fps = _f(meta.get('fps'))
    if not fps or not 10 <= fps <= 1000:
        raise AdapterInputError('The pose CSV needs a "# fps: 60" line (frames per second, 10-1000).')
    rows = list(csv.reader(io.StringIO('\n'.join(body))))
    if len(rows) < 2:
        raise AdapterInputError('The pose CSV has no frames.')
    header = [h.strip().lower() for h in rows[0]]
    missing = [n for n in CORE if f'{n}_x' not in header or f'{n}_y' not in header]
    if missing:
        raise AdapterInputError('Pose CSV is missing landmark columns: ' + ', '.join(f'{n}_x/{n}_y' for n in missing[:4])
                                + ('...' if len(missing) > 4 else '') + '. Use the template.')
    norm = str(meta.get('coords', 'px')).lower().startswith('norm')
    w, h = _f(meta.get('frame_width')), _f(meta.get('frame_height'))
    if norm and not (w and h):
        raise AdapterInputError('Normalised coordinates need "# frame_width:" and "# frame_height:" lines (pixels).')
    n = len(rows) - 1
    xy = {k: np.full((n, 2), np.nan) for k in LANDMARKS}
    vis = {k: np.zeros(n) for k in LANDMARKS}
    ti = header.index('time_s') if 'time_s' in header else None
    t = np.arange(n) / fps
    for i, r in enumerate(rows[1:]):
        if ti is not None:
            tv = _f(r[ti]) if ti < len(r) else None
            if tv is not None:
                t[i] = tv
        for k in LANDMARKS:
            if f'{k}_x' not in header:
                continue
            x = _f(r[header.index(f'{k}_x')]) if header.index(f'{k}_x') < len(r) else None
            y = _f(r[header.index(f'{k}_y')]) if header.index(f'{k}_y') < len(r) else None
            if x is None or y is None:
                continue
            if norm:
                x, y = x * w, y * h
            xy[k][i] = (x, y)
            vi = header.index(f'{k}_v') if f'{k}_v' in header else None
            vis[k][i] = _f(r[vi]) if vi is not None and vi < len(r) and _f(r[vi]) is not None else 1.0
    if np.any(np.diff(t) <= 0):
        raise AdapterInputError('time_s must increase from frame to frame.')
    return {'fps': fps, 't': t, 'xy': xy, 'vis': vis, 'meta': meta, 'form': 'pose landmark CSV'}


def _model_folder() -> Path:
    return Path(os.environ.get('ATLAS_POSE_MODEL_DIR') or (MODEL_DIR or Path.home() / '.atlas-models'))


def main_tracker() -> str:
    """Which main tracker this server has: the start of the SHA-256 of its file, or '' when it is not there. Part of the key of kept points, of jobs and of clips that went in by
    themselves, so a clip is read again when the tracker arrives later."""
    return pose_rfdetr.SHA256[:12] if pose_rfdetr.tracker(_model_folder()) else ''


def _model_path(name: str) -> Path:
    url, sha = MODELS[name]
    folder = _model_folder()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / Path(url).name.replace('.task', f'_{name}.task')
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
        return path
    import httpx
    try:
        data = httpx.get(url, timeout=120, follow_redirects=False).raise_for_status().content
    except Exception as exc:
        raise AdapterInputError(f'Could not download the pose model ({type(exc).__name__}). Upload a pose CSV instead.') from exc
    if hashlib.sha256(data).hexdigest() != sha:
        raise AdapterInputError('The downloaded pose model failed its SHA-256 check; nothing was analysed.')
    tmp = path.with_suffix('.part')
    tmp.write_bytes(data)
    tmp.replace(path)
    return path


def probe_video(path: Path) -> dict:
    try:
        import cv2
    except ImportError as exc:
        raise AdapterInputError('Video analysis needs OpenCV and MediaPipe on the server. Upload a pose CSV instead.') from exc
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            raise AdapterInputError(f'{path.name} could not be opened as a video (codec not supported?). Try MP4 (H.264).')
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        ok, _ = cap.read()
    finally:
        cap.release()
    if not ok:
        raise AdapterInputError(f'{path.name} has no readable frames.')
    if not 10 <= fps <= 1000:
        raise AdapterInputError(f'{path.name} reports {fps:g} frames/s; expected 10-1000.')
    dur = frames / fps if frames else None
    if dur is not None and dur < 3:
        raise AdapterInputError(f'{path.name} is {dur:.1f} s long; at least 3 s of running (about 4 strides) are needed.')
    return {'fps': fps, 'frames': frames, 'width': w, 'height': h, 'duration_s': dur}


def _open_at(path: Path, info: dict, start_s: float):
    import cv2
    cap = cv2.VideoCapture(str(path))
    if start_s > 0:
        if info.get('duration_s') and start_s >= info['duration_s'] - 3:
            cap.release()
            raise AdapterInputError(f'The clip is {info["duration_s"]:.1f} s long; start the analysis earlier than {start_s:g} s.')
        cap.set(cv2.CAP_PROP_POS_MSEC, start_s * 1000.0)
    return cap


def _frames(cap, info: dict, start_s: float, max_seconds: float, sample_fps: float | None):
    """(milliseconds, picture) from start_s on; time from the decoder's frame timestamps."""
    import cv2
    i, last_ms, due = 0, -1, 0.0
    while True:
        ok = cap.grab()
        if not ok:
            return
        t_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
        t_ms = int(round(t_ms)) if t_ms and t_ms > last_ms else int(round(start_s * 1000.0 + i * 1000.0 / info['fps']))
        if t_ms <= last_ms:
            t_ms = last_ms + 1
        last_ms = t_ms
        if t_ms / 1000.0 < start_s:
            continue
        if t_ms / 1000.0 > start_s + max_seconds:
            return
        i += 1
        if sample_fps:
            if t_ms / 1000.0 < due - 0.5 / info['fps']:
                continue
            due = max(due + 1 / sample_fps, t_ms / 1000.0)
        ok, frame = cap.retrieve()
        if ok:
            yield t_ms, frame


def _bodies(res, w: float, h: float) -> list:
    """The bodies the model found, each (33, 3): x, y in pixels and visibility."""
    return [np.array([(p.x * w, p.y * h, p.visibility if p.visibility is not None else 1.0) for p in body[:33]]) for body in res.pose_landmarks or []]


def _look(main, path: Path, info: dict, start_s: float, max_seconds: float, fps: float, *, least: float = pose_rfdetr.PERSON, part=None, every: bool = False):
    """Everybody the main tracker finds, about fps pictures a second, in the part of the picture that is given. every: also the answers that are nearly the same. -> (seconds, bodies per picture in pixels of the whole picture, its width and height)"""
    import cv2
    ts, people, whole, cap = [], [], (info['width'], info['height']), _open_at(path, info, start_s)
    try:
        for t_ms, frame in _frames(cap, info, start_s, max_seconds, fps):
            whole = frame.shape[1], frame.shape[0]
            x0, y0, x1, y1 = part or (0, 0, *whole)
            img = frame[y0:y1, x0:x1]
            k = min(1.0, 960 / img.shape[1])
            img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img
            found = main(pose_looks.brighten(img, pose_looks.light(img)[0]), least, *([pose_rfdetr.CLOSE] if every else []))[:None if every else pose_looks.PEOPLE]
            people.append([np.column_stack([b[:, 0] / k + x0, b[:, 1] / k + y0, b[:, 2], b[:, 3] / k]) for b in found])
            ts.append(t_ms / 1000.0)
    finally:
        cap.release()
    return ts, people, whole


def _where(main, path: Path, info: dict, start_s: float, max_seconds: float):
    """Where the athlete is, about SCOUT_FPS pictures a second. When the main tracker misses the athlete in many of them, it looks again only where it did find somebody, and once more when that
    leaves a smaller part. -> (seconds, bodies per picture, size of the picture, the part it looked at or None)"""
    ts, people, whole = _look(main, path, info, start_s, max_seconds, pose_looks.SCOUT_FPS)
    part = None
    for _ in range(2):
        seen = sum(map(bool, people))
        near = pose_looks.nearer(people, *whole)
        if near is None or part and _area(near) > 0.8 * _area(part):
            break
        _, again, _ = _look(main, path, info, start_s, max_seconds, pose_looks.SCOUT_FPS, least=pose_rfdetr.HIDDEN, part=near)
        if sum(map(bool, again)) <= seen:
            break
        people, part = again, near
    return ts, people, whole, part


def _area(part) -> int:
    return (part[2] - part[0]) * (part[3] - part[1])


def video_landmarks(path: Path, *, model: str = 'full', max_seconds: float = 20.0, max_width: int = 960,
                    start_s: float = 0.0, sample_fps: float | None = None, looks: int = 1, scout: bool | None = None) -> dict:
    """MediaPipe Pose Landmarker (VIDEO mode) on up to ``max_seconds`` of the clip from ``start_s``. Pixel coordinates of the
    resized frame; time from the decoder's frame timestamps. sample_fps: look at about this many frames a second instead of all.
    looks=2: read every frame twice; what is measured uses this. scout: find the athlete among other people first, always
    with two looks. With either of them a dark picture is made brighter first (pose_looks.py).
    model='best' with looks=2: RF-DETR finds the people and reads the joints, MediaPipe heavy is the cross-check (pose_looks.settle). Without the RF-DETR file: MediaPipe heavy alone."""
    try:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision
    except (ImportError, OSError) as exc:
        raise AdapterInputError('Video pose tracking is not available on this server (MediaPipe or a system library such '
                                f'as libEGL is missing: {type(exc).__name__}). Upload a pose landmark CSV instead.') from exc
    info = probe_video(path)
    scale = min(1.0, max_width / max(1, info['width']))
    scout = looks == 2 if scout is None else scout
    careful = scout or looks == 2
    asked, main, lost = model, None, False
    if model == BEST:
        model, main = 'heavy', pose_rfdetr.tracker(_model_folder()) if looks == 2 else None

    def landmarker(mode):
        try:
            return vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
                base_options=mp_python.BaseOptions(model_asset_path=str(_model_path(model))), running_mode=mode, num_poses=1,
                min_pose_detection_confidence=0.5, min_tracking_confidence=0.5))
        except (OSError, RuntimeError) as exc:
            raise AdapterInputError('Video pose tracking could not start on this server (a system library such as '
                                    'libEGL may be missing). Upload a pose landmark CSV instead.') from exc

    def picture(img, width):
        k = min(1.0, width / img.shape[1])
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img
        bright, levels = pose_looks.light(img)
        return pose_looks.brighten(img, bright) if careful else img, bright, levels, k

    as_mp = lambda img: mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(img, cv2.COLOR_BGR2RGB))  # noqa: E731
    box, who, along, seen_at = None, None, None, []
    near = None
    while scout:
        if main:
            seen_at, people, whole, near = _where(main, path, info, start_s, max_seconds)
            people = [[b[:, :3] for b in x] for x in people]
        else:
            cap, people, seen_at = _open_at(path, info, start_s), [], []
            try:
                with landmarker(vision.RunningMode.IMAGE) as lm:
                    for t_ms, frame in _frames(cap, info, start_s, max_seconds, pose_looks.SCOUT_FPS):
                        img, *_ = picture(frame, max_width)
                        found = pose_looks.everyone(img, lambda view: _bodies(lm.detect(as_mp(view)), view.shape[1], view.shape[0]))
                        whole = frame.shape[1], frame.shape[0]
                        for b in found:
                            b[:, :2] *= frame.shape[1] / img.shape[1]
                        people.append(found)
                        seen_at.append(t_ms / 1000.0)
            finally:
                cap.release()
        if main and sum(map(bool, people)) < pose_looks.LEAST * len(people):              # the main tracker does not see a person here: MediaPipe does the whole clip, and the report says so
            main, near, lost = None, None, True
            continue
        who = pose_looks.athlete(people)
        box = pose_looks.part_of(who['bodies'] + who['maybe'], *whole) if people and not who['unclear'] else None
        along = pose_looks.moving_part(who, seen_at, *whole) if people and box is None else None
        box = None if along else near or box                               # near: the part in which the main tracker, after it had missed the athlete, saw the most
        break
    first, second, ts, lights, textures, around = [], [], [], [], [], []
    answers, hard = [], bool(main and near and not along and not who['unclear'])                             # hard to see: which answer is the athlete is decided at the end (pose_looks.path)
    at, joints, last, due = [], [], None, 0.0                                         # the frames the main tracker read
    cap = _open_at(path, info, start_s)
    try:
        with landmarker(vision.RunningMode.VIDEO) as lm, (landmarker(vision.RunningMode.VIDEO) if looks == 2 else contextlib.nullcontext()) as lm2:
            for t_ms, frame in _frames(cap, info, start_s, max_seconds, sample_fps):
                x0, y0, x1, y1 = along(t_ms / 1000.0) if along else box or (0, 0, frame.shape[1], frame.shape[0])
                img, bright, levels, k = picture(frame[y0:y1, x0:x1], max_width)
                h, w = img.shape[:2]

                def look(tracker, view, back=lambda row: row, k=k, x0=x0, y0=y0, w=w, h=h, t_ms=t_ms):
                    found = _bodies(tracker.detect_for_video(as_mp(view), t_ms), w, h)
                    if not found:
                        return np.full((33, 3), np.nan)
                    return whole_frame(back(found[0]))

                def whole_frame(row, k=k, x0=x0, y0=y0, to=scale):                          # in the picture of the whole frame, whatever part was read
                    row[:, :2] = (row[:, :2] / k + [x0, y0]) * to
                    return row

                if main and t_ms / 1000.0 >= due - 0.5 / info['fps']:
                    due = max(due + 1 / pose_looks.READ_FPS, t_ms / 1000.0)
                    at.append(len(ts))
                    if hard:
                        answers.append([whole_frame(x, to=1.0) * [1, 1, 1, 1 / k] for x in main(img, pose_rfdetr.HIDDEN, pose_rfdetr.CLOSE)])
                    body = None if hard else pose_looks.pick([whole_frame(x, to=1.0) for x in main(img, pose_rfdetr.HIDDEN)], t_ms / 1000.0, who, seen_at, last)
                    last = last if body is None else body
                    joints.append(np.full((33, 4), np.nan) if body is None else body * [scale, scale, 1, scale / k])

                first.append(look(lm, img))
                if lm2 is not None:
                    second.append(look(lm2, cv2.flip(img, 1), lambda row, w=w: pose_looks.unmirror(row, w)))
                    if len(ts) % 15 == 0:
                        raw = cv2.resize(frame[y0:y1, x0:x1], (w, h), interpolation=cv2.INTER_AREA) if k < 1 else frame[y0:y1, x0:x1]
                        spot = (first[-1][:, :2] / scale - [x0, y0]) * k
                        if np.isfinite(spot).all():                                           # the light where the athlete is: a small person before a bright wall is not in the dark
                            (sx0, sy0), (sx1, sy1) = np.clip(spot.min(axis=0), 0, [w, h]).astype(int), np.clip(spot.max(axis=0), 0, [w, h]).astype(int)
                            if min(sx1 - sx0, sy1 - sy0) >= 20:
                                around.append(pose_looks.light(raw[sy0:sy1, sx0:sx1])[1])
                        textures.append(pose_looks.texture(raw))
                ts.append(t_ms / 1000.0)
                lights.append((bright, levels))
    finally:
        cap.release()
    if not first:
        raise AdapterInputError(f'No frames could be decoded from {path.name}.')
    a, b, t = np.asarray(first), np.asarray(second), np.asarray(ts, float)
    if who:
        for body in (*who['bodies'], *who['maybe'], *(b for _, b in who['others'])):
            body[:, :2] *= scale
        gone = pose_looks.follow(t, [a, b] if looks == 2 else [a], who, seen_at)
        if main:
            if hard:
                joints = [np.full((33, 4), np.nan) if x is None else x * [scale, scale, 1, scale] for x in pose_looks.path(answers, min(pose_looks.READ_FPS, info['fps']), who)]
            joints = np.asarray(joints)
            gone = 0 if hard else pose_looks.follow(t[at], [joints], who, seen_at)
            has = lambda x: float(np.isfinite(x[:, 0, 0]).mean())  # noqa: E731
            if has(joints) < pose_looks.LEAST * has(a[at]):                                   # it saw people while searching, but then mostly not the athlete
                main, lost = None, True
                gone = pose_looks.follow(t, [a, b], who, seen_at)
    found = int(np.isfinite(a[:, 0, 0]).sum()) if not main else round(len(t) * float(np.isfinite(joints[:, 0, 0]).mean()))
    points = lambda arr: {k: arr[:, j, :2].copy() for k, j in LANDMARKS.items()}  # noqa: E731
    out = {'fps': info['fps'], 't': t, 'meta': {}, 'form': 'video (MediaPipe Pose)',
           'video': {**info, 'analysed_s': round(float(t[-1] - t[0]), 2) if len(t) > 1 else 0, 'analysed_from_s': round(float(start_s), 2), 'analysed_frames': len(t),
                     'frames_with_pose': found, 'model': f'pose_landmarker_{model} (MediaPipe Tasks)',
                     'model_sha256': MODELS[model][1], 'resized_width': int(round(info['width'] * scale))}}
    if looks == 2:
        bright, levels = (float(x) for x in np.median(lights, axis=0))
        levels = max(levels, float(np.median(around)) if around else 0.0)
        grain, blur = (float(x) for x in np.median(textures, axis=0))
        if main:
            a, alone, how = pose_looks.settle(t, a, b, at, joints)
            out['looks'] = [points(x) for x in alone]
            out['rough'] = {'t': t[at], 'xy': points(joints), 'vis': dict(zip(LANDMARKS, pose_looks.placed(joints)[:, list(LANDMARKS.values())].T))}      # for counting only (body_motion._count)
            out['form'] = 'video (RF-DETR Keypoint + MediaPipe Pose)'
            out['video'] |= {'main': 'RF-DETR Keypoint preview, 384 px', 'main_sha256': pose_rfdetr.SHA256, 'main_pictures': len(at)}
        else:
            out['looks'] = [points(a), points(b)]
            a, how = pose_looks.combine(t, a, b, info['fps'])
            if asked == BEST:
                out['video']['main_lost' if lost else 'main_missing'] = True
        out['video']['picture'] = {'bright': round(bright), 'levels': round(levels, 1), 'brightened': bright < pose_looks.BRIGHT, 'too_dark': levels < pose_looks.TOO_DARK and bright < pose_looks.BRIGHT,
                                   'grain_pct': round(100 * grain / max(levels, 1.0), 1), 'blur': round(blur, 2),
                                   'people': who['people'] if who else None, 'unclear': bool(who and who['unclear']), 'part': 'along' if along else list(box) if box else None,
                                   'athlete_pct': who.get('there_pct', 100) if who else None, 'other_pct': gone if who else 0, **how}
    return out | {'xy': points(a), 'vis': {k: np.nan_to_num(a[:, j, 2], nan=0.0) for k, j in LANDMARKS.items()}}


def main_track(path: Path, *, max_seconds: float, sample_fps: float) -> dict | None:
    """The clip read by the main tracker alone, one look at a few pictures a second: enough to see when something happens, not to measure angles (that is video_landmarks with
    looks=2). A joint counts when the tracker expects to be nearer than pose_looks.ROUGH. None without the main tracker or when it does not see the athlete. Pixels of the whole picture."""
    main = pose_rfdetr.tracker(_model_folder())
    if main is None:
        return None
    info = probe_video(path)
    _, people, whole = _look(main, path, info, 0.0, max_seconds, pose_looks.SCOUT_FPS)
    if not people:
        return None
    part = pose_looks.nearer(people, *whole)
    ts, people, _ = _look(main, path, info, 0.0, max_seconds, sample_fps, least=pose_rfdetr.HIDDEN, part=part, every=bool(part))
    if sum(map(bool, people)) < pose_looks.LEAST * len(people):
        return None
    t, every = np.asarray(ts), max(1, round(sample_fps / pose_looks.SCOUT_FPS))
    who, seen_at = pose_looks.athlete([[b[:, :3].copy() for b in p] for p in people[::every]]), ts[::every]
    part = part if not who['unclear'] else None
    rows, last = np.full((len(ts), 33, 4), np.nan), None
    for i, body in enumerate(pose_looks.path(people, sample_fps, who) if part else people):
        body = body if part else pose_looks.pick(body, ts[i], who, seen_at, last)
        if body is not None:
            rows[i] = last = body
    if not part:
        pose_looks.follow(t, [rows], who, seen_at)
    vis = pose_looks.placed(rows)
    return {'fps': info['fps'], 't': t, 'xy': {k: rows[:, j, :2].copy() for k, j in LANDMARKS.items()}, 'vis': {k: vis[:, j] for k, j in LANDMARKS.items()},
            'meta': {}, 'form': 'video (RF-DETR Keypoint)', 'video': info}


def pose_to_csv(track: dict, extra_meta: dict | None = None) -> str:
    """The landmark tracks as a pose CSV (the same format the pose CSV input reads)."""
    lines = [f'# fps: {track["fps"]:g}', '# coords: px'] + [f'# {k}: {v}' for k, v in (extra_meta or {}).items()]
    cols = ['time_s'] + [f'{k}_{c}' for k in LANDMARKS for c in ('x', 'y', 'v')]
    lines.append(','.join(cols))
    for i, t in enumerate(track['t']):
        vals = [f'{t:.4f}']
        for k in LANDMARKS:
            x, y = track['xy'][k][i]
            vals += ['' if not np.isfinite(x) else f'{x:.1f}', '' if not np.isfinite(y) else f'{y:.1f}',
                     f'{track["vis"][k][i]:.2f}']
        lines.append(','.join(vals))
    return '\n'.join(lines) + '\n'


# ------------------------------------------------------------------ 2D gait analysis
def _longest(valid) -> tuple[int, int]:
    """The longest stretch of True as (first, last + 1)."""
    edge = np.flatnonzero(np.diff(np.concatenate([[0], np.asarray(valid, int), [0]])))
    return max(zip(edge[::2], edge[1::2]), key=lambda r: r[1] - r[0], default=(0, 0))


def _mid(seg: dict, name: str):
    """The middle of a left/right pair, or the side that was kept when _clean left the hidden one out."""
    left, right = seg[f'left_{name}'], seg[f'right_{name}']
    return right if np.isnan(left).all() else left if np.isnan(right).all() else (left + right) / 2


def _too_short(track: dict, seconds: float, parts) -> str:
    """Why the clip cannot be measured: how long the body was followed and which points were seen least."""
    length = float(track['t'][-1] - track['t'][0]) if len(track['t']) else 0.0
    if length < 3:
        return f'Only {length:.1f} s of the clip can be analysed; at least 3 s are needed.'
    pose = np.mean([np.isfinite(track['xy'][k]).all(axis=1) for k in CORE], axis=0) > 0
    seen = {s: {p: float(np.mean(np.isfinite(track['xy'][f'{s}_{p}']).all(axis=1) & (track['vis'][f'{s}_{p}'] >= VIS_OK))) for p in parts}
            for s in ('left', 'right')}
    side = max(seen, key=lambda s: sum(seen[s].values()))
    least = sorted(seen[side].items(), key=lambda x: x[1])[:3]
    return (f'The body is tracked for only {seconds:.1f} s without interruption; at least 3 s (side view, whole body in frame, one person) '
            f'are needed. A person was found in {100 * float(pose.mean()):.0f} % of the frames. Seen least on the clearer ({side}) side: '
            + ', '.join(f'{p.replace("foot_index", "toe")} {100 * v:.0f} %' for p, v in least) + ' of the frames.')


def _clean(track: dict, feet: bool = True):
    """Visibility mask, short-gap interpolation (<= 0.15 s), resampling to a uniform clock, zero-lag low-pass.
    Both sides are used while both are seen for 3 s or more. From the side the near leg hides the far one, so otherwise only the
    side that is followed longest is used and every point of the other side is empty: a hidden joint is never filled in.
    feet=False: a movement that is measured without the feet (lifting, cycling) does not need to see them on that one side."""
    from scipy.signal import butter, filtfilt
    t = track['t']
    fps = track['fps']
    n = len(t)
    tu = t[0] + np.arange(int(round((t[-1] - t[0]) * fps)) + 1) / fps if n > 1 else t
    out = {}
    gap_max = max(1, int(round(0.15 * fps)))
    for k in LANDMARKS:
        xy = track['xy'][k].copy()
        bad = ~np.isfinite(xy).all(axis=1) | (track['vis'][k] < VIS_OK)
        xy[bad] = np.nan
        res = np.full((len(tu), 2), np.nan)
        ok = ~bad
        if ok.sum() >= 2:
            for c in range(2):
                res[:, c] = np.interp(tu, t[ok], xy[ok, c], left=np.nan, right=np.nan)
            # do not bridge long gaps
            src_ok = np.interp(tu, t, ok.astype(float)) > 0.999
            run, start = 0, None
            for i, g in enumerate(~src_ok):
                if g:
                    start = i if run == 0 else start
                    run += 1
                if (not g or i == len(tu) - 1) and run:
                    if run > gap_max:
                        res[start:start + run] = np.nan
                    run = 0
        out[k] = res
    # longest valid stretch of the core landmarks
    stretch = lambda names: _longest(np.all([np.isfinite(out[k]).all(axis=1) for k in names], axis=0))  # noqa: E731
    a, b = stretch(CORE)
    if (b - a) / fps < 3.0:
        parts = ('shoulder', 'hip', 'knee', 'ankle') + (('heel', 'foot_index') if feet else ())
        runs = {s: stretch([f'{s}_{p}' for p in parts]) for s in ('left', 'right')}
        near = max(runs, key=lambda s: (runs[s][1] - runs[s][0], sum(float(np.mean(track['vis'][f'{s}_{p}'])) for p in parts)))
        a, b = runs[near]
        if (b - a) / fps < 3.0:
            raise AdapterInputError(_too_short(track, (b - a) / fps, parts))
        for k in CORE:
            if not k.startswith(near):
                out[k] = np.full_like(out[k], np.nan)
    cutoff = min(8.0, 0.4 * fps)
    bb, aa = butter(2, cutoff / (fps / 2.0))
    seg = {}
    for k, v in out.items():
        s = v[a:b].copy()
        if np.isfinite(s).all() and len(s) > 12:
            s = np.column_stack([filtfilt(bb, aa, s[:, c]) for c in range(2)])
        seg[k] = s
    vis = {k: float(np.mean(track['vis'][k])) for k in LANDMARKS}
    return tu[a:b], seg, cutoff, vis


def _rolling(x, fps, q, half_s=0.6):
    """Percentile q of x in a window of +-half_s seconds around each frame (ignores NaN)."""
    h = max(1, int(round(half_s * fps)))
    xp = np.pad(np.asarray(x, float), h, mode='edge')
    win = np.lib.stride_tricks.sliding_window_view(xp, 2 * h + 1)
    return np.nanpercentile(win, q, axis=1)


def _local_ground(low_y, fps):
    """Ground level per frame: 98th percentile of the lowest foot point within +-0.6 s (about one stride), so a
    runner passing a still camera (ground line changes with depth) or a slowly tilting camera still works; on a
    treadmill with a still camera it equals the clip-wide level."""
    return _rolling(low_y, fps, 98)


def _ang(v, d):
    """Angle of 2D vectors from straight down, positive towards the direction of travel (degrees)."""
    return np.degrees(np.arctan2(d * v[:, 0], v[:, 1]))


def joint_series(seg: dict, d: int) -> dict:
    out = {}
    for s in ('left', 'right'):
        hip, knee, ank = seg[f'{s}_hip'], seg[f'{s}_knee'], seg[f'{s}_ankle']
        a, b = hip - knee, ank - knee
        cosang = np.sum(a * b, axis=1) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1))
        out[f'knee_{s}'] = 180.0 - np.degrees(np.arccos(np.clip(cosang, -1, 1)))
        sh = _mid(seg, 'shoulder')
        out[f'hip_{s}'] = _ang(knee - hip, d) - _ang(hip - sh, d)       # + flexion (knee ahead of trunk line)
        heel, toe = seg[f'{s}_heel'], seg[f'{s}_foot_index']
        out[f'foot_{s}'] = np.degrees(np.arctan2(-(toe[:, 1] - heel[:, 1]), d * (toe[:, 0] - heel[:, 0])))
    pel, sh = _mid(seg, 'hip'), _mid(seg, 'shoulder')
    out['trunk'] = np.degrees(np.arctan2(d * (sh[:, 0] - pel[:, 0]), pel[:, 1] - sh[:, 1]))
    return out


def analyze_track(track: dict) -> dict:
    from scipy.signal import find_peaks
    fps = float(track['fps'])
    t, seg, cutoff, vis = _clean(track)
    face = seg['nose'][:, 0] - (seg['left_ear'][:, 0] + seg['right_ear'][:, 0]) / 2
    face = face[np.isfinite(face)]
    if len(face) > 10 and abs(np.median(face)) > 1:
        d = 1 if np.median(face) > 0 else -1
    else:
        foot = np.concatenate([seg[f'{s}_foot_index'][:, 0] - seg[f'{s}_heel'][:, 0] for s in ('left', 'right')])
        d = 1 if np.nanmedian(foot) > 0 else -1
    pel = _mid(seg, 'hip')
    one = next((s for s, o in (('left', 'right'), ('right', 'left')) if np.isnan(seg[f'{o}_hip']).all()), None)     # the only side that was followed
    leg = np.nanmedian([np.linalg.norm(seg[f'{s}_hip'] - seg[f'{s}_knee'], axis=1)
                        + np.linalg.norm(seg[f'{s}_knee'] - seg[f'{s}_ankle'], axis=1) for s in ('left', 'right')])
    if not np.isfinite(leg) or leg < 20:
        raise AdapterInputError('The runner is too small in the frame (leg shorter than 20 px). Film closer, whole body in view.')
    leg_t = _rolling(np.nanmean([np.linalg.norm(seg[f'{s}_hip'] - seg[f'{s}_knee'], axis=1)
                                 + np.linalg.norm(seg[f'{s}_knee'] - seg[f'{s}_ankle'], axis=1) for s in ('left', 'right')], axis=0),
                     fps, 50)
    J = joint_series(seg, d)
    events, legs = {}, {}
    dist = max(2, int(0.4 * fps))
    for s in ('left', 'right'):
        if one and s != one:
            events[s], legs[s] = [], {'strides': [], 'visibility': float(np.mean([vis[f'{s}_{p}'] for p in ('hip', 'knee', 'ankle', 'heel', 'foot_index')])),
                                      'contacts': 0, 'toe_offs': 0, 'zeni_contacts': 0}
            continue
        heel = d * (seg[f'{s}_heel'][:, 0] - pel[:, 0]) / leg
        toe = d * (seg[f'{s}_foot_index'][:, 0] - pel[:, 0]) / leg
        cand, _ = find_peaks(heel, distance=dist, prominence=0.15)
        # Zeni et al. 2008 finds the most forward heel, which in running comes slightly BEFORE touchdown (the
        # swing leg retracts). Touchdown and toe-off are therefore set from foot height: the lowest foot point
        # (heel or toe) is on the ground when it is within 2 % of leg length of the ground level (the 98th
        # percentile of that point over the clip; static camera, level ground or treadmill).
        low_y = np.fmax(seg[f'{s}_heel'][:, 1], seg[f'{s}_foot_index'][:, 1])
        ground = _local_ground(low_y, fps)
        on = (ground - low_y) <= 0.02 * leg_t
        hs, to, zeni = [], [], 0
        for c in cand:
            end = min(len(on), c + max(2, int(0.35 * fps)))
            hit = np.where(on[c:end])[0]
            if not len(hit):
                # no foot-height contact (camera moving, runner changing depth): keep Zeni's frame as the
                # contact so cadence and angles stay available; contact time is not measured for this stride
                hs.append(int(c))
                zeni += 1
                continue
            h = c + int(hit[0])
            off = np.where(~on[h:])[0]
            hs.append(h)
            if len(off):
                to.append(h + int(off[0]))
        hs = np.asarray(sorted(set(hs)), int)
        to = np.asarray(to, int)
        strides = []
        for h0, h1 in zip(hs, hs[1:]):
            st = (h1 - h0) / fps
            if not 0.4 <= st <= 1.6:
                continue
            tos = [x for x in to if h0 < x < h1]
            toff = tos[0] if tos else None
            contact = (toff - h0) / fps if toff is not None else None
            if contact is not None and not 0.08 <= contact <= 0.75 * st:
                toff, contact = None, None
            stance = slice(h0, toff + 1) if toff is not None else slice(h0, h0 + max(2, int(0.3 * st * fps)))
            strides.append({'start': float(t[h0]), 'stride_s': st, 'contact_s': contact,
                            'knee_contact': float(J[f'knee_{s}'][h0]), 'knee_peak': float(np.max(J[f'knee_{s}'][stance])),
                            'hip_ext': float(-np.min(J[f'hip_{s}'][h0:h1 + 1])), 'foot': float(J[f'foot_{s}'][h0]),
                            'curve_knee': np.interp(np.linspace(h0, h1, 101), np.arange(len(t)), J[f'knee_{s}']).tolist(),
                            'curve_hip': np.interp(np.linspace(h0, h1, 101), np.arange(len(t)), J[f'hip_{s}']).tolist()})
        events[s] = [int(x) for x in hs]
        lv = float(np.mean([vis[f'{s}_{p}'] for p in ('hip', 'knee', 'ankle', 'heel', 'foot_index')]))
        legs[s] = {'strides': strides, 'visibility': lv, 'contacts': len(hs), 'toe_offs': len(to), 'zeni_contacts': zeni}
    usable = [s for s in ('left', 'right') if len(legs[s]['strides']) >= 3]
    if not usable:
        raise AdapterInputError('Fewer than 3 complete strides were found for either leg. Film at least 6-8 s of steady '
                                'running from the side, whole body in frame.')
    good = [s for s in usable if legs[s]['visibility'] >= VIS_LEG] or usable
    both = all(s in usable and legs[s]['visibility'] >= VIS_LEG for s in ('left', 'right'))
    allstr = [x for s in good for x in legs[s]['strides']]
    # steps: contacts of both legs in time order
    hs_all = sorted([(i, s) for s in ('left', 'right') for i in events[s]])
    steps = [((b - a) / fps, sb) for (a, sa), (b, sb) in zip(hs_all, hs_all[1:]) if sa != sb and 0.2 <= (b - a) / fps <= 0.8]
    step_t = _mean([x for x, _ in steps])
    cadence = 60.0 / step_t if step_t and both else 120.0 / _mean([x['stride_s'] for x in allstr])
    vo = []
    hs_idx = [i for i, _ in hs_all]
    for a, b in zip(hs_idx, hs_idx[1:]):
        if b - a >= 3:
            vo.append((np.max(pel[a:b, 1]) - np.min(pel[a:b, 1])) / leg * 100.0)
    rise = _mean(vo)                                       # one hip also moves with the pelvic tilt: good enough to notice bad tracking, not to report
    contact_ok = fps >= MIN_FPS_CONTACT
    ct = _mean([x['contact_s'] for x in allstr]) if contact_ok else None
    stride_t = _mean([x['stride_s'] for x in allstr])
    knee_l = _mean([x['knee_peak'] for x in legs['left']['strides']])
    knee_r = _mean([x['knee_peak'] for x in legs['right']['strides']])
    st_l = _mean([x for x, s in steps if s == 'left'])
    st_r = _mean([x for x, s in steps if s == 'right'])
    foot = _mean([x['foot'] for x in allstr])
    v = {
        'gait.cadence_spm.pose2d': cadence, 'gait.stride_time_s.pose2d': stride_t,
        'gait.contact_time_ms.pose2d': ct * 1000.0 if ct else None,
        'gait.duty_factor_pct.pose2d': 100.0 * ct / stride_t if ct and stride_t else None,
        'gait.knee_flex_contact_deg.pose2d': _mean([x['knee_contact'] for x in allstr]),
        'gait.knee_flex_peak_deg.pose2d': _mean([x['knee_peak'] for x in allstr]),
        'gait.hip_ext_peak_deg.pose2d': _mean([x['hip_ext'] for x in allstr]),
        'gait.trunk_lean_deg.pose2d': float(np.mean(J['trunk'])),
        'gait.foot_angle_contact_deg.pose2d': foot,
        'gait.vertical_osc_pct_leg.pose2d': None if one else rise,
        'gait.step_time_si_pct.pose2d': si(st_l, st_r) if both else None,
        'gait.knee_flex_si_pct.pose2d': si(knee_l, knee_r) if both else None,
    }
    notes = []
    n_str = min(len(legs[s]['strides']) for s in good)
    quality = 'valid'
    reasons = []   # why quality is limited: 'fps' (contact time missing only), 'few_strides', 'implausible'
    if not contact_ok:
        # contact time and duty factor are simply not reported; the other metrics are unaffected, so quality stays valid
        reasons.append('fps')
        notes.append(f'Video at {fps:g} frames/s: ground contact time and duty factor need at least {MIN_FPS_CONTACT:g} '
                     'frames/s and are not reported. Film in 60 or 120 fps (slow-motion) mode for contact time.')
    if not both:
        far = [s for s in ('left', 'right') if s not in good or legs[s]['visibility'] < VIS_LEG]
        notes.append(f'The {", ".join(far)} leg is not tracked well enough (side view hides the far leg): '
                     'left/right symmetry is not computed; values come from the visible leg.')
    if one:
        notes.append(f'Only the {one} side was followed without interruption. The trunk is taken from that shoulder and hip, and the '
                     'up-and-down movement of the pelvis is not reported, because it needs both hips.')
    if n_str < 5:
        quality = 'limited'
        reasons.append('few_strides')
        notes.append(f'Only {n_str} complete strides per leg: values are less stable. Film 10-20 s of steady running.')
    implausible = []
    if rise is not None and rise > 25:
        implausible.append(f'pelvis moves {rise:.0f} % of leg length up and down per step')
    if v['gait.step_time_si_pct.pose2d'] is not None and abs(v['gait.step_time_si_pct.pose2d']) > 25:
        implausible.append(f'left and right step times differ by {abs(v["gait.step_time_si_pct.pose2d"]):.0f} %')
    if implausible:
        quality = 'limited'
        reasons.append('implausible')
        notes.append('Implausible values (' + '; '.join(implausible) + '): tracking may have jumped between people, or '
                     'the camera moved. Use footage with one runner, filmed from the side with a still camera.')
    zc = sum(legs[s]['zeni_contacts'] for s in good)
    if zc:
        notes.append(f'{zc} foot contact(s) could not be confirmed from foot height (moving camera or the runner changing '
                     'distance); they use the most-forward heel frame, a frame or two before touchdown, and have no '
                     'contact time.')
    curves = {}
    for s in ('left', 'right'):
        if legs[s]['strides']:
            curves[f'knee_{s}'] = np.mean([x['curve_knee'] for x in legs[s]['strides']], axis=0).round(2).tolist()
            curves[f'hip_{s}'] = np.mean([x['curve_hip'] for x in legs[s]['strides']], axis=0).round(2).tolist()
    detail = {'direction': 'right' if d > 0 else 'left', 'leg_length_px': round(float(leg), 1), 'fps': fps,
              'analysed_s': round(float(t[-1] - t[0]), 2), 'filter_hz': cutoff,
              'legs': {s: {'strides': len(legs[s]['strides']), 'contacts': legs[s]['contacts'],
                           'visibility': round(legs[s]['visibility'], 2),
                           'stride_rows': [{k: (round(val, 4) if isinstance(val, float) else val) for k, val in x.items()
                                            if not k.startswith('curve')} for x in legs[s]['strides'][:12]]}
                       for s in ('left', 'right')},
              'legs_used': good, 'one_side': one, 'symmetry': both, 'strike': strike_pattern(foot), 'curves': curves,
              'steps': len(steps), 'pelvis_y': [round(float(y), 1) for y in pel[:, 1][:: max(1, int(fps / 30))]],
              'knee_trace': [round(float(y), 1) for y in J[f'knee_{good[0]}'][:: max(1, int(fps / 30))]],
              'trace_dt_s': max(1, int(fps / 30)) / fps,   # real time between trace points (fps need not be 30 or a multiple)
              'quality_reasons': reasons,
              'variability': stride_variability(legs, contact_ok),
              'stride_series': {s: [(round(x['start'], 3), round(x['stride_s'], 4), round(x['knee_peak'], 2))
                                    for x in legs[s]['strides'][:300]] for s in ('left', 'right')}}
    return {'values': v, 'quality': quality, 'notes': notes, 'detail': detail}


def read_run(track: dict, name: str | None = None) -> dict:
    """analyze_track for a clip of a person (P03, P04 and P11): without the frames in which the body was somewhere it cannot be, without the values on which the two
    looks at the clip disagree, and in poor footage without the size of any swing or bend (pose_looks.py). What is held back is also taken out of the curves and tables."""
    track = body_motion.possible(track, 'running', name)
    res = analyze_track(track)
    units = {m.metric_id: m.unit for m in POSE_METRICS}
    gone = body_motion.disagree(res['values'], track, lambda one: analyze_track(one)['values'], units)
    if gone & (contact := {'gait.contact_time_ms.pose2d', 'gait.duty_factor_pct.pose2d'}):       # the duty factor is the contact time as a part of the stride: one is no surer than the other
        gone |= {k for k in contact if res['values'].get(k) is not None}
    if gone:
        res['notes'].append(body_motion.not_given([m.label for m in POSE_METRICS if m.metric_id in gone]))
    if bad := pose_looks.poor(track.get('video')):                              # fast limbs are drawn too small in such a picture
        gone |= {k for k in res['values'] if k.split('.')[1] not in IN_POOR_FOOTAGE}
        res['notes'].append(body_motion.too_poor(bad))
    if body_motion.askew(track):
        gone |= {k for k in res['values'] if k.split('.')[1] not in ('cadence_spm', 'stride_time_s')}
        res['notes'].append(body_motion.NOT_SIDE)
    res['values'] = {k: None if k in gone else v for k, v in res['values'].items()}
    d, has = res['detail'], lambda *names: any(k.split('.')[1] in names for k in gone)  # noqa: E731
    if has('vertical_osc_pct_leg', 'step_time_si_pct'):                          # the note would still name the number
        res['notes'] = [re.sub(r'^Implausible values \(.*?\):', 'Implausible values:', n) for n in res['notes']]
    knee, hip, foot = has('knee_flex_contact_deg', 'knee_flex_peak_deg'), has('hip_ext_peak_deg'), has('foot_angle_contact_deg')
    d['curves'] = {k: v for k, v in d['curves'].items() if not (knee and k.startswith('knee') or hip and k.startswith('hip'))}
    if knee:
        d['knee_trace'] = []
    if foot:
        d['strike'] = None
    if knee or hip or foot or has('contact_time_ms'):
        d |= {'variability': [], 'stride_series': {}}
        for leg in d['legs'].values():
            leg['stride_rows'] = []
    return res


# ------------------------------------------------------------------ lab 3D (Running Injury Clinic)
def parse_lab_json(text: str) -> dict:
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AdapterInputError('The lab gait file is not valid JSON.') from exc
    dv = doc.get('dv_r') or (doc.get('descriptive_variables') or {}).get('running')
    if not isinstance(dv, dict) or not isinstance(dv.get('left'), dict) or not isinstance(dv.get('right'), dict):
        raise AdapterInputError('The lab gait JSON has no running descriptive variables (dv_r with left and right).')
    L, R = dv['left'], dv['right']

    def both(key, fn=lambda x: x):
        a, b = _f(L.get(key)), _f(R.get(key))
        return (fn(a) if a is not None else None), (fn(b) if b is not None else None)

    sr_l, sr_r = both('STRIDE_RATE')                     # strides per minute
    sl_l, sl_r = both('STRIDE_LENGTH')
    ct_l, ct_r = both('STANCE_TIME', lambda x: x * 1000.0)
    sw_l, sw_r = both('SWING_TIME', lambda x: x * 1000.0)
    kf_l, kf_r = both('KNEE_FLEX_PEAK_ANGLE', lambda x: -x)     # the RIC code stores -max(stance knee flexion)
    he_l, he_r = both('HIP_EXT_PEAK_ANGLE', lambda x: -x)
    fa_l, fa_r = both('FOOT_ANG_at_HS')
    vo_l, vo_r = both('VERTICAL_OSCILLATION')
    pd_l, pd_r = both('PELVIS_PEAK_DROP_ANGLE')
    ha_l, ha_r = both('HIP_ADD_PEAK_ANGLE')
    ct = _mean([ct_l, ct_r])
    sw = _mean([sw_l, sw_r])
    v = {
        'gait.cadence_spm.mocap3d': 2 * _mean([sr_l, sr_r]) if _mean([sr_l, sr_r]) else None,
        'gait.stride_length_m.mocap3d': _mean([sl_l, sl_r]),
        'gait.contact_time_ms.mocap3d': ct,
        'gait.duty_factor_pct.mocap3d': 100.0 * ct / (ct + sw) if ct and sw else None,
        'gait.knee_flex_peak_deg.mocap3d': _mean([kf_l, kf_r]),
        'gait.hip_ext_peak_deg.mocap3d': _mean([he_l, he_r]),
        'gait.foot_angle_contact_deg.mocap3d': _mean([fa_l, fa_r]),
        'gait.vertical_osc_mm.mocap3d': _mean([vo_l, vo_r]),
        'gait.hip_add_peak_deg.mocap3d': _mean([ha_l, ha_r]),
        'gait.contact_si_pct.mocap3d': si(ct_l, ct_r),
        'gait.knee_flex_si_pct.mocap3d': si(kf_l, kf_r),
    }
    lr = {'Stride rate (strides/min)': (sr_l, sr_r), 'Stride length (m)': (sl_l, sl_r), 'Contact time (ms)': (ct_l, ct_r),
          'Swing time (ms)': (sw_l, sw_r), 'Peak knee flexion in stance (deg)': (kf_l, kf_r),
          'Peak hip extension (deg)': (he_l, he_r), 'Foot angle at touchdown (deg)': (fa_l, fa_r),
          'Vertical oscillation (mm)': (vo_l, vo_r), 'Peak pelvic drop (deg, as published; not compared)': (pd_l, pd_r),
          'Peak hip adduction (deg)': (ha_l, ha_r)}
    meta = doc.get('atlas_meta') or {}
    return {'values': v, 'left_right': lr, 'meta': meta, 'hz': _f(doc.get('hz_r')),
            'speed_m_s': _f(meta.get('speed_m_s')), 'strike': strike_pattern(v['gait.foot_angle_contact_deg.mocap3d'])}


# ------------------------------------------------------------------ adapter
# Running-form reference from the literature. There is no single ideal running technique (Moore 2016): these are
# typical values of trained runners and the direction of the published associations, never a target or a diagnosis.
REF_SOURCES = {
    'folland': ('Folland JP, Allen SJ, Black MI, Handsaker JC, Forrester SE. Running technique is an important component '
                'of running economy and performance. Med Sci Sports Exerc 2017;49(7):1412-1423.',
                'https://pmc.ncbi.nlm.nih.gov/articles/PMC5473370/'),
    'moore': ('Moore IS. Is there an economical running technique? A review of modifiable biomechanical factors '
              'affecting running economy. Sports Med 2016;46(6):793-807.', 'https://pmc.ncbi.nlm.nih.gov/articles/PMC4887549/'),
    'heiderscheit': ('Heiderscheit BC, Chumanov ES, Michalski MP, Wille CM, Ryan MB. Effects of step rate manipulation on '
                     'joint mechanics during running. Med Sci Sports Exerc 2011;43(2):296-302.',
                     'https://pmc.ncbi.nlm.nih.gov/articles/PMC3022995/'),
    'souza': ('Souza RB. An evidence-based videotaped running biomechanics analysis. Phys Med Rehabil Clin N Am '
              '2016;27(1):217-236.', 'https://pubmed.ncbi.nlm.nih.gov/26616185/'),
}
FOLLAND_COHORT = '97 trained runners (distance runners, 10-12 km/h treadmill, 3D motion capture)'
LITERATURE = {   # metric key -> (mean, SD or None, cohort, what the research says, sources)
    'cadence_spm': (166.8, 10.7, FOLLAND_COHORT + '; 83.4 +- 5.4 strides/min x 2',
                    'Higher step rate went with lower energy cost (r = -0.32). Raising step rate 5-10 % above a runner\'s '
                    'own preferred rate lowered knee and hip loading (preferred 172.6 +- 8.8 steps/min, 45 recreational '
                    'runners). Trained runners already run within about 3 % of their most economical rate.',
                    ('folland', 'heiderscheit', 'moore')),
    'contact_time_ms': (246.0, 22.0, FOLLAND_COHORT,
                        'Shorter contact went with faster season-best times (r = -0.35) but not with energy cost; across '
                        'studies the link with economy is equivocal.', ('folland', 'moore')),
    'duty_factor_pct': (34.0, 3.0, FOLLAND_COHORT, 'A lower duty factor went with faster times (r = -0.28).', ('folland',)),
    'knee_flex_peak_deg': (40.1, 5.8, FOLLAND_COHORT,
                           'A more extended knee in contact went with lower energy cost (r = -0.53). Clinical video '
                           'guidance says peak knee flexion normally approaches about 45 deg and much less may mean less '
                           'shock absorption. The two pull in opposite directions: there is no single best value.',
                           ('folland', 'souza')),
    'trunk_lean_deg': (10.3, 3.7, FOLLAND_COHORT + ' (trunk segment vs vertical)',
                       'A more upright trunk went with faster times (r = 0.24); other studies disagree, so the evidence '
                       'is conflicting.', ('folland', 'moore')),
    'foot_angle_contact_deg': (8.9, 9.4, FOLLAND_COHORT,
                               'Not related to energy cost; foot strike pattern has a negligible effect on economy, and '
                               'habitual rearfoot strikers may lose economy by switching.', ('folland', 'moore')),
    'vertical_osc_pct_leg': (None, None, FOLLAND_COHORT + ': 4.6 +- 0.7 % of body height during contact (a different '
                             'measure, so no number is compared here)',
                             'Less vertical oscillation was the strongest technique predictor of lower energy cost '
                             '(r = 0.53); a review agrees that reducing it should be encouraged.', ('folland', 'moore')),
    'hip_ext_peak_deg': (None, None, 'no normal range published',
                         'The optimal amount of hip extension "remains elusive" and may vary by runner.', ('souza',)),
}
REF_Z = 2.0   # reference-footage flag: more than 2 SD from the reference clips' mean
# Smallest SD used for the reference footage: about the repeat precision of 2D video measures (one frame at 60 fps,
# a few degrees of marker-less joint angle), so near-identical reference clips do not flag tiny differences.
# Angles: markerless 2D joint angles differ from 3D lab values by about 5-8 degrees, so the floor is 6 (trunk 5).
REF_MIN_SD = {'cadence_spm': 2.0, 'stride_time_s': 0.01, 'contact_time_ms': 15.0, 'duty_factor_pct': 2.0,
              'knee_flex_contact_deg': 6.0, 'knee_flex_peak_deg': 6.0, 'hip_ext_peak_deg': 6.0, 'trunk_lean_deg': 5.0,
              'foot_angle_contact_deg': 6.0, 'vertical_osc_pct_leg': 1.0, 'step_time_si_pct': 4.0, 'knee_flex_si_pct': 4.0}


def lit_position(value, mean, sd):
    if value is None or mean is None or not sd:
        return 'not compared'
    z = (value - mean) / sd
    if abs(z) <= 1:
        return 'within 1 SD of the cohort'
    side = 'above' if z > 0 else 'below'
    return f'{"1-2" if abs(z) <= 2 else "more than 2"} SD {side} the cohort'


class GaitAdapter(Adapter):
    pipeline_id, module_id, name = 'P03', 'gait', 'Gait / running'
    engine_version = REPORT_VERSION
    reference_footage = True     # shelves with role 'reference' build a footage reference profile
    metrics = METRICS + BODY_METRICS
    suffixes = VIDEO_SUFFIXES + ('.csv', '.txt', '.json')
    max_upload_mb = 200
    intake_note = ('Side-view running video (MP4/MOV/AVI/M4V/WEBM, one runner, whole body in frame, 6-20 s of steady running), '
                   'or a pose landmark CSV (template), or a lab gait JSON (Running Injury Clinic format).')
    settings = [
        {'id': 'protocol', 'label': 'Running condition', 'type': 'text', 'default': 'treadmill_easy_run',
         'help': 'Only sessions with the same condition are compared (surface, speed band, shoes). Example: treadmill_12kmh.'},
        {'id': 'pose_model', 'label': 'Pose model (video)', 'type': 'select', 'default': BEST,
         'options': [{'value': BEST, 'label': 'Two trackers: RF-DETR + MediaPipe heavy (most accurate, slowest)'},
                     {'value': 'full', 'label': 'MediaPipe Pose full (faster)'},
                     {'value': 'lite', 'label': 'MediaPipe Pose lite (fastest)'}],
         'help': 'Only used for video. Changing it makes a new report revision.'},
        {'id': 'start_s', 'label': 'Start of the analysed part (s)', 'type': 'number', 'default': 0, 'min': 0, 'max': 3600,
         'step': 1, 'help': 'Skip a lead-in (getting on the treadmill, speeding up). Use the same rule for every session.'},
        {'id': 'max_seconds', 'label': 'Video seconds analysed', 'type': 'number', 'default': 20, 'min': 4, 'max': 60, 'step': 1,
         'help': 'From the start above. Longer parts take longer: with two trackers about 10 s of compute per video second on four '
                 'processor cores, with MediaPipe full alone about 3 s.'},
    ]
    default_params = {'protocol': 'treadmill_easy_run', 'pose_model': BEST, 'max_seconds': 20, 'start_s': 0}
    limitations = [
        'Video values are 2D projections from one side camera: joint angles change with camera height and angle, and '
        'the far leg is partly hidden. Film every session the same way (camera at hip height, perpendicular to the '
        'running direction, 3-5 m away, same speed and shoes) so sessions stay comparable.',
        'Foot contact and toe-off come from body landmarks (heel position and toe height), not a force plate; '
        'they can be off by a frame or two, so contact time is an estimate. Keep the camera still (a runner passing a still camera is fine).',
        'The video is not calibrated, so distances are given relative to leg length (no centimetres). Lab 3D values '
        '(motion capture) are calibrated; they have their own metric IDs and are never pooled with video values.',
        'Running speed changes cadence, contact time and joint angles. Compare sessions run at a similar speed.',
        'Gait metrics describe movement; they do not diagnose an injury or predict one.',
    ]
    method_html = ('<p class="note">2D markerless method (video and pose CSV)'
                   + esc(__doc__.split('2D markerless method (forms 1-2)')[1].rstrip()).replace('\n', '<br>') + '</p>'
                   '<p class="note">Lab 3D values (Running Injury Clinic format) are the descriptive variables computed by '
                   'the dataset\'s own published MATLAB code from marker data; Atlas only converts signs and units.</p>'
                   '<p class="note">Arms, trunk and legs (video and pose CSV): ' + body_motion.METHOD['running'] + '</p>')

    # ---- intake
    def inspect(self, folder: Path, names: list[str]) -> dict:
        name = self._pick(names)
        if name.lower().endswith(VIDEO_SUFFIXES):
            return {'form': 'video', 'file': name, **probe_video(folder / name)}   # cheap check; pose runs with the job
        return self.analyze(folder, names, self.clean_params({}))['source']

    def _pick(self, names):
        ok = sorted(n for n in names if n.lower().endswith(self.suffixes))
        vids = [n for n in ok if n.lower().endswith(VIDEO_SUFFIXES)]
        if not ok:
            raise AdapterInputError(self.intake_note)
        return (vids or ok)[0]

    def metrics_for(self, analyses):
        forms = {a['source'].get('method') for a in analyses}
        return [m for m in self.metrics if m.metric_id.rsplit('.', 1)[1] in forms] or POSE_METRICS + BODY_METRICS

    def trend_metrics(self, metrics):
        want = ('cadence_spm', 'contact_time_ms', 'knee_flex_peak_deg', 'vertical_osc')
        return [m.metric_id for w in want for m in metrics if f'.{w}' in m.metric_id][:4]

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        name = self._pick(names)
        path = folder / name
        low = name.lower()
        if low.endswith('.json'):
            lab = parse_lab_json(path.read_text(encoding='utf-8', errors='replace'))
            meta = lab['meta']
            sess = {'session_id': meta.get('session_id') or name, 'date': meta.get('date'), 'quality': 'valid',
                    'values': lab['values'], 'detail': {'speed_m_s': lab['speed_m_s'], 'strike': lab['strike']}}
            return {'engine_version': REPORT_VERSION, 'params': params, 'sessions': [sess],
                    'source': {'form': 'lab 3D motion capture (descriptive variables)', 'method': 'mocap3d', 'file': name,
                               'meta': meta, 'synthetic': False},
                    'detail': {'lab': lab}, 'notes': []}
        if low.endswith(VIDEO_SUFFIXES):
            track = self._video_track(path, params)
        else:
            track = parse_pose_csv(path.read_text(encoding='utf-8', errors='replace'))
        name = params.get('exercise') or params.get('protocol')
        body = body_motion.measure(track, 'running', name)
        try:
            res = read_run(track, name)
        except AdapterInputError as exc:                                        # the feet are out of the picture: arms, trunk and thighs may still be measured
            if not body['any']:
                raise
            res = {'values': {m.metric_id: None for m in POSE_METRICS}, 'quality': 'valid', 'notes': [body_motion.partly(exc)],
                   'detail': {'fps': float(track['fps']), 'partly': str(exc), 'strike': None, 'curves': {}}}
        res['values'] |= body['values']
        res['notes'] += body['notes'] + pose_looks.notes(track.get('video'))
        res['detail']['body'] = body
        meta = track.get('meta') or {}
        speed = _f(meta.get('speed_kmh'))
        res['detail']['speed_kmh'] = speed
        sess = {'session_id': meta.get('session_id') or name, 'date': meta.get('test_date'), 'quality': res['quality'],
                'values': res['values'], 'detail': {'speed_kmh': speed, 'strike': res['detail']['strike'],
                                                    'curves': res['detail']['curves']}}
        synthetic = str(meta.get('synthetic', '')).lower() == 'true'
        return {'engine_version': REPORT_VERSION, 'params': params, 'sessions': [sess],
                'source': {'form': track['form'], 'method': 'pose2d', 'file': name, 'meta': meta, 'synthetic': synthetic,
                           'video': track.get('video')},
                'detail': res['detail'], 'notes': res['notes']}

    def _video_track(self, path: Path, params: dict) -> dict:
        """Pose tracking is the slow step: cache the landmarks next to the video, keyed by file hash + settings."""
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        key = hashlib.sha256(f'{digest}|{params["pose_model"]}|{float(params["max_seconds"]):g}|{float(params.get("start_s") or 0):g}|'
                             f'{ENGINE_VERSION}|{TRACKING}|{main_tracker() if params["pose_model"] == BEST else ""}'.encode()).hexdigest()[:16]
        cache = path.with_name(f'.pose-{key}.json')
        points = lambda xy: {k: np.asarray(v, float).reshape(-1, 2) for k, v in xy.items()}  # noqa: E731
        plain = lambda xy: {k: np.where(np.isfinite(v), np.round(v, 2), None).tolist() for k, v in xy.items()}  # noqa: E731
        def bright_enough(tr):
            q = (tr['video'] or {}).get('picture') or {}
            if q.get('too_dark'):
                raise AdapterInputError(f'The clip is too dark to measure: only {q["levels"]:.0f} grey levels between dark and light, at least {pose_looks.TOO_DARK:.0f} are needed. A brighter '
                                        'copy would show a body, but its joints would be guesses. Film with a light on, or with the light behind the camera.')
            return tr
        if cache.is_file():
            c = json.loads(cache.read_text())
            return bright_enough({'fps': c['fps'], 't': np.asarray(c['t']), 'xy': points(c['xy']), 'vis': {k: np.asarray(v, float) for k, v in c['vis'].items()}, 'meta': {},
                    'form': c['form'], 'video': c['video'], **({'looks': [points(x) for x in c['looks']]} if c.get('looks') else {}),
                    **({'rough': {'t': np.asarray(c['rough']['t']), 'xy': points(c['rough']['xy']), 'vis': {k: np.asarray(v, float) for k, v in c['rough']['vis'].items()}}} if c.get('rough') else {})})
        tr = video_landmarks(path, model=params['pose_model'], max_seconds=float(params['max_seconds']),
                             start_s=float(params.get('start_s') or 0), looks=2)
        enc = {'fps': tr['fps'], 't': tr['t'].tolist(), 'xy': plain(tr['xy']), 'vis': {k: v.tolist() for k, v in tr['vis'].items()}, 'form': tr['form'], 'video': tr['video'],
               **({'looks': [plain(x) for x in tr['looks']]} if tr.get('looks') else {}),
               **({'rough': {'t': tr['rough']['t'].tolist(), 'xy': plain(tr['rough']['xy']), 'vis': {k: v.tolist() for k, v in tr['rough']['vis'].items()}}} if tr.get('rough') else {})}
        tmp = cache.with_suffix('.part')
        tmp.write_text(json.dumps(enc))
        tmp.replace(cache)
        return bright_enough(tr)

    # ---- report
    def protocol_label(self, params):
        return str(params.get('protocol', ''))

    def report_settings(self, a):
        if (a.get('source') or {}).get('video'):
            return self.settings
        return [f for f in self.settings if f['id'] not in ('pose_model', 'start_s', 'max_seconds')]

    def qc_rows(self, a):
        s, d = a['source'], a['detail']
        meta = s.get('meta') or {}
        if s.get('method') == 'mocap3d':
            lab = d['lab']
            return [('File', s['file']), ('Input form', s['form']), ('Capture rate', f'{num(lab["hz"])} Hz' if lab['hz'] else '-'),
                    ('Treadmill speed', f'{num(lab["speed_m_s"])} m/s ({num((lab["speed_m_s"] or 0) * 3.6)} km/h)' if lab['speed_m_s'] else 'not given'),
                    ('Collection date', meta.get('date') or '-'), ('Strike pattern (foot angle)', lab['strike'] or '-')]
        rows = [('File', s['file']), ('Input form', s['form']), ('Synthetic', 'yes' if s.get('synthetic') else 'no')]
        v = s.get('video')
        if v:
            rows += [('Video', f'{v["width"]} x {v["height"]} px, {num(v["fps"])} frames/s, {num(v["duration_s"])} s'),
                     ('Analysed', f'{v["analysed_frames"]} frames ({num(v["analysed_s"])} s{f", from {num(v['analysed_from_s'])} s into the video" if v.get("analysed_from_s") else ""}), pose found in {"about " if v.get("main") else ""}{v["frames_with_pose"]}'),
                     *([('Main tracker', f'{v["main"]}, {v["main_pictures"]} pictures read, SHA-256 {v["main_sha256"][:12]}...')] if v.get('main') else []),
                     ('Second tracker' if v.get('main') else 'Pose model', f'{v["model"]}, SHA-256 {v["model_sha256"][:12]}...')]
            q = v.get('picture') or {}
            if q:
                rows.append(('How the clip was read', f'{q["people"] or 0} people at most in one picture, the athlete seen in {q.get("athlete_pct", 100)} % of the pictures with people; '
                             f'{q.get("other_pct", 0)} % of the frames left out because the tracker was on somebody else, {q["off_pct"]} % because {"the body was not found or jumped" if "alone_pct" in q else "the two looks did not agree on the body"}; '
                             + (f'{q["agree_pct"]} % of the joints the main tracker saw count, {q["alone_pct"]} % of these on its own sureness, the others confirmed by the second tracker; ' if 'alone_pct' in q else '')
                             + ('only a part of the picture was read' if q.get('part') else 'the whole picture was read')))
        if d.get('partly'):
            return rows + [('Frame rate', f'{num(d["fps"])} frames/s'), ('Measured', 'only a part of the body. ' + d['partly'])]
        rows += [('Frame rate', f'{num(d["fps"])} frames/s'), ('Tracked without interruption', f'{num(d["analysed_s"])} s'),
                 ('Running direction', d['direction']), ('Leg length in image', f'{num(d["leg_length_px"])} px'),
                 ('Low-pass filter', f'{num(d["filter_hz"])} Hz, 2nd order, zero lag'),
                 ('Strides found (left / right)', f'{d["legs"]["left"]["strides"]} / {d["legs"]["right"]["strides"]}'),
                 ('Landmark visibility (left / right leg)', f'{d["legs"]["left"]["visibility"]:.2f} / {d["legs"]["right"]["visibility"]:.2f}'),
                 ('Values from', ' and '.join(d['legs_used']) + ' leg'), ('Left/right symmetry', 'computed' if d['symmetry'] else 'not computed'),
                 ('Declared speed', f'{num(d.get("speed_kmh"))} km/h' if d.get('speed_kmh') else 'not declared'),
                 ('Strike pattern (approximate)', d['strike'] or '-')]
        return rows

    def values_html(self, a):
        s, d = a['source'], a['detail']
        sess = a['sessions'][0]
        rows = [[esc(m.label), f'{num(sess["values"].get(m.metric_id))} {esc(m.unit)}' if sess['values'].get(m.metric_id) is not None
                 else 'not available'] for m in METRICS if m.metric_id in sess['values']]
        out = render.table(['Metric', 'Value'], rows)
        if s.get('method') == 'mocap3d':
            lr = d['lab']['left_right']
            out += render.table(['Variable (dataset pipeline)', 'Left', 'Right'],
                                [[esc(k), num(l), num(r)] for k, (l, r) in lr.items()])
            out += ('<p class="note">Values computed by the dataset\'s published MATLAB code (Running Injury Clinic, MIT '
                    'licence) from 3D marker data at the lab; Atlas reads them, converts strides/min to steps/min and '
                    'flips the published sign of peak knee flexion and hip extension so flexion and extension are positive.</p>')
            return out
        out += body_motion.html(d.get('body'))
        if d.get('partly'):
            return out
        curves = d.get('curves') or {}
        for joint, title in (('knee', 'Knee flexion over the gait cycle'), ('hip', 'Hip flexion (+) / extension (-) over the gait cycle')):
            series = [{'points': list(enumerate(curves[f'{joint}_{s}'])), 'label': f'{s} leg', 'color': c}
                      for s, c in (('left', '#7fb2ff'), ('right', '#ffb36b')) if f'{joint}_{s}' in curves]
            if series:
                out += render.multi_line_svg(series, title=title, x_label='Gait cycle (% from foot contact)', y_label='deg')
        if curves:
            out += ('<p class="note">Mean curve per leg, each stride time-normalised from foot contact (0 %) to the next contact '
                    'of the same foot (100 %). Blue = left, orange = right.</p>')
        tr = d.get('knee_trace') or []
        if tr:
            dt = d.get('trace_dt_s') or (max(1, int(d['fps'] / 30)) / d['fps'] if d.get('fps') else 1 / 30.0)
            out += render.line_svg([(i * dt, y) for i, y in enumerate(tr)], title='Knee flexion over time (tracked leg)',
                                   x_label='Time (s)', y_label='Knee flexion (deg)')
        out += self._variability_html(d)
        rows = []
        for side in ('left', 'right'):
            for x in d['legs'][side]['stride_rows']:
                rows.append([side, num(x['start']), num(x['stride_s']), num(x['contact_s'] * 1000) if x.get('contact_s') else '-',
                             num(x['knee_contact']), num(x['knee_peak']), num(x['hip_ext']), num(x['foot'])])
        if rows:
            out += render.table(['Leg', 'Contact at (s)', 'Stride (s)', 'Contact (ms)', 'Knee at contact', 'Knee peak', 'Hip ext.', 'Foot angle'], rows)
        return out

    @staticmethod
    def _variability_html(d):
        var, ser = d.get('variability') or [], d.get('stride_series') or {}
        out = ''
        if any(r['left'] is not None or r['right'] is not None for r in var):
            out += '<h3>Stride-to-stride variability</h3>' + render.table(
                ['Value', 'Left leg CV', 'Right leg CV'],
                [[esc(r['what'])] + [f'{r[s]:.1f} % ({r["n"][s]} strides)' if r[s] is not None else 'fewer than 5 strides'
                                     for s in ('left', 'right')] for r in var])
            out += ('<p class="note">CV = standard deviation / mean of each stride\'s value. Higher = less consistent from '
                    'stride to stride. Shown, not flagged: 2D video has no published norms for these values, and the far '
                    'leg is tracked less well from one side camera.</p>')
        series = [{'points': [(t, v) for t, v, _ in ser.get(s) or []], 'label': f'{s} leg stride time (s)', 'color': c}
                  for s, c in (('left', '#7fb2ff'), ('right', '#ffb36b')) if len(ser.get(s) or []) >= 2]
        if len(series) == 2:
            out += render.multi_line_svg(series, title='Left versus right, stride by stride', x_label='Time of foot contact (s)',
                                         y_label='Stride time (s)')
            knee = [{'points': [(t, k) for t, _, k in ser[s]], 'label': f'{s} leg peak knee flexion (deg)', 'color': c}
                    for s, c in (('left', '#7fb2ff'), ('right', '#ffb36b'))]
            out += render.multi_line_svg(knee, title='Peak knee flexion, stride by stride', x_label='Time of foot contact (s)',
                                         y_label='deg')
            out += ('<p class="note">One point per stride for each leg (blue left, orange right). Lines that stay apart show a '
                    'steady left/right difference; lines that cross show the difference is within stride-to-stride noise.</p>')
        return out

    # ---- reference: literature ranges and the coach's reference footage
    def reference_html(self, ctx):
        test = ctx['analysis']['sessions'][0]
        method = ctx['analysis']['source'].get('method')
        vals = test['values']
        out = ['<h3>Comparison with the running-form reference</h3>',
               '<p class="note">There is no single ideal running technique: published studies link some technique '
               'variables to running economy or performance, mostly as weak to moderate correlations, and some '
               'findings conflict (Moore 2016). This section shows where the session sits next to (a) published values '
               'of trained runners and (b) the reference footage in this workspace. It is a reference for coaching '
               'conversations, not a target and not a diagnosis.</p>',
               '<h4>(a) Published reference</h4>']
        rows, used = [], set()
        speed = (test.get('detail') or {}).get('speed_kmh')
        # Cadence, contact time, duty factor and joint angles change with speed: compare only near the cohort's
        # 10-12 km/h (9-13 allowed), and say when the session is 2D (research review 2026-12-11).
        speed_ok = speed is not None and 9.0 <= speed <= 13.0
        why_not = ('not compared: running speed not given (the cohort ran 10-12 km/h)' if speed is None else
                   f'not compared: {num(speed)} km/h is outside the cohort\'s 10-12 km/h')
        for m in METRICS:
            if not m.metric_id.endswith('.' + str(method)):
                continue
            key = m.metric_id.split('.')[1]
            if key not in LITERATURE:
                continue
            mean, sd, cohort, says, src = LITERATURE[key]
            v = vals.get(m.metric_id)
            used.update(src)
            ref = f'{num(mean)} +- {num(sd)} {esc(m.unit)}' if mean is not None else '-'
            rows.append([esc(m.label), f'{num(v)} {esc(m.unit)}' if v is not None else 'not available', ref,
                         (esc(lit_position(v, mean, sd) + (' (2D vs 3D)' if method == 'pose2d' and mean is not None else ''))
                          if speed_ok else esc(why_not)) if v is not None else '-', esc(cohort), esc(says),
                         ', '.join(esc(x.title()) for x in src)])
        out.append(render.table(['Metric', 'This session', 'Published mean +- SD', 'Position', 'Reference group',
                                 'What the research says', 'Source'], rows))
        if method == 'pose2d':
            out.append('<p class="note">Cautions for one side camera: the foot-strike label comes from the 2D foot angle at '
                       'first contact and can be wrong within a few degrees of flat; the pose model can swap the left and '
                       'right legs for a few frames (strides with implausible times are dropped, but check the knee trace); '
                       'the reference-footage position (more than 2 SD) means little with fewer than about 5 reference '
                       'clips.</p>')
            out.append('<p class="note">The published values were measured in 3D in a lab at 10-12 km/h; values from one '
                       'side camera are 2D and change with speed, camera angle and definition, so treat the comparison '
                       'as orientation only.</p>')
        out.append('<ul>' + ''.join(f'<li>{esc(REF_SOURCES[k][0])} <a href="{esc(REF_SOURCES[k][1])}">{esc(REF_SOURCES[k][1])}</a></li>'
                                     for k in ('folland', 'moore', 'heiderscheit', 'souza') if k in used) + '</ul>')
        refs = [r for r in ctx.get('reference_sessions') or [] if not r.get('error')]
        same = [r for r in refs if r.get('method') == method]
        failed = [r for r in ctx.get('reference_sessions') or [] if r.get('error')]
        out.append('<h4>(b) Reference footage in this workspace</h4>')
        if not same:
            out.append('<p class="note">No usable reference footage for this input type yet. Add a Reference shelf under '
                       'any athlete and upload a side-view clip of a runner whose form you consider a model (same camera '
                       'set-up and a similar speed as your athletes\' videos).</p>')
        else:
            protos = sorted({r['protocol'] for r in same})
            synth = [r for r in same if r.get('synthetic')]
            out.append(f'<p class="note">{len(same)} reference clip(s): ' + ', '.join(esc(r['label']) for r in same)
                       + f'. Conditions: {esc(", ".join(protos))}.'
                       + (f' {len(synth)} of them are SYNTHETIC (generated, not a real runner).' if synth else '')
                       + (' The test condition differs from the reference: speed and surface alone change these values.'
                          if (ctx.get('shelf') or {}).get('protocol') not in (None, *protos) else '') + '</p>')
            rows = []
            for m in METRICS:
                if not m.metric_id.endswith('.' + str(method)):
                    continue
                xs = [r['values'].get(m.metric_id) for r in same if r['values'].get(m.metric_id) is not None]
                v = vals.get(m.metric_id)
                if not xs and v is None:
                    continue
                mu = float(np.mean(xs)) if xs else None
                sd = float(np.std(xs, ddof=1)) if len(xs) >= 2 else None
                sd_used = max(sd, REF_MIN_SD.get(m.metric_id.split('.')[1], 0.0)) if sd is not None else None
                z = (v - mu) / sd_used if v is not None and mu is not None and sd_used else None
                flag = ('outside the reference range' if z is not None and abs(z) > REF_Z else
                        'within the reference range' if z is not None else
                        'needs 2 or more reference clips' if v is not None and len(xs) < 2 else 'not available')
                rows.append([esc(m.label), f'{num(v)} {esc(m.unit)}' if v is not None else 'not available',
                             f'{num(mu)}' + (f' +- {num(sd)}' if sd else '') + f' {esc(m.unit)}' if mu is not None else '-',
                             str(len(xs)), num(z) if z is not None else '-', esc(flag)])
            out.append(render.table(['Metric', 'This session', 'Reference clips mean +- SD', 'Clips', 'z', 'Position'], rows))
            out.append(f'<p class="note">z = (session - reference mean) / SD between reference clips; "outside" means '
                       f'more than {REF_Z:g} SD away. The SD is never taken smaller than the repeat precision of video '
                       'measures (cadence 2 steps/min, contact 15 ms, angles 2-3 deg, symmetry 4 %), so near-identical '
                       'reference clips do not flag tiny differences. With few reference clips the SD is uncertain.</p>')
            curves = (test.get('detail') or {}).get('curves') or ctx['analysis']['detail'].get('curves') or {}
            for joint, title in (('knee', 'Knee flexion'), ('hip', 'Hip flexion / extension')):
                tc = [curves[f'{joint}_{s}'] for s in ('left', 'right') if f'{joint}_{s}' in curves]
                rc = []
                for r in same:
                    c = (r.get('detail') or {}).get('curves') or {}
                    legs = [c[f'{joint}_{s}'] for s in ('left', 'right') if f'{joint}_{s}' in c]
                    if legs:
                        rc.append(np.mean(np.asarray(legs, float), axis=0))
                if not tc or not rc:
                    continue
                t_mean = np.mean(np.asarray(tc, float), axis=0).round(2)
                arr = np.asarray(rc, float)
                mu = arr.mean(axis=0).round(2)
                band = None
                if len(rc) >= 2:
                    sd = arr.std(axis=0, ddof=1)
                    band = (list(enumerate((mu - sd).round(2))), list(enumerate((mu + sd).round(2))))
                out.append(render.multi_line_svg(
                    [{'points': list(enumerate(mu)), 'label': f'reference mean ({len(rc)} clip(s))', 'color': '#8fe3b0'},
                     {'points': list(enumerate(t_mean)), 'label': 'this session', 'color': '#ff8a9a'}],
                    title=f'{title}: this session vs reference footage (mean of both legs)',
                    x_label='Gait cycle (% from foot contact)', y_label='deg', band=band))
        if failed:
            out.append('<p class="note">Reference clips not used: ' + '; '.join(f'{esc(r["label"])} ({esc(r["error"])})'
                                                                              for r in failed) + '</p>')
        return ''.join(out)

    def render(self, ctx):
        from .adapter_base import render_generic
        html = render_generic(self, ctx)
        if ctx['analysis']['source'].get('method') in ('pose2d', 'mocap3d'):
            html = html.replace('<h2>5. ', self.reference_html(ctx) + '<h2>5. ', 1)
        if ctx['mode'] != 'comparison':
            return html
        test = ctx['analysis']['sessions'][0].get('detail', {}).get('curves') or {}
        hist = [s.get('detail', {}).get('curves') or {} for s in ctx.get('history_sessions') or []]
        extra = []
        for joint, title in (('knee', 'Knee flexion'), ('hip', 'Hip flexion / extension')):
            for side in ('left', 'right'):
                k = f'{joint}_{side}'
                base = [h[k] for h in hist if k in h]
                if len(base) < 2 or k not in test:
                    continue
                arr = np.asarray(base, float)
                mu, sd = arr.mean(axis=0), arr.std(axis=0, ddof=1)
                extra.append(render.multi_line_svg(
                    [{'points': list(enumerate(mu.round(2))), 'label': f'baseline mean ({len(base)} sessions)', 'color': '#7fb2ff'},
                     {'points': list(enumerate(test[k])), 'label': 'test', 'color': '#ff8a9a'}],
                    title=f'{title}, {side} leg: test vs baseline', x_label='Gait cycle (% from foot contact)', y_label='deg',
                    band=(list(enumerate((mu - sd).round(2))), list(enumerate((mu + sd).round(2))))))
        speeds = [(s.get('detail') or {}).get('speed_kmh') for s in ctx.get('history_sessions') or []]
        tspeed = (ctx['analysis']['sessions'][0].get('detail') or {}).get('speed_kmh')
        note = ''
        if tspeed and any(speeds):
            bs = [x for x in speeds if x]
            note = (f'<p class="note">Declared speed: test {num(tspeed)} km/h, baseline {num(min(bs))}-{num(max(bs))} km/h.'
                    + (' The test speed is more than 1 km/h from the baseline mean: speed alone changes these values.'
                       if abs(tspeed - float(np.mean(bs))) > 1.0 else '') + '</p>')
        lab_speeds = [((s.get('detail') or {}).get('speed_m_s')) for s in ctx.get('history_sessions') or []]
        t_ms = (ctx['analysis']['sessions'][0].get('detail') or {}).get('speed_m_s')
        if t_ms and any(lab_speeds):
            bs = [x for x in lab_speeds if x]
            note += (f'<p class="note">Treadmill speed: test {num(t_ms)} m/s, baseline {num(min(bs))}-{num(max(bs))} m/s.'
                     + (' The test differs from the baseline mean by more than 0.3 m/s: speed alone changes these values.'
                        if abs(t_ms - float(np.mean(bs))) > 0.3 else '') + '</p>')
        if not extra and not note:
            return html
        block = ('<h3>Gait cycle: test against the personal baseline</h3>' + note + ''.join(extra)
                 + ('<p class="note">Blue line = mean of the baseline sessions\' mean curves; shaded = ±1 SD between sessions; '
                    'red = test session.</p>' if extra else ''))
        return html.replace('<h3>Statistical method</h3>', block + '<h3>Statistical method</h3>', 1)


ADAPTER = GaitAdapter()
