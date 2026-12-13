"""Realistic 3D brain for the Imaging tab (owner 2026-12-13): one rotatable brain per EEG test, under Sleep or
Wakefulness, lit from the pipelines. (Heart and body were tried and dropped by the owner: "just do the brain".)

Geometry: BodyParts3D 4.0 (Database Center for Life Science, Japan), CC BY 4.0, "partof" release, 99% polygon
reduction. Mitsuhashi N. et al. (2009) Nucleic Acids Res 37:D782-D785, doi:10.1093/nar/gkn613. It is one adult male
reference body (from the TARO MRI set), not the athlete's own anatomy. The archive (65 MB) is downloaded once on first
use, checked against a pinned SHA-256, and turned into one small brain scene that is cached on the volume.

What "lighting up" means here is written next to every rule (LIGHT_RULES) and shown in the app. Nothing on these
model is a measurement of the athlete's brain except the scan outline volumes, which come from the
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
# x +75, right lung x -58; eyes at y -154, cerebellum at y -44. (BodyParts3D 4.0 'lung' = airways and vessels only.)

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
def _sided(parts):
    out = []
    for key, label, names in parts:
        for s, S in (('left', 'Left'), ('right', 'Right')):
            out.append((key.format(s=s[0]), label.format(S=S), [n.format(s=s) for n in names]))
    return out


SCENES = {'brain': _sided(BRAIN) + BRAIN_MID}

# ------------------------------------------------------------------ what lights up, and why (shown in the app)

BRAIN_NOTE = ('Scalp EEG is drawn on the lobe that lies under each electrode (standard 10-20 placement). EEG at the scalp '
              'mixes activity from a wide area, so this shows where the electrode sits, not where the signal comes from. '
              'Scan volumes light up the structure that was measured on the athlete\'s own MRI.')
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
    meta['offsets'] = {'positions': 0, 'indices': len(blob[0]), 'regions': None}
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


# EEG test types (Neuro-Buddy "Test Type" of the recordings: shelves.TASKS) and the brain state each one shows
TESTS = {
    'sleep': ('sleep', 'Sleep EEG'),
    'oddball': ('wake', 'Oddball (attention task, P300)'),
    'motor': ('wake', 'Motor imagery'),
    'unspecified': ('wake', 'Unspecified (resting or other awake recording)'),
}
STATES = {'sleep': 'Sleep', 'wake': 'Wakefulness'}
# The statistic a brain opens on (the coach can pick any other, or the largest change of any statistic). Lighting a lobe
# when ANY of ~37 per-channel statistics is out of range lights nearly everything, so each test opens on its usual band.
DEFAULT_STAT = {
    'sleep': ('delta_relative', 'Slow (delta) waves are the main EEG sign of deep sleep.'),
    'oddball': ('alpha_relative', 'Alpha drops over areas that are busy, so it shows where attention changed activity.'),
    'motor': ('beta_relative', 'Imagining a movement lowers beta over the movement areas (C3, Cz, C4).'),
    'unspecified': ('alpha_relative', 'Alpha is the main rhythm of the awake, resting brain.'),
}
EMPTY = {
    'sleep': 'No sleep EEG for this athlete yet. Add a P02 EEG recording with Test Type "Sleep" (baselines and a testing night) and this brain lights up.',
    'wake': 'No awake EEG for this athlete yet. Add P02 EEG recordings with Test Type Oddball, Motor imagery or Unspecified (baselines and a testing file).',
}
SINGLE = ('A single recording: there are no baselines to compare it with, so nothing lights up yet. '
          'Add at least two baselines and a testing recording of this test.')
SLEEP_STUDY_NOTE = ('Sleep study (P05) EEG values come from one reference channel over the whole night, so they are listed '
                    'here and not drawn on a lobe.')


def _worse(a: dict | None, b: dict) -> dict:
    if a is None:
        return b
    ra, rb = imaging.STATUS_RANK.get(a['status'], 0), imaging.STATUS_RANK.get(b['status'], 0)
    if rb != ra:
        return b if rb > ra else a
    za, zb = abs(a.get('z') or 0), abs(b.get('z') or 0)
    return b if zb > za else a


def light_electrodes(electrodes: list[dict], stat: str = '') -> dict:
    """Brain parts lit by scalp electrodes: part -> {status, z, rows}. stat '' = every statistic (largest change)."""
    out: dict[str, dict] = {}
    for e in electrodes:
        for mid, m in e['metrics'].items():
            if stat and mid != stat:
                continue
            row = {'label': f'{e["name"]}: {mid}', 'metric_id': mid, 'value': m.get('value'), 'z': m.get('z'),
                   'status': m.get('status') or 'descriptive'}
            for p in e['parts']:
                slot = out.setdefault(p, {'status': 'none', 'z': None, 'rows': []})
                slot['rows'].append(row)
                best = _worse({'status': slot['status'], 'z': slot['z']} if slot['status'] != 'none' else None, row)
                slot['status'], slot['z'] = best['status'], best.get('z')
    return out


def _eeg_brain(rep: dict) -> dict:
    task = str(rep.get('submodule') or 'unspecified').lower()
    task = task if task in TESTS else 'unspecified'
    state, label = TESTS[task]
    one = imaging.build_map({'id': '', 'name': ''}, {'id': '', 'name': ''}, [rep])['brain']['electrodes']
    electrodes = [{'name': e['name'], 'parts': electrode_parts(e['name']),
                   'metrics': {k: {'value': v.get('value'), 'z': v.get('z'), 'status': v.get('status')}
                               for k, v in e['metrics'].items()}} for e in one]
    placed = [e for e in electrodes if e['parts']]
    stats = sorted({k for e in placed for k in e['metrics']})
    stat, why = DEFAULT_STAT[task]
    if stat not in stats:
        stat, why = '', ''
    lit = light_electrodes(placed, stat)
    message = ''
    if rep.get('role') != 'comparison':
        message = SINGLE
    elif not placed:
        message = 'This comparison has no results by electrode on standard 10-20 positions, so nothing can be placed on the brain.'
    return {'kind': 'eeg', 'test': task, 'state': state, 'label': label, 'report_id': rep.get('report_id'),
            'title': rep.get('title'), 'date': str(rep.get('created_at') or '')[:10], 'role': rep.get('role'),
            'electrodes': placed, 'unplaced': sorted(e['name'] for e in electrodes if not e['parts']),
            'stats': stats, 'default_stat': stat, 'default_why': why,
            'lit': sorted(k for k, v in lit.items() if v['status'] != 'none'), 'message': message}


def brains(reports: list[dict], measures: list[dict]) -> dict:
    """The 3D brains of one athlete: one per EEG test (latest report of each test), grouped by Sleep / Wakefulness,
    plus the MRI structure brain when the athlete has SynthSeg volumes. reports: latest reports (one per P02 test)."""
    out = {'states': {s: {'name': n, 'brains': [], 'empty': EMPTY[s], 'extra': []} for s, n in STATES.items()},
           'structure': None, 'note': BRAIN_NOTE}
    order = list(TESTS)
    eeg = [r for r in reports if r.get('pipeline_id') == 'P02' and r.get('module_id') == 'eeg']
    for rep in sorted(eeg, key=lambda r: order.index(str(r.get('submodule') or 'unspecified').lower())
                      if str(r.get('submodule') or 'unspecified').lower() in order else len(order)):
        b = _eeg_brain(rep)
        out['states'][b['state']]['brains'].append(b)
    for rep in reports:                       # P05 sleep study: whole-night EEG on one channel, listed only
        if rep.get('pipeline_id') == 'P05' and rep.get('module_id') == 'sleep_study':
            rows = [imaging._row_out(r, rep, ('brain',), 'Sleep study EEG') for r in rep.get('evidence') or []
                    if str(r.get('metric_id') or '').startswith('eeg.')]
            if rows:
                out['states']['sleep']['extra'].append({'title': rep.get('title') or 'Sleep study', 'note': SLEEP_STUDY_NOTE,
                                                        'rows': [{k: r.get(k) for k in ('label', 'metric_id', 'value', 'unit', 'z', 'status')} for r in rows]})
    parts: dict[str, dict] = {}
    for g in measures:                        # athlete's own MRI (SynthSeg research outlines)
        if g.get('tool') != 'synthseg':
            continue
        for r in g['rows']:
            for p in SCAN_PARTS.get(r['metric_id'], []):
                row = {'label': r['label'], 'metric_id': r['metric_id'], 'value': r.get('value'), 'unit': r.get('unit'),
                       'z': r.get('z'), 'status': imaging.status_of(str(r.get('flag') or ''))}
                slot = parts.setdefault(p, {'status': 'none', 'z': None, 'rows': []})
                slot['rows'].append(row)
                best = _worse({'status': slot['status'], 'z': slot['z']} if slot['status'] != 'none' else None, row)
                slot['status'], slot['z'] = best['status'], best.get('z')
    if parts:
        out['structure'] = {'kind': 'structure', 'label': 'Brain structure (MRI volumes)', 'parts': parts,
                            'lit': sorted(parts), 'note': 'Volumes measured on the athlete\'s own MRI (research outline). '
                            'Not a state of sleep or wakefulness.'}
    return out
