"""3D brain in the Neuro-Buddy EEG workspace: one brain per EEG test (Sleep / Wakefulness), what lights up, the EEG rows
by electrode, and the scene builder (SYNTHETIC meshes and SYNTHETIC EEG rows)."""
import gzip
import importlib
import io
import json
import sys
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.atlas import anatomy, eeg_map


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
        'FMA4\tskin\tFJ4\n', encoding='utf-8')
    return d


def test_scene_builder_claims_each_element_once_and_converts_the_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(anatomy, 'MODEL_DIR', tmp_path / 'models')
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


def test_download_is_refused_when_the_checksum_differs(tmp_path, monkeypatch):
    monkeypatch.setattr(anatomy, 'MODEL_DIR', tmp_path / 'models')
    monkeypatch.setitem(anatomy.FILES, 'partof_element_parts.txt', ('0' * 64, 5))

    class Fake(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(anatomy.urllib.request, 'urlopen', lambda *a, **k: Fake(b'hello'))
    with pytest.raises(RuntimeError, match='checksum'):
        anatomy._download('partof_element_parts.txt')
    assert not (anatomy.model_dir() / 'partof_element_parts.txt').exists()


def _eeg(task, rows, role='comparison', rid=None):
    return {'report_id': rid or f'eeg-{task}', 'pipeline_id': 'P02', 'module_id': 'eeg', 'submodule': task, 'role': role,
            'title': f'EEG longitudinal comparison ({task})', 'created_at': '2026-12-13T00:00:00Z', 'evidence': rows}


def _ch(ch, stat, z, flag):
    return {'metric_id': f'eeg.shared.channel.{ch}.{stat}', 'value': 0.3, 'z': z, 'flag': flag, 'synthetic': True}


def test_one_brain_per_eeg_test_under_sleep_or_wakefulness():
    reports = [
        _eeg('oddball', [_ch('C3', 'alpha_rel', 3.4, 'above_personal_range'), _ch('O2', 'alpha_rel', 0.5, 'within_range_higher')]),
        _eeg('sleep', [_ch('Fpz', 'delta_rel', -3.1, 'below_personal_range')]),
        _eeg('motor', [_ch('C4', 'beta_rel', 1.0, 'within_range_higher')]),
        _eeg(None, [], role='descriptive', rid='eeg-single'),                     # no Test Type: unspecified
        {'report_id': 'q', 'pipeline_id': 'P06', 'module_id': 'checkin', 'evidence': [{'metric_id': 'brums.tension', 'value': 4}]},
    ]
    B = anatomy.brains(reports)
    sleep, wake = B['states']['sleep']['brains'], B['states']['wake']['brains']
    assert [b['test'] for b in sleep] == ['sleep'] and [b['test'] for b in wake] == ['oddball', 'motor', 'unspecified']
    assert [b['label'] for b in wake][1] == 'Motor imagery'
    assert sleep[0]['lit'] == ['frontal_l', 'frontal_r']                      # Fpz sits over both frontal lobes
    odd = wake[0]
    assert set(odd['lit']) == {'precentral_l', 'postcentral_l', 'occipital_r'} and odd['stats'] == ['alpha_rel']
    assert odd['default_stat'] == ''                                    # its usual band (alpha_relative) is not there
    rel = anatomy.brains([_eeg('motor', [_ch('C3', 'beta_relative', -4.0, 'below_personal_range'),
                                          _ch('O1', 'kurtosis', 5.0, 'above_personal_range')])])['states']['wake']['brains'][0]
    assert rel['default_stat'] == 'beta_relative' and rel['lit'] == ['postcentral_l', 'precentral_l']   # opens on beta
    lit = anatomy.light_electrodes(odd['electrodes'])
    assert lit['precentral_l']['status'] == 'outside' and lit['precentral_l']['z'] == 3.4
    assert lit['occipital_r']['status'] == 'within' and 'frontal_l' not in lit   # nothing measured there: nothing lit
    assert anatomy.light_electrodes(odd['electrodes'], 'beta_rel') == {}          # one statistic chosen: only that one
    assert wake[2]['message'] == anatomy.SINGLE and wake[2]['lit'] == []       # single recording: nothing to compare
    assert 'structure' not in B                                              # MRI volumes removed (owner)


def test_empty_states_say_so_and_sleep_study_is_listed_not_drawn():
    study = {'report_id': 's', 'pipeline_id': 'P05', 'module_id': 'sleep_study', 'title': 'Sleep study', 'evidence': [
        {'metric_id': 'eeg.spindle_density_n2', 'value': 2.1, 'z': 3.2, 'flag': 'above_personal_range'},
        {'metric_id': 'psg.tst_min', 'value': 420}]}
    B = anatomy.brains([study])
    assert B['states']['sleep']['brains'] == [] and 'No sleep EEG' in B['states']['sleep']['empty']
    assert B['states']['wake']['brains'] == [] and 'No awake EEG' in B['states']['wake']['empty']
    extra = B['states']['sleep']['extra'][0]
    assert [r['metric_id'] for r in extra['rows']] == ['eeg.spindle_density_n2'] and 'one reference channel' in extra['note']


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('NEUROBUDDY_AI_API_URL', raising=False)
    sys.modules.pop('backend.app', None)
    client = TestClient(importlib.import_module('backend.app').app)
    monkeypatch.setattr(anatomy, 'MODEL_DIR', tmp_path / 'models')
    return client


def test_routes_build_and_serve_the_scenes(cli, tmp_path, monkeypatch):
    _fake_archive(tmp_path)
    assert cli.get('/api/v3/brain3d/anatomy?start=false').json()['ready'] is False
    assert cli.get('/api/v3/brain3d/anatomy/brain').status_code == 409
    monkeypatch.setattr(anatomy, '_download', lambda name: anatomy.model_dir() / name)   # SYNTHETIC files already there
    anatomy.build_all()
    assert cli.get('/api/v3/brain3d/anatomy?start=false').json()['ready'] is True
    assert cli.get('/api/v3/brain3d/anatomy/heart').status_code == 404                    # owner: just the brain
    brain = cli.get('/api/v3/brain3d/anatomy/brain').json()
    mesh = cli.get('/api/v3/brain3d/anatomy/brain/mesh')
    assert mesh.status_code == 200 and len(mesh.content) == brain['offsets']['indices'] + brain['indices'] * 4
    assert cli.get('/api/v3/brain3d/anatomy/lungs').status_code == 404
    t = cli.post('/api/v3/teams', json={'name': 'Brain team'}).json()
    a = cli.post('/api/v3/athletes', json={'team_id': t['id'], 'name': 'Brain'}).json()
    m = cli.get(f'/api/v3/brain3d/athletes/{a["id"]}').json()
    assert set(m['anatomy']['states']) == {'sleep', 'wake'} and m['anatomy']['states']['wake']['brains'] == []
    assert m['athlete']['name'] == 'Brain' and 'not a diagnosis' in m['not_diagnostic']
    # The Imaging tab, its scans, body map and research outlines are gone (owner 2026-12-13)
    for gone in ('/api/v3/imaging/options', f'/api/v3/imaging/athletes/{a["id"]}/map', '/api/v3/imaging/anatomy'):
        assert cli.get(gone).status_code == 404, gone


def test_eeg_rows_by_electrode_keep_the_reports_own_flags():
    rows = [
        {'metric_id': 'eeg.shared.channel.EEG Fz-Ref.alpha_rel', 'value': 0.3, 'z': 3.4, 'flag': 'above_personal_range'},
        {'metric_id': 'eeg.shared.channel.Oz.alpha_rel', 'value': 0.2, 'z': 0.5, 'flag': 'within_range_higher'},
        {'metric_id': 'eeg.shared.channel.Oz.alpha_rel', 'value': 0.2, 'z': 0.5, 'flag': 'within_range_higher'},   # repeated
        {'metric_id': 'eeg.shared.channel.Oz.theta_rel', 'value': float('nan'), 'z': None, 'flag': 'descriptive'},
        {'metric_id': 'eeg.shared.quality.Oz.bad_pct', 'value': 1, 'z': 9, 'flag': 'above_personal_range'},
        {'metric_id': 'hr.hrr60_bpm', 'value': 30, 'z': -1, 'flag': 'within_range_lower'},
    ]
    el = {e['name']: e for e in eeg_map.electrodes({'report_id': 'r1', 'pipeline_id': 'P02', 'module_id': 'eeg', 'evidence': rows})}
    assert set(el) == {'FZ', 'OZ'}                                              # quality and heart rows are not brain measures
    assert el['FZ']['raw'] == 'EEG Fz-Ref' and el['FZ']['metrics']['alpha_rel']['status'] == 'outside'
    assert el['OZ']['metrics']['alpha_rel']['status'] == 'within' and el['OZ']['metrics']['alpha_rel']['z'] == 0.5
    assert el['OZ']['metrics']['theta_rel']['value'] is None and el['OZ']['metrics']['theta_rel']['status'] == 'descriptive'


@pytest.mark.parametrize('raw, key', [('EEG Fp1-Ref', 'FP1'), ('TP9', 'TP9'), ('Fz-Cz', 'FZ'), ('eeg_c3', 'C3'), ('O2/A1', 'O2')])
def test_electrode_names_are_normalised(raw, key):
    assert eeg_map.channel_key(raw) == key
