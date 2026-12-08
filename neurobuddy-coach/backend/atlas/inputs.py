"""Data types each sub-pipeline accepts, shown in the athlete folder and the import dialog.

`status` is honest: `supported` means a parser and tests exist in this build; `planned` lists the
format and what it still needs, and uploads of it are refused. Templates hold the header and
documentation only (no data rows), so an unedited template can never be analysed as a measurement.
"""
from __future__ import annotations

from pathlib import Path

TEMPLATE_DIR = Path(__file__).with_name('templates')

INPUTS: dict[tuple[str, str], list[dict]] = {
    ('P01', 'hrv'): [
        {'id': 'rr', 'label': 'RR intervals', 'formats': 'CSV / TXT', 'status': 'supported',
         'columns': 'rr_ms (or rr_s, ibi_ms); one row per beat interval', 'template': 'hrv_rr_intervals_template.csv'},
        {'id': 'ecg', 'label': 'Raw single-lead ECG', 'formats': 'CSV with "# fs_hz:" line', 'status': 'supported',
         'columns': 'ecg_mv or ecg_uv; sampling rate 100-2000 Hz; at least 60 s', 'template': 'hrv_raw_ecg_template.csv'},
        {'id': 'wfdb', 'label': 'WFDB beat annotations', 'formats': '.hea + .ecg/.atr/.qrs', 'status': 'supported',
         'columns': 'header and its beat annotation file, uploaded together'},
        {'id': 'physionet', 'label': 'PhysioNet nsr2db record', 'formats': 'connector', 'status': 'supported',
         'columns': 'pick a record in the import dialog; checked against the published SHA-256'},
        {'id': 'edf_ecg', 'label': 'ECG in EDF / EDF+', 'formats': '.edf', 'status': 'planned',
         'columns': 'needs an EDF reader and channel selection; export the ECG lead as CSV for now'},
        {'id': 'provider', 'label': 'Watch / ring HRV summaries (Garmin, WHOOP, Oura, Polar)', 'formats': 'app connector',
         'status': 'planned', 'columns': 'needs provider approval and credentials'},
    ],
    ('P01', 'vo2max'): [
        {'id': 'cpet', 'label': 'CPET lab export', 'formats': 'CSV / TXT', 'status': 'supported',
         'columns': 'time_s, phase, vo2_l_min | vo2_ml_min | vo2_ml_kg_min, optional vco2_ml_min, hr_bpm, workload_w; '
                    '"# body_mass_kg:" for relative VO2', 'template': 'vo2_cpet_template.csv'},
        {'id': 'device', 'label': 'Device VO2 max estimates', 'formats': 'CSV', 'status': 'supported',
         'columns': 'date, vo2max_ml_kg_min, optional device; kept apart from lab values',
         'template': 'vo2_device_estimates_template.csv'},
        {'id': 'metabolic_cart', 'label': 'Native metabolic-cart files (e.g. Cosmed, Cortex .xlsx)', 'formats': 'vendor',
         'status': 'planned', 'columns': 'needs vendor samples to map columns; export as CSV for now'},
    ],
    ('P01', 'lactate'): [
        {'id': 'stages', 'label': 'Lactate step test', 'formats': 'CSV / TXT', 'status': 'supported',
         'columns': 'stage, workload_w or speed_kmh, lactate_mmol_l, optional hr_bpm; at least 3 exercise stages',
         'template': 'lactate_stages_template.csv'},
    ],
    ('P01', 'cardio_response'): [
        {'id': 'hr_series', 'label': 'Heart-rate time series', 'formats': 'CSV / TXT', 'status': 'supported',
         'columns': 'time_s, hr_bpm, phase (rest, exercise, recovery), optional workload_w',
         'template': 'hr_recovery_template.csv'},
        {'id': 'fit', 'label': 'Garmin / Polar activity file', 'formats': '.fit', 'status': 'planned',
         'columns': 'needs a FIT reader and a way to mark the rest and recovery phases; export HR as CSV for now'},
    ],
    ('P01', 'biomarkers'): [
        {'id': 'lab', 'label': 'Lab results', 'formats': 'CSV / TXT', 'status': 'supported',
         'columns': 'date, marker, value, unit, method, reference_low, reference_high, lab, fasting',
         'template': 'biomarkers_lab_results_template.csv'},
        {'id': 'lab_pdf', 'label': 'Lab report PDF', 'formats': '.pdf', 'status': 'planned',
         'columns': 'not read automatically (values would be guessed); copy them into the CSV template'},
    ],
}


def for_module(pipeline_id: str, module_id: str) -> list[dict]:
    out = []
    for item in INPUTS.get((pipeline_id, module_id), []):
        x = dict(item)
        if x.get('template'):
            x['template_url'] = f'/api/v3/templates/{x["template"]}'
        out.append(x)
    return out


def template_path(name: str) -> Path | None:
    known = {i['template'] for items in INPUTS.values() for i in items if i.get('template')}
    if name not in known:
        return None
    path = TEMPLATE_DIR / name
    return path if path.is_file() else None
