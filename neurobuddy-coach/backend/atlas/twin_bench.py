"""Benchmarks beside the digital twin (owner 2026-12-21 22:30Z: "include the ideal numbers as the bench mark and show how
far certain measurements are from the ideal").

The values come from the same P03/P11 engines as the reports (gait.analyze_track for running, sport_form.movement for
lifting, cycling and swimming), so the twin and the reports never disagree. Every benchmark has a checked source.
Where research has no single ideal, a typical range or a rule is shown with the words "no single ideal", and swimming
shows none: inventing one would break the Atlas rule "never invent values". The coach's own reference footage
(shelves with role 'reference' of the same part) is the second benchmark when there is any.

Sources checked 2026-12-21 (abstracts and secondary citations; PMC, core.ac.uk and journal hosts are blocked in the build
sandbox, so the full texts were not read):
- Running: gait.LITERATURE / gait.REF_SOURCES (Folland 2017, Heiderscheit 2011, Moore 2016, Souza 2016), as in the P03
  report's "Comparison with the running-form reference".
- Cycling: Ferrer-Roca V, Roig A, Galilea P, Garcia-Lopez J. Influence of saddle height on lower limb kinematics in
  well-trained cyclists: static vs. dynamic evaluation in bike fitting. J Strength Cond Res 2012;26(11):3025-3029:
  30-40 deg knee flexion at bottom dead centre measured DYNAMICALLY (while pedalling). Static guidance is 25-35 deg
  (Holmes JC, Pruitt AL, Whalen NJ. Lower extremity overuse in bicycling. Clin Sports Med 1994;13(1):187-203); a later
  review (Bini, Hume & Croft, Sports Med 2011;41(6):463-476) is cited for 25-30 deg. Not universally agreed.
- Lifting (back squat): no single ideal depth for training. The competition depth rule (IPF Technical Rules: the top
  surface of the legs at the hip joint lower than the top of the knees) is shown as a RULE, approximated in a side view
  as the thigh (hip to knee) at or past horizontal, i.e. 90 deg from vertical. Referees judge it by eye.
"""
from __future__ import annotations

import numpy as np

from . import gait, sport_form

SHORT = {'folland': 'Folland 2017', 'heiderscheit': 'Heiderscheit 2011', 'moore': 'Moore 2016', 'souza': 'Souza 2016',
         'ferrer_roca': 'Ferrer-Roca 2012', 'holmes': 'Holmes 1994', 'bini': 'Bini 2011', 'ipf': 'IPF rules'}
SOURCES = {
    **{k: {'cite': c, 'url': u} for k, (c, u) in gait.REF_SOURCES.items()},
    'ferrer_roca': {'cite': 'Ferrer-Roca V, Roig A, Galilea P, Garcia-Lopez J. Influence of saddle height on lower limb kinematics '
                            'in well-trained cyclists: static vs. dynamic evaluation in bike fitting. J Strength Cond Res '
                            '2012;26(11):3025-3029.', 'url': 'https://doi.org/10.1519/JSC.0b013e318245c09d'},
    'holmes': {'cite': 'Holmes JC, Pruitt AL, Whalen NJ. Lower extremity overuse in bicycling. Clin Sports Med '
                       '1994;13(1):187-203.', 'url': None},
    'bini': {'cite': 'Bini R, Hume PA, Croft JL. Effects of bicycle saddle height on knee injury risk and cycling performance. '
                     'Sports Med 2011;41(6):463-476.', 'url': 'https://pubmed.ncbi.nlm.nih.gov/21615188/'},
    'ipf': {'cite': 'International Powerlifting Federation, Technical Rules: squat depth (top surface of the legs at the hip '
                    'joint lower than the top of the knees).', 'url': None},
}
RUN_ROWS = ('cadence_spm', 'contact_time_ms', 'duty_factor_pct', 'knee_flex_peak_deg', 'trunk_lean_deg',
            'foot_angle_contact_deg', 'vertical_osc_pct_leg', 'hip_ext_peak_deg')
RUN_SPEED = (9.0, 13.0)          # same gate as the P03 report: the cohort ran 10-12 km/h
NO_IDEAL = 'No single ideal: research links technique to economy only weakly, and findings conflict (Moore 2016).'


def _f(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def distance(value, bench: dict) -> dict:
    """How far a value is from its benchmark. mean_sd: difference and z; range: 0 inside, else degrees past the nearer
    edge; at_least: how far short of (negative) or past (positive) the line; none: not compared."""
    if value is None:
        return {'value': None, 'z': None, 'text': 'not measured'}
    kind = bench['kind']
    if kind == 'mean_sd':
        d = value - bench['mean']
        z = d / bench['sd'] if bench.get('sd') else None
        pos = gait.lit_position(value, bench['mean'], bench.get('sd'))
        return {'value': round(d, 2), 'z': round(z, 2) if z is not None else None,
                'text': f'{d:+.1f} from the mean ({pos})'}
    if kind == 'range':
        lo, hi = bench['low'], bench['high']
        if value < lo:
            return {'value': round(value - lo, 2), 'z': None, 'text': f'{lo - value:.1f} below the range'}
        if value > hi:
            return {'value': round(value - hi, 2), 'z': None, 'text': f'{value - hi:.1f} above the range'}
        return {'value': 0.0, 'z': None, 'text': 'inside the range'}
    if kind == 'at_least':
        d = value - bench['line']
        return {'value': round(d, 2), 'z': None,
                'text': f'{-d:.1f} short of the line' if d < 0 else f'{d:.1f} past the line (meets it)'}
    return {'value': None, 'z': None, 'text': 'not compared (no published ideal)'}


def _row(key, label, unit, value, bench, says, sources, compared=True, why=''):
    compared = compared and bench['kind'] != 'none'
    return {'key': key, 'label': label, 'unit': unit, 'value': None if value is None else round(value, 2),
            'benchmark': bench, 'distance': distance(value if compared else None, bench) if compared else
            {'value': None, 'z': None, 'text': why or 'not compared (no published ideal)'}, 'compared': compared and value is not None,
            'says': says, 'sources': list(sources)}


def values(track: dict, sport: str) -> dict:
    """The benchmark measures of one clip, from the same engines as the P03/P11 reports."""
    if sport == 'running':
        res = gait.analyze_track(track)
        return {k.split('.')[1]: _f(v) for k, v in res['values'].items() if k.count('.') >= 2}
    vals, _notes, _extra = sport_form.movement(track, sport)
    return {k: _f(v) for k, v in vals.items()}


def benchmarks(track: dict, sport: str, motion: dict | None = None) -> dict:
    """Rows: measure, value, benchmark (kind + numbers + source), how far, and what the research says. `motion` (the
    twin's own angles, twin.motion) adds the squat-depth row for lifting."""
    try:
        v = values(track, sport)
    except Exception as exc:  # noqa: BLE001 (AdapterInputError / ValueError: the clip cannot be measured)
        return {'rows': [], 'note': f'The benchmark measures could not be taken from this clip: {exc}', 'values': {}}
    rows = []
    if sport == 'running':
        speed = _f((track.get('meta') or {}).get('speed_kmh'))
        ok = speed is not None and RUN_SPEED[0] <= speed <= RUN_SPEED[1]
        why = ('not compared: running speed not given (the cohort ran 10-12 km/h)' if speed is None else
               f'not compared: {speed:g} km/h is outside the cohort\'s 10-12 km/h')
        units = {m.metric_id.split('.')[1]: (m.label, m.unit) for m in gait.METRICS if m.metric_id.endswith('.pose2d')}
        for key in RUN_ROWS:
            mean, sd, cohort, says, src = gait.LITERATURE[key]
            label, unit = units.get(key, (key, ''))
            bench = ({'kind': 'mean_sd', 'mean': mean, 'sd': sd, 'text': f'{mean:g} +- {sd:g} {unit}', 'group': cohort}
                     if mean is not None else {'kind': 'none', 'text': 'no number published for this measure', 'group': cohort})
            rows.append(_row(key, label, unit, v.get(key), bench, says, src, compared=ok and mean is not None,
                             why=why if mean is not None else 'not compared: no published number for this measure'))
        note = (NO_IDEAL + ' Published values are typical of trained runners measured in 3D; these values are 2D from one '
                'side camera. A reference for coaching conversations, not a target or a diagnosis.')
    elif sport == 'cycling':
        bdc = v.get('vid.cyc_knee_bdc_deg')
        rows.append(_row('knee_bdc', 'Knee flexion at the bottom of the pedal stroke (while pedalling)', 'deg', bdc,
                         {'kind': 'range', 'low': 30.0, 'high': 40.0, 'text': '30-40 deg measured while pedalling',
                          'group': 'well-trained cyclists, 2D video while pedalling (Ferrer-Roca 2012)'},
                         'Recommended for a dynamic (pedalling) measurement. Static bike fits use 25-35 deg (Holmes 1994; '
                         '25-30 deg in Bini 2011), and pedalling angles run several degrees higher than static ones, so the '
                         'two are not the same measure. Ranges differ between sources: a bike fitter should decide.',
                         ('ferrer_roca', 'holmes', 'bini')))
        rows.append(_row('knee_tdc', 'Knee flexion at the top of the pedal stroke', 'deg', v.get('vid.cyc_knee_tdc_deg'),
                         {'kind': 'none', 'text': 'no published ideal'}, 'Depends on crank length and saddle height.', ()))
        note = 'Saddle-height guidance comes from knee angle at the bottom of the stroke. It is a fitting range, not a diagnosis.'
    elif sport == 'weightlifting':
        thigh = None
        if motion:
            tops = [np.nanpercentile(a, 98) for a in (np.array([np.nan if x is None else x for x in motion['frames']['angles'][s]],
                                                               float) for s in ('thigh_l', 'thigh_r')) if np.isfinite(a).any()]
            thigh = float(max(tops)) if tops else None
        rows.append(squat_depth_row(thigh))
        rows.append(_row('knee_max', 'Deepest knee flexion', 'deg', v.get('vid.lift_knee_max_deg'),
                         {'kind': 'none', 'text': 'no single ideal depth for training'},
                         'Squat depth is chosen for the goal of the training and the athlete\'s mobility.', ()))
        rows.append(_row('trunk_max', 'Largest trunk lean', 'deg', v.get('vid.lift_trunk_max_deg'),
                         {'kind': 'none', 'text': 'no single ideal (depends on bar position and body proportions)'},
                         'High-bar and low-bar squats lean differently.', ()))
        note = ('There is no single ideal squat for training. The competition depth line is a rule, not an ideal; the '
                'thigh angle comes from the twin\'s own side-view angles (98th percentile, the deeper side).')
    else:   # swimming
        rows.append(_row('stroke_rate', 'Stroke rate', 'cycles/min', v.get('vid.swim_stroke_rate_cpm'),
                         {'kind': 'none', 'text': 'no single ideal'},
                         'Stroke rate depends on event, distance, speed and level; it is compared with the athlete\'s own '
                         'earlier sessions in P03, together with distance per stroke cycle.', ()))
        note = 'No published single ideal for these side-view measures, so none is shown.'
    return {'rows': rows, 'note': note, 'values': {r['key']: r['value'] for r in rows},
            'sources': {k: {**SOURCES[k], 'short': SHORT[k]} for k in sorted({s for r in rows for s in r['sources']})}}


def squat_depth_row(thigh_max_deg):
    """Competition depth line (IPF rule, approximated in 2D as the thigh horizontal, 90 deg from vertical)."""
    return _row('thigh_depth', 'Thigh angle at the bottom (from vertical; 90 = thigh horizontal)', 'deg', thigh_max_deg,
                {'kind': 'at_least', 'line': 90.0, 'text': 'at least about 90 deg (competition depth)',
                 'group': 'powerlifting competition rule, judged by eye'},
                'A RULE for competition, not an ideal for training: the hip crease must go below the top of the knee. '
                'From one side camera this is approximated as the hip-to-knee line at or past horizontal.', ('ipf',))


def with_reference(rows: list[dict], refs: list[dict]) -> list[dict]:
    """Add the coach's reference footage (same part, role 'reference'): mean, SD and z per row, gait's SD floor."""
    for r in rows:
        xs = [x['values'].get(r['key']) for x in refs if x.get('values', {}).get(r['key']) is not None]
        if not xs:
            r['reference'] = None
            continue
        mean = float(np.mean(xs))
        sd = float(np.std(xs, ddof=1)) if len(xs) >= 2 else None
        floor = gait.REF_MIN_SD.get(r['key'])
        sd_used = max(sd, floor) if (sd is not None and floor) else sd
        z = (r['value'] - mean) / sd_used if (r['value'] is not None and sd_used) else None
        r['reference'] = {'n': len(xs), 'mean': round(mean, 2), 'sd': round(sd, 2) if sd is not None else None,
                          'z': round(z, 2) if z is not None else None,
                          'text': ('needs 2 or more reference clips' if z is None else
                                   'outside the reference footage (more than 2 SD)' if abs(z) > gait.REF_Z else
                                   'within the reference footage'),
                          'labels': [x['label'] for x in refs if x.get('values', {}).get(r['key']) is not None]}
    return rows
