"""P11 Competition: athletic comparison per sport and event, with an optional video of the movement
(owner request 2026-12-06 00:35Z).

Each baseline or testing session is one performance in one sport and event: a time over a distance (running,
cycling, swimming, rowing) or a weight lifted (weightlifting / strength). The protocol key is the sport plus the
event, so a 5000 m run is only compared with other 5000 m runs and a back squat with other back squats.
Workouts from apps are put together when their distances are close (connectors/mapping.py, SAME_DISTANCE_PCT). When the
distances of one comparison differ by more than 1 %, pace is compared and time is not: a shorter run is not a faster one.

Video (optional, side view, camera still, whole body in frame): pose tracking with the P03 engine (MediaPipe Pose,
2D, uncalibrated). What is measured depends on the sport:
- running: the P03 gait values (cadence, contact time at 50+ fps, knee flexion, trunk lean, vertical oscillation),
  with the published running-form reference (Folland et al. 2017) shown in P03;
- cycling: knee flexion at the bottom of the pedal stroke (the published fitting range is about 25-35 degrees:
  Bini, Hume & Croft, Sports Med 2011;41:463-476; Holmes et al. 1994) and at the top of the stroke;
- weightlifting / strength: deepest knee and hip flexion and the largest trunk lean in the clip (depth and posture
  against the athlete's own baseline lifts; no single "correct" angle exists across athletes);
- swimming (owner request 2026-12-06 03:48Z): stroke rate only (arm cycles per minute) from the wrist moving round the
  shoulder, above-water side view. Pose models trained on land images lose the arm under water, in splash and
  reflections (Einfalt et al. 2018 needed a swimming-specific model for full-body pose), so Atlas does NOT report
  swimming joint angles; it uses only the periodic arm recovery it can see, and refuses the value when the arm is
  tracked in too few frames or the rhythm is unclear. Stroke rate x distance per stroke = swimming speed (Craig &
  Pendergast 1979), so a change in stroke rate at a similar time is a change in stroke length.
The movement analysis lives in sport_form.py and is shared with P03 training form (owner 2026-12-11), so a
competition clip and a training clip are measured the same way.
Arms, trunk and legs are read for every sport, each from the frames in which it was seen (body_motion.py).
The "standard" each video is compared with is the athlete's own baseline videos of the same event (same as every
other pipeline), plus the published reference where one exists.
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

from . import body_motion, gait, render, sport_form
from .adapter_base import AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .perf_common import VIDEO_DEFAULTS, date as _date, num as _num, read_entry, split_files, truthy  # noqa: F401
from .recovery import _TypedAdapter
from .render import esc, num
from .sport_form import angles_from_track, swim_stroke  # noqa: F401 (shared engine, kept importable from here)

FAMILY = 'p11'
SPORTS = {'running': 'timed', 'swimming': 'timed', 'cycling': 'timed', 'weightlifting': 'lift', 'rowing': 'timed', 'other_timed': 'timed'}
SPORT_LABEL = {'running': 'Running', 'cycling': 'Cycling', 'swimming': 'Swimming', 'rowing': 'Rowing',
               'weightlifting': 'Lifting (weightlifting / strength)', 'other_timed': 'Other timed event'}
VIDEO_WHAT = {'running': 'Running video: cadence, ground contact (50+ fps), knee flexion, trunk lean, vertical oscillation (P03 engine).',
              'swimming': 'Swimming video: stroke rate only (arm cycles per minute, above-water side view). Joint angles are not '
                          'measured in water.',
              'cycling': 'Cycling video: knee flexion at the bottom and top of the pedal stroke (bike-fit range about 25-35 deg).',
              'weightlifting': 'Lifting video: deepest knee and hip flexion and the largest trunk lean.',
              'rowing': 'Rowing video: stored for viewing, not analysed yet.',
              'other_timed': 'Video stored for viewing, not analysed.'}
OLYMPIC = re.compile(r'snatch|clean|jerk')

METRICS = [
    MetricConfig('comp.time_s', 'Time', 's'),
    MetricConfig('comp.speed_ms', 'Average speed (shown; time over the same event is flagged)', 'm/s', descriptive=True),
    MetricConfig('comp.pace_s_per_km', 'Pace (shown; time is flagged)', 's/km', descriptive=True),
    # From the watch, app or file (owner 2026-12-23): shown, never flagged. A change can mean fitness, pacing, heat or fatigue.
    MetricConfig('comp.avg_hr_bpm', 'Average heart rate (shown, not flagged)', 'bpm', descriptive=True),
    MetricConfig('comp.max_hr_bpm', 'Highest heart rate in the session (shown, not flagged)', 'bpm', descriptive=True),
    MetricConfig('comp.avg_power_w', 'Average power (shown, not flagged)', 'W', descriptive=True),
    MetricConfig('comp.weighted_power_w', 'Normalized (weighted average) power (shown, not flagged)', 'W', descriptive=True),
    MetricConfig('comp.tss', 'Training Stress Score from the file (shown, not flagged)', 'points', descriptive=True),
    MetricConfig('comp.icu_load', 'Training load calculated by Intervals.icu (shown, not flagged)', 'points', descriptive=True),
    MetricConfig('comp.weight_kg', 'Weight lifted', 'kg'),
    MetricConfig('comp.e1rm_kg', 'Estimated 1RM (Epley)', 'kg'),
    *[m for sport in ('running', 'cycling', 'weightlifting', 'swimming') for m in sport_form.VIDEO_METRICS[sport]],
    sport_form.SWIM_TYPED_METRICS[1],   # distance per stroke cycle (the speed is comp.speed_ms)
]
KIND_BY_METRIC.update({m.metric_id: 'measured' for m in METRICS})
KIND_BY_METRIC.update({m: 'measured-derived' for m in ('comp.weighted_power_w', 'comp.tss', 'comp.icu_load')})
KIND_BY_METRIC.update({'comp.speed_ms': 'measured-derived', 'comp.pace_s_per_km': 'measured-derived', 'comp.e1rm_kg': 'measured-derived'})

# Entry key -> (label, lowest, highest): what a connected app or an activity file adds to a timed result.
DEVICE_VALUES = {'avg_hr_bpm': ('Average heart rate (bpm)', 30, 230), 'max_hr_bpm': ('Highest heart rate (bpm)', 30, 250),
                 'avg_power_w': ('Average power (W)', 1, 2500), 'weighted_power_w': ('Normalized power (W)', 1, 2500),
                 'tss': ('Training Stress Score', 0.1, 2000), 'icu_load': ('Intervals.icu training load', 0.1, 2000)}


SAME_DISTANCE = 0.01                      # distances this close: the times themselves are compared


def distance_of(sess):
    v = sess.get('values') or {}
    t, pace = v.get('comp.time_s'), v.get('comp.pace_s_per_km')
    return 1000.0 * t / pace if t and pace else None


def distance_range(sessions):
    """(shortest, longest) when the distances of these timed sessions differ too much to compare their times, else None."""
    d = [x for x in map(distance_of, sessions) if x]
    return (min(d), max(d)) if d and max(d) - min(d) > SAME_DISTANCE * max(d) + 1e-6 else None


def best_marks(hist, sess):
    """Personal best and season best (calendar year of this result) of the same event, from every dated result on file up
    to and including this one. Timed events: lower time is better, % = 100 x best / this time; lifts: higher e1RM (weight
    for singles) is better, % = 100 x this / best. 100 % = equals the best. Distances that differ: pace instead of time.
    -> dict or None."""
    d = str(sess.get('date') or '')[:10]
    v = sess.get('values') or {}
    timed = v.get('comp.time_s') is not None
    key = 'comp.time_s' if timed else 'comp.e1rm_kg'
    if len(d) != 10:
        return None
    paced = timed and distance_range([h for h in hist if str(h.get('date') or '')[:10] <= d] + [sess])
    if paced:
        key = 'comp.pace_s_per_km'
    me = v.get(key)
    if me is None:
        return None
    rows = []
    for h in list(hist) + [sess]:
        hd, x = str(h.get('date') or '')[:10], (h.get('values') or {}).get(key)
        if len(hd) == 10 and x is not None and hd <= d:
            rows.append((hd, float(x)))
    pick = min if timed else max
    pb = pick(x for _, x in rows)
    sb = pick(x for hd, x in rows if hd[:4] == d[:4])
    pct = (lambda best: 100.0 * best / me) if timed else (lambda best: 100.0 * me / best)
    return {'timed': timed, 'paced': bool(paced), 'key': key, 'pb': pb, 'sb': sb, 'pct_pb': pct(pb), 'pct_sb': pct(sb), 'n': len(rows),
            'series': sorted(rows)}


def slug(s: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', s.lower()).strip('_')[:40]


class CompetitionAdapter(_TypedAdapter):
    pipeline_id = 'P11'
    module_id, name, part, noun = 'event', 'Sport and event performance', 'event', 'performance'
    engine_version = 'atlas-competition/1.4.0'
    metrics = METRICS
    suffixes = ('.json', '.csv') + gait.VIDEO_SUFFIXES   # pose CSV only for SYNTHETIC athletes (as in P04)
    entry_form = 'event'
    entry_options = {'sports': [{'id': k, 'label': SPORT_LABEL[k], 'kind': v, 'video': VIDEO_WHAT[k]} for k, v in SPORTS.items()]}
    intake_note = ('Use "+ Enter baseline performance" or "+ Enter testing performance": sport, event, the time (or the weight '
                   'lifted) and, if you have it, a side-view video of the movement.')
    settings = [{'id': 'protocol', 'label': 'Sport and event (compatibility key)', 'type': 'text', 'default': 'running_5000_m',
                 'help': 'Only the same sport and event are compared.'}]
    default_params = {'protocol': 'running_5000_m'}
    limitations = [
        'Times depend on course, wind, pool length, temperature and competition; enter comparable events as baselines '
        '(P08 keeps the weather and travel of each day).',
        'Workouts from apps whose distances are close count as the same event. When the distances in one comparison differ by '
        'more than 1 %, pace is compared instead of time. Pace still changes a little with distance, and hills, heat and how '
        'hard the session was meant to be are not taken into account.',
        'Video angles are 2D from one camera (no calibration): camera height and angle change them by several degrees. '
        'Film from the side at hip height, camera still, the same way every time.',
        'Cycling: knee flexion at the bottom of the stroke is usually fitted to about 25-35 degrees (Bini et al. 2011); '
        'static and dynamic measures differ, so a bike fitter should confirm changes.',
        'Lifting: depth and trunk lean are compared with the athlete\'s own lifts; there is no single correct angle.',
        'Swimming: only the stroke rate is measured, from the arm above the water (side view, camera still, at least 3 '
        'strokes). Joint angles in water are not measured: land-trained pose models lose the limbs under water. Stroke '
        'rate depends on the event and pace: compare the same event.',
        'Heart rate, power and training load come from the watch, app or file as they are; the Atlas does not recalculate '
        'them. Training Stress Score depends on the threshold set in the athlete\'s app, and Intervals.icu calculates its own '
        'training load, so the two are kept apart. All are shown, never flagged.',
        'Estimated 1RM (Epley) only for 10 reps or fewer and never for Olympic lifts; a single counts as the 1RM. The '
        'weight itself is compared only between singles.',
    ]
    method_html = ('<p class="note">Speed = distance / time; pace = time / distance x 1000. Estimated 1RM = weight x (1 + '
                   'reps / 30) (Epley). Video: MediaPipe Pose (P03 engine), gaps up to 0.15 s filled, low-pass filtered; '
                   'knee flexion = 180 - hip-knee-ankle angle. Cycling: 5th and 95th percentiles of knee flexion over the '
                   'clip (bottom and top of the stroke). Lifting: 98th percentile of knee and hip flexion and trunk lean '
                   '(the deepest point, robust to single-frame errors). Swimming: stroke rate = 60 / period of the wrist-shoulder '
                   'horizontal offset (autocorrelation peak, 0.8-3 s, gaps under 0.6 s bridged). Running: P03 gait values. Each performance is '
                   'compared with the athlete\'s own baselines of the same sport and event.</p>')

    def metrics_for(self, analyses):
        if not distance_range([s for a in analyses for s in a['sessions']]):
            return self.metrics
        pace = dataclasses.replace(next(m for m in METRICS if m.metric_id == 'comp.pace_s_per_km'), higher_is='worse', descriptive=False,
                                   label='Pace (compared instead of time: the distances differ)')
        return [pace] + [m for m in METRICS if m.metric_id not in ('comp.time_s', 'comp.pace_s_per_km')]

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
            for k, (label, lo, hi) in DEVICE_VALUES.items():
                x = _num(e.get(k), label, lo, hi)
                if x is not None:
                    out[k] = x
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
            for k in DEVICE_VALUES:
                v[f'comp.{k}'] = e.get(k)
        notes, mq = [], {}
        if e['weight_kg'] is not None:
            v['comp.weight_kg'] = e['weight_kg']
            reps = e['reps'] or 1
            olympic = bool(OLYMPIC.search(e['event'].lower()))
            # Same rules as P04 strength (research review 2026-12-11): e1RM only up to 10 reps (Reynolds et al. 2006),
            # never for Olympic lifts (technique limits them, not strength); a single IS the 1RM, so singles and
            # multi-rep sets meet on e1RM. The weight itself is compared only between singles (like reps).
            if olympic:
                notes.append('Olympic lift: no estimated 1RM (rep equations do not hold for technique-limited lifts).')
            elif reps == 1:
                v['comp.e1rm_kg'] = e['weight_kg']
            elif reps <= 10:
                v['comp.e1rm_kg'] = e['weight_kg'] * (1 + reps / 30)
            else:
                notes.append(f'{reps:g} reps: estimated 1RM needs 10 reps or fewer, so it is not computed.')
            if reps > 1:
                mq['comp.weight_kg'] = 'limited'
                notes.append(f'Weight lifted for {reps:g} reps is not compared with other sessions (a weight is only '
                             'comparable at the same reps); the estimated 1RM is compared instead.')
        v['_metric_quality'] = mq   # popped in analyze (kept out of the values)
        return v, notes, 'valid'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        entry_name, vid_name = split_files(folder, names)
        if not entry_name:
            raise AdapterInputError('A performance shelf holds one typed entry and at most one video.')
        jsons, vids = [entry_name], ([vid_name] if vid_name else [])
        doc, fmeta = read_entry(folder / jsons[0], self.part, family=FAMILY)
        if vids and not vids[0].lower().endswith(gait.VIDEO_SUFFIXES) and not (fmeta['synthetic'] or truthy(doc.get('synthetic'))):
            raise AdapterInputError('Upload the video itself; pose landmark CSVs are used only for SYNTHETIC test athletes.')
        e = self.clean(doc)
        v, notes, quality = self.values_for(e)
        mq = v.pop('_metric_quality', {})
        video = {'file': vids[0] if vids else None, 'status': 'none'}
        if vids:
            sport = e['sport']
            if sport not in sport_form.SPORTS:
                video['status'] = 'stored, not analysed (no movement model for this sport yet)'
            else:
                try:
                    if vids[0].lower().endswith(gait.VIDEO_SUFFIXES):
                        track = gait.ADAPTER._video_track(folder / vids[0], {**VIDEO_DEFAULTS, **params})
                    else:
                        track = gait.parse_pose_csv((folder / vids[0]).read_text(encoding='utf-8', errors='replace'))
                        video['form'] = 'pose landmark CSV (SYNTHETIC)'
                    video['fps'] = float(track['fps'])
                    vals, n2, extra = sport_form.movement(track, sport, e['event'])   # same engine as P03 training form
                    v.update(vals)
                    notes += n2
                    video.update(extra)
                    if sport == 'swimming':   # same calculation as P03 swimming form
                        sv, n3 = sport_form.swim_typed(e['distance_m'], e['time_s'], vals.get('vid.swim_stroke_rate_cpm'))
                        v['swim.dist_per_cycle_m'] = sv['swim.dist_per_cycle_m']
                        notes += n3
                    video['status'] = 'analysed'
                except (AdapterInputError, ValueError) as exc:
                    video['status'] = f'not analysed: {exc}'
                    notes.append(f'Video not analysed: {exc} The typed result is still compared.')
        sess = {'session_id': f'{jsons[0]}#{e["date"] or 1}', 'date': e['date'], 'quality': quality, 'values': v,
                'metric_quality': mq,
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
            if e['distance_m']:
                out.append(f'<p class="note">Distance: {num(e["distance_m"])} m.</p>')
            apart = distance_range((a.get('_history_sessions') or []) + [sess])
            if apart:
                out.append(f'<p>The distances in this comparison run from {num(apart[0])} to {num(apart[1])} m, so <strong>pace</strong> is '
                           'compared. The time is shown, but not compared.</p>')
            out.append(render.table(['Value', 'Result'], [[esc(m.label), f'{num(sess["values"][m.metric_id])} {esc(m.unit)}']
                                                         for m in METRICS if not m.metric_id.startswith('body.') and sess['values'].get(m.metric_id) is not None]))
            out.append(body_motion.html(sess['detail']['video'].get('body')))
            out.append(self._best_html(a.get('_history_sessions') or [], sess))
        out.append('<div class="card"><strong>How to read it.</strong> The result and the movement are compared with the '
                   'athlete\'s own baseline performances of the same event. Video angles are 2D estimates: a change of a few '
                   'degrees can come from the camera. For running, P03 also compares the stride with the published '
                   'running-form reference.</div>')
        return ''.join(out)


    @staticmethod
    def _best_html(hist, sess):
        b = best_marks(hist, sess)
        if not b:
            return ''
        unit = 's/km' if b['paced'] else 's' if b['timed'] else 'kg'
        what = 'pace' if b['paced'] else 'time' if b['timed'] else 'estimated 1RM (a single counts as the 1RM)'
        out = (f'<p><strong>{b["pct_pb"]:.1f} % of personal best</strong> ({num(b["pb"])} {unit}) and <strong>{b["pct_sb"]:.1f} % '
               f'of season best</strong> ({num(b["sb"])} {unit}; season = calendar year), from {b["n"]} result(s) of this event '
               f'on file. 100 % = equals the best. Based on the {what}. Shown, not flagged.</p>')
        if len(b['series']) >= 2:
            from datetime import date as _d
            d0 = _d.fromisoformat(b['series'][0][0])
            x = lambda dd: (_d.fromisoformat(dd) - d0).days
            best, run = [], None
            for dd, v in b['series']:
                run = v if run is None else (min(run, v) if b['timed'] else max(run, v))
                best.append((x(dd), run))
            out += render.line_svg([(x(dd), v) for dd, v in b['series']], title='Results over time and the best so far',
                                   x_label=f'Days since {b["series"][0][0]}', y_label=f'{what.split(" (")[0].capitalize()} ({unit})',
                                   dots=True, overlays=[best])
            out += '<p class="note">Dots: results of this event on file. Dashed: the personal best up to each date.</p>'
        return out


ADAPTER = CompetitionAdapter()
