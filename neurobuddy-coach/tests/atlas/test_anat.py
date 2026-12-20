"""ANAT-002 / ANAT-004 additions to the 3D Analysis Buddy (owner 2026-12-19): the switch (off = nothing installed), the
evidence-state known answers, the label map and sensor catalogue against the Human Atlas regions, the CT result-file
checks on the SYNTHETIC fixture, and the routes."""
import copy
import csv
import importlib
import io
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.atlas import anat, body_map, human_atlas

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / 'backend' / 'atlas' / 'fixtures' / 'ct_benchmark' / 'synthetic_result.json'


def _client(tmp_path, monkeypatch, on):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('NEUROBUDDY_AI_API_URL', raising=False)
    monkeypatch.delenv('NEUROBUDDY_AI_PROVIDER', raising=False)
    if on:
        monkeypatch.setenv('ATLAS_ANAT004', '1')
    else:
        monkeypatch.delenv('ATLAS_ANAT004', raising=False)
    sys.modules.pop('backend.app', None)
    return TestClient(importlib.import_module('backend.app').app)


def _athlete(cli):
    t = cli.post('/api/v3/teams', json={'name': 'ANAT team'}).json()
    return cli.post('/api/v3/athletes', json={'team_id': t['id'], 'name': 'Athlete A'}).json()


# ------------------------------------------------------------------ evidence states (known answers)
@pytest.mark.parametrize('kind, n, want', [
    ('measured', 3, 'measured'), ('self-reported', 2, 'measured'), ('measured-derived', 5, 'derived'),
    ('video-derived', 2, 'derived'), ('simulated', 4, 'simulated'), ('something-new', 3, 'derived'), (None, 3, 'derived'),
    ('measured', 1, 'missing'), ('measured', 0, 'missing'), ('measured', None, 'measured'), ('measured', 'x', 'measured'),
])
def test_state_of_known_answers(kind, n, want):
    assert anat.state_of(kind, n) == want


def test_evidence_states_newest_comparison_wins_and_references_are_skipped():
    def rep(date, role, kind, n=3):
        return {'pipeline_id': 'P03', 'module_id': 'emg', 'role': role, 'measurement_date': date,
                'evidence': [{'metric_id': 'emg.rms_mv', 'kind': kind, 'baseline_n': n}]}
    got = anat.evidence_states([rep('2026-12-02', 'comparison', 'self-reported'), rep('2026-12-01', 'comparison', 'measured', 1),
                                rep('2026-12-03', 'baseline', 'simulated')], body_map._metric_key)
    assert got == {'P03/emg|emg.rms_mv': {'state': 'measured', 'kind': 'self-reported', 'reported': True}}


# ------------------------------------------------------------------ static catalogues match the body
def test_label_map_regions_exist_on_the_body():
    regions = human_atlas.regions()
    rows = anat.label_map()['rows']
    assert anat.label_map()['version'] == '0.1.0' and len(rows) == 164
    for r in rows.values():
        assert r['match'] in ('exact', 'part-of-region', 'coarser', 'none')
        assert r['side'] in ('left', 'right', 'mid')
        assert (r['body_region'] == '') == (r['match'] == 'none'), r
        if r['body_region']:
            assert r['body_region'] in regions, r
    assert rows['liver']['body_region'] == 'liver' and rows['kidney_left']['body_region'] == 'kidney_l'
    assert rows['femur_right']['body_region'] == 'femur_r'
    for bad in ('liver_tumor', 'lung_covid_infiltrate', 'intracerebral_hemorrhage', 'hip_implant'):
        assert bad not in rows                     # pathology labels are not body parts


def test_sensor_catalogue_regions_exist_and_unknown_regions_say_so():
    cat = anat.sensors()
    regions = human_atlas.regions()
    assert cat['status'] == 'transcribed_unchecked'
    for region, muscles in cat['regions'].items():
        assert region in regions
        assert all(m in cat['muscles'] for m in muscles)
    q = anat.sensor_site('quads_l')
    assert q['has_sensor'] and {'rectus_femoris', 'vastus_lateralis'} <= {m['id'] for m in q['muscles']}
    assert anat.sensor_site('liver')['has_sensor'] is False


# ------------------------------------------------------------------ CT result files
def test_synthetic_fixture_is_accepted_and_labelled():
    doc = json.loads(FIXTURE.read_text())
    assert doc['synthetic'] is True and 'SYNTHETIC' in doc['dataset']['name']
    assert anat.check_result(doc) == []


@pytest.mark.parametrize('break_it, expect', [
    (lambda d: d.pop('models'), "'models' is a required property"),
    (lambda d: d.update(status='great'), 'status'),
    (lambda d: d.update(extra=1), 'Additional properties'),
    (lambda d: d.update(label_map_version='2.0.0'), 'does not match the Atlas copy'),
    (lambda d: d['structures'][0].update(ts_label='not_a_structure'), 'not in the label map'),
    (lambda d: d['structures'][0]['results'].update(other=d['structures'][0]['results']['totalseg']), 'unknown model'),
    (lambda d: d['structures'][0]['results']['totalseg']['dice'].update(median=1.5), 'greater than the maximum'),
    (lambda d: d.update(status='blocked'), 'blocked'),
])
def test_bad_result_files_are_refused(break_it, expect):
    doc = json.loads(FIXTURE.read_text())
    break_it(doc)
    problems = anat.check_result(doc)
    assert problems and any(expect in p for p in problems), problems


def test_latest_result_reads_newest_good_file_and_lists_refused(tmp_path):
    assert anat.latest_result(tmp_path)['status'] == 'none'
    folder = anat.result_dir(tmp_path); folder.mkdir()
    doc = json.loads(FIXTURE.read_text())
    (folder / 'a.json').write_text(json.dumps(doc))
    newer = copy.deepcopy(doc); newer.update(run_date='2026-12-20', run_id='newer')
    (folder / 'b.json').write_text(json.dumps(newer))
    (folder / 'c.json').write_text('{not json')
    out = anat.latest_result(tmp_path)
    assert out['run_id'] == 'newer' and out['file'] == 'b.json' and out['note'] == anat.CT_NOTE
    assert [r['file'] for r in out['refused']] == ['c.json']
    liver = next(s for s in out['structures'] if s['ts_label'] == 'liver')
    assert liver['body_region'] == 'liver' and liver['match'] == 'exact'


# ------------------------------------------------------------------ routes and the switch
ROUTES = ['/api/v3/body3d/anat/status', '/api/v3/body3d/ct-benchmark', '/api/v3/body3d/sensors/quads_l']


def test_switch_off_installs_nothing(tmp_path, monkeypatch):
    cli = _client(tmp_path, monkeypatch, on=False)
    a = _athlete(cli)
    for url in ROUTES + [f'/api/v3/body3d/athletes/{a["id"]}/scan', f'/api/v3/body3d/athletes/{a["id"]}/evidence-states']:
        assert cli.get(url).status_code == 404, url
    assert cli.get(f'/api/v3/body3d/athletes/{a["id"]}').status_code == 200     # the existing 3D body is untouched


def test_switch_on_routes(tmp_path, monkeypatch):
    cli = _client(tmp_path, monkeypatch, on=True)
    a = _athlete(cli)
    s = cli.get('/api/v3/body3d/anat/status').json()
    assert s['enabled'] and set(s['states']) == {'measured', 'derived', 'simulated', 'missing'} and s['min_baselines'] == 2
    scan = cli.get(f'/api/v3/body3d/athletes/{a["id"]}/scan').json()
    assert scan['status'] == 'none' and 'reference adult body' in scan['text']
    assert cli.get('/api/v3/body3d/athletes/nobody/scan').status_code == 404
    assert cli.get(f'/api/v3/body3d/athletes/{a["id"]}/evidence-states').json()['metrics'] == {}
    assert cli.get('/api/v3/body3d/sensors/quads_l').json()['has_sensor'] is True
    assert cli.get('/api/v3/body3d/sensors/not_a_region').status_code == 404
    assert cli.get('/api/v3/body3d/ct-benchmark').json()['status'] == 'none'
    folder = tmp_path / 'db' / 'atlas' / 'ct_benchmark'; folder.mkdir(parents=True)
    (folder / 'synthetic.json').write_text(FIXTURE.read_text())
    ct = cli.get('/api/v3/body3d/ct-benchmark').json()
    assert ct['synthetic'] is True and ct['status'] == 'smoke_test' and len(ct['structures']) == 2


def test_front_end_hooks_are_additive():
    idx = (ROOT / 'Index.html').read_text()
    assert idx.index('v2/body3d.js') < idx.index('v2/anat.js')
    b = (ROOT / 'v2' / 'body3d.js').read_text()
    assert "window.AtlasBody3D = {open, openWindow, LAYERS, state: st};" in b
    assert "new CustomEvent('atlas-body3d'" in b
    assert "window.AtlasAnat?.overlay?.(svg, regionScreen);" in b and 'line.dataset.metric = g.metric;' in b
    js = (ROOT / 'v2' / 'anat.js').read_text()
    assert '/body3d/anat/status' in js and 'A.enabled = false' in js
    # evidence marks on the body use the legend's colours (owner 2026-12-19 22:59Z)
    css = (ROOT / 'v2' / 'anat.css').read_text()
    for state, colour in (('measured', '#4fc3a1'), ('derived', '#8fb4ff'), ('simulated', '#e0a84c'), ('missing', '#9aa3b2')):
        assert f"{state}: {{c: '{colour}'" in js and f'.an-{state} {{ color: {colour};' in css
    assert 'A.overlay = (svg, regionScreen)' in js and "localStorage.getItem(MARKS_KEY) !== 'off'" in js
    assert "el('circle'" not in js and 'byRegion' not in js        # owner 2026-12-20: no letters or rings, lines only
    for banned in ('<img', '<canvas', '.nii', 'dicom'):
        assert banned not in js.lower()            # numbers only: no scans or masks are drawn
