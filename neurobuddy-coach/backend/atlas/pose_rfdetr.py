"""The main body tracker for exercise videos: RF-DETR Keypoint (Roboflow, Apache-2.0, code and weights), run on the server's processor through ONNX Runtime (MIT).
Owner 2026-12-27: "implement the setup" (RF-DETR as the main tracker, the larger MediaPipe model as the cross-check, one phone).

One picture in, every person out: 17 body points (nose, eyes, ears, shoulders, elbows, wrists, hips, knees, ankles; no heels, no toes) with
- x, y in pixels of the picture,
- how likely it is that the point can be placed at all (0 to 1),
- how far off the model itself expects to be, in pixels: the square root of the summed variance in x and y of the Gaussian it was trained to give.
  This number is what makes the model useful here: MediaPipe gives a guess and a sure point nearly alike.
How the numbers of the two trackers are put together is in pose_looks.settle.

The model file is not in the repository (48 MB) and is never fetched by the server: tools/build_rfdetr_onnx.py makes it from Roboflow's published weights
(matrix weights rounded to 8 bits: more than twice as fast, and on 111 photos as exact as before), and it is put into the model folder by hand. Only the file with the SHA-256 below is opened. Without it the clips are read by MediaPipe alone, and the report says so.
"""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path

import numpy as np

from .adapter_base import AdapterInputError

FILE = 'rfdetr_keypoint_preview_384_int8.onnx'
SHA256 = '82217648ffcb5e0b836651cdf71648df9c8000a17bf59b99badb8ed6f11357f3'
SIDE = 384                      # the picture is brought to SIDE x SIDE, as the model was trained; 576 took twice as long
MEAN, STD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)
PERSON, HIDDEN = 0.3, 0.15      # least score of a person; and of the athlete once it is known where to look: half behind a plate the score drops
BLAZE = [0, 2, 5, 7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28]             # the 17 points in the numbering of MediaPipe
CLOSE = 0.1                     # the same when every answer is wanted (pose_looks.path): a coat behind a squatting athlete is another answer at nearly the same place
SAME = 0.35                     # two answers whose joints are on average closer than this part of the body's height or width: the same person twice
NEAREST = {1: 2, 3: 2, 4: 5, 6: 5, 9: 0, 10: 0, 17: 15, 19: 15, 21: 15, 18: 16, 20: 16, 22: 16, 29: 27, 31: 27, 30: 28, 32: 28}
_ready: dict[str, object] = {}  # one model in memory for all jobs: ONNX Runtime allows several threads to use it
_known: dict[tuple, bool] = {}  # (file, size, time of change) -> is it the right one: 48 MB are not read again for every question
log = logging.getLogger(__name__)


def model_file(folder: Path) -> Path | None:
    """The checked model file: in the model folder, or in models/ next to backend/."""
    for path in (folder / FILE, Path(__file__).resolve().parents[2] / 'models' / FILE):
        if path.is_file():
            st = path.stat()
            key = (str(path), st.st_size, st.st_mtime_ns, SHA256)
            if key not in _known:
                h = hashlib.sha256()
                with path.open('rb') as f:
                    while block := f.read(1 << 20):
                        h.update(block)
                _known[key] = h.hexdigest() == SHA256
            if _known[key]:
                return path
    return None


def tracker(folder: Path):
    """-> a function picture (BGR) -> list of people, or None when the model file or ONNX Runtime is not there or does not start."""
    path = model_file(folder)
    if path is None:
        return None
    if str(path) not in _ready:
        os.environ['ORT_DISABLE_TELEMETRY'] = '1'                                  # versions from 1.29 on would report to Microsoft; the pinned one cannot
        try:
            import onnxruntime as ort
        except ImportError:
            return None
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
        try:
            _ready[str(path)] = ort.InferenceSession(str(path), opts, providers=['CPUExecutionProvider'])
        except Exception:                                                          # ONNX Runtime has its own exception classes, without a common one
            log.exception('RF-DETR does not start')
            return None
    session = _ready[str(path)]

    def read(img, least: float = PERSON, same: float = SAME):
        try:
            return people(img, session, least, same)
        except Exception as exc:
            log.exception('RF-DETR stopped')
            raise AdapterInputError('The main body tracker (RF-DETR) stopped while reading the video. Try again, or choose "MediaPipe Pose full" as the pose model.') from exc
    return read


def people(img, session, least: float = PERSON, same: float = SAME) -> list[np.ndarray]:
    """Everybody in the picture, largest first, each (33, 4): x, y, how likely the point can be placed, expected error in pixels. In the numbering of MediaPipe;
    points this model does not have lie on the nearest one it has, with 0 in the third place."""
    import cv2
    h, w = img.shape[:2]
    x = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2RGB), (SIDE, SIDE), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255
    boxes, labels, points = (a[0] for a in session.run(None, {'input': ((x - MEAN) / STD).transpose(2, 0, 1)[None]}))
    return decode(boxes, labels, points, w, h, least, same)


def decode(boxes, labels, points, w: int, h: int, least: float = PERSON, same: float = SAME) -> list[np.ndarray]:
    """boxes (n, 4) middle and size, labels (n, 2) with the person second, points (n, 34, 8) with the 17 of a person last; all as parts of the picture."""
    score = _part(labels[:, 1])
    out = []
    for i in np.argsort(-score, kind='stable'):
        if score[i] < least:
            break
        q = points[i, 17:].astype(float)
        a, c, d = np.exp(q[:, 4]), q[:, 5], np.exp(q[:, 6])                      # upper triangle of the root of the precision, for a person of size 1
        area = float(boxes[i, 2] * boxes[i, 3])
        off = np.sqrt(area * ((1 + (c / d) ** 2) / a ** 2 * w ** 2 + h ** 2 / d ** 2))
        body = np.zeros((33, 4))
        body[BLAZE] = np.column_stack([q[:, 0] * w, q[:, 1] * h, _part(q[:, 2]), off])
        for to, of in NEAREST.items():
            body[to] = body[of] * [1, 1, 0, 1]
        if not any(_same(body, x, same) for x in out):                                # the model often gives one person several times; the surest answer stays
            out.append(body)
    return sorted(out, key=_span, reverse=True)


def _span(body) -> float:
    return float(np.ptp(body[BLAZE, :2], axis=0).max())


def _same(a, b, same: float = SAME) -> bool:
    return float(np.linalg.norm(a[BLAZE, :2] - b[BLAZE, :2], axis=1).mean()) < same * min(_span(a), _span(b))


def _part(x):
    return 1 / (1 + np.exp(-np.asarray(x, float)))
