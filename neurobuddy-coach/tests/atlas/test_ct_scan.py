"""P07 CT body scan import (owner 2026-12-20: "include an import option for CT scans", "the CT scans are used to make an
athlete body and if not the original one is used"). Research only. Known answers on the SYNTHETIC box phantom
(scripts/make_ct_fixture.py), the NIfTI reader, the scan-edge rule, the published liver reference, the display shapes,
the body mapping, the switch, the scan / shapes / radiologist review routes."""
import gzip
import io
import json
import shutil
import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest

from backend.atlas import adapter_base, body_map, ct_scan, registry
from test_anat import _client, _athlete
from test_atlas_api import wait

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / 'backend' / 'atlas' / 'fixtures' / 'ct_scan'


def _copy(tmp_path):
    d = tmp_path / 'shelf'
    shutil.copytree(FIX, d)
    return d, sorted(p.name for p in d.iterdir())


# ------------------------------------------------------------------ NIfTI reader
def test_nifti_round_trip_keeps_values_spacing_and_orientation():
    a = (np.arange(4 * 5 * 6, dtype=np.int16).reshape(4, 5, 6) - 50)
    aff = np.array([[-2.0, 0, 0, 10], [0, 2.5, 0, -20], [0, 0, 3.0, 5], [0, 0, 0, 1]])
    img = ct_scan.read_nifti(ct_scan.write_nifti(a, (2.0, 2.5, 3.0), aff))
    assert img['shape'] == (4, 5, 6) and img['zooms'] == (2.0, 2.5, 3.0)
    assert np.array_equal(img['data'], a) and np.allclose(img['affine'], aff)


@pytest.mark.parametrize('raw, msg', [
    (b'hello', 'too short'), (b'\x00' * 400, 'not a NIfTI'),
    (struct.pack('<i', 540) + b'\x00' * 600, 'NIfTI-2'),
    (gzip.compress(b'\x00' * 10)[:-4], 'damaged'),
])
def test_bad_nifti_is_refused(raw, msg):
    with pytest.raises(adapter_base.AdapterInputError, match=msg):
        ct_scan.read_nifti(raw)


# ------------------------------------------------------------------ known answers on the phantom
def test_volumes_hu_and_scan_edge_known_answers(tmp_path):
    d, names = _copy(tmp_path)
    a = ct_scan.ADAPTER.analyze(d, names, ct_scan.ADAPTER.clean_params({'contrast': 'none'}))
    v = a['sessions'][0]['values']
    # boxes of 8000, 1000 and 360 voxels at 3 x 3 x 3 mm = 27 mm3 each
    assert v['ct.vol.liver'] == 216.0 and v['ct.vol.spleen'] == 27.0
    assert v['ct.vol.kidney_left'] == v['ct.vol.kidney_right'] == 9.72
    assert v['ct.hu.liver'] == 55.0 and v['ct.hu.spleen'] == 45.0 and v['ct.hu.liver_minus_spleen'] == 10.0
    assert 'ct.vol.vertebrae_L1' not in v                 # touches the scan edge: listed, no volume
    l1 = next(s for s in a['detail']['structures'] if s['ts_label'] == 'vertebrae_L1')
    assert l1['touches_border'] and a['sessions'][0]['quality'] == 'limited'
    assert a['source']['synthetic'] is True
    assert (d / ct_scan.SHAPES_FILE).is_file()


@pytest.mark.parametrize('hu, contrast, flag', [(38.0, 'none', 'at_or_below_threshold'), (40.0, 'none', 'at_or_below_threshold'),
                                                (55.0, 'none', 'above_threshold'), (30.0, 'iv', 'not_applied_contrast'),
                                                (30.0, 'unknown', 'not_applied_contrast')])
def test_liver_reference_only_on_unenhanced_scans(hu, contrast, flag):
    assert ct_scan.published_reference('ct.hu.liver', hu, contrast)['published_flag'] == flag
    assert ct_scan.published_reference('ct.vol.liver', 1500.0, 'none') == {}


def test_display_shape_is_closed_and_sits_where_the_mask_is():
    m = np.zeros((30, 30, 30), bool)
    m[5:15, 10:20, 2:8] = True
    shp = ct_scan.surface(m, np.diag([2.0, 2.0, 2.0, 1.0]), smooth=0)
    v = np.array(shp['v']).reshape(-1, 3)
    assert np.allclose(v.min(0), [9.0, 19.0, 3.0]) and np.allclose(v.max(0), [29.0, 39.0, 15.0])  # voxel edges, mm
    f = np.array(shp['f']).reshape(-1, 3)
    edges = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    assert set(counts) == {2}                             # every edge shared by two triangles: a closed surface
    assert ct_scan.surface(np.zeros((4, 4, 4), bool), np.eye(4)) is None


def test_mask_from_another_scan_and_empty_segmentation_are_refused(tmp_path):
    d, names = _copy(tmp_path)
    (d / 'liver.nii.gz').write_bytes(ct_scan.write_nifti(np.ones((8, 8, 8), np.uint8), (3.0, 3.0, 3.0)))
    with pytest.raises(adapter_base.AdapterInputError, match='different size'):
        ct_scan.ADAPTER.analyze(d, ['synthetic_ct.nii.gz', 'liver.nii.gz'], ct_scan.ADAPTER.clean_params({}))
    (d / 'liver.nii.gz').write_bytes(ct_scan.write_nifti(np.zeros((64, 64, 48), np.uint8), (3.0, 3.0, 3.0)))
    with pytest.raises(adapter_base.AdapterInputError, match='no structures'):
        ct_scan.ADAPTER.analyze(d, ['synthetic_ct.nii.gz', 'liver.nii.gz'], ct_scan.ADAPTER.clean_params({}))


def test_scan_only_needs_totalsegmentator(tmp_path, monkeypatch):
    d, _ = _copy(tmp_path)
    with pytest.raises(adapter_base.AdapterInputError, match='No TotalSegmentator output'):
        ct_scan.ADAPTER.analyze(d, ['synthetic_ct.nii.gz'], ct_scan.ADAPTER.clean_params({}))
    monkeypatch.setattr(ct_scan.shutil, 'which', lambda _: None)
    with pytest.raises(adapter_base.AdapterInputError, match='not installed'):
        ct_scan.ADAPTER.analyze(d, ['synthetic_ct.nii.gz'], ct_scan.ADAPTER.clean_params({'segmentation': 'run_here'}))


def test_ct_results_are_drawn_on_their_organs():
    rep = {'pipeline_id': 'P07', 'module_id': 'ct_scan'}
    assert body_map.rows_regions({'metric_id': 'ct.vol.liver'}, rep) == (['liver'], 'ct_scan')
    assert body_map.rows_regions({'metric_id': 'ct.vol.kidney_left'}, rep) == (['kidney_l'], 'ct_scan')
    assert body_map.rows_regions({'metric_id': 'ct.hu.liver_minus_spleen'}, rep) == (['liver'], 'ct_scan')
    assert body_map.rows_regions({'metric_id': 'ct.vol.vertebrae_L1'}, rep)[0]          # spine, coarser match
    assert body_map.rows_regions({'metric_id': 'ct.vol.pancreas'}, rep) == ([], '')    # no region on the body


# ------------------------------------------------------------------ switch, import and routes
def test_switch_off_has_no_ct_import(tmp_path, monkeypatch):
    cli = _client(tmp_path, monkeypatch, on=False)
    assert registry.module('P07', 'ct_scan') is None
    a = _athlete(cli)
    assert cli.get(f'/api/v3/body3d/athletes/{a["id"]}/scan').status_code == 404
    r = cli.post('/api/v3/shelves', json={'athlete_id': a['id'], 'pipeline_id': 'P07', 'module_id': 'ct_scan',
                                          'role': 'baseline', 'protocol': 'abdomen_pelvis', 'label': 'CT'})
    assert r.status_code in (404, 422)


def test_import_run_athlete_body_and_radiologist_review(tmp_path, monkeypatch):
    cli = _client(tmp_path, monkeypatch, on=True)
    assert registry.module('P07', 'ct_scan')['status'] == 'implemented'
    a = _athlete(cli)
    assert cli.get(f'/api/v3/body3d/athletes/{a["id"]}/scan').json()['status'] == 'none'   # reference body
    s = cli.post('/api/v3/shelves', json={'athlete_id': a['id'], 'pipeline_id': 'P07', 'module_id': 'ct_scan', 'role': 'baseline',
                                          'protocol': 'abdomen_pelvis', 'label': 'CT 2026-12-01',
                                          'measurement_date': '2026-12-01'}).json()
    files = [('uploads', (p.name, p.read_bytes(), 'application/octet-stream')) for p in sorted(FIX.iterdir())]
    r = cli.post(f'/api/v3/shelves/{s["id"]}/files', files=files)
    assert r.status_code == 201 and r.json()['shelf']['status'] == 'Ready', r.text
    job = cli.post('/api/v3/jobs', json={'mode': 'single', 'target_id': s['id'], 'pipeline_id': 'P07', 'module_id': 'ct_scan',
                                         'params': {'contrast': 'none'}}).json()
    done = wait(cli, f'/api/v3/jobs/{job["id"]}')
    assert done['status'] == 'completed', done
    html = cli.get(f'/api/v3/reports/{done["report_ids"][0]}/html').text
    assert 'RESEARCH ONLY, NOT A DIAGNOSIS' in html and 'Radiologist review' in html
    scan = cli.get(f'/api/v3/body3d/athletes/{a["id"]}/scan').json()
    assert scan['status'] == 'scan' and scan['synthetic'] and not scan['reviewed']
    assert {x['ts_label']: x['volume_ml'] for x in scan['structures']}['liver'] == 216.0
    shapes = cli.get(scan['shapes_url'])
    assert shapes.status_code == 200 and set(shapes.json()['shapes']) >= {'liver', 'spleen', 'kidney_left'}
    url = f'/api/v3/body3d/ct/scans/{scan["shelf_id"]}/signoff'
    assert cli.post(url, json={'reviewer': 'Dr Test', 'decision': 'maybe'}).status_code == 422
    r = cli.post(url, json={'reviewer': 'Dr Test', 'decision': 'corrections_needed', 'note': 'SYNTHETIC check'})
    assert r.status_code == 201 and r.json()['signoff'][0]['decision'] == 'corrections_needed'
    assert cli.get(f'/api/v3/body3d/athletes/{a["id"]}/scan').json()['reviewed'] is True


def test_front_end_switches_between_the_athletes_scan_and_the_reference_body():
    js = (ROOT / 'v2' / 'anat.js').read_text()
    assert "import('./anat-scan.js')" in js and "data-an-body=\"reference\"" in js and 'signoff' in js
    scan = (ROOT / 'v2' / 'anat-scan.js').read_text()
    assert 'export class ScanView' in scan and "from './vendor/three-atlas.min.js'" in scan
