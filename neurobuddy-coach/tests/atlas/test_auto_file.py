"""Automatic filing (owner 2026-12-11 06:06Z): files the athlete sends are filed, run and sent to the AI with no Import
press. Same routes as the coach's Import button. SYNTHETIC files only."""
from pathlib import Path

import pytest

from backend.atlas.connectors import auto_file
from test_any_file import ath, send, FX  # noqa: F401
from test_atlas_api import cli  # noqa: F401


def shelves(c, aid, pid, mid):
    d = c.get('/api/v3/directory', params={'pipeline_id': pid}).json()
    a = next(x for t in d['teams'] for x in t['athletes'] if x['id'] == aid)
    return [s for s in a['shelves'] if s['module_id'] == mid]


def test_athlete_files_are_filed_and_run_without_import(ath):  # noqa: F811
    c, aid, path = ath
    for f in ('lactate_cycle_A.csv', 'lactate_cycle_B.csv', 'lactate_cycle_C.csv'):
        assert send(c, path, f, (FX / 'lactate' / f).read_bytes()).status_code == 201
    assert shelves(c, aid, 'P01', 'lactate') == []            # the switch is off in tests: nothing filed by itself
    log = auto_file.AutoFiler(c, wait_s=0.2, max_wait_s=120).process(aid)
    assert not log['errors'], log
    sh = shelves(c, aid, 'P01', 'lactate')
    assert sorted(s['role'] for s in sh) == ['baseline', 'baseline', 'testing']
    assert any(r.startswith('P01 Lactate') for r in log['runs']), log
    # filed once: a second pass finds nothing new and files nothing again
    again = auto_file.AutoFiler(c, wait_s=0.2).process(aid)
    assert again['filed'] == [] and len(shelves(c, aid, 'P01', 'lactate')) == 3
    assert c.get(f'/api/v3/connectors/athletes/{aid}/new').json()['total'] == 0


def test_one_baseline_is_filed_but_not_run(ath):  # noqa: F811
    c, aid, path = ath
    send(c, path, 'lactate_cycle_A.csv', (FX / 'lactate' / 'lactate_cycle_A.csv').read_bytes())
    log = auto_file.AutoFiler(c, wait_s=0.2).process(aid)
    assert len(log['filed']) == 1 and log['runs'] == [] and log['ai'] is None
    assert log['not_run'] and 'P01' in log['not_run'][0]


def test_scheduler_logs_a_pass_and_the_route(ath, monkeypatch):  # noqa: F811
    c, aid, path = ath
    monkeypatch.setenv('ATLAS_AUTO_FILE', '1')
    saved = []
    s = auto_file.Scheduler(lambda: auto_file.AutoFiler(c, wait_s=0.2), lambda *a: saved.append(a), inline=True)
    send(c, path, 'lactate_cycle_A.csv', (FX / 'lactate' / 'lactate_cycle_A.csv').read_bytes())
    s.schedule(aid)
    assert len(saved) == 1 and saved[0][1] == aid
    monkeypatch.setenv('ATLAS_AUTO_FILE', '0')
    s.schedule(aid)
    assert len(saved) == 1                                      # off: nothing runs
    assert c.get(f'/api/v3/connectors/athletes/{aid}/auto-log').json() == {'enabled': False, 'passes': []}
    assert c.post(f'/api/v3/connectors/athletes/{aid}/auto-file').status_code == 409


def test_connected_concept2_sessions_are_filed_and_run(cli, monkeypatch):  # noqa: F811
    import base64
    from test_connector_autosync import connect
    monkeypatch.setenv('ATLAS_CONNECTORS_DEMO', '1')
    monkeypatch.setenv('ATLAS_CONNECTOR_KEY', base64.b64encode(b'k' * 32).decode())
    team = cli.post('/api/v3/teams', json={'name': 'Auto apps (SYNTHETIC)'}).json()['id']
    aid = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Rower'}).json()['id']
    link = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [
        {'pipeline_id': 'P11', 'module_id': 'event', 'baselines': 2}], 'note': ''}).json()['link']
    connect(cli, link[link.index('/drop/'):], 'concept2')   # first check brings SYNTHETIC rows from the last 30 days
    log = auto_file.AutoFiler(cli, wait_s=0.2, max_wait_s=120).process(aid)
    assert not log['errors'], log
    assert any('P11' in f and 'baseline sessions and the test' in f for f in log['filed']), log
    sh = shelves(cli, aid, 'P11', 'event')
    assert sorted(s['role'] for s in sh) == ['baseline', 'baseline', 'testing']
    assert any(r.startswith('P11') for r in log['runs']), log
