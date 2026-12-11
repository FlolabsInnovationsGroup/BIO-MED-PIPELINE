"""SYNTHETIC demo accounts for the connectors (ATLAS_CONNECTORS_DEMO=1, and the tests).

Every provider gets an httpx MockTransport that answers its real endpoints with made-up data in the provider's own
format, so the whole path (sign-in window, token exchange, encrypted storage, listing, mapping, import, comparison) runs
without a real account. Every record carries "synthetic": true and the window and reports say SYNTHETIC.
The sign-in page is skipped: in demo mode the authorize URL points straight back at the Atlas callback.
"""
from __future__ import annotations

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
                         'activityType': 'RUNNING', 'deviceName': 'SYNTHETIC Forerunner', 'manual': False,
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


# ---------------------------------------------------------------- transports
def _json(obj, status=200):
    return httpx.Response(status, content=json.dumps(obj).encode(), headers={'Content-Type': 'application/json'})


def _form(request: httpx.Request) -> dict:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def transport(provider_id: str, today=None, calls: list | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append((request.method, str(request.url)))
        url, path = str(request.url), request.url.path
        form = _form(request) if request.method == 'POST' and request.headers.get('content-type', '').startswith('application/x-www-form') else {}
        token_ok = form.get('code') == DEMO_CODE or form.get('grant_type') == 'refresh_token'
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
        return _json({'error': f'SYNTHETIC demo: no answer for {request.method} {path}'}, 404)
    return httpx.MockTransport(handle)
