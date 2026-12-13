"""Imaging tab (owner 2026-12-13): brain and body map from pipeline data, scans viewer, free research segmenters."""
import importlib
import io
import json
import sys
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.atlas import imaging, segmenters


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('NEUROBUDDY_AI_API_URL', raising=False)
    sys.modules.pop('backend.app', None)
    return TestClient(importlib.import_module('backend.app').app)


def athlete(cli, name='Img Athlete'):
    t = cli.post('/api/v3/teams', json={'name': 'Imaging team'}).json()
    return cli.post('/api/v3/athletes', json={'team_id': t['id'], 'name': name}).json()


# ------------------------------------------------------------------ placing pipeline values on the brain and body

@pytest.mark.parametrize('metric, regions', [
    ('eeg.shared.channel.Fz.alpha_rel', ('brain',)),
    ('psg.n3_pct', ('brain',)), ('brums.tension', ('brain',)), ('dass.stress_raw', ('brain',)),
    ('hr.hrr60_bpm', ('heart_lungs',)), ('vo2.peak_ml_kg_min', ('heart_lungs',)), ('heart.ln_rmssd', ('heart_lungs',)),
    ('blood.ck', ('blood',)), ('inj.ferritin', ('blood',)),
    ('gait.trunk_lean_deg.pose2d', ('trunk',)), ('gait.hip_ext_peak_deg.pose2d', ('hips',)),
    ('scr.nordic_left_n', ('thigh_left',)), ('scr.nordic_right_n', ('thigh_right',)),
    ('scr.nordic_asym_pct', ('thigh_left', 'thigh_right')), ('gait.knee_flex_peak_deg.pose2d', ('knees',)),
    ('scr.hop_left_cm', ('leg_left',)), ('scr.ybal_ant_right_cm', ('leg_right',)),
    ('gait.contact_time_ms.pose2d', ('feet',)), ('body.fat_pct_dxa', ('whole_body',)), ('strength.e1rm_epley_kg', ('whole_body',)),
    ('env.temp_c', ('conditions',)), ('something.unknown', ('other',)),
])
def test_values_are_placed_by_what_they_measure(metric, regions):
    assert imaging.place(metric)[0] == regions


def test_map_uses_only_the_pipelines_own_flags_and_places_eeg_on_electrodes():
    rows = [
        {'metric_id': 'eeg.shared.channel.Fz.alpha_rel', 'value': 0.3, 'z': 3.4, 'flag': 'above_personal_range'},
        {'metric_id': 'eeg.shared.channel.Oz.alpha_rel', 'value': 0.2, 'z': 0.5, 'flag': 'within_range_higher'},
        {'metric_id': 'eeg.shared.quality.Oz.bad_pct', 'value': 1, 'z': 9, 'flag': 'above_personal_range'},
        {'metric_id': 'hr.hrr60_bpm', 'value': 30, 'z': -1, 'flag': 'within_range_lower'},
        {'metric_id': 'scr.nordic_left_n', 'value': 300, 'flag': 'descriptive'},
    ]
    m = imaging.build_map({'id': 'a', 'name': 'A'}, {'id': 't', 'name': 'T'},
                          [{'report_id': 'r1', 'pipeline_id': 'P02', 'module_id': 'eeg', 'title': 'EEG', 'evidence': rows}])
    reg = {r['id']: r for r in m['regions']}
    assert reg['heart_lungs']['status'] == 'within' and reg['thigh_left']['status'] == 'descriptive'
    assert reg['blood']['status'] == 'none' and reg['blood']['rows'] == []        # no data: nothing invented
    el = {e['name']: e for e in m['brain']['electrodes']}
    assert set(el) == {'FZ', 'OZ'} and el['FZ']['status'] == 'outside'          # quality metric is not a brain measure
    fz, oz = el['FZ']['pos'], el['OZ']['pos']
    assert fz and oz and fz[1] > 0.3 > -0.3 > oz[1] and abs(fz[0]) < 0.05        # Fz at the front, Oz at the back
    assert m['brain']['metrics'] == ['alpha_rel']


def test_electrode_names_are_normalised():
    assert imaging.channel_key('EEG Fp1-Ref') == 'FP1' and imaging.channel_key('TP9') == 'TP9'
    pos = imaging.electrode_positions()
    assert pos['CZ'] == pytest.approx((0, 0), abs=0.05)
    assert pos['T7'][0] < -0.8 and pos['T8'][0] > 0.8                          # left on the left


# ------------------------------------------------------------------ scans

def nifti_bytes(arr, zooms=(1.0, 1.0, 2.0)):
    import nibabel as nib
    img = nib.Nifti1Image(arr, np.diag([*zooms, 1.0]))
    return img.to_bytes()


def test_nifti_upload_is_shown_in_radiological_convention(cli):
    a = athlete(cli)
    arr = np.zeros((40, 50, 30), np.int16)            # x (right), y (front), z (up); RAS affine
    arr[35:40, 45:50, :] = 1000                       # patient's right, front
    r = cli.post('/api/v3/imaging/scans', data={'athlete_id': a['id'], 'region': 'brain', 'modality': 'MRI', 'role': 'baseline'},
                 files=[('files', ('head.nii', nifti_bytes(arr), 'application/octet-stream'))])
    assert r.status_code == 201, r.text
    s = r.json()
    assert s['meta']['shape'] == [30, 50, 40] and s['meta']['oriented'] and s['meta']['spacing_mm'] == [2.0, 1.0, 1.0]
    png = cli.get(f'/api/v3/imaging/scans/{s["id"]}/slice', params={'axis': 'axial', 'index': 15, 'size': 100, 'wc': 500, 'ww': 1000})
    assert png.status_code == 200 and png.headers['content-type'] == 'image/png'
    assert json.loads(png.headers['x-slice-labels']) == {'left': 'R', 'right': 'L', 'top': 'A', 'bottom': 'P'}
    from PIL import Image
    im = np.asarray(Image.open(io.BytesIO(png.content)).convert('L'))
    assert im.shape == (100, 80)                      # 50 mm front-back x 40 mm left-right
    assert im[2, 2] > 200 and im[-3, -3] < 50         # right-front corner: top left of the screen
    cor = cli.get(f'/api/v3/imaging/scans/{s["id"]}/slice', params={'axis': 'coronal', 'index': 47, 'size': 100})
    from PIL import Image as I2
    assert I2.open(io.BytesIO(cor.content)).size == (67, 100)   # 40 mm wide, 60 mm tall (30 slices x 2 mm)


def dicom_bytes(px, *, modality='MR', patient='Doe^Jane', us_region=None, spacing=(0.5, 0.5), position=0.0):
    import pydicom
    from pydicom.dataset import FileDataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = '1.2.840.10008.5.1.4.1.1.4'
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset('x.dcm', {}, file_meta=meta, preamble=b'\0' * 128)
    ds.PatientName, ds.PatientID, ds.Modality, ds.StudyDate = patient, 'ID-123', modality, '20261201'
    ds.SeriesInstanceUID = '1.2.3.4'
    ds.Rows, ds.Columns = px.shape
    ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, 'MONOCHROME2'
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
    if us_region:
        r = pydicom.Dataset()
        r.PhysicalUnitsXDirection, r.PhysicalUnitsYDirection = 3, 3
        r.PhysicalDeltaX, r.PhysicalDeltaY = us_region, us_region
        ds.SequenceOfUltrasoundRegions = [r]
    else:
        ds.PixelSpacing = list(spacing)
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [0, 0, position]
    ds.PixelData = px.astype(np.uint16).tobytes()
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def test_dicom_series_keeps_no_patient_details_and_sorts_slices(cli, tmp_path):
    a = athlete(cli)
    files = [('files', (f's{i}.dcm', dicom_bytes(np.full((8, 8), 100 * k), position=float(k * 3)), 'application/dicom'))
             for i, k in enumerate([2, 0, 1])]
    s = cli.post('/api/v3/imaging/scans', data={'athlete_id': a['id'], 'region': 'knee_left'}, files=files).json()
    assert s['modality'] == 'MRI' and s['scan_date'] == '2026-12-01' and s['meta']['spacing_mm'] == [3.0, 0.5, 0.5]
    stored = (tmp_path / 'db' / 'atlas' / 'imaging' / s['id'])
    blob = b''.join(p.read_bytes() for p in stored.iterdir())
    assert b'Doe' not in blob and b'ID-123' not in blob
    vol = np.load(stored / 'volume.npy')
    assert [int(vol[i, 0, 0]) for i in range(3)] == [0, 100, 200]


def test_ultrasound_dicom_scale_comes_from_the_ultrasound_region(cli):
    a = athlete(cli)
    s = cli.post('/api/v3/imaging/scans', data={'athlete_id': a['id'], 'region': 'thigh_right'},
                 files=[('files', ('us.dcm', dicom_bytes(np.zeros((20, 30)), modality='US', us_region=0.01), 'application/dicom'))]).json()
    assert s['modality'] == 'US' and s['meta']['spacing_mm'][1:] == [0.1, 0.1]
    assert any('burned into the pixels' in w for w in s['meta']['warnings'])
    got = cli.get(f'/api/v3/imaging/scans/{s["id"]}').json()
    assert got['scale_mm_per_px_used'] == pytest.approx(0.1)


def test_picture_upload_needs_a_scale_before_area_tools(cli):
    from PIL import Image
    a = athlete(cli)
    buf = io.BytesIO()
    Image.fromarray(np.zeros((40, 60), np.uint8)).save(buf, format='PNG')
    s = cli.post('/api/v3/imaging/scans', data={'athlete_id': a['id'], 'region': 'thigh_left', 'modality': 'US'},
                 files=[('files', ('us.png', buf.getvalue(), 'image/png'))]).json()
    assert s['meta']['format'] == 'picture' and not s['meta']['spacing_known']
    scan = cli.get(f'/api/v3/imaging/scans/{s["id"]}').json()
    assert all(not t['ready'] for t in scan['tools'] if t['id'].startswith('deepacsa_vl'))
    assert segmenters.fits('deepacsa_vl', scan, scan['meta']).startswith('Set the image scale')
    scan = cli.post(f'/api/v3/imaging/scans/{s["id"]}', json={'depth_cm': 4.0}).json()
    assert scan['scale_mm_per_px_used'] == pytest.approx(1.0)                   # 40 mm over 40 pixel rows
    assert segmenters.fits('deepacsa_vl', scan, scan['meta']) is None


def test_bad_upload_is_refused(cli):
    a = athlete(cli)
    r = cli.post('/api/v3/imaging/scans', data={'athlete_id': a['id'], 'region': 'brain', 'modality': 'MRI'},
                 files=[('files', ('x.nii', b'not a nifti', 'application/octet-stream'))])
    assert r.status_code == 422
    r = cli.post('/api/v3/imaging/scans', data={'athlete_id': a['id'], 'region': 'nowhere', 'modality': 'MRI'},
                 files=[('files', ('x.nii', b'', 'application/octet-stream'))])
    assert r.status_code == 422


def test_synthetic_scans_are_labelled_and_deleted_with_the_athlete(cli, tmp_path):
    a = athlete(cli)
    s = cli.post('/api/v3/imaging/scans/synthetic', json={'athlete_id': a['id'], 'kind': 'brain_mri'}).json()
    assert s['synthetic'] and 'SYNTHETIC' in s['label'] and s['meta']['oriented']
    assert cli.get(f'/api/v3/imaging/scans/{s["id"]}/slice', params={'axis': 'sagittal'}).status_code == 200
    us = cli.post('/api/v3/imaging/scans/synthetic', json={'athlete_id': a['id'], 'kind': 'thigh_ultrasound'}).json()
    assert cli.get(f'/api/v3/imaging/scans/{us["id"]}/slice', params={'axis': 'coronal'}).status_code == 422   # one plane
    assert cli.delete(f'/api/v3/athletes/{a["id"]}').status_code == 200
    assert not (tmp_path / 'db' / 'atlas' / 'imaging' / s['id']).exists()
    assert cli.get(f'/api/v3/imaging/scans/{s["id"]}').status_code == 404


# ------------------------------------------------------------------ segmenters (fake models: plumbing and arithmetic)

def test_synthseg_volumes_known_answer():
    labels = np.zeros((10, 10, 10), np.uint8)
    labels[0:2] = 17          # left hippocampus: 200 voxels
    labels[2:3] = 53          # right hippocampus: 100
    labels[3:5] = 4           # left lateral ventricle: 200 (not brain tissue)
    labels[5:9] = 2           # left white matter: 400
    names = {0: 'background', 2: 'left cerebral white matter', 4: 'left lateral ventricle', 17: 'left hippocampus', 53: 'right hippocampus'}
    m = {x['metric_id']: x['value'] for x in segmenters.synthseg_measures(labels, [2.0, 1.0, 1.0], names)['measures']}
    assert m['mri.vol.hippocampus_ml'] == 0.6 and m['mri.vol.lateral_ventricles_ml'] == 0.4
    assert m['mri.vol.total_brain_ml'] == 1.4 and m['mri.vol.left_hippocampus_ml'] == 0.4


class FakeKeras:
    input_shape = (None, 64, 64, 3)

    def predict(self, x, verbose=0):
        out = np.zeros((1, 64, 64, 1), np.float32)
        out[0, 16:48, 16:48, 0] = 0.9         # a square half the image wide
        return out


def test_deepacsa_area_known_answer():
    img = np.full((200, 200), 80, np.uint8)
    res = segmenters.run_deepacsa('vl', img, 0.1, model=FakeKeras())
    area = next(m for m in res['measures'] if m['metric_id'] == 'us.acsa_vl_cm2')['value']
    px = int(res['mask'].sum())
    assert 9000 < px < 11000                    # ~100 x 100 px after resizing back, then DeepACSA's smoothing
    assert area == pytest.approx(px * 0.01 / 100, abs=0.01) and 0.9 < area < 1.1


def wait_seg(cli, seg_id):
    for _ in range(200):
        g = cli.get(f'/api/v3/imaging/segmentations/{seg_id}').json()
        if g['status'] in ('completed', 'failed'):
            return g
        time.sleep(0.02)
    raise AssertionError(g)


def test_muscle_area_baselines_and_test_are_compared_and_shown_on_the_body(cli, monkeypatch):
    monkeypatch.setattr(segmenters, 'installed', lambda tool: (True, None))
    sizes = iter([(16, 48), (16, 48), (16, 49), (8, 56)])    # two baselines ~equal, a third, then a much larger test

    class Grow(FakeKeras):
        def predict(self, x, verbose=0):
            a, b = next(sizes)
            out = np.zeros((1, 64, 64, 1), np.float32)
            out[0, a:b, a:b, 0] = 0.9
            return out
    fake = Grow()
    monkeypatch.setattr(segmenters, '_deepacsa_model', lambda key: fake)
    a = athlete(cli)
    ids = []
    for role, date in (('baseline', '2026-10-01'), ('baseline', '2026-10-15'), ('baseline', '2026-11-01'), ('testing', '2026-12-01')):
        s = cli.post('/api/v3/imaging/scans/synthetic', json={'athlete_id': a['id'], 'kind': 'thigh_ultrasound', 'role': role, 'scan_date': date}).json()
        r = cli.post(f'/api/v3/imaging/scans/{s["id"]}/segment', json={'tool': 'deepacsa_vl'})
        assert r.status_code == 202, r.text
        g = wait_seg(cli, r.json()['id'])
        assert g['status'] == 'completed', g
        assert 'Research use only' in g['result']['note']
        ids.append((s['id'], g['id']))
    groups = cli.get(f'/api/v3/imaging/athletes/{a["id"]}/measures').json()['groups']
    g = next(x for x in groups if x['tool'] == 'deepacsa_vl')
    assert g['state'] == 'compared' and g['baselines'] == 3
    row = next(r for r in g['rows'] if r['metric_id'] == 'us.acsa_vl_cm2')
    assert row['flag'] == 'above_personal_range' and len(row['series']) == 4 and row['synthetic']
    png = cli.get(f'/api/v3/imaging/scans/{ids[-1][0]}/slice', params={'seg': ids[-1][1]})
    assert json.loads(png.headers['x-outlined']) == [1]
    m = cli.get(f'/api/v3/imaging/athletes/{a["id"]}/map').json()
    thigh = next(r for r in m['regions'] if r['id'] == 'thigh_right')
    assert thigh['status'] == 'outside' and len(thigh['scans']) == 4
    assert any(r['group'] == 'Imaging measures (research only)' for r in thigh['rows'])


def test_synthseg_run_with_a_fake_model_gives_volumes_and_an_overlay(cli, monkeypatch):
    monkeypatch.setattr(segmenters, 'installed', lambda tool: (True, None))

    class FakeSynth:
        def predict(self, t1, affine):
            lab = np.zeros(t1.shape, np.int32)
            lab[t1 > 800] = 2
            return lab, {0: 'background', 2: 'left cerebral white matter'}, lab > 0
    monkeypatch.setattr(segmenters, '_synthseg_model', lambda: FakeSynth())
    a = athlete(cli)
    s = cli.post('/api/v3/imaging/scans/synthetic', json={'athlete_id': a['id'], 'kind': 'brain_mri'}).json()
    r = cli.post(f'/api/v3/imaging/scans/{s["id"]}/segment', json={'tool': 'synthseg'})
    g = wait_seg(cli, r.json()['id'])
    assert g['status'] == 'completed'
    wm = next(m for m in g['result']['measures'] if m['metric_id'] == 'mri.vol.white_matter_ml')
    assert wm['value'] > 0
    png = cli.get(f'/api/v3/imaging/scans/{s["id"]}/slice', params={'seg': g['id'], 'axis': 'coronal'})
    assert json.loads(png.headers['x-outlined']) == [2]


def test_tools_refuse_the_wrong_scan(cli, monkeypatch):
    monkeypatch.setattr(segmenters, 'installed', lambda tool: (True, None))
    a = athlete(cli)
    us = cli.post('/api/v3/imaging/scans/synthetic', json={'athlete_id': a['id'], 'kind': 'thigh_ultrasound'}).json()
    assert cli.post(f'/api/v3/imaging/scans/{us["id"]}/segment', json={'tool': 'synthseg'}).status_code == 422
    assert cli.post(f'/api/v3/imaging/scans/{us["id"]}/segment', json={'tool': 'deepacsa_gm'}).status_code == 422   # thigh, not calf


def test_options_say_research_only_and_not_diagnostic(cli):
    o = cli.get('/api/v3/imaging/options').json()
    assert 'Not for diagnosis' in o['not_diagnostic'] and 'Research use only' in o['research_only']
    assert {t['id'] for t in o['tools']} >= {'synthseg', 'deepacsa_rf', 'deepacsa_vl'}
