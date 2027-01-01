"""P06 (mood, motivation and stress check-in, skin conductance) was removed by the owner on 2027-01-01. What was stored
before stays stored, and nothing in the app shows it, counts it, adds to it or sends it to the AI. SYNTHETIC data only."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

from backend.atlas import adapters, evidence, registry, viz
from backend.atlas.connectors import athlete_folder, athlete_form, catalog, demo
from test_atlas_api import cli, wait  # noqa: F401
from test_biosignals import _run, _shelf
from test_connector_autosync import _demo_env, connect  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def con():
    db = sqlite3.connect(sys.modules['backend.app'].DB_PATH)
    db.row_factory = sqlite3.Row
    return db


@pytest.fixture()
def old(cli):  # noqa: F811
    """An athlete with P03 data, and a whole second set (shelves, files, job, reports, baselines, inbox file, filing, check-in
    link) that was saved under P06 before the removal: made through the real flow as P01 PPG, then relabelled."""
    team = cli.post('/api/v3/teams', json={'name': 'Old data (SYNTHETIC)'}).json()['id']
    a = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'SYNTHETIC Earlier'}).json()
    for k in 'ABC':
        _shelf(cli, a, 'P01', 'ppg', 'baseline', f'ppg_{k}', 'morning_rest_seated_5min')
        _shelf(cli, a, 'P03', 'emg', 'baseline', f'emg_{k}', 'vastus_lateralis_squat')
    gone = _shelf(cli, a, 'P01', 'ppg', 'testing', 'ppg_D', 'morning_rest_seated_5min')['id']
    _shelf(cli, a, 'P03', 'emg', 'testing', 'emg_D', 'vastus_lateralis_squat')
    rid, _ = _run(cli, a, 'P01', 'ppg')
    kept, _ = _run(cli, a, 'P03', 'emg')
    with con() as db:
        for table in ('atlas_shelves', 'atlas_jobs', 'atlas_reports', 'atlas_baselines'):
            db.execute(f"UPDATE {table} SET pipeline_id='P06', module_id='eda' WHERE pipeline_id='P01'")
        db.execute("INSERT INTO atlas_checkin_requests(id,token,athlete_id,pipeline_id,module_id,role,protocol,email,created_at,expires_at,status) "
                   "VALUES('c1',?,?,'P06','checkin','baseline','atlas_checkin_v1','a@example.org','2026-12-30T00:00:00+00:00','2999-01-01T00:00:00+00:00','sent')",
                   ('t' * 43, a['id']))
        db.execute("INSERT INTO athlete_inbox(id,athlete_id,pipeline_id,module_id,kind,filename,stored_name,size,received_at,expires_at) "
                   "VALUES('i1',?,'P06','eda','file','SYNTHETIC_eda.csv','i1',1,'2026-12-30T00:00:00+00:00','2999-01-01T00:00:00+00:00')", (a['id'],))
    return cli, a, {'report': rid, 'kept': kept, 'shelf': gone}


def stored(aid):
    with con() as db:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE pipeline_id='P06' AND {'athlete_id=?' if t != 'atlas_jobs' else 'target_id=?'}", (aid,)).fetchone()[0]
                for t in ('atlas_shelves', 'atlas_jobs', 'atlas_reports', 'atlas_baselines', 'atlas_checkin_requests', 'athlete_inbox')}


def test_the_number_is_gone_everywhere_it_was_listed():
    assert registry.RETIRED == {'P06'}
    assert [p['id'] for p in registry.PIPELINES] == ['P01', 'P02', 'P03', 'P04', 'P05', 'P07', 'P08', 'P09', 'P10', 'P11']
    assert registry.module('P06', 'checkin') is None and adapters.get('P06', 'checkin') is None and adapters.get('P06', 'eda') is None
    for names in (athlete_folder.PARTS, catalog.CATALOG, viz.ORDER, evidence.SECTION_ORDER, [s['key'] for s in athlete_form.sections(None)]):
        assert not [n for n in names if str(n).startswith('P06')]
    assert not [m for p in registry.PROVIDERS.values() for m in p.get('modules', []) if m.startswith('P06')]
    for f in ('v2/atlas.js', 'Index.html'):
        text = (ROOT / f).read_text()
        assert '/v3/checkins' not in text and 'sendCheckin' not in text and 'mental health' not in text.lower()


def test_stored_data_stays_and_is_not_shown(old):
    cli, a, ids = old
    aid, before = a['id'], stored(a['id'])
    assert before['atlas_shelves'] == 4 and before['atlas_reports'] >= 2 and before['atlas_jobs'] == 1 and before['atlas_baselines'] > 0
    get = lambda url: cli.get(url).json()
    assert 'P06' not in [p['id'] for p in get('/api/v3/pipelines')['pipelines']]
    for url in ('/api/v3/directory', f'/api/v3/shelves?athlete_id={aid}', '/api/v3/jobs', '/api/v3/reports', f'/api/v3/reports?athlete_id={aid}',
                f'/api/v3/body3d/athletes/{aid}', f'/api/v3/viz/athletes/{aid}', '/api/v3/connectors/new',
                f'/api/v3/connectors/athletes/{aid}/new', f'/api/v3/connectors/athletes/{aid}/inbox'):
        r = cli.get(url)
        assert r.status_code == 200, (url, r.text[:200])
        assert 'P06' not in r.text and ids['report'] not in r.text and ids['shelf'] not in r.text, url
    assert get('/api/v3/reports?pipeline_id=P06')['reports'] == [] and ids['kept'] in cli.get('/api/v3/reports').text
    for tail in ('', '/html', '/evidence'):
        assert cli.get(f'/api/v3/reports/{ids["report"]}{tail}').status_code == 404
        assert cli.get(f'/api/v3/reports/{ids["kept"]}{tail}').status_code == 200
    pkg = cli.post('/api/v3/ai/preview', json={'items': [{'kind': 'athlete', 'id': aid}]}).json()['packages'][0]
    assert 'P06' not in json.dumps(pkg) and ids['report'] not in json.dumps(pkg) and ids['kept'] in json.dumps(pkg)
    assert stored(aid) == before                                                # looking at everything removed nothing


def test_only_old_p06_data_leaves_nothing_for_the_ai(old):
    cli, a, ids = old
    assert cli.delete(f'/api/v3/reports/{ids["kept"]}').status_code == 200
    assert cli.post('/api/v3/ai/preview', json={'items': [{'kind': 'athlete', 'id': a['id']}]}).status_code == 422


def test_nothing_new_can_be_added(old):
    cli, a, _ = old
    before = stored(a['id'])
    for m in ('checkin', 'eda'):
        assert cli.post('/api/v3/shelves', json={'athlete_id': a['id'], 'pipeline_id': 'P06', 'module_id': m, 'role': 'baseline', 'protocol': 'x'}).status_code in (404, 422)
        assert cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': a['id'], 'pipeline_id': 'P06', 'module_id': m, 'params': {}}).status_code in (404, 422)
        assert cli.post(f'/api/v3/connectors/athletes/{a["id"]}/instructions',
                        json={'items': [{'pipeline_id': 'P06', 'module_id': m, 'baselines': 2}], 'note': ''}).status_code == 422
    assert cli.post('/api/v3/checkins', json={'athlete_id': a['id'], 'role': 'baseline', 'email': 'a@example.org'}).status_code in (404, 405)
    assert stored(a['id']) == before


def test_a_link_that_was_already_sent_says_so_and_stores_nothing(old):
    cli, a, _ = old
    before = stored(a['id'])
    for r in (cli.get('/checkin/' + 't' * 43), cli.post('/checkin/' + 't' * 43, data={'who5_1': '5', 'open_workload': 'x'}), cli.get('/checkin/unknown')):
        assert r.status_code == 410 and 'no longer uses this check-in' in r.text and '<form' not in r.text and '<script' not in r.text
        assert "default-src 'none'" in r.headers['content-security-policy'] and r.headers['cache-control'] == 'no-store'
    with con() as db:
        assert db.execute('SELECT status, answered_at FROM atlas_checkin_requests').fetchone()[:] == ('sent', None)
    assert stored(a['id']) == before


def test_an_old_plan_keeps_its_other_parts(old):
    cli, a, _ = old
    aid = a['id']
    out = cli.post(f'/api/v3/connectors/athletes/{aid}/instructions', json={'items': [{'pipeline_id': 'P04', 'module_id': 'strength', 'baselines': 2}], 'note': ''}).json()
    path = out['link'][out['link'].index('/drop/'):]
    with con() as db:
        plan = json.loads(db.execute('SELECT plan FROM athlete_instructions').fetchone()[0])
        db.execute('UPDATE athlete_instructions SET plan=?', (json.dumps(plan + [{**plan[0], 'pipeline_id': 'P06', 'module_id': 'checkin', 'name': 'Mood'}]),))
        body = db.execute('SELECT body FROM athlete_messages').fetchone()[0] + '\n- P06 Mood / motivation / stress check-in: 2 baseline check-ins'
        db.execute('UPDATE athlete_messages SET body=?', (body,))                # the message the coach sent then asked for it too
    for url in (path, path + '/form'):
        page = cli.get(url)
        assert page.status_code == 200 and 'P04' in page.text and 'P06' not in page.text and 'Mood' not in page.text
    shown = cli.get(f'/api/v3/connectors/athletes/{aid}/messages').json()['messages'][0]['body']
    assert '- P04 Strength' in shown and 'P06' not in shown
    with con() as db:
        assert db.execute('SELECT body FROM athlete_messages').fetchone()[0] == body            # stored as it was sent
    r = cli.get(path + '/checkin', follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'] == path
    with con() as db:                                                           # a plan that asked for nothing else
        db.execute('UPDATE athlete_instructions SET plan=?', (json.dumps([{**plan[0], 'pipeline_id': 'P06', 'module_id': 'checkin', 'name': 'Mood'}]),))
    assert cli.get(path).status_code == 200 and 'P06' not in cli.get(path).text and cli.get(path + '/form').status_code == 200


def test_a_skin_conductance_file_from_dropbox_is_refused_with_the_reason(old, monkeypatch):
    cli, a, _ = old
    link = cli.post(f'/api/v3/connectors/athletes/{a["id"]}/instructions', json={'items': [{'pipeline_id': 'P04', 'module_id': 'strength', 'baselines': 2}], 'note': ''}).json()['link']
    drop, before = link[link.index('/drop/'):], stored(a['id'])
    csv = b'1764590400.000000\n4.000000\n' + b'2.1\n' * 400
    monkeypatch.setattr(demo, 'dropbox_files', lambda today=None: [{'.tag': 'file', 'id': 'id:SYNTHETIC-eda', 'name': 'EDA.csv', 'content_hash': 'h', '_bytes': csv,
                                                                    'client_modified': '2026-12-30T08:00:00Z', '_day': '2026-12-30'}])
    connect(cli, drop, 'dropbox')
    with con() as db:
        note = db.execute("SELECT COALESCE(last_sync_note,'') || COALESCE(last_error,'') FROM connector_accounts WHERE provider='dropbox'").fetchone()[0]
    assert 'does not use these, so it was not kept' in note
    assert stored(a['id']) == before


def test_an_older_ai_report_is_read_without_its_check_in_chapter():
    dev = {'metric_id': 'who5.pct', 'label': 'WHO-5', 'z': -4, 'flag': 'below_personal_range', 'report_id': 'r6'}
    keep = {'metric_id': 'hrv.rmssd_ms', 'label': 'RMSSD', 'z': -4, 'flag': 'below_personal_range', 'report_id': 'r1'}
    pkg = {'sections': [{'pipeline_id': 'P01', 'deviations': [keep], 'reports': [{'report_id': 'r1'}]},
                        {'pipeline_id': 'P06', 'deviations': [dev], 'reports': [{'report_id': 'r6'}]}],
           'reports': ['r1', 'r6'], 'missing_pipelines': ['P02'], 'counts': {'deviations': 2, 'within_range': 0, 'descriptive': 0}}
    md = '## P01 Physiological\nHeart text.\n## P06 Psychological & behavioral\nMood text.\n### More\nx\n## P07 Nutrition & metabolic\nFood text.\n'
    new, text = evidence.without_retired(pkg, md)
    assert [s['pipeline_id'] for s in new['sections']] == ['P01'] and new['reports'] == ['r1'] and new['counts']['deviations'] == 1
    assert 'who5' not in json.dumps(new) and text == '## P01 Physiological\nHeart text.\n## P07 Nutrition & metabolic\nFood text.\n'
    assert len(pkg['sections']) == 2                                            # the stored package is not changed
    assert evidence.without_retired(new, text) == (new, text)


def test_a_version_saved_with_p06_settings_still_saves(cli):  # noqa: F811
    r = cli.post('/api/v3/versions', json={'name': 'old', 'settings': {'pipelines': {'P06': {'threshold_sd': 2.5}, 'P01': {'threshold_sd': 2.5}},
                                                                       'modules': {'P06/checkin': {'threshold_sd': 2.5}}}})
    assert r.status_code in (200, 201), r.text
    assert 'P06' not in r.text and 'P01' in r.text


def test_deleting_the_athlete_still_deletes_it(old):
    cli, a, ids = old
    folder = next(Path(sys.modules['backend.app'].DB_PATH).parent.rglob(ids['shelf']))
    assert folder.is_dir() and any(folder.iterdir())                            # the files themselves were kept too
    assert cli.delete(f'/api/v3/athletes/{a["id"]}').status_code == 200
    left = stored(a['id'])
    assert not any(left.values()), left
    assert not folder.exists()
