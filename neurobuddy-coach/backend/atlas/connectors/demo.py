"""SYNTHETIC demo accounts for the connectors (ATLAS_CONNECTORS_DEMO=1, and the tests).

Every provider gets an httpx MockTransport that answers its real endpoints with made-up data in the provider's own
format, so the whole path (sign-in window, token exchange, encrypted storage, listing, mapping, import, comparison) runs
without a real account. Every record carries "synthetic": true and the window and reports say SYNTHETIC.
The sign-in page is skipped: in demo mode the authorize URL points straight back at the Atlas callback.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import random
from urllib.parse import parse_qs

import httpx

DEMO_CODE = 'synthetic-demo-code'


def enabled() -> bool:
    import os
    return os.environ.get('ATLAS_CONNECTORS_DEMO', '').strip().lower() in ('1', 'true', 'yes')


def _days(n=28, today=None):
    today = today or dt.date.today()
    return [today - dt.timedelta(days=i) for i in range(n, 0, -1)]


def _rng(seed):
    return random.Random(seed)


# ---------------------------------------------------------------- per-provider synthetic records
def polar_nights(today=None):
    r, out = _rng('polar-sleep'), []
    for d in _days(28, today):
        bed = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(22, 50)) + dt.timedelta(minutes=r.randint(-30, 45))
        asleep = int((7.1 + r.uniform(-0.6, 0.6)) * 3600)
        wake = bed + dt.timedelta(seconds=asleep + r.randint(900, 2400))
        out.append({'polar_user': 'https://www.polaraccesslink.com/v3/users/1', 'date': (d - dt.timedelta(days=1)).isoformat(),
                    'sleep_start_time': bed.isoformat() + '+01:00', 'sleep_end_time': wake.isoformat() + '+01:00',
                    'device_id': 'SYNTHETIC-GRIT-X', 'light_sleep': int(asleep * .55), 'deep_sleep': int(asleep * .2),
                    'rem_sleep': asleep - int(asleep * .55) - int(asleep * .2), 'unrecognized_sleep_stage': 0,
                    'total_interruption_duration': r.randint(600, 2400), 'sleep_rating': r.choice([0, 3, 4, 4, 5]),
                    'sleep_score': r.randint(70, 90), 'synthetic': True})
    return {'nights': out}


def polar_notes(today=None):
    """SYNTHETIC sessions in the shape of Polar's v4 manual (read 2027-01-01)."""
    day = lambda n: f'{(today or dt.date.today()) - dt.timedelta(days=n)}T18:10:00.000'  # noqa: E731
    return [{'identifier': {'id': f'syn-note-{i}'}, 'startTime': day(n), 'stopTime': day(n), 'durationMillis': 3600000, 'name': name, 'sport': {'id': '15'},
             'product': {'modelName': 'POLAR VANTAGE V3'}, 'synthetic': True, **({'note': note} if note else {})}
            for i, (n, name, note) in enumerate([(3, 'Strength training', 'Squat 100 kg x 5, Bench 80 kg x 8'), (2, 'Running', 'Felt good, knee a bit sore'),
                                                 (1, 'Strength training', None)])]


def polar_exercises(today=None):
    r, out = _rng('polar-ex'), []
    for i, d in enumerate(_days(28, today)):
        if i % 3:
            continue
        secs = int(1500 + r.uniform(-60, 60))
        h, m, s = secs // 3600, secs % 3600 // 60, secs % 60
        out.append({'id': f'syn{i:03d}', 'upload_time': f'{d.isoformat()}T09:00:00Z', 'device': 'SYNTHETIC Polar Grit X',
                    'start_time': f'{d.isoformat()}T07:30:00', 'start_time_utc_offset': 60,
                    'duration': f'PT{h}H{m}M{s}S' if h else f'PT{m}M{s}S', 'distance': 5000.0,
                    'heart_rate': {'average': 150 + r.randint(-6, 6), 'maximum': 175}, 'sport': 'RUNNING',
                    'detailed_sport_info': 'RUNNING', 'synthetic': True})
    out.append({'id': 'synstr', 'start_time': f'{_days(2, today)[0].isoformat()}T18:00:00', 'duration': 'PT45M',
                'sport': 'OTHER', 'detailed_sport_info': 'STRENGTH_TRAINING', 'synthetic': True})   # not offered (not timed)
    return out


def garmin_push(today=None, user_id='SYNTHETIC-GARMIN-USER'):
    r = _rng('garmin')
    sleeps, acts, comps = [], [], []
    for i, d in enumerate(_days(21, today)):
        bed = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(22, 40), dt.timezone.utc) + dt.timedelta(minutes=r.randint(-25, 40))
        dur = int((7.6 + r.uniform(-0.5, 0.5)) * 3600)
        deep, rem = int(dur * .18), int(dur * .22)
        awake = r.randint(900, 2200)
        sleeps.append({'userId': user_id, 'summaryId': f'syn-sleep-{d.isoformat()}', 'calendarDate': d.isoformat(),
                       'startTimeInSeconds': int(bed.timestamp()) - 3600, 'startTimeOffsetInSeconds': 3600, 'durationInSeconds': dur,
                       'deepSleepDurationInSeconds': deep, 'remSleepInSeconds': rem,
                       'lightSleepDurationInSeconds': dur - deep - rem - awake, 'awakeDurationInSeconds': awake,
                       'validation': 'ENHANCED_FINAL', 'synthetic': True})
        if i % 3 == 0:
            start = dt.datetime.combine(d, dt.time(7, 0), dt.timezone.utc)
            acts.append({'userId': user_id, 'summaryId': f'syn-act-{i}', 'activityId': 9000 + i, 'activityName': 'Morning run',
                         'activityType': 'RUNNING', 'deviceName': 'SYNTHETIC Garmin Forerunner', 'manual': False,
                         'startTimeInSeconds': int(start.timestamp()) - 3600, 'startTimeOffsetInSeconds': 3600,
                         'durationInSeconds': int(1480 + r.uniform(-50, 50)), 'distanceInMeters': 5000.0,
                         'averageHeartRateInBeatsPerMinute': 152 + r.randint(-5, 5), 'synthetic': True})
        t = dt.datetime.combine(d, dt.time(6, 45), dt.timezone.utc)
        comps.append({'userId': user_id, 'summaryId': f'syn-bc-{d.isoformat()}', 'measurementTimeInSeconds': int(t.timestamp()) - 3600,
                      'measurementTimeOffsetInSeconds': 3600, 'weightInGrams': int((72.0 + r.uniform(-.5, .5)) * 1000),
                      'bodyFatInPercent': round(12.5 + r.uniform(-.6, .6), 1), 'synthetic': True})
    return {'sleeps': sleeps, 'activities': acts, 'bodyComps': comps}


def withings_meas(today=None):
    r, grps = _rng('withings-w'), []
    for i, d in enumerate(_days(28, today)):
        t = dt.datetime.combine(d, dt.time(6, 30), dt.timezone.utc)
        grps.append({'grpid': 50000 + i, 'date': int(t.timestamp()) - 3600, 'category': 1, 'synthetic': True,
                     'measures': [{'type': 1, 'unit': -3, 'value': int((71.6 + r.uniform(-.5, .5)) * 1000)},
                                  {'type': 6, 'unit': -2, 'value': int((13.0 + r.uniform(-.6, .6)) * 100)}]})
    return {'updatetime': 0, 'timezone': 'Europe/Berlin', 'measuregrps': grps}


def withings_sleep(today=None):
    r, series = _rng('withings-s'), []
    for d in _days(28, today):
        bed = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(22, 15), dt.timezone.utc) + dt.timedelta(minutes=r.randint(-20, 40))
        tib = int((8.0 + r.uniform(-.5, .5)) * 3600)
        tst = int(tib * r.uniform(.86, .93))
        series.append({'id': int(bed.timestamp()), 'timezone': 'Europe/Berlin', 'date': d.isoformat(),
                       'startdate': int(bed.timestamp()), 'enddate': int(bed.timestamp()) + tib, 'synthetic': True,
                       'data': {'total_sleep_time': tst, 'total_timeinbed': tib, 'sleep_latency': r.randint(300, 1500),
                                'wakeupcount': r.randint(0, 3), 'sleep_efficiency': round(tst / tib, 2)}})
    return {'series': series, 'more': False, 'offset': 0}


def concept2_results(today=None):
    r, rows = _rng('c2'), []
    for i, d in enumerate(_days(28, today)):
        if i % 4:
            continue
        rows.append({'id': 7000 + i, 'user_id': 1, 'date': f'{d.isoformat()} 17:20:00', 'timezone': 'Europe/London',
                     'distance': 2000, 'type': 'rower', 'time': int((420 + r.uniform(-6, 6)) * 10), 'workout_type': 'FixedDistanceSplits',
                     'heart_rate': {'average': 172 + r.randint(-4, 4)}, 'synthetic': True})
    return {'data': rows, 'meta': {'pagination': {'total': len(rows), 'total_pages': 1, 'current_page': 1}}}


def intervals_activities(today=None):
    """Intervals.icu activity list: sessions from a Garmin and a COROS watch, plus a Strava stub the API withholds."""
    r, rows = _rng('icu-act'), []
    for i, d in enumerate(_days(28, today)):
        if i % 3:
            continue
        garmin = i % 2 == 0
        secs = int(1500 + r.uniform(-60, 60))
        rows.append({'id': f'i{90000 + i}', 'start_date_local': f'{d.isoformat()}T07:15:00', 'type': 'Run' if garmin else 'Ride',
                     'name': 'Morning run' if garmin else 'Endurance ride', 'moving_time': secs if garmin else secs * 2,
                     'elapsed_time': secs + 60, 'distance': 5000.0 if garmin else 20000.0,
                     'average_heartrate': 150 + r.randint(-5, 5), 'device_name': 'SYNTHETIC Garmin Forerunner' if garmin
                     else 'SYNTHETIC COROS PACE', 'source': 'GARMIN_CONNECT' if garmin else 'COROS', 'synthetic': True,
                     **({} if garmin else {'max_heartrate': 171, 'icu_average_watts': 196 + i % 5, 'icu_weighted_avg_watts': 207 + i % 5,
                                           'icu_training_load': 56 + i % 5})})
    rows.append({'id': 'i-strava', 'start_date_local': f'{_days(2, today)[0].isoformat()}T18:00:00', 'type': 'Run',
                 'source': 'STRAVA', '_note': 'Strava stub: not available via the API', 'synthetic': True})
    return rows


def intervals_lifts(today=None):
    """SYNTHETIC weight training activities added by hand in Intervals.icu, with the lifts typed in the description."""
    ds, texts = _days(28, today), ('Squat 95 kg x 5, Bench 75 kg x 8', 'Squat 3x5 @ 97.5 kg\nBench 75 kg x 8, 8, 7\nFelt good', 'Squat 100 kg x 5, Bench 80x8')
    return [{'id': f'i-lift{k}', 'start_date_local': f'{ds[i].isoformat()}T18:00:00', 'type': 'WeightTraining', 'name': 'Lift',
             'moving_time': 3000, 'elapsed_time': 3000, 'description': t, 'source': 'MANUAL', 'synthetic': True}
            for k, (i, t) in enumerate(zip((2, 9, 16), texts))]


def intervals_streams(activity_id, types, today=None):
    """SYNTHETIC samples of one activity, one per second: heart rate 100 + t / 30 per minute (known values for the tests), 3 m/s."""
    x = next((a for a in intervals_activities(today) + intervals_lifts(today) if a['id'] == activity_id and a.get('moving_time')), None)
    if x is None:
        return []
    n = x['moving_time']
    data = {'time': list(range(n)), 'heartrate': [100 + t // 30 for t in range(n)], 'velocity_smooth': [3.0] * n, 'cadence': [85] * n}
    return [{'type': k, 'data': data[k]} for k in types if k in data and (k in ('time', 'heartrate') or x['type'] != 'WeightTraining')]


def intervals_file(activity_id) -> bytes | None:
    """The watch's own file. The SYNTHETIC activities above have none; the tests put one here."""
    return None


def intervals_wellness(today=None):
    r, rows = _rng('icu-well'), []
    for d in _days(28, today):
        rows.append({'id': d.isoformat(), 'weight': round(70.4 + r.uniform(-.4, .4), 1), 'restingHR': 48 + r.randint(-3, 3),
                     'hrv': round(68 + r.uniform(-8, 8), 1), 'sleepSecs': int((7.3 + r.uniform(-.6, .6)) * 3600), 'synthetic': True})
    return rows


def intervals_nutrition(rows, today=None):
    """SYNTHETIC: the day's macros the way HealthFit / BreakAway write them into Intervals.icu wellness."""
    r = _rng('icu-food')
    for w in rows:
        kcal = round(2750 + r.uniform(-250, 250))
        w.update({'kcalConsumed': kcal, 'carbohydrates': round(kcal * .52 / 4), 'protein': round(140 + r.uniform(-15, 15)),
                  'fatTotal': round(kcal * .28 / 9)})
    return rows


def _civil(d: dt.date, hh: int, mm: int = 0) -> dict:
    return {'date': {'year': d.year, 'month': d.month, 'day': d.day}, 'time': {'hours': hh, 'minutes': mm}}


def _interval(d, hh, mins=20):
    start = dt.datetime.combine(d, dt.time(hh, 0))
    end = start + dt.timedelta(minutes=mins)
    return {'startTime': start.isoformat() + 'Z', 'endTime': end.isoformat() + 'Z', 'startUtcOffset': '0s', 'endUtcOffset': '0s',
            'civilStartTime': _civil(d, hh), 'civilEndTime': _civil(d, end.hour, end.minute)}


GH_MEALS = [   # SYNTHETIC meals: (hour, name, kcal, carb g, fat g, protein g, {nutrient: grams})
    (7, 'Oats with milk and banana', 620, 98, 14, 24, {'IRON': .0046, 'CALCIUM': .38, 'POTASSIUM': .9, 'VITAMIN_C': .009,
                                                       'MAGNESIUM': .15, 'SODIUM': .2, 'DIETARY_FIBER': 9, 'VITAMIN_B12': 1.2e-6}),
    (12, 'Chicken rice bowl', 850, 110, 20, 55, {'IRON': .0035, 'CALCIUM': .08, 'POTASSIUM': .95, 'SODIUM': .9, 'ZINC': .004,
                                                  'MAGNESIUM': .11, 'DIETARY_FIBER': 6, 'VITAMIN_B6': .0011}),
    (16, 'Yoghurt and granola', 420, 58, 11, 22, {'CALCIUM': .3, 'POTASSIUM': .45, 'SODIUM': .12, 'SUGAR': 28, 'VITAMIN_B12': .9e-6}),
    (19, 'Salmon, potatoes and vegetables', 900, 85, 34, 52, {'IRON': .004, 'CALCIUM': .12, 'POTASSIUM': 1.6, 'SODIUM': .7,
                                                              'VITAMIN_D': 1.1e-5, 'VITAMIN_C': .06, 'MAGNESIUM': .14,
                                                              'DIETARY_FIBER': 8, 'SELENIUM': 5.5e-5, 'CAFFEINE': 0}),
]


GH_DAY = {   # SYNTHETIC whole-day micronutrient profile (grams), shared out over the meals by energy
    'IRON': .016, 'CALCIUM': 1.05, 'POTASSIUM': 4.2, 'SODIUM': 2.6, 'MAGNESIUM': .44, 'PHOSPHORUS': 1.7, 'ZINC': .014,
    'COPPER': .0016, 'SELENIUM': 1.1e-4, 'VITAMIN_A': 8.5e-4, 'VITAMIN_C': .11, 'VITAMIN_D': 6e-6, 'VITAMIN_E': .011,
    'VITAMIN_K': 1.3e-4, 'THIAMIN': .0019, 'RIBOFLAVIN': .0024, 'NIACIN': .03, 'VITAMIN_B6': .0026, 'FOLATE': 4.6e-4,
    'VITAMIN_B12': 5.5e-6, 'DIETARY_FIBER': 34, 'SUGAR': 95, 'SATURATED_FAT': 24, 'CAFFEINE': .19}


def googlehealth_points(dtype: str, today=None) -> list[dict]:
    """SYNTHETIC Google Health data points (food logged in MyFitnessPal via Health Connect, water in Fitbit, weigh-ins)."""
    r, out = _rng(f'gh-{dtype}'), []
    days = _days(21, today) + [today or dt.date.today()]        # today too: it is not finished, so it must not be sent
    for d in days:
        if dtype == 'nutrition-log':
            for hh, name, kcal, carb, fat, prot, extra in GH_MEALS:
                f = 1 + r.uniform(-.12, .12)
                nutr = [{'nutrient': 'PROTEIN', 'quantity': {'grams': round(prot * f, 1)}}] + \
                       [{'nutrient': k, 'quantity': {'grams': extra.get(k, v * kcal / 2790) * f}} for k, v in GH_DAY.items()]
                out.append({'name': f'users/me/dataTypes/nutrition-log/dataPoints/syn-{d}-{hh}',
                            'dataSource': {'recordingMethod': 'MANUAL', 'platform': 'HEALTH_CONNECT',
                                           'application': {'packageName': 'com.myfitnesspal.android'}},
                            'nutritionLog': {'interval': _interval(d, hh), 'foodDisplayName': f'SYNTHETIC {name}', 'mealType': 'LUNCH',
                                             'energy': {'kcal': round(kcal * f)}, 'totalCarbohydrate': {'grams': round(carb * f, 1)},
                                             'totalFat': {'grams': round(fat * f, 1)}, 'nutrients': nutr},
                            'synthetic': True})
        elif dtype == 'hydration-log':
            for hh in (8, 11, 14, 17, 20):
                out.append({'dataSource': {'platform': 'FITBIT', 'application': {'packageName': 'com.fitbit.FitbitMobile'}},
                            'hydrationLog': {'interval': _interval(d, hh, 1), 'amountConsumed': {'milliliters': 500 + r.choice([0, 0, 250, -250])}},
                            'synthetic': True})
        elif dtype == 'weight' and d.weekday() in (0, 3):
            out.append({'dataSource': {'platform': 'FITBIT', 'recordingMethod': 'MANUAL'},
                        'weight': {'weightGrams': round((70.5 + r.uniform(-.5, .5)) * 1000), 'sampleTime': {
                            'physicalTime': f'{d.isoformat()}T07:00:00Z', 'utcOffset': '0s', 'civilTime': _civil(d, 7)}},
                        'synthetic': True})
    return list(reversed(out))        # the API lists newest first


def wahoo_workouts(today=None):
    """Wahoo workout list (newest first), each with a FIT file the Atlas reads for sport, time, distance and HR."""
    r, rows = _rng('wahoo'), []
    for i, d in enumerate(_days(28, today)):
        if i % 4:
            continue
        rows.append({'id': 5000 + i, 'starts': f'{d.isoformat()}T16:00:00.000Z', 'minutes': 40, 'name': 'SYNTHETIC KICKR ride',
                     'workout_type_id': 0, 'synthetic': True,
                     'workout_summary': {'id': 6000 + i, 'distance_accum': 20000.0 + r.randint(-300, 300),
                                         'duration_active_accum': 2400.0, 'heart_rate_avg': 142.0,
                                         'file': {'url': f'https://cdn.wahooligan.com/syn/{5000 + i}.fit'}}})
    rows.reverse()
    return {'workouts': rows, 'total': len(rows), 'page': 1, 'per_page': 30}


def wahoo_fit(workout_id: int, today=None) -> bytes | None:
    from .synthetic_exports import fit_activity
    for w in wahoo_workouts(today)['workouts']:
        if w['id'] == workout_id:
            start = dt.datetime.fromisoformat(w['starts'].replace('Z', '+00:00'))
            s = w['workout_summary']
            return fit_activity('cycling', start, s['duration_active_accum'], s['distance_accum'], int(s['heart_rate_avg']))
    return None


def _mp4(day: dt.date) -> bytes:
    """A tiny SYNTHETIC MP4 header (ftyp + mvhd with the recording date): enough for the sorter, not a playable clip."""
    import struct
    secs = int((dt.datetime(day.year, day.month, day.day, 9) - dt.datetime(1904, 1, 1)).total_seconds())
    return (b'\x00\x00\x00\x18ftypisom' + b'\x00' * 12 + b'\x00\x00\x00\x6cmvhd' + b'\x00\x00\x00\x00'
            + struct.pack('>II', secs, secs) + b'\x00' * 92)


def timed_mp4(when_utc: dt.datetime | None, seconds: float = 10, apple_offset: str | None = None, salt: str = '') -> bytes:
    """A SYNTHETIC MP4 header that says when it was filmed and how long it is: enough for the pairing, not a playable clip.
    apple_offset ("-0500") adds the iPhone's own start time with its zone."""
    import struct
    at = int((when_utc.replace(tzinfo=None) - dt.datetime(1904, 1, 1)).total_seconds()) if when_utc else 0
    box = lambda kind, body: struct.pack('>I4s', 8 + len(body), kind) + body  # noqa: E731
    moov = box(b'mvhd', struct.pack('>IIIII', 0, at, at, 1000, round(seconds * 1000)) + b'\x00' * 80)
    if apple_offset:
        hours = int(apple_offset[:3]) * 60 + int(apple_offset[0] + apple_offset[3:])
        local = when_utc + dt.timedelta(minutes=hours)
        moov += box(b'meta', b'com.apple.quicktime.creationdate' + b'\x00' * 8 + local.strftime('%Y-%m-%dT%H:%M:%S').encode() + apple_offset.encode())
    return box(b'ftyp', b'isom' + b'\x00' * 8) + box(b'mdat', b'SYNTHETIC ' + salt.encode()) + box(b'moov', moov)


def dropbox_files(today=None):
    """The athlete's Atlas folder in Dropbox: two SYNTHETIC sprint clips and a Muse recording saved by Mind Monitor."""
    days = _days(6, today)
    return [{'.tag': 'file', 'id': f'id:SYNTHETIC-clip-{i}', 'name': f'SYNTHETIC sprint {d.isoformat()}.mp4',
             'path_lower': f'/synthetic sprint {d.isoformat()}.mp4', 'content_hash': f'h{i}', 'size': 160,
             'client_modified': f'{d.isoformat()}T09:00:00Z', '_day': d.isoformat()} for i, d in enumerate(days[::3])] + [
        {'.tag': 'file', 'id': 'id:SYNTHETIC-muse', 'name': f'mindMonitor_{days[-1].isoformat()}--07-30-00.csv',
         'content_hash': 'hm', 'client_modified': f'{days[-1].isoformat()}T07:35:00Z', '_day': days[-1].isoformat(), '_muse': True}]


def mind_monitor_csv(start: dt.datetime, seconds: int = 120, fs: int = 256, alpha_uv: float = 12.0, seed: str = 'mm',
                     moving: bool = False, markers: tuple = ()) -> bytes:
    """A SYNTHETIC Mind Monitor recording (Recording Interval = Constant): raw TP9/AF7/AF8/TP10 around the Muse's
    ~800 uV offset with a 10 Hz alpha rhythm, accelerometer (g; head still, or bobbing at 2.7 Hz like running when
    moving=True), band columns empty as on raw rows, and marker rows (second, button number)."""
    import math
    r = _rng(seed)
    cols = (['TimeStamp'] + [f'{b}_{c}' for b in ('Delta', 'Theta', 'Alpha', 'Beta', 'Gamma') for c in ('TP9', 'AF7', 'AF8', 'TP10')]
            + ['RAW_TP9', 'RAW_AF7', 'RAW_AF8', 'RAW_TP10', 'AUX_RIGHT', 'Accelerometer_X', 'Accelerometer_Y', 'Accelerometer_Z',
               'HeadBandOn', 'HSI_TP9', 'HSI_AF7', 'HSI_AF8', 'HSI_TP10', 'Battery', 'Elements'])
    lines = [','.join(cols)]
    mk = {int(t * fs): n for t, n in markers}
    for i in range(seconds * fs):
        t = start + dt.timedelta(seconds=i / fs)
        a = alpha_uv * math.sin(2 * math.pi * 10 * i / fs)
        raw = [800 + a * k + r.gauss(0, 6) for k in (1.0, .5, .5, 1.0)]
        bob = 0.3 * math.sin(2 * math.pi * 2.7 * i / fs) if moving else r.gauss(0, 0.005)
        acc = [0.02, 0.05, 0.99 + bob]
        stamp = t.strftime('%Y-%m-%d %H:%M:%S.%f')[:23]
        lines.append(','.join([stamp] + [''] * 20 + [f'{v:.3f}' for v in raw] + [''] + [f'{v:.4f}' for v in acc]
                              + ['1', '1', '1', '1', '1', '90', '']))
        if i in mk:
            lines.append(','.join([stamp] + [''] * 34 + [f'/Marker/{mk[i]}']))
    return ('\n'.join(lines) + '\n').encode()


# ---------------------------------------------------------------- transports
def _json(obj, status=200):
    return httpx.Response(status, content=json.dumps(obj).encode(), headers={'Content-Type': 'application/json'})


def coros_runs(today=None) -> dict[str, tuple[dt.date, dict]]:
    r = _rng('coros')
    return {f'syn{d:%Y%m%d}': (d, {'timer_s': int(1500 + r.uniform(-60, 60)), 'distance_m': 5000.0, 'avg_hr': 150 + r.randint(-6, 6)})
            for i, d in enumerate(_days(28, today)) if i % 4 == 0}


def coros_answer(body: dict, today=None) -> httpx.Response:
    """COROS MCP in the form its documentation shows (docs/en/tools.md, 2026-12-30). SYNTHETIC; no real answer has been seen yet."""
    from .synthetic_exports import fit_activity
    args = (body.get('params') or {}).get('arguments') or {}
    tool = (body.get('params') or {}).get('name')
    day = lambda k: dt.datetime.strptime(args[k], '%Y%m%d').date()  # noqa: E731
    if body['method'] == 'initialize':
        res = {'protocolVersion': '2025-06-18', 'capabilities': {}, 'serverInfo': {'name': 'SYNTHETIC COROS'}}
    elif tool == 'querySportRecords':
        rows = [(k, d, x) for k, (d, x) in coros_runs(today).items() if day('startDate') <= d <= day('endDate')]
        res = {'content': [{'type': 'text', 'text': f'SYNTHETIC Sport Records — {args["startDate"]} to {args["endDate"]} ({len(rows)} records)\n\n' + '\n'.join(
            f'{n}. Outdoor Run (100) — {d}\n   LabelId: {k} | SportType: 100\n   Distance: 5.00 km\n' for n, (k, d, _) in enumerate(rows, 1))}]}
    elif tool == 'downloadActivityFitFiles' and args.get('labelId') in coros_runs(today):
        d, x = coros_runs(today)[args['labelId']]
        data = fit_activity('running', dt.datetime.combine(d, dt.time(6, 30), dt.timezone.utc), x['timer_s'], x['distance_m'], x['avg_hr'])
        res = {'content': [{'type': 'resource', 'resource': {'uri': f'coros://{args["labelId"]}.fit', 'mimeType': 'application/octet-stream',
                                                             'blob': base64.b64encode(data).decode()}}]}
    elif tool == 'querySleepOverview':
        ds = [d for d in _days(28, today) if 'startDate' not in args or day('startDate') <= d <= day('endDate')]
        res = {'content': [{'type': 'text', 'text': 'SYNTHETIC Sleep Overview\n\n' + '\n'.join(
            f'{d}\nSleep Score: 91\nDaily Sleep: 7h 57min (incl. naps)\nMain Sleep (asleep): 7h {30 + d.day % 25}min\nAwake Time: 5 min\n'
            f'Main Sleep Window: {d} 00:{d.day:02d} - {d} 08:30\nNaps Total: 0 min\n' for d in ds)}]}
    else:
        res = {'isError': True, 'content': [{'type': 'text', 'text': 'SYNTHETIC: no such activity'}]}
    return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                          text=f'event: message\ndata: {json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": res})}\n\n')


def _form(request: httpx.Request) -> dict:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def transport(provider_id: str, today=None, calls: list | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append((request.method, str(request.url)))
        url, path = str(request.url), request.url.path
        form = _form(request) if request.method == 'POST' and request.headers.get('content-type', '').startswith('application/x-www-form') else {}
        token_ok = form.get('code') == DEMO_CODE or form.get('grant_type') == 'refresh_token'
        if provider_id == 'polarnotes':
            if url.startswith('https://auth.polar.com/oauth/token'):
                return _json({'access_token': 'syn-v4', 'token_type': 'bearer', 'refresh_token': 'syn-v4-again', 'expires_in': 43199,
                              'scope': 'training_sessions:read'}) if token_ok else _json({'error': 'invalid_grant'}, 400)
            if path == '/v4/data/training-sessions/list':
                return _json({'trainingSessions': polar_notes(today)})
        if provider_id == 'polar':
            if url.startswith('https://polarremote.com/v2/oauth2/token'):
                return _json({'access_token': 'syn-polar-token', 'token_type': 'bearer', 'x_user_id': 4242}) if token_ok else _json({'error': 'invalid_grant'}, 400)
            if path == '/v3/users' and request.method == 'POST':
                return _json({'polar-user-id': 4242}, 200)
            if path.startswith('/v3/users/') and request.method == 'DELETE':
                return httpx.Response(204)
            if path == '/v3/users/sleep':
                return _json(polar_nights(today))
            if path == '/v3/exercises':
                return _json(polar_exercises(today))
            if path == '/v3/webhooks' and request.method == 'GET':
                return httpx.Response(204)
            if path == '/v3/webhooks' and request.method == 'POST':
                body = json.loads(request.content or b'{}')
                return _json({'data': {'id': 'syn-webhook', 'events': body.get('events'), 'url': body.get('url'),
                                       'signature_secret_key': 'synthetic-polar-signing-key'}}, 201)
            if path.startswith('/v3/webhooks/') and request.method == 'DELETE':
                return httpx.Response(204)
        if provider_id == 'garmin':
            if path.endswith('/oauth/token'):
                return _json({'access_token': 'syn-garmin-token', 'refresh_token': 'syn-garmin-refresh', 'expires_in': 86400,
                              'refresh_token_expires_in': 7775998, 'scope': 'HEALTH_EXPORT ACTIVITY_EXPORT'}) if token_ok else _json({'error': 'invalid_grant'}, 400)
            if path == '/wellness-api/rest/user/id':
                return _json({'userId': 'SYNTHETIC-GARMIN-USER'})
            if path == '/wellness-api/rest/user/permissions':
                return _json(['ACTIVITY_EXPORT', 'HEALTH_EXPORT'])
            if path == '/wellness-api/rest/user/registration':
                return httpx.Response(204)
        if provider_id == 'withings':
            if path == '/v2/oauth2':
                if form.get('action') == 'requesttoken' and token_ok:
                    return _json({'status': 0, 'body': {'userid': 31337, 'access_token': 'syn-withings-token',
                                                        'refresh_token': 'syn-withings-refresh', 'expires_in': 10800,
                                                        'scope': 'user.info,user.metrics,user.activity', 'token_type': 'Bearer'}})
                return _json({'status': 503, 'error': 'invalid code'})
            if path == '/measure':
                return _json({'status': 0, 'body': withings_meas(today)})
            if path == '/v2/sleep':
                return _json({'status': 0, 'body': withings_sleep(today)})
            if path == '/notify':
                return _json({'status': 0, 'body': {}})
        if provider_id == 'concept2':
            if path == '/oauth/access_token':
                return _json({'access_token': 'syn-c2-token', 'token_type': 'Bearer', 'expires_in': 604800,
                              'refresh_token': 'syn-c2-refresh'}) if token_ok else _json({'error': 'invalid_grant'}, 400)
            if path == '/api/users/me':
                return _json({'data': {'id': 1, 'username': 'synthetic'}})
            if path == '/api/users/me/results':
                return _json(concept2_results(today))
        if provider_id == 'dropbox':
            if path == '/oauth2/token':
                return _json({'access_token': 'syn-dbx-token', 'refresh_token': 'syn-dbx-refresh', 'expires_in': 14400,
                              'token_type': 'bearer', 'account_id': 'dbid:SYNTHETIC', 'scope': 'files.metadata.read files.content.read'}) \
                    if token_ok else _json({'error': 'invalid_grant'}, 400)
            if path == '/2/files/list_folder':
                return _json({'entries': [{k: v for k, v in f.items() if k != '_bytes'} for f in dropbox_files(today)], 'cursor': 'c1', 'has_more': False})
            if path == '/2/files/download':
                want = json.loads(request.headers.get('dropbox-api-arg') or '{}').get('path')
                f = next((x for x in dropbox_files(today) if x['id'] == want), None)
                if f and f.get('_muse'):
                    return httpx.Response(200, content=mind_monitor_csv(dt.datetime.fromisoformat(f['_day'] + 'T07:30:00'), seconds=90))
                if f and f.get('_bytes'):
                    return httpx.Response(200, content=f['_bytes'])
                return httpx.Response(200, content=_mp4(dt.date.fromisoformat(f['_day']))) if f else _json({'error': 'not_found'}, 409)
            if path == '/2/auth/token/revoke':
                return _json(None)
        if provider_id == 'coros':
            if path == '/.well-known/oauth-authorization-server':
                b = 'https://mcpus.coros.com'
                return _json({'issuer': b, 'authorization_endpoint': f'{b}/oauth2/authorize', 'token_endpoint': f'{b}/oauth2/token',
                              'registration_endpoint': f'{b}/connect/register', 'revocation_endpoint': f'{b}/oauth2/revoke'})
            if path == '/connect/register':
                return _json({'client_id': 'syn-coros-client'}, 201)
            if path == '/oauth2/token':
                return _json({'access_token': 'syn-coros-token', 'refresh_token': 'syn-coros-refresh', 'expires_in': 2592000, 'token_type': 'Bearer',
                              'id_token': f'x.{base64.urlsafe_b64encode(json.dumps({"sub": "SYNTHETIC-COROS-USER"}).encode()).decode().rstrip("=")}.x'}) \
                    if token_ok else _json({'error': 'invalid_grant'}, 400)
            if path == '/oauth2/revoke':
                return httpx.Response(200)
            if path == '/mcp':
                return coros_answer(json.loads(request.content), today)
        if provider_id == 'wahoo':
            if path == '/oauth/token':
                return _json({'access_token': 'syn-wahoo-token', 'refresh_token': 'syn-wahoo-refresh', 'expires_in': 7199,
                              'token_type': 'Bearer'}) if token_ok else _json({'error': 'invalid_grant'}, 400)
            if path == '/v1/user':
                return _json({'id': 60606, 'first': 'SYNTHETIC'})
            if path == '/v1/workouts':
                return _json(wahoo_workouts(today))
            if path.startswith('/syn/') and path.endswith('.fit'):
                data = wahoo_fit(int(path[5:-4]), today)
                return httpx.Response(200, content=data) if data else httpx.Response(404)
            if path == '/v1/permissions' and request.method == 'DELETE':
                return httpx.Response(204)
        if provider_id == 'intervals':
            if path == '/api/oauth/token':
                return _json({'token_type': 'Bearer', 'access_token': 'syn-icu-token', 'scope': 'ACTIVITY:READ,WELLNESS:READ',
                              'athlete': {'id': 'i777', 'name': 'SYNTHETIC athlete'}}) if token_ok else _json({'error': 'invalid_grant'}, 400)
            if path == '/api/v1/athlete/0/activities':
                return _json(intervals_activities(today) + intervals_lifts(today))
            if path.startswith('/api/v1/activity/') and path.endswith('/streams.json'):
                got = intervals_streams(path.split('/')[4], (request.url.params.get('types') or '').split(','), today)
                return _json(got) if got else _json({'error': 'not found'}, 404)
            if path.startswith('/api/v1/activity/') and path.endswith('/file'):
                data = intervals_file(path.split('/')[4])
                return httpx.Response(200, content=data) if data else _json({'error': 'not found'}, 404)
            if path == '/api/v1/athlete/0/wellness':
                return _json(intervals_nutrition(intervals_wellness(today), today))
            if path == '/api/v1/disconnect-app' and request.method == 'DELETE':
                return httpx.Response(200)
        if provider_id == 'strava':
            if path == '/oauth/token':
                return _json({'token_type': 'Bearer', 'access_token': 'syn-strava-token', 'refresh_token': 'syn-strava-refresh',
                              'expires_at': int(dt.datetime.now().timestamp()) + 21600, 'athlete': {'id': 909}}) if token_ok else _json({'message': 'Bad Request'}, 400)
            if path == '/oauth/revoke':
                return httpx.Response(200)
            if path == '/api/v3/athlete':
                return _json({'id': 909})
            if path == '/api/v3/athlete/activities':
                return _json([{'id': 7001, 'name': 'Morning ride', 'sport_type': 'Ride', 'start_date_local': f'{_days(2, today)[0].isoformat()}T07:00:00Z',
                               'distance': 30250.0, 'moving_time': 3725, 'average_heartrate': 141.0, 'synthetic': True}])
        if provider_id == 'googlehealth':
            if url.startswith('https://oauth2.googleapis.com/token'):
                return _json({'access_token': 'syn-gh-token', 'refresh_token': 'syn-gh-refresh', 'expires_in': 3599, 'token_type': 'Bearer',
                              'scope': 'https://www.googleapis.com/auth/googlehealth.nutrition.readonly '
                                       'https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly'}) \
                    if token_ok else _json({'error': 'invalid_grant'}, 400)
            if url.startswith('https://oauth2.googleapis.com/revoke'):
                return _json({})
            if path == '/v4/users/me/identity':
                return _json({'name': 'users/me/identity', 'healthUserId': 'SYNTHETIC-GH-USER'})
            if path.startswith('/v4/users/me/dataTypes/') and path.endswith('/dataPoints'):
                return _json({'dataPoints': googlehealth_points(path.split('/')[5], today)})
        if provider_id == 'fhir':
            got = fhir_answer(request, path, form, token_ok, today)
            if got is not None:
                return got
        return _json({'error': f'SYNTHETIC demo: no answer for {request.method} {path}'}, 404)
    return httpx.MockTransport(handle)


# ------------------------------------------------------------------ SYNTHETIC health record (SMART on FHIR)
FHIR_ISS = 'https://fhir.synthetic-demo.invalid/r4'
FHIR_PATIENT = 'syn-patient-1'


def _obs(oid, loinc, display, value, unit, when, low=None, high=None, comparator=None, status='final'):
    q = {'value': value, 'unit': unit, 'system': 'http://unitsofmeasure.org', 'code': unit}
    if comparator:
        q['comparator'] = comparator
    o = {'resourceType': 'Observation', 'id': oid, 'status': status,
         'category': [{'coding': [{'system': 'http://terminology.hl7.org/CodeSystem/observation-category', 'code': 'laboratory'}]}],
         'code': {'coding': [{'system': 'http://loinc.org', 'code': loinc, 'display': display}], 'text': display},
         'subject': {'reference': f'Patient/{FHIR_PATIENT}'}, 'effectiveDateTime': when, 'valueQuantity': q}
    if low is not None or high is not None:
        o['referenceRange'] = [{k: {'value': v, 'unit': unit} for k, v in (('low', low), ('high', high)) if v is not None}]
    return o


def fhir_observations(today=None) -> list[dict]:
    """Four SYNTHETIC blood draws over the last year (oldest first), plus records the Atlas must ignore."""
    today = today or dt.date.today()
    r = _rng(77)
    out = []
    for k, back in enumerate((300, 200, 100, 10)):
        d = (today - dt.timedelta(days=back)).isoformat()
        t = f'{d}T08:{10 + k:02d}:00-05:00'
        out += [_obs(f'fer{k}', '2276-4', 'Ferritin', round(80 + r.uniform(-12, 12)), 'ng/mL', t, 30, 400),
                _obs(f'hb{k}', '718-7', 'Hemoglobin', round(15 + r.uniform(-.4, .4), 1), 'g/dL', t, 13.2, 16.6),
                _obs(f'ck{k}', '2157-6', 'Creatine kinase', round(220 + r.uniform(-50, 50)), 'U/L', t, 39, 308),
                _obs(f'vd{k}', '62292-8', '25-Hydroxyvitamin D2+D3', round(32 + r.uniform(-4, 4), 1), 'ng/mL', t, 30, 100),
                _obs(f'crp{k}', '1988-5', 'C reactive protein', 1.0 if k == 1 else round(1.5 + r.uniform(0, 1), 1), 'mg/L', t,
                     None, 5, comparator='<' if k == 1 else None),
                _obs(f'cor{k}', '2143-6', 'Cortisol', round(15 + r.uniform(-3, 3), 1), 'ug/dL',
                     t if k != 2 else f'{d}T15:30:00-05:00', 7, 25),
                _obs(f'tes{k}', '2986-8', 'Testosterone', round(600 + r.uniform(-80, 80)), 'ng/dL', t, 240, 950),
                _obs(f'bun{k}', '3094-0', 'Urea nitrogen', round(16 + r.uniform(-3, 3)), 'mg/dL', t, 8, 24),
                _obs(f'glu{k}', '2345-7', 'Glucose', 90, 'mg/dL', t)]
    out.append(_obs('prelim', '2276-4', 'Ferritin', 999, 'ng/mL', f'{today.isoformat()}T07:00:00-05:00', status='preliminary'))
    return out


def fhir_answer(request, path, form, token_ok, today=None):
    base = '/r4'
    if path == f'{base}/.well-known/smart-configuration':
        return _json({'authorization_endpoint': 'https://fhir.synthetic-demo.invalid/auth/authorize',
                      'token_endpoint': 'https://fhir.synthetic-demo.invalid/auth/token',
                      'code_challenge_methods_supported': ['S256'], 'capabilities': ['launch-standalone', 'client-public']})
    if path == '/auth/token':
        if not token_ok:
            return _json({'error': 'invalid_grant'}, 400)
        if form.get('grant_type') == 'authorization_code' and not form.get('code_verifier'):
            return _json({'error': 'invalid_request', 'error_description': 'PKCE code_verifier missing'}, 400)
        return _json({'access_token': 'syn-fhir-token', 'token_type': 'Bearer', 'expires_in': 3600, 'refresh_token': 'syn-fhir-refresh',
                      'scope': 'patient/Observation.read', 'patient': FHIR_PATIENT})
    if request.headers.get('authorization') != 'Bearer syn-fhir-token':
        return _json({'resourceType': 'OperationOutcome'}, 401) if path.startswith(base) else None
    if path == f'{base}/Patient/{FHIR_PATIENT}':
        return _json({'resourceType': 'Patient', 'id': FHIR_PATIENT, 'gender': 'male', 'name': [{'text': 'SYNTHETIC Patient'}]})
    if path == f'{base}/Observation':
        q = parse_qs(request.url.query.decode() if isinstance(request.url.query, bytes) else request.url.query)
        if q.get('patient') != [FHIR_PATIENT] or q.get('category') != ['laboratory']:
            return _json({'resourceType': 'Bundle', 'type': 'searchset', 'entry': []})
        rows = fhir_observations(today)
        since = (q.get('date') or [''])[0][2:]
        rows = [o for o in rows if o['effectiveDateTime'][:10] >= since]
        page = int((q.get('_page') or ['0'])[0])
        chunk = rows[page * 20:(page + 1) * 20]
        b = {'resourceType': 'Bundle', 'type': 'searchset', 'entry': [{'resource': o} for o in chunk], 'link': []}
        if (page + 1) * 20 < len(rows):
            nq = {k: v[0] for k, v in q.items()}
            nq['_page'] = page + 1
            from urllib.parse import urlencode
            b['link'].append({'relation': 'next', 'url': f'{FHIR_ISS}/Observation?{urlencode(nq)}'})
        return _json(b)
    return None
