"""SYNTHETIC whole-account exports for tests and the demo, built to the publicly described layouts.

Not measurements of anyone. Every file name and every device/source name carries SYNTHETIC.
Layouts followed (none checked against a real account's export):
  Apple Health   export.xml with <Record type="HKCategoryTypeIdentifierSleepAnalysis" ...>, BodyMass, BodyFatPercentage,
                 HeartRateVariabilitySDNN, RestingHeartRate and <Workout> (old attributes and iOS 16+ WorkoutStatistics)
  FIT            FIT protocol 2.0: file_id, session and activity messages, CRC-16 as in the FIT SDK
  Garmin export  DI_CONNECT/DI-Connect-Fitness/*_summarizedActivities.json (ms, cm), DI-Connect-Wellness/*_sleepData.json
                 (GMT timestamps), *_userBioMetrics.json (grams), nested zip of .fit files
  Fitbit Takeout Takeout/Fitbit/Global Export Data/sleep-YYYY-MM-DD.json, exercise-N.json
  WHOOP          sleeps.csv, workouts.csv, physiological_cycles.csv with WHOOP's column titles
  Oura           sleep.csv with bedtime_start, bedtime_end, total_sleep_duration (s), type
"""
from __future__ import annotations

import datetime as dt
import io
import json
import random
import struct
import zipfile

FIT_EPOCH = dt.datetime(1989, 12, 31, tzinfo=dt.timezone.utc)
_CRC = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401, 0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]
SPORT = {'running': 1, 'cycling': 2, 'swimming': 5, 'training': 10, 'rowing': 15}


def _days(n, today):
    return [today - dt.timedelta(days=i) for i in range(n, 0, -1)]


def fit_crc(data: bytes, crc: int = 0) -> int:
    for b in data:
        tmp = _CRC[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC[b & 0xF]
        tmp = _CRC[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC[(b >> 4) & 0xF]
    return crc


def fit_activity(sport: str, start_utc: dt.datetime, timer_s: float, distance_m: float | None, avg_hr: int | None,
                 utc_offset_s: int = 3600, sub_sport: int = 0) -> bytes:
    """A minimal valid FIT activity file: file_id + session + activity."""
    ts = lambda t: int((t - FIT_EPOCH).total_seconds())  # noqa: E731
    end = start_utc + dt.timedelta(seconds=timer_s)
    body = bytearray()

    def define(local, glob, fields):
        body.extend(struct.pack('<BBBHB', 0x40 | local, 0, 0, glob, len(fields)))
        for num, size, base in fields:
            body.extend(struct.pack('<BBB', num, size, base))

    define(0, 0, [(0, 1, 0x00), (1, 2, 0x84), (4, 4, 0x86)])
    body.extend(struct.pack('<BBHI', 0, 4, 255, ts(start_utc)))
    define(1, 18, [(253, 4, 0x86), (2, 4, 0x86), (7, 4, 0x86), (8, 4, 0x86), (9, 4, 0x86), (5, 1, 0x00), (6, 1, 0x00), (16, 1, 0x02)])
    body.extend(struct.pack('<BIIIIIBBB', 1, ts(end), ts(start_utc), int(timer_s * 1000), int(timer_s * 1000),
                            int((distance_m or 0) * 100) if distance_m else 0xFFFFFFFF, SPORT[sport], sub_sport, avg_hr or 0xFF))
    define(2, 34, [(253, 4, 0x86), (5, 4, 0x86), (1, 2, 0x84)])
    body.extend(struct.pack('<BIIH', 2, ts(end), ts(end) + utc_offset_s, 1))
    header = struct.pack('<BBHI4s', 14, 0x20, 2132, len(body), b'.FIT')
    header += struct.pack('<H', fit_crc(header))
    data = header + bytes(body)
    return data + struct.pack('<H', fit_crc(data))


def fit_strength(start_utc: dt.datetime, sets: list[tuple], *, titles=(), sub_sport=20, timer_s=2400, utc_offset_s=0) -> bytes:
    """SYNTHETIC strength workout. sets: [(category, subtype, reps, kg)], None = not in the file; the word 'rest' = a rest period.
    titles: [(category, subtype, name)] as a watch writes them for its own exercises."""
    ts = lambda s: int((start_utc - FIT_EPOCH).total_seconds() + s)  # noqa: E731
    body, no = bytearray(), lambda v, f=1: 0xFFFF if v is None else int(round(v * f))

    def define(local, glob, fields):
        body.extend(struct.pack('<BBBHB', 0x40 | local, 0, 0, glob, len(fields)))
        for f in fields:
            body.extend(struct.pack('<BBB', *f))
    define(0, 0, [(0, 1, 0x00), (1, 2, 0x84), (4, 4, 0x86)])
    body.extend(struct.pack('<BBHI', 0, 4, 255, ts(0)))
    define(1, 225, [(254, 4, 0x86), (0, 4, 0x86), (3, 2, 0x84), (4, 2, 0x84), (5, 1, 0x02), (6, 4, 0x86), (7, 2, 0x84), (8, 2, 0x84)])
    for i, s in enumerate(sets):
        cat, sub, reps, kg = (None, None, None, None) if s == 'rest' else s
        body.extend(struct.pack('<BIIHHBIHH', 1, ts(60 * i + 40), 40000, no(reps), no(kg, 16), 0 if s == 'rest' else 1, ts(60 * i), no(cat), no(sub)))
    if titles:
        define(2, 264, [(0, 2, 0x84), (1, 2, 0x84), (2, 24, 0x07)])
        for cat, sub, name in titles:
            body.extend(struct.pack('<BHH24s', 2, cat, sub, name.encode()[:23]))
    define(3, 18, [(253, 4, 0x86), (2, 4, 0x86), (7, 4, 0x86), (8, 4, 0x86), (5, 1, 0x00), (6, 1, 0x00)])
    body.extend(struct.pack('<BIIIIBB', 3, ts(timer_s), ts(0), timer_s * 1000, timer_s * 1000, 10, sub_sport))
    define(4, 34, [(253, 4, 0x86), (5, 4, 0x86), (1, 2, 0x84)])
    body.extend(struct.pack('<BIIH', 4, ts(timer_s), ts(timer_s) + utc_offset_s, 1))
    header = struct.pack('<BBHI4s', 14, 0x20, 2132, len(body), b'.FIT')
    data = header + struct.pack('<H', fit_crc(header)) + bytes(body)
    return data + struct.pack('<H', fit_crc(data))


def fit_recording(start_utc: dt.datetime, samples: list[dict], *, maker=1, product=4315, serial=3999000001, sport='running', rr_s=(),
                  utc_offset_s=0, strap: tuple | None = None, laps=(), stops=()) -> bytes:
    """SYNTHETIC FIT activity with one record per sample {t, hr, power, cadence, distance}; None = the field is not in that record.
    A sample with lat, lon and alt also gives position, altitude and the decimals of the cadence. laps: [(start s, end s, metres)], each ended
    by the button. stops: [(stop s, start s)] of the timer.
    maker/product: FIT codes (1/4315 Garmin fr965, 294 COROS). strap: (maker, product, serial) of a paired sensor."""
    ts = lambda s: int((start_utc - FIT_EPOCH).total_seconds() + s)  # noqa: E731
    body = bytearray()

    def define(local, glob, fields):
        body.extend(struct.pack('<BBBHB', 0x40 | local, 0, 0, glob, len(fields)))
        for num, size, base in fields:
            body.extend(struct.pack('<BBB', num, size, base))
    define(0, 0, [(0, 1, 0x00), (1, 2, 0x84), (2, 2, 0x84), (3, 4, 0x8C), (4, 4, 0x86)])
    body.extend(struct.pack('<BBHHII', 0, 4, maker, product, serial, ts(0)))
    if strap:
        define(5, 23, [(253, 4, 0x86), (0, 1, 0x02), (2, 2, 0x84), (4, 2, 0x84), (3, 4, 0x8C)])
        body.extend(struct.pack('<BIBHHI', 5, ts(0), 1, *strap))
    place = any(s.get('lat') is not None for s in samples)
    more = [(0, 4, 0x85), (1, 4, 0x85), (2, 2, 0x84), (53, 1, 0x02)] if place else []
    semi = lambda d: int(round(d * 2 ** 31 / 180))  # noqa: E731
    define(1, 20, [(253, 4, 0x86), (3, 1, 0x02), (4, 1, 0x02), (7, 2, 0x84), (5, 4, 0x86), *more])
    for s in samples:
        pick = lambda k, none, f=1: none if s.get(k) is None else int(round(s[k] * f))  # noqa: E731, B023
        whole = None if s.get('cadence') is None else int(s['cadence']) if place else int(round(s['cadence']))
        body.extend(struct.pack('<BIBBHI', 1, ts(s['t']), pick('hr', 0xFF), 0xFF if whole is None else whole, pick('power', 0xFFFF),
                                pick('distance', 0xFFFFFFFF, 100)))
        if place:
            body.extend(struct.pack('<iiHB', semi(s['lat']), semi(s['lon']), int(round((s['alt'] + 500) * 5)),
                                    0xFF if whole is None else int(round((s['cadence'] - whole) * 128))))
    if rr_s:
        define(2, 78, [(0, 10, 0x84)])
        for i in range(0, len(rr_s), 5):
            five = [int(round(x * 1000)) for x in rr_s[i:i + 5]]
            body.extend(struct.pack('<B5H', 2, *(five + [0xFFFF] * (5 - len(five)))))
    last = samples[-1]
    if laps:
        define(6, 19, [(253, 4, 0x86), (2, 4, 0x86), (7, 4, 0x86), (8, 4, 0x86), (9, 4, 0x86), (24, 1, 0x00)])
        for a, b, metres in laps:
            body.extend(struct.pack('<BIIIIIB', 6, ts(b), ts(a), int((b - a) * 1000), int((b - a) * 1000), int(metres * 100), 0))
    if stops:
        define(7, 21, [(253, 4, 0x86), (0, 1, 0x00), (1, 1, 0x00)])
        for a, b in stops:
            body.extend(struct.pack('<BIBB', 7, ts(a), 0, 4) + struct.pack('<BIBB', 7, ts(b), 0, 0))
    hrs = [s['hr'] for s in samples if s.get('hr') is not None]
    define(3, 18, [(253, 4, 0x86), (2, 4, 0x86), (7, 4, 0x86), (8, 4, 0x86), (9, 4, 0x86), (5, 1, 0x00), (6, 1, 0x00), (16, 1, 0x02)])
    body.extend(struct.pack('<BIIIIIBBB', 3, ts(last['t']), ts(0), last['t'] * 1000, last['t'] * 1000,
                            0xFFFFFFFF if last.get('distance') is None else int(last['distance'] * 100), SPORT[sport], 0,
                            round(sum(hrs) / len(hrs)) if hrs else 0xFF))
    define(4, 34, [(253, 4, 0x86), (5, 4, 0x86), (1, 2, 0x84)])
    body.extend(struct.pack('<BIIH', 4, ts(last['t']), ts(last['t']) + utc_offset_s, 1))
    header = struct.pack('<BBHI4s', 14, 0x20, 2132, len(body), b'.FIT')
    data = header + struct.pack('<H', fit_crc(header)) + bytes(body)
    return data + struct.pack('<H', fit_crc(data))


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


# ---------------------------------------------------------------- Apple Health
def apple_xml(today=None, nights=21, source='SYNTHETIC Apple Watch', oura_nights=0) -> bytes:
    today = today or dt.date.today()
    r = random.Random('apple')
    off = '+0100'
    L = ['<?xml version="1.0" encoding="UTF-8"?>', '<!DOCTYPE HealthData [', '<!ELEMENT HealthData (ExportDate,Me,(Record|Correlation|Workout|ActivitySummary|ClinicalRecord)*)>',
         '<!ATTLIST HealthData locale CDATA #REQUIRED>', ']>', '<HealthData locale="en_GB">', ' <ExportDate value="%s 08:00:00 %s"/>' % (today, off),
         ' <Me HKCharacteristicTypeIdentifierBiologicalSex="HKBiologicalSexNotSet"/>']
    fmt = lambda t: t.strftime('%Y-%m-%d %H:%M:%S ') + off  # noqa: E731
    rec = lambda typ, a, b, **kw: ' <Record type="%s" sourceName="%s" %s startDate="%s" endDate="%s"/>' % (  # noqa: E731
        typ, kw.pop('src', source), ' '.join(f'{k}="{v}"' for k, v in kw.items()), fmt(a), fmt(b))
    for i, d in enumerate(_days(nights, today)):
        src = 'SYNTHETIC Oura' if i >= nights - oura_nights else source
        bed = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(22, 45)) + dt.timedelta(minutes=r.randint(-20, 40))
        L.append(rec('HKCategoryTypeIdentifierSleepAnalysis', bed, bed + dt.timedelta(hours=8), value='HKCategoryValueSleepAnalysisInBed', src=src))
        t = bed + dt.timedelta(minutes=12)
        for stage, mins in (('AsleepCore', 150), ('AsleepDeep', 70), ('Awake', 6), ('AsleepREM', 95), ('AsleepCore', 100)):
            L.append(rec('HKCategoryTypeIdentifierSleepAnalysis', t, t + dt.timedelta(minutes=mins), value=f'HKCategoryValueSleepAnalysis{stage}', src=src))
            t += dt.timedelta(minutes=mins)
        wake = dt.datetime.combine(d, dt.time(7, 10))
        L.append(rec('HKQuantityTypeIdentifierHeartRateVariabilitySDNN', wake, wake, unit='ms', value=f'{55 + r.uniform(-8, 8):.1f}'))
        L.append(rec('HKQuantityTypeIdentifierRestingHeartRate', wake, wake, unit='count/min', value=str(48 + r.randint(-3, 3))))
        if i % 4 == 0:
            L.append(rec('HKQuantityTypeIdentifierBodyMass', wake, wake, unit='kg', value=f'{71.5 + r.uniform(-.6, .6):.2f}'))
            L.append(rec('HKQuantityTypeIdentifierBodyFatPercentage', wake, wake, unit='%', value=f'{0.13 + r.uniform(-.01, .01):.3f}'))
        if i % 3 == 0:
            st = dt.datetime.combine(d, dt.time(17, 30))
            mins = 25 + r.uniform(-1, 1)
            if i % 2:
                L.append(f' <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="{mins:.2f}" durationUnit="min" totalDistance="5" totalDistanceUnit="km" sourceName="{source}" startDate="{fmt(st)}" endDate="{fmt(st + dt.timedelta(minutes=mins))}">')
                L.append('  <MetadataEntry key="HKIndoorWorkout" value="0"/>')
            else:
                L.append(f' <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="{mins:.2f}" durationUnit="min" sourceName="{source}" startDate="{fmt(st)}" endDate="{fmt(st + dt.timedelta(minutes=mins))}">')
                L.append(f'  <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" startDate="{fmt(st)}" endDate="{fmt(st)}" sum="5.0" unit="km"/>')
                L.append(f'  <WorkoutStatistics type="HKQuantityTypeIdentifierHeartRate" startDate="{fmt(st)}" endDate="{fmt(st)}" average="152" minimum="110" maximum="174" unit="count/min"/>')
            L.append(' </Workout>')
    L.append(' <Workout workoutActivityType="HKWorkoutActivityTypeYoga" duration="40" durationUnit="min" sourceName="%s" startDate="%s 18:00:00 %s" endDate="%s 18:40:00 %s"/>' % (source, today - dt.timedelta(days=2), off, today - dt.timedelta(days=2), off))
    L.append('</HealthData>')
    return '\n'.join(L).encode()


def apple_zip(today=None, **kw) -> bytes:
    return _zip({'apple_health_export/export.xml': apple_xml(today, **kw), 'apple_health_export/export_cda.xml': b'<ClinicalDocument/>'})


# ---------------------------------------------------------------- Garmin export
def garmin_zip(today=None) -> bytes:
    today = today or dt.date.today()
    r = random.Random('garmin')
    acts, sleeps, bio, fits = [], [], [], {}
    for i, d in enumerate(_days(21, today)):
        bed = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(21, 50))            # GMT (local is +1 h)
        sleeps.append({'calendarDate': d.isoformat(), 'sleepStartTimestampGMT': bed.strftime('%Y-%m-%dT%H:%M:%S.0'),
                       'sleepEndTimestampGMT': (bed + dt.timedelta(hours=8, minutes=10)).strftime('%Y-%m-%dT%H:%M:%S.0'),
                       'deepSleepSeconds': 5400, 'lightSleepSeconds': 15000, 'remSleepSeconds': 6600, 'awakeSleepSeconds': 2400,
                       'deviceName': 'SYNTHETIC Forerunner'})
        if i % 3 == 0:
            st_local = dt.datetime.combine(d, dt.time(7, 30))
            secs = 1500 + r.randint(-40, 40)
            acts.append({'activityId': 900000 + i, 'name': 'SYNTHETIC Morning Run', 'activityType': 'running', 'sportType': 'RUNNING',
                         'startTimeLocal': (st_local - dt.datetime(1970, 1, 1)).total_seconds() * 1000,
                         'startTimeGmt': (st_local - dt.timedelta(hours=1) - dt.datetime(1970, 1, 1)).total_seconds() * 1000,
                         'duration': secs * 1000.0, 'distance': 500000.0, 'avgHr': 150})
        if i == 20:
            st_utc = dt.datetime.combine(d, dt.time(16, 0), tzinfo=dt.timezone.utc)
            fits['DI_CONNECT/DI-Connect-Uploaded-Files/UploadedFiles_0-_Part1.zip'] = _zip(
                {'SYNTHETIC_row_2000m.fit': fit_activity('rowing', st_utc, 445.3, 2000, 168)})
        if i % 7 == 0:
            bio.append({'metaData': {'calendarDate': d.isoformat()}, 'weight': {'weight': 71800.0 + r.randint(-300, 300), 'bodyFat': 13.1}})
    return _zip({'DI_CONNECT/DI-Connect-Fitness/synthetic@example.org_0_summarizedActivities.json': json.dumps([{'summarizedActivitiesExport': acts}]),
                 f'DI_CONNECT/DI-Connect-Wellness/{today}_{today}_1_sleepData.json': json.dumps(sleeps),
                 'DI_CONNECT/DI-Connect-Wellness/1_userBioMetrics.json': json.dumps(bio), **fits})


# ---------------------------------------------------------------- Fitbit Takeout
def fitbit_zip(today=None) -> bytes:
    today = today or dt.date.today()
    sl, ex = [], []
    for i, d in enumerate(_days(14, today)):
        a = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(23, 5))
        sl.append({'logId': 3000 + i, 'dateOfSleep': d.isoformat(), 'startTime': a.strftime('%Y-%m-%dT%H:%M:%S.000'),
                   'endTime': (a + dt.timedelta(hours=7, minutes=40)).strftime('%Y-%m-%dT%H:%M:%S.000'), 'minutesToFallAsleep': 9,
                   'minutesAsleep': 412, 'minutesAwake': 48, 'timeInBed': 460, 'efficiency': 90, 'type': 'stages', 'mainSleep': True})
        if i % 4 == 0:
            ex.append({'logId': 4000 + i, 'activityName': 'Run', 'averageHeartRate': 149, 'duration': 1490000, 'activeDuration': 1480000,
                       'startTime': dt.datetime.combine(d, dt.time(6, 45)).strftime('%m/%d/%y %H:%M:%S'), 'distance': 5.0, 'distanceUnit': 'Kilometer'})
    base = 'Takeout/Fitbit/Global Export Data/'
    return _zip({base + f'sleep-{today - dt.timedelta(days=14)}.json': json.dumps(sl), base + 'exercise-0.json': json.dumps(ex),
                 base + f'weight-{today}.json': json.dumps([{'logId': 1, 'weight': 158.4, 'bmi': 22.1, 'date': '01/01/26', 'time': '07:00:00'}])})


# ---------------------------------------------------------------- WHOOP
def whoop_zip(today=None) -> bytes:
    today = today or dt.date.today()
    s = ['Cycle start time,Cycle end time,Cycle timezone,Sleep onset,Wake onset,Sleep performance %,Respiratory rate (rpm),'
         'Asleep duration (min),In bed duration (min),Light sleep duration (min),Deep (SWS) duration (min),REM duration (min),'
         'Awake duration (min),Sleep need (min),Sleep debt (min),Sleep efficiency %,Sleep consistency %,Nap']
    w = ['Cycle start time,Cycle end time,Cycle timezone,Workout start time,Workout end time,Duration (min),Activity name,'
         'Activity Strain,Energy burned (cal),Max HR (bpm),Average HR (bpm),GPS enabled,Distance (meters)']
    c = ['Cycle start time,Cycle end time,Cycle timezone,Recovery score %,Resting heart rate (bpm),Heart rate variability (ms),Day Strain']
    for i, d in enumerate(_days(14, today)):
        on = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(23, 20))
        f = lambda t: t.strftime('%Y-%m-%d %H:%M:%S')  # noqa: E731
        s.append(f'{f(on)},{f(on + dt.timedelta(days=1))},UTC+01:00,{f(on)},{f(on + dt.timedelta(hours=7, minutes=50))},88,15.2,431,470,220,95,116,39,480,20,92,80,false')
        s.append(f'{f(on + dt.timedelta(hours=15))},{f(on + dt.timedelta(hours=16))},UTC+01:00,{f(on + dt.timedelta(hours=15))},{f(on + dt.timedelta(hours=15, minutes=40))},,,35,40,30,0,5,5,,,88,,true')
        c.append(f'{f(on)},{f(on + dt.timedelta(days=1))},UTC+01:00,70,{50 + i % 3},{62 + i % 5},11.2')
        if i % 3 == 0:
            st = dt.datetime.combine(d, dt.time(18, 0))
            w.append(f'{f(on)},{f(on + dt.timedelta(days=1))},UTC+01:00,{f(st)},{f(st + dt.timedelta(minutes=41))},41.2,Cycling,12.1,620,171,146,true,20000')
    return _zip({'SYNTHETIC_my_whoop_data/sleeps.csv': '\n'.join(s), 'SYNTHETIC_my_whoop_data/workouts.csv': '\n'.join(w),
                 'SYNTHETIC_my_whoop_data/physiological_cycles.csv': '\n'.join(c)})


# ---------------------------------------------------------------- Oura
def oura_zip(today=None) -> bytes:
    today = today or dt.date.today()
    rows = ['id,day,bedtime_start,bedtime_end,total_sleep_duration,time_in_bed,latency,awake_time,efficiency,type']
    for i, d in enumerate(_days(14, today)):
        a = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(23, 0))
        b = a + dt.timedelta(hours=8)
        rows.append(f'syn{i},{d},{a.isoformat()}+01:00,{b.isoformat()}+01:00,{7 * 3600 + 600},{8 * 3600},720,1800,89,long_sleep')
        rows.append(f'nap{i},{d},{d}T14:00:00+01:00,{d}T14:30:00+01:00,1500,1800,300,300,80,late_nap')
    return _zip({'SYNTHETIC_oura/sleep.csv': '\n'.join(rows), 'SYNTHETIC_oura/daily_sleep.csv': 'id,day,score\nx,2026-01-01,80'})


ALL = {'SYNTHETIC_apple_health_export.zip': apple_zip, 'SYNTHETIC_garmin_export.zip': garmin_zip,
       'SYNTHETIC_fitbit_takeout.zip': fitbit_zip, 'SYNTHETIC_whoop_export.zip': whoop_zip, 'SYNTHETIC_oura_export.zip': oura_zip}
