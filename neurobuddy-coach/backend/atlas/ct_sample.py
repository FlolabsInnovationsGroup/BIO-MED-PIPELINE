"""Slot for a SAMPLE athlete body made from a public CT scan (owner 2026-12-20 03:50Z: "combine both so when we find the
placeholder, we can add it"). The slot starts EMPTY: no sample scan is chosen or loaded by the Atlas. When a suitable
public, pre-traced CT is found and the owner approves it, `scripts/load_ct_sample.py` puts it here, and the 3D Analysis
Buddy offers it as "Sample body" beside the reference body. It is never shown as any athlete's own body.

Files ($NEUROBUDDY_DATA_DIR/atlas/ct_sample/):
- sample.json       provenance (dataset, case, link, licence, attribution, who approved it) + the structure table
- _atlas_ct_shapes.json.gz   the display shapes, made with the same code as an athlete's scan (ct_scan.measure)
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

from . import ct_scan

SAMPLE_FILE = 'sample.json'
# Licences that allow the shapes to be shown and kept in the Atlas with attribution. A non-commercial or "data use
# agreement" scan (for example TCIA restricted collections) does not fit: keep it out of the slot.
ALLOWED_LICENCES = ('CC0-1.0', 'CC-BY-4.0', 'CC-BY-SA-4.0', 'ODC-BY-1.0', 'Apache-2.0')
REQUIRED = ('dataset', 'case_id', 'url', 'licence', 'attribution', 'approved_by')
REQUIREMENTS = [
    'A public CT scan whose licence allows reuse with attribution (' + ', '.join(ALLOWED_LICENCES) + '); no '
    'non-commercial or data-use-agreement scans.',
    'Already traced (organ outlines published with the scan, for example in TotalSegmentator\'s own dataset), or traced '
    'here with TotalSegmentator once the imaging tools are installed.',
    'Adult; chest, abdomen and pelvis or whole body, so most organs on the 3D body have a shape.',
    'Recorded with its dataset, case id, link, licence, attribution and the name of whoever approved it.',
    'Shown only as "Sample body", never as an athlete\'s own body, and with the research-only note.',
]
EMPTY_TEXT = ('No sample CT body has been chosen yet. When a suitable public, already-traced CT scan is found and '
              'approved, it can be added here and shown as a sample body beside the reference body.')


def sample_dir(storage: Path) -> Path:
    return Path(storage) / 'ct_sample'


def check_provenance(doc: dict) -> list[str]:
    problems = [f'{k} is missing' for k in REQUIRED if not str(doc.get(k) or '').strip()]
    if doc.get('licence') and doc['licence'] not in ALLOWED_LICENCES:
        problems.append(f'licence {doc["licence"]} is not one of {", ".join(ALLOWED_LICENCES)}')
    url = str(doc.get('url') or '')
    if url and not url.startswith('https://'):
        problems.append('url must start with https://')
    return problems


def status(storage: Path) -> dict:
    """'empty' (the default), 'ready', or 'refused' with the reasons when the files there are incomplete."""
    d = sample_dir(storage)
    base = {'requirements': REQUIREMENTS, 'allowed_licences': list(ALLOWED_LICENCES), 'note': ct_scan.RESEARCH_NOTE}
    meta, shapes = d / SAMPLE_FILE, d / ct_scan.SHAPES_FILE
    if not meta.is_file() and not shapes.is_file():
        return {'status': 'empty', 'text': EMPTY_TEXT, **base}
    try:
        doc = json.loads(meta.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        return {'status': 'refused', 'problems': [f'sample.json is not readable ({type(e).__name__})'], **base}
    problems = check_provenance(doc.get('provenance') or {})
    if not shapes.is_file():
        problems.append('the shapes file is missing')
    if problems:
        return {'status': 'refused', 'problems': problems, **base}
    return {'status': 'ready', 'provenance': doc['provenance'], 'synthetic': bool(doc.get('synthetic')),
            'structures': doc.get('structures', []), 'shapes_url': '/api/v3/body3d/ct/sample/shapes', **base}


def shapes_bytes(storage: Path) -> bytes | None:
    if status(storage)['status'] != 'ready':
        return None
    return (sample_dir(storage) / ct_scan.SHAPES_FILE).read_bytes()


def put(storage: Path, masks: dict[str, bytes], scan: dict | None, provenance: dict, synthetic: bool = False) -> dict:
    """Fill the slot (used by scripts/load_ct_sample.py). Refuses incomplete provenance or a licence that doesn't fit."""
    problems = check_provenance(provenance)
    if problems:
        raise ValueError('; '.join(problems))
    from . import anat
    meas = ct_scan.measure(masks, scan, anat.label_map()['rows'], str(provenance.get('contrast', 'unknown')))
    d = sample_dir(storage)
    d.mkdir(parents=True, exist_ok=True)
    (d / ct_scan.SHAPES_FILE).write_bytes(gzip.compress(json.dumps({
        'engine_version': ct_scan.ENGINE_VERSION, 'synthetic': synthetic, 'sample': True,
        'structures': meas['structures'], 'shapes': meas['shapes']}, separators=(',', ':')).encode(), mtime=0))
    (d / SAMPLE_FILE).write_text(json.dumps({'provenance': provenance, 'synthetic': synthetic,
                                             'engine_version': ct_scan.ENGINE_VERSION,
                                             'structures': meas['structures']}, indent=1), encoding='utf-8')
    return status(storage)
