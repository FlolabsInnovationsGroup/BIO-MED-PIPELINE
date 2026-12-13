"""Input-tab Guide chat (owner 2026-12-13 05:54Z): UI guide from a fixed site map, and validated layout modes."""
import re
from pathlib import Path

from backend import ai_analysis
from backend.atlas import ui_modes
from test_atlas_api import cli, wait  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[2]


def test_layout_settings_are_a_fixed_catalogue():
    s, problems = ui_modes.apply_steers({}, [{'id': 'text:large'}, {'id': 'panels:stacked'}, {'id': 'hide:report_filters'},
                                             {'id': 'start:input'}, {'id': 'css:body{display:none}'}])
    assert s == {'text': 'large', 'panels': 'stacked', 'hide': ['report_filters']}   # start:input is the default
    assert problems == ['"css:body{display:none}" is not something a mode can do.']
    assert ui_modes.css_values(s) == {'zoom': 1.1}
    assert ui_modes.css_values({'accent': 'teal', 'start': 'reports'}) == {'accent': '#45dac5', 'start': '#reports'}
    _, bad = ui_modes.validate({'text': 'huge', 'script': 'alert(1)', 'wish': 'anything'})
    assert len(bad) == 3                     # layout modes take no free text: only catalogue choices
    assert ui_modes.summary({}) == ['The site as built.']
    out = ui_modes.clean({'reply': 'ok', 'options': [], 'coach_questions': [],
                          'proposal': {'make': True, 'name': 'Big', 'description': '', 'wish': 'rewrite the page in red',
                                       'steers': [{'id': 'text:larger', 'remove': False}]}}, {})
    assert out['proposal']['settings'] == {'text': 'larger'} and out['proposal']['wish'] == ''


def test_every_layout_choice_has_css_and_every_place_exists_on_the_page():
    css = (ROOT / 'v2' / 'atlas.css').read_text()
    for g, (_, single, choices) in ui_modes.LAYOUT.items():
        if g in ('start', 'text', 'accent'):
            continue                                    # applied from css_values (hash, zoom, colour)
        for v in choices:
            if single and v == ui_modes.DEFAULTS[g]:
                continue
            sel = f'[data-ui-{g.replace("_", "-")}' + ('~=' if not single else '=') + f'"{v}"]'
            assert sel in css, f'no CSS for {g}:{v} ({sel})'
    html = (ROOT / 'Index.html').read_text() + (ROOT / 'v2' / 'atlas.js').read_text()
    for pid, p in ui_modes.PLACES.items():
        for part in re.findall(r'#([\w-]+)', p['sel']):
            assert f'id="{part}"' in html, f'{pid}: #{part} not on the page'
        assert (ROOT / 'v2' / 'guide' / f'{pid}.jpg').is_file(), f'no screenshot for {pid}'


def test_guide_and_layout_modes_end_to_end(cli, monkeypatch):
    d = cli.get('/api/v3/ui-modes').json()
    assert d['modes'][0]['id'] == 'original' and d['catalogue']['wish'] is False
    m = cli.post('/api/v3/ui-modes', json={}).json()
    assert m['name'] == 'Layout 1'
    m = cli.post(f'/api/v3/ui-modes/{m["id"]}/steer', json={'steers': [{'id': 'accent:amber'}, {'id': 'menu:narrow'}]}).json()
    assert m['settings'] == {'menu': 'narrow', 'accent': 'amber'} and m['css'] == {'accent': '#f2b35b'}
    assert cli.put(f'/api/v3/ui-modes/{m["id"]}', json={'settings': {'html': '<b>'}}).status_code == 422
    assert cli.get('/api/v3/ai-modes').json()['modes'] == cli.get('/api/v3/ai-modes').json()['modes'][:1]  # kinds kept apart

    seen = []

    def fake(system, messages, schema, **k):
        seen.append((system, messages))
        if 'steps' in schema['properties']:
            return {'model': 'fake', 'data': {'reply': 'Open Reports.', 'coach_questions': ['q'], 'options': [
                {'category': 'reports', 'label': 'Filters', 'prompt': 'How do I filter?'}],
                'steps': [{'place': 'reports_tree', 'text': 'Click a report.'}, {'place': 'nowhere', 'text': 'x'}]}}
        return {'model': 'fake', 'data': {'reply': 'Bigger text.', 'coach_questions': [], 'options': [],
                                          'proposal': {'make': True, 'name': 'Readable', 'description': '', 'wish': '',
                                                       'steers': [{'id': 'text:large', 'remove': False}]}}}
    monkeypatch.setattr(ai_analysis, 'call_anthropic_json', fake)
    monkeypatch.setattr(ai_analysis, 'is_configured', lambda: True)

    assert cli.post('/api/v3/ui-guide/chat', json={}).status_code == 422
    assert cli.post('/api/v3/ui-guide/chat', json={'message': 'Where are my reports?'}).status_code == 202
    g = wait(cli, '/api/v3/ui-guide/chat', done=('idle', 'failed'))
    assert g['status'] == 'idle' and g['turns'][-1]['steps'] == [{'place': 'reports_tree', 'text': 'Click a report.',
                                                                    'label': 'Report directory'}]
    assert g['places']['reports_tree']['shot'] == 'v2/guide/reports_tree.jpg'
    assert 'SITE MAP' in seen[-1][0][1]['text'] and seen[-1][1][-1]['content'] == 'Where are my reports?'
    assert cli.delete('/api/v3/ui-guide/chat').json() == {'cleared': True}
    assert cli.get('/api/v3/ui-guide/chat').json()['turns'] == []

    assert cli.post('/api/v3/ui-modes/original/chat', json={}).status_code == 422
    assert cli.post(f'/api/v3/ui-modes/{m["id"]}/chat', json={}).status_code == 202
    c = wait(cli, f'/api/v3/ui-modes/{m["id"]}/chat', done=('idle', 'failed'))
    assert c['turns'][-1]['proposal']['settings'] == {'menu': 'narrow', 'text': 'large', 'accent': 'amber'}
    assert 'LAYOUT DATA' in seen[-1][0][1]['text']
    assert cli.delete(f'/api/v3/ui-modes/{m["id"]}').json() == {'deleted': True}
