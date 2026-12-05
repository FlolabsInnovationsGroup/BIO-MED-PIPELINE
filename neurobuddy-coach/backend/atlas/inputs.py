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
    ('P03', 'gait'): [
        {'id': 'video', 'label': 'Side-view running video', 'formats': 'MP4 / MOV / AVI / M4V / WEBM (up to 200 MB)',
         'status': 'supported',
         'columns': 'one runner, whole body in frame, camera still at hip height, 6-20 s of steady running; '
                    '60 fps or more for contact time. Pose found by MediaPipe Pose Landmarker (2D, uncalibrated)'},
        {'id': 'pose_csv', 'label': 'Pose landmark CSV', 'formats': 'CSV', 'status': 'supported',
         'columns': 'time_s, <landmark>_x, _y, _v for hips, knees, ankles, heels, toes, shoulders, ears, nose; '
                    '"# fps:" and "# coords: px|normalized" lines', 'template': 'gait_pose_landmarks_template.csv'},
        {'id': 'lab_json', 'label': 'Lab gait JSON (Running Injury Clinic format)', 'formats': 'JSON', 'status': 'supported',
         'columns': 'dv_r with left/right descriptive variables (STRIDE_RATE, STANCE_TIME, KNEE_FLEX_PEAK_ANGLE, ...); '
                    '3D lab values, kept apart from video values'},
        {'id': 'ric', 'label': 'Running Injury Clinic runner visits', 'formats': 'connector', 'status': 'supported',
         'columns': 'pick a runner with repeat visits in the import dialog; each file checked against the archive CRC-32'},
        {'id': 'c3d', 'label': 'Motion-capture C3D / TRC', 'formats': '.c3d / .trc', 'status': 'planned',
         'columns': 'needs a marker-set mapping and the lab\'s gait event code; export descriptive variables as JSON for now'},
        {'id': 'imu', 'label': 'Foot / pelvis IMU (Stryd, RunScribe, Garmin running dynamics)', 'formats': 'CSV / FIT',
         'status': 'planned', 'columns': 'needs device samples and validation against video or lab values; never pooled with video'},
        {'id': 'force', 'label': 'Instrumented treadmill / force plate', 'formats': 'CSV', 'status': 'planned',
         'columns': 'needs a force threshold method for contact; would replace video contact time when present'},
    ],
    ('P04', 'strength'): [
        {'id': 'form', 'label': 'Entry form (exercise dropdown, sets of load x reps)', 'formats': 'in the app', 'status': 'supported',
         'columns': 'exercise, date, body mass, then per set load_kg, reps and optional RPE; one session per shelf'},
        {'id': 'log', 'label': 'Strength log', 'formats': 'CSV', 'status': 'supported',
         'columns': 'date, exercise, set, load_kg, reps, rpe, bodyweight_kg; one exercise per file, one row per set',
         'template': 'strength_log_template.csv'},
        {'id': 'vbt', 'label': 'Velocity-based training device (bar speed)', 'formats': 'CSV', 'status': 'planned',
         'columns': 'needs device samples (GymAware, Vitruve, ...) and a load-velocity method'},
    ],
    ('P04', 'sprint'): [
        {'id': 'form', 'label': 'Entry form (distance, time, split times)', 'formats': 'in the app', 'status': 'supported',
         'columns': 'distance, time, splits, start, timing, time offset, body mass, height; one sprint per shelf'},
        {'id': 'video', 'label': 'Side-view sprint video', 'formats': 'MP4 / MOV / AVI / M4V / WEBM (up to 200 MB)',
         'status': 'supported', 'columns': 'one athlete, camera still and side-on; 60 frames/s or more (120-240 better); '
                                           'attached to the sprint entry on the same shelf'},
        {'id': 'log', 'label': 'Sprint log', 'formats': 'CSV', 'status': 'supported',
         'columns': 'date, distance_m, time_s, split_5m_s, split_10m_s, ... start, timing, body_mass_kg, height_m',
         'template': 'sprint_log_template.csv'},
        {'id': 'radar', 'label': 'Radar / laser speed trace', 'formats': 'CSV', 'status': 'planned',
         'columns': 'needs device samples (Stalker, 1080 Sprint, ...); the speed curve would replace split times'},
    ],
    ('P04', 'endurance'): [
        {'id': 'form', 'label': 'Entry form (distance, time, heart rate)', 'formats': 'in the app', 'status': 'supported',
         'columns': 'distance, time, mean heart rate, effort, surface, optional steady-state VO2 and RER; one run per shelf'},
        {'id': 'video', 'label': 'Side-view running video', 'formats': 'MP4 / MOV / AVI / M4V / WEBM (up to 200 MB)',
         'status': 'supported', 'columns': 'one runner, camera still at hip height; 50 frames/s or more for contact time'},
        {'id': 'log', 'label': 'Run log', 'formats': 'CSV', 'status': 'supported',
         'columns': 'date, distance_m, duration_s, avg_hr_bpm, body_mass_kg, effort, surface, elevation_gain_m, '
                    'steady_vo2_ml_kg_min, rer', 'template': 'endurance_log_template.csv'},
        {'id': 'fit', 'label': 'Watch activity file (Garmin, Polar, Coros)', 'formats': '.fit / .gpx', 'status': 'planned',
         'columns': 'needs a FIT/GPX reader; enter distance, time and heart rate in the form for now'},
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
