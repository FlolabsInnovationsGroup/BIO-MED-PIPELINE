"""Scheduling Buddy (owner 2026-12-15 06:13Z): Claude writes each athlete's recommended schedule from the AI report; the
coach edits it by hand or through the schedule chat; every change can be undone; schedules go with the athlete."""
import datetime as dt

from backend import ai_analysis
from backend.atlas import schedule
from test_atlas_api import cli, wait  # noqa: F401  (fixtures)


def ev(**k):
    base = {'day': 0, 'start': '07:00', 'end': '08:00', 'title': 'Zone 2 run', 'category': 'endurance',
            'details': '45 min easy', 'intensity': 'Zone 2', 'why': 'Endurance'}
    return {**base, **k}


def test_generated_days_become_dated_clean_events():
    start = dt.date(2026, 12, 14)
    plan = schedule.from_generated({'title': 'Block', 'reply': 'Done — ok', 'options': [{'label': 'a', 'prompt': 'b'}], 'events': [
        ev(day=0), ev(day=27, start='25:00', end='bad', category='nonsense'), ev(day=28), ev(day=-1),
        ev(day=3, start='18:00', end='17:00')]}, start, 4)
    assert [e['date'] for e in plan['events']] == ['2026-12-14', '2026-12-17', '2027-01-10']   # day 28 and -1 dropped
    assert plan['events'][1]['end'] == '19:00'                     # end before start -> one hour
    last = plan['events'][2]
    assert last['start'] == '09:00' and last['end'] == '10:00' and last['category'] == 'skill'
    assert all(e['source'] == 'ai' and e['id'].startswith('ev') for e in plan['events'])
    assert '—' not in plan['reply']


def test_changes_are_applied_in_order_and_unknown_ids_are_skipped():
    events = schedule.clean_events([{'id': 'a', 'date': '2026-12-15', 'start': '07:00', 'end': '08:00', 'title': 'Run', 'category': 'endurance'},
                                    {'id': 'b', 'date': '2026-12-16', 'start': '17:00', 'end': '18:00', 'title': 'Lift', 'category': 'strength'}])
    new, n = schedule.apply_changes(events, [
        {'op': 'update', 'id': 'a', 'date': '2026-12-18', 'start': '09:00', 'end': '10:30', 'title': 'Run', 'category': 'endurance',
         'details': '', 'intensity': '', 'why': ''},
        {'op': 'delete', 'id': 'b'}, {'op': 'delete', 'id': 'zzz'},
        {'op': 'add', 'id': '', 'date': '2026-12-19', 'start': '08:00', 'end': '08:30', 'title': 'Mobility', 'category': 'mobility',
         'details': '', 'intensity': '', 'why': ''},
        {'op': 'add', 'id': '', 'date': 'not a date', 'start': '08:00', 'end': '09:00', 'title': 'x', 'category': 'rest'}])
    assert n == {'added': 1, 'updated': 1, 'deleted': 1, 'skipped': 2}
    assert [(e['date'], e['start'], e['end'], e['title']) for e in new] == [('2026-12-18', '09:00', '10:30', 'Run'), ('2026-12-19', '08:00', '08:30', 'Mobility')]


def test_chat_messages_alternate_and_carry_the_current_schedule():
    turns = [{'role': 'assistant', 'reply': 'Written.'}, {'role': 'user', 'text': 'first'}]   # a failed answer left a user turn
    msgs = schedule.edit_messages(turns, [], '2026-12-15', 'Move Thursday to Friday')
    assert [m['role'] for m in msgs] == ['user']
    assert 'CURRENT SCHEDULE' in msgs[0]['content'] and 'Move Thursday to Friday' in msgs[0]['content'] and 'Tuesday' in msgs[0]['content']


def test_schedule_end_to_end(cli, monkeypatch):
    team = cli.post('/api/v3/teams', json={'name': 'Schedules'}).json()
    ath = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'Runner A'}).json()
    aid = ath['id']
    s = cli.get(f'/api/v3/schedules/{aid}').json()
    assert s['status'] == 'none' and s['events'] == [] and s['newest_ai_report'] is None and len(s['steer']) >= 4
    assert cli.post(f'/api/v3/schedules/{aid}/generate', json={}).status_code == 503        # no AI key

    seen = []
    def fake(system, messages, sch, **k):
        seen.append((system, messages))
        if 'changes' in sch['properties']:
            return {'model': 'fake', 'data': {'reply': '- Moved the run.', 'options': [{'label': 'More', 'prompt': 'More rest'}],
                    'changes': [{'op': 'update', 'id': seen_ids[0], 'date': '2026-12-20', 'start': '10:00', 'end': '11:00', 'title': 'Long run',
                                 'category': 'endurance', 'details': '90 min', 'intensity': 'Zone 2', 'why': 'Endurance'}]}}
        return {'model': 'fake', 'data': {'title': 'General block', 'reply': 'Not from data.', 'options': [],
                                          'events': [ev(day=0), ev(day=2, title='Lift', category='strength'), ev(day=6, start='00:00', end='23:59', title='Rest', category='rest')]}}
    seen_ids = []
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake)
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    r = cli.post(f'/api/v3/schedules/{aid}/generate', json={'start': '2026-12-14', 'weeks': 1})
    assert r.status_code == 202 and r.json()['status'] == 'thinking'
    s = wait(cli, f'/api/v3/schedules/{aid}', done=('ready', 'failed'))
    assert s['status'] == 'ready' and s['title'] == 'General block' and len(s['events']) == 3
    assert 'no AI report yet' in seen[0][0][1]['text']             # no evidence: said to be general practice
    assert s['turns'][-1]['changes']['generated'] and s['undo'] == 0
    seen_ids.append(s['events'][0]['id'])

    # the coach edits by hand: one session removed
    s = cli.put(f'/api/v3/schedules/{aid}', json={'events': s['events'][:2]}).json()
    assert len(s['events']) == 2 and s['undo'] == 1
    # the chat moves a session
    assert cli.post(f'/api/v3/schedules/{aid}/chat', json={'message': 'Move the run to Sunday', 'today': '2026-12-15'}).status_code == 202
    s = wait(cli, f'/api/v3/schedules/{aid}', done=('ready', 'failed'))
    assert s['status'] == 'ready' and s['turns'][-1]['changes'] == {'added': 0, 'updated': 1, 'deleted': 0, 'skipped': 0}
    moved = next(e for e in s['events'] if e['id'] == seen_ids[0])
    assert (moved['date'], moved['start'], moved['title'], moved['source']) == ('2026-12-20', '10:00', 'Long run', 'ai')
    assert 'CURRENT SCHEDULE' in seen[-1][1][-1]['content'] and [t['role'] for t in s['turns']] == ['assistant', 'user', 'assistant']
    # undo twice: back to the generated schedule
    s = cli.post(f'/api/v3/schedules/{aid}/undo').json()
    assert next(e for e in s['events'] if e['id'] == seen_ids[0])['date'] == '2026-12-14'
    s = cli.post(f'/api/v3/schedules/{aid}/undo').json()
    assert len(s['events']) == 3 and s['undo'] == 0
    assert cli.post(f'/api/v3/schedules/{aid}/undo').status_code == 409
    lst = cli.get('/api/v3/schedules').json()
    assert lst['schedules'][aid]['summary']['events'] == 3 and 'strength' in lst['categories']
    assert cli.delete(f'/api/v3/schedules/{aid}/chat').json()['turns'] == []
    # the schedule goes with the athlete
    assert cli.delete(f'/api/v3/teams/{team["id"]}').status_code == 200
    assert aid not in cli.get('/api/v3/schedules').json()['schedules']


def test_failed_chat_drops_the_message_so_it_can_be_sent_again(cli, monkeypatch):
    team = cli.post('/api/v3/teams', json={'name': 'T'}).json()
    aid = cli.post('/api/v3/athletes', json={'team_id': team['id'], 'name': 'B'}).json()['id']
    def boom(*a, **k):
        raise ai_analysis.AIRequestFailed('Claude did not answer.', 504)
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', boom)
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    cli.post(f'/api/v3/schedules/{aid}/chat', json={'message': 'Add a rest day'})
    s = wait(cli, f'/api/v3/schedules/{aid}', done=('ready', 'failed'))
    assert s['status'] == 'failed' and 'did not answer' in s['error'] and s['turns'] == []
