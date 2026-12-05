"""Lab report PDFs (owner 2026-12-05 21:45Z): blood markers come from the lab's PDF, the coach confirms them.

Known answers on SYNTHETIC PDFs written by labpdf.synthetic_lab_pdf (three layouts), plus refusal cases."""
import hashlib
from datetime import date
from pathlib import Path

import pytest

from backend.atlas import biomarkers, labpdf, recovery, synthetic_p05
from backend.atlas.adapter_base import AdapterInputError

from test_atlas_api import cli, wait  # noqa: F401

US = {'creatine_kinase': 1150, 'c_reactive_protein': 4.2, 'urea_nitrogen': 23, 'cortisol': 22.1, 'testosterone': 470}


def _rows(r):
    return {x['marker_key']: x for x in r['results']}


def test_us_table_layout_known_answers():
    pdf = labpdf.synthetic_lab_pdf('us_table', date(2026, 11, 2), 'male', US, previous={'creatine_kinase': 210, '_date': '10/01/2026'})
    r = labpdf.read_lab_pdf(pdf, 'a.pdf')
    assert r['sha256'] == hashlib.sha256(pdf).hexdigest() and r['synthetic'] is True
    assert r['sex'] == 'male' and r['fasting'] == 'yes' and r['collection_time'] == '07:40'
    assert r['draw_date']['iso'] == '2026-11-02' and r['draw_date']['ambiguous'] is True       # 11/02 could be 2 Nov or 11 Feb
    assert r['draw_date']['alternative'] == '2026-02-11'
    ck = _rows(r)['creatine_kinase']
    assert (ck['value'], ck['unit'], ck['ref_low'], ck['ref_high'], ck['lab_flag']) == (1150, 'U/L', 44, 196, 'High')
    assert any('210' in i for i in ck['issues'])                            # previous result is listed, not used
    crp = _rows(r)['c_reactive_protein']
    assert crp['assay'] == 'high-sensitivity' and crp['ref_high'] == 3.0 and crp['ref_low'] is None
    p = r['p05']
    assert p['cortisol']['unit'] == 'ug/dL' and p['cortisol']['value'] == 22.1                # mcg/dL -> ug/dL option
    assert p['testosterone']['value'] == 470 and p['urea']['unit'] == 'mg/dL'


def test_us_in_range_layout_units_after_range():
    r = labpdf.read_lab_pdf(labpdf.synthetic_lab_pdf('us_inrange', date(2026, 11, 2), 'male', US), 'b.pdf')
    ck = _rows(r)['creatine_kinase']
    assert ck['value'] == 1150 and ck['unit'] == 'U/L' and ck['lab_flag'] == 'H'
    assert ck['status'] == 'check' and any('thousands' in i for i in ck['issues'])            # "1,150" is flagged for a check
    assert _rows(r)['testosterone']['unit'] == 'ng/dL' and _rows(r)['testosterone']['ref_high'] == 1100


def test_eu_si_layout_decimal_commas_and_urea():
    vals = {'creatine_kinase': 1150, 'c_reactive_protein': 4.2, 'urea_nitrogen': 8.2, 'cortisol': 610, 'testosterone': 16.3}
    r = labpdf.read_lab_pdf(labpdf.synthetic_lab_pdf('eu_si', date(2026, 11, 2), 'female', vals), 'c.pdf')
    assert r['draw_date'] == {**r['draw_date'], 'iso': '2026-11-02', 'ambiguous': False} and r['sex'] == 'female'
    rows = _rows(r)
    assert rows['c_reactive_protein']['value'] == 4.2 and rows['c_reactive_protein']['ref_high'] == 5.0
    assert rows['urea_nitrogen']['unit'] == 'mmol/L' and rows['urea_nitrogen']['ref_low'] == 2.5
    assert r['p05']['urea']['value'] == 8.2 and r['p05']['urea']['unit'] == 'mmol/L'
    assert r['p05']['cortisol']['unit'] == 'nmol/L' and r['p05']['testosterone']['value'] == 16.3


def test_marker_names_that_must_not_be_confused():
    assert labpdf.match_marker('Testosterone, Free')[0] is None
    assert labpdf.match_marker('Testosterone, Total, LC/MS')[0] == 'testosterone'
    assert labpdf.match_marker('CK-MB')[0] is None and labpdf.match_marker('Creatine Kinase, Total')[0] == 'creatine_kinase'
    assert labpdf.match_marker('1,25-Dihydroxyvitamin D')[0] is None
    assert labpdf.match_marker('Vitamin D, 25-Hydroxy')[0] == '25_oh_vitamin_d'
    assert labpdf.match_marker('Hemoglobin A1c')[0] is None and labpdf.match_marker('Hemoglobin')[0] == 'haemoglobin'
    assert labpdf.match_marker('BUN/Creatinine Ratio')[0] is None
    assert labpdf.match_marker('Cortisol, Urine Free')[0] is None
    assert labpdf.match_marker('hs-CRP') == ('c_reactive_protein', {'assay': 'high-sensitivity'})


def test_urea_in_mg_dl_is_converted_to_bun_and_unread_lines_are_listed():
    page = ('Date Collected: 2026-11-02\n'
            'Urea            45      mg/dL     15-50\n'
            'Cortisol        see comment\n'
            'Phone  555 0100\n')
    r = labpdf.parse_pages([page])
    r['p05'] = labpdf.for_p05(r)
    assert r['p05']['urea']['value'] == pytest.approx(45 / 2.144, abs=1e-3) and r['p05']['urea']['unit'] == 'mg/dL'
    assert any('converted to urea nitrogen' in i for i in r['p05']['urea']['issues'])
    assert [u['marker_key'] for u in r['unread']] == ['cortisol']
    assert len(r['results']) == 1                                   # the phone number is not a result


def test_date_order_from_other_dates_and_censored_values():
    page = ('Collected: 03/04/2026 08:10 AM\nReported: 03/15/2026\n'
            'C-Reactive Protein     <0.3     mg/L     0.0-5.0\nUnit-less marker   7\n')
    r = labpdf.parse_pages([page])
    assert r['draw_date']['iso'] == '2026-03-04' and r['draw_date']['ambiguous'] is False     # 03/15 settles month/day
    crp = r['results'][0]
    assert crp['censored'] == '<0.3' and crp['value'] is None
    p = labpdf.for_p05(r)['crp']
    assert p['value'] is None and any('assay limit' in i for i in p['issues'])


def test_refusals():
    with pytest.raises(labpdf.LabPdfError, match='not a PDF'):
        labpdf.read_lab_pdf(b'hello', 'x.pdf')
    with pytest.raises(labpdf.LabPdfError, match='no text layer'):
        labpdf.read_lab_pdf(labpdf.write_text_pdf([[]]), 'scan.pdf')


# ------------------------------------------------------------------ the PDF is kept and must match what was read
def _shelf(tmp_path, files):
    for n, b in files:
        (tmp_path / n).write_bytes(b)
    return [n for n, _ in files]


def test_p05_blood_from_pdf_keeps_pdf_and_checks_hash(tmp_path):
    files = synthetic_p05.files('recovery_blood', 'RC01', 4)
    names = _shelf(tmp_path, files)
    a = recovery.RECOVERY_BLOOD.analyze(tmp_path, names, {'protocol': 'morning_fasted'})
    assert a['sessions'][0]['values']['blood.ck'] == 1150 and a['source']['lab_pdf'].endswith('.pdf')
    assert 'lab\'s own reference range' in a['sessions'][0]['detail']['context']['blood.ck']
    (tmp_path / names[1]).write_bytes(synthetic_p05.lab_pdf('RC01', 3))          # a different PDF
    with pytest.raises(AdapterInputError, match='SHA-256 differs'):
        recovery.RECOVERY_BLOOD.analyze(tmp_path, names, {'protocol': 'morning_fasted'})
    (tmp_path / names[0]).unlink()
    with pytest.raises(AdapterInputError):
        recovery.RECOVERY_BLOOD.analyze(tmp_path, names[1:], {'protocol': 'morning_fasted'})


def test_p01_biomarkers_csv_from_pdf(tmp_path):
    pdf = labpdf.synthetic_lab_pdf('us_table', date(2026, 11, 2), 'male', {'ferritin': 85, 'haemoglobin': 15.1})
    sha = hashlib.sha256(pdf).hexdigest()
    csv = (f'# source_pdf_sha256: {sha}\n# parser: {labpdf.PARSER_VERSION}\n# checked_by_coach: yes\n# synthetic: true\n'
           'date,marker,value,unit,method,reference_low,reference_high,lab,fasting\n'
           '2026-11-02,Ferritin,85,ng/mL,unspecified,38,380,,yes\n2026-11-02,Hemoglobin,15.1,g/dL,unspecified,13.2,17.1,,yes\n')
    names = _shelf(tmp_path, [('lab_results_20261102.csv', csv.encode()), ('report.pdf', pdf)])
    ad = biomarkers.ADAPTER
    a = ad.analyze(tmp_path, names, ad.clean_params({}))
    assert a['source']['lab_pdf'] == 'report.pdf' and len(a['detail']['rows']) == 2
    assert ('Checked against the PDF by the coach', 'yes') in ad.qc_rows(a)
    assert ad.describe_inputs(['report.pdf'])['ready'] is False
    (tmp_path / 'report.pdf').write_bytes(pdf + b'\n')
    with pytest.raises(AdapterInputError, match='SHA-256 differs'):
        ad.analyze(tmp_path, names, ad.clean_params({}))


def test_extract_endpoint(cli):
    pdf = synthetic_p05.lab_pdf('RC03', 1)
    r = cli.post('/api/v3/labpdf/extract', files={'upload': ('lab.pdf', pdf, 'application/pdf')})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['p05']['cortisol']['unit'] == 'nmol/L' and body['draw_date']['iso'] == '2026-11-04'
    bad = cli.post('/api/v3/labpdf/extract', files={'upload': ('x.pdf', b'not a pdf', 'application/pdf')})
    assert bad.status_code == 422 and 'not a PDF' in bad.text
