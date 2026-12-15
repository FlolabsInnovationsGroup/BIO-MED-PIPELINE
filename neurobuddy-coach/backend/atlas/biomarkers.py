"""P01 Physiological / Biomarkers adapter: laboratory results kept with their unit, lab method and the lab's
own reference range. No diagnosis.

Input: CSV, one row per result: ``date, marker, value, unit`` and optional ``method, reference_low,
reference_high, lab, fasting``. Metadata lines ``# key: value`` (synthetic). A value written as ``<x`` or
``>x`` is censored (below or above the assay's limit): it is shown, never used as a number.

Methods:
- Standardised lab values: known markers (ferritin, haemoglobin, creatine kinase, 25-OH vitamin D, CRP) are
  matched by name and converted to one standard unit with a fixed, published factor (for example vitamin D
  ng/mL x 2.496 = nmol/L, haemoglobin g/L / 10 = g/dL, IU/L = U/L). The original value and unit stay in the
  report next to the standardised one. Unknown markers and units are kept as given and never converted.
- A metric is one marker in its standard unit with one method (for example ferritin, ng/mL, immunoassay).
  Different methods stay different metrics.
- Each date is one session. The athlete's personal baseline per metric uses the same shared service as every
  pipeline (mean and sample SD of earlier results, at least 2, test results excluded).
- Reference range: the lab's own range when the lab gives one (converted with the value). When it gives none,
  a standard adult range for the athlete's sex (``# sex: male|female``) from a named public source is used
  and labelled as such. It is context ("outside reference range"), separate from the personal-baseline flag.
  Neither is a diagnosis.
"""
from __future__ import annotations

import csv
import io
import math
import re
from pathlib import Path

from . import render
from .adapter_base import Adapter, AdapterInputError, KIND_BY_METRIC
from .baseline import MIN_BASELINE_SESSIONS, MetricConfig
from .render import esc, num

ENGINE_VERSION = 'atlas-biomarkers/1.4.0'   # 1.4: Health Flo marker list (owner 2026-12-15)
MIN_RESULTS = MIN_BASELINE_SESSIONS


def slug(text: str) -> str:
    s = re.sub(r'[^a-z0-9]+', '_', (text or '').strip().lower()).strip('_')
    return s[:40] or 'unspecified'


# Standard units, published conversion factors and standard adult reference ranges (checked 2026-12-05).
MAYO = 'Mayo Clinic Laboratories test catalogue'
CATALOGUE = {
    'ferritin': {'name': 'Ferritin', 'aliases': ('ferritin', 'serum ferritin'), 'unit': 'ng/mL',
                 'factors': {'ng/ml': 1.0, 'ug/l': 1.0},
                 # athlete lower limit 35 ug/L (Peeling 2007 stage 1 iron deficiency, in Sim et al. 2019 IOC review);
                 # upper limits from Mayo. The general-population lower limits (6 to 31) miss iron deficiency in athletes.
                 'ranges': {'male': (35, 409), 'female': (35, 175), 'female_51': (35, 328)},
                 'source': 'athlete lower limit 35 mcg/L (Peeling et al. 2007 iron-deficiency stage 1, cited in Sim et al. '
                           '2019, Eur J Appl Physiol); upper limits ' + f'{MAYO}, FERR (https://www.mayocliniclabs.com/'
                           'test-catalog/overview/619953): males 409, females 18-50 175, females 51+ 328 mcg/L'},
    'haemoglobin': {'name': 'Haemoglobin', 'aliases': ('haemoglobin', 'hemoglobin', 'hb', 'hgb'), 'unit': 'g/dL',
                    'factors': {'g/dl': 1.0, 'g/l': 0.1, 'mmol/l': 1.611},
                    'ranges': {'male': (13.2, 16.6), 'female': (11.6, 15.0)},
                    'source': f'{MAYO}, HGB (https://www.mayocliniclabs.com/test-catalog/overview/801417): adult males '
                              '13.2-16.6, females 11.6-15.0 g/dL'},
    'creatine_kinase': {'name': 'Creatine kinase', 'aliases': ('creatine kinase', 'ck', 'cpk', 'creatine kinase total',
                                                               'creatine phosphokinase'), 'unit': 'U/L',
                        'factors': {'u/l': 1.0, 'iu/l': 1.0, 'ukat/l': 60.0},
                        # athlete range: general-population ranges flag most trained athletes (research review 2026-12-11)
                        'ranges': {'male': (82, 1083), 'female': (47, 513)},
                        'source': 'athlete reference interval, Mougios 2007 Br J Sports Med 41:674 '
                                  '(https://pmc.ncbi.nlm.nih.gov/articles/PMC2465154): male athletes 82-1083, female '
                                  'athletes 47-513 U/L (37 C, 2.5th-97.5th percentile); strenuous exercise raises CK for days'},
    '25_oh_vitamin_d': {'name': '25-OH vitamin D', 'aliases': ('25-oh vitamin d', '25-hydroxyvitamin d', '25(oh)d',
                                                               'vitamin d 25-oh', '25 oh vitamin d', 'vitamin d'),
                        'unit': 'nmol/L', 'factors': {'nmol/l': 1.0, 'ng/ml': 2.496, 'ug/l': 2.496},
                        'ranges': {'any': (50, 125)}, 'range_label': 'Adequacy band',
                        'source': 'adequacy band, not a laboratory reference range: NIH Office of Dietary Supplements, vitamin D fact sheet (NASEM): 50 nmol/L (20 ng/mL) and '
                                  'above adequate, above 125 nmol/L (50 ng/mL) possible adverse effects '
                                  '(https://ods.od.nih.gov/factsheets/vitaminD-healthprofessional/)'},
    'c_reactive_protein': {'name': 'C-reactive protein', 'aliases': ('c-reactive protein', 'crp', 'c reactive protein'),
                           'unit': 'mg/L', 'factors': {'mg/l': 1.0, 'mg/dl': 10.0},
                           'ranges': {'any': (None, 5.0)},
                           'source': f'{MAYO}, CRP (https://www.mayocliniclabs.com/test-catalog/overview/9731): <5.0 mg/L, all ages'},
    # added 2026-12-05 for P05 recovery blood markers (ranges checked in the Mayo catalogue that day). 'p05_only':
    # P01 lab CSVs keep cortisol as given (its range is the a.m. one). Testosterone and BUN are standardised in P01 since
    # 2026-12-15 (Health Flo: every health value is analysed by this pipeline, owner 21:06Z).
    'cortisol': {'p05_only': True, 'name': 'Cortisol (morning)', 'aliases': ('cortisol', 'serum cortisol', 'cortisol am', 'morning cortisol'),
                 'unit': 'ug/dL', 'factors': {'ug/dl': 1.0, 'nmol/l': 1 / 27.59},
                 'ranges': {'any': (7, 25)},
                 'source': f'{MAYO}, CORT (https://www.mayocliniclabs.com/test-catalog/overview/8545): adults a.m. 7-25 mcg/dL '
                           '(p.m. 2-14); 1 mcg/dL = 27.59 nmol/L'},
    'testosterone': {'name': 'Testosterone (total)', 'aliases': ('testosterone', 'total testosterone', 'testosterone total'),
                     'unit': 'ng/dL', 'factors': {'ng/dl': 1.0, 'nmol/l': 1 / 0.03467},
                     'ranges': {'male': (240, 950), 'female': (8, 60)},
                     'source': f'{MAYO}, TTFB (https://www.mayocliniclabs.com/test-catalog/overview/83686): 19 years and older, '
                               'males 240-950, females 8-60 ng/dL; 1 ng/dL = 0.03467 nmol/L'},
    'urea_nitrogen': {'name': 'Urea nitrogen (BUN)', 'aliases': ('bun', 'blood urea nitrogen', 'urea nitrogen'),
                      'unit': 'mg/dL', 'factors': {'mg/dl': 1.0, 'mmol/l': 2.801},
                      'ranges': {'male': (8, 24), 'female': (6, 21)},
                      'source': f'{MAYO}, BUN (https://www.mayocliniclabs.com/test-catalog/overview/81793): 18 years and older, '
                                'males 8-24, females 6-21 mg/dL; urea mmol/L x 2.801 = BUN mg/dL'},
}

# Health Flo (owner 2026-12-15): the full marker list, with plain-English text, LOINC codes, systems and guideline bands.
from . import health_catalogue as _hc  # noqa: E402

CATALOGUE['c_reactive_protein']['aliases'] += ('hs crp', 'hscrp', 'hs-crp', 'high sensitivity crp', 'crp high sensitivity',
                                               'c reactive protein high sensitivity', 'cardio crp')
for _k, (_sys, _tier, _loinc, _due, _about) in _hc.EXISTING.items():
    CATALOGUE[_k].update(system=_sys, tier=_tier, loinc=tuple(_loinc), due_days=_due, about=_about)
for _k, _extra in _hc.EXTRA_BANDS.items():
    CATALOGUE[_k].update(_extra)
CATALOGUE.update(_hc.NEW)


def norm_name(name: str) -> str:
    """Marker names compared without case and punctuation: 'LDL-C', 'ldl c' and 'LDL C' are the same name."""
    s = (name or '').lower().replace('\u00b5', 'u').replace('\u03bc', 'u')
    return ' '.join(re.sub(r'[^a-z0-9%]+', ' ', s).split())


_ALIAS = {norm_name(a): k for k, c in CATALOGUE.items() if not c.get('p05_only') for a in (*c['aliases'], c['name'])}
_NAME_KEY = {c['name']: k for k, c in CATALOGUE.items()}


def key_for_name(name: str) -> str | None:
    """Catalogue key of a standard marker name (as written in the report rows), or of an alias."""
    return _NAME_KEY.get(name) or _ALIAS.get(norm_name(name))


def _unit_key(unit: str) -> str:
    u = (unit or '').strip().lower().replace('\u00b5', 'u').replace('\u03bc', 'u').replace('mcg', 'ug').replace(' ', '')
    u = u.replace('[', '').replace(']', '')            # UCUM: m[IU]/L -> miu/l
    u = re.sub(r'^x(?=10)', '', u)                     # "x10E9/L" -> "10E9/L"
    u = re.sub(r'^10[*e](?=\d)', '10^', u)             # 10*9/L, 10E9/L -> 10^9/L (counts)
    return u


def band_for(key: str, value, assay: str = '') -> dict | None:
    """The guideline band (label, level ok/watch/act, source) of a standardised value, or None."""
    return _hc.band_for(CATALOGUE[key], value, assay) if key in CATALOGUE else None


def convert(factor, value):
    """Apply a conversion: a factor, or a pair (a, b) for a*value + b (HbA1c mmol/mol -> %, NGSP master equation)."""
    if value is None:
        return None
    if isinstance(factor, (tuple, list)):
        return factor[0] * value + factor[1]
    return value * factor


def standard_range(key: str, sex: str, age=None):
    """(low, high, source) of the standard adult range, or None when it needs a sex that is not given."""
    c = CATALOGUE[key]
    r = c.get('ranges') or {}
    if not r:
        return None
    if 'any' in r:
        return (*r['any'], c['source'])
    if sex not in ('male', 'female'):
        return None
    if sex == 'female' and 'female_51' in r and age is not None and age >= 51:
        return (*r['female_51'], c['source'])
    return (*r[sex], c['source'])


def standardise_key(key: str, unit: str):
    """Like standardise, by catalogue key (P05 typed lab results)."""
    f = CATALOGUE[key]['factors'].get(_unit_key(unit))
    return None if f is None else (key, CATALOGUE[key]['name'], CATALOGUE[key]['unit'], f)


def standardise(marker: str, unit: str):
    """(catalogue key, standard name, standard unit, factor) or None for an unknown marker or unit."""
    key = _ALIAS.get(norm_name(marker))
    if key is None:
        return None
    f = CATALOGUE[key]['factors'].get(_unit_key(unit))
    if f is None:
        return None
    return key, CATALOGUE[key]['name'], CATALOGUE[key]['unit'], f


def parse(text: str) -> tuple[dict, list[dict]]:
    meta, body = {}, []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith('#'):
            m = re.match(r'^#\s*([A-Za-z_]\w{0,40})\s*:\s*(.{0,2000})$', s)
            if m:
                meta[m.group(1).lower()] = m.group(2).strip()
            continue
        body.append(s)
    rows = list(csv.DictReader(io.StringIO('\n'.join(body))))
    if not rows:
        raise AdapterInputError('The biomarker CSV has no results.')
    head = {(k or '').strip().lower() for k in rows[0]}
    if not {'date', 'marker', 'value', 'unit'} <= head:
        raise AdapterInputError('Biomarker CSV needs columns date, marker, value and unit '
                                '(optional: method, reference_low, reference_high, lab, fasting).')
    out, seen = [], set()
    for n, raw in enumerate(rows, start=2):
        if None in raw:
            raise AdapterInputError(f'Row {n} has more columns than the header (an unquoted comma inside a value?).')
        r = {(k or '').strip().lower(): (v or '').strip() for k, v in raw.items()}
        if not r['date'] and meta.get('date_not_released'):
            r['date'] = None   # the source does not release sampling dates (e.g. NHANES); one undated session
        elif not re.fullmatch(r'\d{4}-\d{2}-\d{2}', r['date']):
            raise AdapterInputError(f'Row {n}: date must be YYYY-MM-DD.')
        if not r['marker'] or not r['unit']:
            raise AdapterInputError(f'Row {n}: marker and unit are required (a value without a unit cannot be compared).')
        method = r.get('method') or 'unspecified'
        std = standardise(r['marker'], r['unit'])
        if std and std[0] == 'glucose' and _yes(r.get('fasting')):    # Health Flo: the ADA fasting cut-points need a fasting sample
            std = standardise_key('glucose_fasting', r['unit'])
        marker, unit, factor = (std[1], std[2], std[3]) if std else (r['marker'], r['unit'], 1.0)
        key = (r['date'] or 'undated', slug(marker), slug(unit), slug(method))
        if key in seen:
            raise AdapterInputError(f'Row {n}: {marker} on {r["date"] or "the undated sample"} appears twice with the same '
                                    'unit and method (after unit standardisation).')
        seen.add(key)
        censored, value = None, None
        m = re.fullmatch(r'([<>])\s*([0-9.]+)', r['value'])
        if m:
            censored = r['value']
        else:
            try:
                value = float(r['value'])
            except ValueError as exc:
                raise AdapterInputError(f'Row {n}: value {r["value"]!r} is not a number (use <x or >x for assay limits).') from exc
            if not math.isfinite(value) or value < 0:
                raise AdapterInputError(f'Row {n}: value must be a finite, non-negative number.')

        def ref(k):
            if not r.get(k):
                return None
            try:
                return float(r[k])
            except ValueError as exc:
                raise AdapterInputError(f'Row {n}: {k} is not a number.') from exc
        lo, hi = ref('reference_low'), ref('reference_high')
        if lo is not None and hi is not None and lo > hi:
            raise AdapterInputError(f'Row {n}: reference_low is above reference_high.')
        conv = (lambda v: None if v is None else round(convert(factor, v), 6))
        ref_source = 'lab' if (lo is not None or hi is not None) else ''
        lo, hi = conv(lo), conv(hi)
        if not ref_source and std:
            sr = standard_range(std[0], (meta.get('sex') or '').strip().lower(), _num_or_none(meta.get('age')))
            if sr:
                lo, hi, ref_source = sr[0], sr[1], f'{CATALOGUE[std[0]].get("range_label", "Standard adult range")}: {sr[2]}'
        if censored and factor != 1.0:
            m2 = re.fullmatch(r'([<>])\s*([0-9.]+)', censored)
            censored = f'{m2.group(1)}{convert(factor, float(m2.group(2))):.4g}'
        out.append({'date': r['date'], 'marker': marker, 'unit': unit, 'method': method, 'value': conv(value),
                    'censored': censored, 'ref_low': lo, 'ref_high': hi, 'ref_source': ref_source, 'lab': r.get('lab') or '',
                    'fasting': r.get('fasting') or '', 'original': f'{r["value"]} {r["unit"]}',
                    'standardised': bool(std), 'factor': factor, 'key': std[0] if std else None,
                    'metric_id': f'bio.{slug(marker)}.{slug(unit)}.{slug(method)}'})
    return meta, out + derive(meta, out)


def _yes(v) -> bool:
    return str(v or '').strip().lower() in ('yes', 'y', 'true', '1', 'fasting', 'fasted')


# ------------------------------------------------------------------ calculated values (Health Flo)
# Written only when the lab did not report the value itself on that date, and labelled with the method.
# CKD-EPI 2021 (race-free) equations, as published by the National Kidney Foundation (checked 2026-12-15):
#   creatinine:            142 x min(Scr/k,1)^a x max(Scr/k,1)^-1.200 x 0.9938^age x 1.012 [female]
#                          k = 0.7 (F) / 0.9 (M); a = -0.241 (F) / -0.302 (M)
#   creatinine-cystatin C: 135 x min(Scr/k,1)^a x max(Scr/k,1)^-0.544 x min(Scys/0.8,1)^-0.323 x max(Scys/0.8,1)^-0.778
#                          x 0.9961^age x 0.963 [female]; a = -0.219 (F) / -0.144 (M)
def egfr_cr_2021(scr_mg_dl: float, age: float, sex: str) -> float | None:
    if sex not in ('male', 'female') or not scr_mg_dl or scr_mg_dl <= 0 or age is None or age < 18:
        return None
    k, a = (0.7, -0.241) if sex == 'female' else (0.9, -0.302)
    r = scr_mg_dl / k
    v = 142 * min(r, 1) ** a * max(r, 1) ** -1.200 * 0.9938 ** age
    return v * 1.012 if sex == 'female' else v


def egfr_cr_cys_2021(scr_mg_dl: float, scys_mg_l: float, age: float, sex: str) -> float | None:
    if sex not in ('male', 'female') or not scr_mg_dl or not scys_mg_l or scr_mg_dl <= 0 or scys_mg_l <= 0 \
            or age is None or age < 18:
        return None
    k, a = (0.7, -0.219) if sex == 'female' else (0.9, -0.144)
    r, c = scr_mg_dl / k, scys_mg_l / 0.8
    v = 135 * min(r, 1) ** a * max(r, 1) ** -0.544 * min(c, 1) ** -0.323 * max(c, 1) ** -0.778 * 0.9961 ** age
    return v * 0.963 if sex == 'female' else v


def derive(meta: dict, rows: list[dict]) -> list[dict]:
    """Non-HDL cholesterol, transferrin saturation and eGFR from same-day results, when the lab did not give them."""
    out = []
    sex = (meta.get('sex') or '').strip().lower()
    age = _num_or_none(meta.get('age'))
    by_date: dict = {}
    for r in rows:
        if r.get('key') and r['value'] is not None:
            by_date.setdefault(r['date'], {}).setdefault(r['key'], r)
    have_any = {(r['date'], r.get('key')) for r in rows}

    def add(date, key, value, method, parts, note):
        c = CATALOGUE[key]
        out.append({'date': date, 'marker': c['name'], 'unit': c['unit'], 'method': method, 'value': round(value, 6),
                    'censored': None, 'ref_low': None, 'ref_high': None, 'ref_source': '', 'lab': '', 'fasting': '',
                    'original': 'calculated from ' + ', '.join(parts), 'standardised': True, 'factor': 1.0, 'key': key,
                    'derived': note,
                    'metric_id': f'bio.{slug(c["name"])}.{slug(c["unit"])}.{slug(method)}'})
    for d, got in sorted(by_date.items(), key=lambda kv: kv[0] or ''):
        if 'total_cholesterol' in got and 'hdl' in got and (d, 'non_hdl') not in have_any:
            add(d, 'non_hdl', got['total_cholesterol']['value'] - got['hdl']['value'], 'calculated (total minus HDL)',
                ['total cholesterol', 'HDL'], 'Total cholesterol minus HDL cholesterol, same sample.')
        if 'serum_iron' in got and 'tibc' in got and got['tibc']['value'] > 0 and (d, 'transferrin_saturation') not in have_any:
            add(d, 'transferrin_saturation', 100 * got['serum_iron']['value'] / got['tibc']['value'],
                'calculated (iron / TIBC)', ['iron', 'TIBC'], 'Iron divided by TIBC x 100, same sample.')
        if 'creatinine' in got and (d, 'egfr') not in have_any:
            v = egfr_cr_2021(got['creatinine']['value'], age, sex)
            if v is not None:
                add(d, 'egfr', v, 'calculated (CKD-EPI 2021 creatinine)', ['creatinine', 'age', 'sex'],
                    'CKD-EPI 2021 creatinine equation (race-free, NKF). Reads low in very muscular athletes.')
            if 'cystatin_c' in got:
                v2 = egfr_cr_cys_2021(got['creatinine']['value'], got['cystatin_c']['value'], age, sex)
                if v2 is not None:
                    add(d, 'egfr', v2, 'calculated (CKD-EPI 2021 creatinine-cystatin C)',
                        ['creatinine', 'cystatin C', 'age', 'sex'],
                        'CKD-EPI 2021 creatinine-cystatin C equation (NKF); KDIGO 2024 prefers it when muscle mass is unusual.')
    return out


def _num_or_none(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def lab_range_flag(value, lo, hi):
    if value is None:
        return 'not_available'
    if lo is None and hi is None:
        return 'no_lab_range'
    if lo is not None and value < lo:
        return 'below_lab_range'
    if hi is not None and value > hi:
        return 'above_lab_range'
    return 'within_lab_range'


LAB_TEXT = {'below_lab_range': 'Below reference range', 'above_lab_range': 'Above reference range',
            'within_lab_range': 'Within reference range', 'no_lab_range': 'No reference range',
            'not_available': 'Censored or missing'}


class BiomarkerAdapter(Adapter):
    pipeline_id, module_id, name = 'P01', 'biomarkers', 'Biomarkers'
    engine_version = ENGINE_VERSION
    metrics: list[MetricConfig] = []
    suffixes = ('.csv', '.txt', '.pdf')
    # Owner 2026-12-05: the coach just uploads the lab's PDF report. Atlas reads it on the server; results it is not
    # sure of are left out of the statistics and listed in the report. CSV upload stays for lab exports.
    entry_form = 'lab_pdf'
    entry_keeps_upload = True
    entry_options = {'sexes': ['male', 'female', 'not given']}
    intake_note = ('The lab report PDF (read automatically; anything not read for sure is listed in the report), or a lab '
                   'results CSV: date, marker, value, unit, optional method, reference_low, reference_high, lab, fasting '
                   '(one row per result; "<x" for results below the assay limit).')

    def describe_inputs(self, names):
        ok = [n for n in names if n.lower().endswith(('.csv', '.txt', '.pdf'))]
        if ok:
            return {'ready': True, 'missing': []}
        return {'ready': False, 'missing': [self.intake_note]}
    settings = [{'id': 'protocol', 'label': 'Sampling protocol', 'type': 'text', 'default': 'morning_fasted_rest_day',
                 'help': 'Results are compared only with samples taken under the same protocol (time, fasting, rest day).'}]
    default_params = {'protocol': 'morning_fasted_rest_day'}
    min_baseline_sessions = MIN_RESULTS
    single_session_per_shelf = False
    synthetic_only = False
    fixtures = [
        {'id': 'panel_baseline', 'label': 'Synthetic lab panel, 3 earlier dates (2026-09 to 2026-11)',
         'files': ['biomarkers/lab_panel_baseline_fixture.csv']},
        {'id': 'panel_test', 'label': 'Synthetic lab panel, test date 2026-12-01', 'files': ['biomarkers/lab_panel_test_fixture.csv']},
        # Health Flo (2026-12-15): the full health panel as SYNTHETIC lab report PDFs (backend/atlas/synthetic_health.py)
        {'id': 'health_b1', 'label': 'SYNTHETIC health panel PDF, 2026-09-08', 'files': ['biomarkers/health_panel_baseline_1_SYNTHETIC.pdf']},
        {'id': 'health_b2', 'label': 'SYNTHETIC health panel PDF, 2026-10-06', 'files': ['biomarkers/health_panel_baseline_2_SYNTHETIC.pdf']},
        {'id': 'health_b3', 'label': 'SYNTHETIC health panel PDF, 2026-11-03', 'files': ['biomarkers/health_panel_baseline_3_SYNTHETIC.pdf']},
        {'id': 'health_test', 'label': 'SYNTHETIC health panel PDF, test 2026-12-01', 'files': ['biomarkers/health_panel_test_SYNTHETIC.pdf']},
    ]
    limitations = [
        'Lab reference ranges are population ranges supplied by the lab. They are shown as context, not as a diagnosis, '
        'and athletes often sit outside them for training-related reasons.',
        'Known markers are converted to one standard unit with fixed published factors; the original value is kept. '
        'Results with a different method stay separate metrics.',
        'Standard reference ranges are general adult ranges from one named laboratory or agency and are used only when '
        'the lab gave none. Labs differ, and athletes often sit outside population ranges for training reasons.',
        'Censored results (<x, >x) are shown but never used as numbers.',
        'Only when the source is NHANES: it is a general-population survey: one undated blood draw per person and no clinical '
        'reference ranges, so it shows the format and methods, not an athlete trend.',
        'Biomarkers vary with time of day, fasting, hydration, recent exercise, illness and assay. Interpret with a qualified professional.',
        'Calculated values (non-HDL cholesterol, transferrin saturation, CKD-EPI 2021 eGFR) are written only when the lab did '
        'not report them, and eGFR only when the report gives age and sex. Creatinine-based eGFR can read low in very '
        'muscular athletes; the creatinine-cystatin C equation is shown too when cystatin C was measured (KDIGO 2024).',
        'Guideline bands (ADA, ATP III, ACC/AHA, KDIGO, AHA/CDC, NIH ODS) are context shown in Health Flo, never a diagnosis.',
    ]
    method_html = '<p class="note">' + esc(__doc__.split('Methods:')[1].strip()).replace('\n', '<br>') + '</p>'

    def metrics_for(self, analyses):
        seen = {}
        for a in analyses:
            for m in a['detail']['metric_defs']:
                seen.setdefault(m['metric_id'], m)
        return [MetricConfig(m['metric_id'], m['label'], m['unit'], min_sessions=MIN_RESULTS) for m in seen.values()]

    def row_extra(self, session, cfg):
        r = session['detail'].get('results', {}).get(cfg.metric_id)
        if not r:
            return {}
        return {'marker': r['marker'], 'method': r['method'], 'lab': r['lab'], 'reference_low': r['ref_low'],
                'reference_high': r['ref_high'], 'reference_source': r.get('ref_source', ''), 'original_value': r.get('original'), 'lab_range_flag': lab_range_flag(r['value'], r['ref_low'], r['ref_high']),
                'censored': r['censored']}

    def trend_metrics(self, metrics):
        return [m.metric_id for m in metrics][:8]

    def trend_caption(self, cfg, analysis):
        for sess in analysis['sessions']:
            r = sess['detail'].get('results', {}).get(cfg.metric_id)
            if r and (r['ref_low'] is not None or r['ref_high'] is not None):
                src = (r['lab'] or 'lab') if r.get('ref_source') == 'lab' else r.get('ref_source', '')
                label = 'Adequacy band' if 'vitamin d' in str(r.get('marker', '')).lower() and r.get('ref_source') != 'lab' else 'Reference range'
                return (f'{label} {num(r["ref_low"])} to {num(r["ref_high"])} {r["unit"]} ({src}), '
                        'shown for context only.').replace('Not available', 'none')
        return 'No reference range (the lab gave none and no standard range applies; standard ranges for ferritin, haemoglobin and CK need the athlete\'s sex).'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        csvs = [n for n in sorted(names) if n.lower().endswith(('.csv', '.txt'))]
        pdfs = [n for n in sorted(names) if n.lower().endswith('.pdf')]
        auto = not csvs
        if auto:
            if len(pdfs) != 1:
                raise AdapterInputError(f'One lab report PDF per session (found {len(pdfs)}).')
            name = pdfs[0]
            meta, rows = parse(pdf_to_csv((folder / name).read_bytes(), name))
        else:
            name = csvs[0]
            meta, rows = parse((folder / name).read_text(encoding='utf-8', errors='replace'))
        want = (meta.get('source_pdf_sha256') or '').strip().lower()
        if not auto and (pdfs or want):
            import hashlib
            if len(pdfs) != 1 or not want:
                raise AdapterInputError('A lab PDF session needs exactly one PDF and the results CSV saved from its review form.')
            if hashlib.sha256((folder / pdfs[0]).read_bytes()).hexdigest() != want:
                raise AdapterInputError(f'{pdfs[0]} is not the PDF these results were read from (SHA-256 differs).')
        defs, sessions = {}, {}
        for r in rows:
            defs.setdefault(r['metric_id'], {'metric_id': r['metric_id'], 'unit': r['unit'],
                                             'label': f'{r["marker"]} ({r["method"]})'})
            sess = sessions.setdefault(r['date'] or 'undated', {'session_id': f'{name}#{r["date"] or "undated"}', 'date': r['date'], 'quality': 'valid',
                                                   'values': {}, 'detail': {'results': {}}})
            sess['values'][r['metric_id']] = r['value']
            sess['detail']['results'][r['metric_id']] = r
        for m in defs.values():
            KIND_BY_METRIC.setdefault(m['metric_id'], 'measured')
        return {'engine_version': ENGINE_VERSION, 'params': params,
                'sessions': [sessions[d] for d in sorted(sessions)],
                'source': {'form': 'lab report PDF, read automatically' if auto else
                           ('lab report PDF, results checked in the entry form' if pdfs else 'lab results CSV'),
                           'file': name, 'lab_pdf': pdfs[0] if pdfs else None, 'results': len(rows), 'meta': meta,
                           'synthetic': str(meta.get('synthetic', '')).lower() == 'true'},
                'detail': {'metric_defs': list(defs.values()), 'rows': rows},
                'notes': [f'{sum(1 for r in rows if r["censored"])} censored result(s) shown but not used as numbers.']
                         if any(r['censored'] for r in rows) else []}

    def qc_rows(self, a):
        s = a['source']
        labs = sorted({r['lab'] for r in a['detail']['rows'] if r['lab']})
        meta = s.get('meta') or {}
        if meta.get('read_automatically'):
            pdf = [('Lab report PDF', f'{s["lab_pdf"]} (SHA-256 {meta.get("source_pdf_sha256", "")[:16]}..., read automatically '
                    f'with {meta.get("parser", "")})'),
                   ('Not used from the PDF (left out of the statistics)', meta.get('not_used') or 'nothing: every result was read')]
            return pdf + [('Synthetic fixture', 'yes' if s.get('synthetic') else 'no'), ('Results used', s['results']),
                          ('Laboratories', ', '.join(labs) or 'not given'), ('Markers (unit, method)', len(a['detail']['metric_defs']))]
        pdf = ([('Lab report PDF', f'{s["lab_pdf"]} (SHA-256 {meta.get("source_pdf_sha256", "")[:16]}..., read with '
                 f'{meta.get("parser", "")})'), ('Checked against the PDF by the coach', meta.get('checked_by_coach', 'no')),
                ('Corrected after reading', meta.get('corrections') or 'none'),
                ('Lines the reader could not read', meta.get('unread') or 'none')] if s.get('lab_pdf') else [])
        return pdf + [('File', s['file']), ('Synthetic fixture', 'yes' if s.get('synthetic') else 'no'),
                ('Results', s['results']), ('Dates', len(a['sessions'])), ('Laboratories', ', '.join(labs) or 'not given'),
                ('Markers (unit, method)', len(a['detail']['metric_defs']))]

    def values_html(self, a):
        rows = []
        for r in a['detail']['rows']:
            flag = lab_range_flag(r['value'], r['ref_low'], r['ref_high'])
            rng = f'{num(r["ref_low"])} to {num(r["ref_high"])}' if (r['ref_low'] is not None or r['ref_high'] is not None) else '-'
            src = '' if rng == '-' else ('lab' if r.get('ref_source') == 'lab' else 'standard')
            orig = r.get('original') or ''
            conv = '' if not r.get('standardised') else ('as given' if r.get('factor') == 1.0 else f'x {num(r["factor"])}')
            rows.append([esc(r['date']), esc(r['marker']), esc(r['censored'] or num(r['value'])), esc(r['unit']),
                         esc(orig), esc(conv or 'not standardised'), esc(r['method']),
                         esc(rng.replace('Not available', '-')) + (f' <span class="note">({src})</span>' if src else ''),
                         esc(LAB_TEXT[flag]), esc(r['lab'])])
        sources = sorted({r['ref_source'] for r in a['detail']['rows'] if r.get("ref_source", "").startswith(("Standard", "Adequacy"))})
        return (render.table(['Date', 'Marker', 'Value', 'Standard unit', 'As reported', 'Conversion', 'Method',
                              'Reference range', 'Range check', 'Lab'], rows)
                + '<p class="note">Values are in one standard unit per marker; "As reported" is the lab\'s original value. '
                  'The reference range is the lab\'s own (lab) or, when the lab gave none, a standard adult range '
                  '(standard). It is a population range, shown as context. Personal-baseline flags are in sections 4 '
                  'and 5. Neither is a diagnosis.</p>'
                + ''.join(f'<p class="note">{esc(x)}</p>' for x in sources))


def unit_key_is_mass(unit: str) -> bool:
    return _unit_key(unit) not in ('mmol/l',)


def pdf_to_csv(data: bytes, file_name: str) -> str:
    """Lab report PDF -> the biomarker CSV, using only results the reader is sure of (owner 2026-12-05: upload only,
    nothing to fill in). Everything left out is listed in the '# not_used' meta line, shown in the report."""
    from . import labpdf
    parsed = labpdf.read_lab_pdf(data, file_name)
    when = labpdf.draw_date_iso(parsed)
    left, body, seen = labpdf.not_used(parsed), [], set()
    for r in parsed['results']:
        if r['status'] != 'ok' or r['value'] is None or r['censored']:
            continue
        method = r.get('assay') or 'unspecified'
        # The PDF reader already knows the marker (e.g. "Creatine kinase (CK)" -> creatine_kinase): write the catalogue
        # name, so the result pools with the same marker from a CSV or the health record and gets the standard range
        # (run-all check 2026-12-14: lab labels with a bracketed abbreviation were kept as separate, unranged markers).
        cat = CATALOGUE.get(r.get('marker_key') or '')
        name = cat['name'] if cat and not cat.get('p05_only') else r['name']
        if r.get('molecule') == 'urea' and unit_key_is_mass(r['unit']):
            name = r['name']      # urea in mg/dL or g/L is not urea nitrogen: kept as given (mmol/L is the same for both)
        std = standardise(name, r['unit'])
        key = (slug(std[1] if std else name), slug(std[2] if std else r['unit']), slug(method))
        if key in seen:
            left.append(f'{r["name"]} (page {r["page"]}): a second result for the same marker; only the first is used.')
            continue
        seen.add(key)
        body.append([when or '', name, format(r['value'], 'g'), r['unit'], method,
                     '' if r['ref_low'] is None else format(r['ref_low'], 'g'),
                     '' if r['ref_high'] is None else format(r['ref_high'], 'g'), '', parsed.get('fasting') or ''])
    if not body:
        raise AdapterInputError(f'{file_name}: no result could be read for sure. ' + ' '.join(left[:6]))
    clean = lambda v: re.sub(r'[\r\n]+', ' ', str(v))[:1500]
    meta = {'source': 'lab report PDF, read automatically', 'read_automatically': 'yes', 'lab_pdf': file_name,
            'source_pdf_sha256': parsed['sha256'], 'parser': parsed['parser'], 'sex': parsed.get('sex') or 'not given',
            'not_used': ' | '.join(left)}
    if parsed.get('age'):
        meta['age'] = parsed['age']
    if not when:
        meta['date_not_released'] = 'draw date not read for sure from the PDF'
    if parsed['synthetic']:
        meta['synthetic'] = 'true'
    out = io.StringIO()
    for k, v in meta.items():
        out.write(f'# {k}: {clean(v)}\n')
    w = csv.writer(out, lineterminator='\n')
    w.writerow(['date', 'marker', 'value', 'unit', 'method', 'reference_low', 'reference_high', 'lab', 'fasting'])
    w.writerows(body)
    return out.getvalue()


ADAPTER = BiomarkerAdapter()
