"""P03 Biomechanical: movement form in TRAINING for lifting, cycling and swimming (owner 2026-12-11).

P03 covers the form of four sports in training: running (the gait engine, gait.py, unchanged), lifting, cycling and
swimming (this file). P11 Competition measures the same movements in competition with the SAME engine
(sport_form.py), so a training clip and a race clip are measured identically.

Each shelf holds one side-view video (or a pose landmark CSV in the P03 format). The protocol names the exercise or
set-up (for example back_squat_100kg, turbo_90rpm, freestyle_easy) and only clips with the same protocol are
compared: at least 2 baseline clips, 1 testing clip per round, flags at +-3 SD of the athlete's own baseline.
"""
from __future__ import annotations

from pathlib import Path

from . import bar_motion, body_motion, gait, render, sport_form
from .perf_common import date as _date, num as _num, read_entry, split_files
from .adapter_base import Adapter, AdapterInputError
from .render import esc, num

ENGINE_VERSION = 'atlas-training-form/1.2.0'        # part of the key of a job: raise it when a reading changes (bar_motion.py, body_motion.py, sport_form.py), or running a clip again gives back the old report

FILM = ('Film from the side at hip height, camera still, whole body in frame, the same way every session.')


class TrainingFormAdapter(Adapter):
    pipeline_id = 'P03'
    engine_version = ENGINE_VERSION
    suffixes = gait.VIDEO_SUFFIXES + ('.csv',)
    max_upload_mb = 200
    one_test_per_protocol = True     # athlete run: one comparison per exercise / set-up

    def __init__(self, module_id, name, sport, default_protocol, protocol_help, what, limits):
        self.module_id, self.name, self.sport = module_id, name, sport
        self.metrics = sport_form.VIDEO_METRICS[sport]
        self.intake_note = (f'Side-view {what} video (MP4/MOV/AVI/M4V/WEBM, one athlete, whole body in frame, camera still), '
                            'or a pose landmark CSV (P03 format).')
        self.settings = [{'id': 'protocol', 'label': 'Exercise or set-up (compatibility key)', 'type': 'text',
                          'default': default_protocol, 'help': protocol_help}] + \
            [f for f in gait.ADAPTER.settings if f['id'] in ('pose_model', 'start_s', 'max_seconds')]
        self.default_params = {'protocol': default_protocol, 'pose_model': gait.BEST, 'max_seconds': 20, 'start_s': 0}
        self.limitations = ['Video values are 2D angles from one side camera (no calibration): camera height and angle '
                            f'change them by several degrees. {FILM}'] + limits + [
            'The same engine measures competition videos in P11, so training and competition values can be read side by side.',
            'Form values describe the movement; they do not diagnose or predict an injury.']
        self.method_html = ('<p class="note">MediaPipe Pose (P03 engine, 2D, uncalibrated), gaps up to 0.15 s filled, '
                            'low-pass filtered; knee flexion = 180 - hip-knee-ankle angle. ' + esc(what.capitalize()) + ': '
                            + {'cycling': '5th and 95th percentiles of knee flexion over the clip (bottom and top of the '
                                          'pedal stroke).',
                               'weightlifting': '98th percentile of knee and hip flexion and of trunk lean (the deepest '
                                                'point, robust to single-frame errors).',
                               'swimming': 'stroke rate = 60 / period of the wrist-shoulder horizontal offset '
                                           '(autocorrelation peak, 0.8-3 s, gaps under 0.6 s bridged).'}[sport]
                            + ' Arms, trunk and legs: ' + esc(body_motion.METHOD[sport]) + ' Each clip is compared with the athlete\'s own baseline clips of the same exercise or set-up.</p>')

    def _pick(self, names):
        ok = sorted(n for n in names if n.lower().endswith(self.suffixes))
        if not ok:
            raise AdapterInputError(self.intake_note)
        vids = [n for n in ok if n.lower().endswith(gait.VIDEO_SUFFIXES)]
        return (vids or ok)[0]

    def inspect(self, folder: Path, names: list[str]) -> dict:
        name = self._pick(names)
        if name.lower().endswith(gait.VIDEO_SUFFIXES):
            return {'form': 'video', 'file': name, **gait.probe_video(folder / name)}   # cheap check; pose runs with the job
        return self.analyze(folder, names, self.clean_params({}))['source']

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        name = self._pick(names)
        if name.lower().endswith(gait.VIDEO_SUFFIXES):
            track = gait.ADAPTER._video_track(folder / name, params)
            if self.sport == 'weightlifting':
                track['bar'] = bar_motion.of(folder / name, params)
        else:
            track = gait.parse_pose_csv((folder / name).read_text(encoding='utf-8', errors='replace'))
        vals, notes, extra = sport_form.movement(track, self.sport, str(params.get('protocol') or ''))
        meta = track.get('meta') or {}
        values = {m.metric_id: vals.get(m.metric_id) for m in self.metrics}
        sess = {'session_id': meta.get('session_id') or name, 'date': meta.get('test_date'), 'quality': 'valid',
                'values': values, 'detail': {'fps': float(track['fps']), **extra}}
        return {'engine_version': ENGINE_VERSION, 'params': params, 'sessions': [sess],
                'source': {'form': track.get('form', 'pose landmark CSV'), 'file': name, 'meta': meta,
                           'synthetic': str(meta.get('synthetic', '')).lower() == 'true', 'video': track.get('video')},
                'detail': {'sport': self.sport, 'fps': float(track['fps'])}, 'notes': notes}

    def report_settings(self, a):
        if (a.get('source') or {}).get('video'):
            return self.settings
        return [f for f in self.settings if f['id'] == 'protocol']

    def qc_rows(self, a):
        d = a.get('detail') or {}
        return [('Clip', a['source']['file']), ('Frames per second', num(d.get('fps')))]

    def values_html(self, a):
        sess = a['sessions'][0]
        rows = [[esc(m.label), f'{num(sess["values"].get(m.metric_id))} {esc(m.unit)}'] for m in self.metrics
                if not m.metric_id.startswith('body.') and sess['values'].get(m.metric_id) is not None]
        return ((render.table(['Value', 'Result'], rows) if rows else '') + body_motion.html(sess['detail'].get('body'))
                + '<div class="card"><strong>How to read it.</strong> The clip is compared with the athlete\'s own baseline '
                  'clips of the same exercise or set-up. A change of a few degrees can come from the camera, so film the same '
                  'way every time. Competition videos of the same movement are measured the same way in P11.</div>')


LIFTING = TrainingFormAdapter(
    'lifting', 'Lifting form', 'weightlifting', 'back_squat',
    'Only clips of the same lift (and a similar load) are compared. Example: back_squat_100kg.', 'lifting',
    ['Depth and trunk lean change with the load and the lift: name both in the exercise key. There is no single correct '
     'angle across athletes, so each lift is compared with the athlete\'s own baseline lifts.'])

CYCLING = TrainingFormAdapter(
    'cycling', 'Cycling form', 'cycling', 'trainer_endurance',
    'Only clips on the same bike set-up and effort are compared. Example: road_bike_trainer_90rpm.', 'cycling',
    [f'Bike fits use about {sport_form.CYCLE_BDC[0]:.0f}-{sport_form.CYCLE_BDC[1]:.0f} deg of knee flexion at the bottom of '
     'the stroke, measured STATICALLY (Bini et al. 2011); the pedalling 2D value is a different measure, so a bike fitter '
     'should confirm any change. A saddle or crank change makes a new set-up.'])

class SwimmingFormAdapter(TrainingFormAdapter):
    """Swimming adds the coach's typed swim (owner 2026-12-11): stroke, pool, distance and time with the video.
    A shelf with only a video (or pose CSV) still gives the stroke rate."""
    entry_form = 'swim'
    entry_keeps_upload = False
    STROKES = ('freestyle', 'backstroke', 'butterfly', 'breaststroke')
    POOLS = ('25m_pool', '50m_pool', 'open_water')

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.metrics = self.metrics + sport_form.SWIM_TYPED_METRICS
        self.suffixes = self.suffixes + ('.json',)
        self.entry_options = {'strokes': list(self.STROKES), 'pools': list(self.POOLS)}
        self.intake_note = ('Use "+ Enter baseline session" or "+ Enter testing session": stroke, pool, distance and time of '
                            'the swim, and a side-view video above the water (at least 3 full strokes).')
        self.method_html = self.method_html.replace('</p>', ' Speed = typed distance / time; distance per stroke cycle = '
                                                    'speed / (stroke rate / 60) (Craig &amp; Pendergast 1979).</p>')

    def clean(self, doc):
        stroke = str(doc.get('stroke') or '').strip().lower()
        if stroke not in self.STROKES:
            raise AdapterInputError('Pick the stroke.')
        pool = str(doc.get('pool') or '').strip().lower()
        if pool not in self.POOLS:
            raise AdapterInputError('Pick the pool (25 m, 50 m or open water).')
        return {'date': _date(doc.get('date')), 'stroke': stroke, 'pool': pool,
                'distance_m': _num(doc.get('distance_m'), 'Distance (m)', 10, 10000, required=True),
                'time_s': _num(doc.get('time_s'), 'Time (s)', 5, 20000, required=True)}

    def describe_inputs(self, names):
        vids = [n for n in names if n.lower().endswith(gait.VIDEO_SUFFIXES + ('.csv',))]
        return {'ready': bool(vids), 'missing': [] if vids else ['the side-view swimming video']}

    def inspect(self, folder, names):
        entry, vid = split_files(folder, names)
        if not vid:
            raise AdapterInputError('Add the side-view swimming video.')
        out = super().inspect(folder, [vid])
        if entry:
            self.clean(read_entry(folder / entry, 'swim', family='p03')[0])
        return out

    def analyze(self, folder, names, params):
        entry, vid = split_files(folder, names)
        if not vid:
            raise AdapterInputError('Add the side-view swimming video.')
        a = super().analyze(folder, [vid], params)
        sess = a['sessions'][0]
        e = self.clean(read_entry(folder / entry, 'swim', family='p03')[0]) if entry else None
        sv, notes = sport_form.swim_typed(e and e['distance_m'], e and e['time_s'], sess['values'].get('vid.swim_stroke_rate_cpm'))
        sess['values'].update(sv)
        if e:
            sess['date'] = e['date'] or sess['date']
            sess['detail']['swim_entry'] = e
            a['source']['entry'] = entry
        else:
            notes.append('No distance and time typed for this swim: only the stroke rate is measured.')
        a['notes'] += notes
        return a

    def qc_rows(self, a):
        e = a['sessions'][0]['detail'].get('swim_entry')
        typed = (f'{e["stroke"]}, {num(e["distance_m"])} m in {num(e["time_s"])} s, {e["pool"].replace("_", " ")}'
                 if e else 'none (stroke rate only)')
        return super().qc_rows(a) + [('Typed swim', typed)]


SWIMMING = SwimmingFormAdapter(
    'swimming', 'Swimming form', 'swimming', 'freestyle_100m_25m_pool',
    'Only swims of the same stroke, distance and pool are compared. Example: freestyle_100m_25m_pool.', 'swimming',
    ['Stroke rate is measured from the arm above the water (side view, camera still, at least 3 full strokes). '
     'Joint angles, body roll and the kick are NOT measured: land-trained pose models lose the limbs under water '
     '(Einfalt et al. 2018; Giulietti et al. 2023). Stroke rate depends on the stroke and pace: compare the same set.',
     'Speed and distance per stroke cycle use the typed distance and time of the whole swim, push-offs and turns '
     'included, so they read a little high against a mid-pool measurement. Compare only the same distance in the same pool.'])

ADAPTERS = (LIFTING, CYCLING, SWIMMING)
