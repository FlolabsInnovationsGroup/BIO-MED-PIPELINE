"""ANAT-002 and ANAT-004 additions to the 3D Analysis Buddy (owner 2026-12-19 21:37Z "add the code to the atlas"; plan:
"ANAT-002 and ANAT-004: architecture plan", Integration map). Purely additive and OFF unless ATLAS_ANAT004=1.

Nothing here measures or recalculates anything:
  evidence states  each body result's existing evidence `kind` (adapter_base.KIND_BY_METRIC) mapped to the four states the
                   prototype draws: measured, derived, simulated, missing. Names follow HL7 FHIR R4 Observation
                   (method / derivedFrom / dataAbsentReason). "missing" = no result, or fewer than MIN_BASELINES baselines
                   (owner rule 2026-12-05: at least 2 baselines per athlete).
  scan status      every athlete has no scan: the CT scans and segmentation tab was removed by the owner on 2026-12-13 and
                   is not brought back. The endpoint only says so.
  sensor sites     a static catalogue (data/sensor_sites.json): SENIAM placements (Hermens et al. 2000), CEDE electrode
                   matrix (Besomi et al. 2019). Unchecked transcriptions are labelled as such.
  CT benchmark     the ANAT-002 benchmark runs OUTSIDE the Atlas (its own repository). The Atlas only reads finished result
                   files from $NEUROBUDDY_DATA_DIR/atlas/ct_benchmark/*.json, validated against schemas/ct_benchmark.json and the
                   label-map version. No CT images or masks are ever stored or shown here.
  label map        data/ct_to_body.csv: TotalSegmentator structure -> SNOMED CT code -> 3D body region (DRAFT, reviewed=no).
"""
from __future__ import annotations

import csv
import io
import json
import os
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / 'data'
SCHEMA_FILE = HERE / 'schemas' / 'ct_benchmark.json'
LABEL_MAP_FILE = DATA / 'ct_to_body.csv'
SENSOR_FILE = DATA / 'sensor_sites.json'
MIN_BASELINES = 2
MAX_RESULT_BYTES = 2_000_000

# evidence kind (adapter_base) -> prototype state; anything unknown is shown as derived, never as measured
STATE_OF_KIND = {'measured': 'measured', 'self-reported': 'measured', 'measured-derived': 'derived',
                 'video-derived': 'derived', 'simulated': 'simulated'}
STATES = {
    'measured': {'letter': 'M', 'name': 'Measured', 'fhir': 'Observation.method',
                 'text': 'A device or lab value. Self-reported values are marked "reported".'},
    'derived': {'letter': 'D', 'name': 'Derived', 'fhir': 'Observation.derivedFrom',
                'text': 'Computed from a recording or a video.'},
    'simulated': {'letter': 'S', 'name': 'Simulated', 'fhir': 'Observation.method (model)',
                  'text': 'From a model. No Atlas pipeline produces one today.'},
    'missing': {'letter': '–', 'name': 'Missing', 'fhir': 'Observation.dataAbsentReason',
                'text': f'No result here, or fewer than {MIN_BASELINES} baselines behind it.'},
}
NO_SCAN = ('No CT scan has been imported for this athlete, so the body shown is the reference adult body (BodyParts3D), '
           'not the athlete\'s own anatomy. Import a CT scan under P07 to build the athlete\'s own body.')
CT_NOTE = ('Research only. These are benchmark numbers from public CT scans of other people, run outside the Atlas. They are '
           'not this athlete\'s data and say nothing about this athlete.')


def enabled() -> bool:
    return os.environ.get('ATLAS_ANAT004', '').strip() == '1'


# ------------------------------------------------------------------ evidence states
def state_of(kind: str | None, baseline_n) -> str:
    try:
        n = int(baseline_n) if baseline_n is not None else None
    except (TypeError, ValueError):
        n = None
    if n is not None and n < MIN_BASELINES:
        return 'missing'
    return STATE_OF_KIND.get(str(kind or '').strip(), 'derived')


def evidence_states(reports: list[dict], metric_key) -> dict:
    """metric key (as body_map builds it) -> {state, kind, reported}; newest comparison row per key wins."""
    out: dict[str, dict] = {}
    seen: dict[str, str] = {}
    for rep in reports:
        if rep.get('role') != 'comparison':
            continue
        stamp = str(rep.get('measurement_date') or rep.get('created_at') or '')
        for row in rep.get('evidence') or []:
            key = metric_key(rep, row)
            if key in seen and seen[key] > stamp:
                continue
            seen[key] = stamp
            kind = row.get('kind')
            out[key] = {'state': state_of(kind, row.get('baseline_n')), 'kind': kind or None,
                        'reported': kind == 'self-reported'}
    return out


# ------------------------------------------------------------------ sensor sites
@lru_cache(maxsize=1)
def sensors() -> dict:
    return json.loads(SENSOR_FILE.read_text(encoding='utf-8'))


def sensor_site(region: str) -> dict:
    cat = sensors()
    keys = cat['regions'].get(region)
    base = {'region': region, 'status': cat['status'], 'version': cat['version']}
    if not keys:
        return {**base, 'has_sensor': False,
                'text': 'No published surface-EMG placement (SENIAM) is in the Atlas catalogue for this part of the body.'}
    return {**base, 'has_sensor': True, 'sensor': cat['sensor'], 'muscles': [{'id': k, **cat['muscles'][k]} for k in keys]}


# ------------------------------------------------------------------ label map
@lru_cache(maxsize=1)
def label_map() -> dict:
    text = LABEL_MAP_FILE.read_text(encoding='utf-8')
    head = [ln for ln in text.splitlines() if ln.startswith('#')]
    version = next((ln.split('contract_version=')[1].split()[0] for ln in head if 'contract_version=' in ln), '0.0.0')
    body = '\n'.join(ln for ln in text.splitlines() if not ln.startswith('#'))
    rows = list(csv.DictReader(io.StringIO(body)))
    return {'version': version, 'rows': {r['ts_label']: r for r in rows}}


def _major(v: str) -> str:
    return str(v).split('.')[0]


# ------------------------------------------------------------------ CT benchmark result files (read only)
@lru_cache(maxsize=1)
def _validator():
    import jsonschema
    schema = json.loads(SCHEMA_FILE.read_text(encoding='utf-8'))
    return jsonschema.Draft202012Validator(schema)


def check_result(doc) -> list[str]:
    """Problems with one result file (empty = accepted)."""
    errs = [f'{"/".join(map(str, e.absolute_path)) or "file"}: {e.message}' for e in _validator().iter_errors(doc)]
    if errs:
        return errs[:5]
    lm = label_map()
    if _major(doc['label_map_version']) != _major(lm['version']):
        errs.append(f'label map {doc["label_map_version"]} does not match the Atlas copy {lm["version"]}')
    model_ids = {m['id'] for m in doc['models']}
    for s in doc['structures']:
        if s['ts_label'] not in lm['rows']:
            errs.append(f'{s["ts_label"]}: not in the label map')
        extra = set(s['results']) - model_ids
        if extra:
            errs.append(f'{s["ts_label"]}: results for unknown model(s) {sorted(extra)}')
    return errs[:5]


def result_dir(storage: Path) -> Path:
    return Path(storage) / 'ct_benchmark'


def latest_result(storage: Path) -> dict:
    """The newest accepted result file, with the files that were refused and why. Never raises on a bad file."""
    folder = result_dir(storage)
    refused, good = [], []
    for p in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        try:
            if p.stat().st_size > MAX_RESULT_BYTES:
                refused.append({'file': p.name, 'problems': ['file is larger than 2 MB']})
                continue
            doc = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError) as e:
            refused.append({'file': p.name, 'problems': [f'not readable JSON ({type(e).__name__})']})
            continue
        problems = check_result(doc)
        if problems:
            refused.append({'file': p.name, 'problems': problems})
        else:
            good.append((doc['run_date'], p.name, doc))
    base = {'note': CT_NOTE, 'label_map_version': label_map()['version'], 'refused': refused}
    if not good:
        return {**base, 'status': 'none',
                'text': 'No CT benchmark result has been added yet. The ANAT-002 benchmark runs in its own repository; '
                        'its result file is copied here after review.'}
    _, name, doc = max(good)
    rows = label_map()['rows']
    structures = [{**s, 'body_region': rows[s['ts_label']]['body_region'] or None, 'match': rows[s['ts_label']]['match'],
                   'snomed': rows[s['ts_label']]['snomed_meaning']} for s in doc['structures']]
    return {**base, 'file': name, **doc, 'structures': structures}
