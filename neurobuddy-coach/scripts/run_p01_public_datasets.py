"""Import real public-dataset records into P01 through the app's own connectors and run every part.

Usage: python scripts/run_p01_public_datasets.py --base-url http://127.0.0.1:8765 [--research-only]

Everything goes through the HTTP API a person uses (directory, dataset connector, validation, jobs), so the
result is the same as clicking through the UI. Research-only datasets (the Malaga treadmill CPET tests) are
skipped unless --research-only is given: their licence forbids sharing, so never run them on a public server.
Prints one JSON line per run with the computed values from each report's evidence file.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

import httpx

PLAN = {
    'hrv': {'dataset': 'physionet-nsr2db', 'runs': [{'athlete': 'nsr2db record nsr001', 'test': 'nsr001'},
                                                     {'athlete': 'nsr2db record nsr002', 'test': 'nsr002'}],
            'protocol': 'resting', 'params': {'window_start_s': 3600, 'window_s': 300}},
    'lactate': {'dataset': 'zenodo-10841412', 'runs': [{'athlete': 'Trinity test A537 (cycling)', 'test': 'A537'},
                                                        {'athlete': 'Trinity test A45 (running)', 'test': 'A45'},
                                                        {'athlete': 'Trinity test A1042 (running)', 'test': 'A1042'}]},
    'biomarkers': {'dataset': 'cdc-nhanes-2017-2018', 'runs': [{'athlete': 'NHANES SEQN 93706', 'test': '93706'},
                                                               {'athlete': 'NHANES SEQN 93705', 'test': '93705'}]},
    'vo2max': {'dataset': 'physionet-treadmill-cpet', 'research_only': True,
               'runs': [{'athlete': 'Treadmill CPET participant 506', 'participant': '506'},
                        {'athlete': 'Treadmill CPET participant 492', 'participant': '492'}]},
    'cardio_response': {'dataset': 'physionet-treadmill-cpet', 'research_only': True,
                        'runs': [{'athlete': 'Treadmill CPET participant 506', 'participant': '506'},
                                 {'athlete': 'Treadmill CPET participant 492', 'participant': '492'}]},
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base-url', default='http://127.0.0.1:8765')
    ap.add_argument('--research-only', action='store_true')
    ap.add_argument('--parts', default='hrv,lactate,biomarkers,vo2max,cardio_response')
    ap.add_argument('--team', default='Public datasets (real data)')
    args = ap.parse_args()
    c = httpx.Client(base_url=args.base_url.rstrip('/') + '/api/v3', timeout=600)

    def ok(r, code=(200, 201, 202)):
        if r.status_code not in code:
            raise SystemExit(f'{r.request.method} {r.request.url} -> {r.status_code} {r.text[:400]}')
        return r.json()

    teams = ok(c.get('/directory', params={'pipeline_id': 'P01'}))['teams']
    team = next((t for t in teams if t['name'] == args.team), None) or ok(c.post('/teams', json={'name': args.team}))
    athletes = {a['name']: a['id'] for t in teams if t['id'] == team['id'] for a in t['athletes']}

    def athlete(name):
        if name not in athletes:
            athletes[name] = ok(c.post('/athletes', json={'team_id': team['id'], 'name': name}))['id']
        return athletes[name]

    def wait(url, done):
        for _ in range(1200):
            b = ok(c.get(url))
            if b['status'] in done:
                return b
            time.sleep(0.5)
        raise SystemExit(f'timeout {url}')

    def load(aid, part, role, label, ds, record, protocol, ack):
        sid = ok(c.post('/shelves', json={'athlete_id': aid, 'pipeline_id': 'P01', 'module_id': part, 'role': role,
                                          'protocol': protocol, 'label': label}))['id']
        imp = ok(c.post('/imports', json={'shelf_id': sid, 'provider': 'dataset', 'dataset': ds, 'record': record,
                                          'acknowledge_license': ack}))
        res = wait(f'/imports/{imp["id"]}', ('ready', 'failed'))
        if res['status'] != 'ready':
            raise SystemExit(f'import {ds} {record} failed: {res["error"]}')
        return sid

    for part in [p for p in args.parts.split(',') if p]:
        spec = PLAN[part]
        if spec.get('research_only') and not args.research_only:
            print(json.dumps({'part': part, 'skipped': 'research-only licence; run with --research-only on a private server'}))
            continue
        ds = spec['dataset']
        ack = bool(spec.get('research_only'))
        recs = ok(c.get(f'/datasets/{ds}/records', params={'module_id': part, 'acknowledge_license': ack}))
        rec_ids = [r['id'] for r in recs['records']]
        protocol = spec.get('protocol') or {'vo2max': 'ramp_cycle', 'lactate': 'cycle_3min_50w'}.get(part, 'p')
        for run in spec['runs']:
            aid = athlete(run['athlete'])
            if 'participant' in run:
                tests = sorted([r for r in recs['records'] if r.get('participant') == run['participant']],
                               key=lambda r: int(r['id'].split('_')[1]))
                protocol = 'treadmill_graded_to_exhaustion'
                for r in tests[:-1]:
                    load(aid, part, 'baseline', f'Test {r["id"]}', ds, r['id'], protocol, ack)
                test = load(aid, part, 'testing', f'Test {tests[-1]["id"]}', ds, tests[-1]['id'], protocol, ack)
                mode, target = 'athlete', aid
            else:
                record = run['test'] or next(r for r in rec_ids if r != spec['runs'][0]['test'])
                if record not in rec_ids:
                    raise SystemExit(f'{record} is not in the {ds} manifest')
                test = load(aid, part, 'testing', f'Record {record}', ds, record, protocol, ack)
                mode, target = 'single', test
            params = {**spec.get('params', {}), 'protocol': protocol}
            v = ok(c.post('/jobs/validate', json={'mode': mode, 'target_id': target, 'pipeline_id': 'P01', 'module_id': part,
                                                  'test_shelf_id': test, 'params': params}))
            if not v['eligible']:
                raise SystemExit(f'{part} {run} not eligible: {v["reasons"]} {v.get("blocked")}')
            job = ok(c.post('/jobs', json={'mode': mode, 'target_id': target, 'pipeline_id': 'P01', 'module_id': part,
                                           'test_shelf_id': test, 'params': params}))
            j = wait(f'/jobs/{job["id"]}', ('completed', 'failed', 'interrupted'))
            if j['status'] != 'completed':
                raise SystemExit(f'{part} job failed: {j.get("error")} {j.get("result")}')
            for rid in j['report_ids']:
                ev = ok(c.get(f'/reports/{rid}/evidence'))
                rows = [{k: e.get(k) for k in ('metric_id', 'value', 'unit', 'baseline', 'z', 'flag')} for e in ev['evidence']]
                print(json.dumps({'part': part, 'dataset': ds, 'athlete': run['athlete'], 'mode': mode, 'report_id': rid,
                                  'quality': ev.get('quality'), 'evidence': rows}, default=str))
    return 0


if __name__ == '__main__':
    sys.exit(main())
