"""One box for any file on the athlete's page (owner 2026-12-10: "upload any type of file of what is required and it
will automatically be added to the right place").

classify() looks at the file name and the first bytes (CSV header, EDF header, PDF text, video metadata) and returns
the shelves it fits, best first, with the date the file itself states when it states one. Nothing is guessed from
the athlete's name or the coach's notes. The route then prefers a shelf the coach asked for, picks baseline or test
from what is already on that shelf, and the result page offers a one-tap move to the other shelves that also fit.

Whole-account watch / ring exports (.zip, .xml, .fit, .json, WHOOP and Oura CSV) are not classified here: the export
readers (exports.py) read them and file the nights, sessions and weigh-ins themselves.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import struct

from . import athlete_folder, exports

VIDEO = tuple(athlete_folder.VIDEO.split(','))
EEG_ONLY = ('.bdf', '.set', '.fdt', '.vhdr', '.eeg', '.vmrk', '.fif')
EXPORT_EXT = ('.zip', '.xml', '.fit', '.json', '.tcx', '.gpx')
TEXT = ('.csv', '.txt', '.tsv')
ACCEPT = sorted(set(athlete_folder.EXPORT.split(',') + athlete_folder.VIDEO.split(',') + athlete_folder.EEG.split(',')
                    + ['.pdf', '.txt', '.tsv']))

RR_COLS = {'rr', 'rr_ms', 'rr_s', 'ibi', 'ibi_ms', 'rr_interval', 'rr_intervals', 'rrinterval', 'nn', 'nn_ms', 'interval_ms', 'rri'}
STAGE_COLS = {'stage', 'sleep_stage', 'hypnogram', 'epoch_stage'}
STAGES = {'W', 'N1', 'N2', 'N3', 'REM', 'R', '1', '2', '3', '4', 'WAKE'}
RECOVERY_WORDS = ('creatine kinase', ' ck ', 'c-reactive', 'crp', 'urea', 'cortisol', 'testosterone')
INJURY_WORDS = ('vitamin d', '25-oh', '25(oh)', 'ferritin', 'calcium', 'haemoglobin', 'hemoglobin')


def _norm(h: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', h.strip().lower()).strip('_')


def _header(text: str) -> tuple[list[str], list[list[str]]]:
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith('#')][:40]
    if not lines:
        return [], []
    sep = '\t' if '\t' in lines[0] else ';' if lines[0].count(';') > lines[0].count(',') else ','
    rows = [[c.strip().strip('"') for c in ln.split(sep)] for ln in lines]
    return [_norm(c) for c in rows[0]], rows[1:]


def _date(s: str) -> str | None:
    s = (s or '').strip()
    m = re.search(r'(\d{4})-(\d{2})-(\d{2})', s)
    if m:
        return _ok(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r'\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b', s)
    if m:                                        # day first (EU labs); a US date with day > 12 still reads right
        d, mo = int(m[1]), int(m[2])
        if mo > 12 and d <= 12:
            d, mo = mo, d
        return _ok(int(m[3]), mo, d)
    return None


NOT_USED = 'a skin conductance (EDA) recording'     # its pipeline (P06) was removed (owner 2027-01-01)


def _ok(y, mo, d) -> str | None:
    try:
        x = dt.date(y, mo, d)
    except ValueError:
        return None
    return x.isoformat() if dt.date(2000, 1, 1) <= x <= dt.date.today() else None


def _csv(name: str, text: str) -> tuple[list[str], str | None, str]:
    if exports._kind_of_csv(name, text):         # WHOOP / Oura CSV: an app export
        return ['export'], None, 'an app export'
    cols, rows = _header(text)
    cs = set(cols)
    date = None
    if 'date' in cs and rows:
        i = cols.index('date')
        date = next((d for r in rows if len(r) > i and (d := _date(r[i]))), None)
    m = re.search(r'^#\s*test_date\s*:\s*(\S+)', text, re.M)
    if date is None and m:
        date = _date(m[1])
    e4 = _e4(name, text)
    if e4:
        return e4
    if cs & RR_COLS or (len(cols) == 1 and len(rows) >= 2 and all(re.fullmatch(r'\d{3,4}(\.\d+)?', r[0] or '') for r in rows[:20] if r)):
        return ['P01/hrv', 'P05/morning_hr'], date, 'RR intervals (one row per heartbeat)'
    if any('lactate' in c for c in cols):
        return ['P01/lactate'], date, 'a lactate step test'
    if any(c.startswith('vo2') for c in cols):
        return ['P01/vo2max'], date, 'a VO2 test'
    if 'marker' in cs and 'value' in cs:
        return ['P01/biomarkers'], date, 'blood results'
    if cs & STAGE_COLS or (len(cols) <= 2 and len(rows) >= 10 and sum((r[-1] or '').upper() in STAGES for r in rows) >= len(rows) * 0.8
                         and any((r[-1] or '').upper() in ('W', 'N1', 'N2', 'N3', 'REM', 'R', 'WAKE') for r in rows)):
        return ['P05/sleep_study'], date, 'a scored hypnogram'
    if cs & {'emg_left_mv', 'emg_right_mv', 'emg_left_uv', 'emg_right_uv', 'emg_mv', 'emg_uv'}:
        return ['P03/emg'], date, 'a surface EMG recording'
    if cs & {'eda_us', 'eda_microsiemens', 'gsr_us', 'scl_us'}:
        return [], date, NOT_USED
    if cs & {'ppg', 'bvp', 'ppg_au', 'pleth'}:
        return ['P01/ppg'], date, 'a pulse waveform (PPG) recording'
    if cs & {'resp', 'rsp', 'resp_belt', 'respiration'}:
        return ['P01/breathing'], date, 'a breathing (respiration belt) recording'
    if ('hr_bpm' in cs or 'heart_rate' in cs or 'hr' in cs) and ('phase' in cs or 'time_s' in cs):
        return ['P01/cardio_response'], date, 'heart rate during an exercise and the recovery'
    return [], date, ''


def _e4(name: str, text: str):
    """Empatica E4 single-signal export: EDA.csv or BVP.csv, line 1 = Unix start time, line 2 = sampling rate."""
    base = name.rsplit('/', 1)[-1].lower()
    if base not in ('eda.csv', 'bvp.csv'):
        return None
    lines = [ln.split(',')[0].strip() for ln in text.splitlines()[:2]]
    try:
        start, fs = float(lines[0]), float(lines[1])
    except (ValueError, IndexError):
        return None
    if start < 1e9 or fs <= 0:
        return None
    day = dt.datetime.fromtimestamp(start, tz=dt.timezone.utc).date()
    date = _ok(day.year, day.month, day.day)
    if base == 'eda.csv':
        return [], date, NOT_USED
    return ['P01/ppg'], date, 'an Empatica pulse waveform (BVP) recording'


def _edf(head: bytes) -> tuple[list[str], str | None, str]:
    """EDF / BDF header: 8 version, 80 patient, 80 recording, 8 start date dd.mm.yy, 8 time, 8 header bytes,
    44 reserved, 8 number of records, 8 record seconds, 4 signal count, then 16-byte labels."""
    if len(head) < 256:
        return [], None, ''
    try:
        d, mo, y = (int(x) for x in head[168:176].decode('ascii').split('.'))
        nrec, dur, ns = int(head[236:244].decode().strip()), float(head[244:252].decode().strip()), int(head[252:256].decode().strip())
    except ValueError:
        return ['P02/eeg', 'P09/injury_eeg'], None, 'an EEG recording'
    date = _ok(2000 + y if y < 85 else 1900 + y, mo, d)
    labels = ' '.join(head[256 + 16 * i:272 + 16 * i].decode('latin-1').upper() for i in range(min(ns, (len(head) - 256) // 16)))
    hours = nrec * dur / 3600 if nrec > 0 else 0
    reserved = head[192:236].decode('latin-1')
    if 'HYPNOGRAM' in labels or 'ANNOTATION' in labels and ns <= 2:
        return ['P05/sleep_study'], date, 'a scored hypnogram (EDF+)'
    if hours >= 2 or any(k in labels for k in ('EOG', 'EMG', 'SAO2', 'SPO2', 'RESP', 'THOR', 'ABDO')):
        return ['P05/sleep_study'], date, f'a sleep lab recording ({hours:.1f} h)'
    return ['P02/eeg', 'P09/injury_eeg'], date, 'an EEG recording' + (' (EDF+)' if reserved.startswith('EDF+') else '')


def _pdf(data: bytes) -> tuple[list[str], str | None, str]:
    from .. import labpdf
    try:
        text = ' '.join(labpdf.pdf_pages(data)).lower()
    except Exception:  # noqa: BLE001 - not a readable PDF: still a PDF, the part's reader explains at import
        return ['P01/biomarkers', 'P05/recovery_blood', 'P09/injury_blood'], None, 'a PDF (no readable text)'
    found = _lab_markers(data)
    rec = sum(w in f' {text} ' for w in RECOVERY_WORDS)
    inj = sum(w in text for w in INJURY_WORDS)
    order = ['P01/biomarkers', 'P05/recovery_blood', 'P09/injury_blood']
    if rec > inj and rec >= 2:
        order = ['P05/recovery_blood', 'P01/biomarkers', 'P09/injury_blood']
    elif inj > rec and inj >= 2:
        order = ['P09/injury_blood', 'P01/biomarkers', 'P05/recovery_blood']
    m = re.search(r'(collect\w*|drawn|sample date|specimen date|date of collection)[^0-9a-z]{0,20}([0-9][0-9./-]{6,10})', text)
    date = _date(m[2]) if m else None
    if not date:
        date = next((d for t in re.findall(r'\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{4}', text) if (d := _date(t))), None)
    if found:   # owner 2026-12-14: one lab report fills every blood shelf that uses one of its markers
        order = [k for k in order if found & BLOOD_KEYS[k]] or order
        return order, date, 'a lab report (' + ', '.join(sorted(found)) + ')'
    return order, date, 'a lab report'


BLOOD_SHELVES = ('P01/biomarkers', 'P05/recovery_blood', 'P09/injury_blood')
BLOOD_KEYS = {'P01/biomarkers': {'ferritin', 'haemoglobin', 'creatine_kinase', '25_oh_vitamin_d', 'c_reactive_protein',
                                 'cortisol', 'testosterone', 'urea_nitrogen'},
              'P05/recovery_blood': {'creatine_kinase', 'c_reactive_protein', 'urea_nitrogen', 'cortisol', 'testosterone'},
              'P09/injury_blood': {'25_oh_vitamin_d', 'ferritin', 'haemoglobin', 'creatine_kinase', 'c_reactive_protein',
                                   'testosterone'}}


def _lab_markers(data: bytes) -> set:
    """Catalogue keys the lab PDF reader is sure of (a value and a unit), so each shelf gets the PDF only when the
    PDF holds one of that shelf's markers."""
    from .. import labpdf
    try:
        parsed = labpdf.read_lab_pdf(data)
    except Exception:  # noqa: BLE001
        return set()
    return {r['marker_key'] for r in parsed['results'] if r.get('marker_key') and r['status'] == 'ok' and r['value'] is not None}


def video_date(head: bytes, tail: bytes) -> str | None:
    """MP4 / MOV 'mvhd' creation time (seconds since 1904, UTC), written by phones and cameras."""
    for buf in (head, tail):
        i = buf.find(b'mvhd')
        if i < 0 or len(buf) < i + 20:
            continue
        version = buf[i + 4]
        try:
            secs = struct.unpack('>Q', buf[i + 8:i + 16])[0] if version == 1 else struct.unpack('>I', buf[i + 8:i + 12])[0]
        except struct.error:
            continue
        if secs:
            t = dt.datetime(1904, 1, 1) + dt.timedelta(seconds=secs)
            return _ok(t.year, t.month, t.day)
    return None


def classify(name: str, head: bytes, tail: bytes = b'', whole=None) -> dict:
    """-> {'kind': 'export' | 'file' | 'unknown', 'parts': [shelf keys, best first], 'date': 'YYYY-MM-DD' | None,
    'what': short words for the athlete}. whole() returns the full bytes (PDFs only)."""
    low = name.lower()
    ext = '.' + low.rsplit('.', 1)[-1] if '.' in low else ''
    if ext in VIDEO:
        return {'kind': 'file', 'parts': ['P03/gait', 'P03/lifting', 'P03/cycling', 'P03/swimming', 'P04/sprint', 'P04/endurance', 'P11/event'], 'date': video_date(head, tail), 'what': 'a video'}
    if ext in EXPORT_EXT or low.endswith(exports.GZ):
        return {'kind': 'export', 'parts': [], 'date': None, 'what': 'an app export'}
    if ext == '.pdf':
        parts, date, what = _pdf(whole() if whole else head)
        return {'kind': 'file', 'parts': parts, 'date': date, 'what': what,
                'every': what.startswith('a lab report (')}
    if ext in ('.edf',):
        parts, date, what = _edf(head)
        return {'kind': 'file', 'parts': parts, 'date': date, 'what': what}
    if ext in EEG_ONLY:
        return {'kind': 'file', 'parts': ['P02/eeg'] + (['P09/injury_eeg'] if ext in ('.bdf', '.fif') else []), 'date': None, 'what': 'an EEG recording'}
    if ext in TEXT:
        parts, date, what = _csv(name, head.decode('utf-8-sig', errors='replace'))
        if parts == ['export']:
            return {'kind': 'export', 'parts': [], 'date': None, 'what': what}
        return {'kind': 'file' if parts else 'unknown', 'parts': parts, 'date': date, 'what': what}
    return {'kind': 'unknown', 'parts': [], 'date': None, 'what': ''}


def choose(parts: list[str], asked: dict, counts: dict) -> str:
    """The shelf for one file: among the shelves it fits, one the coach asked for that still waits for trials, then any
    the coach asked for, then the best fit."""
    def missing(k):
        need = (asked.get(k) or {}).get('baselines') or 2
        c = counts.get(k, {})
        return need - c.get('baseline', 0) + (0 if c.get('testing', 0) else 1)
    wanted = [k for k in parts if k in asked]
    open_ = [k for k in wanted if missing(k) > 0]
    return (open_ or wanted or parts)[0]


def role_for(key: str, asked: dict, counts: dict, day: str | None = None) -> str:
    """Baselines first, then the test. For a video (`day` given) days are counted, not clips: several clips of one workout are
    one occasion, so a clip is never the test against clips of the same day."""
    need = (asked.get(key) or {}).get('baselines') or 2
    if day is not None:
        days = counts.get(key, {}).get('days', set())
        return 'baseline' if day in days or len(days) < need else 'testing'
    return 'baseline' if counts.get(key, {}).get('baseline', 0) < need else 'testing'
