"""The athlete's folder (owner 2026-12-08): one shelf per pipeline, each data type with where to get it and a +.

Modes per part:
  file    the file is kept as sent until the coach imports it (up to a year; deleted 30 days after the import) into that part (the part's own reader checks it)
  export  a watch / ring app export: exports.py reads the nights / sessions / weigh-ins, the file is deleted
  mixed   P11 Event: a video is kept as a file, anything else is read as an export
  typed   no file: the coach types it (the athlete sees what it is and where it comes from)
  checkin P06: the athlete answers an emailed check-in
"""
from __future__ import annotations

from .. import registry
from .catalog import CATALOG, EXPORTS

VIDEO = '.mp4,.mov,.m4v,.webm,.avi'
EXPORT = '.zip,.xml,.fit,.csv,.json,.tcx,.gpx,.gz'
EEG = '.edf,.bdf,.set,.fdt,.vhdr,.eeg,.vmrk,.fif'
RR = '.csv,.txt,.tsv'

PARTS: dict[str, dict] = {
    'P01/hrv': {'mode': 'file', 'accept': RR, 'what': 'Resting HRV: the RR intervals of a 5 minute morning recording with a chest strap'},
    'P01/cardio_response': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'Heart rate during a set exercise and the recovery after it'},
    'P01/vo2max': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'VO2 max test (CPET) from the lab'},
    'P01/lactate': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'Lactate step test results'},
    'P01/biomarkers': {'mode': 'file', 'accept': '.pdf,.csv', 'what': 'Blood test report (PDF from the lab)'},
    'P01/ppg': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'Pulse waveform (PPG) from a wrist or finger sensor, at rest'},
    'P01/breathing': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'Breathing recording from a chest or belly belt, at rest'},
    'P02/eeg': {'mode': 'file', 'accept': EEG, 'what': 'EEG recording (EDF, BDF, FIF, BrainVision or EEGLAB)'},
    'P03/gait': {'mode': 'file', 'accept': VIDEO, 'what': 'Running video from the side, whole body in frame'},
    'P03/lifting': {'mode': 'file', 'accept': VIDEO, 'what': 'Lifting video from the side, whole body in frame'},
    'P03/cycling': {'mode': 'file', 'accept': VIDEO, 'what': 'Cycling video from the side, rider and bike in frame'},
    'P03/swimming': {'mode': 'file', 'accept': VIDEO, 'what': 'Swimming video from the side, above the water, 3+ strokes'},
    'P03/emg': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'Muscle activity (surface EMG) of one muscle, both legs if possible'},
    'P04/strength': {'mode': 'typed', 'what': 'Lifts: exercise, weight and reps. Type them on your form, or in the description of a weight training activity in Intervals.icu'},
    'P04/sprint': {'mode': 'file', 'accept': VIDEO, 'what': 'Sprint video from the side (the time is typed by the coach)'},
    'P04/endurance': {'mode': 'file', 'accept': VIDEO, 'what': 'Endurance session video (distance and time are typed by the coach)'},
    'P05/sleep': {'mode': 'export', 'accept': EXPORT, 'kind': 'sleep', 'what': 'Sleep: nights from your watch or ring app'},
    'P05/wellness': {'mode': 'typed', 'what': 'Wellness questionnaire'},
    'P05/soreness': {'mode': 'typed', 'what': 'Muscle soreness'},
    'P05/perceived_recovery': {'mode': 'typed', 'what': 'How recovered you feel'},
    'P05/morning_hr': {'mode': 'file', 'accept': RR, 'what': 'Morning heart rate and HRV: the RR export of the morning recording'},
    'P05/sleep_study': {'mode': 'file', 'accept': '.edf,.csv,.txt', 'what': 'Sleep lab study: signal EDF and the scored hypnogram'},
    'P05/recovery_blood': {'mode': 'file', 'accept': '.pdf', 'what': 'Recovery blood markers (PDF from the lab)'},
    'P06/eda': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'Skin conductance (EDA) at rest from a wristband or finger sensor'},
    'P06/checkin': {'mode': 'checkin', 'what': 'Mood, motivation and stress: a short wellness check-in you fill in on this page'},
    'P07/intake': {'mode': 'export', 'accept': EXPORT, 'kind': 'weight', 'what': 'Weigh-ins from your scale app (a connected Garmin or Withings scale sends weight and body fat by itself), and food days from Cronometer (CSV) or an Apple Health export; or connect Google Health under Connect your apps. Foods you type go on your form'},
    'P08/conditions': {'mode': 'typed', 'what': 'Weather and heat of your outdoor workouts (looked up by itself once your coach sets the training city). Flights and jet lag go on your form'},
    'P09/injury_blood': {'mode': 'file', 'accept': '.pdf', 'what': 'Blood markers linked to injury risk (PDF from the lab)'},
    'P09/injury_eeg': {'mode': 'file', 'accept': '.edf,.bdf,.fif', 'what': 'Resting EEG recording'},
    'P09/injury_screen': {'mode': 'typed', 'what': 'Strength screening (Nordic, hip forces)'},
    'P11/event': {'mode': 'mixed', 'accept': EXPORT + ',' + VIDEO, 'kind': 'activity',
                  'what': 'Races and timed sessions from your watch app, or a video of the event'},
}


# What the coach usually asks for, offered as the first answer when drafting the athlete's instructions.
CONDITIONS = {
    'P01/hrv': 'Morning on waking, lying still, 5 minutes, chest strap',
    'P01/cardio_response': 'Same exercise and intensity each time, then 3 minutes of rest',
    'P01/vo2max': 'Same lab protocol (ramp or steps) each time',
    'P01/lactate': 'Same ergometer and step protocol each time',
    'P01/biomarkers': 'Fasted, in the morning, no hard training the day before',
    'P01/ppg': 'Morning, seated and still, 5 minutes, same sensor and site',
    'P01/breathing': 'Seated and still, no talking, 5 minutes, same belt position',
    'P02/eeg': 'Same task and eyes condition, same time of day',
    'P03/gait': 'Side view, whole body in frame, same treadmill speed or route',
    'P03/lifting': 'Same lift and load, side view, camera at hip height',
    'P03/cycling': 'Same bike set-up and effort, side view, camera still',
    'P03/swimming': 'Same stroke and pace, above-water side view, camera still',
    'P03/emg': 'Same muscle, electrode placement and task (for example 4 bodyweight squats), both legs',
    'P06/eda': 'Seated rest, 5 minutes, same time of day and sensor site, no caffeine before',
    'P04/sprint': 'Same distance, filmed side-on at 60 frames/s or more',
    'P04/endurance': 'Same course and distance, filmed from the side',
    'P05/sleep': 'Normal nights at home; send the whole export from the watch or ring app',
    'P05/morning_hr': 'Morning on waking, lying still, 5 minutes',
    'P05/sleep_study': 'Lab night: the signal EDF and the scored hypnogram',
    'P05/recovery_blood': 'Fasted, in the morning',
    'P07/intake': 'Weigh in the morning after the toilet, before eating',
    'P09/injury_blood': 'Fasted, in the morning',
    'P09/injury_eeg': 'Resting, eyes closed, 5 minutes',
    'P11/event': 'The same event (sport and distance) each time',
}


# Which whole-account exports hold which data, as the readers in exports.py read them (checked 2026-12-10 against
# the SYNTHETIC exports: Apple Health = sleep, workouts, weight, HRV; Garmin = sleep, activities, weight; Fitbit =
# sleep, activities (weight not read: unit unknown); WHOOP = sleep, workouts, HRV; Oura = sleep; a .fit file = one
# session). Oura is kept out of the AI analysis (its terms).
EXPORT_SOURCES = {
    'sleep': ('Apple Health', 'Garmin Connect', 'Fitbit (Google Takeout)', 'WHOOP', 'Oura'),
    'activity': ('Apple Health', 'Garmin Connect', 'Fitbit (Google Takeout)', 'WHOOP', 'TrainingPeaks (Workout Files)', 'Polar Flow (.fit, .tcx)', 'Strava / Suunto / any app (.gpx, .tcx)',
                 'Concept2 Logbook (CSV)', 'Any watch (.fit file)'),
    'weight': ('Apple Health', 'Garmin Connect'),
}
NO_FILE = {
    'typed': 'Nothing to download: fill it in on your form.',
    'checkin': 'Nothing to download: fill in the check-in on this page.',
}


def _platforms(key: str, mode: str, kind: str | None = None) -> list[dict]:
    out, seen = [], set()
    exp = [e for e in EXPORTS if e['name'] in EXPORT_SOURCES.get(kind or '', ())] if mode in ('export', 'mixed') else []
    for e in exp + [e for e in CATALOG.get(key, []) if e['route'] in ('file', 'look')]:
        if e['name'] in seen:
            continue
        seen.add(e['name'])
        if e.get('route') == 'look':
            how = f"Open it and read {e.get('what') or 'the values'}, then type them on your form."
        else:
            how = e.get('how') or (f"Download {e['export']}." if e.get('export') else '')
            if e.get('note'):
                how = f"{how} {e['note']}".strip()
        out.append({'name': e['name'], 'url': e.get('url'), 'how': how, 'route': e.get('route') or 'export'})
    return out


def shelves() -> list[dict]:
    """Every visible pipeline with its live parts, for the athlete's page and the coach."""
    out = []
    for p in registry.PIPELINES:
        if p.get('hidden'):
            continue
        parts = []
        for m in p['modules']:
            key = f"{p['id']}/{m['id']}"
            spec = PARTS.get(key)
            if not spec or m['status'] not in ('implemented', 'existing'):
                continue
            parts.append({'pipeline_id': p['id'], 'module_id': m['id'], 'name': m['name'], **spec,
                          'platforms': _platforms(key, spec['mode'], spec.get('kind')), 'no_file': NO_FILE.get(spec['mode'], ''),
                          'condition': CONDITIONS.get(key, '')})
        if parts:
            out.append({'id': p['id'], 'name': p['name'], 'parts': parts})
    return out


def part(pipeline_id: str, module_id: str) -> dict | None:
    for s in shelves():
        for x in s['parts']:
            if x['pipeline_id'] == pipeline_id and x['module_id'] == module_id:
                return x
    return None


def is_video(name: str) -> bool:
    return name.lower().endswith(tuple(VIDEO.split(',')))


UNIT = {'sleep': 'nights', 'weight': 'weigh-ins', 'activity': 'sessions of the same event'}


def ask_text(item: dict) -> str:
    """What the coach asks for one part, in the athlete's words. Trials for file parts; for an app export the whole
    export, which must hold the baselines and the test (walkthrough 2026-12-08: '3 baseline trials' read wrongly there)."""
    n = item.get('baselines') or 2
    spec = PARTS.get(f"{item.get('pipeline_id')}/{item.get('module_id')}") or {}
    if spec.get('mode') == 'export':
        unit = UNIT.get(spec.get('kind'), 'entries')
        return f'the whole export from your app, with at least {n + 1} {unit} ({n} baselines, the newest is the test)'
    if spec.get('mode') == 'checkin':
        return (f'{n} baseline check-ins on different days, then 1 testing check-in: tap "Fill in today\'s check-in" '
                'on the P06 shelf (about 8 minutes)')
    if spec.get('mode') == 'mixed':
        return (f'{n} baseline trials + 1 testing trial (videos), or the whole export from your watch app with at least '
                f'{n + 1} {UNIT.get(spec.get("kind"), "entries")}')
    return f'{n} baseline trials + 1 testing trial'
