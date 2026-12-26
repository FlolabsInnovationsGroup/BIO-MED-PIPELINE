"""The pilot, run end to end: one watch file and one video of the same run through the real routes, judged by the limits that
were written down before any result (movement_calc.CRITERIA).

    python -m backend.atlas.movement_pilot [folder] [--model full]

This run is SYNTHETIC: a generated FIT file and a drawn runner, whose true cadence and true start of the video are known.
It shows that the parts work together. It says nothing about how exact the numbers are for a person; that needs the pilot
with a consenting person, for which the same steps and limits are used.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import tempfile
import time
from pathlib import Path

from . import gait, synthetic_gait, synthetic_run_video
from .connectors import movement, recordings, synthetic_exports
from .connectors import movement_calc as calc

START = dt.datetime(2026, 12, 1, 7, 0, tzinfo=dt.timezone.utc)
VIDEO_AT_S = 97.6                      # true start of the video on the session clock; the software is not told
SECONDS = 20
EVENTS_S = (2.0, 18.0)                 # the button is pressed at these moments of the video; the watch writes whole seconds
LAT, LON = 38.7223, -9.1393


def watch_file(cadence: float, seconds: int = 480) -> tuple[bytes, list[dict]]:
    """3 m/s out and back on a loop with a climb and a descent, 1 sample per second, 2 laps ended by the button."""
    rows = []
    for t in range(seconds):
        d = 3.0 * t
        a = 2 * math.pi * d / (3.0 * seconds)
        r = 3.0 * seconds / (2 * math.pi)
        alt = 40 + 12 * (1 - math.cos(a))
        rows.append({'t': t, 'hr': round(138 + 14 * (1 - math.exp(-t / 60)) + 6 * math.sin(a)), 'power': round(240 + 60 * math.sin(a)), 'cadence': cadence / 2,
                     'distance': d, 'alt': alt, 'lat': LAT + math.degrees(r * math.sin(a) / 6371008.8),
                     'lon': LON + math.degrees(r * (1 - math.cos(a)) / (6371008.8 * math.cos(math.radians(LAT))))})
    ends = [math.floor(VIDEO_AT_S + e + 0.5) for e in EVENTS_S]
    laps = [(a, b, 3.0 * (b - a)) for a, b in zip([0, *ends], [*ends, seconds - 1])]
    return synthetic_exports.fit_recording(START, rows, utc_offset_s=0, laps=laps), rows


def fill(client, folder: Path) -> tuple[str, str, str, list[dict], dict]:
    """Make the athlete, the permissions, the watch file and the video. -> (athlete, session, video, samples, what was drawn)"""
    api = '/api/v3/connectors'
    ok = lambda r, n=(200, 201): r.json() if r.status_code in n else (_ for _ in ()).throw(RuntimeError(f'{r.request.url.path}: {r.status_code} {r.text[:300]}'))  # noqa: E731
    team = ok(client.post('/api/v2/teams', json={'name': 'SYNTHETIC team'}))
    aid = ok(client.post(f'/api/v2/teams/{team["id"]}/athletes', json={'name': 'SYNTHETIC Runner'}))['id']
    drop = '/drop/' + ok(client.post(f'{api}/droplinks/{aid}', json={}))['link'].rsplit('/drop/', 1)[1]
    for what, form in (('share', {'domain': 'performance'}), ('share', {'domain': 'biomedical'}), ('route_share', {}), ('video_collect', {}), ('video_share', {})):
        if client.post(f'{drop}/wearables/{what}/set', data={**form, 'allow': '1'}, follow_redirects=False).status_code != 303:
            raise RuntimeError(f'The athlete page refused {what}.')
    film = folder / 'SYNTHETIC_run.webm'
    drawn = synthetic_run_video.write(film, seconds=SECONDS, flash_s=EVENTS_S[0])
    fit, rows = watch_file(drawn['cadence'])
    (folder / 'SYNTHETIC_run.fit').write_bytes(fit)
    ok(client.post(f'{api}/athletes/{aid}/exports', files={'upload': ('SYNTHETIC_run.fit', fit)}, data={'tz': 'UTC'}))
    for _ in range(60):                                          # the file is read in the background
        if found := ok(client.get(f'{api}/athletes/{aid}/sessions'))['sessions']:
            break
        time.sleep(0.5)
    sid = found[0]['id']
    vid = ok(client.post(f'{api}/athletes/{aid}/sessions/{sid}/videos', files={'upload': (film.name, film.read_bytes())}, data={'view': 'side', 'note': 'drawn, hip height'}))['id']
    return aid, sid, vid, rows, drawn


def run(client, folder: Path, model: str = 'full') -> dict:
    api, C = '/api/v3/connectors', calc.CRITERIA
    aid, sid, vid, rows, drawn = fill(client, folder)
    base, checks = f'{api}/athletes/{aid}', []
    say = lambda name, limit, got, ok: checks.append({'check': name, 'limit': limit, 'result': got, 'passed': bool(ok)})  # noqa: E731

    # 1. every sample read with the same time and value
    f = recordings.read((folder / 'SYNTHETIC_run.fit').read_bytes(), 'SYNTHETIC_run.fit', True).recordings[0]
    s = {x.metric: dict(zip(x.t_ms, x.values)) for x in f.series}
    wrong = sum(s[m].get(r['t'] * 1000) is None or abs(s[m][r['t'] * 1000] - r[k]) > tol for r in rows for m, k, tol in
                (('heart_rate', 'hr', 0), ('power', 'power', 0), ('activity.distance', 'distance', 0.005), ('altitude', 'alt', 0.101), ('position.latitude', 'lat', 1e-6),
                 ('position.longitude', 'lon', 1e-6)))
    say('Watch file: samples read with a different time or value', '0', f'{wrong} of {6 * len(rows)}', wrong == 0)

    # 2. pose
    client.post(f'{base}/videos/{vid}/pose', json={'model': model, 'start_s': 0, 'max_seconds': SECONDS}).raise_for_status()
    while (v := client.get(f'{base}/videos/{vid}').json())['pose_status'] in ('waiting', 'running'):
        time.sleep(0.5)
    if v['pose_status'] != 'done':
        raise RuntimeError(v['pose'])
    p = v['pose']
    say('Pose: pictures with a body found', f'at least {C["pose_found_pct"]:g} %', f'{p["frames_with_pose_pct"]} %', p['frames_with_pose_pct'] >= C['pose_found_pct'])

    # 3. sync from the first event only, then see where it puts the second one
    y = client.post(f'{base}/videos/{vid}/sync', json={'events': [{'video_s': EVENTS_S[0], 'lap': 1}]}).json()
    say('Sync: stated uncertainty over the clip', f'at most {C["sync_uncertainty_ms"] / 1000:g} s', f'{y["u_ms"] / 1000:.2f} s', y['u_ms'] <= C['sync_uncertainty_ms'])
    t = client.get(f'{base}/sessions/{sid}/timeline').json()
    lap2 = [m for m in t['marks'] if m['kind'] == 'lap'][1]['end_ms']
    off = calc.to_session(y, EVENTS_S[1] * 1000) - lap2
    say('Sync: second event against the prediction', f'within {C["sync_uncertainty_ms"] / 1000:g} s', f'{off / 1000:+.2f} s', abs(off) <= C['sync_uncertainty_ms'])
    true = y['a_ms'] - VIDEO_AT_S * 1000
    say('Sync: error against the true start (known only here)', 'inside the stated uncertainty', f'{true / 1000:+.2f} s', abs(true) <= y['u_ms'])

    # 4. cadence
    c = t['videos'][0]['cadence_check']
    say('Cadence: video against watch', f'within {C["cadence_difference_spm"]:g} steps/min over at least {C["cadence_overlap_s"]:g} s',
        f'{c["difference_spm"]} steps/min over {c["overlap_s"]} s' if c['difference_spm'] is not None else c['why'], c['result'] == 'within_limit')

    # 5. the same input again
    again = movement.measure(gait.video_landmarks(folder / 'SYNTHETIC_run.webm', model=model, max_seconds=SECONDS), 'side', drawn['fps'])[0]
    same = json.loads(json.dumps(again)) == p
    say('Same video measured twice', 'the same numbers', 'the same' if same else 'different', same)

    ref = synthetic_gait.session('SR01', 1)
    stride = 120 / ref['cadence_model']
    truth = {'cadence': ref['cadence_model'], 'stride_time_s': round(stride, 3), 'contact_time_ms': round(0.36 * stride * 1000), 'duty_factor_pct': 36.0,
             'knee_flex_peak': round(ref['knee_model'], 1), 'trunk_lean': round(ref['lean_model'], 1), 'foot_angle_contact': round(ref['foot_model'], 1), 'step_time_si_pct': 0.0, 'knee_flex_si_pct': 0.0}
    return {'synthetic': True, 'model': p['model'], 'checks': checks, 'passed': all(x['passed'] for x in checks),
            'drawn_against_measured': {k: {'drawn': truth[k], 'measured': p['values'][k]['value'], 'unit': p['values'][k]['unit'], 'trust': p['values'][k]['trust']}
                                       for k in truth if k in p['values']},
            'versions': t['versions'], 'ids': {'athlete': aid, 'session': sid, 'video': vid}}


def main():
    a = argparse.ArgumentParser(description='SYNTHETIC end-to-end run of the movement pilot.')
    a.add_argument('folder', nargs='?')
    a.add_argument('--model', default='full', choices=('lite', 'full', 'heavy'))
    o = a.parse_args()
    folder = Path(o.folder or tempfile.mkdtemp(prefix='atlas-pilot-'))
    folder.mkdir(parents=True, exist_ok=True)
    os.environ['NEUROBUDDY_DATA_DIR'] = str(folder / 'data')           # its own empty store, never the server's
    # nobody is there to scan a face, say an age or sign up: the made-up athlete's page opens without those steps
    os.environ.update(ATLAS_FACE_LOCK='0', ATLAS_AGE_CHECK='0', ATLAS_SIGNUP='0', ATLAS_CONNECTOR_POLL_MIN='0', ATLAS_RATE_API_PER_MIN='0')
    from fastapi.testclient import TestClient
    from ..app import app
    with TestClient(app) as client:
        got = run(client, folder, o.model)
    (folder / 'result.json').write_text(json.dumps(got, indent=2), encoding='utf-8')
    for c in got['checks']:
        print(f'{"PASS" if c["passed"] else "FAIL"}  {c["check"]}: {c["result"]} (limit: {c["limit"]})')
    print(json.dumps(got['drawn_against_measured'], indent=1), f'\nWritten to {folder / "result.json"}')
    raise SystemExit(0 if got['passed'] else 1)


if __name__ == '__main__':
    main()
