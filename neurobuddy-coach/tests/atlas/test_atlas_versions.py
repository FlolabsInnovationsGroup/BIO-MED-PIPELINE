"""Coach-made Atlas versions and the Reports-tab chatbot (owner 2026-12-12 22:02Z). Known-answer tests, SYNTHETIC data."""
import json
import math

import pytest

from backend.atlas import baseline, reports_chat, versions
from test_atlas_api import cli, wait  # noqa: F401  (fixtures)
from test_vo2 import _setup

CFG = baseline.MetricConfig('m', 'Metric', 'u')
HIST = [(f's{i}', v, 'valid') for i, v in enumerate([59.0, 60.0, 61.0, 70.0, 60.0])]


def test_standard_settings_give_the_old_numbers():
    snap = baseline.fit(CFG, HIST[:3])
    row = baseline.compare(CFG, 53.0, 'valid', snap)
    assert snap.mean == pytest.approx(60.0) and snap.sd == pytest.approx(1.0)
    assert row['z'] == pytest.approx(-7.0) and row['flag'] == 'below_personal_range' and 'method' not in row
    assert versions.apply(CFG, {}, 'P01', 'x') is CFG


def test_window_uses_only_the_last_n_baselines():
    cfg = versions.apply(CFG, {'all': {'window': 2}}, 'P01', 'x')
    snap = baseline.fit(cfg, HIST[:3])                         # 60, 61 -> mean 60.5, SD 0.7071
    assert snap.n == 2 and snap.mean == pytest.approx(60.5) and snap.sd == pytest.approx(math.sqrt(0.5))
    assert any('last 2' in e['reason'] for e in snap.excluded)
    assert snap.version != baseline.fit(CFG, HIST[1:3]).version   # version settings give their own snapshot id


def test_mad_needs_five_baselines_and_resists_one_odd_value():
    cfg = versions.apply(CFG, {'all': {'spread': 'mad'}}, 'P01', 'x')
    few = baseline.fit(cfg, HIST[:3])
    assert few.mean == pytest.approx(60.0) and 'mean and SD used instead' in few.method_note
    snap = baseline.fit(cfg, HIST)                              # 59 60 61 70 60 -> median 60, MAD 1 -> 1.4826
    assert snap.mean == pytest.approx(60.0) and snap.sd == pytest.approx(1.4826)
    sd_snap = baseline.fit(CFG, HIST)
    assert sd_snap.sd > 4                                       # the odd 70 inflates the SD, not the MAD


def test_presets_percent_and_fixed_rules():
    snap = baseline.fit(CFG, HIST[:3])
    swc = versions.apply(CFG, {'all': {'change_rule': 'swc'}}, 'P01', 'x')
    assert swc.threshold_sd == 0.5 and baseline.compare(swc, 60.6, 'valid', baseline.fit(swc, HIST[:3]))['flag'] == 'above_personal_range'
    mdc = versions.apply(CFG, {'all': {'change_rule': 'mdc95'}}, 'P01', 'x')
    assert mdc.threshold_sd == 2.77
    pct = versions.apply(CFG, {'all': {'change_rule': 'pct', 'pct_threshold': 15}}, 'P01', 'x')
    psnap = baseline.fit(pct, HIST[:3])
    assert (psnap.reference_low, psnap.reference_high) == (pytest.approx(51.0), pytest.approx(69.0))
    assert baseline.compare(pct, 53.0, 'valid', psnap)['flag'] == 'within_range_lower'    # -11.7 % < 15 %
    assert baseline.compare(pct, 50.0, 'valid', psnap)['flag'] == 'below_personal_range'
    ab = versions.apply(CFG, {'metrics': {'P01/x/m': {'change_rule': 'abs', 'abs_threshold': 2}}}, 'P01', 'x')
    flat = baseline.fit(ab, [('a', 5.0, 'valid'), ('b', 5.0, 'valid')])
    assert baseline.compare(ab, 7.5, 'valid', flat)['flag'] == 'above_personal_range'      # works with zero spread
    assert baseline.compare(CFG, 7.5, 'valid', baseline.fit(CFG, [('a', 5.0, 'valid'), ('b', 5.0, 'valid')]))['flag'] == 'no_variance'


def test_settings_resolve_from_general_to_specific_and_hide():
    s = {'all': {'threshold_sd': 2}, 'pipelines': {'P01': {'threshold_sd': 2.5}}, 'metrics': {'P01/x/m': {'hidden': True}}}
    assert versions.apply(CFG, s, 'P04', 'y').threshold_sd == 2
    assert versions.apply(CFG, s, 'P01', 'y').threshold_sd == 2.5
    assert versions.apply(CFG, s, 'P01', 'x') is None
    assert versions.apply(CFG, {'all': {'min_sessions': 2}}, 'P01', 'x').min_sessions == 2


def test_validation_rejects_what_the_engine_cannot_run():
    clean, problems = versions.validate({'all': {'threshold_sd': 0.1, 't_test': True, 'min_sessions': 1},
                                         'modules': {'P01/hrv': {'change_rule': 'abs', 'abs_threshold': 3}},
                                         'weird': {}})
    text = ' '.join(problems)
    assert 'threshold_sd' in text and '"t_test" is not a setting' in text and 'min_sessions' in text
    assert 'per metric' in text and '"weird" is not a level' in text
    ok, none = versions.validate({'pipelines': {'P05': {'change_rule': 'pct', 'pct_threshold': 10, 'window': 4}}})
    assert none == [] and ok == {'pipelines': {'P05': {'change_rule': 'pct', 'pct_threshold': 10.0, 'window': 4}}}


def test_chat_proposal_is_validated_before_it_reaches_the_coach():
    data = {'reply': 'x', 'requirements': [], 'coach_questions': [], 'options': [
        {'category': c, 'label': c, 'prompt': c} for c in reversed(list(reports_chat.CATEGORIES))],
        'proposal': {'make': True, 'name': 'Sensitive HRV', 'description': 'd',
                     'settings_json': json.dumps({'modules': {'P01/hrv': {'change_rule': 'swc'}}, 'all': {'p_value': 0.05}})}}
    out = reports_chat.clean(data)
    assert [o['category'] for o in out['options']] == list(reports_chat.CATEGORIES)
    assert out['proposal']['settings'] == {'modules': {'P01/hrv': {'change_rule': 'swc'}}}
    assert any('p_value' in p for p in out['proposal']['problems'])
    assert reports_chat.clean({**data, 'proposal': {'make': False, 'name': '', 'description': '', 'settings_json': ''}})['proposal'] is None


def test_versions_end_to_end_same_data_different_statistics(cli, monkeypatch):
    team, ath, shelves = _setup(cli)       # SYNTHETIC CPET: baselines 59, 60, 61 ml/kg/min, test 53
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath['id'], 'pipeline_id': 'P01',
                                         'module_id': 'vo2max', 'params': {'averaging_s': '30'}}).json()
    std_rid = wait(cli, f'/api/v3/jobs/{job["id"]}')['report_ids'][0]
    std_before = cli.get(f'/api/v3/reports/{std_rid}/evidence').json()

    vs = cli.get('/api/v3/versions').json()
    assert vs['versions'][0]['id'] == 'standard' and 'swc' in vs['catalogue']['change_rule']['choices']
    bad = cli.post('/api/v3/versions', json={'name': 'x', 'settings': {'all': {'anova': True}}})
    assert bad.status_code == 422 and 'anova' in json.dumps(bad.json())
    settings = {'pipelines': {'P01': {'change_rule': 'pct', 'pct_threshold': 15}},
                'metrics': {'P01/vo2max/hr.peak_bpm': {'hidden': True}}}
    prev = cli.post('/api/v3/versions/preview', json={'athlete_id': ath['id'], 'settings': settings}).json()
    changed = {r['metric']: r for r in prev['changed']}
    rel = changed['P01/vo2max/vo2.peak_ml_kg_min']
    assert rel['standard']['flag'] == 'below_personal_range' and rel['version']['flag'] == 'within_range_lower'
    assert changed['P01/vo2max/hr.peak_bpm']['version']['flag'] == 'hidden'

    v = cli.post('/api/v3/versions', json={'name': 'Percent rule', 'description': 'coach test', 'settings': settings})
    assert v.status_code == 201, v.text
    vid = v.json()['id']
    assert cli.post('/api/v3/versions', json={'name': 'percent rule', 'settings': {}}).status_code == 409
    run = cli.post(f'/api/v3/versions/{vid}/run', json={}).json()       # every athlete with reports
    assert run['failed'] == [] and run['jobs'], run
    done = [wait(cli, f'/api/v3/jobs/{j["job_id"]}') for j in run['jobs']]
    assert all(d['status'] == 'completed' for d in done), done

    v_reports = cli.get('/api/v3/reports', params={'athlete_id': ath['id'], 'version_id': vid}).json()['reports']
    own = [r for r in v_reports if not r.get('reference')]
    assert own and all(r['version_id'] == vid for r in own)
    ev = cli.get(f'/api/v3/reports/{own[0]["report_id"]}/evidence').json()
    row = next(r for r in ev['evidence'] if r['metric_id'] == 'vo2.peak_ml_kg_min')
    assert row['flag'] == 'within_range_lower' and row['baseline'] == pytest.approx(60.0)
    assert not any(r['metric_id'] == 'hr.peak_bpm' for r in ev['evidence']) and ev['version']['name'] == 'Percent rule'
    assert 'Atlas version: Percent rule' in cli.get(f'/api/v3/reports/{own[0]["report_id"]}/html').text

    std_reports = cli.get('/api/v3/reports', params={'athlete_id': ath['id']}).json()['reports']
    assert all(r.get('version_id') is None for r in std_reports)
    assert cli.get(f'/api/v3/reports/{std_rid}/evidence').json()['evidence'] == std_before['evidence']

    # Reports chatbot: Claude is faked; the context it gets is the engine's recomputed statistics + the catalogue
    from backend import ai_analysis
    seen = {}

    def fake(system, messages, schema, max_tokens=16000):
        seen['ctx'] = json.loads(system[1]['text'].split('\n', 1)[1])
        return {'model': 'fake', 'data': {
            'reply': 'VO2 peak 53 vs 60 is within 15 % under this version [ref:bassett2000].',
            'requirements': ['A lactate test file to judge threshold changes.'], 'coach_questions': ['q'],
            'options': [{'category': c, 'label': c, 'prompt': c} for c in reports_chat.CATEGORIES],
            'proposal': {'make': True, 'name': 'MAD', 'description': 'robust', 'settings_json': '{"all": {"spread": "mad"}}'}}}
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake)
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    r = cli.post(f'/api/v3/versions/{vid}/chat', params={'athlete_id': ath['id']}, json={})
    assert r.status_code == 202, r.text
    chat = wait(cli, f'/api/v3/versions/{vid}/chat', done=('idle', 'failed'))
    assert chat['status'] == 'idle', chat
    ans = chat['turns'][1]
    assert chat['turns'][0]['text'] == reports_chat.START
    assert ans['proposal']['settings'] == {'all': {'spread': 'mad'}} and ans['proposal']['problems'] == []
    assert ans['numeric_warnings'] == [] and ans['research'] and 'doi.org' in ans['reply_html']
    ctx = seen['ctx']
    assert ctx['version']['name'] == 'Percent rule' and 'P01' in ctx['comparisons_by_pipeline']
    assert any(m['name'] == 'P01/vo2max/vo2.peak_ml_kg_min' for m in ctx['catalogue']['metrics'])
    assert chat['turns'][0]['athlete'] == 'Athlete 014'
    # a new conversation is a new version: auto-named, Standard settings, its own empty chat
    conv = cli.post('/api/v3/versions', json={}).json()
    assert conv['name'].startswith('Conversation ') and conv['settings'] == {}
    assert cli.get(f'/api/v3/versions/{conv["id"]}/chat').json()['turns'] == []
    upd = cli.put(f'/api/v3/versions/{conv["id"]}', json={'name': '', 'settings': {'all': {'window': 2}}}).json()
    assert upd['name'] == conv['name'] and upd['settings'] == {'all': {'window': 2}}

    gone = cli.delete(f'/api/v3/versions/{vid}').json()
    assert gone['removed_reports'] >= 1
    assert cli.get(f'/api/v3/versions/{vid}/chat').status_code == 404
    assert cli.get(f'/api/v3/reports/{std_rid}/evidence').status_code == 200


def test_every_team_and_athlete_carries_over_into_every_version(cli, monkeypatch):
    """Owner 2026-12-12 23:20Z: on the stats chat, every team with all its athletes carries over into each version."""
    t1, a1, _ = _setup(cli)                         # team 1: athlete with SYNTHETIC CPET reports
    t2, a2, _ = _setup(cli)                         # team 2: another athlete with reports
    a3 = cli.post('/api/v3/athletes', json={'team_id': t2['id'], 'name': 'New athlete, no reports'}).json()
    t3 = cli.post('/api/v3/teams', json={'name': 'Empty team'}).json()
    for a in (a1, a2):
        job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': a['id'], 'pipeline_id': 'P01',
                                             'module_id': 'vo2max', 'params': {'averaging_s': '30'}}).json()
        assert wait(cli, f'/api/v3/jobs/{job["id"]}')['status'] == 'completed'
    std = cli.get('/api/v3/reports', params={'include_files': True}).json()
    conv = cli.post('/api/v3/versions', json={'settings': {'pipelines': {'P01': {'change_rule': 'pct', 'pct_threshold': 15}}}}).json()
    vid = conv['id']
    run = cli.post(f'/api/v3/versions/{vid}/run', json={}).json()
    assert run['failed'] == [] and {j['title'] for j in run['jobs']} and len(run['jobs']) == 2
    for j in run['jobs']:
        assert wait(cli, f'/api/v3/jobs/{j["job_id"]}')['status'] == 'completed'

    ver = cli.get('/api/v3/reports', params={'include_files': True, 'version_id': vid}).json()
    assert {t['id'] for t in ver['teams']} == {t1['id'], t2['id'], t3['id']}
    assert {a['id'] for a in ver['athletes']} == {a1['id'], a2['id'], a3['id']}
    top = [r for r in ver['reports'] if not r.get('parent_id') and not r.get('reference')]
    assert {r['athlete_id'] for r in top} == {a1['id'], a2['id']} and all(r['version_id'] == vid for r in top)
    kids = [r for r in ver['reports'] if r.get('parent_id') and not r.get('reference')]
    assert len(kids) == len([r for r in std['reports'] if r.get('parent_id') and not r.get('reference')]) == 8
    assert {k['parent_id'] for k in kids} == {r['report_id'] for r in top}     # file reports filed under the version's report
    assert len(ver['reports']) == len(std['reports'])

    # whole-team preview and chat: every athlete of the team, side by side
    prev = cli.post('/api/v3/versions/preview', json={'team_id': t2['id'], 'settings': {'all': {'threshold_sd': 4}}}).json()
    assert prev['compared'] > 0 and all(r['athlete'] == 'Athlete 014' for r in prev['changed'])
    from backend import ai_analysis
    seen = {}

    def fake(system, messages, schema, max_tokens=16000):
        seen['ctx'] = json.loads(system[1]['text'].split('\n', 1)[1])
        return {'model': 'fake', 'data': {'reply': 'Team view.', 'requirements': [], 'coach_questions': [], 'options': [],
                                          'proposal': {'make': False, 'name': '', 'description': '', 'settings_json': ''}}}
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake)
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    assert cli.post(f'/api/v3/versions/{vid}/chat', params={'team_id': t2['id']}, json={}).status_code == 202
    assert wait(cli, f'/api/v3/versions/{vid}/chat', done=('idle', 'failed'))['status'] == 'idle'
    team_block = {x['athlete']: x for x in seen['ctx']['team_athletes']}
    assert set(team_block) == {'Athlete 014', 'New athlete, no reports'}
    assert team_block['Athlete 014']['has_reports'] and not team_block['New athlete, no reports']['has_reports']
    assert cli.post(f'/api/v3/versions/{vid}/chat', params={'team_id': t3['id']}, json={'message': 'x'}).status_code == 422

    # a new Standard comparison is rebuilt in the saved version without pressing Apply again
    before = {r['report_id'] for r in cli.get('/api/v3/reports', params={'version_id': vid}).json()['reports']}
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': a1['id'], 'pipeline_id': 'P01',
                                         'module_id': 'vo2max', 'params': {'averaging_s': '15'}}).json()
    assert wait(cli, f'/api/v3/jobs/{job["id"]}')['status'] == 'completed'
    for _ in range(200):
        jobs = cli.get('/api/v3/jobs').json()
        jobs = jobs['jobs'] if isinstance(jobs, dict) else jobs
        if not any(j['status'] in ('queued', 'running', 'generating_report') for j in jobs):
            break
        import time
        time.sleep(0.05)
    after = [r for r in cli.get('/api/v3/reports', params={'version_id': vid}).json()['reports']
             if r['athlete_id'] == a1['id'] and not r.get('reference') and not r.get('parent_id')]
    assert after and all(r['version_id'] == vid for r in after)
    # same inputs give the same version report (deduplicated), so check that a version job really ran
    synced = [cli.get(f'/api/v3/jobs/{j["id"]}').json() for j in jobs if j['created_at'] >= cli.get(f'/api/v3/jobs/{job["id"]}').json()['created_at'] and j['id'] != job['id']]
    assert any((j.get('plan') or {}).get('version', {}).get('id') == vid and j['status'] == 'completed' for j in synced), synced
