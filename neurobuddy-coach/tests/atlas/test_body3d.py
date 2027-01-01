"""3D Body tab (owner 2026-12-14): where each pipeline's rows are drawn, the statistical layers (known answers), the
Human Atlas region mapping and model serving, the scene decimation, the API on the SYNTHETIC biosignal fixtures and the
front end. The body is Biomedical Buddy's model (Human Atlas, MIT + BodyParts3D CC BY 4.0, owner 2026-12-14 03:05Z)."""
import re
from pathlib import Path

import numpy as np
import pytest

from backend.atlas import anatomy, body_map, human_atlas

from test_atlas_api import cli, wait  # noqa: F401
from test_biosignals import _athlete, _run, _shelf

ROOT = Path(__file__).resolve().parents[2]


def rep(pid, mod, rows, date='2026-12-01', role='comparison', rid='r1', sub=None):
    return {'report_id': rid, 'pipeline_id': pid, 'module_id': mod, 'submodule': sub, 'role': role, 'title': f'{pid} {mod}',
            'measurement_date': date, 'created_at': date + 'T08:00:00', 'evidence': rows}


def row(mid, z=None, flag=None, value=1.0, date='2026-12-01', protocol=None, n=3, quality='valid', label=None):
    return {'metric_id': mid, 'label': label or mid, 'value': value, 'z': z, 'flag': flag or ('within_range_higher' if z is not None else 'descriptive'),
            'baseline': 1.0, 'baseline_low': 0.5, 'baseline_high': 1.5, 'baseline_n': n, 'date': date, 'protocol': protocol,
            'quality': quality, 'synthetic': True}


@pytest.mark.parametrize('pid, mod, mid, protocol, parts', [
    ('P03', 'emg', 'emg.rms_left_mv', 'vastus_lateralis_squat', ['quads_l']),
    ('P03', 'emg', 'emg.rms_right_mv', 'biceps_femoris_nordic', ['hams_r']),
    ('P03', 'emg', 'emg.mdf_right_hz', 'gastrocnemius_calf_raise', ['leg_r']),
    ('P03', 'emg', 'emg.si_rms_pct', 'vastus_lateralis_squat', ['quads_l', 'quads_r']),
    ('P03', 'emg', 'emg.rms_mv', 'adductor_longus_squeeze', ['adductors_l', 'adductors_r']),
    ('P09', 'injury_screen', 'scr.nordic_left_n', None, ['hams_l']),
    ('P09', 'injury_screen', 'scr.hip_add_n', None, ['adductors_l', 'adductors_r']),
    ('P09', 'injury_screen', 'scr.hop_right_cm', None, ['leg_r', 'knee_r']),
    ('P06', 'eda', 'eda.scl_us', None, ['hand_l', 'hand_r']),
    ('P01', 'ppg', 'ppg.pulse_rate_bpm', None, ['heart']),
    ('P01', 'breathing', 'resp.rate_brpm', None, ['lung_l', 'lung_r', 'diaphragm']),
    ('P01', 'hrv', 'hrv.rmssd_ms', None, ['heart']),
    ('P01', 'biomarkers', 'bio.cortisol.ug_dl.lab', None, ['adrenal_l', 'adrenal_r']),
    ('P05', 'recovery_blood', 'blood.bun', None, ['kidney_l', 'kidney_r']),
    ('P04', 'sprint', 'sprint.knee_flex_contact_deg', None, ['knee_l', 'knee_r']),
    ('P04', 'strength', 'strength.e1rm_epley_kg', 'bench_press', ['arm_l', 'arm_r', 'forearm_l', 'forearm_r', 'chest_l', 'chest_r']),
    ('P04', 'strength', 'strength.e1rm_epley_kg', 'back_squat', ['quads_l', 'quads_r', 'hip_l', 'hip_r']),
    ('P07', 'intake', 'body.mass_kg', None, ['skin']),
    ('P07', 'intake', 'diet.energy_kcal', None, ['stomach']),
    ('P10', 'ai_analysis', 'ai.anything', None, []),
])
def test_each_result_is_drawn_where_it_belongs(pid, mod, mid, protocol, parts):
    got, why = body_map.rows_regions(row(mid, protocol=protocol), rep(pid, mod, []))
    assert got == parts
    assert (why in body_map.WHY) == bool(parts)


def test_eeg_channels_are_drawn_on_the_lobe_under_the_electrode():
    got, why = body_map.rows_regions(row('eeg.shared.channel.EEG C3-Ref.alpha_relative'), rep('P02', 'eeg', []))
    assert got == ['precentral_l', 'postcentral_l'] and why == 'brain_eeg'
    whole, _ = body_map.rows_regions(row('eeg.shared.summary.alpha'), rep('P02', 'eeg', []))
    assert set(whole) == set(body_map.BRAIN)


def test_eeg_on_the_body_is_the_usual_band_per_electrode():
    alpha, delta = 'eeg.shared.channel.EEG O1.alpha_relative', 'eeg.shared.channel.EEG O1.delta_relative'
    assert body_map.eeg_shown(row(alpha), rep('P02', 'eeg', [])) is True                    # resting: alpha
    assert body_map.eeg_shown(row(delta), rep('P02', 'eeg', [])) is False
    assert body_map.eeg_shown(row(delta), rep('P02', 'eeg', [], sub='sleep')) is True       # sleep: delta
    assert body_map.eeg_shown(row('eeg.shared.quality.EEG O1.flat'), rep('P02', 'eeg', [])) is False
    assert body_map.eeg_shown(row('emg.rms_right_mv'), rep('P03', 'emg', [])) is True
    B = body_map.build([rep('P02', 'eeg', [row(alpha, z=-4.0, flag='below_personal_range'), row(delta, z=5.0)])])
    assert [m['label'] for m in B['metrics'].values()] == ['EEG O1: alpha relative power (%)'] and B['eeg_hidden'] == 1


def test_every_rule_names_a_real_part_of_the_body():
    parts = set(human_atlas.regions())
    for p, m, rx, names, why in body_map.RULES:
        assert why in body_map.WHY
        for n in names:
            if not n.startswith('@'):
                assert set(body_map.expand([n])) <= parts, n
    assert {'quads_l', 'hams_r', 'adductors_l'} <= parts and 'thigh_l' not in parts


def test_regions_resolve_to_the_models_parts_by_concept_and_system():
    """SYNTHETIC miniature of atlas.json: a concept lists its elements; a region takes only parts of its systems, and a
    part claimed by an earlier region is not drawn twice."""
    parts = [{'id': 'A', 'system': 'cardiac'}, {'id': 'B', 'system': 'arterial'}, {'id': 'C', 'system': 'muscular'},
             {'id': 'D', 'system': 'muscular'}, {'id': 'E', 'system': 'integumentary'}]
    concepts = [{'name': 'Heart', 'elements': ['A', 'B']}, {'name': 'vastus lateralis', 'elements': ['C']},
                {'name': 'rectus femoris', 'elements': ['C', 'D']}, {'name': 'skin', 'elements': ['E']}]
    saved = human_atlas.REGIONS
    try:
        human_atlas.REGIONS = [('heart', 'Heart', 'organ', ['heart'], {'cardiac'}),
                               ('quads_l', 'Left quadriceps', 'muscle', ['vastus lateralis', 'rectus femoris'], {'muscular'}),
                               ('quads_r', 'Right quadriceps', 'muscle', ['rectus femoris', 'no such muscle'], {'muscular'}),
                               ('skin', 'Skin', 'skin', ['skin'], None)]
        got, missing = human_atlas.resolve({'parts': parts, 'concepts': concepts})
    finally:
        human_atlas.REGIONS = saved
    assert got == {'heart': [0], 'quads_l': [2, 3], 'skin': [4]}          # B is arterial; quads_r finds nothing left
    assert missing == ['no such muscle']


def test_model_files_are_pinned_and_served_only_when_complete(cli, tmp_path):
    assert set(human_atlas.FILES) == {'atlas.json'} | {f'body-{i}.bin.gz' for i in range(15)}
    for name, (repo_path, sha, size) in human_atlas.FILES.items():
        assert repo_path.startswith('public/models/') and len(sha) == 64 and size > 0
    assert human_atlas.COMMIT == '1c38bf35c254a891200d3cedecfd57abebe83d8d'
    assert 'MIT' in human_atlas.ATTRIBUTION and 'CC BY 4.0' in human_atlas.ATTRIBUTION
    assert cli.get('/api/v3/body3d/model/../../secret').status_code == 404
    assert cli.get('/api/v3/body3d/model/other.bin').status_code == 404
    s = cli.get('/api/v3/body3d/model?start=false').json()
    assert {'ready', 'building', 'progress', 'download_mb'} <= set(s)
    if not s['ready']:
        assert cli.get('/api/v3/body3d/model/atlas.json').status_code == 409


def test_trend_known_answers():
    s = [{'date': f'2026-11-{d:02d}', 'value': v, 'z': v / 2} for d, v in zip((1, 8, 15, 22, 29), (1, 2, 3, 4, 5))]
    t = body_map.trend(s)
    assert t['direction'] == 'rising' and t['tau'] == 1.0 and t['p'] == pytest.approx(0.0167, abs=1e-4)   # exact, n = 5
    assert t['slope_per_30d'] == pytest.approx(30 / 7, abs=1e-4)            # 1 unit a week
    assert t['slope_sd_30d'] == pytest.approx(30 / 14, abs=1e-3)            # z rises half as fast
    assert body_map.trend(s[:4])['direction'] == 'too_few'                   # n = 4 can never reach p < 0.05
    flat = [{'date': f'2026-11-{d:02d}', 'value': v} for d, v in zip((1, 8, 15, 22, 29), (3, 1, 4, 1, 5))]
    assert body_map.trend(flat)['direction'] == 'steady'
    down = body_map.trend([{**x, 'value': -x['value'], 'z': None} for x in s])
    assert down['direction'] == 'falling' and down['slope_sd_30d'] is None   # no z, no slope in SD


def test_change_symmetry_and_side_pairs():
    assert body_map.change_sd([{'z': 1.0}, {'z': -2.5}]) == pytest.approx(-3.5)
    assert body_map.change_sd([{'z': 1.0}]) is None and body_map.change_sd([{'z': None}, {'z': 1}]) is None
    assert body_map.symmetry(110, 90) == pytest.approx(20.0) and body_map.symmetry(90, 110) == pytest.approx(-20.0)
    assert body_map.symmetry(-1, 2) is None and body_map.symmetry(None, 2) is None   # slopes and signed values: no index
    assert body_map._side_pair('emg.rms_left_mv') == ('emg.rms_{side}_mv', 'left')
    assert body_map._side_pair('scr.hop_right_cm') == ('scr.hop_{side}_cm', 'right') and body_map._side_pair('emg.si_rms_pct') is None


def test_frames_layers_and_cross_pipeline_links():
    reports = [
        rep('P03', 'emg', [row('emg.rms_left_mv', 0.2, value=0.30, date='2026-11-20', protocol='vastus_lateralis_squat', label='RMS amplitude (left)'),
                           row('emg.rms_right_mv', 0.5, value=0.29, date='2026-11-20', protocol='vastus_lateralis_squat')],
            date='2026-11-20', rid='e1'),
        rep('P03', 'emg', [row('emg.rms_left_mv', 0.1, value=0.30, protocol='vastus_lateralis_squat', label='RMS amplitude (left)'),
                           row('emg.rms_right_mv', -4.2, 'below_personal_range', value=0.20, protocol='vastus_lateralis_squat')], rid='e2'),
        rep('P06', 'eda', [row('eda.scr_per_min', 5.0, 'above_personal_range', value=4.0, date='2026-11-27', quality='limited')],
            date='2026-11-27', rid='d1'),
        rep('P01', 'ppg', [row('ppg.pulse_rate_bpm', 3.5, 'above_personal_range', value=70, date='2026-10-01')], date='2026-10-01', rid='p1'),
        rep('P05', 'sleep', [row('sleep.total_sleep_h', value=7)], role='baseline', date='2026-11-30', rid='s1'),
    ]
    B = body_map.build(reports)
    assert B['dates'] == ['2026-10-01', '2026-11-20', '2026-11-27', '2026-11-30', '2026-12-01']
    f = B['frames'][-1]
    q = f['regions']['quads_r']
    assert q['z']['status'] == 'outside' and q['z']['z'] == -4.2
    assert q['change']['value'] == pytest.approx(-4.7)                       # z -4.2 now, 0.5 the session before
    assert q['asym']['si_pct'] == pytest.approx(100 * (0.30 - 0.20) / 0.25) and q['asym']['label'] == 'RMS amplitude'
    assert f['regions']['hand_l']['coverage'] == {'min_baselines': 3, 'limited': True}
    # EMG (1 Dec) and EDA (27 Nov) flagged within 7 days: linked. PPG flagged on 1 Oct: too old, not linked.
    assert [(l['a'], l['b'], sorted(l['pipelines'])) for l in f['links']] == [('hand_l', 'quads_r', ['P03', 'P06'])]
    assert f['single_parts'] == sorted(body_map.BRAIN)                # the sleep diary: data, no comparison yet
    early = B['frames'][1]                                                   # 20 Nov: only the first EMG session
    assert early['regions']['quads_r']['z']['z'] == 0.5 and early['regions']['quads_r']['change'] is None
    assert 'hand_l' not in early['regions'] and early['links'] == []
    assert B['synthetic'] is True and B['metrics']['P03/emg|emg.rms_right_mv']['parts'] == ['quads_r']


@pytest.mark.parametrize('mid, organs', [          # blood marker -> organs it may be related to (owner 03:59Z)
    ('bio.c_reactive_protein.mg_l.lab', {'liver'}),
    ('bio.hs_crp.mg_l.lab', {'liver'}),
    ('inj.crp', {'liver'}),
    ('bio.ferritin.ng_ml.lab', {'liver', 'spleen', 'sternum', 'spine', 'hip_l', 'hip_r', 'femur_l', 'femur_r'}),
    ('inj.hb', {'sternum', 'spine', 'hip_l', 'hip_r', 'femur_l', 'femur_r', 'kidney_l', 'kidney_r', 'spleen'}),
    ('bio.25_oh_vitamin_d.nmol_l.lab', {'skin', 'liver', 'kidney_l', 'kidney_r', 'sternum', 'spine', 'hip_l', 'hip_r', 'femur_l', 'femur_r'}),
    ('blood.cortisol', {'adrenal_l', 'adrenal_r', 'hpa'}),
    ('bio.cortisol_morning.ug_dl.lab', {'adrenal_l', 'adrenal_r', 'hpa'}),
    ('blood.testosterone', {'testes', 'hpa', 'adrenal_l', 'adrenal_r'}),
    ('blood.t_c_ratio', {'testes', 'adrenal_l', 'adrenal_r'}),
    ('blood.bun', {'liver', 'kidney_l', 'kidney_r'}),
    ('blood.ck', set(body_map.GROUPS['muscles'])),
    ('inj.hba1c', set()), ('bio.glucose.mg_dl.lab', set()), ('hrv.rmssd_ms', set()), ('blood.ckmb', set()),
])
def test_blood_markers_link_to_the_organs_they_may_be_related_to(mid, organs):
    links = body_map.organ_links(mid)
    assert set(links) == organs
    assert all(why and 'diagnos' not in why for why in links.values())
    assert set(links) <= set(human_atlas.regions())                        # every organ is a real region of the model


def test_organ_layer_takes_the_worst_linked_marker():
    reports = [rep('P05', 'recovery_blood', [row('blood.crp', 4.1, 'above_personal_range', value=12.0),
                                             row('blood.bun', 1.2, value=18.0), row('blood.cortisol', -0.4, value=14.0)], rid='b1')]
    B = body_map.build(reports)
    f = B['frames'][-1]
    liver = f['organs']['liver']
    assert liver['z']['status'] == 'outside' and liver['z']['z'] == 4.1 and liver['z']['metric'] == 'P05/recovery_blood|blood.crp'
    assert sorted(x['metric'].split('|')[1] for x in liver['markers']) == ['blood.bun', 'blood.crp']
    assert f['organs']['kidney_l']['z']['z'] == 1.2 and f['organs']['hpa']['z']['z'] == -0.4
    assert 'spleen' not in f['organs']
    assert f['regions']['blood']['z']['z'] == 4.1                            # still drawn on the vessels where it is measured
    assert B['metrics']['P05/recovery_blood|blood.crp']['organs'] == {'liver': body_map.organ_links('blood.crp')['liver']}


def test_decimation_keeps_a_valid_smaller_mesh():
    g = np.stack(np.meshgrid(np.arange(30.0), np.arange(30.0), indexing='ij'), -1).reshape(-1, 2)
    v = np.c_[g, np.zeros(len(g))].astype(np.float32)
    f = np.array([(i * 30 + j, i * 30 + j + 1, (i + 1) * 30 + j) for i in range(29) for j in range(29)], np.uint32)
    dv, df = anatomy.decimate(v, f, 3.0)
    assert len(dv) <= 100 and 0 < len(df) < len(f) and df.max() < len(dv)
    assert (df[:, 0] != df[:, 1]).all() and (df[:, 1] != df[:, 2]).all()
    same_v, same_f = anatomy.decimate(v, f, 0)
    assert same_v is v and same_f is f


def test_api_draws_the_synthetic_biosignals_on_the_body(cli):
    ath = _athlete(cli)
    for k in 'ABC':
        _shelf(cli, ath, 'P03', 'emg', 'baseline', f'emg_{k}', 'vastus_lateralis_squat')
        _shelf(cli, ath, 'P01', 'ppg', 'baseline', f'ppg_{k}', 'morning_rest_seated_5min')
    _shelf(cli, ath, 'P03', 'emg', 'testing', 'emg_D', 'vastus_lateralis_squat')
    _shelf(cli, ath, 'P01', 'ppg', 'testing', 'ppg_D', 'morning_rest_seated_5min')
    _run(cli, ath, 'P03', 'emg')
    _run(cli, ath, 'P01', 'ppg')
    B = cli.get(f'/api/v3/body3d/athletes/{ath["id"]}').json()
    f = B['frames'][-1]
    assert f['date'] == '2026-12-01' and B['synthetic'] is True
    assert f['regions']['quads_r']['z']['status'] == 'outside' and f['regions']['quads_r']['z']['z'] < -3
    assert f['regions']['heart']['z']['status'] == 'outside'
    assert {(l['a'], l['b']) for l in f['links']} >= {('heart', 'quads_l')}
    assert B['regions']['quads_l']['group'] == 'muscle' and 'quadriceps' in B['regions']['quads_l']['label']
    assert 'region_parts' in B and 'model' in B and B['eeg'] == []
    assert 'not a diagnosis' in B['not_diagnostic'] and 'never a cause' in B['not_diagnostic'] and 'CC BY 4.0' in B['attribution']
    for m in B['metrics'].values():                                          # references (P09 EMG) are not drawn twice
        assert m['pipeline_id'] != 'P09'
    assert cli.get('/api/v3/body3d/athletes/nobody').status_code == 404
    # pipelines can be switched off: only the remaining pipeline's readings are drawn (owner 2026-12-14 03:53Z)
    assert {(p['id'], p['on'], p['comparisons']) for p in B['pipelines']} >= {('P03', True, 1), ('P01', True, 1)}
    O = cli.get(f'/api/v3/body3d/athletes/{ath["id"]}?off=P01').json()
    assert {m['pipeline_id'] for m in O['metrics'].values()} == {'P03'}
    assert 'heart' not in O['frames'][-1]['regions'] and O['frames'][-1]['regions']['quads_r']['z']['status'] == 'outside'
    assert O['frames'][-1]['links'] == []                                    # no other pipeline left to link with
    assert {(p['id'], p['on']) for p in O['pipelines']} >= {('P03', True), ('P01', False)}
    N = cli.get(f'/api/v3/body3d/athletes/{ath["id"]}?off=p03, P01').json()  # case and spaces don't matter
    assert N['metrics'] == {} and N['frames'] == [] and len(N['pipelines']) == len(B['pipelines'])
    # the 3D brain belongs to the EEG report window (owner 2026-12-13): other reports are refused, unknown or overlong ids are 404
    rid = next(r['report_id'] for r in cli.get('/api/v3/reports?pipeline_id=P03').json()['reports'])
    res = cli.get(f'/api/v3/brain3d/reports/{rid}')
    assert res.status_code == 422 and 'P02 EEG' in res.json()['detail']
    assert cli.get('/api/v3/brain3d/reports/rep-unknown').status_code == 404
    assert cli.get('/api/v3/brain3d/reports/' + 'x' * 121).status_code == 404


def test_front_end_has_its_own_3d_body_tab():
    page = (ROOT / 'Index.html').read_text()
    js = (ROOT / 'v2' / 'body3d.js').read_text()
    atlas = (ROOT / 'v2' / 'atlas.js').read_text()
    assert 'data-buddy="body"' in page and 'id="view-body"' in page and 'type="module" src="v2/body3d.js"' in page
    assert 'href="v2/body3d.css"' in page
    for layer in ('z', 'flags', 'change', 'trend', 'asym', 'coverage'):
        assert f'data-layer="{layer}"' in page and f'{layer}: {{name:' in js
    assert "'./vendor/three-atlas.min.js'" in js and '/v3/body3d/athletes/' in js and "'/api/v3/body3d/model/'" in js
    assert '/v3/brain3d/timeline/' in js and 'class="folder team-folder' in js and 'athlete-folder' in js
    assert 'MIT License' in js and (ROOT / 'v2' / 'vendor' / 'HUMAN_ATLAS_LICENSE').read_text().startswith('MIT License')
    assert 'id="bd-tree"' in page and 'id="bd-eeg"' in page and 'id="bd-systems"' in page
    assert "'body'" in atlas and 'AtlasBody3D' in atlas
    assert 'if (!this.onScreen) return;' in js                                  # no drawing while the tab is hidden
    assert 'eval(' not in js and 'innerHTML = st.data' not in js
    view = page[page.index('id="view-body"'):page.index('id="view-architecture"')]
    assert 'data-view=' not in view                    # Front/Back/Side clashed with the main tabs' data-view: removed
    assert '<dialog class="bd-window" id="bd-window"' in view and 'id="bd-close"' in view and 'id="bd-pipes"' in view
    assert 'showModal()' in js and '?off=' in js and 'data-pipe=' in js
    for peel in ('full', 'skin', 'muscles', 'organs'):                     # strip off skin and muscles down to the organs
        assert f'data-peel="{peel}"' in view and f'{peel}: {{name:' in js
    assert 'data-layer="organs"' in view and 'stripped.has(p.system)' in js


# ------------------------------------------------- "what is happening here" (owner 2026-12-14 04:30Z)
def _liver_B():
    return body_map.build([rep('P05', 'recovery_blood', [row('blood.crp', 4.1, 'above_personal_range', value=12.0, label='CRP'),
                                                         row('blood.bun', 1.2, value=18.0, label='BUN')], rid='b1')])


def test_site_facts_hold_only_what_the_atlas_computed():
    from backend.atlas import body_explain
    facts = body_explain.site_facts(_liver_B(), 'liver')
    assert facts['site'] and facts['synthetic'] is True and facts['date'] == '2026-12-01'
    m = {x['marker']: x for x in facts['related_blood_markers']}
    assert set(m) == {'CRP', 'BUN'}
    assert m['CRP']['flag'] is True and m['CRP']['value'] == 12.0 and m['CRP']['usual_value'] == 1.0
    assert m['CRP']['where_it_sits'].startswith('far outside the usual range') and m['CRP']['where_it_sits'].endswith('above')
    assert m['BUN']['flag'] is False and m['BUN']['where_it_sits'] == 'close to the usual value'
    assert facts['related_blood_markers'][0]['marker'] == 'CRP'                 # flagged first
    assert body_explain.site_facts(_liver_B(), 'no_such_site') is None
    text = body_explain.describe(facts)
    assert 'may be related to' in text and 'CRP' in text and 'diagnos' not in text.lower()
    empty = body_explain.site_facts(_liver_B(), 'spleen')
    assert empty['results'] == [] and empty['related_blood_markers'] == []
    assert body_explain.describe(empty).startswith('No recording in the Atlas measures')


def _fake(answer, seen):
    def call(system, messages, schema, max_tokens):
        seen.append((system, messages, schema))
        return {'data': answer, 'model': 'claude-opus-5-5'}
    return call


GOOD = {'headline': 'CRP is far above its usual level, which may be related to hard training.',
        'what_it_is': 'The liver makes proteins and clears waste from the blood.',
        'what_the_recordings_show': ['CRP was 12.0 against a usual 1.0: far outside the usual range.', 'BUN was 18.0, inside the usual range.'],
        'what_it_may_mean': 'These are SYNTHETIC demo data. A high CRP may be related to the liver responding to inflammation after hard sessions.',
        'what_to_check_next': 'Re-test after 48 hours of easy training.'}


def test_claude_explains_the_site_with_the_plain_english_prompt_and_checks(tmp_path):
    from backend.atlas import body_explain
    facts, seen = body_explain.site_facts(_liver_B(), 'liver'), []
    out = body_explain.explain(facts, tmp_path, call=_fake(GOOD, seen))
    system, messages, schema = seen[0]
    assert 'plain English' in system[0]['text'] and 'SYNTHETIC demo' not in system[0]['text'] and system[0]['cache_control'] == {'type': 'ephemeral'}
    assert schema is body_explain.SCHEMA and '"site"' in messages[0]['content'] and 'CRP' in messages[0]['content']
    assert out['cached'] is False and out['number_check'] == [] and out['wording_check'] == []
    assert out['explanation']['headline'] == GOOD['headline'] and out['model'] == 'claude-opus-5-5'
    again = body_explain.explain(facts, tmp_path, call=_fake(GOOD, seen))        # same facts: served from disk, no new call
    assert again['cached'] is True and len(seen) == 1
    bad = dict(GOOD, what_it_may_mean='CRP sits at z = 4.1, 7.5 times higher; this suggests a diagnosis of hepatitis.')
    out = body_explain.explain(facts, tmp_path / 'b', call=_fake(bad, []))
    assert '7.5' in out['number_check']                                          # a number Claude computed itself
    assert 'diagnos' in out['wording_check']
    assert 'z = 4.1' not in out['explanation']['what_it_may_mean']               # statistics jargon stripped


def test_site_api_describes_and_explains(cli, monkeypatch):
    from backend import ai_analysis
    ath = _athlete(cli)
    for k in 'ABC':
        _shelf(cli, ath, 'P01', 'ppg', 'baseline', f'ppg_{k}', 'morning_rest_seated_5min')
    _shelf(cli, ath, 'P01', 'ppg', 'testing', 'ppg_D', 'morning_rest_seated_5min')
    _run(cli, ath, 'P01', 'ppg')
    base = f'/api/v3/body3d/athletes/{ath["id"]}/site'
    s = cli.get(f'{base}/heart').json()
    assert s['has_data'] is True and s['facts']['results'] and s['description'] and s['ai_ready'] is False
    assert cli.get(f'{base}/no_such_site').status_code == 404
    assert cli.get(f'{base}/heart?off=P01').json()['has_data'] is False
    assert cli.post(f'{base}/heart/explain?off=P01').status_code == 409
    assert cli.post(f'{base}/heart/explain').status_code == 503
    cfg = dict(ai_analysis.settings(), provider='anthropic', api_key='test-key')
    monkeypatch.setattr(ai_analysis, 'settings', lambda: cfg)
    seen = []
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', _fake(dict(GOOD, what_the_recordings_show=['Resting pulse rate was far outside the usual range.']), seen))
    assert cli.get(f'{base}/heart').json()['ai_ready'] is True
    r = cli.post(f'{base}/heart/explain')
    assert r.status_code == 200 and r.json()['explanation']['what_the_recordings_show'] and len(seen) == 1


def test_front_end_explains_the_clicked_site():
    js = (ROOT / 'v2' / 'body3d.js').read_text()
    assert 'WHAT IS HAPPENING HERE' in js and "'/explain'" in js and "method: 'POST'" in js
    assert 'not a diagnosis' in js and 'siteCache' in js and 'box.dataset.id !== id' in js


def test_front_end_starts_on_the_full_solid_body_with_muscles():          # owner 04:48Z: "I should see the muscle and everything"
    js = (ROOT / 'v2' / 'body3d.js').read_text()
    assert 'seeThrough: false' in js and "peel: 'full'" in js and "st.peel = 'muscles'" not in js
    assert "'muscular'" in (ROOT / 'v2' / 'vendor' / 'human-atlas-systems.js').read_text().split('DEFAULT_VISIBLE')[1].split(';')[0]
    assert 'id="bd-see" checked' not in (ROOT / 'Index.html').read_text()


# ------------------------------------------------- the body over time (owner 2026-12-14 06:45Z)
def _story_B():
    W, A = 'within_range_higher', 'above_personal_range'
    plan = [('2026-11-01', 0.5, W, 1.1, 1.0), ('2026-11-08', 4.0, A, 2.0, 30.0), ('2026-11-15', 4.5, A, 2.1, 40.0),
            ('2026-11-22', 0.8, W, 1.2, 35.0), ('2026-11-29', -2.5, 'within_range_lower', 0.9, 20.0)]
    reps = []
    for i, (d, z, fl, rms, crp) in enumerate(plan):
        reps.append(rep('P03', 'emg', [row('emg.rms_right_mv', z, fl, value=rms, date=d, protocol='vastus_lateralis_squat', label='RMS amplitude (right)'),
                                       row('eda.scl_slope_us_min', 9.0, A, date=d, label='SCL slope (shown, not flagged)')], date=d, rid=f'e{i}'))
    reps.append(rep('P05', 'recovery_blood', [row('blood.crp', 5.0, A, value=12.0, date='2026-11-15', label='CRP')], date='2026-11-15', rid='b1'))
    return body_map.build(reps)


def test_story_tells_each_body_part_what_changed_session_by_session():
    from backend.atlas import body_story
    B = _story_B()
    S = body_story.story(B)
    assert [s['date'] for s in S] == ['2026-11-01', '2026-11-08', '2026-11-15', '2026-11-22', '2026-11-29']
    kinds = [[e['kind'] for e in s['events'] if e['measure'].startswith('RMS')] for s in S]
    assert kinds == [['first'], ['new_flag'], ['still_flag'], ['back'], ['jump']]      # z 0.8 -> -2.5: change 3.3
    e = S[1]['events'][0]
    assert e['where'] == 'Right quadriceps (rectus femoris and vasti)' and e['flag'] is True
    assert e['text'] == "RMS amplitude (right) moved far outside the athlete's usual range (above): 2 against a usual 1."
    assert 'still far outside' in S[2]['events'][-1]['text'] or any('still far outside' in x['text'] for x in S[2]['events'])
    ctx = [x for s in S for x in s['events'] if 'not flagged' in x['measure']]               # context measures: listed, never as a change
    assert len(ctx) == 5 and {x['kind'] for x in ctx} == {'steady'} and all('for context, not flagged' in x['text'] for x in ctx) and not any('shown, not flagged' in x['text'] for x in ctx)
    crp = next(x for x in S[2]['events'] if x['measure'] == 'CRP')
    assert crp['kind'] == 'new_flag' and 'may be related to the work of the liver' in crp['text']
    assert S[2]['summary'].startswith('3 new result(s) from P03, P05; newly far outside the usual range in the Blood')
    assert 'back inside the usual range in the Right quadriceps' in S[3]['summary']
    assert all(not re.search(r'\bz\b|SD|diagnos', x['text']) for s in S for x in s['events'])
    assert body_story.nice(40.885) == 40.9 and body_story.nice(1234.5) == 1234 and body_story.nice(0.6321) == 0.63 and body_story.nice(2.0) == 2


def test_claude_retells_the_story_from_the_timeline_only(tmp_path):
    from backend.atlas import body_explain, body_story
    B = _story_B()
    facts = body_explain.story_facts(B, body_story.story(B))
    assert facts['synthetic'] is True and len(facts['sessions']) == 5
    assert sum(len(s['events']) for s in facts['sessions']) == sum(len(s['events']) for s in body_story.story(B))   # every result
    ans = {'headline': 'The right thigh moved outside its usual range and came back.',
           'over_time': [{'date': '2026-11-08', 'what_happened': 'Right thigh muscle activity rose to 2 against a usual 1.'},
                         {'date': '1999-01-01', 'what_happened': 'Invented date.'}],
           'body_parts_to_watch': [{'body_part': 'Right quadriceps', 'what_changed': 'Outside on two sessions, then back.'}],
           'what_it_may_mean': 'These are SYNTHETIC (made-up test) data. It may be related to a hard training week.',
           'what_to_check_next': 'Re-test after 48 hours of easy training.'}
    seen = []
    out = body_explain.explain_story(facts, tmp_path, call=_fake(ans, seen))
    assert [x['date'] for x in out['explanation']['over_time']] == ['2026-11-08']          # dates not in the facts dropped
    assert out['number_check'] == [] and out['wording_check'] == [] and out['cached'] is False
    assert 'STORY FACTS' in seen[0][1][0]['content'] and seen[0][2] is body_explain.STORY_SCHEMA
    assert body_explain.explain_story(facts, tmp_path, call=_fake(ans, seen))['cached'] is True and len(seen) == 1
    bad = dict(ans, what_it_may_mean='It rose 45 % in a week.')
    assert '45' in body_explain.explain_story(facts, tmp_path / 'b', call=_fake(bad, []))['number_check']


def test_story_api_and_front_end(cli, monkeypatch):
    from backend import ai_analysis
    ath = _athlete(cli)
    for k in 'ABC':
        _shelf(cli, ath, 'P01', 'ppg', 'baseline', f'ppg_{k}', 'morning_rest_seated_5min')
    _shelf(cli, ath, 'P01', 'ppg', 'testing', 'ppg_D', 'morning_rest_seated_5min')
    _run(cli, ath, 'P01', 'ppg')
    B = cli.get(f'/api/v3/body3d/athletes/{ath["id"]}').json()
    assert len(B['story']) == len(B['frames']) and B['story'][-1]['events']
    assert cli.post(f'/api/v3/body3d/athletes/{ath["id"]}/story/explain').status_code == 503
    assert cli.post(f'/api/v3/body3d/athletes/{ath["id"]}/story/explain?off=P01').status_code == 409
    cfg = dict(ai_analysis.settings(), provider='anthropic', api_key='test-key')
    monkeypatch.setattr(ai_analysis, 'settings', lambda: cfg)
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', _fake({'headline': 'h', 'over_time': [], 'body_parts_to_watch': [],
                                                                    'what_it_may_mean': 'm', 'what_to_check_next': 'c'}, []))
    assert cli.post(f'/api/v3/body3d/athletes/{ath["id"]}/story/explain').json()['explanation']['headline'] == 'h'
    js = (ROOT / 'v2' / 'body3d.js').read_text()
    assert 'WHAT HAPPENS IN THE BODY OVER TIME' in js and 'storyPanel(brainNow)' in js and "'/story/explain'" not in js
    assert '/story/explain' in js and 'id="bd-story"' in (ROOT / 'Index.html').read_text()


def test_every_result_is_listed_however_many():                         # owner 2026-12-14 07:23Z: list everything
    from backend.atlas import body_explain, body_story
    rows = [row(f'blood.ck', 6.0, 'above_personal_range', value=900.0, label='CK')]
    B = body_map.build([rep('P05', 'recovery_blood', rows, rid='b1')])
    ck = body_story.story(B)[0]['events'][0]
    organs = [B['regions'][o]['label'].lower() for o in B['metrics'][ck['metric']]['organs']]
    assert len(organs) > 6 and all(o in ck['text'] for o in organs) and ' more' not in ck['text']
    reps = [rep('P03', 'emg', [row(f'emg.m{i}_mv', 4.0 + i, 'above_personal_range', date=f'2026-10-{d:02d}', label=f'M{i}',
                                   protocol='vastus_lateralis_squat') for i in range(50)], date=f'2026-10-{d:02d}', rid=f'r{d}')
            for d in range(1, 31)]
    B = body_map.build(reps)
    assert len(B['frames']) == 30 and len(B['dates']) == 30                  # every session date, no cap
    S = body_story.story(B)
    assert all(len(s['events']) == 50 and s['more'] == 0 for s in S)
    facts = body_explain.story_facts(B, S)
    assert len(facts['sessions']) == 30 and all(len(s['events']) == 50 for s in facts['sessions'])
    site = body_explain.site_facts(B, 'quads_l')
    assert len(site['results']) == 50 and 'leave none out' in body_explain.PROMPT and 'leave none out' in body_explain.STORY_PROMPT
    js = (ROOT / 'v2' / 'body3d.js').read_text()
    assert 'items.slice(0, 10)' not in js and 'flagged.slice(0, 12)' not in js and "} more`" not in js and 's.more ?' not in js
    assert 'i === cur ? storyEvents' not in js and '${storyEvents(s)}' in js   # every date, not only the shown one
    css = (ROOT / 'v2' / 'body3d.css').read_text()
    assert '.bd-st-list{list-style:none;margin:8px 0 0;padding:0}' in css     # no scroll box hiding dates
