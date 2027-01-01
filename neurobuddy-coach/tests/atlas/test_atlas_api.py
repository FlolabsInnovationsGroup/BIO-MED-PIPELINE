"""End-to-end Pipeline Atlas flow (spec section 19 acceptance), offline.

PhysioNet is replaced by a local manifest (RECORDS, ANNOTATORS, SHA256SUMS.txt) and synthetic
beat annotation files, so the connector's real manifest, allowlist and checksum code paths run.
"""
import hashlib
import importlib
import random
import sys
import time

import pytest
from fastapi.testclient import TestClient

from backend.atlas import physionet, wfdb_io

FS = 128


def annotation_file(seed, alternation_ms, n=420):
    rnd = random.Random(seed)
    samples, t = [], 0.0
    for i in range(n):
        rr = 800 + (alternation_ms if i % 2 else -alternation_ms) + rnd.gauss(0, 2)
        t += rr * FS / 1000
        samples.append(round(t))
    return wfdb_io.write_annotations([(s, 1) for s in samples]), samples[-1]


@pytest.fixture()
def fake_physionet(monkeypatch):
    files = {}
    for i, alt in enumerate([20, 23, 21, 22, 8], start=1):   # nsr001-004 normal variability, nsr005 much lower
        data, last = annotation_file(i, alt)
        files[f'nsr00{i}.ecg'] = data
        files[f'nsr00{i}.hea'] = f'nsr00{i} 2 {FS} {last + 50}\n# Age: 40  Sex: F\n'.encode()
    files['RECORDS'] = '\n'.join(f'nsr00{i}' for i in range(1, 6)).encode() + b'\n'
    files['ANNOTATORS'] = b'ecg\tbeat annotations\n'
    sums = {k: hashlib.sha256(v).hexdigest() for k, v in files.items() if k.endswith(('.ecg', '.hea'))}
    files['SHA256SUMS.txt'] = ''.join(f'{v} {k}\n' for k, v in sums.items()).encode()
    calls = []

    def fetch(url):
        calls.append(url)
        assert url.startswith('https://physionet.org/files/nsr2db/1.0.0/')
        name = url.rsplit('/', 1)[1]
        if name not in files:
            raise physionet.ConnectorError('PhysioNet has no such file in this dataset version.', 404)
        return files[name]
    monkeypatch.setattr(physionet, 'fetch', fetch)
    return files, calls


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('NEUROBUDDY_AI_API_URL', raising=False)
    monkeypatch.delenv('NEUROBUDDY_AI_PROVIDER', raising=False)
    sys.modules.pop('backend.app', None)
    app_module = importlib.import_module('backend.app')
    return TestClient(app_module.app)


def wait(cli, url, done=('ready', 'failed', 'completed', 'interrupted'), timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        body = cli.get(url).json()
        if body['status'] in done:
            return body
        time.sleep(0.05)
    raise AssertionError(f'timeout waiting for {url}: {body}')


def shelf(cli, athlete_id, role, label):
    r = cli.post('/api/v3/shelves', json={'athlete_id': athlete_id, 'pipeline_id': 'P01', 'module_id': 'hrv',
                                          'role': role, 'protocol': 'resting', 'label': label})
    assert r.status_code == 201, r.text
    return r.json()


def import_record(cli, shelf_id, record):
    r = cli.post('/api/v3/imports', json={'shelf_id': shelf_id, 'provider': 'physionet_nsr2db', 'dataset': 'nsr2db', 'record': record})
    assert r.status_code == 202, r.text
    return wait(cli, f'/api/v3/imports/{r.json()["id"]}')


def test_atlas_catalogue_lists_the_pipelines_and_eeg(cli):
    data = cli.get('/api/v3/pipelines').json()
    assert [p['id'] for p in data['pipelines']] == [f'P{i:02d}' for i in range(1, 12) if i != 6]   # P06 removed 2027-01-01, the others keep their numbers
    p02 = data['pipelines'][1]
    assert p02['modules'][0]['id'] == 'eeg' and p02['modules'][0]['status'] == 'existing'
    hrv = data['pipelines'][0]['modules'][0]
    assert hrv['status'] == 'implemented' and {'physionet_nsr2db', 'downloads_rr'} <= {p['id'] for p in hrv['providers']}
    assert cli.get('/api/v2/health').status_code == 200   # Neuro-Buddy v2 routes still served


def test_shared_identity_between_atlas_and_eeg_workspace(cli):
    team = cli.post('/api/v3/teams', json={'name': 'Endurance'}).json()
    a1 = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'Alex'}).json()
    a2 = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'Alex'}).json()   # same name, different person
    assert a1['id'] != a2['id']
    eeg = cli.get('/api/v2/shelf-library').json()
    ids = {a['id'] for t in eeg['teams'] for a in t['athletes']}
    assert {a1['id'], a2['id']} <= ids
    v2 = cli.post(f'/api/v2/shelf-teams/{team["id"]}/athletes', json={'name': 'Bo'}).json()
    directory = cli.get('/api/v3/directory', params={'pipeline_id': 'P01', 'module_id': 'hrv'}).json()
    assert v2['id'] in {a['id'] for t in directory['teams'] for a in t['athletes']}


def test_hrv_end_to_end_reports_and_ai(cli, fake_physionet, monkeypatch):
    files, calls = fake_physionet
    listing = cli.get('/api/v3/providers/physionet/nsr2db/records').json()
    assert listing['records'][:2] == ['nsr001', 'nsr002'] and 'Attribution' in listing['license']
    assert cli.get('/api/v3/providers/physionet/nsr2db/records/nsr001').json()['header']['fs'] == FS
    assert cli.get('/api/v3/providers/physionet/notallowed/records').status_code == 404

    team = cli.post('/api/v3/teams', json={'name': 'Endurance Team'}).json()
    ath = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'Athlete 014'}).json()
    bases = [shelf(cli, ath['id'], 'baseline', f'Morning RR 0{i}') for i in (1, 2, 3, 4)]
    test = shelf(cli, ath['id'], 'testing', 'Morning RR 05')
    assert test['status'] == 'No data'

    # comparison is blocked before baselines exist
    check = cli.post('/api/v3/jobs/validate', json={'mode': 'athlete', 'target_id': ath['id'], 'pipeline_id': 'P01', 'module_id': 'hrv'}).json()
    assert not check['eligible'] and check['reasons']

    for s, rec in zip(bases + [test], ['nsr001', 'nsr002', 'nsr003', 'nsr004', 'nsr005']):
        imp = import_record(cli, s['id'], rec)
        assert imp['status'] == 'ready', imp
    shelves = cli.get('/api/v3/shelves', params={'athlete_id': ath['id']}).json()['shelves']
    assert all(s['status'] == 'Ready' for s in shelves)
    t = next(s for s in shelves if s['id'] == test['id'])
    assert t['provenance']['record'] == 'nsr005' and len(t['files']) == 2
    assert t['files'][0]['sha256'] == hashlib.sha256(files[t['files'][0]['name']]).hexdigest()

    # wrong drop target is explained, not converted
    wrong = cli.post('/api/v3/jobs/validate', json={'mode': 'single', 'target_id': test['id'], 'pipeline_id': 'P01', 'module_id': 'vo2max'}).json()
    assert not wrong['eligible']

    params = {'window_s': 0}
    single = cli.post('/api/v3/jobs', json={'mode': 'single', 'target_id': test['id'], 'pipeline_id': 'P01', 'module_id': 'hrv', 'params': params})
    assert single.status_code == 202, single.text
    job = wait(cli, f'/api/v3/jobs/{single.json()["id"]}')
    assert job['status'] == 'completed', job
    single_id = job['report_ids'][0]
    ev = cli.get(f'/api/v3/reports/{single_id}/evidence').json()
    assert ev['role'] == 'descriptive' and {r['flag'] for r in ev['evidence']} == {'descriptive'}
    page = cli.get(f'/api/v3/reports/{single_id}/html')
    assert page.status_code == 200 and 'sandbox' in page.headers['content-security-policy']
    for n in range(1, 9):
        assert f'<h2>{n}. ' in page.text
    assert 'Not established' in page.text

    comp = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath['id'], 'pipeline_id': 'P01', 'module_id': 'hrv', 'params': params})
    job = wait(cli, f'/api/v3/jobs/{comp.json()["id"]}')
    assert job['status'] == 'completed', job
    comp_id = job['report_ids'][0]
    ev = cli.get(f'/api/v3/reports/{comp_id}/evidence').json()
    rmssd = next(r for r in ev['evidence'] if r['metric_id'] == 'hrv.rmssd_ms')
    assert rmssd['baseline_n'] == 4 and rmssd['flag'] == 'below_personal_range' and rmssd['delta'] < 0
    assert ev['baselines'][0]['input_ids'] and test['id'] not in ev['baselines'][0]['input_ids']

    again = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath['id'], 'pipeline_id': 'P01', 'module_id': 'hrv', 'params': params})
    assert again.status_code == 200 and again.json()['reused'] is True

    index = cli.get('/api/v3/reports', params={'athlete_id': ath['id']}).json()['reports']
    assert {r['report_id'] for r in index} == {single_id, comp_id}
    own = [r for r in index if not r.get('reference')]
    assert len(own) == 2 and all((r['pipeline_id'], r['module_id']) == ('P01', 'hrv') for r in own)
    # P05 "HRV / RHR trends" shows the same P01 reports as references (same IDs, not recomputed)
    refs = [r for r in index if r.get('reference')]
    assert {(r['pipeline_id'], r['module_id']) for r in refs} == {('P05', 'hrv_trend')}
    assert {r['report_id'] for r in refs} == {single_id, comp_id}

    # AI preview: every pipeline section is present, the deviation is enumerated deterministically
    prev = cli.post('/api/v3/ai/preview', json={'items': [{'kind': 'athlete', 'id': ath['id']}]}).json()
    pkg = prev['packages'][0]
    assert [s['pipeline_id'] for s in pkg['sections']] == ['P01', 'P02', 'P03', 'P04', 'P05', 'P07', 'P08', 'P09', 'P11', 'P10']
    p01 = pkg['sections'][0]
    assert any(r['metric_id'] == 'hrv.rmssd_ms' for r in p01['deviations'])
    assert 'P02' in pkg['missing_pipelines'] and pkg['evidence_hash']
    # owner 2026-12-08: each pipeline carries its graphs and the baseline-file-to-test series behind them
    prog = next(p for p in p01['progression'] if p['metric_id'] == 'hrv.rmssd_ms')
    assert len(prog['baseline_files']) == 4 and all(f[0] != 'Baseline file (deleted)' for f in prog['baseline_files'])
    assert abs(prog['test']['value'] - rmssd['value']) < 1e-3 * abs(rmssd['value'])
    assert p01['graphs'] and all(g['title'] for g in p01['graphs'])
    # owner 2026-12-12: checked studies for what the abnormal values may mean, per pipeline and for the integrated analysis
    assert 'plews2013' in [e['key'] for e in p01['research']] and pkg['research_library'][0]['url'].startswith('https://doi.org/')
    assert cli.post('/api/v3/ai/jobs', json={'items': [{'kind': 'athlete', 'id': ath['id']}]}).status_code == 503

    from backend import ai_analysis
    seen = {}

    def fake_call(payload):
        seen['payload'] = payload
        return {'analysis_markdown': f'## P01 Physiological\n- RMSSD is {rmssd["value"]:.1f} ms [{rmssd["evidence_id"]}]; also 999.9 ms.\n- Lower HRV may go with fatigue [ref:plews2013] [ref:bogus1].',
                'model': 'test-model', 'truncated': False}
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    monkeypatch.setattr(ai_analysis, 'call_api', fake_call)
    run = cli.post('/api/v3/ai/jobs', json={'items': [{'kind': 'athlete', 'id': ath['id']}]})
    assert run.status_code == 202, run.text
    done = wait(cli, f'/api/v3/ai/jobs/{run.json()["id"]}')
    child = done['result']['children'][0]
    assert done['status'] == 'completed' and child['numeric_warnings'] == ['999.9'], child
    assert child['citation_warnings'] == ['unknown reference "bogus1"']
    assert 'evidence_package' in seen['payload'] and 'html' not in str(seen['payload'].keys())
    ai_report = cli.get(f'/api/v3/reports/{child["report_id"]}').json()
    assert ai_report['pipeline_id'] == 'P10'
    ai_html = cli.get(f'/api/v3/reports/{child["report_id"]}/html').text
    assert 'P03 Biomechanical' in ai_html and 'No reports in scope.' in ai_html and '999.9' in ai_html
    assert 'href="https://doi.org/10.1007/s40279-013-0071-8"' in ai_html and 'Research cited' in ai_html and '[ref:' not in ai_html
    # the AI report is not fed back into AI input by default
    prev2 = cli.post('/api/v3/ai/preview', json={'items': [{'kind': 'athlete', 'id': ath['id']}]}).json()
    assert any(e['report_id'] == child['report_id'] for e in prev2['excluded'])

    # Coach chat beside the AI report (owner 2026-12-06 22:14Z): briefing first, then steer options + coach questions
    rid = child['report_id']
    asked = []

    def fake_chat(system, messages, schema):
        asked.append(messages)
        assert 'EVIDENCE PACKAGE' in system[1]['text'] and system[1]['cache_control'] == {'type': 'ephemeral'}
        first = len(messages) == 1
        opts = [{'category': c, 'label': c, 'prompt': f'Ask about {c}'} for c in
                ['niche_techniques', 'training_protocol', 'daily_routine', 'nutrition', 'weather_conditions', 'stress_recovery', 'training_protocol']]
        return {'model': 'test-model', 'data': {
            'pipelines': [{'pipeline_id': 'P01', 'name': 'Physiological', 'abnormal': f'RMSSD {rmssd["value"]:.1f} ms, also 777.7.',
                           'interpretation': 'May relate to recovery.'}],
            'combined': 'Only P01 has data.', 'reply': 'Briefing for **SYNTHETIC** data.' if first else 'Do *this*.',
            'options': opts, 'coach_questions': ['Q1?', ' ', 'Q2?']}}
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake_chat)
    assert cli.get(f'/api/v3/ai/chat/{rid}').json()['turns'] == []
    assert cli.post(f'/api/v3/ai/chat/{rid}', json={}).status_code == 202
    c = wait(cli, f'/api/v3/ai/chat/{rid}', done=('idle', 'failed'))
    assert c['status'] == 'idle' and len(c['turns']) == 2 and asked[0] == [{'role': 'user', 'content': 'Start the briefing.'}]
    b = c['turns'][1]
    assert [o['category'] for o in b['options']] == ['training_protocol', 'daily_routine', 'nutrition', 'weather_conditions', 'stress_recovery', 'niche_techniques']
    assert b['coach_questions'] == ['Q1?', 'Q2?'] and b['numeric_warnings'] == ['777.7']
    assert '<strong>SYNTHETIC</strong>' in b['reply_html'] and b['combined'] == 'Only P01 has data.'
    assert cli.post(f'/api/v3/ai/chat/{rid}', json={}).status_code == 422          # follow-up needs text
    assert cli.post(f'/api/v3/ai/chat/{rid}', json={'message': 'Ideal training week?'}).status_code == 202
    c = wait(cli, f'/api/v3/ai/chat/{rid}', done=('idle', 'failed'))
    assert len(c['turns']) == 4 and c['turns'][3]['pipelines'] == [] and c['turns'][3]['combined'] == ''
    assert c['turns'][3]['numeric_warnings'] == []
    assert [m['role'] for m in asked[1]] == ['user', 'assistant', 'user'] and asked[1][2]['content'] == 'Ideal training week?'
    # AI modes (owner 2026-12-13 05:54Z): Original sends no mode block; a mode adds its fixed instructions after the cache
    systems = []
    def spy(system, messages, schema):
        systems.append(system)
        return fake_chat(system, messages, schema)
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', spy)
    mode = cli.post('/api/v3/ai-modes', json={'name': 'Deep chemistry', 'settings': {'science': ['chemistry'], 'depth': 'expert'}}).json()
    cli.post(f'/api/v3/ai/chat/{rid}', json={'message': 'Why is RMSSD low?', 'mode_id': mode['id']})
    c = wait(cli, f'/api/v3/ai/chat/{rid}', done=('idle', 'failed'))
    assert len(systems[-1]) == 3 and 'Deep chemistry' in systems[-1][2]['text'] and 'chemistry' in systems[-1][2]['text']
    assert systems[-1][1]['cache_control'] == {'type': 'ephemeral'} and c['turns'][-1]['mode'] == 'Deep chemistry'
    cli.post(f'/api/v3/ai/chat/{rid}', json={'message': 'And now plainly?', 'mode_id': 'original'})
    c = wait(cli, f'/api/v3/ai/chat/{rid}', done=('idle', 'failed'))
    assert len(systems[-1]) == 2 and c['turns'][-1]['mode'] is None
    assert cli.post(f'/api/v3/ai/chat/{rid}', json={'message': 'x', 'mode_id': 'no-such-mode'}).status_code == 404
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake_chat)

    def broken(system, messages, schema):
        raise ai_analysis.AIRequestFailed('boom', 502)
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', broken)
    cli.post(f'/api/v3/ai/chat/{rid}', json={'message': 'again'})
    c = wait(cli, f'/api/v3/ai/chat/{rid}', done=('idle', 'failed'))
    assert c['status'] == 'failed' and c['error'] == 'boom' and len(c['turns']) == 8   # unanswered message dropped
    pipeline_report = next(r for r in index if r['pipeline_id'] == 'P01' and not r.get('reference'))
    assert cli.post(f'/api/v3/ai/chat/{pipeline_report["report_id"]}', json={}).status_code == 422
    assert cli.delete(f'/api/v3/ai/chat/{rid}').json() == {'deleted': True}
    assert cli.get(f'/api/v3/ai/chat/{rid}').json()['turns'] == []

    # Ideal training protocol (owner 2026-12-07 02:39Z): one saved protocol per AI report, numbers checked, no IDs shown
    from backend.atlas import protocol as protocol_mod
    got = {}

    def fake_protocol(system, messages, schema, max_tokens=16000):
        got.update(system=system, messages=messages, schema=schema, max_tokens=max_tokens)
        row = {'day': 'Mon', 'session': 'Zone 2 | run', 'dose': '40 min', 'intensity': 'RPE 3', 'why': f'RMSSD low [{rmssd["evidence_id"]}]'}
        return {'model': 'test-model', 'data': {
            'title': '4-week protocol', 'where_now': [f'RMSSD {rmssd["value"]:.1f} ms, below range; also 555.5.'],
            'goal': 'Restore RMSSD.', 'phases': [{'name': 'Base', 'weeks': 'Weeks 1-2', 'aim': 'Aerobic', 'key_sessions': ['3 x 10 min tempo'],
                                                  'progression': '+10% per week', 'move_on_when': 'RMSSD in range'}],
            'week': [row] * 9, 'daily_routine': ['Bed by 22:30', ' '], 'recovery_and_nutrition': ['Protein 1.6 g/kg (general guidance)'],
            'conditions_and_travel': [], 'monitoring': [{'measure': 'RMSSD', 'how_often': 'daily', 'act_when': '2 days low'}],
            'retest': [{'test': 'P01 HRV', 'when': 'week 4', 'worked_if': 'in range'}], 'cautions': ['Not medical advice.'],
            'pillars': [{'pillar': p, 'where_now': f'{p} now; 444.4' if p == 'recovery' else f'{p} now', 'aim': f'{p} aim',
                         'actions': ['Do one', ' '], 'measure': 'P01 HRV'}
                        for p in ['strength', 'injury_resistance', 'recovery', 'progression', 'made_up', 'endurance',
                                  'health', 'well_being', 'optimisation', 'strength']]}}
    assert cli.get(f'/api/v3/ai/protocol/{rid}').json()['status'] == 'none'
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake_protocol)
    assert cli.post(f'/api/v3/ai/protocol/{rid}').status_code == 202
    pr = wait(cli, f'/api/v3/ai/protocol/{rid}', done=('ready', 'failed'))
    assert pr['status'] == 'ready' and pr['numeric_warnings'] == ['444.4', '555.5'], pr
    # owner 2026-12-08: the plan bulletproofs the athlete, eight areas in a fixed order, unknown or repeated areas dropped
    assert [x['pillar'] for x in pr['protocol']['pillars']] == list(protocol_mod.PILLARS)
    assert pr['protocol']['pillars'][0]['actions'] == ['Do one']
    md = pr['markdown']
    assert md.index('Bulletproofing the athlete') < md.index('**Injury resistance.**') < md.index('**Optimisation.**') < md.index('### Phases')
    assert got['max_tokens'] == 64000 and got['schema'] is protocol_mod.SCHEMA and 'EVIDENCE PACKAGE' in got['system'][1]['text']
    assert len(pr['protocol']['week']) == 7 and pr['protocol']['daily_routine'] == ['Bed by 22:30']
    assert rmssd['evidence_id'] not in pr['html'] and rmssd['evidence_id'] not in pr['markdown']
    assert '<table' in pr['html'] and 'Zone 2 / run' in pr['markdown'] and 'Weather, heat and travel' not in pr['markdown']
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', lambda *a, **k: (_ for _ in ()).throw(ai_analysis.AIRequestFailed('boom', 502)))
    cli.post(f'/api/v3/ai/protocol/{rid}')
    pr = wait(cli, f'/api/v3/ai/protocol/{rid}', done=('ready', 'failed'))
    assert pr['status'] == 'failed' and pr['error'] == 'boom' and pr['protocol']['title'] == '4-week protocol'   # old one kept
    assert cli.post(f'/api/v3/ai/protocol/{pipeline_report["report_id"]}').status_code == 422
    cli.delete(f'/api/v3/reports/{rid}')
    assert cli.get(f'/api/v3/ai/protocol/{rid}').json()['status'] == 'none'   # deleted with the report

    # owner 2026-12-09: after an import the AI report is made automatically, once none of the athlete's runs is running
    assert cli.get(f'/api/v3/ai/auto/{ath["id"]}').json()['status'] == 'none'
    first = cli.post(f'/api/v3/ai/auto/{ath["id"]}').json()
    assert first['status'] == 'waiting'
    assert cli.post(f'/api/v3/ai/auto/{ath["id"]}').json()['created_at'] == first['created_at']   # one at a time
    for _ in range(200):
        auto = cli.get(f'/api/v3/ai/auto/{ath["id"]}').json()
        if auto['status'] not in ('waiting', 'running'):
            break
        time.sleep(0.1)
    assert auto['status'] == 'completed' and auto['report_id'], auto
    assert cli.get(f'/api/v3/reports/{auto["report_id"]}').json()['pipeline_id'] == 'P10'
    assert cli.post('/api/v3/ai/auto/nope').status_code == 404
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: False)
    assert cli.post(f'/api/v3/ai/auto/{ath["id"]}').json()['status'] == 'not_configured'


def test_checksum_mismatch_never_marks_ready(cli, fake_physionet):
    files, _ = fake_physionet
    files['nsr001.ecg'] = files['nsr001.ecg'] + b'\x00\x00'
    team = cli.post('/api/v3/teams', json={'name': 'T'}).json()
    ath = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'A'}).json()
    s = shelf(cli, ath['id'], 'baseline', 'B1')
    imp = import_record(cli, s['id'], 'nsr001')
    assert imp['status'] == 'failed' and 'SHA-256' in imp['error']
    got = cli.get('/api/v3/shelves', params={'athlete_id': ath['id']}).json()['shelves'][0]
    assert got['status'] == 'Failed' and got['files'] == []


def test_unlisted_record_and_path_traversal_refused(cli, fake_physionet):
    team = cli.post('/api/v3/teams', json={'name': 'T'}).json()
    ath = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'A'}).json()
    s = shelf(cli, ath['id'], 'baseline', 'B1')
    assert import_record(cli, s['id'], 'nsr999')['status'] == 'failed'
    assert cli.post('/api/v3/imports', json={'shelf_id': s['id'], 'provider': 'physionet_nsr2db', 'dataset': 'nsr2db',
                                             'record': '../../etc'}).status_code == 422
    with pytest.raises(physionet.ConnectorError):
        physionet._url('nsr2db', '../secret')


def test_downloads_upload_rr_csv_and_wrong_files(cli):
    team = cli.post('/api/v3/teams', json={'name': 'T'}).json()
    ath = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'A'}).json()
    s = shelf(cli, ath['id'], 'testing', 'T1')
    bad = cli.post(f'/api/v3/shelves/{s["id"]}/files', files=[('uploads', ('x.exe', b'MZ', 'application/octet-stream'))])
    assert bad.status_code == 400
    r = cli.post(f'/api/v3/shelves/{s["id"]}/files', files=[('uploads', ('nsr.hea', b'nsr 2 128 1000\n', 'text/plain'))])
    assert r.json()['shelf']['status'] == 'Needs files'
    csv_bytes = ('rr_ms\n' + '\n'.join(['800', '860'] * 200)).encode()
    s2 = shelf(cli, ath['id'], 'testing', 'T2')
    r = cli.post(f'/api/v3/shelves/{s2["id"]}/files', files=[('uploads', ('rr.csv', csv_bytes, 'text/csv'))])
    assert r.json()['shelf']['status'] == 'Ready'
    job = cli.post('/api/v3/jobs', json={'mode': 'single', 'target_id': s2['id'], 'pipeline_id': 'P01', 'module_id': 'hrv',
                                         'params': {'window_s': 0}}).json()
    done = wait(cli, f'/api/v3/jobs/{job["id"]}')
    ev = cli.get(f'/api/v3/reports/{done["report_ids"][0]}/evidence').json()
    vals = {r['metric_id']: r['value'] for r in ev['evidence']}
    assert vals['hrv.rmssd_ms'] == pytest.approx(60.0) and vals['hr.resting_bpm'] == pytest.approx(60000 / 830)


def test_team_mode_runs_athletes_independently(cli, fake_physionet):
    team = cli.post('/api/v3/teams', json={'name': 'Team'}).json()
    ready = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'Ready'}).json()
    cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'Missing data'})
    for rec, role in (('nsr001', 'baseline'), ('nsr002', 'baseline'), ('nsr003', 'baseline'), ('nsr005', 'testing')):
        s = shelf(cli, ready['id'], role, rec)
        assert import_record(cli, s['id'], rec)['status'] == 'ready'
    check = cli.post('/api/v3/jobs/validate', json={'mode': 'team', 'target_id': team['id'], 'pipeline_id': 'P01', 'module_id': 'hrv'}).json()
    assert check['eligible'] and len(check['plans']) == 1 and check['blocked'][0]['athlete_name'] == 'Missing data'
    job = cli.post('/api/v3/jobs', json={'mode': 'team', 'target_id': team['id'], 'pipeline_id': 'P01', 'module_id': 'hrv',
                                         'params': {'window_s': 0}}).json()
    done = wait(cli, f'/api/v3/jobs/{job["id"]}')
    assert done['status'] == 'completed' and len(done['report_ids']) == 1


def test_neurobuddy_eeg_reports_appear_under_p02(cli, tmp_path):
    """Neuro-Buddy is one pipeline: its EEG reports join the shared index without copying."""
    sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[1]))
    from test_coach_api import make_fif
    team = cli.post('/api/v3/teams', json={'name': 'Neural Team'}).json()
    ath = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'EEG Athlete'}).json()
    eeg = tmp_path / 'sub-001_task-rest_run-1_eeg.fif'
    make_fif(eeg)
    with eeg.open('rb') as fh:
        rec = cli.post(f'/api/v2/athletes/{ath["id"]}/recordings', data={'classification': 'testing'},
                       files=[('uploads', (eeg.name, fh, 'application/octet-stream'))]).json()
    job = cli.post('/api/v2/jobs', json={'mode': 'single', 'target_id': rec['id']}).json()['id']
    deadline = time.time() + 100
    while time.time() < deadline and cli.get('/api/v2/jobs/' + job).json()['status'] not in ('completed', 'failed'):
        time.sleep(.3)
    reports = cli.get('/api/v3/reports', params={'athlete_id': ath['id']}).json()['reports']
    assert len(reports) == 1
    r = reports[0]
    assert (r['pipeline_id'], r['module_id'], r['role'], r['report_id']) == ('P02', 'eeg', 'descriptive', f'eeg-{job}')
    page = cli.get(f'/api/v3/reports/{r["report_id"]}/html', follow_redirects=False)
    assert page.status_code == 307 and page.headers['location'] == f'/api/v2/artifacts/{job}/report.html'
    prev = cli.post('/api/v3/ai/preview', json={'items': [{'kind': 'athlete', 'id': ath['id']}]}).json()
    assert prev['packages'][0]['sections'][1]['reports'][0]['report_id'] == f'eeg-{job}'
    # Owner 2026-12-13: the report window shows this recording's 3D brain (a single recording: placed, nothing compared).
    b = cli.get(f'/api/v3/brain3d/reports/eeg-{job}').json()
    assert b['report_id'] == f'eeg-{job}' and b['state'] == 'wake' and b['role'] == 'descriptive'
    assert b['lit'] == [] and b['message'] and 'not' in b['note'].lower()


def test_ai_text_has_no_evidence_or_report_ids():
    """Owner 2026-12-06 22:50Z: no [3f2a1b9c-ev001] tags or report IDs in AI text the coach reads; numbers and dates stay."""
    from backend.atlas.evidence import markdown_html, strip_citations
    assert strip_citations('RMSSD 57.8 vs 86.8 ms (z −9.60) [e44a2f36-ev001] and HR rose.') == 'RMSSD 57.8 vs 86.8 ms (z −9.60) and HR rose.'
    assert strip_citations('4.9 h [9d69bad3-ev001, 9d69bad3-ev004], so') == '4.9 h, so'
    assert strip_citations('5000 m on 2026-11-01 (report fdd753d0-447f-4b86-9925-1b6eee0df123).') == '5000 m on 2026-11-01.'
    assert strip_citations('theta 0.379 [a5a24bd6-eeg0028]; range 31–409') == 'theta 0.379; range 31–409'
    html = markdown_html('- CK 1450 U/L [9f9afee9-ev004]')
    assert 'ev004' not in html and '1450' in html
