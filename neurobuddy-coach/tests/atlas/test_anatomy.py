"""3D anatomy for the Imaging tab: which part lights up for which result, and the scene builder (SYNTHETIC meshes)."""
import gzip
import importlib
import io
import json
import sys
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.atlas import anatomy, imaging, segmenters


@pytest.mark.parametrize('name, parts', [
    ('FP1', ['frontal_l']), ('FPZ', ['frontal_l', 'frontal_r']), ('F4', ['frontal_r']),
    ('FC5', ['frontal_l', 'precentral_l']), ('C3', ['precentral_l', 'postcentral_l']),
    ('CZ', ['precentral_l', 'precentral_r', 'postcentral_l', 'postcentral_r']),
    ('CP2', ['postcentral_r', 'parietal_r']), ('P7', ['parietal_l']), ('O2', ['occipital_r']),
    ('T7', ['temporal_l']), ('T4', ['temporal_r']), ('FT10', ['temporal_r']), ('TP9', ['temporal_l']),
    ('A1', []), ('M2', []), ('X1', []), ('', []), ('EOG', []),
])
def test_each_electrode_lights_the_lobe_under_it(name, parts):
    assert anatomy.electrode_parts(name) == parts


@pytest.mark.parametrize('metric, parts', [
    ('hr.resting_bpm', ['right_atrium']), ('heart.ln_rmssd', ['right_atrium']), ('hrv.rmssd_ms', ['right_atrium']),
    ('hr.hrr60_bpm', ['right_atrium']), ('vo2.o2_pulse_ml_beat', ['left_ventricle']),
    ('vo2.peak_ml_kg_min', ['right_atrium', 'left_atrium', 'right_ventricle', 'left_ventricle', 'lung_left', 'lung_right']),
    ('lactate.peak_mmol_l', []), ('endurance.m_per_beat', []),
])
def test_heart_results_light_the_part_that_sets_them(metric, parts):
    assert anatomy.heart_parts(metric)[0] == parts


@pytest.mark.parametrize('h, x, region', [
    (0.95, 0, 'brain'), (0.75, 0, 'trunk'), (0.75, 190, 'upper_body'), (0.40, 230, 'upper_body'), (0.52, 0, 'hips'),
    (0.40, 60, 'thigh_left'), (0.40, -60, 'thigh_right'), (0.27, 60, 'knees'), (0.15, -50, 'leg_right'),
    (0.15, 50, 'leg_left'), (0.02, 60, 'feet'), (0.84, 0, 'upper_body'),
])
def test_body_surface_zones(h, x, region):
    assert anatomy.body_region(h, x, half_shoulder=230.0) == region


def test_obj_reader_triangulates_and_handles_negative_indices():
    v, f = anatomy.parse_obj('v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\nf -4/1 -3/2 -2/3\n')
    assert v.shape == (4, 3)
    assert f.tolist() == [[0, 1, 2], [0, 2, 3], [0, 1, 2]]


def _fake_archive(tmp_path):
    """SYNTHETIC two-part brain: a gyrus listed before its lobe is drawn on its own, and left out of the lobe."""
    d = anatomy.model_dir()
    d.mkdir(parents=True)
    cube = 'v 0 0 0\nv 10 0 0\nv 10 10 0\nv 0 10 10\nf 1 2 3\nf 1 3 4\n'
    with zipfile.ZipFile(d / 'partof_BP3D_4.0_obj_99.zip', 'w') as z:
        for fid, dx in (('FJ1', 0), ('FJ2', 20), ('FJ3', -20), ('FJ4', 40)):
            z.writestr(f'partof_BP3D_4.0_obj_99/{fid}.obj', cube.replace('v 0 0 0', f'v {dx} 0 0'))
    (d / 'partof_element_parts.txt').write_text(
        'concept id\tname\telement file id\n'
        'FMA1\tleft frontal lobe\tFJ1\nFMA1\tleft frontal lobe\tFJ2\n'
        'FMA2\tleft precentral gyrus\tFJ2\n'
        'FMA3\tcerebellum\tFJ3\n'
        'FMA4\tskin\tFJ4\n'
        'FMA5\tright atrium\tFJ3\n', encoding='utf-8')
    return d


def test_scene_builder_claims_each_element_once_and_converts_the_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(segmenters, 'MODEL_DIR', tmp_path / 'models')
    _fake_archive(tmp_path)
    with zipfile.ZipFile(anatomy.model_dir() / 'partof_BP3D_4.0_obj_99.zip') as zf:
        meta, blob = anatomy.build_scene('brain', zf, anatomy._elements())
    parts = {p['key']: p for p in meta['parts']}
    assert set(parts) == {'precentral_l', 'frontal_l', 'cerebellum'}
    assert parts['precentral_l']['elements'] == 1 and parts['frontal_l']['elements'] == 1   # FJ2 not drawn twice
    pos = np.frombuffer(blob[:meta['offsets']['indices']], np.float32).reshape(-1, 3)
    idx = np.frombuffer(blob[meta['offsets']['indices']:], np.uint32)
    assert len(pos) == meta['vertices'] == 12 and len(idx) == meta['indices'] == 18
    assert idx.max() < 4                                       # indices are local to each part
    # BodyParts3D z (up) becomes viewer y; BodyParts3D y (back) becomes viewer -z
    assert pos[:, 1].max() - pos[:, 1].min() == pytest.approx(10) and pos[:, 2].max() - pos[:, 2].min() == pytest.approx(10)
    assert 'BodyParts3D' in meta['attribution'] and 'CC BY 4.0' in meta['attribution']


def test_body_scene_gives_every_vertex_a_region(tmp_path, monkeypatch):
    monkeypatch.setattr(segmenters, 'MODEL_DIR', tmp_path / 'models')
    _fake_archive(tmp_path)
    with zipfile.ZipFile(anatomy.model_dir() / 'partof_BP3D_4.0_obj_99.zip') as zf:
        meta, blob = anatomy.build_scene('body', zf, anatomy._elements())
    reg = np.frombuffer(blob[meta['offsets']['regions']:], np.uint8)
    assert len(reg) == meta['vertices'] and reg.max() < len(meta['vertex_regions'])


def test_download_is_refused_when_the_checksum_differs(tmp_path, monkeypatch):
    monkeypatch.setattr(segmenters, 'MODEL_DIR', tmp_path / 'models')
    monkeypatch.setitem(anatomy.FILES, 'partof_element_parts.txt', ('0' * 64, 5))

    class Fake(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(anatomy.urllib.request, 'urlopen', lambda *a, **k: Fake(b'hello'))
    with pytest.raises(RuntimeError, match='checksum'):
        anatomy._download('partof_element_parts.txt')
    assert not (anatomy.model_dir() / 'partof_element_parts.txt').exists()


def test_lighting_follows_the_pipelines_own_flags():
    rows = [
        {'metric_id': 'eeg.shared.channel.C3.alpha_rel', 'value': 0.3, 'z': 3.4, 'flag': 'above_personal_range'},
        {'metric_id': 'eeg.shared.channel.O2.alpha_rel', 'value': 0.2, 'z': 0.5, 'flag': 'within_range_higher'},
        {'metric_id': 'brums.tension', 'value': 4, 'flag': 'descriptive'},
        {'metric_id': 'hr.resting_bpm', 'value': 70, 'z': -3.5, 'flag': 'below_personal_range'},
        {'metric_id': 'vo2.o2_pulse_ml_beat', 'value': 20, 'z': 1, 'flag': 'within_range_higher'},
        {'metric_id': 'scr.nordic_left_n', 'value': 300, 'flag': 'descriptive'},
    ]
    m = imaging.build_map({'id': 'a', 'name': 'A'}, {'id': 't', 'name': 'T'},
                          [{'report_id': 'r1', 'pipeline_id': 'P02', 'module_id': 'x', 'title': 'X', 'evidence': rows}])
    measures = [{'tool': 'synthseg', 'rows': [{'metric_id': 'mri.vol.hippocampus_ml', 'label': 'Hippocampus', 'value': 8.1,
                                                'unit': 'ml', 'z': -4.0, 'flag': 'below_personal_range'}]}]
    L = anatomy.lighting(m, measures)
    assert L['brain']['precentral_l']['status'] == 'outside' and L['brain']['precentral_l']['z'] == 3.4
    assert L['brain']['occipital_r']['status'] == 'within'
    assert 'frontal_l' not in L['brain']                                    # nothing measured there: nothing lit
    assert L['brain']['hippocampus_l']['status'] == 'outside' and L['brain']['hippocampus_r']['z'] == -4.0
    assert [r['label'] for r in L['not_on_brain']] == ['brums.tension']    # questionnaires are not drawn on the brain
    assert L['heart']['right_atrium']['status'] == 'outside' and L['heart']['right_atrium']['z'] == -3.5
    assert L['heart']['left_ventricle']['status'] == 'within'
    assert L['body']['thigh_left']['status'] == 'descriptive' and L['body']['feet']['status'] == 'none'
    assert all(row['why'] for part in L['heart'].values() for row in part['rows'])
    # one EEG statistic chosen: only that statistic lights the brain
    only = anatomy.lighting(m, [], eeg_metric='alpha_rel')
    assert only['brain']['precentral_l']['rows'][0]['metric_id'] == 'alpha_rel'
    assert anatomy.lighting(m, [], eeg_metric='beta_rel')['brain'] == {}


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('NEUROBUDDY_AI_API_URL', raising=False)
    sys.modules.pop('backend.app', None)
    client = TestClient(importlib.import_module('backend.app').app)
    monkeypatch.setattr(segmenters, 'MODEL_DIR', tmp_path / 'models')
    return client


def test_routes_build_and_serve_the_scenes(cli, tmp_path, monkeypatch):
    _fake_archive(tmp_path)
    assert cli.get('/api/v3/imaging/anatomy?start=false').json()['ready'] is False
    assert cli.get('/api/v3/imaging/anatomy/brain').status_code == 409
    monkeypatch.setattr(anatomy, '_download', lambda name: anatomy.model_dir() / name)   # SYNTHETIC files already there
    anatomy.build_all()
    assert cli.get('/api/v3/imaging/anatomy?start=false').json()['ready'] is True
    assert [p['key'] for p in cli.get('/api/v3/imaging/anatomy/heart').json()['parts']] == ['right_atrium']
    brain = cli.get('/api/v3/imaging/anatomy/brain').json()
    mesh = cli.get('/api/v3/imaging/anatomy/brain/mesh')
    assert mesh.status_code == 200 and len(mesh.content) == brain['offsets']['indices'] + brain['indices'] * 4
    assert cli.get('/api/v3/imaging/anatomy/lungs').status_code == 404
    t = cli.post('/api/v3/teams', json={'name': 'Imaging team'}).json()
    a = cli.post('/api/v3/athletes', json={'team_id': t['id'], 'name': 'Img'}).json()
    m = cli.get(f'/api/v3/imaging/athletes/{a["id"]}/map?eeg_metric=nonsense').json()
    assert set(m['anatomy']) >= {'brain', 'heart', 'body', 'notes'} and m['anatomy']['eeg_metric'] == ''
