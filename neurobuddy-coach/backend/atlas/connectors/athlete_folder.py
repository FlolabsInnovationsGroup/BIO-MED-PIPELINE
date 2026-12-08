"""The athlete's folder (owner 2026-12-08): one shelf per pipeline, each data type with where to get it and a +.

Modes per part:
  file    the file is kept as sent (30 days) until the coach imports it into that part (the part's own reader checks it)
  export  a watch / ring app export: exports.py reads the nights / sessions / weigh-ins, the file is deleted
  mixed   P11 Event: a video is kept as a file, anything else is read as an export
  typed   no file: the coach types it (the athlete sees what it is and where it comes from)
  checkin P06: the athlete answers an emailed check-in
"""
from __future__ import annotations

from .. import registry
from .catalog import CATALOG, EXPORTS

VIDEO = '.mp4,.mov,.m4v,.webm,.avi'
EXPORT = '.zip,.xml,.fit,.csv,.json'
EEG = '.edf,.bdf,.set,.fdt,.vhdr,.eeg,.vmrk,.fif'
RR = '.csv,.txt,.tsv'

PARTS: dict[str, dict] = {
    'P01/hrv': {'mode': 'file', 'accept': RR, 'what': 'Resting HRV: the RR intervals of a 5 minute morning recording with a chest strap'},
    'P01/cardio_response': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'Heart rate during a set exercise and the recovery after it'},
    'P01/vo2max': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'VO2 max test (CPET) from the lab'},
    'P01/lactate': {'mode': 'file', 'accept': '.csv,.txt', 'what': 'Lactate step test results'},
    'P01/biomarkers': {'mode': 'file', 'accept': '.pdf,.csv', 'what': 'Blood test report (PDF from the lab)'},
    'P02/eeg': {'mode': 'file', 'accept': EEG, 'what': 'EEG recording (EDF, BDF, FIF, BrainVision or EEGLAB)'},
    'P03/gait': {'mode': 'file', 'accept': VIDEO, 'what': 'Running video from the side, whole body in frame'},
    'P04/strength': {'mode': 'typed', 'what': 'Lifts: exercise, weight and reps'},
    'P04/sprint': {'mode': 'file', 'accept': VIDEO, 'what': 'Sprint video from the side (the time is typed by the coach)'},
    'P04/endurance': {'mode': 'file', 'accept': VIDEO, 'what': 'Endurance session video (distance and time are typed by the coach)'},
    'P05/sleep': {'mode': 'export', 'accept': EXPORT, 'kind': 'sleep', 'what': 'Sleep: nights from your watch or ring app'},
    'P05/wellness': {'mode': 'typed', 'what': 'Wellness questionnaire'},
    'P05/soreness': {'mode': 'typed', 'what': 'Muscle soreness'},
    'P05/perceived_recovery': {'mode': 'typed', 'what': 'How recovered you feel'},
    'P05/morning_hr': {'mode': 'file', 'accept': RR, 'what': 'Morning heart rate and HRV: the RR export of the morning recording'},
    'P05/sleep_study': {'mode': 'file', 'accept': '.edf,.csv,.txt', 'what': 'Sleep lab study: signal EDF and the scored hypnogram'},
    'P05/recovery_blood': {'mode': 'file', 'accept': '.pdf', 'what': 'Recovery blood markers (PDF from the lab)'},
    'P06/checkin': {'mode': 'checkin', 'what': 'Mood, motivation and stress: your coach emails you a check-in'},
    'P07/intake': {'mode': 'export', 'accept': EXPORT, 'kind': 'weight', 'what': 'Weigh-ins from your scale app (foods are added with your coach)'},
    'P08/conditions': {'mode': 'typed', 'what': 'Weather, heat and travel (looked up or typed by the coach)'},
    'P09/injury_blood': {'mode': 'file', 'accept': '.pdf', 'what': 'Blood markers linked to injury risk (PDF from the lab)'},
    'P09/injury_eeg': {'mode': 'file', 'accept': '.edf,.bdf,.fif', 'what': 'Resting EEG recording'},
    'P09/injury_screen': {'mode': 'typed', 'what': 'Strength screening (Nordic, hip forces)'},
    'P11/event': {'mode': 'mixed', 'accept': EXPORT + ',' + VIDEO, 'kind': 'activity',
                  'what': 'Races and timed sessions from your watch app, or a video of the event'},
}


def _platforms(key: str, mode: str) -> list[dict]:
    out, seen = [], set()
    entries = (EXPORTS if mode in ('export', 'mixed') else []) + [e for e in CATALOG.get(key, []) if e['route'] in ('file', 'look')]
    for e in entries:
        if e['name'] in seen:
            continue
        seen.add(e['name'])
        out.append({'name': e['name'], 'url': e.get('url'), 'how': e.get('how') or (f"Download {e['export']}." if e.get('export') else '')})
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
                          'platforms': _platforms(key, spec['mode'])})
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
