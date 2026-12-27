"""3D Body tab (owner 2026-12-14): every pipeline's results drawn on one reference body, through statistical layers.

Nothing is re-measured here. Each evidence row keeps its own value, baseline (mean, SD, n), z and flag from the pipeline
that made it. This module only decides WHERE a row is drawn (RULES, with a "why here" note), and summarises rows per body
region and per test session:

  z         latest z against the athlete's own baselines; outside = the pipeline's own +-3 SD flag
  flags     only regions with a row outside the personal range
  change    z(latest) - z(previous test session): the change in baseline SDs (needs 2 test sessions)
  trend     Kendall's tau of the value over the test sessions (needs 5; p < 0.05 = rising or falling, else steady),
            with the OLS slope per 30 days in the metric's unit and in baseline SDs (slope of z)
  asymmetry left and right sides of the same measure (EMG sides, hop and Nordic tests): signed symmetry index
            100 * (L - R) / mean(L, R); regions coloured by each side's own z
  coverage  how many baselines stand behind the region's rows, single files without baselines, limited quality

Links join regions of DIFFERENT pipelines flagged within LINK_DAYS of each other. They mean "flagged together, may be
related to", never a cause.
"""
from __future__ import annotations

import math
import re
from datetime import date

import numpy as np
from scipy import stats

from . import anatomy, eeg_map, human_atlas

LINK_DAYS = 7
TREND_MIN = 5
OUTSIDE = eeg_map.OUTSIDE

# ------------------------------------------------------------------ regions (human_atlas.REGIONS: structures of the model)

BRAIN = [k for k, (_label, group) in human_atlas.regions().items() if group == 'brain']
GROUPS = {          # name -> scene parts (a rule may name a group or a part)
    'brain': BRAIN,
    'lungs': ['lung_l', 'lung_r'],
    'kidneys': ['kidney_l', 'kidney_r'],
    'adrenals': ['adrenal_l', 'adrenal_r'],
    'thighs': ['quads_l', 'quads_r', 'hams_l', 'hams_r', 'adductors_l', 'adductors_r'],
    'quads': ['quads_l', 'quads_r'],
    'hams': ['hams_l', 'hams_r'],
    'adductors': ['adductors_l', 'adductors_r'],
    'legs': ['leg_l', 'leg_r'],
    'knees': ['knee_l', 'knee_r'],
    'hips': ['hip_l', 'hip_r'],
    'feet': ['foot_l', 'foot_r'],
    'hands': ['hand_l', 'hand_r'],
    'arms': ['arm_l', 'arm_r', 'forearm_l', 'forearm_r'],
    'chest': ['chest_l', 'chest_r'],
    'muscles': ['quads_l', 'quads_r', 'hams_l', 'hams_r', 'adductors_l', 'adductors_r', 'leg_l', 'leg_r', 'hip_l', 'hip_r',
                'arm_l', 'arm_r', 'forearm_l', 'forearm_r', 'chest_l', 'chest_r'],
    'marrow': ['sternum', 'spine', 'hip_l', 'hip_r', 'femur_l', 'femur_r'],
}

# ------------------------------------------------------------------ blood markers -> organs they may be related to
# Owner 2026-12-14 03:59Z: "include potential organ activity in the context of the different blood markers". A blood
# marker is measured in the blood (and stays drawn on the vessels); these are the organs that make, store, clear or
# control it, so a change in the marker MAY be related to them. Textbook physiology, never a diagnosis: the same
# value can come from training, hydration, diet, illness or the lab. Matched on the metric id of P01 biomarkers (bio.),
# P05 recovery blood (blood.) and P09 injury blood (inj.).
ORGAN_LINKS = [
    ('ck', r'^(bio\.creatine_kinase|blood\.ck|inj\.ck)(?![a-z0-9])', [
        ('muscles', 'Creatine kinase (CK) leaks out of skeletal muscle fibres after hard, eccentric or unaccustomed '
                    'work, or muscle damage. A rise usually reflects recent training load, not one specific muscle.')]),
    ('crp', r'^(bio\.c_reactive_protein|bio\.hs_crp|blood\.crp|inj\.crp)(?![a-z0-9])', [
        ('liver', 'C-reactive protein is made by the liver when inflammation signals (interleukin-6) rise. The '
                  'inflammation itself can be anywhere: hard training, an injury, an infection.')]),
    ('ferritin', r'^(bio\.ferritin|inj\.ferritin)(?![a-z0-9])', [
        ('liver', 'Ferritin is the iron store protein; most stored iron sits in the liver.'),
        ('spleen', 'The spleen recycles iron from old red blood cells and stores it as ferritin.'),
        ('marrow', 'Red bone marrow takes iron from the stores to build haemoglobin. Ferritin also rises with '
                   'inflammation, so a normal value can hide low iron.')]),
    ('hb', r'^(bio\.haemoglobin|inj\.hb)(?![a-z0-9])', [
        ('marrow', 'Red blood cells (which carry haemoglobin) are made in the red bone marrow: in adults mainly the '
                   'sternum, spine, pelvis and upper femur.'),
        ('kidneys', 'The kidneys release erythropoietin (EPO), the hormone that tells the marrow to make red cells, '
                    'for example at altitude.'),
        ('spleen', 'The spleen removes old red blood cells. Plasma volume (hydration, heat, training) also changes '
                   'the haemoglobin concentration.')]),
    ('vitd', r'^(bio\.25_oh_vitamin_d|inj\.vitd)(?![a-z0-9])', [
        ('skin', 'Vitamin D is made in the skin from sunlight (UVB), or comes from food and supplements.'),
        ('liver', 'The liver turns vitamin D into 25-OH vitamin D, the form that is measured.'),
        ('kidneys', 'The kidneys turn 25-OH vitamin D into the active hormone.'),
        ('marrow', 'Active vitamin D helps absorb the calcium that bones need.')]),
    ('cortisol', r'^(bio\.cortisol|blood\.cortisol)(?![a-z0-9])', [
        ('adrenals', 'Cortisol is made by the adrenal glands.'),
        ('hpa', 'The hypothalamus and pituitary gland (ACTH) control how much cortisol the adrenals release; it '
                'follows the time of day, sleep, stress and training.')]),
    ('testosterone', r'^(bio\.testosterone|blood\.testosterone|inj\.testosterone)(?![a-z0-9])', [
        ('testes', 'In men most testosterone is made by the testes (in women by the ovaries and adrenal glands; the '
                   'model is a male body).'),
        ('hpa', 'The pituitary gland (LH) drives testosterone production; long energy deficit or heavy training '
                'can lower it.'),
        ('adrenals', 'The adrenal glands make a small share of testosterone and its precursors.')]),
    ('t_c', r'^blood\.t_c_ratio(?![a-z0-9])', [
        ('testes', 'The testosterone part of the ratio comes mostly from the testes (ovaries and adrenals in women).'),
        ('adrenals', 'The cortisol part of the ratio comes from the adrenal glands. A falling ratio may be related to '
                     'training load and recovery.')]),
    ('bun', r'^(bio\.urea_nitrogen|blood\.bun)(?![a-z0-9])', [
        ('liver', 'The liver makes urea when it breaks down protein (from food or from muscle).'),
        ('kidneys', 'The kidneys clear urea; dehydration also raises it.')]),
]
_ORGAN_LINKS = [(k, re.compile(rx), links) for k, rx, links in ORGAN_LINKS]


def organ_links(metric_id: str) -> dict[str, str]:
    """Region key -> why this blood marker may be related to it ({} when the metric is not a known blood marker)."""
    mid = str(metric_id or '').lower()
    for _k, rx, links in _ORGAN_LINKS:
        if rx.search(mid):
            out: dict[str, str] = {}
            for name, why in links:
                for part in GROUPS.get(name, [name]):
                    out.setdefault(part, why)
            return out
    return {}

WHY = {   # shown in the region panel: why a row is drawn on this part of the body
    'ct_scan': 'Measured on the athlete\'s own CT scan (TotalSegmentator outline). Research only, not a diagnosis.',
    'heart': 'Heart rate, heart-rate variability and pulse describe the heart and its nervous control.',
    'ppg': 'The pulse is measured at the finger or wrist, but it describes the heart beat, so it is drawn on the heart.',
    'lungs': 'Breathing rate and variability describe the lungs and the breathing muscles (diaphragm).',
    'vo2': 'Oxygen uptake depends on the heart pumping and the lungs taking oxygen in, so it is drawn on both.',
    'blood': 'A blood marker is measured in the blood; it is drawn on the great vessels, not on one organ.',
    'ck': 'Creatine kinase leaks from working or damaged muscle into the blood; measured in blood, drawn on the vessels.',
    'kidney': 'Urea nitrogen is cleared by the kidneys, so it is drawn on them.',
    'adrenal': 'Cortisol is made by the adrenal glands, so it is drawn on them.',
    'liver': 'Lactate made by working muscle is cleared mainly by the liver and the heart; measured in blood.',
    'brain_eeg': 'Scalp EEG is drawn on the lobe under each electrode (10-20 placement). It shows where the electrode sits, '
                 'not where the signal comes from.',
    'brain_mind': 'Self-reported mood, stress, motivation, wellbeing and sleep are experiences of the brain and mind; '
                  'drawn on the whole brain.',
    'eda': 'Skin conductance is measured on the hand or wrist (sweat glands). It reflects the sympathetic nervous '
           'system, so it is drawn where the sensor sits. It is not a stress score.',
    'emg': 'Surface EMG is drawn on the muscle group named in the upload protocol (vastus lateralis -> quadriceps). The '
           'thigh groups are schematic: the BodyParts3D thigh sleeve split into front, inner and back thirds.',
    'form': 'Joint angles and running form are drawn on the joint or segment they describe.',
    'strength': 'Strength and sprint results are drawn on the main muscles that produce them.',
    'endurance': 'Endurance speed and economy are drawn on the heart, lungs and legs that produce them.',
    'body': 'Body mass, body fat, food intake and heat describe the whole body, so they are drawn on the skin outline.',
    'gut': 'Food and drink intake is drawn on the stomach.',
    'screen': 'Screening tests are drawn on the side and segment they test.',
    'soreness': 'Soreness is drawn on the body area the athlete rated.',
}

# (pipeline, module or '*', metric_id regex, [parts or groups], why key). The first rule that matches wins.
RULES = [
    # P01 physiological
    ('P01', 'hrv', r'^hrv\.', ['heart'], 'heart'),
    ('P01', 'cardio_response', r'^hr\.', ['heart'], 'heart'),
    ('P01', 'vo2max', r'^(vo2|power)\.', ['heart', 'lungs'], 'vo2'),
    ('P01', 'vo2max', r'^hr\.', ['heart'], 'heart'),
    ('P01', 'lactate', r'^lactate\.hr_', ['heart'], 'heart'),
    ('P01', 'lactate', r'', ['liver', 'thighs'], 'liver'),
    ('P01', 'ppg', r'', ['heart'], 'ppg'),
    ('P01', 'breathing', r'', ['lungs', 'diaphragm'], 'lungs'),
    ('*', '*', r'^bio\.urea_nitrogen', ['kidneys'], 'kidney'),
    ('*', '*', r'^bio\.cortisol', ['adrenals'], 'adrenal'),
    ('*', '*', r'^bio\.creatine_kinase', ['blood'], 'ck'),
    ('*', '*', r'^bio\.', ['blood'], 'blood'),
    # P02 EEG: channel rows are placed per electrode in rows_regions(); the rest on the whole brain
    ('P02', '*', r'', ['brain'], 'brain_eeg'),
    # P03 form and EMG
    ('P03', 'emg', r'_left_', ['@emg_l'], 'emg'),
    ('P03', 'emg', r'_right_', ['@emg_r'], 'emg'),
    ('P03', 'emg', r'', ['@emg_l', '@emg_r'], 'emg'),
    # P09 screening tests before the general joint rules (a hip squeeze test is the adductors, not the hip joint)
    ('P09', 'injury_screen', r'nordic_left', ['hams_l'], 'screen'),
    ('P09', 'injury_screen', r'nordic_right', ['hams_r'], 'screen'),
    ('P09', 'injury_screen', r'nordic', ['hams'], 'screen'),
    ('P09', 'injury_screen', r'hip_add', ['adductors'], 'screen'),
    ('P09', 'injury_screen', r'hip_abd', ['hips'], 'screen'),
    ('P09', 'injury_screen', r'(hop|ybal).*_left', ['leg_l', 'knee_l'], 'screen'),
    ('P09', 'injury_screen', r'(hop|ybal).*_right', ['leg_r', 'knee_r'], 'screen'),
    ('P09', 'injury_screen', r'(hop|ybal)', ['legs', 'knees'], 'screen'),
    ('P09', 'injury_screen', r'reaction', ['brain'], 'brain_mind'),
    ('P09', 'injury_screen', r'add_abd', ['adductors', 'hips'], 'screen'),
    ('*', '*', r'^body\..*_arm_', ['arms'], 'form'),
    ('*', '*', r'^body\..*_ankle', ['feet'], 'form'),
    ('*', '*', r'^body\..*_(rep|shoulder)', ['skin'], 'body'),
    ('*', '*', r'knee', ['knees'], 'form'),
    ('*', '*', r'hip_', ['hips'], 'form'),
    ('*', '*', r'trunk', ['spine'], 'form'),
    ('*', '*', r'foot_angle', ['feet'], 'form'),
    ('*', '*', r'^(vid\.swim|swim\.)', ['arms'], 'form'),
    ('P03', '*', r'', ['legs'], 'form'),
    # P04 performance
    ('P04', 'strength', r'', ['@lift'], 'strength'),
    ('P04', 'sprint', r'', ['quads', 'hams', 'legs'], 'strength'),
    ('P04', 'endurance', r'(m_per_beat|o2_cost)', ['heart', 'lungs'], 'endurance'),
    ('P04', 'endurance', r'', ['legs'], 'endurance'),
    # P05 recovery
    ('P05', 'sleep', r'', ['brain'], 'brain_mind'),
    ('P05', 'sleep_study', r'', ['brain'], 'brain_mind'),
    ('P05', 'wellness', r'', ['brain'], 'brain_mind'),
    ('P05', 'perceived_recovery', r'', ['brain'], 'brain_mind'),
    ('P05', 'soreness', r'lower', ['thighs', 'legs'], 'soreness'),
    ('P05', 'soreness', r'upper', ['arms', 'chest'], 'soreness'),
    ('P05', 'soreness', r'', ['skin'], 'soreness'),
    ('P05', 'morning_hr', r'', ['heart'], 'heart'),
    ('P05', 'recovery_blood', r'^blood\.bun', ['kidneys'], 'kidney'),
    ('P05', 'recovery_blood', r'^blood\.cortisol', ['adrenals'], 'adrenal'),
    ('P05', 'recovery_blood', r'^blood\.ck', ['blood'], 'ck'),
    ('P05', 'recovery_blood', r'', ['blood'], 'blood'),
    # P06 psychological
    ('P06', 'eda', r'', ['hands'], 'eda'),
    ('P06', '*', r'', ['brain'], 'brain_mind'),
    # P07 nutrition, P08 environment
    ('P07', '*', r'^diet\.', ['stomach'], 'gut'),
    ('P07', '*', r'', ['skin'], 'body'),
    ('P08', '*', r'^travel\.', ['brain'], 'brain_mind'),
    ('P08', '*', r'', ['skin'], 'body'),
    # P09 injury prevention
    ('P09', 'injury_eeg', r'', ['brain'], 'brain_eeg'),
    ('P09', 'injury_blood', r'^inj\.ck', ['blood'], 'ck'),
    ('P09', 'injury_blood', r'', ['blood'], 'blood'),
    # P11 competition
    ('P11', '*', r'^comp\.(weight|e1rm)', ['thighs', 'arms'], 'strength'),
    ('P11', '*', r'^(vid|body)\.run', ['legs'], 'form'),
    ('P11', '*', r'^body\.cyc', ['legs'], 'form'),
    ('P11', '*', r'', ['skin'], 'body'),
]
_RULES = [(p, m, re.compile(rx), parts, why) for p, m, rx, parts, why in RULES]

# EMG protocol -> limb segment of the named muscle (protocol names come from the upload, e.g. vastus_lateralis_squat)
EMG_SEGMENT = [
    (r'gastroc|soleus|tibialis|calf|peroneus|shin', 'leg'),
    (r'biceps_brachii|triceps|deltoid|brachi|forearm|wrist|flexor_carpi|extensor_carpi|arm', 'arm'),
    (r'pector|chest', 'chest'),
    (r'glute|hip', 'hip'),
    (r'biceps_femoris|semitend|semimem|hamstring', 'hams'),
    (r'adductor|gracilis', 'adductors'),
    (r'', 'quads'),        # vastus lateralis/medialis, rectus femoris, quadriceps, the default protocol
]
LIFT_SEGMENT = [
    (r'bench|press|pull|row|chin|dip|curl|push', ['arms', 'chest']),
    (r'deadlift|hinge|rdl|good_morning', ['hams', 'hips']),
    (r'', ['quads', 'hips']),   # squat, clean, lunge, leg press, unknown
]


def expand(names: list[str]) -> list[str]:
    out: list[str] = []
    for n in names:
        for p in GROUPS.get(n, [n]):
            if p not in out:
                out.append(p)
    return out


def rows_regions(row: dict, report: dict) -> tuple[list[str], str]:
    """Scene parts a row is drawn on, and the why key. [] = not drawn (listed under 'Not placed')."""
    pid = report.get('pipeline_id') or row.get('pipeline_id') or ''
    mod = report.get('module_id') or row.get('module_id') or ''
    mid = str(row.get('metric_id') or '')
    if pid == 'P02':
        m = eeg_map.EEG_CHANNEL.match(mid)
        if m:
            parts = anatomy.electrode_parts(eeg_map.channel_key(m.group(1)))
            return parts, 'brain_eeg'
    if pid == 'P07' and mod == 'ct_scan':            # CT scan (ANAT-004, off unless ATLAS_ANAT004=1): the structure's region
        from . import anat
        lab = mid.split('.', 2)[2] if mid.count('.') >= 2 else ''
        region = (anat.label_map()['rows'].get(lab) or {}).get('body_region')
        if mid == 'ct.hu.liver_minus_spleen':
            region = 'liver'
        return (expand([region]), 'ct_scan') if region else ([], '')
    proto = str(row.get('protocol') or report.get('protocol') or '').lower()
    for p, mo, rx, names, why in _RULES:
        if p not in ('*', pid) or mo not in ('*', mod) or not rx.search(mid):
            continue
        out = []
        for n in names:
            if n.startswith('@emg_'):
                seg = next(s for r, s in EMG_SEGMENT if re.search(r, proto))
                out.append(f'{seg}_{n[-1]}')
            elif n == '@lift':
                out += next(s for r, s in LIFT_SEGMENT if re.search(r, proto + ' ' + mid))
            else:
                out.append(n)
        return expand(out), why
    return [], ''


# ------------------------------------------------------------------ statistics per metric

def _f(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _day(d) -> date | None:
    try:
        return date.fromisoformat(str(d)[:10])
    except (TypeError, ValueError):
        return None


def change_sd(series: list[dict]) -> float | None:
    """Change since the previous test session in baseline SDs: z(latest) - z(previous). Both z come from the pipeline's
    own comparison (in its own transform, e.g. log), so with the same baselines this equals (x2 - x1) / SD."""
    if len(series) < 2:
        return None
    a, b = _f(series[-2].get('z')), _f(series[-1].get('z'))
    if a is None or b is None:
        return None
    return b - a


def trend(series: list[dict]) -> dict:
    """Kendall's tau of value against date over the test sessions, and the OLS slope per 30 days in baseline SDs."""
    pts = [(_day(s.get('date')), _f(s.get('value'))) for s in series]
    pts = [(d, v) for d, v in pts if d is not None and v is not None]
    n = len(pts)
    if n < TREND_MIN:
        return {'n': n, 'direction': 'too_few', 'text': f'Needs {TREND_MIN} test sessions for a trend ({n} so far).'}
    x = np.array([(d - pts[0][0]).days for d, _ in pts], float)
    y = np.array([v for _, v in pts], float)
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        return {'n': n, 'direction': 'steady', 'tau': 0.0, 'p': 1.0, 'slope_sd_30d': 0.0, 'text': 'No change across sessions.'}
    tau, p = stats.kendalltau(x, y)
    slope = float(np.polyfit(x, y, 1)[0]) * 30
    zs = [_f(s.get('z')) for s in series if _day(s.get('date')) is not None and _f(s.get('value')) is not None]
    slope_sd = float(np.polyfit(x, np.array(zs, float), 1)[0]) * 30 if all(z is not None for z in zs) else None
    if not (math.isfinite(tau) and math.isfinite(p)):
        tau, p = 0.0, 1.0
    direction = ('rising' if tau > 0 else 'falling') if p < 0.05 else 'steady'
    text = {'rising': 'Rising across sessions', 'falling': 'Falling across sessions',
            'steady': 'No clear trend (Kendall p >= 0.05)'}[direction]
    return {'n': n, 'direction': direction, 'tau': round(float(tau), 3), 'p': round(float(p), 4),
            'slope_per_30d': round(slope, 4), 'slope_sd_30d': None if slope_sd is None else round(slope_sd, 3), 'text': text}


def status_of(row: dict) -> str:
    return eeg_map.status_of(row.get('flag'))


def _side_pair(mid: str) -> tuple[str, str] | None:
    m = re.search(r'_(left|right)(?=_|$)', mid)
    return (mid[:m.start()] + '_{side}' + mid[m.end():], m.group(1)) if m else None


def symmetry(left: float | None, right: float | None) -> float | None:
    """Signed symmetry index (Robinson 1987): 100 * (L - R) / mean(L, R). Positive = left higher."""
    if left is None or right is None or left <= 0 or right <= 0:      # only for positive quantities (RMS, force, distance)
        return None
    return 100.0 * (left - right) / ((left + right) / 2.0)


# ------------------------------------------------------------------ the athlete's body

def _metric_key(report: dict, row: dict) -> str:
    sub = report.get('submodule') or ''
    return f'{report.get("pipeline_id")}/{report.get("module_id")}{"/" + sub if sub else ""}|{row.get("metric_id")}'


def _label(row: dict, report: dict) -> str:
    m = eeg_map.EEG_CHANNEL.match(str(row.get('metric_id') or '')) if report.get('pipeline_id') == 'P02' else None
    if m:                                    # "shared.channel.EEG P3.alpha_relative" -> "EEG P3: alpha relative power (%)"
        stat = m.group(2).replace('_relative', ' relative power (%)').replace('_', ' ')
        return f'EEG {eeg_map.channel_key(m.group(1))}: {stat}'
    return row.get('label') or row.get('metric_id')


def eeg_shown(row: dict, report: dict) -> bool:
    """P02 EEG on the body: only each electrode's usual statistic for the test (sleep delta, oddball and resting alpha,
    motor imagery beta, as relative power). An EEG report has ~37 statistics per electrode plus quality checks; lighting
    a lobe when any of them moves lights nearly everything (anatomy.DEFAULT_STAT). The full list stays in the report and
    the 3D Brain tab, and the brain plays through the recording window by window."""
    if (report.get('pipeline_id') or row.get('pipeline_id')) != 'P02':
        return True
    m = eeg_map.EEG_CHANNEL.match(str(row.get('metric_id') or ''))
    stat = anatomy.DEFAULT_STAT.get(report.get('submodule') or 'unspecified', anatomy.DEFAULT_STAT['unspecified'])[0]
    return bool(m) and str(row.get('metric_id')).endswith('.' + stat)


def build(reports: list[dict]) -> dict:
    """reports: the athlete's active reports (references excluded), each with 'evidence' rows.
    Returns regions, metrics with their series, and one frame per test session date (all of them)."""
    parts_all = human_atlas.regions()
    labels = {k: v[0] for k, v in parts_all.items()}
    groups = {k: v[1] for k, v in parts_all.items()}
    metrics: dict[str, dict] = {}
    singles: list[dict] = []
    unplaced: dict[str, dict] = {}
    eeg_hidden = 0
    for rep in reports:
        rdate = str(rep.get('measurement_date') or rep.get('created_at') or '')[:10]
        if rep.get('role') != 'comparison':
            parts = sorted({p for row in rep.get('evidence') or [] for p in rows_regions(row, rep)[0]})
            singles.append({'pipeline_id': rep.get('pipeline_id'), 'module_id': rep.get('module_id'), 'date': rdate,
                            'title': rep.get('title'), 'report_id': rep.get('report_id'), 'parts': parts})
            continue
        for row in rep.get('evidence') or []:
            if not eeg_shown(row, rep):
                eeg_hidden += 1
                continue
            parts, why = rows_regions(row, rep)
            key = _metric_key(rep, row)
            if not parts:
                unplaced.setdefault(key, {'metric_id': row.get('metric_id'), 'label': row.get('label'),
                                          'pipeline_id': rep.get('pipeline_id')})
                continue
            m = metrics.setdefault(key, {'key': key, 'metric_id': row.get('metric_id'), 'label': _label(row, rep),
                                         'unit': row.get('unit'), 'pipeline_id': rep.get('pipeline_id'),
                                         'module_id': rep.get('module_id'), 'parts': parts, 'why': why, 'series': [],
                                         'organs': organ_links(row.get('metric_id'))})
            m['series'].append({
                'date': str(row.get('date') or rdate)[:10], 'value': _f(row.get('value')), 'z': _f(row.get('z')),
                'flag': row.get('flag'), 'status': status_of(row), 'baseline': _f(row.get('baseline')),
                'baseline_sd': _f(row.get('baseline_sd')), 'baseline_low': _f(row.get('baseline_low')),
                'baseline_high': _f(row.get('baseline_high')), 'baseline_n': row.get('baseline_n'),
                'quality': row.get('quality'), 'synthetic': bool(row.get('synthetic')), 'report_id': rep.get('report_id'),
                'report_title': rep.get('title'), 'created_at': str(rep.get('created_at') or '')})
    for m in metrics.values():          # one point per test date: the newest report of that date
        by_date: dict[str, dict] = {}
        for s in sorted(m['series'], key=lambda s: (s['date'], s['created_at'])):
            by_date[s['date']] = s
        m['series'] = [by_date[d] for d in sorted(by_date)]
    dates = sorted({s['date'] for m in metrics.values() for s in m['series'] if _day(s['date'])} |
                   {s['date'] for s in singles if _day(s['date'])})
    frames = [frame(metrics, singles, d) for d in dates]
    used = sorted({p for m in metrics.values() for p in m['parts']})
    return {
        'regions': {k: {'label': labels[k], 'group': groups[k]} for k in labels},
        'why': WHY, 'metrics': metrics, 'frames': frames, 'dates': dates, 'used_parts': used,
        'unplaced': list(unplaced.values()), 'singles': singles,
        'synthetic': any(s['synthetic'] for m in metrics.values() for s in m['series']),
        'link_days': LINK_DAYS, 'trend_min': TREND_MIN, 'eeg_hidden': eeg_hidden,
    }


def _worse(a: dict | None, b: dict) -> dict:
    if a is None:
        return b
    ra, rb = eeg_map.STATUS_RANK.get(a['status'], 0), eeg_map.STATUS_RANK.get(b['status'], 0)
    if ra != rb:
        return b if rb > ra else a
    return b if abs(b.get('z') or 0) > abs(a.get('z') or 0) else a


def frame(metrics: dict, singles: list[dict], when: str) -> dict:
    """The body as of one date: each metric's latest test session on or before it, summarised per region and layer."""
    day = _day(when)
    regions: dict[str, dict] = {}
    rows = {}
    for key, m in metrics.items():
        upto = [s for s in m['series'] if _day(s['date']) and _day(s['date']) <= day]
        if not upto:
            continue
        last = upto[-1]
        ch = change_sd(upto)
        tr = trend(upto)
        rows[key] = {'status': last['status'], 'z': last['z'], 'date': last['date'], 'change_sd': ch, 'trend': tr,
                     'baseline_n': last['baseline_n'], 'quality': last['quality'], 'n_sessions': len(upto),
                     'age_days': (day - _day(last['date'])).days}
        for part in m['parts']:
            r = regions.setdefault(part, {'metrics': [], 'z': None, 'change': None, 'trend': None, 'asym': None,
                                          'coverage': None})
            r['metrics'].append(key)
            r['z'] = _worse(r['z'], {'status': last['status'], 'z': last['z'], 'metric': key})
            if ch is not None and (r['change'] is None or abs(ch) > abs(r['change']['value'])):
                r['change'] = {'value': round(ch, 3), 'metric': key}
            if tr.get('direction') in ('rising', 'falling'):
                s = tr.get('slope_sd_30d') or 0
                if r['trend'] is None or abs(s) > abs(r['trend']['slope_sd_30d'] or 0):
                    r['trend'] = {'direction': tr['direction'], 'slope_sd_30d': tr.get('slope_sd_30d'), 'metric': key}
            elif r['trend'] is None and tr.get('direction') == 'steady':
                r['trend'] = {'direction': 'steady', 'slope_sd_30d': 0, 'metric': key}
            n = last['baseline_n'] if isinstance(last['baseline_n'], int) else 0
            cov = r['coverage'] or {'min_baselines': n, 'limited': False}
            cov['min_baselines'] = min(cov['min_baselines'], n)
            cov['limited'] = cov['limited'] or (last['quality'] not in (None, 'valid'))
            r['coverage'] = cov
    # left/right pairs: signed symmetry index from the two sides of the same measure
    asym = []
    for key, m in metrics.items():
        pair = _side_pair(str(m['metric_id']))
        if not pair or pair[1] != 'left' or key not in rows:
            continue
        other = key.replace(m['metric_id'], pair[0].format(side='right'))
        if other not in rows:
            continue
        lv = next((s['value'] for s in reversed(metrics[key]['series']) if s['date'] == rows[key]['date']), None)
        rv = next((s['value'] for s in reversed(metrics[other]['series']) if s['date'] == rows[other]['date']), None)
        si = symmetry(lv, rv)
        if si is None:
            continue
        label = re.sub(r'\s*\((left|right)\)|\b(left|right)\b\s*', ' ', str(m['label']), flags=re.I).strip()
        item = {'left': key, 'right': other, 'si_pct': round(si, 2), 'label': re.sub(r'\s+', ' ', label).strip(' ,')}
        asym.append(item)
        for part in m['parts'] + metrics[other]['parts']:
            r = regions.get(part)
            if r is not None and (r['asym'] is None or abs(si) > abs(r['asym']['si_pct'])):
                r['asym'] = item
    # cross-pipeline links: regions of different pipelines flagged within LINK_DAYS of each other (and of this date)
    hot = []
    for key, row in rows.items():
        if row['status'] == 'outside' and row['age_days'] <= LINK_DAYS:
            hot.append((key, metrics[key]['pipeline_id'], _day(row['date']), metrics[key]['parts']))
    links: dict[tuple, dict] = {}
    for i, (ka, pa, da, parts_a) in enumerate(hot):
        for kb, pb, db, parts_b in hot[i + 1:]:
            if pa == pb or abs((da - db).days) > LINK_DAYS:
                continue
            a, b = _anchor(parts_a), _anchor(parts_b)
            if a == b:
                continue
            k = tuple(sorted((a, b)))
            ln = links.setdefault(k, {'a': k[0], 'b': k[1], 'metrics': [], 'pipelines': []})
            for kk, pp in ((ka, pa), (kb, pb)):
                if kk not in ln['metrics']:
                    ln['metrics'].append(kk)
                if pp not in ln['pipelines']:
                    ln['pipelines'].append(pp)
    single_here = [s for s in singles if _day(s['date']) and _day(s['date']) <= day]
    return {'date': when, 'regions': regions, 'rows': rows, 'asym': asym, 'links': list(links.values()),
            'organs': organs_of(metrics, rows),
            'singles': len(single_here), 'single_parts': sorted({p for s in single_here for p in s.get('parts', [])} - set(regions))}


def organs_of(metrics: dict, rows: dict) -> dict:
    """Organ activity from the blood markers on this date: per organ, every linked marker's latest z and the worst one."""
    out: dict[str, dict] = {}
    for key, row in rows.items():
        for part, why in (metrics[key].get('organs') or {}).items():
            o = out.setdefault(part, {'z': None, 'markers': []})
            o['markers'].append({'metric': key, 'why': why, 'z': row['z'], 'status': row['status']})
            o['z'] = _worse(o['z'], {'status': row['status'], 'z': row['z'], 'metric': key})
    return out


def _anchor(parts: list[str]) -> str:
    """One part to draw a link from: a whole brain is anchored on the left frontal lobe, sided pairs on the left."""
    if all(p in BRAIN for p in parts):
        return 'frontal_l' if 'frontal_l' in parts or len(parts) > 2 else parts[0]
    return parts[0]
