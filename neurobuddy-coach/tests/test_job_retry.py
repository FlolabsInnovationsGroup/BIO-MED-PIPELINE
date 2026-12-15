"""EEG Retry repeats a shelf-runner job with its own settings (Test Team, 50 Hz mains, artifact mode)."""
from __future__ import annotations
import importlib
import json
import sys

from fastapi.testclient import TestClient

from tests.test_shelf_workflow import await_job


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv('NEUROBUDDY_DATA_DIR', str(tmp_path / 'storage'))
    sys.modules.pop('backend.app', None)
    backend = importlib.import_module('backend.app')
    return backend, TestClient(backend.app)


def test_retry_of_a_failed_team_job_reruns_it_with_the_same_settings(tmp_path, monkeypatch):
    backend, client = _client(tmp_path, monkeypatch)
    team = client.post('/api/v2/shelf-teams', json={'name': 'Rowers'}).json()
    client.post(f'/api/v2/shelf-teams/{team["id"]}/athletes?task_type=unspecified', json={'name': 'Ann'})
    body = {'mode': 'team', 'target_id': team['id'], 'task_type': 'unspecified',
            'artifact_mode': 'experimental', 'mains_frequency_hz': 50}
    first = client.post('/api/v2/shelf-jobs', json=body).json()
    assert await_job(client, first['id'])['status'] == 'failed'          # no athlete has EEG yet

    again = client.post(f'/api/v2/jobs/{first["id"]}/retry')
    assert again.status_code == 202, again.text                          # used to answer 400 for team jobs
    assert again.json()['mode'] == 'team' and again.json()['id'] != first['id']
    with backend.database() as db:
        saved = json.loads(db.execute('SELECT request FROM jobs WHERE id=?', (again.json()['id'],)).fetchone()[0])
    assert saved['mains_frequency_hz'] == 50 and saved['artifact_mode'] == 'experimental'
    assert saved['task_type'] == 'unspecified'
    await_job(client, again.json()['id'])


def test_retry_of_an_older_job_without_saved_settings_keeps_the_original_runner(tmp_path, monkeypatch):
    backend, client = _client(tmp_path, monkeypatch)
    team = client.post('/api/v2/shelf-teams', json={'name': 'Old'}).json()
    athlete = client.post(f'/api/v2/shelf-teams/{team["id"]}/athletes?task_type=unspecified', json={'name': 'Bo'}).json()
    with backend.database() as db:
        db.execute("INSERT INTO jobs(id,mode,target_id,test_recording_id,created_at,updated_at,status,error,result,"
                   "result_dir,team_id,athlete_id) VALUES('old-job','athlete',?,NULL,'t','t','failed','x',NULL,"
                   "'old-job',?,?)", (athlete['id'], team['id'], athlete['id']))
    r = client.post('/api/v2/jobs/old-job/retry')
    assert r.status_code == 202, r.text
    with backend.database() as db:
        row = db.execute('SELECT mode, request FROM jobs WHERE id=?', (r.json()['id'],)).fetchone()
    assert row['mode'] == 'athlete' and row['request'] is None             # created by the /api/v2/jobs runner
    await_job(client, r.json()['id'])
