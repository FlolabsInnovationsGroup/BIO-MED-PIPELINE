"""P01 Physiological / Biomarkers adapter: laboratory results kept with their unit, lab method and the lab's
own reference range. No diagnosis.

Input: CSV, one row per result: ``date, marker, value, unit`` and optional ``method, reference_low,
reference_high, lab, fasting``. Metadata lines ``# key: value`` (synthetic). A value written as ``<x`` or
``>x`` is censored (below or above the assay's limit): it is shown, never used as a number.

Methods:
- A metric is one marker measured in one unit with one method (for example ferritin, ng/mL, immunoassay).
  Different units or methods are different metrics: nothing is converted or pooled silently.
- Each date is one session. The athlete's personal baseline per metric uses the same shared service as every
  pipeline (mean and sample SD of earlier results, at least 2, test results excluded).
- The lab reference range is reported as given by the lab, as context ("outside lab range"), separately from
  the personal-baseline flag. Neither is a diagnosis.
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

ENGINE_VERSION = 'atlas-biomarkers/1.0.0'
MIN_RESULTS = MIN_BASELINE_SESSIONS


def slug(text: str) -> str:
    s = re.sub(r'[^a-z0-9]+', '_', (text or '').strip().lower()).strip('_')
    return s[:40] or 'unspecified'


def parse(text: str) -> tuple[dict, list[dict]]:
    meta, body = {}, []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith('#'):
            m = re.match(r'^#\s*([A-Za-z_]\w{0,40})\s*:\s*(.{0,200})$', s)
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
        key = (r['date'] or 'undated', slug(r['marker']), slug(r['unit']), slug(method))
        if key in seen:
            raise AdapterInputError(f'Row {n}: {r["marker"]} on {r["date"] or "the undated sample"} appears twice with the same unit and method.')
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
        out.append({'date': r['date'], 'marker': r['marker'], 'unit': r['unit'], 'method': method, 'value': value,
                    'censored': censored, 'ref_low': lo, 'ref_high': hi, 'lab': r.get('lab') or '',
                    'fasting': r.get('fasting') or '',
                    'metric_id': f'bio.{slug(r["marker"])}.{slug(r["unit"])}.{slug(method)}'})
    return meta, out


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


LAB_TEXT = {'below_lab_range': 'Below lab reference range', 'above_lab_range': 'Above lab reference range',
            'within_lab_range': 'Within lab reference range', 'no_lab_range': 'No lab range given',
            'not_available': 'Censored or missing'}


class BiomarkerAdapter(Adapter):
    pipeline_id, module_id, name = 'P01', 'biomarkers', 'Biomarkers'
    engine_version = ENGINE_VERSION
    metrics: list[MetricConfig] = []
    suffixes = ('.csv', '.txt')
    intake_note = ('Lab results CSV: date, marker, value, unit, optional method, reference_low, reference_high, lab, fasting '
                   '(one row per result; "<x" for results below the assay limit).')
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
    ]
    limitations = [
        'Lab reference ranges are population ranges supplied by the lab. They are shown as context, not as a diagnosis, '
        'and athletes often sit outside them for training-related reasons.',
        'Results with a different unit or method are separate metrics. Convert units only at the lab, not here.',
        'Censored results (<x, >x) are shown but never used as numbers.',
        'NHANES public data is a general-population survey: one undated blood draw per person and no clinical '
        'reference ranges, so it shows the format and methods, not an athlete trend.',
        'Biomarkers vary with time of day, fasting, hydration, recent exercise, illness and assay. Interpret with a qualified professional.',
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
                'reference_high': r['ref_high'], 'lab_range_flag': lab_range_flag(r['value'], r['ref_low'], r['ref_high']),
                'censored': r['censored']}

    def trend_metrics(self, metrics):
        return [m.metric_id for m in metrics][:8]

    def trend_caption(self, cfg, analysis):
        for sess in analysis['sessions']:
            r = sess['detail'].get('results', {}).get(cfg.metric_id)
            if r and (r['ref_low'] is not None or r['ref_high'] is not None):
                return (f'Lab reference range {num(r["ref_low"])} to {num(r["ref_high"])} {r["unit"]} ({r["lab"] or "lab"}), '
                        'shown for context only.').replace('Not available', 'none')
        return 'No lab reference range given.'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        name = next(n for n in sorted(names) if n.lower().endswith(self.suffixes))
        meta, rows = parse((folder / name).read_text(encoding='utf-8', errors='replace'))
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
                'source': {'form': 'lab results CSV', 'file': name, 'results': len(rows), 'meta': meta,
                           'synthetic': str(meta.get('synthetic', '')).lower() == 'true'},
                'detail': {'metric_defs': list(defs.values()), 'rows': rows},
                'notes': [f'{sum(1 for r in rows if r["censored"])} censored result(s) shown but not used as numbers.']
                         if any(r['censored'] for r in rows) else []}

    def qc_rows(self, a):
        s = a['source']
        labs = sorted({r['lab'] for r in a['detail']['rows'] if r['lab']})
        return [('File', s['file']), ('Synthetic fixture', 'yes' if s.get('synthetic') else 'no'),
                ('Results', s['results']), ('Dates', len(a['sessions'])), ('Laboratories', ', '.join(labs) or 'not given'),
                ('Markers (unit, method)', len(a['detail']['metric_defs']))]

    def values_html(self, a):
        rows = []
        for r in a['detail']['rows']:
            flag = lab_range_flag(r['value'], r['ref_low'], r['ref_high'])
            rng = f'{num(r["ref_low"])} to {num(r["ref_high"])}' if (r['ref_low'] is not None or r['ref_high'] is not None) else '-'
            rows.append([esc(r['date']), esc(r['marker']), esc(r['censored'] or num(r['value'])), esc(r['unit']),
                         esc(r['method']), esc(rng.replace('Not available', '-')), esc(LAB_TEXT[flag]), esc(r['lab'])])
        return (render.table(['Date', 'Marker', 'Value', 'Unit', 'Method', 'Lab reference range', 'Lab range', 'Lab'], rows)
                + '<p class="note">The lab range column is the laboratory\'s population range, shown as context. '
                  'Personal-baseline flags are in sections 4 and 5. Neither is a diagnosis.</p>')


ADAPTER = BiomarkerAdapter()
