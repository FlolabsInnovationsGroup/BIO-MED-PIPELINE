"""Privacy choices (2026-12-24): leave one athlete out of AI, what the consent screens say, unused face scans deleted after
12 months, Withings/Oura kept out of every AI route. SYNTHETIC data; Claude is always faked."""
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

import pytest

from backend import ai_analysis
from backend.atlas import privacy
from backend.atlas.connectors import face_lock, pages
from backend.atlas.connectors.registry import PROVIDERS
from test_atlas_api import cli, wait  # noqa: F401
from test_biosignals import _athlete, _run, _shelf
from test_connector_autosync import _demo_env, ath, connect  # noqa: F401
from test_face_lock import ANN, ANN2, lk  # noqa: F401
from test_vo2 import _setup


def con():
    c = sqlite3.connect(next(Path(os.environ['NEUROBUDDY_DATA_DIR']).rglob('coach.sqlite3')))
    c.row_factory = sqlite3.Row
    return c


def coach(c, aid, off):
    return c.put(f'/api/v3/athletes/{aid}/privacy', json={'ai_off': off})


@pytest.fixture()
def ai(monkeypatch):
    """A configured AI whose every call is recorded; nothing leaves the machine."""
    sent = []
    cfg = dict(ai_analysis.settings(), provider='anthropic', api_key='test-key')
    monkeypatch.setattr(ai_analysis, 'settings', lambda: cfg)

    def stop(*a, **k):
        sent.append(a)
        raise ai_analysis.AIRequestFailed('fake AI: recorded only')
    for f in ('call_anthropic', 'call_anthropic_json', 'call_api'):
        monkeypatch.setattr(ai_analysis, f, stop)
    return sent


# ------------------------------------------------------------------ the switch
def test_athlete_switches_ai_off_and_only_the_athlete_can_switch_it_on(ath):  # noqa: F811
    c, aid, drop = ath
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json() == {'ai_off': False, 'set_by': None, 'updated_at': None, 'held': None}
    page = c.get(drop).text
    assert 'Your privacy choices' in page and 'Leave me out of AI' in page and privacy.POLICY_URL in page
    r = c.post(f'{drop}/privacy', data={'ai': 'off'}, follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'].endswith('#privacy')
    assert 'AI is off for you.' in c.get(drop).text
    s = c.get(f'/api/v3/athletes/{aid}/privacy').json()
    assert s['ai_off'] is True and s['set_by'] == 'athlete'
    assert coach(c, aid, False).status_code == 409                       # the coach cannot undo it
    assert coach(c, aid, True).json()['set_by'] == 'athlete'             # and cannot take it over to undo it later
    assert c.post(f'{drop}/privacy', data={'ai': 'maybe'}).status_code == 422
    c.post(f'{drop}/privacy', data={'ai': 'on'})
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is False


def test_coach_can_switch_it_both_ways_and_the_row_goes_with_the_athlete(ath):  # noqa: F811
    c, aid, drop = ath
    assert coach(c, aid, True).json()['set_by'] == 'coach' and 'Your coach switched it off' in c.get(drop).text
    assert coach(c, aid, False).json()['ai_off'] is False
    coach(c, aid, True)
    assert c.put('/api/v3/athletes/' + '0' * 36 + '/privacy', json={'ai_off': True}).status_code == 404
    assert c.delete(f'/api/v3/athletes/{aid}').status_code == 200
    with con() as db:
        assert db.execute('SELECT COUNT(*) FROM athlete_privacy').fetchone()[0] == 0


def test_the_switch_needs_the_face_scan_when_the_lock_is_on(lk):  # noqa: F811
    c, aid, path = lk
    c.post(path + '/face/enrol', json={'descriptors': [ANN, ANN2, ANN], 'consent': True})
    c.cookies.clear()
    c.post(path + '/privacy', data={'ai': 'off'})
    assert c.get(f'/api/v3/athletes/{aid}/privacy').json()['ai_off'] is False


# ------------------------------------------------------------------ every AI route
def test_no_ai_route_sends_anything_about_a_left_out_athlete(cli, ai):  # noqa: F811
    a = _athlete(cli)
    aid, team = a['id'], a['team_id']
    for k in 'ABC':
        _shelf(cli, a, 'P01', 'ppg', 'baseline', f'ppg_{k}', 'morning_rest_seated_5min')
    _shelf(cli, a, 'P01', 'ppg', 'testing', 'ppg_D', 'morning_rest_seated_5min')
    _run(cli, a, 'P01', 'ppg')
    scope = {'items': [{'kind': 'athlete', 'id': aid}]}
    assert cli.post('/api/v3/ai/preview', json=scope).status_code == 200          # allowed before
    assert coach(cli, aid, True).status_code == 200
    ai.clear()

    for url in ('/api/v3/ai/preview', '/api/v3/ai/jobs'):
        r = cli.post(url, json=scope)
        assert r.status_code == 422 and privacy.AI_OFF in r.text
    assert cli.post('/api/v3/ai/jobs', json={'items': [{'kind': 'team', 'id': team}]}).status_code == 422
    assert cli.post(f'/api/v3/ai/auto/{aid}').json()['status'] == 'ai_off'
    out = cli.post('/api/v3/ai/auto-all').json()
    assert aid in out['ai_off'] and aid not in out['athletes']
    assert cli.post(f'/api/v3/schedules/{aid}/generate', json={}).status_code == 409
    assert cli.post(f'/api/v3/body3d/athletes/{aid}/site/heart/explain').status_code == 409
    assert cli.post(f'/api/v3/body3d/athletes/{aid}/story/explain').status_code == 409
    assert cli.post(f'/api/v3/health/athletes/{aid}/explain', json={'metric_id': 'ferritin'}).status_code == 409
    v = cli.post('/api/v3/versions', json={'name': 'v', 'settings': {}}).json()['id']
    assert cli.post(f'/api/v3/versions/{v}/chat', params={'athlete_id': aid}, json={}).status_code == 409
    assert cli.post(f'/api/v3/versions/{v}/chat', params={'team_id': team}, json={}).status_code == 422
    assert cli.post('/api/v2/ai-analysis/subject', json={'type': 'athlete', 'id': aid}).status_code == 409
    assert cli.post('/api/v2/ai-analysis/subject', json={'type': 'team', 'id': team}).status_code == 409
    assert ai == []

    coach(cli, aid, False)                                                        # and it all works again
    assert cli.post('/api/v3/ai/preview', json=scope).status_code == 200


def test_coach_chat_about_an_older_ai_report_stops(cli, monkeypatch):  # noqa: F811
    _, a, _ = _setup(cli)
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': a['id'], 'pipeline_id': 'P01', 'module_id': 'vo2max',
                                         'params': {'averaging_s': '30'}}).json()
    wait(cli, f'/api/v3/jobs/{job["id"]}')
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    monkeypatch.setattr(ai_analysis, 'call_api', lambda p: {'analysis_markdown': '## P01 Physiological\nok', 'model': 'fake'})
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', lambda *x, **k: (_ for _ in ()).throw(ai_analysis.AIRequestFailed('fake')))
    run = cli.post('/api/v3/ai/jobs', json={'items': [{'kind': 'athlete', 'id': a['id']}]}).json()
    done = wait(cli, f'/api/v3/ai/jobs/{run["id"]}')
    assert done['status'] == 'completed', done
    rid = next(r['report_id'] for r in cli.get('/api/v3/reports').json()['reports'] if r['pipeline_id'] == 'P10')
    coach(cli, a['id'], True)
    assert cli.post(f'/api/v3/ai/chat/{rid}', json={'message': 'How is the VO2?'}).status_code == 409
    assert cli.post(f'/api/v3/ai/protocol/{rid}').status_code == 409
    assert cli.get(f'/api/v3/reports/{rid}/html').status_code == 200             # the report written before stays


def test_team_stats_chat_leaves_the_athlete_out_and_forgets_earlier_answers(cli, monkeypatch):  # noqa: F811
    team, a, _ = _setup(cli)
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': a['id'], 'pipeline_id': 'P01', 'module_id': 'vo2max',
                                         'params': {'averaging_s': '30'}}).json()
    wait(cli, f'/api/v3/jobs/{job["id"]}')
    b = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'Second Runner'}).json()
    for fx, role in (('cpet_A', 'baseline'), ('cpet_B', 'baseline'), ('cpet_D', 'testing')):
        s = cli.post('/api/v3/shelves', json={'athlete_id': b['id'], 'pipeline_id': 'P01', 'module_id': 'vo2max', 'role': role,
                                              'protocol': 'ramp_cycle', 'label': fx}).json()
        cli.post(f'/api/v3/shelves/{s["id"]}/fixture', json={'fixture_id': fx})
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': b['id'], 'pipeline_id': 'P01', 'module_id': 'vo2max',
                                         'params': {'averaging_s': '30'}}).json()
    wait(cli, f'/api/v3/jobs/{job["id"]}')
    seen = []

    def fake(system, messages, schema, **k):
        seen.append((json.dumps(system), json.dumps(messages)))
        return {'model': 'fake', 'data': {'reply': 'EARLIER ANSWER', 'requirements': [], 'coach_questions': [], 'options': [],
                                          'proposal': {'make': False, 'name': '', 'description': '', 'steers': []}}}
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake)
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    v = cli.post('/api/v3/versions', json={'name': 'v', 'settings': {}}).json()['id']

    def ask(message, **who):
        assert cli.post(f'/api/v3/versions/{v}/chat', params=who, json={'message': message}).status_code == 202
        assert wait(cli, f'/api/v3/versions/{v}/chat', done=('idle', 'failed'))['status'] == 'idle'
    ask('', team_id=team['id'])
    ask('QUESTION ABOUT THE FIRST', athlete_id=a['id'])
    assert 'Athlete 014' in seen[0][0] and 'Second Runner' in seen[0][0]
    coach(cli, a['id'], True)
    ask('And now?', team_id=team['id'])
    system, messages = seen[-1]
    assert 'Athlete 014' not in system and 'Second Runner' in system
    assert 'And now?' in messages and 'EARLIER ANSWER' not in messages and 'QUESTION ABOUT THE FIRST' not in messages


def test_an_answer_already_queued_is_not_sent(cli, monkeypatch):  # noqa: F811
    """The athlete switches AI off while a schedule is waiting for its turn."""
    a = _athlete(cli)
    sent = []
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', lambda *x, **k: sent.append(x))
    state = {'n': 0}

    def flip(db, athlete_id, _real=privacy.ai_off):
        state['n'] += 1
        return state['n'] > 1                                     # the request passes, the background answer does not
    monkeypatch.setattr(privacy, 'ai_off', flip)
    assert cli.post(f'/api/v3/schedules/{a["id"]}/generate', json={'weeks': 1}).status_code == 202
    s = wait(cli, f'/api/v3/schedules/{a["id"]}', done=('ready', 'failed', 'none', 'idle'))
    assert sent == [] and state['n'] >= 2 and s['status'] != 'ready'


# ------------------------------------------------------------------ the second net
@pytest.mark.parametrize('text, stopped', [
    ('How is Ann Runner doing?', True), ('how is ANN   runner doing', True), ('Ann ran well', False),
    ('Joann Runner', False), ('Ann Runner-Smith', False), ('nobody here', False)])
def test_second_net_stops_a_request_that_names_a_left_out_athlete(monkeypatch, text, stopped):
    monkeypatch.setattr(privacy, '_names', lambda: (['Ann Runner'], ['Bo Lift']))
    assert privacy.names_left_out([{'role': 'user', 'content': [{'type': 'text', 'text': text}]}]) is stopped
    if stopped:
        with pytest.raises(ai_analysis.AIRequestFailed):
            ai_analysis.refuse_left_out(text)


def test_second_net_does_not_mistake_one_athlete_for_another(monkeypatch):
    monkeypatch.setattr(privacy, '_names', lambda: (['Ravi', 'Lee Fox', 'Sam'], ['Ravi Lee', 'Lee Fox']))
    assert privacy.names_left_out('Ravi Lee ran') is False                  # a longer name that is not left out
    assert privacy.names_left_out('Ravi Lee ran with Ravi') is True
    assert privacy.names_left_out('Lee Fox ran') is False                  # a shared name cannot decide
    assert privacy.names_left_out('the sam value') is False                # nor a one-word name the Atlas's own prompts use
    monkeypatch.setattr(privacy, '_names', lambda: ([], ['Ravi']))
    assert privacy.names_left_out('Ravi ran') is False


def test_every_way_to_the_ai_goes_through_the_second_net(monkeypatch):
    monkeypatch.setattr(privacy, '_names', lambda: (['Ann Runner'], []))
    cfg = {'api_url': 'https://ai.invalid', 'api_key': 'k', 'model': 'm', 'effort': 'medium', 'timeout': 1}
    monkeypatch.setattr(ai_analysis, 'settings', lambda: cfg)
    msgs = [{'role': 'user', 'content': 'Ann Runner'}]
    for provider, call in (('anthropic', lambda: ai_analysis.call_anthropic({'instructions': 'x', 'text': 'Ann Runner'})),
                           ('anthropic', lambda: ai_analysis.call_anthropic_json('s', msgs, {})),
                           ('http', lambda: ai_analysis.call_api({'text': 'Ann Runner'}))):
        cfg['provider'] = provider
        with pytest.raises(ai_analysis.AIRequestFailed, match='left out of AI'):
            call()


# ------------------------------------------------------------------ what the screens say
@pytest.mark.parametrize('pid', sorted(PROVIDERS))
def test_consent_names_the_company_the_contact_and_the_ai(pid):
    p = PROVIDERS[pid]
    for lines in (pages.consent_text(p), pages.athlete_text(p, 30)):
        text = ' '.join(lines)
        assert privacy.COMPANY in text and privacy.CONTACT in text and 'free' in text and 'Bio-Med' not in text
        assert 'your name are sent' not in text and 'and your name' not in text
        if getattr(p, 'ai_allowed', True):
            assert 'Anthropic' in text and 'with a code in place of your name' in text
        else:
            assert 'code in place of your name' not in text


def test_consent_says_the_truth_when_names_are_not_coded(monkeypatch):
    monkeypatch.setenv('ATLAS_AI_PSEUDONYMS', '0')
    assert 'together with your name' in privacy.ai_text()
    assert 'left out of AI' in privacy.ai_text(True)


def test_connect_page_links_the_policy_and_the_agreed_text_is_kept(ath):  # noqa: F811
    c, aid, drop = ath
    for page in (c.get(drop).text, c.get(f'{drop}/apps/polar').text):
        assert privacy.COMPANY in page and f'href="{privacy.POLICY_URL}"' in page
    connect(c, drop, 'polar')
    with con() as db:
        consent = json.loads(db.execute("SELECT consent FROM connector_accounts WHERE provider='polar'").fetchone()[0])
    assert consent['version'].endswith('/3') and privacy.COMPANY in ' '.join(consent['text'])


# ------------------------------------------------------------------ face scans
@pytest.mark.parametrize('days, kept', [(364, True), (366, False)])
def test_unused_face_scan_is_deleted_after_12_months(lk, days, kept):  # noqa: F811
    c, aid, path = lk
    body = {'descriptors': [ANN, ANN2, ANN], 'consent': True}
    assert c.post(path + '/face/enrol', json=body).status_code == 201
    then = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
    with con() as db:
        db.execute('UPDATE athlete_faces SET created_at=?, last_match_at=?', (then, then))
    c.cookies.clear()
    assert c.get(f'/api/v3/athletes/{aid}/face-scan').json()['set_up'] is kept
    assert c.post(path + '/face/enrol', json=body).status_code == (409 if kept else 201)      # an old one is replaced, never used
    with con() as db:
        rows = db.execute('SELECT created_at FROM athlete_faces').fetchall()
    assert len(rows) == 1 and (rows[0][0] == then) is kept


def test_face_keep_days_cannot_be_longer_than_promised(monkeypatch):
    for raw, days in (('', 365), ('30', 30), ('9999', 365), ('0', 1), ('x', 365)):
        monkeypatch.setenv('ATLAS_FACE_KEEP_DAYS', raw)
        assert face_lock.keep_days() == days


# ------------------------------------------------------------------ Withings and Oura
def test_a_day_filled_from_withings_or_a_marked_shelf_stays_out_of_every_ai_route(cli, ai):  # noqa: F811
    a = _athlete(cli)
    for k in 'ABC':
        _shelf(cli, a, 'P01', 'ppg', 'baseline', f'ppg_{k}', 'morning_rest_seated_5min')
    _shelf(cli, a, 'P01', 'ppg', 'testing', 'ppg_D', 'morning_rest_seated_5min')
    _run(cli, a, 'P01', 'ppg')
    base = f'/api/v3/body3d/athletes/{a["id"]}'
    v = cli.post('/api/v3/versions', json={'name': 'v', 'settings': {}}).json()['id']
    with con() as db:
        db.execute("UPDATE atlas_shelves SET provenance=? WHERE role='testing'", (json.dumps({'ai_allowed': False, 'provider': 'Withings'}),))
    ai.clear()
    assert cli.post(f'{base}/site/heart/explain').status_code == 409
    assert cli.post(f'{base}/story/explain').status_code == 409
    assert cli.post(f'/api/v3/versions/{v}/chat', params={'athlete_id': a['id']}, json={}).status_code == 422
    assert cli.post('/api/v3/ai/preview', json={'items': [{'kind': 'athlete', 'id': a['id']}]}).status_code == 422
    assert ai == [] and cli.get(f'{base}/site/heart').json()['has_data'] is True       # the coach still sees it


def test_a_withings_weigh_in_marks_the_day_it_fills(ath):  # noqa: F811
    c, aid, drop = ath
    connect(c, drop, 'withings')
    new = [e for e in c.get(f'/api/v3/connectors/athletes/{aid}/incoming').json()['incoming'] if 'Withings' in e['source_name']][0]
    item = c.get(f'/api/v3/connectors/athletes/{aid}/exports/{new["export_id"]}/items?kind=weight&days=3650').json()['items'][0]
    sh = c.post('/api/v3/shelves', json={'athlete_id': aid, 'pipeline_id': 'P07', 'module_id': 'intake', 'role': 'baseline',
                                         'protocol': 'day', 'label': 'SYNTHETIC day', 'measurement_date': item['date']}).json()
    r = c.post(f'/api/v3/connectors/athletes/{aid}/exports/{new["export_id"]}/used',
               json={'item_id': item['id'], 'shelf_id': sh['id'], 'role': 'baseline'})
    assert r.status_code == 201, r.text
    with con() as db:
        pv = json.loads(db.execute('SELECT provenance FROM atlas_shelves WHERE id=?', (sh['id'],)).fetchone()[0])
    assert pv['ai_allowed'] is False and 'forbid' in pv['ai_note']


# ------------------------------------------------------------------ the coach's screens
def test_coach_screens_have_the_switch():
    root = Path(__file__).resolve().parents[2]
    js = (root / 'v2' / 'atlas.js').read_text()
    assert "label: 'AI use'" in js and '/privacy`, {method: \'PUT\'' in js and 'Left out of AI' in js
    assert "'ai_off'" in (root / 'v2' / 'health.js').read_text()
