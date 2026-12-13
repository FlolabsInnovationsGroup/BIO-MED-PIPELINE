"""AI Analysis modes (owner 2026-12-13 05:54Z): validated mode settings shape the coach chat; Original is the chat as built."""
import json

from backend import ai_analysis
from backend.atlas import ai_modes
from test_atlas_api import cli, wait  # noqa: F401  (fixtures)


def test_mode_settings_are_validated_and_become_fixed_instructions():
    s, problems = ai_modes.apply_steers({}, [{'id': 'depth:expert'}, {'id': 'science:chemistry'}, {'id': 'science:biology'},
                                             {'id': 'emphasis:causation'}, {'id': 'audience:coach'}, {'id': 'rewrite:code'}],
                                        wish='Explain it like a lab practical.')
    assert s == {'depth': 'expert', 'science': ['biology', 'chemistry'], 'emphasis': ['causation'],
                 'wish': 'Explain it like a lab practical.'}      # audience:coach is the default, so not stored
    assert problems == ['"rewrite:code" is not something a mode can do.']
    s2, _ = ai_modes.apply_steers(s, [{'id': 'science:biology', 'remove': True}, {'id': 'depth:in_depth'}])
    assert s2['science'] == ['chemistry'] and s2['depth'] == 'in_depth'
    _, bad = ai_modes.validate({'depth': 'galaxy', 'format': 'bullets', 'temperature': 2})
    assert len(bad) == 2
    text = ai_modes.instructions({'name': 'Lab', 'settings': s})
    assert 'chemistry' in text and 'causation' in text and 'lab practical' in text and 'never the facts' in text
    assert ai_modes.instructions(None) is None and ai_modes.instructions({'name': 'x', 'settings': {}}) is None
    assert ai_modes.summary({}) == ['The AI Analysis chat as built.']
    assert 'Explain through: biology, chemistry' in ai_modes.summary(s)


def test_mode_chat_proposal_keeps_only_catalogue_choices():
    data = {'reply': 'The z-score shows it.', 'coach_questions': ['q'], 'options': [
        {'category': c, 'label': c, 'prompt': c} for c in reversed(list(ai_modes.CATEGORIES))],
        'proposal': {'make': True, 'name': 'Deep chemistry', 'description': 'd', 'wish': 'more lab detail',
                     'steers': [{'id': 'science:chemistry', 'remove': False}, {'id': 'nonsense', 'remove': False}]}}
    out = ai_modes.clean(data, {'length': 'brief'})
    assert [o['category'] for o in out['options']] == list(ai_modes.CATEGORIES)
    assert out['proposal']['settings'] == {'length': 'brief', 'science': ['chemistry'], 'wish': 'more lab detail'}
    assert out['proposal']['problems'] and 'z-score' not in out['reply']


def test_modes_end_to_end_and_the_coach_chat_follows_the_mode(cli, monkeypatch):
    d = cli.get('/api/v3/ai-modes').json()
    assert d['modes'][0]['id'] == 'original' and {g['id'] for g in d['catalogue']['groups']} >= {'depth', 'science', 'emphasis'}
    m = cli.post('/api/v3/ai-modes', json={}).json()
    assert m['name'] == 'AI mode 1'
    assert cli.post(f'/api/v3/ai-modes/{m["id"]}/steer', json={'steers': [{'id': 'bogus'}]}).status_code == 422
    m = cli.post(f'/api/v3/ai-modes/{m["id"]}/steer', json={'steers': [{'id': 'science:chemistry'}, {'id': 'emphasis:context'}]}).json()
    assert m['settings'] == {'science': ['chemistry'], 'emphasis': ['context']} and 'science:chemistry' in m['on']
    assert cli.put(f'/api/v3/ai-modes/{m["id"]}', json={'name': '', 'settings': {'depth': 'x'}}).status_code == 422

    seen = []
    def fake(system, messages, schema, **k):
        seen.append(system)
        if 'proposal' in schema['properties']:
            return {'model': 'fake', 'data': {'reply': 'Mode ready.', 'coach_questions': ['q'], 'options': [],
                    'proposal': {'make': True, 'name': 'Chem', 'description': '', 'wish': '',
                                 'steers': [{'id': 'depth:expert', 'remove': False}]}}}
        return {'model': 'fake', 'data': {'pipelines': [], 'combined': '', 'reply': 'Answer.', 'options': [], 'coach_questions': []}}
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake)
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)
    assert cli.post(f'/api/v3/ai-modes/{m["id"]}/chat', json={}).status_code == 202
    chat = wait(cli, f'/api/v3/ai-modes/{m["id"]}/chat', done=('idle', 'failed'))
    assert chat['status'] == 'idle' and chat['turns'][-1]['proposal']['settings']['depth'] == 'expert'
    assert 'MODE DATA' in seen[-1][1]['text']

    # the coach chat with a mode is checked in test_atlas_api (it needs an AI report)
