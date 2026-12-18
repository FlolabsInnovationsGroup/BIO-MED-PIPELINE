"""Health Flo (owner 2026-12-15 21:06Z: build the full list; every value is analysed by the P01 biomarkers pipeline).
Known answers for the marker catalogue, unit conversions, guideline bands, calculated values and the lab PDF reader."""
from datetime import date
from pathlib import Path

import pytest

from backend.atlas import biomarkers as b, health as hs, health_catalogue as hc, labpdf, synthetic_health as sh
from backend.atlas.connectors import fhir

CSV_HEAD = 'date,marker,value,unit,method,reference_low,reference_high,lab,fasting\n'


def _parse(rows: str, meta: str = '# sex: male\n# age: 40\n'):
    return b.parse(meta + CSV_HEAD + rows)[1]


# ------------------------------------------------------------------ catalogue
def test_catalogue_has_the_full_list_with_text_system_and_tier():
    assert len(b.CATALOGUE) == 63                       # 8 original + 55 Health Flo
    systems = {s for s, _, _ in hc.SYSTEMS}
    for k, c in b.CATALOGUE.items():
        assert c['system'] in systems and c['tier'] in hc.TIER_TEXT, k
        assert len(c['about']) > 30 and 'diagnos' not in c['about'].lower().replace('never a diagnosis', ''), k
        for band in c.get('bands') or []:
            assert band[3] in ('ok', 'watch', 'act') and c.get('band_source'), k


def test_loinc_codes_are_unique_and_every_lab_marker_reaches_the_health_record_connector():
    seen = {}
    for k, c in b.CATALOGUE.items():
        for code in c.get('loinc') or ():
            assert code not in seen, (code, k, seen.get(code))
            seen[code] = k
    for k, c in hc.NEW.items():
        if c.get('kind') != 'typed':
            assert all(fhir.LOINC[code][0] == k for code in c['loinc']), k
    assert fhir.LOINC['4548-4'][0] == 'hba1c' and fhir.LOINC['1558-6'][0] == 'glucose_fasting'
    assert '8480-6' not in fhir.LOINC                    # blood pressure is a vital sign, not a lab Observation


@pytest.mark.parametrize('marker,unit,key,factor', [
    ('LDL-C', 'mmol/L', 'ldl', 38.67), ('Glucose, Fasting', 'mmol/L', 'glucose_fasting', 18.016),
    ('Creatinine', 'umol/L', 'creatinine', 1 / 88.42), ('Triglycerides', 'mmol/L', 'triglycerides', 88.57),
    ('WBC', 'x10E3/uL', 'white_cells', 1.0), ('Platelets', '10*9/L', 'platelets', 1.0), ('RBC', 'Million/uL', 'red_cells', 1.0),
    ('Free T4', 'pmol/L', 'free_t4', 1 / 12.87), ('Vitamin B12', 'pmol/L', 'b12', 1.355), ('Folate', 'nmol/L', 'folate', 1 / 2.266),
    ('Estradiol', 'pmol/L', 'oestradiol', 1 / 3.671), ('TSH', 'm[IU]/L', 'tsh', 1.0), ('ALT', 'ukat/L', 'alt', 60.0),
    ('Albumin/Creatinine Ratio', 'mg/mmol', 'urine_acr', 8.84), ('Calcium', 'mmol/L', 'calcium', 4.008),
    ('Apo B', 'g/L', 'apob', 100.0), ('Bilirubin, Total', 'umol/L', 'bilirubin', 1 / 17.1)])
def test_published_unit_factors(marker, unit, key, factor):
    std = b.standardise(marker, unit)
    assert std[0] == key and std[3] == pytest.approx(factor)


def test_hba1c_ifcc_uses_the_ngsp_master_equation():
    rows = _parse('2026-12-01,HbA1c,48,mmol/mol,,,,,\n')
    assert rows[0]['value'] == pytest.approx(0.09148 * 48 + 2.152) == pytest.approx(6.54304)
    assert b.band_for('hba1c', rows[0]['value'])['level'] == 'act'


def test_lp_a_in_mg_dl_is_never_converted_to_nmol_l():
    assert b.standardise('Lipoprotein (a)', 'mg/dL') is None       # depends on particle size: kept as given


# ------------------------------------------------------------------ guideline bands (first match wins)
@pytest.mark.parametrize('key,value,level,label_part', [
    ('hba1c', 5.69, 'ok', 'Below'), ('hba1c', 5.7, 'watch', 'prediabetes'), ('hba1c', 6.5, 'act', 'diabetes range'),
    ('glucose_fasting', 99.9, 'ok', 'Below'), ('glucose_fasting', 100, 'watch', 'prediabetes'), ('glucose_fasting', 126, 'act', 'diabetes'),
    ('ldl', 99.9, 'ok', 'Optimal'), ('ldl', 189.9, 'act', 'High'), ('ldl', 190, 'act', 'Very high'),
    ('hdl', 39.9, 'watch', 'Low'), ('hdl', 60, 'ok', 'High'), ('triglycerides', 150, 'watch', 'Borderline'),
    ('lpa', 124.9, 'ok', 'Below'), ('lpa', 125, 'watch', 'Higher'), ('lpa', 250, 'act', 'twice'),
    ('egfr', 90, 'ok', 'G1'), ('egfr', 89.9, 'ok', 'G2'), ('egfr', 59.9, 'watch', 'G3a'), ('egfr', 14.9, 'act', 'G5'),
    ('urine_acr', 29.9, 'ok', 'A1'), ('urine_acr', 300, 'watch', 'A2'), ('urine_acr', 300.1, 'act', 'A3'),
    ('bp_systolic', 119, 'ok', 'Normal'), ('bp_systolic', 120, 'watch', 'Elevated'), ('bp_systolic', 140, 'act', 'Stage 2'),
    ('bp_diastolic', 80, 'watch', 'Stage 1'), ('25_oh_vitamin_d', 29.9, 'act', 'deficiency'), ('25_oh_vitamin_d', 125, 'ok', 'Adequate')])
def test_guideline_bands_known_answers(key, value, level, label_part):
    band = b.band_for(key, value)
    assert band['level'] == level and label_part in band['label'] and band['source']


def test_hs_crp_heart_risk_bands_only_apply_to_the_high_sensitivity_test():
    assert b.band_for('c_reactive_protein', 2.0, 'high-sensitivity')['label'].startswith('Average')
    assert b.band_for('c_reactive_protein', 3.1, 'high sensitivity')['level'] == 'watch'
    assert b.band_for('c_reactive_protein', 2.0, 'unspecified') is None
    assert b.band_for('ferritin', 20) is None                       # no guideline bands: the lab range only


# ------------------------------------------------------------------ calculated values
def test_ckd_epi_2021_known_answers():
    # hand-worked from the NKF equations: 142 x (1.0/0.9)^-1.2 x 0.9938^40 = 97.58
    assert b.egfr_cr_2021(1.0, 40, 'male') == pytest.approx(97.575, abs=0.01)
    assert b.egfr_cr_2021(0.8, 30, 'female') == pytest.approx(101.59, abs=0.01)
    # below kappa the alpha exponent applies: 142 x (0.6/0.7)^-0.241 x 0.9938^25 x 1.012 = 132.13
    assert b.egfr_cr_2021(0.6, 25, 'female') == pytest.approx(142 * (0.6 / 0.7) ** -0.241 * 0.9938 ** 25 * 1.012)
    assert b.egfr_cr_cys_2021(1.0, 0.9, 40, 'male') == pytest.approx(
        135 * (1 / 0.9) ** -0.544 * (0.9 / 0.8) ** -0.778 * 0.9961 ** 40, rel=1e-9)
    assert b.egfr_cr_2021(1.0, 17, 'male') is None and b.egfr_cr_2021(1.0, 40, 'not given') is None


def test_derived_values_only_when_the_lab_did_not_report_them():
    rows = _parse('2026-12-01,Cholesterol Total,180,mg/dL,,,,,\n2026-12-01,HDL Cholesterol,55,mg/dL,,,,,\n'
                  '2026-12-01,Iron,100,ug/dL,,,,,\n2026-12-01,TIBC,400,ug/dL,,,,,\n2026-12-01,Creatinine,1.0,mg/dL,,,,,\n')
    got = {r['key']: r for r in rows if r.get('derived')}
    assert got['non_hdl']['value'] == 125 and got['transferrin_saturation']['value'] == 25
    assert got['egfr']['value'] == pytest.approx(97.575, abs=0.01) and 'CKD-EPI 2021' in got['egfr']['method']
    lab_egfr = _parse('2026-12-01,Creatinine,1.0,mg/dL,,,,,\n2026-12-01,eGFR,>60,mL/min/1.73m2,,,,,\n')
    assert not any(r.get('derived') for r in lab_egfr)                  # the lab's own eGFR wins (even censored)
    assert not any(r.get('derived') for r in _parse('2026-12-01,Creatinine,1.0,mg/dL,,,,,\n', meta='# sex: male\n'))


def test_fasting_glucose_needs_a_fasting_sample():
    fasting, random_ = _parse('2026-12-01,Glucose,95,mg/dL,,,,,yes\n'), _parse('2026-12-01,Glucose,95,mg/dL,,,,,\n')
    assert fasting[0]['key'] == 'glucose_fasting' and random_[0]['key'] == 'glucose'
    assert b.band_for('glucose', 130) is None


# ------------------------------------------------------------------ lab PDF reader
def test_names_that_must_not_be_confused():
    assert labpdf.match_marker('BUN/Creatinine Ratio')[0] is None
    assert labpdf.match_marker('Albumin, Urine')[0] is None and labpdf.match_marker('Albumin')[0] == 'albumin'
    assert labpdf.match_marker('Creatinine, Urine')[0] is None and labpdf.match_marker('Creatinine')[0] == 'creatinine'
    assert labpdf.match_marker('Sex Hormone Binding Globulin')[0] == 'shbg'
    assert labpdf.match_marker('Hemoglobin A1c')[0] == 'hba1c' and labpdf.match_marker('Hemoglobin')[0] == 'haemoglobin'
    assert labpdf.match_marker('Free Testosterone')[0] is None


def test_full_synthetic_panel_pdf_reads_back_every_value():
    vals = sh.draw_values('male', 7)
    pdf = sh.health_pdf(date(2026, 9, 8), 'male', vals, age=27)
    assert pdf.count(b'/Type /Page ') >= 2                             # the panel runs over more than one page
    meta, rows = b.parse(b.pdf_to_csv(pdf, 'panel.pdf'))
    assert meta['age'] == '27' and meta['synthetic'] == 'true'
    read = {r['key']: r for r in rows if not r.get('derived')}
    assert set(read) == set(vals)                                      # all 50 results, nothing guessed
    for k, v in vals.items():
        f = b.CATALOGUE[k]['factors'][b._unit_key(sh.PANEL[k][1])]
        assert read[k]['value'] == pytest.approx(b.convert(f, v)), k
    assert {r['key'] for r in rows if r.get('derived')} == {'non_hdl', 'transferrin_saturation', 'egfr'}


def test_urea_in_mass_units_is_never_relabelled_as_urea_nitrogen():
    pdf = labpdf.write_text_pdf([[(40, 800, 8, 'SYNTHETIC LAB REPORT'), (40, 740, 9, 'Date Collected: 12/01/2026 07:30'),
                                  (40, 700, 9, 'Urea'), (260, 700, 9, '40'), (370, 700, 9, 'mg/dL'), (450, 700, 9, '15-45')]])
    rows = b.parse(b.pdf_to_csv(pdf, 'u.pdf'))[1]
    assert rows[0]['marker'] == 'Urea' and not rows[0]['standardised']


# ------------------------------------------------------------------ the Health Flo API on the SYNTHETIC panel
from test_atlas_api import cli, wait  # noqa: E402,F401
from test_biosignals import _athlete, _run, _shelf  # noqa: E402


def test_api_health_flo_on_the_synthetic_panel(cli):
    ath = _athlete(cli)
    for fx, role in (('health_b1', 'baseline'), ('health_b2', 'baseline'), ('health_b3', 'baseline'), ('health_test', 'testing')):
        _shelf(cli, ath, 'P01', 'biomarkers', role, fx, 'morning_fasted_rest_day')
    rid, ev = _run(cli, ath, 'P01', 'biomarkers')
    out = cli.get(f'/api/v3/health/athletes/{ath["id"]}').json()
    assert out['schema'] == 'atlas-health/1' and out['synthetic'] and 'not a medical diagnosis' in out['note']
    assert len(out['reports']) == 4 and all(r['source'] == 'Lab report PDF' and r['results'] >= 50 for r in out['reports'])
    ms = out['markers']
    fer = next(m for m in ms.values() if m['key'] == 'ferritin')
    assert [p['role'] for p in fer['series']] == ['baseline'] * 3 + ['testing']
    assert fer['personal']['status'] == 'outside' and fer['personal']['z'] < -3            # the pipeline's own ±3 SD flag
    assert fer['personal']['z'] == ev[fer['id']]['z']                                      # not recalculated
    assert 'lower than usual' in fer['plain'] and 'z' not in fer['plain'].replace('size', '')
    crp = next(m for m in ms.values() if m['key'] == 'c_reactive_protein')
    assert crp['band']['source'].startswith('AHA/CDC') and crp['latest']['lab_flag'] == 'above_lab_range'
    assert crp['attention'] == 'act' and 'doctor' in crp['plain']
    egfr = [m for m in ms.values() if m['key'] == 'egfr']
    assert {m['method'] for m in egfr} == {'calculated (CKD-EPI 2021 creatinine)', 'calculated (CKD-EPI 2021 creatinine-cystatin C)'}
    systems = {s['id']: s for s in out['systems']}
    assert systems['iron']['status'] in ('watch', 'act') and systems['heart']['counts']['missing']
    due = {d['key']: d for d in out['due']}
    assert due['lpa']['status'] == 'once_done' and due['ferritin']['status'] in ('ok', 'due')
    assert out['ai_configured'] in (True, False)


def test_health_profile_and_documents(cli):
    ath = _athlete(cli)
    r = cli.put(f'/api/v3/health/athletes/{ath["id"]}/profile', json={'data': {'birth_year': '1999', 'sex': 'female',
                                                                               'family_heart': 'no', 'medications': 'none'}})
    assert r.status_code == 200 and r.json()['data']['birth_year'] == '1999'
    assert cli.put(f'/api/v3/health/athletes/{ath["id"]}/profile', json={'data': {'birth_year': '99'}}).status_code == 422
    up = cli.post(f'/api/v3/health/athletes/{ath["id"]}/documents', data={'kind': 'ecg', 'doc_date': '2026-11-02'},
                  files={'upload': ('ecg_SYNTHETIC.pdf', b'%PDF-1.4 SYNTHETIC', 'application/pdf')})
    assert up.status_code == 201
    out = cli.get(f'/api/v3/health/athletes/{ath["id"]}').json()
    assert out['documents'][0]['kind'] == 'ecg' and out['profile']['data']['sex'] == 'female'
    assert cli.get(f'/api/v3/health/documents/{up.json()["id"]}/file').content == b'%PDF-1.4 SYNTHETIC'
    assert cli.post(f'/api/v3/health/athletes/{ath["id"]}/documents', data={'kind': 'ecg'},
                    files={'upload': ('x.exe', b'MZ', 'application/octet-stream')}).status_code == 422
    assert cli.delete(f'/api/v3/health/documents/{up.json()["id"]}').status_code == 204
    assert cli.post(f'/api/v3/health/athletes/{ath["id"]}/explain', json={'metric_id': 'bio.none.x.y'}).status_code == 404


def test_front_end_has_the_health_flo_portal():
    root = Path(__file__).resolve().parents[2]
    page = (root / 'Index.html').read_text()
    assert 'id="view-health"' in page and 'id="hf-tree"' in page and 'id="hf-main"' in page
    assert 'v2/health.js' in page and 'v2/health.css' in page and 'health-soon' not in page
    js = (root / 'v2' / 'health.js').read_text()
    assert '/v3/health/athletes/' in js and 'Not a medical diagnosis' in js and '/explain' in js
    assert "window.AtlasHealth" in js
    app = (root / 'v2' / 'atlas.js').read_text()
    assert 'window.AtlasHealth?.open(pid)' in app


def test_advanced_analysis_gets_a_health_flo_section(cli):              # owner 2026-12-15 21:06Z
    from backend.atlas import coach_chat, evidence
    ath = _athlete(cli)
    for fx, role in (('health_b1', 'baseline'), ('health_b2', 'baseline'), ('health_b3', 'baseline'), ('health_test', 'testing')):
        _shelf(cli, ath, 'P01', 'biomarkers', role, fx, 'morning_fasted_rest_day')
    _run(cli, ath, 'P01', 'biomarkers')
    pkg = cli.post('/api/v3/ai/preview', json={'items': [{'kind': 'athlete', 'id': ath['id']}]}).json()['packages'][0]
    h = pkg['health']
    assert h['schema'] == 'atlas-health-ai/1' and h['synthetic'] and h['counts']['measures'] >= 50
    names = {m['measure']: m for m in h['attention']}
    assert 'Ferritin' in names and names['Ferritin']['athlete_usual']['status'] == 'outside'
    crp = next(m for m in h['attention'] if m['measure'].startswith('C-reactive protein'))
    assert crp['attention'] == 'act' and crp['guideline']['source'].startswith('AHA/CDC')
    assert [v[2] for v in crp['values_in_order']] == ['baseline'] * 3 + ['testing']
    # the numbers check knows the health values (the lab range and the athlete's usual), and still catches invented ones
    text = (f'Ferritin was {names["Ferritin"]["latest"]["value"]} with a lab range of {names["Ferritin"]["lab_range"]["low"]} '
            f'to {names["Ferritin"]["lab_range"]["high"]}.')
    assert evidence.unmatched_numbers(text, pkg) == []
    assert evidence.unmatched_numbers('Ferritin was 12345.6.', pkg) == ['12345.6']
    # the prompt and the coach chat ask for the section, before the integrated analysis
    p = evidence.PROMPT
    assert p.index(f'## {evidence.HEALTH_HEADING}') < p.index(f'## {evidence.COMBINED_HEADING}')
    for sub in evidence.HEALTH_SUBHEADINGS:
        assert f'### {sub}' in p
    assert 'may be related to' in p and 'pipeline_id "HF"' in coach_chat.PROMPT and 'AND Health Flo' in coach_chat.PROMPT
    assert 'Health Flo (always' in p and 'own spot' in p and '"Health Flo with"' in coach_chat.PROMPT   # owner 22:54Z
    assert all('plain' in m and 'reading' in m for m in h['attention'])
    # the report shows the AI's health reading and the deterministic table under it
    md = (f'## P01 Physiological\nok\n## {evidence.HEALTH_HEADING}\n### What was tested\n- 4 reports.\n'
          f'## {evidence.COMBINED_HEADING}\n### Timeline\n- ok\n')
    page = evidence.render_ai_report('r1', pkg, {'analysis_markdown': md, 'model': 'test'}, [])
    assert 'id="health-flo"' in page and 'Elevations and abnormalities, in plain English' in page and 'Ferritin' in page
    assert '<b>In plain English:</b>' in page and 'lower than usual' in page                 # the measure's plain sentence
    assert page.index('id="health-flo"') < page.index('id="integrated"') and 'The AI text has no Health Flo section' not in page
    assert '(AI)</h3>' not in page                                           # not repeated as an extra section
    # an athlete without health results: one line
    empty = evidence.render_ai_report('r2', {**pkg, 'health': None}, {'analysis_markdown': md}, [])
    assert 'No health results in scope' in empty


def test_every_measure_gets_its_plain_english_reading_automatically(cli, monkeypatch):   # owner 2026-12-15 22:04Z
    import time
    from backend import ai_analysis
    ath = _athlete(cli)
    for fx, role in (('health_b1', 'baseline'), ('health_b2', 'baseline'), ('health_b3', 'baseline'), ('health_test', 'testing')):
        _shelf(cli, ath, 'P01', 'biomarkers', role, fx, 'morning_fasted_rest_day')
    _run(cli, ath, 'P01', 'biomarkers')
    base = f'/api/v3/health/athletes/{ath["id"]}'
    assert cli.get(base).json()['ai_auto']['status'] == 'not_configured'       # no AI on this server: nothing starts
    cfg = dict(ai_analysis.settings(), provider='anthropic', api_key='test-key')
    monkeypatch.setattr(ai_analysis, 'settings', lambda: cfg)
    calls = []
    def fake(system, messages, schema, max_tokens):
        calls.append(messages)
        return {'data': {'explanation': 'This result may be related to training. SYNTHETIC data.'}, 'model': 'claude-test'}
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake)
    out = cli.get(base).json()
    n, cells = len(out['markers']), out['report_cells']
    assert cells == sum(len({p['date'] for k in sy['markers'] for p in out['markers'][k]['series']}) for sy in out['systems'])
    assert out['ai_auto']['status'] == 'running' and out['ai_auto']['total'] == n + cells
    deadline = time.time() + 60           # 10 s was too short when the whole suite loads the CPU (seen 2026-12-16)
    while time.time() < deadline:
        st = cli.get(base + '/explain-status').json()
        if st['auto']['status'] != 'running':
            break
        time.sleep(0.05)
    assert st['auto']['status'] == 'completed' and st['auto']['done'] == n + cells and st['auto']['failed'] == 0
    assert len(st['explanations']) == n and len(calls) == n + cells            # every measure and every report, once each
    # owner 22:39Z: every baseline and the test report, each body system, has its own reading
    reps = st['report_explanations']
    assert len(reps) == cells and all(k.split('|')[1] for k in reps)
    days = sorted({k.split('|')[0] for k in reps})
    assert len(days) == 4 and any('LAB REPORT' in m[0]['content'] and '"baseline report"' in m[0]['content'] for m in calls)
    assert any('"test report"' in m[0]['content'] for m in calls)
    again = cli.get(base).json()
    assert all(m['ai_explanation'] for m in again['markers'].values())
    assert again['ai_auto']['status'] == 'completed' and len(calls) == n + cells   # cached: no new calls
    assert len(again['report_explanations']) == cells
    js = (Path(__file__).resolve().parents[2] / 'v2' / 'health.js').read_text()
    assert '/explain-status' in js and 'Claude is writing' in js


def test_reading_check_allows_retest_timing_but_not_new_results():
    assert hs.explain_numbers_ok('Repeat after a 48-hour rest, a 24 h urine, or in 4 to 8 weeks. It was 44.', {'v': 44}) == []
    assert hs.explain_numbers_ok('It was 99.', {'v': 44}) == ['99']
    assert hs._r3(20.803847577293368) == 20.8 and hs._r3(103.9) == 104 and hs._r3(2.94) == 2.94


def test_report_input_baseline_and_test_known_answers(cli):
    ath = _athlete(cli)
    for fx, role in (('health_b1', 'baseline'), ('health_b2', 'baseline'), ('health_b3', 'baseline'), ('health_test', 'testing')):
        _shelf(cli, ath, 'P01', 'biomarkers', role, fx, 'morning_fasted_rest_day')
    _run(cli, ath, 'P01', 'biomarkers')
    out = cli.get(f'/api/v3/health/athletes/{ath["id"]}').json()
    fer = next(m for m in out['markers'].values() if m['key'] == 'ferritin')
    d0, dt_ = fer['series'][0]['date'], fer['series'][-1]['date']
    first = hs.report_input(out, d0, 'iron')
    assert first['report'] == 'baseline report' and not first['latest_test']
    f0 = next(r for r in first['measures'] if r['measure'] == 'Ferritin')
    assert f0['earlier_results'] == [] and 'athletes_usual' not in f0            # nothing earlier on the first report
    test = hs.report_input(out, dt_, 'iron')
    assert test['report'] == 'test report' and test['latest_test']
    ft = next(r for r in test['measures'] if r['measure'] == 'Ferritin')
    assert [d for d, _ in ft['earlier_results']] == [p['date'] for p in fer['series'][:-1]]
    assert ft['athletes_usual']['range'] == [hs._r3(fer['personal']['low']), hs._r3(fer['personal']['high'])]
    assert hs.report_input(out, dt_, 'heart') is None and hs.report_input(out, '1999-01-01', 'iron') is None


def test_nutrition_steer_and_actions_now_and_later():
    """Owner 2026-12-15 23:20Z: a steer option for optimizing nutrition (practical steps from the readings) and, below
    Putting it all together, actions to take now and in the future."""
    from backend.atlas import coach_chat, evidence
    assert list(coach_chat.CATEGORIES)[2] == 'nutrition' and coach_chat.CATEGORIES['nutrition'] == 'Optimizing nutrition'
    assert 'exactly six' in coach_chat.PROMPT and 'PRACTICAL steps based on the' in coach_chat.PROMPT
    assert 'actions' in coach_chat.SCHEMA['required']
    # 2026-12-16 (HPI spec v2): the report's now / later / monitor actions moved to the coach-first top (report_plan.py)
    assert 'Actions now and in the future' not in evidence.INTEGRATED_SUBHEADINGS
    assert 'horizon now' in __import__('backend.atlas.report_plan', fromlist=['x']).COACH_PROMPT
    data = {'pipelines': [], 'together': [], 'reply': 'x', 'coach_questions': [],
            'options': [{'category': c, 'label': c, 'prompt': 'p'} for c in reversed(list(coach_chat.CATEGORIES))],
            'actions': {'now': [{'action': 'Add a carbohydrate snack after sessions.', 'based_on': 'Health Flo ferritin 13 ng/mL on 2026-11-16'},
                                {'action': ' ', 'based_on': 'dropped'}],
                        'later': [{'action': 'Re-test ferritin in 8 to 12 weeks.', 'based_on': 'ferritin 13 ng/mL'}]}}
    b = coach_chat.clean(data, briefing=True)
    assert [o['category'] for o in b['options']] == list(coach_chat.CATEGORIES)
    assert [a['action'] for a in b['actions']['now']] == ['Add a carbohydrate snack after sessions.'] and len(b['actions']['later']) == 1
    assert coach_chat.clean(data, briefing=False)['actions'] == {'now': [], 'later': []}
    assert 'ferritin 13 ng/mL' in coach_chat.all_text(b)
    t = coach_chat.turn_out({'role': 'assistant', 'data': b})
    assert t['actions']['later'][0]['action'] == 'Re-test ferritin in 8 to 12 weeks.'
    old = coach_chat.turn_out({'role': 'assistant', 'data': {k: v for k, v in b.items() if k != 'actions'}})
    assert old['actions'] == {'now': [], 'later': []}       # briefings stored before atlas-coach-chat/10
