"""Realistic 3D anatomy for the Imaging tab (owner 2026-12-13): brain, heart and body that light up from the pipelines.

Geometry: BodyParts3D 4.0 (Database Center for Life Science, Japan), CC BY 4.0, "partof" release, 99% polygon
reduction. Mitsuhashi N. et al. (2009) Nucleic Acids Res 37:D782-D785, doi:10.1093/nar/gkn613. It is one adult male
reference body (from the TARO MRI set), not the athlete's own anatomy. The archive (65 MB) is downloaded once on first
use, checked against a pinned SHA-256, and turned into three small scenes that are cached on the volume.

What "lighting up" means here is written next to every rule (LIGHT_RULES) and shown in the app. Nothing on these
models is a measurement of the athlete's brain or heart except the scan outline volumes, which come from the
athlete's own scan.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import re
import threading
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

from . import imaging

ATTRIBUTION = ('3D anatomy: BodyParts3D, © The Database Center for Life Science, licensed under CC BY 4.0 '
               '(Mitsuhashi et al. 2009, doi:10.1093/nar/gkn613). Adapted: parts merged and re-centred. '
               'One adult male reference body, not the athlete.')
SOURCE = 'https://dbarchive.biosciencedbc.jp/data/bodyparts3d/LATEST/'
FILES = {   # name: (sha256, bytes), checked 2026-12-13 (release 4.0, archive dated 2026-11-27)
    'partof_BP3D_4.0_obj_99.zip': ('1fba9424c85fafa28ccebf939fd4a6b36cce216f51ae5936f790b0419cccee11', 64785437),
    'partof_element_parts.txt': ('3f5f6df1028eb122b30de77c711597b6bb8e5541658e5985859fd228adbf88ea', 651179),
}
OBJ_DIR = 'partof_BP3D_4.0_obj_99/'
SCENE_VERSION = 1

# BodyParts3D frame: millimetres, +Z up, +X = the body's LEFT, -Y = front. Checked on the archive: left lung centroid
# x +75, right lung x -58; eyes at y -154, cerebellum at y -44.

# Scene parts: (key, label, [FMA names], side). Parts are claimed in this order, so a gyrus listed before its lobe
# is drawn as its own part and left out of the lobe.
BRAIN = [
    ('hippocampus_{s}', '{S} hippocampus', ['{s} hippocampus']),
    ('lateral_ventricle_{s}', '{S} lateral ventricle', ['{s} lateral ventricle']),
    ('precentral_{s}', '{S} precentral gyrus (movement)', ['{s} precentral gyrus']),
    ('postcentral_{s}', '{S} postcentral gyrus (touch and body sense)', ['{s} postcentral gyrus']),
    ('frontal_{s}', '{S} frontal lobe', ['{s} frontal lobe']),
    ('parietal_{s}', '{S} parietal lobe', ['{s} parietal lobe']),
    ('temporal_{s}', '{S} temporal lobe', ['{s} temporal lobe']),
    ('occipital_{s}', '{S} occipital lobe', ['{s} occipital lobe']),
    ('insula_{s}', '{S} insula', ['{s} insula']),
    ('limbic_{s}', '{S} limbic lobe (cingulate and parahippocampal gyri)', ['{s} limbic lobe']),
]
BRAIN_MID = [
    ('cerebellum', 'Cerebellum', ['cerebellum']),
    ('brainstem', 'Brain stem', ['brainstem']),
]
HEART = [
    ('right_atrium', 'Right atrium (holds the heart\'s pacemaker, the sinoatrial node)', ['right atrium']),
    ('left_atrium', 'Left atrium', ['left atrium']),
    ('right_ventricle', 'Right ventricle', ['right ventricle']),
    ('left_ventricle', 'Left ventricle (pumps blood to the body)', ['left ventricle']),
    ('aorta', 'Aorta (first part)', ['ascending aorta', 'arch of aorta']),
    ('pulmonary_trunk', 'Pulmonary trunk', ['pulmonary trunk']),
    ('heart_other', 'Rest of the heart (valves, vessels on the heart)', ['heart']),
    ('lung_right', 'Right lung', ['right lung']),
    ('lung_left', 'Left lung', ['left lung']),
]
BODY = [('skin', 'Body surface', ['skin'])]


def _sided(parts):
    out = []
    for key, label, names in parts:
        for s, S in (('left', 'Left'), ('right', 'Right')):
            out.append((key.format(s=s[0]), label.format(S=S), [n.format(s=s) for n in names]))
    return out


SCENES = {
    'brain': _sided(BRAIN) + BRAIN_MID,
    'heart': HEART,
    'body': BODY,
}

# ------------------------------------------------------------------ what lights up, and why (shown in the app)

BRAIN_NOTE = ('Scalp EEG is drawn on the lobe that lies under each electrode (standard 10-20 placement). EEG at the scalp '
              'mixes activity from a wide area, so this shows where the electrode sits, not where the signal comes from. '
              'Scan volumes light up the structure that was measured on the athlete\'s own MRI.')
HEART_NOTE = ('Heart rate and HRV do not come from one chamber. Heart rate is set by the sinoatrial node in the right '
              'atrium, and HRV reflects the nerves acting on that node, so they light up the right atrium. Oxygen '
              'pulse follows how much blood the left ventricle pumps per beat, so it lights up the left ventricle. '
              'VO2 peak is a whole heart, lung and muscle measure, so it lights up the heart and lungs together. '
              'Nothing here is an image of the athlete\'s heart.')
BODY_NOTE = ('The body is a reference model. Each area takes the colour of the pipeline results placed there '
             '(the same placement as the flat map).')

# 10-20 electrode name prefix -> brain parts under it (sides added below). Longest prefixes first.
ELECTRODE_LOBES = [
    ('FP', ['frontal']), ('AF', ['frontal']), ('FT', ['temporal']), ('FC', ['frontal', 'precentral']),
    ('TP', ['temporal']), ('CP', ['postcentral', 'parietal']), ('PO', ['parietal', 'occipital']),
    ('T', ['temporal']), ('C', ['precentral', 'postcentral']), ('F', ['frontal']), ('P', ['parietal']),
    ('O', ['occipital']), ('I', ['occipital']), ('A', []), ('M', []),
]
# T3/T4/T5/T6 (old names) are temporal; they match 'T'.


def electrode_parts(name: str) -> list[str]:
    """'C3' -> ['precentral_l', 'postcentral_l']; 'Fz' -> both sides; unknown -> []."""
    m = re.fullmatch(r'([A-Z]+)(\d+|Z)', str(name or '').upper())
    if not m:
        return []
    prefix, num = m.groups()
    lobes = next((lobes for p, lobes in ELECTRODE_LOBES if prefix == p), None)
    if lobes is None:
        return []
    sides = ['l', 'r'] if num == 'Z' else (['l'] if int(num) % 2 else ['r'])
    return [f'{lobe}_{s}' for lobe in lobes for s in sides]


# SynthSeg measure -> brain parts (all on the athlete's own scan)
SCAN_PARTS = {
    'mri.vol.hippocampus_ml': ['hippocampus_l', 'hippocampus_r'],
    'mri.vol.left_hippocampus_ml': ['hippocampus_l'], 'mri.vol.right_hippocampus_ml': ['hippocampus_r'],
    'mri.vol.lateral_ventricles_ml': ['lateral_ventricle_l', 'lateral_ventricle_r'],
    'mri.vol.left_lateral_ventricle_ml': ['lateral_ventricle_l'], 'mri.vol.right_lateral_ventricle_ml': ['lateral_ventricle_r'],
    'mri.vol.cerebellum_ml': ['cerebellum'], 'mri.vol.brainstem_ml': ['brainstem'], 'mri.vol.brain_stem_ml': ['brainstem'],
    'mri.vol.cortex_ml': [f'{lobe}_{s}' for lobe in ('frontal', 'precentral', 'postcentral', 'parietal', 'temporal', 'occipital', 'insula', 'limbic') for s in 'lr'],
}

HEART_RULES = [   # (regex on metric_id, parts, why)
    (r'^(hr|hrv)\.|^heart\.(resting_hr|ln_rmssd|rmssd)|^lactate\.hr_at', ['right_atrium'],
     'Heart rate is set by the sinoatrial node in the right atrium; HRV reflects the nerves acting on it.'),
    (r'^vo2\.o2_pulse', ['left_ventricle'], 'Oxygen pulse follows the blood the left ventricle pumps per beat.'),
    (r'^vo2\.', ['right_atrium', 'left_atrium', 'right_ventricle', 'left_ventricle', 'lung_left', 'lung_right'],
     'VO2 is a whole heart, lung and muscle measure.'),
]
_HEART_RULES = [(re.compile(p), parts, why) for p, parts, why in HEART_RULES]


def heart_parts(metric_id: str) -> tuple[list[str], str]:
    for rx, parts, why in _HEART_RULES:
        if rx.search(str(metric_id or '')):
            return parts, why
    return [], ''


# Body surface: each skin vertex gets one flat-map region from its height (fraction of standing height, feet = 0)
# and side. Approximate zones of a reference adult; arms are split off by distance from the midline.
BODY_REGIONS = ['brain', 'upper_body', 'trunk', 'hips', 'thigh_left', 'thigh_right', 'knees', 'leg_left', 'leg_right', 'feet']


def body_region(h: float, x_left: float, half_shoulder: float) -> str:
    """h: height fraction 0..1; x_left: mm toward the body's left (negative = right)."""
    ax = abs(x_left)
    if h >= 0.86:
        return 'brain'
    if h >= 0.50 and ax > half_shoulder * 0.62:
        return 'upper_body'                               # shoulders and arms (hands hang to about h 0.45)
    if h < 0.50 and ax > half_shoulder * 0.78 and h > 0.36:
        return 'upper_body'                               # hands beside the thighs
    if h >= 0.60:
        return 'trunk' if h < 0.83 else 'upper_body'      # neck counted with shoulders
    if h >= 0.47:
        return 'hips'
    if h >= 0.30:
        return 'thigh_left' if x_left > 0 else 'thigh_right'
    if h >= 0.24:
        return 'knees'
    if h >= 0.045:
        return 'leg_left' if x_left > 0 else 'leg_right'
    return 'feet'


# ------------------------------------------------------------------ download and build

_LOCK = threading.Lock()
_STATE = {'building': False, 'error': None}


def model_dir() -> Path:
    from .segmenters import MODEL_DIR
    return Path(MODEL_DIR) / 'anatomy'


def _download(name: str) -> Path:
    sha, size = FILES[name]
    path = model_dir() / name
    if path.is_file() and path.stat().st_size == size:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.part')
    h = hashlib.sha256()
    req = urllib.request.Request(SOURCE + name, headers={'User-Agent': 'AtlasAnatomy/1.0'})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, 'wb') as out:
        while chunk := r.read(1 << 20):
            h.update(chunk)
            out.write(chunk)
    if h.hexdigest() != sha or tmp.stat().st_size != size:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f'{name}: the download does not match the pinned checksum. The source may have changed.')
    tmp.replace(path)
    return path


def _elements() -> dict[str, set[str]]:
    by_name: dict[str, set[str]] = {}
    with open(model_dir() / 'partof_element_parts.txt', newline='', encoding='utf-8') as f:
        for row in csv.reader(f, delimiter='\t'):
            if len(row) >= 3 and row[0] != 'concept id':
                by_name.setdefault(row[1].strip().lower(), set()).add(row[2].strip())
    return by_name


def parse_obj(text: str) -> tuple[np.ndarray, np.ndarray]:
    vs, fs = [], []
    for line in text.splitlines():
        if line.startswith('v '):
            vs.append(line.split()[1:4])
        elif line.startswith('f '):
            idx = [int(p.split('/')[0]) for p in line.split()[1:]]
            for k in range(1, len(idx) - 1):                  # fan-triangulate polygons
                fs.append((idx[0], idx[k], idx[k + 1]))
    v = np.asarray(vs, dtype=np.float32).reshape(-1, 3)
    f = np.asarray(fs, dtype=np.int64).reshape(-1, 3)
    f = np.where(f > 0, f - 1, len(v) + f)                     # OBJ is 1-based; negatives count from the end
    return v, f.astype(np.uint32)


def build_scene(scene: str, zf: zipfile.ZipFile, elements: dict[str, set[str]]) -> tuple[dict, bytes]:
    names = set(n[len(OBJ_DIR):-4] for n in zf.namelist() if n.startswith(OBJ_DIR) and n.endswith('.obj'))
    claimed: set[str] = set()
    parts, pos_chunks, idx_chunks, extra = [], [], [], []
    nv = ni = 0
    for key, label, fma in SCENES[scene]:
        files = set()
        for n in fma:
            files |= elements.get(n.lower(), set())
        files = sorted((files & names) - claimed)
        claimed.update(files)
        if not files:
            continue
        vv, ff, base = [], [], 0
        for fid in files:
            v, f = parse_obj(zf.read(f'{OBJ_DIR}{fid}.obj').decode('utf-8', 'replace'))
            vv.append(v); ff.append(f + base); base += len(v)
        v = np.concatenate(vv); f = np.concatenate(ff)
        parts.append({'key': key, 'label': label, 'v0': nv, 'nv': len(v), 'i0': ni, 'ni': int(f.size), 'elements': len(files)})
        pos_chunks.append(v); idx_chunks.append(f.ravel())
        nv += len(v); ni += int(f.size)
    if not parts:
        raise RuntimeError(f'No geometry found for the {scene} scene.')
    pos = np.concatenate(pos_chunks)
    # BodyParts3D (mm, +Z up, +X body's left, -Y front) -> viewer (mm, +Y up, +X body's left, +Z front), centred
    lo, hi = pos.min(0), pos.max(0)
    c = (lo + hi) / 2
    view = np.stack([pos[:, 0] - c[0], pos[:, 2] - c[2], -(pos[:, 1] - c[1])], axis=1).astype(np.float32)
    meta = {'scene': scene, 'version': SCENE_VERSION, 'parts': parts, 'vertices': int(nv), 'indices': int(ni),
            'size_mm': [round(float(x), 1) for x in (hi - lo)], 'attribution': ATTRIBUTION,
            'frame': 'mm; +Y up, +X = the body\'s left, +Z = front'}
    blob = [view.tobytes(), np.concatenate(idx_chunks).astype(np.uint32).tobytes()]
    if scene == 'body':
        h = (pos[:, 2] - lo[2]) / max(hi[2] - lo[2], 1e-6)
        x_left = pos[:, 0] - c[0]
        band = (h > 0.78) & (h < 0.82)                       # shoulder line: widest point near h 0.8
        half_shoulder = float(np.percentile(np.abs(x_left[band]), 99)) if band.any() else 200.0
        reg = np.array([BODY_REGIONS.index(body_region(float(a), float(b), half_shoulder)) for a, b in zip(h, x_left)], dtype=np.uint8)
        meta['vertex_regions'] = BODY_REGIONS
        blob.append(reg.tobytes())
    meta['offsets'] = {'positions': 0, 'indices': len(blob[0]), 'regions': len(blob[0]) + len(blob[1]) if scene == 'body' else None}
    return meta, b''.join(blob)


def scene_paths(scene: str) -> tuple[Path, Path]:
    d = model_dir()
    return d / f'{scene}.v{SCENE_VERSION}.json', d / f'{scene}.v{SCENE_VERSION}.bin.gz'


def ready() -> bool:
    return all(scene_paths(s)[0].is_file() and scene_paths(s)[1].is_file() for s in SCENES)


def build_all() -> None:
    zpath = _download('partof_BP3D_4.0_obj_99.zip')
    _download('partof_element_parts.txt')
    elements = _elements()
    with zipfile.ZipFile(zpath) as zf:
        for scene in SCENES:
            meta, blob = build_scene(scene, zf, elements)
            jp, bp = scene_paths(scene)
            tmp = bp.with_suffix('.tmp')
            with gzip.open(tmp, 'wb', compresslevel=6) as g:
                g.write(blob)
            tmp.replace(bp)
            jp.write_text(json.dumps(meta), encoding='utf-8')


def status() -> dict:
    return {'ready': ready(), 'building': _STATE['building'], 'error': _STATE['error'], 'attribution': ATTRIBUTION,
            'download_mb': round(FILES['partof_BP3D_4.0_obj_99.zip'][1] / 1e6)}


def ensure_started() -> dict:
    """Start the one-time download and build in the background; return the state."""
    if ready():
        return status()
    with _LOCK:
        if not _STATE['building'] and not ready():
            _STATE['building'] = True
            _STATE['error'] = None

            def run():
                try:
                    build_all()
                except Exception as exc:   # shown to the coach; the flat maps still work
                    _STATE['error'] = f'The 3D anatomy could not be prepared: {exc}'
                finally:
                    _STATE['building'] = False
            threading.Thread(target=run, name='anatomy-build', daemon=True).start()
    return status()


# ------------------------------------------------------------------ lighting from the athlete's results

def _worse(a: dict | None, b: dict) -> dict:
    if a is None:
        return b
    ra, rb = imaging.STATUS_RANK.get(a['status'], 0), imaging.STATUS_RANK.get(b['status'], 0)
    if rb != ra:
        return b if rb > ra else a
    za, zb = abs(a.get('z') or 0), abs(b.get('z') or 0)
    return b if zb > za else a


def lighting(the_map: dict, measures: list[dict], eeg_metric: str = '') -> dict:
    """Per scene and part: status, the signed z that sets the colour, and the rows behind it, with why each row is
    there. the_map: imaging_routes map payload (regions, brain electrodes). measures: imaging measure groups."""
    out = {'brain': {}, 'heart': {}, 'body': {}, 'notes': {'brain': BRAIN_NOTE, 'heart': HEART_NOTE, 'body': BODY_NOTE},
           'not_on_brain': [], 'eeg_metric': eeg_metric}

    def add(scene, part, row):
        slot = out[scene].setdefault(part, {'status': 'none', 'z': None, 'rows': []})
        slot['rows'].append(row)
        best = _worse({'status': slot['status'], 'z': slot['z']} if slot['status'] != 'none' else None, row)
        slot['status'], slot['z'] = best['status'], best.get('z')

    # brain: EEG electrodes -> lobes under them
    for e in the_map['brain']['electrodes']:
        parts = electrode_parts(e['name'])
        if not parts:
            continue
        items = [(eeg_metric, e['metrics'][eeg_metric])] if eeg_metric and eeg_metric in e['metrics'] else \
            ([] if eeg_metric else list(e['metrics'].items()))
        for mid, m in items:
            row = {'label': f'{e["name"]}: {mid}', 'metric_id': mid, 'value': m.get('value'), 'z': m.get('z'),
                   'status': m.get('status') or 'descriptive', 'why': f'Electrode {e["name"]} sits over this area (scalp EEG).',
                   'pipeline_id': 'P02', 'report_id': m.get('report_id')}
            for p in parts:
                add('brain', p, row)
    # brain: scan outline measures (athlete's own MRI)
    for g in measures:
        if g.get('tool') != 'synthseg':
            continue
        for r in g['rows']:
            parts = SCAN_PARTS.get(r['metric_id'])
            if not parts:
                continue
            flag = str(r.get('flag') or '')
            row = {'label': r['label'], 'metric_id': r['metric_id'], 'value': r.get('value'), 'unit': r.get('unit'), 'z': r.get('z'),
                   'status': imaging.status_of(flag), 'why': 'Volume measured on the athlete\'s own MRI (research outline).',
                   'pipeline_id': 'IMG'}
            for p in parts:
                add('brain', p, row)
    # brain region rows that have no place on the brain (questionnaires, sleep, global EEG)
    brain_region = next((r for r in the_map['regions'] if r['id'] == 'brain'), None)
    if brain_region:
        out['not_on_brain'] = [{'label': r.get('label') or r['metric_id'], 'group': r.get('group'), 'status': r['status']}
                               for r in brain_region['rows'] if not imaging.EEG_CHANNEL.match(r['metric_id'])]
    # heart
    hl = next((r for r in the_map['regions'] if r['id'] == 'heart_lungs'), None)
    for r in (hl['rows'] if hl else []):
        parts, why = heart_parts(r['metric_id'])
        for p in parts:
            add('heart', p, {**{k: r.get(k) for k in ('label', 'metric_id', 'value', 'unit', 'z', 'status', 'pipeline_id', 'report_id')}, 'why': why})
    # body: the flat-map regions
    for r in the_map['regions']:
        if r['id'] in BODY_REGIONS:
            out['body'][r['id']] = {'status': r['status'], 'z': None, 'rows': [], 'count': len(r['rows'])}
    return out
