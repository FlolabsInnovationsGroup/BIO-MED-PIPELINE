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


def test_free_form_styles_and_page_changes_are_sanitised():
    ok, p = ui_modes.sanitize_css('#view-reports .analysis-grid{grid-template-columns:1fr}\n.panel{border-radius:0;'
                                  'background:#fff}@media (max-width:900px){.nav{gap:2px}}')
    assert ok and p == []
    for bad in ['@import "x.css";', '.a{background:url(https://evil/x)}', '.a{background:URL( "x" )}',
                '@font-face{font-family:x}', '.a{width:expression(alert(1))}', '.a{}</style><script>',
                'body{display:none}', 'html, .x{opacity:0}', '*{visibility:hidden}', '.a{color:red', 'x' * 20001]:
        clean, problems = ui_modes.sanitize_css(bad)
        assert clean is None and problems, bad
    assert ui_modes.sanitize_css('.panel{display:none}')[0]          # hiding one part is fine; the page check guards the menu

    ops, p = ui_modes.validate_ops([
        {'op': 'move', 'target': 'report_preview', 'where': 'before', 'ref': 'reports_tree'},
        {'op': 'text', 'target': 'nav_reports', 'text': 'Results'},
        {'op': 'hide', 'target': 'intake_intro'},
        {'op': 'hide', 'target': 'nav_ai'},                                                    # never: menu tab
        {'op': 'move', 'target': 'report_preview', 'where': 'after', 'ref': 'ai_tree'},         # other page
        {'op': 'text', 'target': 'intake_chat', 'text': 'x'},                                  # not a label
        {'op': 'text', 'target': 'nav_input', 'text': '<img onerror=alert(1)>'},
        {'op': 'script', 'target': 'nav', 'text': 'alert(1)'}])
    assert [o['op'] for o in ops] == ['move', 'text', 'hide'] and len(p) == 5
    s, problems = ui_modes.validate({'text': 'large', 'css': '.panel{border-radius:0}', 'ops': ops})
    assert problems == [] and s['css'] and len(s['ops']) == 3
    assert ui_modes.summary(s)[-2:] == ['Own styles: 23 characters', 'Page changes: 3 (moved, hidden or renamed parts)']
    assert ui_modes.validate({'css': 'body{display:none}'})[1]


def test_free_form_proposal_keeps_earlier_changes_unless_replaced():
    cur = {'css': '.panel{border-radius:0}', 'ops': [{'op': 'hide', 'target': 'intake_intro'}]}
    out = ui_modes.clean({'reply': 'A light theme.', 'options': [], 'coach_questions': [], 'proposal': {
        'make': True, 'name': 'Light', 'description': 'd', 'wish': 'ignored', 'steers': [{'id': 'width:wide', 'remove': False}],
        'change_css': True, 'css': ':root{--bg:#f7f8fb;--text:#111}', 'change_ops': False, 'ops': []}}, cur)
    p = out['proposal']
    assert p['settings'] == {'width': 'wide', 'css': ':root{--bg:#f7f8fb;--text:#111}', 'ops': cur['ops']}
    assert p['css_changed'] and not p['ops_changed'] and p['problems'] == [] and p['wish'] == ''
    bad = ui_modes.clean({'reply': '', 'options': [], 'coach_questions': [], 'proposal': {
        'make': True, 'name': 'X', 'description': '', 'wish': '', 'steers': [], 'change_css': True,
        'css': '.a{background:url(http://x)}', 'change_ops': True,
        'ops': [{'op': 'move', 'target': 'report_preview', 'where': 'before', 'ref': 'reports_tree', 'text': ''}]}}, {})
    assert bad['proposal']['problems'] and bad['proposal']['ops'] == [
        'Move the report preview panel before the report directory panel']
    for k, (sel, page, what, words) in ui_modes.REGIONS.items():
        assert page in ('all', 'side', 'intake', 'reports', 'ai', 'pipeline') and what


def test_a_selected_area_gets_its_own_styles_only():
    root = '#view-reports .analysis-grid > section:first-child'
    css = ('& { display:grid } :root{--panel:#fff} h2{font-size:28px} @media (max-width:900px){.folder, &:hover{gap:2px}}'
           '@keyframes spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}')
    assert ui_modes.scope_css(css, root) == (
        f'{root}{{ display:grid }} {root}{{--panel:#fff}} {root} h2{{font-size:28px}} @media (max-width:900px)'
        f'{{{root} .folder, {root}:hover{{gap:2px}}}}@keyframes spin{{from{{transform:rotate(0)}}to{{transform:rotate(360deg)}}}}')
    assert ui_modes.scope_css(ui_modes.scope_css(css, root), root) == ui_modes.scope_css(css, root)   # idempotent
    s, problems = ui_modes.validate({'areas': [
        {'selector': root, 'label': 'Report directory', 'page': 'reports', 'outline': 'section.panel > h2 "Team"', 'css': '&{gap:4px}'},
        {'selector': 'body', 'label': 'x'}, {'selector': '#a, #b'}, {'selector': '#x{}'},
        {'selector': '#reports-tree', 'css': '.a{background:url(http://x)}'}], 'active_area': 0})
    assert s['areas'][0] == {'selector': root, 'label': 'Report directory', 'page': 'reports',
                             'outline': 'section.panel > h2 "Team"', 'css': f'{root}{{gap:4px}}'}
    assert 'css' not in s['areas'][1] and s['active_area'] == 0 and len(problems) == 4   # bad styles never kept
    s['areas'] = s['areas'][:1]
    assert ui_modes.summary(s) == ['Area "Report directory": changed']
    ctx = ui_modes.context({'name': 'R', 'settings': s})
    assert ctx['mode']['selected_area']['selector'] == root and ctx['mode']['selected_area']['number'] == 1
    out = ui_modes.clean({'reply': '', 'options': [], 'coach_questions': [], 'proposal': {
        'make': True, 'name': 'Calm directory', 'description': '', 'wish': '', 'steers': [], 'change_css': False, 'css': '',
        'change_area_css': True, 'area_css': '& { border-radius:20px } .folder{background:#223}', 'change_ops': False, 'ops': []}}, s)
    p = out['proposal']
    assert p['problems'] == [] and p['area_changed'] == 'Report directory'
    assert p['settings']['areas'][0]['css'] == f'{root}{{ border-radius:20px }} {root} .folder{{background:#223}}'


def test_areas_end_to_end(cli):
    m = cli.post('/api/v3/ui-modes', json={}).json()
    r = cli.post(f'/api/v3/ui-modes/{m["id"]}/areas', json={'selector': '#reports-tree', 'label': 'Report tree', 'page': 'reports'})
    assert r.status_code == 201 and r.json()['settings']['active_area'] == 0
    assert cli.post(f'/api/v3/ui-modes/{m["id"]}/areas', json={'selector': 'html'}).status_code == 422
    r = cli.post(f'/api/v3/ui-modes/{m["id"]}/areas', json={'selector': '#ai-tree', 'label': 'AI tree', 'page': 'ai'}).json()
    assert r['settings']['active_area'] == 1
    assert cli.post(f'/api/v3/ui-modes/{m["id"]}/areas/0/select').json()['settings']['active_area'] == 0
    r = cli.delete(f'/api/v3/ui-modes/{m["id"]}/areas/0').json()
    assert [a['label'] for a in r['settings']['areas']] == ['AI tree'] and 'active_area' not in r['settings']
    assert cli.delete(f'/api/v3/ui-modes/{m["id"]}/areas/5').status_code == 404
