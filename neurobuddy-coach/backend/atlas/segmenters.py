"""Free, open segmenters for the Imaging tab, run on the Atlas's own server (owner 2026-12-13: the free route).

RESEARCH USE ONLY. These tools outline structures so a coach can follow a measure over time against the athlete's own
baseline. They are not medical devices, the Atlas does not diagnose, and every outline should be checked by eye.
Nothing here is sent to an outside AI service.

- SynthSeg (Billot et al. 2023, Med Image Anal 86:102789; code Apache-2.0) in DIPY's PyTorch port (DIPY BSD-3; weights
  from DIPY's figshare mirror, MD5-checked by DIPY). Brain MRI of any contrast, 3D with a known orientation (NIfTI).
  Output: 32 structures and their volumes. CPU, about one to a few minutes and ~3-4 GB RAM per scan.
- DeepACSA (Ritsche et al. 2022, Med Sci Sports Exerc 54:2188; Apache-2.0; models on Zenodo, record 19130694,
  MD5-checked here). Transverse lower-limb muscle ultrasound: anatomical cross-sectional area (ACSA) of one muscle
  per model. Area needs the image scale (mm per pixel), from the DICOM ultrasound region or typed by the coach.
Not included: FastSurfer (its authors do not recommend CPU-only use and it needs 8+ GB RAM on CPU; the Atlas server
has no GPU) and TotalSegmentator (CT-only for most structures; can be added later).
"""
from __future__ import annotations

import hashlib
import math
import os
import shutil
import threading
import urllib.request
from pathlib import Path

import numpy as np

MODEL_DIR: Path = Path('models')       # set by the API to <data>/atlas/models
RESEARCH_ONLY = ('Research use only: automatic outline from an open research model. Not a medical device, not a '
                 'diagnosis. Check the outline on the image before using the number.')
_ZENODO = 'https://zenodo.org/api/records/19130694/files/{name}/content'
_LOCK = threading.Lock()

# metric id prefix, label, SynthSeg label ids (from DIPY/SynthSeg label table)
SYNTHSEG_TOTALS = [
    ('mri.vol.total_brain_ml', 'Total brain volume (no ventricles, no CSF)', None),
    ('mri.vol.cortex_ml', 'Cerebral cortex (grey matter), both sides', (3, 42)),
    ('mri.vol.white_matter_ml', 'Cerebral white matter, both sides', (2, 41)),
    ('mri.vol.hippocampus_ml', 'Hippocampus, both sides', (17, 53)),
    ('mri.vol.lateral_ventricles_ml', 'Lateral ventricles, both sides', (4, 5, 43, 44)),
    ('mri.vol.cerebellum_ml', 'Cerebellum, both sides', (7, 8, 46, 47)),
    ('mri.vol.brainstem_ml', 'Brain-stem', (16,)),
]
NOT_BRAIN = (0, 4, 5, 14, 15, 24, 43, 44)     # background, ventricles, CSF

DEEPACSA = {
    'rf': ('Rectus femoris', 'unet3plus_RectFem_v0.3.1.h5', '1cbe8774eb6c6f2f0df9ee3c08b38025', 362509440, ('thigh_left', 'thigh_right')),
    'vl': ('Vastus lateralis', 'unet3plus_VastusLat_v0.3.1.h5', '54eb943b31a7d6768c876de80d177810', 362509440, ('thigh_left', 'thigh_right')),
    'vm': ('Vastus medialis', 'vgg16Unet_VastusMed_v0.3.2.h5', 'c8bcefa64d3f5eb45e1dd5707184a71d', 272926360, ('thigh_left', 'thigh_right', 'knee_left', 'knee_right')),
    'gm': ('Gastrocnemius medialis', 'VGG16Unet_Gastro_v0.3.1.h5', '5e295b251f2336ab6d4d64b550e1869c', 272926360, ('leg_left', 'leg_right')),
    'bflh': ('Biceps femoris long head', 'unet3plus_BicepsFemLh_v0.3.2.h5', '8bc9831d73d9d9ad2873862855415645', 362530136, ('thigh_left', 'thigh_right')),
}

TOOLS = {
    'synthseg': {
        'name': 'Brain structures (SynthSeg)', 'modalities': ['MRI'], 'regions': ['brain', 'head_neck'], 'needs_3d': True,
        'licence': 'SynthSeg Apache-2.0 (Billot et al. 2023); DIPY PyTorch port BSD-3', 'runtime': 'about 1 to 3 minutes',
        'what': 'Outlines 32 brain structures and gives their volumes in ml.',
        'reference': 'Billot B. et al. (2023) SynthSeg. Medical Image Analysis 86:102789. doi:10.1016/j.media.2023.102789',
    },
    **{f'deepacsa_{k}': {
        'name': f'Muscle cross-sectional area: {v[0]} (DeepACSA)', 'modalities': ['US'], 'regions': list(v[4]), 'needs_3d': False,
        'needs_scale': True, 'licence': 'Apache-2.0 (code and models, Zenodo record 19130694)', 'runtime': 'a few seconds',
        'download_mb': round(v[3] / 1e6), 'what': f'Outlines the {v[0].lower()} in a transverse ultrasound image and gives its area in cm².',
        'reference': 'Ritsche P. et al. (2022) DeepACSA. Med Sci Sports Exerc 54(12):2188-2195. doi:10.1249/MSS.0000000000003010',
    } for k, v in DEEPACSA.items()},
}


class SegmentError(RuntimeError):
    pass


def installed(tool: str) -> tuple[bool, str | None]:
    try:
        import torch  # noqa: F401
    except Exception:
        return False, 'PyTorch is not installed on this server (requirements-imaging.txt).'
    if tool == 'synthseg':
        try:
            from dipy.nn.torch.synthseg import SynthSeg  # noqa: F401
        except Exception:
            return False, 'DIPY is not installed on this server (requirements-imaging.txt).'
    elif tool.startswith('deepacsa_'):
        try:
            os.environ.setdefault('KERAS_BACKEND', 'torch')
            import keras  # noqa: F401
            import h5py  # noqa: F401
        except Exception:
            return False, 'Keras/h5py are not installed on this server (requirements-imaging.txt).'
    return True, None


def fits(tool: str, scan: dict, meta: dict) -> str | None:
    """Why a tool cannot run on a scan, or None."""
    t = TOOLS.get(tool)
    if not t:
        return 'Unknown tool.'
    if scan['modality'] not in t['modalities']:
        return f'{t["name"]} needs a {" or ".join(t["modalities"])} scan.'
    if scan['region'] not in t['regions']:
        from .imaging import SCAN_REGIONS
        return f'{t["name"]} is for these body parts: {", ".join(SCAN_REGIONS.get(r, r).lower() for r in t["regions"])}.'
    if t.get('needs_3d') and (not meta.get('oriented') or meta['shape'][0] < 20):
        return 'This tool needs a 3D scan with a known orientation (upload it as NIfTI .nii/.nii.gz).'
    if t.get('needs_scale') and not scan_scale(scan, meta):
        return 'Set the image scale first (mm per pixel, or the image depth in cm), so the area is in cm².'
    return None


def scan_scale(scan: dict, meta: dict) -> float | None:
    """mm per pixel for 2D ultrasound: typed by the coach, else from the DICOM ultrasound region."""
    s = scan.get('scale_mm_per_px')
    if isinstance(s, (int, float)) and s > 0:
        return float(s)
    if meta.get('spacing_known'):
        sy, sx = meta['spacing_mm'][1], meta['spacing_mm'][2]
        if abs(sy - sx) / max(sy, sx) < 0.02:
            return float(sx)
    return None

# ------------------------------------------------------------------ model files


def _md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def deepacsa_model_file(key: str) -> Path:
    _, name, md5, size, _ = DEEPACSA[key]
    folder = MODEL_DIR / 'deepacsa'
    path = folder / name
    with _LOCK:
        if path.is_file() and path.stat().st_size == size:
            return path
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.part')
        req = urllib.request.Request(_ZENODO.format(name=name), headers={'User-Agent': 'AtlasImaging/1.0'})
        try:
            with urllib.request.urlopen(req, timeout=60) as r, tmp.open('wb') as fh:
                shutil.copyfileobj(r, fh, 1 << 20)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise SegmentError(f'Could not download the DeepACSA model from Zenodo: {exc}') from exc
        if tmp.stat().st_size != size or _md5(tmp) != md5:
            tmp.unlink(missing_ok=True)
            raise SegmentError('The downloaded DeepACSA model did not match its published checksum; nothing was used.')
        tmp.replace(path)
        return path

# ------------------------------------------------------------------ runners
_MODELS: dict = {}


def _synthseg_model():
    if 'synthseg' not in _MODELS:
        os.environ.setdefault('DIPY_HOME', str(MODEL_DIR / 'dipy'))
        from dipy.nn.torch.synthseg import SynthSeg
        _MODELS['synthseg'] = SynthSeg()
    return _MODELS['synthseg']


SYNTHSEG_PATCH = int(os.environ.get('ATLAS_SYNTHSEG_PATCH', '128'))   # voxels per side, multiple of 16


def _blend_weights(p: int) -> np.ndarray:
    """Gaussian patch weights (sigma = p/8, as nnU-Net) so patch edges count less."""
    g = np.exp(-0.5 * ((np.arange(p) - (p - 1) / 2) / (p / 8)) ** 2)
    w = g[:, None, None] * g[None, :, None] * g[None, None, :]
    return (w / w.max()).astype(np.float32) + 1e-3


def synthseg_predict(model, t1: np.ndarray, affine: np.ndarray, *, patch: int | None = None, return_prob: bool = False):
    """Memory-lean version of DIPY SynthSeg.predict (dipy 1.12, BSD-3).

    DIPY runs the U-Net on the whole 192^3 grid at once with autograd on. On CPU that
    passed 8 GB, the size of the Atlas server. Here the network runs on overlapping
    patches (Gaussian-blended), without autograd, and the post-processing works one
    channel at a time. Every other step is DIPY's: same resampling, normalisation,
    left/right flip averaging, smoothing (sigma 0.5), island removal per topology
    class and label table. Returns (labels in the input grid, label names) or, with
    return_prob, the (192, 192, 192, 33) probabilities like DIPY's return_prob.
    """
    import torch
    from scipy.ndimage import gaussian_filter
    from dipy.nn.utils import normalize, recover_img, transform_img
    from dipy.segment.utils import remove_holes_and_islands

    p = patch or SYNTHSEG_PATCH
    n = 192
    img, params = transform_img(np.asarray(t1, dtype=np.float32), np.asarray(affine), target_voxsize=(1.0, 1.0, 1.0),
                                final_size=(n, n, n), order=3)
    lo, hi = np.percentile(img, (0.5, 99.5))
    img = normalize(img, min_v=lo, max_v=hi, new_min=0, new_max=1).astype(np.float32)
    starts = sorted(set(list(range(0, n - p + 1, p // 2)) + [n - p]))
    w = _blend_weights(p)
    wsum = np.zeros((n, n, n), np.float32)
    for a in starts:
        for b in starts:
            for c in starts:
                wsum[a:a + p, b:b + p, c:c + p] += w
    pred = np.zeros((33, n, n, n), np.float32)
    flip = np.asarray(model.flip_indices)
    net = model.model
    net.eval()
    with torch.inference_mode():
        for flipped in (False, True):
            src = np.ascontiguousarray(img[::-1]) if flipped else img
            for a in starts:
                for b in starts:
                    for c in starts:
                        x = torch.from_numpy(np.ascontiguousarray(src[a:a + p, b:b + p, c:c + p]))[None, None]
                        out = net(x)[0].numpy() * w
                        if flipped:      # back to the original side, left/right labels swapped as DIPY does
                            pred[:, n - a - p:n - a, b:b + p, c:c + p] += out[flip][:, ::-1]
                        else:
                            pred[:, a:a + p, b:b + p, c:c + p] += out
                        del out, x
    for ch in range(33):
        pred[ch] /= 2 * wsum
        pred[ch] = gaussian_filter(pred[ch], 0.5)
    del wsum
    mask = remove_holes_and_islands(pred[1:].sum(axis=0) > 0.25, remove_holes=False).astype(bool)
    pred[1:] *= mask[None]
    topo = np.asarray(model.topological_classes)
    for cls in np.unique(topo)[1:]:
        idx = np.where(topo == cls)[0]
        keep = np.zeros((n, n, n), bool)
        for i in idx:
            keep |= pred[i] > 0.25
        keep = remove_holes_and_islands(keep, remove_holes=False).astype(bool)
        for i in idx:
            pred[i] *= keep
    if return_prob:
        with np.errstate(invalid='ignore', divide='ignore'):
            pred /= pred.sum(axis=0)[None]
        return np.moveaxis(pred, 0, -1)
    lab = np.asarray(model.labels_segmentation)[pred.argmax(axis=0)].astype(np.int32)
    del pred
    lab = recover_img(lab, params, order=0)
    return np.round(lab).astype(np.int32), model.label_dict


def run_synthseg(vol: np.ndarray, meta: dict, model=None) -> dict:
    """vol: (z, y, x) in RAS+ (canonical NIfTI), spacing_mm (z, y, x)."""
    model = model or _synthseg_model()
    sz, sy, sx = meta['spacing_mm']
    t1 = np.transpose(np.asarray(vol, dtype=np.float32), (2, 1, 0))       # back to (x, y, z)
    affine = np.diag([sx, sy, sz, 1.0])
    if hasattr(model, 'model') and hasattr(model, 'flip_indices'):          # the real DIPY model
        labels, names = synthseg_predict(model, t1, affine)
    else:                                                                    # test doubles
        labels, names, _mask = model.predict(t1, affine)
    labels = np.transpose(np.asarray(labels), (2, 1, 0)).astype(np.uint8)  # (z, y, x)
    return synthseg_measures(labels, meta['spacing_mm'], names)


def synthseg_measures(labels: np.ndarray, spacing_mm, names: dict) -> dict:
    vox_ml = float(np.prod(spacing_mm)) / 1000.0
    counts = np.bincount(labels.ravel(), minlength=61)
    measures = []
    for mid, label, ids in SYNTHSEG_TOTALS:
        if ids is None:
            n = int(sum(c for i, c in enumerate(counts) if i not in NOT_BRAIN and i in names))
        else:
            n = int(sum(counts[i] for i in ids))
        measures.append({'metric_id': mid, 'label': label, 'value': round(n * vox_ml, 2), 'unit': 'ml'})
    for i, name in sorted(names.items()):
        if i == 0:
            continue
        slug = name.lower().replace(' ', '_').replace('-', '_')
        measures.append({'metric_id': f'mri.vol.{slug}_ml', 'label': name.capitalize(), 'value': round(int(counts[i]) * vox_ml, 2),
                         'unit': 'ml', 'detail': True})
    return {'labels': labels, 'names': {int(k): v for k, v in names.items() if k}, 'measures': measures}


def _deepacsa_model(key: str):
    if key not in _MODELS:
        os.environ.setdefault('KERAS_BACKEND', 'torch')
        import keras
        _MODELS.clear() if len(_MODELS) > 2 else None        # keep memory bounded: a few models at most
        class Conv2DTransposeCompat(keras.layers.Conv2DTranspose):
            # Some published DeepACSA files carry a 'groups' setting this Keras version does not take (always 1 there).
            def __init__(self, *args, groups=1, **kwargs):
                super().__init__(*args, **kwargs)
        _MODELS[key] = keras.models.load_model(str(deepacsa_model_file(key)), compile=False,
                                               custom_objects={'Conv2DTranspose': Conv2DTransposeCompat})
    return _MODELS[key]


def deepacsa_postprocess(prob: np.ndarray, height: int, width: int) -> np.ndarray:
    """DeepACSA's own steps (apo_model.postprocess_image): threshold 0.5, back to the image size, keep the largest
    region, fill holes smaller than 5000 pixels, smooth the edge (10x10 ellipse, dilate x2 then erode x2)."""
    import cv2
    from scipy import ndimage
    m = cv2.resize((prob > 0.5).astype(np.uint8), (width, height), interpolation=cv2.INTER_NEAREST)
    lab, n = ndimage.label(m)
    if n == 0:
        return np.zeros((height, width), np.uint8)
    sizes = np.bincount(lab.ravel())
    sizes[0] = 0
    m = lab == int(np.argmax(sizes))
    holes, nh = ndimage.label(~m)
    if nh:
        hs = np.bincount(holes.ravel())
        edge = set(np.unique(np.concatenate([holes[0], holes[-1], holes[:, 0], holes[:, -1]])).tolist())
        small = [i for i in range(1, nh + 1) if hs[i] < 5000 and i not in edge]
        if small:
            m = m | np.isin(holes, small)
    m = m.astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (10, 10))
    m = cv2.erode(cv2.dilate(m, kernel, iterations=2), kernel, iterations=2)
    return (m > 0).astype(np.uint8)


def run_deepacsa(key: str, img: np.ndarray, mm_per_px: float, model=None) -> dict:
    """img: one 2D grey (H, W) or RGB (H, W, 3) frame, 0-255."""
    import cv2
    model = model or _deepacsa_model(key)
    a = np.asarray(img, dtype=np.float32)
    if a.ndim == 2:
        a = np.repeat(a[..., None], 3, axis=2)
    h, w = a.shape[:2]
    shape = getattr(model, 'input_shape', None) or (None, 256, 256, 3)
    ih, iw = shape[1] or 256, shape[2] or 256
    x = cv2.resize(a, (iw, ih), interpolation=cv2.INTER_AREA if ih < h else cv2.INTER_LINEAR)[None] / 255.0
    try:
        out = model.predict(x, verbose=0)
    except TypeError:
        out = model.predict(x)
    if isinstance(out, (list, tuple)):
        out = out[0]
    prob = np.asarray(out)[0, ..., 0]
    mask = deepacsa_postprocess(prob, h, w)
    px = int(mask.sum())
    grey = a.mean(axis=2)
    return {'mask': mask, 'measures': [
        {'metric_id': f'us.acsa_{key}_cm2', 'label': f'{DEEPACSA[key][0]} cross-sectional area', 'unit': 'cm²',
         'value': round(px * (mm_per_px ** 2) / 100.0, 2) if px else None},
        {'metric_id': f'us.echo_{key}_au', 'label': f'{DEEPACSA[key][0]} echo intensity (mean grey value, device-dependent)',
         'unit': 'a.u.', 'value': round(float(grey[mask > 0].mean()), 1) if px else None},
    ]}


def cm2(px: int, mm_per_px: float) -> float:
    return px * mm_per_px ** 2 / 100.0


def finite(v):
    return v if isinstance(v, (int, float)) and math.isfinite(v) else None
