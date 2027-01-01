"""Readers for whole-account exports the athlete downloads for free (owner 2026-12-08, "option 2").

No approval, no API: the athlete (or coach) downloads the export from the app and drops it in the window. The file is
read once, turned into the same Items the sign-in connectors produce, and deleted; only the Items are kept (sealed)
until they are filed or the upload expires.

  apple_health   export.zip / export.xml from the iPhone Health app. Stream-parsed (iterparse + clear): the XML is
                 often over 1 GB. Sleep stages -> nights, Workouts -> sessions, BodyMass / BodyFatPercentage ->
                 weigh-ins, HRV SDNN and resting HR -> daily values (shown only).
  garmin_export  Garmin "Export your data" zip: *sleepData*.json, *summarizedActivities*.json, weight JSON and the
                 original .fit files (also inside nested zips).
  fit            a single .fit activity file (any watch), read with fitdecode (MIT licence): sport, time, distance and,
                 when the session message has them, heart rate, average and normalized power and Training Stress Score.
  .gz            a .fit, .tcx or .gpx compressed with gzip, alone or inside a zip (2026-12-23), as TrainingPeaks'
                 Workout Files export gives them. Unpacked in memory, at most MAX_SMALL_BYTES.
  fitbit_takeout Google Takeout Fitbit folder: sleep-*.json, exercise-*.json.
  whoop          WHOOP app data export: sleeps.csv, workouts.csv, physiological_cycles.csv.
  oura           Oura export: sleep.csv (bedtime_start / bedtime_end ...), or the older one-file CSV ("Bedtime
                 Start" ...). Oura data is marked no-AI (Oura's terms), on every Item and on the filed shelf.
  tcx / gpx      one activity file (2026-12-11) as Polar Flow, Strava, Suunto, Garmin and most apps export it: TCX
                 (Garmin Training Center v2: Activity Sport, Lap TotalTimeSeconds / DistanceMeters / AverageHeartRateBpm)
                 or GPX 1.1 (track points with time; distance by the haversine formula; sport from the track's <type>;
                 heart rate from the Garmin TrackPointExtension). A GPX without a sport type is not filed.
  concept2_csv   Concept2 online logbook CSV ("Log ID, Date, Description, Work Time (Seconds), Work Distance, Avg Heart
                 Rate, Type ..."; header as reported by users on the Concept2 forum, 2025): one row per workout.

HONEST LIMITS: every layout below follows public descriptions and open-source parsers; none was checked against a real
export of a real account. Field names are matched loosely (case, spaces, units in brackets) and units are checked
for plausibility. Heart-rate variability from apps is listed but never filed: the Atlas computes HRV from a recording
(owner rule). Fitbit weight is not read (the file does not say kg or lb). Health Connect (Android) exports are not read.
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import json
import re
import zipfile
import zlib
from pathlib import Path
from xml.etree.ElementTree import iterparse
from zoneinfo import ZoneInfo

from . import fit_lifts
from .base import Item, workout_values
from .sports import p11_sport

MAX_MEMBERS = 20000                 # files read from one zip (Garmin exports hold thousands of small files)
MAX_FIT = 3000                      # .fit files read from one export
MAX_XML_BYTES = 6 * 1024 ** 3       # Apple export.xml cap (uncompressed)
MAX_SMALL_BYTES = 200 * 1024 ** 2   # any other member


class ExportError(ValueError):
    pass


SOURCE_NAMES = {'apple_health': 'Apple Health export', 'garmin_export': 'Garmin Connect export', 'fit': 'FIT activity file',
                'fitbit_takeout': 'Fitbit (Google Takeout)', 'whoop': 'WHOOP export', 'oura': 'Oura export',
                'tcx': 'TCX activity file', 'gpx': 'GPX activity file', 'concept2_csv': 'Concept2 Logbook export'}
OURA_NOTE = "Oura's terms forbid using Oura data in AI: sessions filed from it are kept out of the AI analysis."


# ---------------------------------------------------------------- small helpers
def _norm(h: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', re.sub(r'\(.*?\)', '', str(h or '')).lower()).strip('_')


def _num(v):
    try:
        x = float(str(v).strip().replace(',', '.'))
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _hhmm(t: dt.datetime) -> str:
    return t.strftime('%H:%M')


def _parse_local(s: str):
    """'2026-11-01 23:10:00 +0100', ISO with or without offset -> aware or naive datetime (wall clock kept)."""
    s = str(s or '').strip()
    if not s:
        return None
    s = re.sub(r' ([+-]\d{4})$', r'\1', s).replace('Z', '+00:00')
    for f in ('%Y-%m-%d %H:%M:%S%z', '%Y-%m-%dT%H:%M:%S.%f%z', '%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%d %H:%M:%S',
              '%Y-%m-%dT%H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M', '%m/%d/%y %H:%M:%S'):
        try:
            return dt.datetime.strptime(s, f)
        except ValueError:
            continue
    try:
        return dt.datetime.fromisoformat(s)
    except ValueError:
        return None


def _to_local(t: dt.datetime | None, tz: ZoneInfo, assume_utc=False):
    if t is None:
        return None
    if t.tzinfo is None:
        return t.replace(tzinfo=dt.timezone.utc).astimezone(tz) if assume_utc else t
    return t if not assume_utc else t.astimezone(tz)


def _sleep_item(src, key, wake: dt.datetime, bed: dt.datetime, asleep_h, *, latency=None, awakenings=None,
                device=None, synthetic=False, no_ai=False):
    tib = (wake - bed).total_seconds() / 3600
    if not (1 <= tib <= 16):
        return None
    if asleep_h is not None and not (0 < asleep_h <= tib + 0.01):
        asleep_h = None
    date = wake.date().isoformat()
    s = {'bed_local': _hhmm(bed), 'wake_local': _hhmm(wake), 'sleep_h': round(asleep_h, 2) if asleep_h else None,
         'time_in_bed_h': round(tib, 2), 'latency_min': round(latency) if latency is not None else None,
         'awakenings': awakenings, 'quality': None, 'device': device or SOURCE_NAMES[src], 'no_ai': no_ai}
    title = f'Night to {date}' + (f' · {asleep_h:.1f} h asleep' if asleep_h else f' · {tib:.1f} h in bed')
    return Item(f'{src}:sleep:{key}', 'sleep', date, title, s, synthetic=synthetic)


def _activity_item(src, key, start: dt.datetime, label: str, time_s, distance_m=None, avg_hr=None, device=None,
                   synthetic=False, no_ai=False, extra=None):
    sport = p11_sport(label)
    if not sport or not time_s or time_s <= 0:
        return None
    if distance_m is not None and (distance_m <= 0 or distance_m / time_s > 30):     # > 30 m/s: not a human session
        distance_m = None
    date = start.date().isoformat()
    s = {'sport': sport, 'source_sport': str(label), 'distance_m': round(distance_m, 1) if distance_m else None,
         'time_s': round(float(time_s), 1), 'avg_hr': round(avg_hr) if avg_hr else None, 'start_local': _hhmm(start),
         'device': device or SOURCE_NAMES[src], 'no_ai': no_ai, **workout_values(extra or {}),
         'start_utc': (extra or {}).get('start_utc') or (start.astimezone(dt.timezone.utc).isoformat() if start.tzinfo else None),
         'utc_offset_min': (extra or {}).get('utc_offset_min')}
    km = f' · {distance_m / 1000:.2f} km' if distance_m else ''
    mins = int(time_s // 60)
    title = f'{date} {sport}{km} · {mins // 60}:{mins % 60:02d}:{int(time_s % 60):02d}' if mins >= 60 else f'{date} {sport}{km} · {mins}:{int(time_s % 60):02d}'
    return Item(f'{src}:act:{key}', 'activity', date, title, s, synthetic=synthetic)


def _weight_item(src, key, date: str, kg, fat=None, device=None, synthetic=False, no_ai=False):
    if kg is None or not (25 <= kg <= 250):
        return None
    if fat is not None and not (2 <= fat <= 60):
        fat = None
    s = {'body_mass_kg': round(kg, 2), 'body_fat_pct': round(fat, 1) if fat else None,
         'body_fat_method': 'bia_scale' if fat else None, 'device': device or SOURCE_NAMES[src], 'no_ai': no_ai}
    return Item(f'{src}:weight:{key}', 'weight', date, f'{kg:.1f} kg' + (f' · {fat:.1f} % fat' if fat else ''), s, synthetic=synthetic)


def _hrv_item(src, date, hrv_ms=None, metric=None, rhr=None, device=None, synthetic=False, no_ai=False):
    if hrv_ms is None and rhr is None:
        return None
    parts = [f'{metric} {hrv_ms:.0f} ms' if hrv_ms is not None else '', f'resting HR {rhr:.0f}' if rhr is not None else '']
    s = {'hrv_ms': round(hrv_ms, 1) if hrv_ms is not None else None, 'hrv_metric': metric, 'resting_hr': round(rhr) if rhr is not None else None,
         'device': device or SOURCE_NAMES[src], 'no_ai': no_ai}
    return Item(f'{src}:hrv:{date}', 'hrv', date, f'{date} ' + ' · '.join(p for p in parts if p), s, synthetic=synthetic)


def _union_hours(segs):
    total, cur_s, cur_e = 0.0, None, None
    for s, e in sorted(segs):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += (cur_e - cur_s).total_seconds()
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        total += (cur_e - cur_s).total_seconds()
    return total / 3600


# ---------------------------------------------------------------- Apple Health
AH_ASLEEP = ('Asleep', 'AsleepUnspecified', 'AsleepCore', 'AsleepDeep', 'AsleepREM')


def read_apple(stream, synthetic=False) -> tuple[list[Item], list[str]]:
    sleep, weights, fats, hrv, rhr, items = {}, {}, {}, {}, {}, []
    sources_seen = set()
    ctx = iterparse(stream, events=('start', 'end'))
    root = None
    for ev, el in ctx:
        if root is None and ev == 'start':
            root = el
            continue
        if ev != 'end':
            continue
        tag = el.tag
        if tag == 'Record':
            t, src = el.get('type', ''), el.get('sourceName', '')
            if t.endswith('SleepAnalysis'):
                v = el.get('value', '').replace('HKCategoryValueSleepAnalysis', '')
                a, b = _parse_local(el.get('startDate')), _parse_local(el.get('endDate'))
                if a and b and b > a:
                    sleep.setdefault(src, []).append((a, b, v))
                    sources_seen.add(src)
            elif t.endswith('BodyMass'):
                v, u = _num(el.get('value')), el.get('unit', 'kg')
                d = _parse_local(el.get('startDate'))
                if v and d:
                    weights[d.date().isoformat()] = (v * 0.45359237 if u == 'lb' else v / 1000 if u == 'g' else v, src)
            elif t.endswith('BodyFatPercentage'):
                v, d = _num(el.get('value')), _parse_local(el.get('startDate'))
                if v is not None and d:
                    fats[d.date().isoformat()] = v * 100 if v <= 1 else v
            elif t.endswith('HeartRateVariabilitySDNN'):
                v, d = _num(el.get('value')), _parse_local(el.get('startDate'))
                if v and d:
                    hrv.setdefault(d.date().isoformat(), []).append(v)
            elif t.endswith('RestingHeartRate'):
                v, d = _num(el.get('value')), _parse_local(el.get('startDate'))
                if v and d:
                    rhr[d.date().isoformat()] = v
            el.clear()
        elif tag == 'Workout':
            a, b = _parse_local(el.get('startDate')), _parse_local(el.get('endDate'))
            label = el.get('workoutActivityType', '').replace('HKWorkoutActivityType', '')
            dur, du = _num(el.get('duration')), el.get('durationUnit', 'min')
            time_s = (dur * 60 if du == 'min' else dur * 3600 if du == 'hr' else dur) if dur else ((b - a).total_seconds() if a and b else None)
            dist, unit = _num(el.get('totalDistance')), el.get('totalDistanceUnit')
            hr = None
            for st in el.findall('WorkoutStatistics'):        # iOS 16+: totals moved into child elements
                ty = st.get('type', '')
                if dist is None and 'Distance' in ty:
                    dist, unit = _num(st.get('sum')), st.get('unit')
                if ty.endswith('HeartRate'):
                    hr = _num(st.get('average'))
            m = {'km': 1000, 'm': 1, 'mi': 1609.344, 'yd': 0.9144}.get(unit or '', None)
            it = _activity_item('apple_health', f'{el.get("startDate")}', a, label, time_s, dist * m if dist and m else None, hr,
                                device=el.get('sourceName'), synthetic=synthetic,
                                no_ai='oura' in el.get('sourceName', '').lower()) if a else None
            if it:
                items.append(it)
            el.clear()
        if root is not None and tag in ('Record', 'Workout', 'ActivitySummary', 'Correlation', 'ClinicalRecord'):
            root.clear()                                        # keep memory flat on multi-GB exports
    # nights: one source per night (the one with most sleep), segments 3 h apart split nights
    nights = {}
    for src, segs in sleep.items():
        segs.sort()
        groups, cur = [], []
        for s in segs:
            if cur and (s[0] - max(x[1] for x in cur)).total_seconds() > 3 * 3600:
                groups.append(cur)
                cur = []
            cur.append(s)
        if cur:
            groups.append(cur)
        for g in groups:
            asleep = [(a, b) for a, b, v in g if v in AH_ASLEEP]
            bed, wake = min(a for a, _, _ in g), max(b for _, b, _ in g)
            h = _union_hours(asleep) if asleep else None
            staged = any(v in ('AsleepCore', 'AsleepDeep', 'AsleepREM') for _, _, v in g)
            awake = sum(1 for _, _, v in g if v == 'Awake') if staged else None
            inbed = [a for a, _, v in g if v == 'InBed']
            lat = (min(a for a, _ in asleep) - min(inbed)).total_seconds() / 60 if inbed and asleep else None
            key = wake.date().isoformat()
            cand = (h or 0, src, bed, wake, h, lat, awake)
            if key not in nights or cand[0] > nights[key][0]:
                nights[key] = cand
    for key, (_, src, bed, wake, h, lat, awake) in nights.items():
        it = _sleep_item('apple_health', key, wake, bed, h, latency=lat if lat is not None and 0 <= lat < 180 else None,
                         awakenings=awake, device=src, synthetic=synthetic, no_ai='oura' in src.lower())
        if it:
            items.append(it)
    for d, (kg, src) in weights.items():
        it = _weight_item('apple_health', d, d, kg, fats.get(d), device=src, synthetic=synthetic)
        if it:
            items.append(it)
    for d in sorted(set(hrv) | set(rhr)):
        it = _hrv_item('apple_health', d, sum(hrv[d]) / len(hrv[d]) if d in hrv else None, 'SDNN', rhr.get(d), synthetic=synthetic)
        if it:
            items.append(it)
    notes = []
    if any('oura' in s.lower() for s in sources_seen):
        notes.append('Some nights came from Oura through Apple Health: ' + OURA_NOTE)
    return items, notes


# ---------------------------------------------------------------- FIT (fitdecode, MIT)
def read_fit(data: bytes, name: str, tz: ZoneInfo, synthetic=False) -> list[Item]:
    import fitdecode
    sessions, offset = [], None
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.WARN) as fr:
            for frame in fr:
                if not isinstance(frame, fitdecode.FitDataMessage):
                    continue
                if frame.name == 'session':
                    g = lambda k: frame.get_value(k, fallback=None)  # noqa: E731
                    sessions.append({k: g(k) for k in ('sport', 'sub_sport', 'start_time', 'total_timer_time',
                                                       'total_elapsed_time', 'total_distance', 'avg_heart_rate', 'max_heart_rate',
                                                       'avg_power', 'normalized_power', 'training_stress_score')})
                elif frame.name == 'activity':
                    ts, lt = frame.get_value('timestamp', fallback=None), frame.get_value('local_timestamp', fallback=None)
                    if isinstance(ts, dt.datetime) and isinstance(lt, (dt.datetime, int)):
                        lt_dt = lt if isinstance(lt, dt.datetime) else dt.datetime(1989, 12, 31) + dt.timedelta(seconds=lt)
                        offset = lt_dt.replace(tzinfo=None) - ts.replace(tzinfo=None)
    except fitdecode.FitError as exc:
        raise ExportError(f'{name}: not a readable FIT file ({exc}).') from None
    out = []
    for s in sessions:
        st = s['start_time']
        if not isinstance(st, dt.datetime):
            continue
        st = st.replace(tzinfo=dt.timezone.utc)
        start = (st + offset).replace(tzinfo=None) if offset is not None else st.astimezone(tz)
        label = f'{s["sport"] or ""} {s["sub_sport"] or ""}'.strip()
        label = {'training': 'STRENGTH'}.get(str(s['sport']), label)
        it = _activity_item('fit', f'{st.isoformat()}', start, label.upper(), s['total_timer_time'] or s['total_elapsed_time'],
                            s['total_distance'], s['avg_heart_rate'], device=name, synthetic=synthetic,
                            extra={'max_hr_bpm': s['max_heart_rate'], 'avg_power_w': s['avg_power'],
                                   'weighted_power_w': s['normalized_power'], 'tss': s['training_stress_score'],
                                   'start_utc': st.isoformat(),
                                   'utc_offset_min': round(offset.total_seconds() / 60) if offset is not None else None})
        if it:
            out.append(it)
    return out


# the sport profile chosen on the watch (FIT sub_sport). "generic" (a plain Run or Ride) says neither; nor does "track",
# which without GPS can be a hall
FIT_INDOOR = {'treadmill', 'indoor_running', 'indoor_walking', 'indoor_cycling', 'indoor_hand_cycling', 'indoor_rowing', 'indoor_skiing',
              'indoor_climbing', 'indoor_wheelchair_run', 'indoor_wheelchair_walk', 'virtual_activity', 'spin', 'lap_swimming', 'elliptical',
              'stair_climbing'}
FIT_OUTDOOR = {'street', 'trail', 'ultra', 'obstacle', 'road', 'mountain', 'downhill', 'cyclocross', 'gravel_cycling', 'mixed_surface',
               'e_bike_mountain', 'open_water'}


def fit_setting(data: bytes) -> str:
    """'indoor' or 'outdoor' as the watch recorded it, '' when the file does not say (or its sessions disagree)."""
    import fitdecode
    if data[:2] == b'\x1f\x8b':
        data = _gunzip(data, 'The file')
    said = set()
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.WARN) as fr:
            for f in fr:
                if isinstance(f, fitdecode.FitDataMessage) and f.name == 'session':
                    sub = f.get_value('sub_sport', fallback=None)
                    said.add('indoor' if sub in FIT_INDOOR else 'outdoor' if sub in FIT_OUTDOOR else '')
    except fitdecode.FitError as exc:
        raise ExportError(f'Not a readable FIT file ({exc}).') from None
    return said.pop() if len(said) == 1 else ''


# ---------------------------------------------------------------- Garmin "Export your data"
def _garmin_ms(v):
    x = _num(v)
    return dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=x) if x and x > 1e11 else None


def read_garmin_json(name: str, obj, tz: ZoneInfo, synthetic=False) -> list[Item]:
    out, low = [], name.lower()
    rows = obj if isinstance(obj, list) else [obj]
    if 'summarizedactivities' in low:
        acts = []
        for r in rows:
            acts.extend(r.get('summarizedActivitiesExport', []) if isinstance(r, dict) and 'summarizedActivitiesExport' in r else [r])
        for a in acts:
            if not isinstance(a, dict):
                continue
            start = _garmin_ms(a.get('startTimeLocal')) or _to_local(_garmin_ms(a.get('startTimeGmt')), tz, True)
            dur = _num(a.get('duration'))
            time_s = dur / 1000 if dur and dur > 50000 else dur          # export: milliseconds
            dist = _num(a.get('distance'))
            if dist and time_s and dist / time_s > 30:
                dist = dist / 100                                        # export: centimetres
            it = _activity_item('garmin_export', str(a.get('activityId') or a.get('startTimeLocal')), start,
                                str(a.get('activityType') or a.get('sportType') or ''), time_s, dist, _num(a.get('avgHr')),
                                device='Garmin', synthetic=synthetic) if start else None
            if it:
                out.append(it)
    elif 'sleepdata' in low:
        for r in rows:
            if not isinstance(r, dict):
                continue
            a = _parse_local(r.get('sleepStartTimestampGMT')) or _garmin_ms(r.get('sleepStartTimestampGMT'))
            b = _parse_local(r.get('sleepEndTimestampGMT')) or _garmin_ms(r.get('sleepEndTimestampGMT'))
            if not a or not b:
                continue
            bed, wake = _to_local(a.replace(tzinfo=None), tz, True), _to_local(b.replace(tzinfo=None), tz, True)
            secs = sum(_num(r.get(k)) or 0 for k in ('deepSleepSeconds', 'lightSleepSeconds', 'remSleepSeconds'))
            it = _sleep_item('garmin_export', r.get('calendarDate') or wake.date().isoformat(), wake, bed,
                             secs / 3600 if secs else None, device='Garmin', synthetic=synthetic)
            if it:
                out.append(it)
    elif 'weight' in low or 'biometric' in low:
        for r in rows:
            if not isinstance(r, dict):
                continue
            w = r.get('weight')
            fat = _num(r.get('bodyFat'))
            if isinstance(w, dict):
                fat = fat if fat is not None else _num(w.get('bodyFat'))
                w = w.get('weight')
            kg = _num(w)
            if kg and kg > 1000:
                kg /= 1000                                               # export: grams
            meta = r.get('metaData') or {}
            date = str(meta.get('calendarDate') or r.get('calendarDate') or r.get('date') or '')[:10]
            if re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
                it = _weight_item('garmin_export', date, date, kg, fat, device='Garmin', synthetic=synthetic)
                if it:
                    out.append(it)
    return out


# ---------------------------------------------------------------- Fitbit (Google Takeout)
def read_fitbit_json(name: str, obj, synthetic=False) -> list[Item]:
    out, base = [], Path(name).name.lower()
    rows = obj if isinstance(obj, list) else []
    if base.startswith('sleep-'):
        for r in rows:
            a, b = _parse_local(r.get('startTime')), _parse_local(r.get('endTime'))
            if not a or not b or r.get('mainSleep') is False:
                continue
            mins = _num(r.get('minutesAsleep'))
            it = _sleep_item('fitbit_takeout', str(r.get('logId') or r.get('dateOfSleep')), b, a, mins / 60 if mins else None,
                             latency=_num(r.get('minutesToFallAsleep')), device='Fitbit', synthetic=synthetic)
            if it:
                out.append(it)
    elif base.startswith('exercise-'):
        for r in rows:
            a = _parse_local(r.get('startTime'))
            dur = _num(r.get('activeDuration')) or _num(r.get('duration'))
            dist, unit = _num(r.get('distance')), str(r.get('distanceUnit') or '').lower()
            m = {'kilometer': 1000, 'mile': 1609.344, 'meter': 1}.get(unit)
            it = _activity_item('fitbit_takeout', str(r.get('logId') or r.get('startTime')), a, str(r.get('activityName') or ''),
                                dur / 1000 if dur else None, dist * m if dist and m else None, _num(r.get('averageHeartRate')),
                                device='Fitbit', synthetic=synthetic) if a else None
            if it:
                out.append(it)
    return out


# ---------------------------------------------------------------- CSV (WHOOP, Oura)
def _rows(text: str):
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t')
    except csv.Error:
        dialect = csv.excel
    rd = csv.DictReader(io.StringIO(text), dialect=dialect)
    for r in rd:
        yield {_norm(k): v for k, v in r.items() if k}


def read_whoop_csv(name: str, text: str, synthetic=False) -> list[Item]:
    out, base = [], Path(name).name.lower()
    for r in _rows(text):
        if base.startswith('sleeps'):
            if str(r.get('nap', '')).strip().lower() in ('true', '1', 'yes'):
                continue
            a, b = _parse_local(r.get('sleep_onset')), _parse_local(r.get('wake_onset'))
            if not a or not b:
                continue
            asleep = _num(r.get('asleep_duration'))
            it = _sleep_item('whoop', b.date().isoformat(), b.replace(tzinfo=None), a.replace(tzinfo=None),
                             asleep / 60 if asleep else None, device='WHOOP', synthetic=synthetic)
        elif base.startswith('workouts'):
            a = _parse_local(r.get('workout_start_time'))
            dur = _num(r.get('duration'))
            it = _activity_item('whoop', r.get('workout_start_time', ''), a.replace(tzinfo=None), r.get('activity_name', ''),
                                dur * 60 if dur else None, _num(r.get('distance')), _num(r.get('average_hr')),
                                device='WHOOP', synthetic=synthetic) if a else None
        elif base.startswith('physiological_cycles'):
            a = _parse_local(r.get('cycle_start_time'))
            it = _hrv_item('whoop', a.date().isoformat(), _num(r.get('heart_rate_variability')), 'RMSSD',
                           _num(r.get('resting_heart_rate')), device='WHOOP', synthetic=synthetic) if a else None
        else:
            return out
        if it:
            out.append(it)
    return out


def read_oura_csv(name: str, text: str, synthetic=False) -> list[Item]:
    out, best = [], {}
    for r in _rows(text):
        a, b = _parse_local(r.get('bedtime_start')), _parse_local(r.get('bedtime_end'))
        if not a or not b:
            continue
        if str(r.get('type', 'long_sleep') or 'long_sleep') not in ('long_sleep', 'sleep', ''):
            continue
        tot = _num(r.get('total_sleep_duration'))
        h = tot / 3600 if tot and tot > 100 else tot                     # seconds in both known layouts
        lat = _num(r.get('latency') or r.get('sleep_latency'))
        wake, bed = b.replace(tzinfo=None), a.replace(tzinfo=None)
        it = _sleep_item('oura', wake.date().isoformat(), wake, bed, h, latency=lat / 60 if lat and lat > 120 else lat,
                         device='Oura', synthetic=synthetic, no_ai=True)
        if it and (it.date not in best or (it.summary['sleep_h'] or 0) > (best[it.date].summary['sleep_h'] or 0)):
            best[it.date] = it
    out.extend(best.values())
    return out


# ---------------------------------------------------------------- dispatcher
# ---------------------------------------------------------------- single activity files: TCX, GPX (2026-12-11)
def _local_tag(tag: str) -> str:
    return tag.rsplit('}', 1)[-1]


def _xml_root(data: bytes, name: str):
    from xml.etree.ElementTree import fromstring, ParseError
    if b'<!DOCTYPE' in data[:2048] or b'<!ENTITY' in data[:4096]:
        raise ExportError(f'{name}: XML with a DOCTYPE is not read.')          # no entity expansion from uploads
    try:
        return fromstring(data)
    except ParseError as exc:
        raise ExportError(f'{name}: not readable XML ({exc}).') from None


def _utc(s: str):
    t = _parse_local(s)
    if t is None:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def read_tcx(data: bytes, name: str, tz: ZoneInfo, synthetic=False) -> list[Item]:
    root = _xml_root(data, name)
    out = []
    for act in (e for e in root.iter() if _local_tag(e.tag) == 'Activity'):
        sport = act.get('Sport') or ''
        start = next((_utc(e.text) for e in act if _local_tag(e.tag) == 'Id' and e.text), None)
        secs = dist = hr_w = 0.0
        has_dist = False
        for lap in (e for e in act if _local_tag(e.tag) == 'Lap'):
            if start is None and lap.get('StartTime'):
                start = _utc(lap.get('StartTime'))
            f = {_local_tag(c.tag): c for c in lap}
            t = float(f['TotalTimeSeconds'].text) if 'TotalTimeSeconds' in f and f['TotalTimeSeconds'].text else 0.0
            secs += t
            if 'DistanceMeters' in f and f['DistanceMeters'].text:
                dist += float(f['DistanceMeters'].text)
                has_dist = True
            hr = f.get('AverageHeartRateBpm')
            v = next((c.text for c in hr if _local_tag(c.tag) == 'Value'), None) if hr is not None else None
            if v:
                hr_w += float(v) * t
        if start is None or not secs:
            continue
        label = sport if sport.lower() != 'other' else ''
        it = _activity_item('tcx', start.isoformat(), start.astimezone(tz), label.upper(), secs, dist if has_dist else None,
                            hr_w / secs if hr_w else None, device=name, synthetic=synthetic)
        if it:
            out.append(it)
    return out


def _haversine(a, b):
    import math
    r = 6371008.8
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def read_gpx(data: bytes, name: str, tz: ZoneInfo, synthetic=False) -> list[Item]:
    root = _xml_root(data, name)
    out = []
    for trk in (e for e in root.iter() if _local_tag(e.tag) == 'trk'):
        typ = next((e.text for e in trk if _local_tag(e.tag) == 'type' and e.text), '') or ''
        if typ.strip().isdigit():
            typ = ''                                   # numeric app codes are not a sport name we can trust
        pts, hrs = [], []
        for pt in (e for e in trk.iter() if _local_tag(e.tag) == 'trkpt'):
            t = next((_utc(e.text) for e in pt if _local_tag(e.tag) == 'time' and e.text), None)
            try:
                lat, lon = float(pt.get('lat')), float(pt.get('lon'))
            except (TypeError, ValueError):
                continue
            if t is not None:
                pts.append((lat, lon, t))
            hr = next((e.text for e in pt.iter() if _local_tag(e.tag) == 'hr' and e.text), None)
            if hr:
                hrs.append(float(hr))
        if len(pts) < 2:
            continue
        pts.sort(key=lambda x: x[2])
        secs = (pts[-1][2] - pts[0][2]).total_seconds()
        dist = sum(_haversine(a, b) for a, b in zip(pts, pts[1:]))
        it = _activity_item('gpx', pts[0][2].isoformat(), pts[0][2].astimezone(tz), typ.upper(), secs, dist,
                            sum(hrs) / len(hrs) if hrs else None, device=name, synthetic=synthetic)
        if it:
            out.append(it)
    return out


C2_COLS = ('Work Time (Seconds)', 'Work Distance', 'Date', 'Type')


def read_concept2_csv(name: str, text: str, tz: ZoneInfo, synthetic=False) -> list[Item]:
    """Concept2 logbook CSV: one row per workout. Date is the local start time; work time and distance exclude rest."""
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        r = {str(k).strip(): (v or '').strip() for k, v in r.items() if k}
        start = _parse_local(r.get('Date'))
        try:
            secs = float(r.get('Work Time (Seconds)') or 0)
            dist = float(r.get('Work Distance') or 0) or None
        except ValueError:
            continue
        hr = _num(r.get('Avg Heart Rate'))
        if start is None or not secs:
            continue
        start = start.astimezone(tz) if start.tzinfo else start
        label = r.get('Type') or 'RowErg'
        it = _activity_item('concept2_csv', r.get('Log ID') or start.isoformat(), start, label.upper(), secs, dist,
                            hr if hr and hr > 0 else None, device='Concept2 ' + label, synthetic=synthetic)
        if it:
            out.append(it)
    return out


def _decode(b: bytes) -> str:
    return b.decode('utf-8-sig', errors='replace')


def _kind_of_csv(name: str, text: str):
    base, head = Path(name).name.lower(), _norm(text.split('\n', 1)[0])
    if base.startswith(('sleeps', 'workouts', 'physiological_cycles')) and ('cycle_start_time' in head or 'workout_start_time' in head):
        return 'whoop'
    if 'bedtime_start' in head:
        return 'oura'
    first = text.split('\n', 1)[0]
    if all(c in first for c in C2_COLS):
        return 'concept2'
    return None


GZ = ('.fit.gz', '.tcx.gz', '.gpx.gz')


def _gunzip(data: bytes, name: str) -> bytes:
    """One gzip file, never more than MAX_SMALL_BYTES unpacked (a small file can unpack to many GB)."""
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as fh:
            out = fh.read(MAX_SMALL_BYTES + 1)
    except (OSError, EOFError, zlib.error):
        raise ExportError(f'{name}: not a readable .gz file.') from None
    if len(out) > MAX_SMALL_BYTES:
        raise ExportError(f'{name}: larger than {MAX_SMALL_BYTES // 1024 ** 2} MB once unpacked.')
    return out


def _apple_head(read_bytes) -> bool:
    """An Apple Health export.xml saved under another name (e.g. "export (1).xml", "apple_health_SYNTHETIC.xml"):
    recognised by its <HealthData> root, so the weigh-ins are read as well as the food days (run-all check 2026-12-14)."""
    try:
        with read_bytes(stream=True) as fh:
            return b'<HealthData' in fh.read(65536)
    except Exception:  # noqa: BLE001 - unreadable member: not Apple
        return False


MAX_STRENGTH = 30


def read(path: Path, filename: str, tz_name: str = 'UTC') -> dict:
    """-> {'source', 'source_name', 'items', 'notes', 'synthetic', 'ai_allowed', 'strength'}; strength: weight training
    sessions for lifts.py, which are no items because a person checks them first."""
    try:
        tz = ZoneInfo(tz_name or 'UTC')
    except Exception:  # noqa: BLE001  (unknown zone name from the browser)
        tz = ZoneInfo('UTC')
    synthetic = 'synthetic' in filename.lower()
    items, notes, sources, strength = [], [], set(), []
    low = filename.lower()

    def take(src, its):
        sources.add(src)
        items.extend(its)

    def member(name, read_bytes, size):
        n = name.lower()
        if n.endswith('.xml') and 'cda' not in n and (n.endswith('export.xml') or _apple_head(read_bytes)):
            if size > MAX_XML_BYTES:
                raise ExportError('The Apple Health export.xml is larger than 6 GB.')
            with read_bytes(stream=True) as fh:
                its, nts = read_apple(fh, synthetic)
            take('apple_health', its)
            notes.extend(nts)
            return
        if size > MAX_SMALL_BYTES:
            return
        if n.endswith(GZ):
            try:
                data = _gunzip(read_bytes(), Path(name).name)
            except ExportError as exc:
                notes.append(str(exc))
                return
            member(name[:-3], lambda stream=False: io.BytesIO(data) if stream else data, len(data))
            return
        if n.endswith('.fit'):
            if sum(1 for i in items if i.id.startswith('fit:')) >= MAX_FIT:
                return
            try:
                data = read_bytes()
                take('fit', read_fit(data, Path(name).name, tz, synthetic))
                strength.extend(fit_lifts.sessions(data, tz, device='FIT file', synthetic=synthetic))
            except ExportError as exc:
                notes.append(str(exc))
        elif n.endswith('.json'):
            base = Path(n).name
            try:
                obj = json.loads(_decode(read_bytes()))
            except ValueError:
                return
            if base.startswith(('sleep-', 'exercise-', 'weight-')) or 'fitbit' in n:
                take('fitbit_takeout', read_fitbit_json(name, obj, synthetic))     # Fitbit weight: unit not in the file, not read
            elif any(k in base for k in ('summarizedactivities', 'sleepdata', 'weight', 'biometric')):
                take('garmin_export', read_garmin_json(name, obj, tz, synthetic))
        elif n.endswith('.csv'):
            text = _decode(read_bytes())
            kind = _kind_of_csv(name, text)
            if kind == 'whoop':
                take('whoop', read_whoop_csv(name, text, synthetic))
            elif kind == 'oura':
                take('oura', read_oura_csv(name, text, synthetic))
            elif kind == 'concept2':
                take('concept2_csv', read_concept2_csv(name, text, tz, synthetic))
        elif n.endswith(('.tcx', '.gpx')):
            try:
                its = (read_tcx if n.endswith('.tcx') else read_gpx)(read_bytes(), Path(name).name, tz, synthetic)
            except ExportError as exc:
                notes.append(str(exc))
                return
            take('tcx' if n.endswith('.tcx') else 'gpx', its)
            if not its:
                notes.append(f'{Path(name).name}: no session with a sport type and a duration was found in it.')
        elif n.endswith('.zip'):                              # Garmin keeps the original .fit files in nested zips
            data = read_bytes()
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as inner:
                    for info in inner.infolist()[:MAX_MEMBERS]:
                        if info.filename.lower().endswith(('.fit', '.fit.gz')) and info.file_size <= MAX_SMALL_BYTES:
                            member(info.filename, lambda stream=False, i=info: inner.read(i), info.file_size)
            except zipfile.BadZipFile:
                return

    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_MEMBERS * 5:
                raise ExportError('This zip holds too many files to be an app export.')
            for info in infos:
                if info.is_dir():
                    continue
                def rb(stream=False, i=info):
                    return zf.open(i) if stream else zf.read(i)
                member(info.filename, rb, info.file_size)
    else:
        size = path.stat().st_size
        def rb(stream=False):
            return open(path, 'rb') if stream else path.read_bytes()
        member(low if low.endswith(('.xml', '.fit', '.json', '.csv', '.tcx', '.gpx')) else filename, rb, size)
    if not sources:
        raise ExportError('Not a recognised export. Accepted: Apple Health export.zip or export.xml, a Garmin Connect '
                          'export zip, a TrainingPeaks Workout Files zip, .fit, .tcx or .gpx activity files (also as .gz), Google Takeout (Fitbit), WHOOP, Oura or Concept2 logbook CSV exports.')
    # one session per start (a Garmin export has both the summary and the .fit of the same activity)
    seen, uniq = set(), []
    for it in sorted(items, key=lambda i: (0 if i.id.startswith('fit:') else 1)):
        k = (it.kind, it.date, it.summary.get('start_local'), it.summary.get('sport')) if it.kind == 'activity' else (it.kind, it.date, it.id.split(':')[0])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(it)
    main = 'garmin_export' if 'garmin_export' in sources else sorted(sources)[0]
    no_ai = any(i.summary.get('no_ai') for i in uniq)
    if 'oura' in sources:
        notes.append(OURA_NOTE)
    strength = sorted({s['id']: s for s in strength}.values(), key=lambda s: s['date'])
    if any(s['empty'] for s in strength):
        notes.append(f'{fit_lifts.NO_WEIGHTS[0].upper()}{fit_lifts.NO_WEIGHTS[1:]}.')
    if len(strength) > MAX_STRENGTH:
        notes.append(f'Only the newest {MAX_STRENGTH} of {len(strength)} strength workouts were taken, because each one is checked by a person.')
        strength = strength[-MAX_STRENGTH:]
    return {'source': main, 'source_name': SOURCE_NAMES[main], 'items': uniq, 'notes': list(dict.fromkeys(notes)),
            'synthetic': synthetic, 'ai_allowed': not no_ai, 'strength': strength}
