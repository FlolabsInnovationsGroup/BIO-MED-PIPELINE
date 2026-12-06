"""P11 Competition: athletic comparison per sport and event, with an optional video of the movement
(owner request 2026-12-06 00:35Z).

Each baseline or testing session is one performance in one sport and event: a time over a distance (running,
cycling, swimming, rowing) or a weight lifted (weightlifting / strength). The protocol key is the sport plus the
event, so a 5000 m run is only compared with other 5000 m runs and a back squat with other back squats.

Video (optional, side view, camera still, whole body in frame): pose tracking with the P03 engine (MediaPipe Pose,
2D, uncalibrated). What is measured depends on the sport:
- running: the P03 gait values (cadence, contact time at 50+ fps, knee flexion, trunk lean, vertical oscillation),
  with the published running-form reference (Folland et al. 2017) shown in P03;
- cycling: knee flexion at the bottom of the pedal stroke (the published fitting range is about 25-35 degrees:
  Bini, Hume & Croft, Sports Med 2011;41:463-476; Holmes et al. 1994) and at the top of the stroke;
- weightlifting / strength: deepest knee and hip flexion and the largest trunk lean in the clip (depth and posture
  against the athlete's own baseline lifts; no single "correct" angle exists across athletes);
- swimming: the video is kept for the coach to watch but is not analysed: pose models trained on land images track
  swimmers poorly through water, splashes and reflections, so the numbers would not be trustworthy.
The "standard" each video is compared with is the athlete's own baseline videos of the same event (same as every
other pipeline), plus the published reference where one exists.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from . import gait, render
from .adapter_base import AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .perf_common import VIDEO_DEFAULTS, date as _date, num as _num, read_entry, split_files, truthy
from .recovery import _TypedAdapter
from .render import esc, num

FAMILY = 'p11'
SPORTS = {'running': 'timed', 'cycling': 'timed', 'swimming': 'timed', 'rowing': 'timed', 'weightlifting': 'lift', 'other_timed': 'timed'}
SPORT_LABEL = {'running': 'Running', 'cycling': 'Cycling', 'swimming': 'Swimming', 'rowing': 'Rowing',
               'weightlifting': 'Weightlifting / strength', 'other_timed': 'Other timed event'}
RUN_KEYS = ('cadence_spm', 'contact_time_ms', 'knee_flex_peak_deg', 'trunk_lean_deg', 'vertical_osc_pct_leg')
CYCLE_BDC = (25.0, 35.0)

METRICS = [
    MetricConfig('comp.time_s', 'Time', 's'),
    MetricConfig('comp.speed_ms', 'Average speed', 'm/s'),
    MetricConfig('comp.pace_s_per_km', 'Pace', 's/km'),
    MetricConfig('comp.weight_kg', 'Weight lifted', 'kg'),
    MetricConfig('comp.e1rm_kg', 'Estimated 1RM (Epley)', 'kg'),
    MetricConfig('vid.run_cadence_spm', 'Running cadence (video)', 'steps/min'),
    MetricConfig('vid.run_contact_time_ms', 'Ground contact time (video)', 'ms'),
    MetricConfig('vid.run_knee_flex_peak_deg', 'Peak knee flexion in contact (video)', 'deg'),
    MetricConfig('vid.run_trunk_lean_deg', 'Trunk forward lean, running (video)', 'deg', pct_meaningful=False),
    MetricConfig('vid.run_vertical_osc_pct_leg', 'Vertical oscillation (video)', '% leg length'),
    MetricConfig('vid.cyc_knee_bdc_deg', 'Knee flexion at the bottom of the pedal stroke (video)', 'deg', pct_meaningful=False),
    MetricConfig('vid.cyc_knee_tdc_deg', 'Knee flexion at the top of the pedal stroke (video)', 'deg', pct_meaningful=False),
    MetricConfig('vid.lift_knee_max_deg', 'Deepest knee flexion (video)', 'deg', pct_meaningful=False),
    MetricConfig('vid.lift_hip_max_deg', 'Deepest hip flexion (video)', 'deg', pct_meaningful=False),
    MetricConfig('vid.lift_trunk_max_deg', 'Largest trunk lean (video)', 'deg', pct_meaningful=False),
]
KIND_BY_METRIC.update({m.metric_id: 'measured' for m in METRICS})
KIND_BY_METRIC.update({m.metric_id: 'video-derived' for m in METRICS if m.metric_id.startswith('vid.')})
KIND_BY_METRIC.update({'comp.speed_ms': 'measured-derived', 'comp.pace_s_per_km': 'measured-derived', 'comp.e1rm_kg': 'measured-derived'})


def slug(s: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', s.lower()).strip('_')[:40]


def angles_from_track(track: dict, sport: str) -> tuple[dict, list[str]]:
    """Cycling and lifting angles from a pose track (P03 cleaning: gaps, resampling, low-pass)."""
    t, seg, _, vis = gait._clean(track)
    side = 'left' if vis['left_knee'] + vis['left_hip'] >= vis['right_knee'] + vis['right_hip'] else 'right'
    face = seg['nose'][:, 0] - (seg['left_ear'][:, 0] + seg['right_ear'][:, 0]) / 2
    d = 1 if np.nanmedian(face) >= 0 else -1
    js = gait.joint_series(seg, d)
    knee = js[f'knee_{side}']
    knee = knee[np.isfinite(knee)]
    if len(knee) < 30:
        raise AdapterInputError('The joints were not tracked long enough (side view, whole body in frame).')
    notes = [f'Angles from the {side} side (the side nearer the camera).']
    if sport == 'cycling':
        return {'vid.cyc_knee_bdc_deg': float(np.percentile(knee, 5)), 'vid.cyc_knee_tdc_deg': float(np.percentile(knee, 95))}, notes
    hip = js[f'hip_{side}']
    trunk = np.abs(js['trunk'])
    return {'vid.lift_knee_max_deg': float(np.percentile(knee, 98)), 'vid.lift_hip_max_deg': float(np.nanpercentile(hip, 98)),
            'vid.lift_trunk_max_deg': float(np.nanpercentile(trunk, 98))}, notes


class CompetitionAdapter(_TypedAdapter):
    pipeline_id = 'P11'
    module_id, name, part, noun = 'event', 'Sport and event performance', 'event', 'performance'
    engine_version = 'atlas-competition/1.0.0'
    metrics = METRICS
    suffixes = ('.json',) + gait.VIDEO_SUFFIXES
    entry_form = 'event'
    entry_options = {'sports': [{'id': k, 'label': SPORT_LABEL[k], 'kind': v} for k, v in SPORTS.items()]}
    intake_note = ('Use "+ Enter baseline performance" or "+ Enter testing performance": sport, event, the time (or the weight '
                   'lifted) and, if you have it, a side-view video of the movement.')
    settings = [{'id': 'protocol', 'label': 'Sport and event (compatibility key)', 'type': 'text', 'default': 'running_5000_m',
                 'help': 'Only the same sport and event are compared.'}]
    default_params = {'protocol': 'running_5000_m'}
    limitations = [
        'Times depend on course, wind, pool length, temperature and competition; enter comparable events as baselines '
        '(P08 keeps the weather and travel of each day).',
        'Video angles are 2D from one camera (no calibration): camera height and angle change them by several degrees. '
        'Film from the side at hip height, camera still, the same way every time.',
        'Cycling: knee flexion at the bottom of the stroke is usually fitted to about 25-35 degrees (Bini et al. 2011); '
        'static and dynamic measures differ, so a bike fitter should confirm changes.',
        'Lifting: depth and trunk lean are compared with the athlete\'s own lifts; there is no single correct angle.',
        'Swimming videos are stored but not analysed (pose models track swimmers poorly in water).',
        'Estimated 1RM (Epley) is less accurate above about 10 reps.',
    ]
    method_html = ('<p class="note">Speed = distance / time; pace = time / distance x 1000. Estimated 1RM = weight x (1 + '
                   'reps / 30) (Epley). Video: MediaPipe Pose (P03 engine), gaps up to 0.15 s filled, low-pass filtered; '
                   'knee flexion = 180 - hip-knee-ankle angle. Cycling: 5th and 95th percentiles of knee flexion over the '
                   'clip (bottom and top of the stroke). Lifting: 98th percentile of knee and hip flexion and trunk lean '
                   '(the deepest point, robust to single-frame errors). Running: P03 gait values. Each performance is '
                   'compared with the athlete\'s own baselines of the same sport and event.</p>')

    def describe_inputs(self, names):
        ok = [n for n in names if n.lower().endswith('.json')]
        return {'ready': bool(ok), 'missing': [] if ok else ['the performance (typed in the form)']}

    def clean(self, e):
        sport = str(e.get('sport') or '').strip().lower()
        if sport not in SPORTS:
            raise AdapterInputError('Pick the sport.')
        event = str(e.get('event') or '').strip()[:60]
        if not event:
            raise AdapterInputError('Name the event (for example 5000 m, 100 m freestyle, back squat).')
        out = {'date': _date(e.get('date')), 'sport': sport, 'event': event, 'setting': str(e.get('setting') or '')[:40]}
        if SPORTS[sport] == 'timed':
            out['distance_m'] = _num(e.get('distance_m'), 'Distance (m)', 1, 1000000)
            out['time_s'] = _num(e.get('time_s'), 'Time (s)', 0.5, 200000, required=True)
            out['weight_kg'] = out['reps'] = None
        else:
            out['weight_kg'] = _num(e.get('weight_kg'), 'Weight lifted (kg)', 0, 600, required=True)
            out['reps'] = _num(e.get('reps'), 'Reps', 1, 50)
            out['distance_m'] = out['time_s'] = None
        return out

    def values_for(self, e):
        v = {m.metric_id: None for m in METRICS}
        if e['time_s'] is not None:
            v['comp.time_s'] = e['time_s']
            if e['distance_m']:
                v['comp.speed_ms'] = e['distance_m'] / e['time_s']
                v['comp.pace_s_per_km'] = e['time_s'] / e['distance_m'] * 1000
        if e['weight_kg'] is not None:
            v['comp.weight_kg'] = e['weight_kg']
            if e['reps'] and e['reps'] > 1:
                v['comp.e1rm_kg'] = e['weight_kg'] * (1 + e['reps'] / 30)
        return v, [], 'valid'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        jsons = [n for n in names if n.lower().endswith('.json')]
        vids = [n for n in names if n.lower().endswith(gait.VIDEO_SUFFIXES)]
        if len(jsons) != 1 or len(vids) > 1 or len(jsons) + len(vids) != len(names):
            raise AdapterInputError('A performance shelf holds one typed entry and at most one video.')
        doc, fmeta = read_entry(folder / jsons[0], self.part, family=FAMILY)
        e = self.clean(doc)
        v, notes, quality = self.values_for(e)
        video = {'file': vids[0] if vids else None, 'status': 'none'}
        if vids:
            sport = e['sport']
            if sport == 'swimming':
                video['status'] = 'stored, not analysed (swimming)'
                notes.append('Swimming video kept for viewing; it is not analysed (pose tracking in water is not reliable).')
            elif sport not in ('running', 'cycling', 'weightlifting'):
                video['status'] = 'stored, not analysed (no movement model for this sport yet)'
            else:
                try:
                    track = gait.ADAPTER._video_track(folder / vids[0], {**VIDEO_DEFAULTS, **params})
                    video['fps'] = float(track['fps'])
                    if sport == 'running':
                        res = gait.analyze_track(track)
                        for k, val in res['values'].items():
                            short = k.split('.')[1] if k.count('.') >= 2 else k
                            if short in RUN_KEYS and val is not None:
                                v[f'vid.run_{short}'] = val
                        notes += res['notes']
                    else:
                        vals, n2 = angles_from_track(track, sport)
                        v.update(vals)
                        notes += n2
                        if sport == 'cycling':
                            bdc = vals['vid.cyc_knee_bdc_deg']
                            if not CYCLE_BDC[0] <= bdc <= CYCLE_BDC[1]:
                                notes.append(f'Knee flexion at the bottom of the stroke {bdc:.0f} deg is outside the usual '
                                             f'{CYCLE_BDC[0]:.0f}-{CYCLE_BDC[1]:.0f} deg fitting range (Bini et al. 2011): '
                                             'check with a bike fitter (2D video, camera angle matters).')
                    video['status'] = 'analysed'
                except (AdapterInputError, ValueError) as exc:
                    video['status'] = f'not analysed: {exc}'
                    notes.append(f'Video not analysed: {exc} The typed result is still compared.')
        sess = {'session_id': f'{jsons[0]}#{e["date"] or 1}', 'date': e['date'], 'quality': quality, 'values': v,
                'detail': {'entry': e, 'video': video}}
        return {'engine_version': self.engine_version, 'params': params, 'sessions': [sess],
                'source': {'form': fmeta['form'], 'file': jsons[0], 'video': vids[0] if vids else None,
                           'synthetic': fmeta['synthetic'] or truthy(doc.get('synthetic'))},
                'detail': {'quality': quality}, 'notes': notes}

    def qc_rows(self, a):
        d = a['sessions'][0]['detail']
        e = d['entry']
        return super().qc_rows(a) + [('Sport / event', f'{SPORT_LABEL[e["sport"]]} · {e["event"]}'),
                                     ('Video', f'{d["video"]["file"] or "none"} ({d["video"]["status"]})')]

    def values_html(self, a):
        out = []
        for sess in a['sessions']:
            e = sess['detail']['entry']
            out.append(f'<h3>{esc(sess.get("date") or "Undated")} · {esc(SPORT_LABEL[e["sport"]])} · {esc(e["event"])}</h3>')
            out.append(render.table(['Value', 'Result'], [[esc(m.label), f'{num(sess["values"][m.metric_id])} {esc(m.unit)}']
                                                         for m in METRICS if sess['values'].get(m.metric_id) is not None]))
        out.append('<div class="card"><strong>How to read it.</strong> The result and the movement are compared with the '
                   'athlete\'s own baseline performances of the same event. Video angles are 2D estimates: a change of a few '
                   'degrees can come from the camera. For running, P03 also compares the stride with the published '
                   'running-form reference.</div>')
        return ''.join(out)


ADAPTER = CompetitionAdapter()
