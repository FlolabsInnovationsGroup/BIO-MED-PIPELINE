"""P07 CT body scan (research only, not a diagnosis). Owner 2026-12-20 02:15-02:18Z: "include an import option for CT
scans", "use the same validated methods", "the CT scans are used to make an athlete body and if not the original one is
used". Part of the ANAT-002 / ANAT-004 work: installed only when ATLAS_ANAT004=1 (anat_routes.install).

Input (one shelf = one scan):
- the CT scan as NIfTI (.nii or .nii.gz), and
- the segmentation made by TotalSegmentator (task "total", Apache-2.0 weights): its output folder zipped
  (one <structure>.nii.gz per structure, as `TotalSegmentator -i ct.nii.gz -o segmentations` writes it), or
- with "Segmentation: run TotalSegmentator here" and the optional CT install (requirements-ct.txt), only the scan
  (NIfTI, or a DICOM series as a .zip); the Atlas then runs TotalSegmentator itself and keeps its output on the shelf.

Methods (the same as the ANAT-002 benchmark and TotalSegmentator's own statistics, totalsegmentator/statistics.py):
- Segmentation: TotalSegmentator (Wasserthal et al., Radiology: Artificial Intelligence 2023;5:e230024; nnU-Net,
  Isensee et al., Nature Methods 2021), mean Dice 0.943 on its 104-structure test set. Accuracy on this athlete's scan is
  not known without a radiologist's check, so every result needs review.
- Volume of a structure = number of its voxels x the voxel volume from the NIfTI header (mm3), reported in mL.
- A structure that touches the edge of the scan is cut off, so its volume is incomplete: it is listed but not used
  (TotalSegmentator's statistics leave such masks out the same way, exclude_masks_at_border).
- Attenuation (HU) = mean CT value inside the liver and spleen masks (needs the scan). Liver minus spleen is shown.
  Published reference: on an UNENHANCED scan a liver attenuation of 40 HU or less marks moderate-to-severe fatty liver
  (Boyce et al., AJR 2010;194:623-628; 100 % specific but about 50 % sensitive, Lawrence et al., AJR 2012). With
  contrast or an unknown phase the reference is not applied.
- Organ volume against the population: centile charts built from TotalSegmentator volumes exist (Radiology: Artificial
  Intelligence 2026, doi 10.1148/ryai.250506), but their values are not loaded in the Atlas yet, so volumes are compared
  only with the athlete's own earlier scans (the Atlas rule: at least 2 baselines, flag at +/-3 SD).
- The athlete's own body: each structure's mask is reduced to a coarse grid, its outer faces become a surface, which is
  smoothed (Laplacian, 3 passes) and placed in millimetres with the scan's own orientation (NIfTI sform/qform). The
  shapes are for display; the volumes come from the full-resolution masks.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import re
import shutil
import struct
import subprocess
import zipfile
from datetime import date
from pathlib import Path

import numpy as np

from . import render
from .adapter_base import Adapter, AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .render import esc, num

ENGINE_VERSION = 'atlas-ct-scan/0.1.0'
SHAPES_FILE = '_atlas_ct_shapes.json.gz'
TS_OUT = '_totalsegmentator'
GRID = 40                      # coarse grid for the display shapes (voxels along the longest side of a structure)
MAX_SCAN_VOXELS = 700_000_000
RESEARCH_NOTE = ('RESEARCH ONLY, NOT A DIAGNOSIS. Made by image-reading software (TotalSegmentator) that is not cleared as '
                 'a medical device for this use. A radiologist must review the scan and these outlines before anyone acts '
                 'on them.')
HU_STRUCTURES = ('liver', 'spleen')
LIVER_STEATOSIS_HU = 40.0
DTYPES = {2: np.uint8, 4: np.int16, 8: np.int32, 16: np.float32, 64: np.float64, 256: np.int8, 512: np.uint16,
          768: np.uint32}


# ------------------------------------------------------------------ NIfTI-1 (no extra library)
def read_nifti(raw: bytes, what: str = 'NIfTI') -> dict:
    """-> {data (3-D array, x-y-z), zooms (mm), affine (4x4, voxel index -> mm), slope, inter}"""
    if raw[:2] == b'\x1f\x8b':
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError) as exc:
            raise AdapterInputError(f'{what}: the .gz file is damaged.') from exc
    if len(raw) < 352:
        raise AdapterInputError(f'{what}: not a NIfTI file (too short).')
    e = next((x for x in '<>' if struct.unpack(x + 'i', raw[:4])[0] in (348, 540)), None)
    if e is None:
        raise AdapterInputError(f'{what}: not a NIfTI file.')
    if struct.unpack(e + 'i', raw[:4])[0] == 540:
        raise AdapterInputError(f'{what}: NIfTI-2 is not supported; save as NIfTI-1 (TotalSegmentator writes NIfTI-1).')
    if raw[344:347] not in (b'n+1', b'ni1'):
        raise AdapterInputError(f'{what}: not a NIfTI-1 file.')
    dim = struct.unpack(e + '8h', raw[40:56])
    dtype_code = struct.unpack(e + 'h', raw[70:72])[0]
    pixdim = struct.unpack(e + '8f', raw[76:108])
    vox_offset = int(struct.unpack(e + 'f', raw[108:112])[0])
    slope, inter = struct.unpack(e + '2f', raw[112:120])
    qform_code, sform_code = struct.unpack(e + '2h', raw[252:256])
    if dtype_code not in DTYPES:
        raise AdapterInputError(f'{what}: voxel type {dtype_code} is not supported.')
    ndim = dim[0]
    if ndim < 3 or any(d < 1 for d in dim[1:4]) or (ndim > 3 and any(d > 1 for d in dim[4:ndim + 1])):
        raise AdapterInputError(f'{what}: expected one 3-D volume.')
    shape = tuple(int(d) for d in dim[1:4])
    n = shape[0] * shape[1] * shape[2]
    if n > MAX_SCAN_VOXELS:
        raise AdapterInputError(f'{what}: the volume is too large ({n:,} voxels).')
    dt = np.dtype(DTYPES[dtype_code]).newbyteorder(e)
    if vox_offset + n * dt.itemsize > len(raw):
        raise AdapterInputError(f'{what}: the file is shorter than its header says.')
    data = np.frombuffer(raw, dtype=dt, count=n, offset=vox_offset).reshape(shape, order='F')
    zooms = tuple(abs(float(z)) for z in pixdim[1:4])
    if not all(z > 0 and math.isfinite(z) for z in zooms):
        raise AdapterInputError(f'{what}: the voxel size in the header is missing.')
    if sform_code > 0:
        rows = struct.unpack(e + '12f', raw[280:328])
        affine = np.vstack([np.array(rows, float).reshape(3, 4), [0, 0, 0, 1]])
    elif qform_code > 0:
        b, c, d = struct.unpack(e + '3f', raw[256:268])
        off = struct.unpack(e + '3f', raw[268:280])
        a = math.sqrt(max(0.0, 1.0 - (b * b + c * c + d * d)))
        R = np.array([[a * a + b * b - c * c - d * d, 2 * (b * c - a * d), 2 * (b * d + a * c)],
                      [2 * (b * c + a * d), a * a + c * c - b * b - d * d, 2 * (c * d - a * b)],
                      [2 * (b * d - a * c), 2 * (c * d + a * b), a * a + d * d - c * c - b * b]])
        qfac = -1.0 if pixdim[0] < 0 else 1.0
        affine = np.eye(4)
        affine[:3, :3] = R * np.array([zooms[0], zooms[1], zooms[2] * qfac])
        affine[:3, 3] = off
    else:
        affine = np.diag([zooms[0], zooms[1], zooms[2], 1.0])
    return {'data': data, 'zooms': zooms, 'affine': affine, 'shape': shape,
            'slope': float(slope) if slope and math.isfinite(slope) else 1.0,
            'inter': float(inter) if math.isfinite(inter) else 0.0}


def write_nifti(data: np.ndarray, zooms=(1.0, 1.0, 1.0), affine=None) -> bytes:
    """Minimal NIfTI-1 writer (gzip), for the SYNTHETIC fixtures and tests."""
    codes = {np.dtype(v): k for k, v in DTYPES.items()}
    data = np.asarray(data)
    hdr = bytearray(352)
    struct.pack_into('<i', hdr, 0, 348)
    struct.pack_into('<8h', hdr, 40, 3, *data.shape, 1, 1, 1, 1)
    struct.pack_into('<h', hdr, 70, codes[data.dtype.newbyteorder('=')])
    struct.pack_into('<h', hdr, 72, data.dtype.itemsize * 8)
    struct.pack_into('<8f', hdr, 76, 1.0, *zooms, 0, 0, 0, 0)
    struct.pack_into('<f', hdr, 108, 352.0)
    struct.pack_into('<2f', hdr, 112, 1.0, 0.0)
    aff = np.diag([*zooms, 1.0]) if affine is None else np.asarray(affine, float)
    struct.pack_into('<2h', hdr, 252, 0, 1)
    struct.pack_into('<12f', hdr, 280, *aff[:3, :].ravel())
    hdr[344:348] = b'n+1\x00'
    return gzip.compress(bytes(hdr) + data.astype(data.dtype.newbyteorder('<')).tobytes(order='F'), mtime=0)


# ------------------------------------------------------------------ structures
def touches_border(mask: np.ndarray) -> bool:
    return bool(mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any()
                or mask[:, :, 0].any() or mask[:, :, -1].any())


def volume_ml(n_voxels: int, zooms) -> float:
    return n_voxels * zooms[0] * zooms[1] * zooms[2] / 1000.0


def surface(mask: np.ndarray, affine: np.ndarray, grid: int = GRID, smooth: int = 3) -> dict | None:
    """Display shape of one structure: outer faces of the mask on a coarse grid, smoothed, in mm. None if empty."""
    idx = np.argwhere(mask)
    if not len(idx):
        return None
    lo, hi = idx.min(0), idx.max(0) + 1
    sub = mask[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
    s = max(1, int(math.ceil(max(sub.shape) / grid)))
    pad = [(-n) % s for n in sub.shape]
    sub = np.pad(sub, [(0, p) for p in pad])
    g = sub.reshape(sub.shape[0] // s, s, sub.shape[1] // s, s, sub.shape[2] // s, s).any(axis=(1, 3, 5))
    g = np.pad(g, 1)
    quads = []
    corners = {0: ((0, 0, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1)), 1: ((0, 0, 0), (0, 0, 1), (1, 0, 1), (1, 0, 0)),
               2: ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))}
    for ax in range(3):
        a = np.take(g, range(0, g.shape[ax] - 1), axis=ax)
        b = np.take(g, range(1, g.shape[ax]), axis=ax)
        for sign, where in ((1, a & ~b), (-1, ~a & b)):
            pts = np.argwhere(where).astype(float)
            pts[:, ax] += 1
            c = np.array(corners[ax], float)
            q = pts[:, None, :] + c[None, :, :] - np.eye(3)[ax] * 0   # four corners of each face
            if sign < 0:
                q = q[:, ::-1, :]
            quads.append(q)
    q = np.concatenate(quads) if quads else np.zeros((0, 4, 3))
    if not len(q):
        return None
    verts, inv = np.unique(q.reshape(-1, 3), axis=0, return_inverse=True)
    inv = inv.reshape(-1, 4)
    faces = np.concatenate([inv[:, [0, 1, 2]], inv[:, [0, 2, 3]]])
    for _ in range(smooth):                                  # Laplacian smoothing over the face neighbours
        acc = np.zeros_like(verts)
        cnt = np.zeros(len(verts))
        for i, j in ((0, 1), (1, 2), (2, 0)):
            np.add.at(acc, faces[:, i], verts[faces[:, j]])
            np.add.at(cnt, faces[:, i], 1)
        verts = 0.5 * verts + 0.5 * acc / np.maximum(cnt, 1)[:, None]
    vox = (verts - 1) * s + lo - 0.5                         # back to the scan's voxel index (face at the voxel edge)
    mm = (affine[:3, :3] @ vox.T).T + affine[:3, 3]
    return {'v': np.round(mm, 1).ravel().tolist(), 'f': faces.astype(int).ravel().tolist(), 'grid_mm': round(
        float(s * max(abs(np.linalg.norm(affine[:3, i])) for i in range(3))), 2)}


def _label_of(name: str) -> str | None:
    base = Path(name).name
    m = re.fullmatch(r'(.+?)\.nii(\.gz)?', base, flags=re.I)
    return m.group(1) if m else None


def find_masks(folder: Path, names: list[str], known: set[str]) -> dict[str, bytes]:
    """structure name -> NIfTI bytes, from a zip of TotalSegmentator's output folder or loose <structure>.nii.gz files,
    or from the TotalSegmentator output the Atlas made earlier on this shelf."""
    out: dict[str, bytes] = {}
    for n in names:
        lab = _label_of(n)
        if lab in known:
            out[lab] = (folder / n).read_bytes()
        elif n.lower().endswith('.zip'):
            with zipfile.ZipFile(folder / n) as z:
                for info in z.infolist():
                    lab = _label_of(info.filename)
                    if lab in known and info.file_size <= 2_000_000_000:
                        out[lab] = z.read(info)
    ts = folder / TS_OUT
    if not out and ts.is_dir():
        for p in ts.glob('*.nii*'):
            lab = _label_of(p.name)
            if lab in known:
                out[lab] = p.read_bytes()
    return out


def find_scan(folder: Path, names: list[str], known: set[str]) -> str | None:
    scans = [n for n in names if _label_of(n) and _label_of(n) not in known and (folder / n).is_file()]
    return sorted(scans)[0] if scans else None


def dicom_zip(folder: Path, names: list[str]) -> str | None:
    for n in names:
        if n.lower().endswith('.zip'):
            with zipfile.ZipFile(folder / n) as z:
                if not any(_label_of(i.filename) for i in z.infolist()):
                    return n
    return None


# ------------------------------------------------------------------ waiting for the imaging tools (owner 2026-12-20 03:50Z:
# "combine both so when we find the placeholder, we can add it"). A raw scan is accepted and kept on its shelf; it is traced
# automatically once TotalSegmentator is installed on the server (anat_routes.process_waiting). Nothing is invented meanwhile.
WAITING_TEXT = ('Saved. This scan is waiting for the imaging tools: TotalSegmentator is not installed on this server yet, '
                'so the organs have not been traced. It will be traced automatically once the tools are connected. Until '
                'then the reference body is shown.')


class WaitingForTools(AdapterInputError):
    """The scan is kept, but cannot be traced until TotalSegmentator is installed."""


def imaging_tools() -> dict:
    """Which imaging tools this server has. Only TotalSegmentator (task "total", Apache-2.0) is used."""
    exe = shutil.which('TotalSegmentator')
    return {'connected': bool(exe),
            'tools': [{'id': 'totalsegmentator', 'name': 'TotalSegmentator', 'task': 'total', 'licence': 'Apache-2.0',
                       'installed': bool(exe), 'install': 'pip install -r requirements-ct.txt (TotalSegmentator 2.18.0)'}],
            'text': ('TotalSegmentator is installed: scans without outlines are traced here.' if exe else
                     'Waiting for the imaging tools: TotalSegmentator is not installed on this server. Raw scans are '
                     'saved and wait; scans uploaded with TotalSegmentator output work now.')}


def needs_tracing(folder: Path, names: list[str], known: set[str]) -> bool:
    """A shelf that holds a scan (NIfTI or DICOM .zip) but no outlines and no athlete body yet."""
    if (folder / SHAPES_FILE).is_file() or (folder / TS_OUT).is_dir():
        return False
    for n in names:                                    # outlines uploaded? (names only, no mask is read)
        if _label_of(n) in known:
            return False
        if n.lower().endswith('.zip') and (folder / n).is_file():
            with zipfile.ZipFile(folder / n) as z:
                if any(_label_of(i.filename) in known for i in z.infolist()):
                    return False
    return bool(find_scan(folder, names, known) or dicom_zip(folder, names))


def run_totalsegmentator(src: Path, out: Path, fast: bool) -> None:
    exe = shutil.which('TotalSegmentator')
    if not exe:
        raise AdapterInputError('TotalSegmentator is not installed on this server (pip install -r requirements-ct.txt). '
                                'Upload its output folder as a .zip instead.')
    tmp = out.with_name(out.name + '.part')
    shutil.rmtree(tmp, ignore_errors=True)
    cmd = [exe, '-i', str(src), '-o', str(tmp), '--task', 'total'] + (['--fast'] if fast else [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=4 * 3600)
    if r.returncode != 0:
        raise AdapterInputError('TotalSegmentator failed: ' + (r.stderr or r.stdout or '').strip()[-300:])
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)


def measure(masks: dict[str, bytes], scan: dict | None, label_rows: dict, contrast: str) -> dict:
    """Volumes, border check, HU and display shapes for every structure. Pure numbers, no reference applied here."""
    structures, shapes, problems = [], {}, []
    zooms = affine = shape = None
    for lab in sorted(masks):
        img = read_nifti(masks[lab], f'Mask {lab}')
        if scan is not None and img['shape'] != scan['shape']:
            raise AdapterInputError(f'Mask {lab} has a different size from the scan: it was not made from this scan.')
        if zooms is None:
            zooms, affine, shape = img['zooms'], img['affine'], img['shape']
        m = img['data'] > 0
        n = int(m.sum())
        if not n:
            continue
        border = touches_border(m)
        row = label_rows.get(lab, {})
        rec = {'ts_label': lab, 'n_voxels': n, 'volume_ml': round(volume_ml(n, img['zooms']), 3), 'touches_border': border,
               'body_region': row.get('body_region') or None, 'match': row.get('match') or 'none',
               'snomed': row.get('snomed_meaning') or ''}
        if scan is not None and lab in HU_STRUCTURES and not border:
            vals = scan['data'][m].astype(np.float64) * scan['slope'] + scan['inter']
            rec['hu_mean'] = round(float(vals.mean()), 2)
        structures.append(rec)
        shp = surface(m, img['affine'])
        if shp:
            shapes[lab] = {**shp, 'body_region': rec['body_region'], 'touches_border': border}
    if not structures:
        raise AdapterInputError('The segmentation has no structures: every mask is empty or no file is named after a '
                                'TotalSegmentator structure (for example liver.nii.gz).')
    return {'structures': structures, 'shapes': shapes, 'zooms': zooms, 'shape': shape, 'problems': problems,
            'contrast': contrast}


def _metric_id(kind: str, lab: str) -> str:
    return f'ct.{kind}.{lab}'


def session_values(meas: dict) -> tuple[dict, list[dict]]:
    vals, defs = {}, []
    for s in meas['structures']:
        if s['touches_border']:
            continue
        mid = _metric_id('vol', s['ts_label'])
        vals[mid] = s['volume_ml']
        defs.append({'metric_id': mid, 'label': f'Volume: {s["snomed"] or s["ts_label"].replace("_", " ")}', 'unit': 'mL'})
    hu = {s['ts_label']: s.get('hu_mean') for s in meas['structures'] if s.get('hu_mean') is not None}
    for lab, v in hu.items():
        mid = _metric_id('hu', lab)
        vals[mid] = v
        defs.append({'metric_id': mid, 'label': f'Attenuation: {lab} (mean HU)', 'unit': 'HU'})
    if 'liver' in hu and 'spleen' in hu:
        vals['ct.hu.liver_minus_spleen'] = round(hu['liver'] - hu['spleen'], 2)
        defs.append({'metric_id': 'ct.hu.liver_minus_spleen', 'label': 'Liver minus spleen attenuation', 'unit': 'HU',
                     'descriptive': True})
    return vals, defs


def published_reference(metric_id: str, value, contrast: str) -> dict:
    if metric_id != 'ct.hu.liver' or value is None:
        return {}
    src = 'Boyce et al., AJR 2010;194:623-628 (unenhanced CT; about 50 % sensitive, Lawrence et al., AJR 2012)'
    if contrast != 'none':
        return {'published_reference': f'Liver ≤ {LIVER_STEATOSIS_HU:g} HU on UNENHANCED CT: moderate-to-severe fatty liver',
                'published_flag': 'not_applied_contrast', 'reference_source': src}
    return {'published_reference': f'Liver ≤ {LIVER_STEATOSIS_HU:g} HU on unenhanced CT: moderate-to-severe fatty liver',
            'published_flag': 'at_or_below_threshold' if value <= LIVER_STEATOSIS_HU else 'above_threshold',
            'reference_source': src}


def is_synthetic(names: list[str], folder: Path) -> bool:
    return any('synthetic' in n.lower() for n in names)


# ------------------------------------------------------------------ adapter
class CtScanAdapter(Adapter):
    pipeline_id, module_id, name = 'P07', 'ct_scan', 'CT body scan (research only)'
    engine_version = ENGINE_VERSION
    metrics: list[MetricConfig] = []
    suffixes = ('.nii', '.nii.gz', '.gz', '.zip')
    max_upload_mb = 200
    intake_note = ('The CT scan as NIfTI (.nii.gz) plus TotalSegmentator\'s output folder as a .zip; or only the scan (NIfTI '
                   'or a DICOM .zip): it is traced here when TotalSegmentator is installed, otherwise it is saved and waits '
                   'for the imaging tools.')
    settings = [
        {'id': 'protocol', 'label': 'Scan region', 'type': 'select', 'default': 'abdomen_pelvis',
         'options': [{'value': v, 'label': lab} for v, lab in (('abdomen_pelvis', 'Abdomen and pelvis'),
                     ('chest', 'Chest'), ('chest_abdomen_pelvis', 'Chest, abdomen and pelvis'), ('whole_body', 'Whole body'),
                     ('other', 'Other'))],
         'help': 'Only scans of the same region are compared with each other.'},
        {'id': 'contrast', 'label': 'Contrast', 'type': 'select', 'default': 'unknown',
         'options': [{'value': 'none', 'label': 'No contrast (unenhanced)'}, {'value': 'iv', 'label': 'IV contrast'},
                     {'value': 'unknown', 'label': 'Not known'}],
         'help': 'Contrast changes HU values and some organ volumes. The fatty-liver reference applies only without contrast.'},
        {'id': 'segmentation', 'label': 'Segmentation', 'type': 'select', 'default': 'auto',
         'options': [{'value': 'auto', 'label': 'Uploaded outlines if there are any; otherwise trace here, or wait for the '
                                                'imaging tools'},
                     {'value': 'uploaded', 'label': 'Use the uploaded TotalSegmentator output'},
                     {'value': 'run_here', 'label': 'Run TotalSegmentator here (optional install; slow on CPU)'}],
         'help': 'TotalSegmentator "total" task, Apache-2.0. On a CPU the fast 3 mm mode is used.'},
    ]
    default_params = {'protocol': 'abdomen_pelvis', 'contrast': 'unknown', 'segmentation': 'auto'}
    fixtures = [{'id': 'ct_synthetic_phantom', 'label': 'SYNTHETIC CT phantom (boxes, not anatomy)',
                 'note': 'A made-up 3-D image with box-shaped "organs" to check reading, volumes and shapes.',
                 'files': ['ct_scan/synthetic_ct.nii.gz', 'ct_scan/synthetic_segmentations.zip']}]
    limitations = [RESEARCH_NOTE,
                   'TotalSegmentator was validated on clinical CT scans (Dice 0.943 on its own test set); how well it '
                   'outlines this athlete\'s organs is not known until a radiologist checks the outlines.',
                   'Organ and muscle volumes are not yet compared with population centiles (the published charts are not '
                   'loaded); they are compared only with the athlete\'s own earlier scans of the same region.',
                   'CT uses ionising radiation: never order a scan for the Atlas. Use scans made for a medical reason.',
                   'Structures cut off by the edge of the scan are listed but have no volume.']
    method_html = '<p class="note">' + esc(__doc__.split('Methods (')[1].split('\n', 1)[1].strip()).replace('\n', '<br>') + '</p>'

    def describe_inputs(self, names):
        if any(_label_of(n) or n.lower().endswith('.zip') for n in names):
            return {'ready': True, 'missing': []}
        return {'ready': False, 'missing': [self.intake_note]}

    def inspect(self, folder, names):
        """Quick check at upload: headers only, no segmentation run."""
        from . import anat
        known = set(anat.label_map()['rows'])
        scan = find_scan(folder, names, known)
        if scan:
            read_nifti((folder / scan).read_bytes(), 'Scan')
        masks = find_masks(folder, names, known)
        if not scan and not masks and not dicom_zip(folder, names):
            raise AdapterInputError('No CT scan and no TotalSegmentator output found in these files.')
        return {'scan': scan, 'structures': len(masks)}

    def analyze(self, folder, names, params):
        from . import anat
        rows = anat.label_map()['rows']
        known = set(rows)
        scan_name = find_scan(folder, names, known)
        masks = find_masks(folder, names, known)
        ran = False
        if not masks:
            mode = params.get('segmentation', 'auto')
            if mode == 'uploaded':
                raise AdapterInputError('No TotalSegmentator output on this shelf. Upload its output folder as a .zip, or '
                                        'choose "Run TotalSegmentator here".')
            if mode == 'auto' and (scan_name or dicom_zip(folder, names)) and not imaging_tools()['connected']:
                raise WaitingForTools(WAITING_TEXT)
            src = folder / scan_name if scan_name else None
            dz = dicom_zip(folder, names)
            if src is None and dz:
                src = folder / '_dicom'
                shutil.rmtree(src, ignore_errors=True)
                with zipfile.ZipFile(folder / dz) as z:
                    z.extractall(src)
            if src is None:
                raise AdapterInputError('No CT scan to segment.')
            run_totalsegmentator(src, folder / TS_OUT, fast=True)
            masks, ran = find_masks(folder, [], known), True
        scan = read_nifti((folder / scan_name).read_bytes(), 'Scan') if scan_name else None
        meas = measure(masks, scan, rows, str(params.get('contrast', 'unknown')))
        values, defs = session_values(meas)
        synthetic = is_synthetic(names, folder)
        (folder / SHAPES_FILE).write_bytes(gzip.compress(json.dumps({
            'engine_version': ENGINE_VERSION, 'synthetic': synthetic, 'protocol': params.get('protocol'),
            'contrast': params.get('contrast'), 'structures': meas['structures'], 'shapes': meas['shapes']},
            separators=(',', ':')).encode(), mtime=0))
        notes = []
        cut = [s['ts_label'] for s in meas['structures'] if s['touches_border']]
        if cut:
            notes.append(f'{len(cut)} structure(s) touch the edge of the scan and have no volume: {", ".join(cut)}.')
        if scan is None:
            notes.append('Only the segmentation was uploaded, so attenuation (HU) is not measured.')
        quality = 'limited' if (cut or scan is None) else 'valid'
        return {'engine_version': ENGINE_VERSION, 'params': params,
                'sessions': [{'session_id': scan_name or 'ct', 'date': None, 'quality': quality, 'values': values,
                              'detail': {'contrast': params.get('contrast')}}],
                'source': {'scan': scan_name, 'n_structures': len(meas['structures']), 'zooms_mm': meas['zooms'],
                           'shape': meas['shape'], 'segmented_here': ran, 'synthetic': synthetic},
                'detail': {'metric_defs': defs, 'structures': meas['structures']},
                'notes': notes}

    def metrics_for(self, analyses):
        seen = {}
        for a in analyses:
            for m in a['detail']['metric_defs']:
                seen.setdefault(m['metric_id'], m)
        return [MetricConfig(m['metric_id'], m['label'], m['unit'], descriptive=bool(m.get('descriptive')),
                             pct_meaningful=m['unit'] != 'HU') for m in seen.values()]

    def row_extra(self, session, cfg):
        return published_reference(cfg.metric_id, session['values'].get(cfg.metric_id), session['detail'].get('contrast'))

    def trend_metrics(self, metrics):
        ids = [m.metric_id for m in metrics]
        return [i for i in ('ct.vol.liver', 'ct.vol.spleen', 'ct.hu.liver') if i in ids][:3]

    def qc_rows(self, a):
        s = a['source']
        z = s.get('zooms_mm') or ()
        return [('Research only', 'Yes: not a diagnosis; needs a radiologist\'s review'),
                ('Scan file', s.get('scan') or 'not uploaded (segmentation only)'),
                ('Synthetic fixture', 'yes' if s.get('synthetic') else 'no'),
                ('Voxel size', ' x '.join(f'{num(v, 3)}' for v in z) + ' mm' if z else '–'),
                ('Grid', ' x '.join(map(str, s.get('shape') or ()))),
                ('Structures found', s.get('n_structures')),
                ('Segmented by the Atlas', 'yes (TotalSegmentator --fast)' if s.get('segmented_here') else 'no (uploaded)')]

    def values_html(self, a):
        rows = []
        for s in a['detail']['structures']:
            rows.append([esc(s['snomed'] or s['ts_label']), esc(s['ts_label']),
                         'cut off by the scan edge' if s['touches_border'] else f'{num(s["volume_ml"])} mL',
                         num(s['hu_mean']) + ' HU' if s.get('hu_mean') is not None else '–',
                         esc(s['body_region'] or 'not on the body')])
        return (f'<div class="card" style="border-color:#a65365;background:#2a1820"><strong>{esc(RESEARCH_NOTE)}</strong></div>'
                + render.table(['Structure (SNOMED CT)', 'TotalSegmentator name', 'Volume', 'Mean attenuation', '3D body part'], rows)
                + '<div class="card"><strong>Radiologist review:</strong> recorded in the Atlas (3D Analysis Buddy, the '
                  'athlete\'s scan panel). Until a radiologist has signed it, nothing in this report has been checked.</div>')


ADAPTER = CtScanAdapter()
