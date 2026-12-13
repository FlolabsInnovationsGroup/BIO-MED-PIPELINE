"""Imaging tab (owner 2026-12-13): a brain and body display built from what is in the pipelines, plus brain and body scans.

Two parts, both deterministic:
- The brain and body maps place every measured value of the athlete's latest pipeline reports on a brain (EEG
  electrodes from P02 channel metrics, plus sleep EEG, sleep, mood and stress) or a body region (heart and lungs,
  blood, trunk, hips, thighs, knees, lower legs, feet, whole body). Colours come only from each value's own flag
  against the athlete's personal baseline. Nothing is recalculated or invented: a region with no data stays empty.
- Scans (MRI, CT, ultrasound, DEXA, X-ray) are stored for viewing only. DICOM headers are dropped on upload (only
  modality, body part, spacing and date are kept). There is no automatic reading, measurement or segmentation, and
  scans never go to an AI service. The Atlas does not diagnose.
"""
from __future__ import annotations

import io
import json
import math
import re
import zipfile
from pathlib import Path

import numpy as np

SCHEMA = 'atlas.imaging/1'
NOT_DIAGNOSTIC = ('For record keeping and discussion with the athlete and their clinician. Not for diagnosis: '
                  'scans are not read, measured or segmented by the Atlas, and are never sent to an AI service.')

# ------------------------------------------------------------------ brain and body regions

REGIONS = {
    'brain': 'Brain and mind',
    'heart_lungs': 'Heart and lungs',
    'blood': 'Blood',
    'upper_body': 'Shoulders and arms',
    'trunk': 'Trunk',
    'hips': 'Hips',
    'thigh_left': 'Left thigh',
    'thigh_right': 'Right thigh',
    'knees': 'Knees',
    'leg_left': 'Left lower leg',
    'leg_right': 'Right lower leg',
    'feet': 'Feet and ground contact',
    'whole_body': 'Whole body',
}
NON_BODY = {'conditions': 'Conditions and travel (P08)', 'other': 'Not placed on the body'}

# (regex on metric_id, regions, group label). First match wins. Left/right only where the metric itself is sided.
RULES: list[tuple[str, tuple[str, ...], str]] = [
    (r'^eeg\.shared\.(channel|quality)\.', ('brain',), 'EEG by electrode'),
    (r'^eeg\.(delta_|sigma_|theta_rem|beta_nrem|rel_delta_nrem|swa_|spindle|sw_)', ('brain',), 'Sleep EEG'),
    (r'^eeg\.', ('brain',), 'EEG'),
    (r'^(psg|sleep)\.', ('brain',), 'Sleep'),
    (r'^(brums|dass|who5)\.|^atlas\.(motivation|mindset|workload|demand)$|^wellness\.(stress|mood)$', ('brain',), 'Mood and stress'),
    (r'^scr\.reaction_ms$', ('brain',), 'Reaction time'),
    (r'^env\.|^travel\.', ('conditions',), 'Conditions and travel'),
    (r'^(hr|heart|hrv|vo2)\.|^lactate\.|^endurance\.(m_per_beat|o2_cost)', ('heart_lungs',), 'Heart, lungs and lactate'),
    (r'^(blood|inj|bio|biomarker|biomarkers)\.', ('blood',), 'Blood markers'),
    (r'trunk', ('trunk',), 'Trunk angle'),
    (r'^scr\.nordic_left', ('thigh_left',), 'Hamstring strength'),
    (r'^scr\.nordic_right', ('thigh_right',), 'Hamstring strength'),
    (r'^scr\.nordic_asym', ('thigh_left', 'thigh_right'), 'Hamstring strength'),
    (r'hip|^scr\.add_abd', ('hips',), 'Hips'),
    (r'knee', ('knees',), 'Knees'),
    (r'^scr\.(hop|ybal_ant)_left', ('leg_left',), 'Hop and balance'),
    (r'^scr\.(hop|ybal_ant)_right', ('leg_right',), 'Hop and balance'),
    (r'^scr\.(hop_lsi|ybal_ant_diff)', ('leg_left', 'leg_right'), 'Hop and balance'),
    (r'foot_angle|contact_time|flight_time|duty_factor|step_time_si|contact_si', ('feet',), 'Ground contact'),
    (r'^soreness\.lower_body', ('thigh_left', 'thigh_right', 'leg_left', 'leg_right'), 'Soreness'),
    (r'^soreness\.upper_body', ('upper_body', 'trunk'), 'Soreness'),
    (r'^(soreness|wellness|recovery)\.', ('whole_body',), 'Recovery and wellness'),
    (r'^(body|diet)\.', ('whole_body',), 'Body composition and nutrition'),
    (r'^strength\.', ('whole_body',), 'Strength'),
    (r'^(sprint|endurance|comp|gait|swim|vid)\.', ('whole_body',), 'Movement and performance'),
]
_RULES = [(re.compile(p), r, g) for p, r, g in RULES]
OUTSIDE = ('above_personal_range', 'below_personal_range')


def place(metric_id: str) -> tuple[tuple[str, ...], str]:
    m = str(metric_id or '')
    for rx, regions, group in _RULES:
        if rx.search(m):
            return regions, group
    return ('other',), 'Other'


def status_of(flag: str | None) -> str:
    f = str(flag or '')
    if f in OUTSIDE:
        return 'outside'
    if f.startswith('within'):
        return 'within'
    return 'descriptive'


STATUS_RANK = {'outside': 3, 'within': 2, 'descriptive': 1, 'none': 0}

# ------------------------------------------------------------------ EEG electrodes (P02 channel metrics)

EEG_CHANNEL = re.compile(r'^eeg\.shared\.channel\.([^.]+)\.(.+)$')
_POSITIONS: dict[str, tuple[float, float]] | None = None


def electrode_positions() -> dict[str, tuple[float, float]]:
    """Standard 10-05 positions (MNE), flattened with an azimuthal equidistant projection: Cz at the centre, the
    Fpz-T7-Oz-T8 ring on the unit circle, nose up, left hemisphere on the left (top view)."""
    global _POSITIONS
    if _POSITIONS is None:
        out = {}
        try:
            import mne
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                names = mne.channels.get_builtin_montages()
                pos = mne.channels.make_standard_montage('colin27_1005' if 'colin27_1005' in names else 'standard_1005').get_positions()['ch_pos']
            up = {k.upper(): np.asarray(v, float) for k, v in pos.items()}
            ring = [up[k] for k in ('FPZ', 'OZ', 'T7', 'T8')]
            # centre between the ring electrodes, so the Fpz-T7-Oz-T8 ring is the equator and Cz the top
            origin = np.array([(up['T7'][0] + up['T8'][0]) / 2, (up['FPZ'][1] + up['OZ'][1]) / 2, float(np.mean([r[2] for r in ring]))])
            for name, p in pos.items():
                x, y, z = (float(v) for v in np.asarray(p, float) - origin)
                r = math.sqrt(x * x + y * y + z * z) or 1.0
                theta = math.acos(max(-1.0, min(1.0, z / r)))        # 0 at the vertex
                phi = math.atan2(y, x)
                rho = theta / (math.pi / 2)
                out[name.upper()] = (round(rho * math.cos(phi), 4), round(rho * math.sin(phi), 4))
        except Exception:   # MNE missing or broken: electrodes are listed without a position, never guessed
            out = {}
        _POSITIONS = out
    return _POSITIONS


def channel_key(raw: str) -> str:
    name = re.sub(r'^(EEG|EOG|EMG)[\s_:-]*', '', str(raw or ''), flags=re.I).strip()
    name = re.split(r'[-–/ ]', name)[0] if name else name      # bipolar "Fz-Cz": the first electrode
    return name.upper()


def _row_out(row: dict, report: dict, regions: tuple[str, ...], group: str) -> dict:
    keep = ('metric_id', 'label', 'value', 'unit', 'baseline', 'baseline_low', 'baseline_high', 'baseline_sd', 'z', 'flag',
            'date', 'synthetic', 'evidence_id')
    out = {k: row.get(k) for k in keep if k in row}
    out.update(status=status_of(row.get('flag')), group=group, regions=list(regions), report_id=report.get('report_id'),
               report_title=report.get('title'), pipeline_id=report.get('pipeline_id') or row.get('pipeline_id'),
               module_id=report.get('module_id') or row.get('module_id'))
    for k in ('value', 'baseline', 'baseline_low', 'baseline_high', 'baseline_sd', 'z'):
        v = out.get(k)
        if isinstance(v, float) and not math.isfinite(v):
            out[k] = None
    return out


def build_map(athlete: dict, team: dict, reports: list[dict]) -> dict:
    """reports: the athlete's latest report per sub-pipeline, each with 'evidence' rows (as stored by the pipelines)."""
    regions = {rid: {'id': rid, 'name': name, 'rows': [], 'status': 'none'} for rid, name in {**REGIONS, **NON_BODY}.items()}
    electrodes: dict[str, dict] = {}
    seen = set()
    used = []
    for rep in reports:
        rows = rep.get('evidence') or []
        if rows:
            used.append({k: rep.get(k) for k in ('report_id', 'pipeline_id', 'module_id', 'title', 'created_at', 'role')})
        for row in rows:
            key = (row.get('metric_id'), row.get('date'), row.get('value'))
            if key in seen:
                continue
            seen.add(key)
            mid = str(row.get('metric_id') or '')
            if mid.startswith('eeg.shared.quality.'):
                continue                       # recording quality per channel: not a brain measure
            regs, group = place(mid)
            out = _row_out(row, rep, regs, group)
            m = EEG_CHANNEL.match(mid)
            if m:
                ch, stat = channel_key(m.group(1)), m.group(2)
                e = electrodes.setdefault(ch, {'name': ch, 'raw': m.group(1), 'pos': electrode_positions().get(ch), 'metrics': {}})
                e['metrics'][stat] = out
                continue                       # shown on the head map, not repeated in the brain list
            for r in regs:
                regions[r]['rows'].append(out)
    for reg in regions.values():
        reg['status'] = max((r['status'] for r in reg['rows']), key=STATUS_RANK.get, default='none')
        reg['counts'] = {s: sum(1 for r in reg['rows'] if r['status'] == s) for s in ('outside', 'within', 'descriptive')}
        reg['rows'].sort(key=lambda r: (-STATUS_RANK[r['status']], -(abs(r['z']) if isinstance(r.get('z'), (int, float)) else 0)))
    eeg_metrics = sorted({s for e in electrodes.values() for s in e['metrics']})
    for e in electrodes.values():
        zs = [abs(x['z']) for x in e['metrics'].values() if isinstance(x.get('z'), (int, float))]
        e['max_abs_z'] = max(zs) if zs else None
        e['status'] = max((x['status'] for x in e['metrics'].values()), key=STATUS_RANK.get, default='none')
    synthetic = any(r.get('synthetic') for reg in regions.values() for r in reg['rows']) or \
        any(x.get('synthetic') for e in electrodes.values() for x in e['metrics'].values())
    return {
        'schema_version': SCHEMA, 'athlete': {'id': athlete['id'], 'name': athlete['name']},
        'team': {'id': team['id'], 'name': team['name']}, 'reports': used, 'synthetic': synthetic,
        'regions': list(regions.values()),
        'brain': {'electrodes': sorted(electrodes.values(), key=lambda e: e['name']), 'metrics': eeg_metrics},
        'legend': {'outside': 'Outside the athlete\'s personal range (flag from the pipeline report)',
                   'within': 'Within the personal range', 'descriptive': 'Measured, no personal baseline yet',
                   'none': 'No data from the pipelines'},
        'note': ('Each value is placed by what it measures. Colours are the pipeline\'s own flag against the athlete\'s '
                 'baseline; nothing is recalculated. EEG electrodes come from P02 channel metrics.'),
    }

# ------------------------------------------------------------------ scans

SCAN_REGIONS = {
    'brain': 'Brain', 'head_neck': 'Head and neck', 'spine': 'Spine', 'chest': 'Chest and heart',
    'abdomen': 'Abdomen', 'pelvis_hips': 'Pelvis and hips', 'shoulder_left': 'Left shoulder', 'shoulder_right': 'Right shoulder',
    'arm_left': 'Left arm', 'arm_right': 'Right arm', 'thigh_left': 'Left thigh', 'thigh_right': 'Right thigh',
    'knee_left': 'Left knee', 'knee_right': 'Right knee', 'leg_left': 'Left lower leg', 'leg_right': 'Right lower leg',
    'ankle_foot_left': 'Left ankle and foot', 'ankle_foot_right': 'Right ankle and foot', 'whole_body': 'Whole body',
}
# Where a scan's marker sits on the body map
SCAN_TO_MAP = {'brain': 'brain', 'head_neck': 'brain', 'spine': 'trunk', 'chest': 'heart_lungs', 'abdomen': 'trunk',
               'pelvis_hips': 'hips', 'shoulder_left': 'upper_body', 'shoulder_right': 'upper_body', 'arm_left': 'upper_body',
               'arm_right': 'upper_body', 'thigh_left': 'thigh_left', 'thigh_right': 'thigh_right', 'knee_left': 'knees',
               'knee_right': 'knees', 'leg_left': 'leg_left', 'leg_right': 'leg_right', 'ankle_foot_left': 'feet',
               'ankle_foot_right': 'feet', 'whole_body': 'whole_body'}
MODALITIES = {'MRI': 'MRI', 'CT': 'CT', 'US': 'Ultrasound', 'DXA': 'DEXA / DXA', 'XR': 'X-ray', 'PET': 'PET', 'OT': 'Other'}
DICOM_MODALITY = {'MR': 'MRI', 'CT': 'CT', 'US': 'US', 'DX': 'XR', 'CR': 'XR', 'RF': 'XR', 'PT': 'PET', 'NM': 'OT', 'OT': 'OT'}
SCAN_PIPELINES = ('P02', 'P03', 'P04', 'P05', 'P07', 'P09', 'P11')
MAX_VOXELS = 160_000_000
IMAGE_SUFFIXES = ('.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp')


class ScanError(ValueError):
    pass


def _finish(vol: np.ndarray, spacing, *, fmt: str, oriented: bool, modality: str | None = None, body_part: str | None = None,
            date: str | None = None, warnings: list[str] | None = None, frames: bool = False) -> dict:
    if vol.size > MAX_VOXELS:
        raise ScanError(f'The scan is too large to view here ({vol.size:,} voxels; limit {MAX_VOXELS:,}).')
    rgb = vol.ndim == 4
    if not rgb:
        vol = vol.astype(np.int16) if np.issubdtype(vol.dtype, np.integer) and vol.min() >= -32768 and vol.max() <= 32767 \
            else vol.astype(np.float32)
        finite = vol[np.isfinite(vol)] if vol.dtype.kind == 'f' else vol.ravel()
        sample = finite[:: max(1, finite.size // 2_000_000)]
        lo, hi = (float(np.percentile(sample, 1)), float(np.percentile(sample, 99))) if sample.size else (0.0, 1.0)
        if hi <= lo:
            hi = lo + 1.0
        rng = [float(np.min(sample)), float(np.max(sample))] if sample.size else [0.0, 1.0]
    else:
        vol = vol.astype(np.uint8)
        lo, hi, rng = 0.0, 255.0, [0.0, 255.0]
    sp = [float(s) if s and math.isfinite(float(s)) and float(s) > 0 else 1.0 for s in (spacing or (1, 1, 1))][:3]
    while len(sp) < 3:
        sp.append(1.0)
    return {'volume': vol, 'meta': {
        'format': fmt, 'shape': list(vol.shape[:3]), 'rgb': rgb, 'spacing_mm': sp, 'spacing_known': spacing is not None,
        'oriented': oriented, 'frames': frames, 'auto_window': [round((lo + hi) / 2, 3), round(hi - lo, 3)], 'range': rng,
        'dicom_modality': modality, 'body_part': body_part, 'acquired': date, 'warnings': warnings or []}}


def load_nifti(data: bytes, name: str) -> dict:
    import nibabel as nib
    import gzip
    raw = gzip.decompress(data) if name.lower().endswith('.gz') else data
    try:
        img = nib.Nifti1Image.from_bytes(raw)
    except Exception:
        try:
            img = nib.Nifti2Image.from_bytes(raw)
        except Exception as exc:
            raise ScanError(f'{name} is not a readable NIfTI file.') from exc
    img = nib.as_closest_canonical(img)                     # RAS+: x to the right, y to the front, z up
    arr = np.asanyarray(img.dataobj)
    if arr.ndim == 4:
        arr = arr[..., 0]                                   # first volume of a time series
    if arr.ndim == 2:
        arr = arr[..., None]
    if arr.ndim != 3:
        raise ScanError(f'{name}: expected a 3D image, got {arr.ndim} dimensions.')
    zooms = [float(z) for z in img.header.get_zooms()[:3]]
    vol = np.transpose(arr, (2, 1, 0))                      # (z, y, x)
    if np.issubdtype(vol.dtype, np.floating):
        vol = np.nan_to_num(vol.astype(np.float32))
    return _finish(vol, [zooms[2], zooms[1], zooms[0]], fmt='nifti', oriented=True)


def _dicom_date(ds) -> str | None:
    for tag in ('AcquisitionDate', 'SeriesDate', 'StudyDate'):
        v = str(getattr(ds, tag, '') or '')
        if re.fullmatch(r'\d{8}', v):
            return f'{v[:4]}-{v[4:6]}-{v[6:]}'
    return None


def load_dicom(files: list[tuple[str, bytes]]) -> dict:
    """One series (the largest if several) of uncompressed DICOM. Headers are read only for geometry and modality;
    nothing else from them is kept."""
    import pydicom
    from pydicom.errors import InvalidDicomError
    series: dict[str, list] = {}
    for name, data in files:
        try:
            ds = pydicom.dcmread(io.BytesIO(data), force=False)
        except (InvalidDicomError, Exception):
            continue
        if 'PixelData' not in ds:
            continue
        series.setdefault(str(getattr(ds, 'SeriesInstanceUID', '') or 'one'), []).append(ds)
    if not series:
        raise ScanError('No DICOM image was found in the upload (DICOMDIR or report-only files have no image).')
    sel = max(series.values(), key=len)
    warnings = []
    if len(series) > 1:
        warnings.append(f'{len(series)} series were uploaded; the largest ({len(sel)} file(s)) is shown. Upload others separately.')
    first = sel[0]

    def pos(ds):
        ipp, iop = getattr(ds, 'ImagePositionPatient', None), getattr(ds, 'ImageOrientationPatient', None)
        if ipp is not None and iop is not None and len(iop) == 6:
            n = np.cross(np.array(iop[:3], float), np.array(iop[3:], float))
            return float(np.dot(n, np.array(ipp, float)))
        return float(getattr(ds, 'InstanceNumber', 0) or 0)
    sel.sort(key=pos)
    slices = []
    for ds in sel:
        try:
            px = ds.pixel_array
        except Exception as exc:
            ts = str(getattr(getattr(ds, 'file_meta', None), 'TransferSyntaxUID', '') or '')
            raise ScanError(f'This DICOM is compressed ({ts or "unknown transfer syntax"}) and cannot be decoded here yet. '
                            'Export it uncompressed from the viewer or PACS, or as NIfTI.') from exc
        photometric = str(getattr(ds, 'PhotometricInterpretation', '') or '')
        if photometric.startswith('YBR'):
            from pydicom.pixels import convert_color_space
            px = convert_color_space(px, photometric, 'RGB')
        slope, inter = float(getattr(ds, 'RescaleSlope', 1) or 1), float(getattr(ds, 'RescaleIntercept', 0) or 0)
        frames = int(getattr(ds, 'NumberOfFrames', 1) or 1)
        rgb = int(getattr(ds, 'SamplesPerPixel', 1) or 1) == 3
        if frames > 1:                                       # multi-frame (ultrasound cine, some MR/CT): frames as slices
            slices.extend(list(px))
        else:
            slices.append(px)
        if not rgb and (slope != 1 or inter != 0):
            slices[-len(px) if frames > 1 else -1:] = [s.astype(np.float32) * slope + inter for s in slices[-len(px) if frames > 1 else -1:]]
        if photometric == 'MONOCHROME1':
            slices[-1] = slices[-1].max() - slices[-1]
    shapes = {s.shape for s in slices}
    if len(shapes) != 1:
        raise ScanError('The DICOM files have different image sizes; upload one series at a time.')
    vol = np.stack(slices)
    ps = getattr(first, 'PixelSpacing', None) or getattr(first, 'ImagerPixelSpacing', None)
    thick = getattr(first, 'SpacingBetweenSlices', None) or getattr(first, 'SliceThickness', None)
    if len(sel) > 1:
        gaps = np.diff([pos(d) for d in sel])
        if gaps.size and np.all(gaps > 0):
            thick = float(np.median(gaps))
    spacing = [float(thick or 1), float(ps[0]), float(ps[1])] if ps is not None else None
    regions = getattr(first, 'SequenceOfUltrasoundRegions', None)
    if spacing is None and regions:
        r0 = regions[0]
        # PhysicalUnits 3 = cm (DICOM PS3.3 C.8.5.5.1.15)
        if int(getattr(r0, 'PhysicalUnitsXDirection', 0) or 0) == 3 and int(getattr(r0, 'PhysicalUnitsYDirection', 0) or 0) == 3:
            dx, dy = float(getattr(r0, 'PhysicalDeltaX', 0) or 0), float(getattr(r0, 'PhysicalDeltaY', 0) or 0)
            if dx > 0 and dy > 0:
                spacing = [1.0, abs(dy) * 10.0, abs(dx) * 10.0]
    burned = str(getattr(first, 'BurnedInAnnotation', '') or '').upper()
    modality = DICOM_MODALITY.get(str(getattr(first, 'Modality', '') or '').upper(), 'OT')
    if burned == 'YES' or modality in ('US', 'XR', 'OT'):
        warnings.append('Text burned into the pixels (names, dates, IDs) cannot be removed automatically. '
                        'Check the image before you share it.')
    multiframe = any(int(getattr(d, 'NumberOfFrames', 1) or 1) > 1 for d in sel)
    return _finish(vol, spacing, fmt='dicom', oriented=False, modality=modality,
                   body_part=str(getattr(first, 'BodyPartExamined', '') or '') or None, date=_dicom_date(first),
                   warnings=warnings, frames=multiframe)


def load_picture(data: bytes, name: str) -> dict:
    from PIL import Image, UnidentifiedImageError
    try:
        im = Image.open(io.BytesIO(data))
        n = getattr(im, 'n_frames', 1)
        frames = []
        for i in range(min(n, 2000)):
            im.seek(i)
            fr = im.convert('RGB')
            a = np.asarray(fr)
            frames.append(a)
    except (UnidentifiedImageError, OSError) as exc:
        raise ScanError(f'{name} is not a readable picture.') from exc
    vol = np.stack(frames)
    if np.all(vol[..., 0] == vol[..., 1]) and np.all(vol[..., 1] == vol[..., 2]):
        vol = vol[..., 0]                                   # grey picture: one channel, so windowing works
    return _finish(vol, None, fmt='picture', oriented=False, warnings=[
        'Pictures have no scale, so sizes cannot be read from them. Text burned into the picture is not removed.'])


def load_upload(files: list[tuple[str, bytes]]) -> dict:
    """files: (name, bytes). A .zip is opened (one level). Returns {'volume', 'meta'}; raises ScanError."""
    flat: list[tuple[str, bytes]] = []
    for name, data in files:
        if name.lower().endswith('.zip'):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    total = 0
                    for info in z.infolist():
                        if info.is_dir() or info.filename.startswith('__MACOSX') or Path(info.filename).name.startswith('.'):
                            continue
                        total += info.file_size
                        if total > 1_000_000_000:
                            raise ScanError('The zip unpacks to more than 1 GB.')
                        flat.append((info.filename, z.read(info)))
            except zipfile.BadZipFile as exc:
                raise ScanError(f'{name} is not a readable zip file.') from exc
        else:
            flat.append((name, data))
    if not flat:
        raise ScanError('No file was uploaded.')
    nii = [(n, d) for n, d in flat if n.lower().endswith(('.nii', '.nii.gz'))]
    if nii:
        if len(nii) > 1:
            raise ScanError('Upload one NIfTI file per scan.')
        return load_nifti(nii[0][1], nii[0][0])
    pics = [(n, d) for n, d in flat if n.lower().endswith(IMAGE_SUFFIXES)]
    rest = [(n, d) for n, d in flat if not n.lower().endswith(IMAGE_SUFFIXES)]
    if rest:
        return load_dicom(rest)
    if len(pics) == 1:
        return load_picture(pics[0][1], pics[0][0])
    loaded = [load_picture(d, n) for n, d in sorted(pics)]
    shapes = {x['volume'].shape[1:] for x in loaded}
    if len(shapes) != 1:
        raise ScanError('The pictures have different sizes; upload them as separate scans.')
    vol = np.concatenate([x['volume'] for x in loaded])
    return _finish(vol, None, fmt='picture', oriented=False, warnings=loaded[0]['meta']['warnings'])

# ------------------------------------------------------------------ slices

AXES = ('axial', 'coronal', 'sagittal')


def _plane(arr, axis: str, i: int):
    if axis == 'axial':
        return np.asarray(arr[i])
    if axis == 'coronal':
        return np.asarray(arr[:, i, :])
    return np.asarray(arr[:, :, i])


def _orient(img: np.ndarray, meta: dict, axis: str) -> np.ndarray:
    if meta.get('oriented'):
        # RAS volume shown in the radiological convention: the patient's right on the viewer's left, front up
        # (axial), head up (coronal and sagittal), front to the left (sagittal).
        return img[::-1, ::-1]
    if axis != 'axial':
        return img[::-1]                                     # first slice at the bottom
    return img


def label_colour(i: int) -> tuple[int, int, int]:
    """Stable, distinct colour per label id (golden-angle hue)."""
    import colorsys
    r, g, b = colorsys.hsv_to_rgb((i * 0.618033988749895) % 1.0, 0.75, 1.0)
    return int(r * 255), int(g * 255), int(b * 255)


def slice_png(vol: np.ndarray, meta: dict, axis: str = 'axial', index: int | None = None,
              center: float | None = None, width: float | None = None, max_side: int = 1024,
              labels: np.ndarray | None = None, label_slice: int | None = None, alpha: float = 0.4) -> tuple[bytes, dict]:
    """PNG of one plane. labels: an outline volume of the same shape (or one 2D plane for label_slice) drawn on top."""
    from PIL import Image
    if axis not in AXES:
        raise ScanError('Unknown view.')
    if axis != 'axial' and (vol.shape[0] < 2 or meta.get('rgb') or meta.get('frames')):
        raise ScanError('This scan has one plane only.')
    n = {'axial': vol.shape[0], 'coronal': vol.shape[1], 'sagittal': vol.shape[2]}[axis]
    i = n // 2 if index is None else max(0, min(n - 1, int(index)))
    sz, sy, sx = meta.get('spacing_mm') or [1.0, 1.0, 1.0]
    h_mm, w_mm = {'axial': (sy, sx), 'coronal': (sz, sx), 'sagittal': (sz, sy)}[axis]
    img = _orient(_plane(vol, axis, i), meta, axis)
    if meta.get('rgb'):
        out = img.astype(np.uint8)
        c, w = None, None
    else:
        c0, w0 = meta.get('auto_window') or [0.5, 1.0]
        c = float(center) if center is not None and math.isfinite(center) else c0
        w = float(width) if width is not None and math.isfinite(width) and width > 0 else w0
        lo = c - w / 2
        out = np.clip((img.astype(np.float32) - lo) / w * 255.0, 0, 255).astype(np.uint8)
    rgb = out if out.ndim == 3 else np.repeat(out[..., None], 3, axis=2)
    shown = []
    if labels is not None:
        if label_slice is not None:
            lab = labels[0] if (axis == 'axial' and i == label_slice) else None
        else:
            lab = _plane(labels, axis, i)
        if lab is not None:
            lab = _orient(np.asarray(lab), meta, axis)
            rgb = rgb.astype(np.float32)
            for v in np.unique(lab):
                if v == 0:
                    continue
                m = lab == v
                rgb[m] = rgb[m] * (1 - alpha) + np.array(label_colour(int(v)), np.float32) * alpha
                shown.append(int(v))
            rgb = rgb.astype(np.uint8)
    pic = Image.fromarray(np.ascontiguousarray(rgb))
    hh, ww = rgb.shape[0] * h_mm, rgb.shape[1] * w_mm       # physical aspect ratio from the voxel spacing
    scale = max_side / max(hh, ww) if max(hh, ww) > 0 else 1.0
    size = (max(1, round(ww * scale)), max(1, round(hh * scale)))
    if size != (rgb.shape[1], rgb.shape[0]):
        pic = pic.resize(size, Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    pic.save(buf, format='PNG')
    tags = None
    if meta.get('oriented'):
        tags = {'axial': {'left': 'R', 'right': 'L', 'top': 'A', 'bottom': 'P'},
                'coronal': {'left': 'R', 'right': 'L', 'top': 'S', 'bottom': 'I'},
                'sagittal': {'left': 'A', 'right': 'P', 'top': 'S', 'bottom': 'I'}}[axis]
    return buf.getvalue(), {'index': i, 'count': n, 'center': c, 'width': w, 'labels': tags, 'outlined': shown}

# ------------------------------------------------------------------ SYNTHETIC example scans (labelled)


def synthetic_scan(kind: str) -> dict:
    """Geometric phantoms, clearly SYNTHETIC, so the viewer can be tried without real health data."""
    if kind == 'brain_mri':
        z, y, x = np.mgrid[-1:1:64j, -1:1:96j, -1:1:80j]
        vol = np.zeros(z.shape, np.float32)
        vol[(x / .85) ** 2 + (y / .95) ** 2 + (z / .9) ** 2 <= 1] = 300          # scalp
        vol[(x / .78) ** 2 + (y / .88) ** 2 + (z / .83) ** 2 <= 1] = 80           # skull (dark)
        vol[(x / .72) ** 2 + (y / .82) ** 2 + (z / .77) ** 2 <= 1] = 700          # grey matter
        vol[(x / .58) ** 2 + (y / .68) ** 2 + (z / .62) ** 2 <= 1] = 950          # white matter
        for sx in (-.18, .18):                                                    # ventricles
            vol[((x - sx) / .08) ** 2 + ((y + .05) / .3) ** 2 + ((z - .1) / .15) ** 2 <= 1] = 150
        vol[(np.abs(x) < .015) & ((x / .72) ** 2 + (y / .82) ** 2 + (z / .77) ** 2 <= 1) & (z > 0)] = 150   # midline fissure
        vol += np.random.default_rng(7).normal(0, 15, vol.shape).astype(np.float32)
        out = _finish(vol, [2.4, 2.0, 2.0], fmt='synthetic', oriented=True)
    elif kind == 'thigh_ultrasound':
        y, x = np.mgrid[0:1:360j, -1:1:480j]
        img = np.full(y.shape, 25.0, np.float32)
        img[y < .08] = 140                                                        # skin
        img[(y >= .08) & (y < .2)] = 60                                           # subcutaneous fat
        img[(y >= .2) & (y < .22)] = 200                                          # fascia
        mus = ((x / .7) ** 2 + ((y - .48) / .26) ** 2 <= 1) & (y >= .22)
        img[mus] = 75                                                             # muscle belly
        img[((x / .7) ** 2 + ((y - .48) / .26) ** 2 > .97) & ((x / .7) ** 2 + ((y - .48) / .26) ** 2 <= 1.03)] = 190  # aponeurosis
        img[y > .86] = 230                                                        # bone surface
        img[y > .9] = 10                                                          # acoustic shadow
        img += np.random.default_rng(11).rayleigh(18, img.shape).astype(np.float32)
        out = _finish(np.clip(img, 0, 255)[None], [1.0, 0.12, 0.12], fmt='synthetic', oriented=False)
    else:
        raise ScanError('Unknown synthetic example.')
    out['meta']['warnings'] = ['SYNTHETIC geometric phantom for trying the viewer. Not a real person.']
    out['meta']['synthetic'] = True
    return out


def save(folder: Path, loaded: dict) -> None:
    folder.mkdir(parents=True, exist_ok=False)
    np.save(folder / 'volume.npy', loaded['volume'], allow_pickle=False)
    (folder / 'meta.json').write_text(json.dumps(loaded['meta']), encoding='utf-8')


def open_volume(folder: Path) -> tuple[np.ndarray, dict]:
    vol = np.load(folder / 'volume.npy', mmap_mode='r', allow_pickle=False)
    meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
    return vol, meta
