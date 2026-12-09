"""AI analysis over all pipelines (owner request 2026-12-06 03:48Z): one section per pipeline plus a combined analysis."""
from backend.atlas import evidence, registry


def test_prompt_asks_for_every_pipeline_and_a_combined_analysis():
    p = evidence.PROMPT
    for pid in ('P01', 'P02', 'P03', 'P04', 'P05', 'P06', 'P07', 'P08', 'P09', 'P11'):
        assert f'## {pid} {registry.pipeline(pid)["name"]}' in p
    assert '## Integrated analysis: all pipelines together' in p and 'P03-P09' not in p
    assert p.index('## P11') < p.index('## Integrated') < p.index('## Follow-up')
    assert 'close enough in time' in p


def test_ai_sections_are_placed_under_their_pipeline():
    md = ('## Athlete and evidence scope\nScope text.\n## P01 Physiological\nP01 text.\n### detail\nmore\n'
          '## P05 Recovery and readiness\nP05 text.\n## Integrated analysis: all pipelines together\nCombined text.\n'
          '## Follow-up and traceability\nFollow text.')
    pre, parts = evidence.split_sections(md)
    assert pre == '' and parts['P01'].startswith('P01 text.') and '### detail' in parts['P01']
    assert parts['integrated analysis: all pipelines together'] == 'Combined text.'
    sec = evidence.section_skeleton()
    rep = {'report_id': 'r1', 'pipeline_id': 'P01', 'module_id': 'hrv', 'title': 'HRV', 'role': 'comparison'}
    sec['P01']['reports'].append(rep)
    sec['P05']['reports'].append({**rep, 'pipeline_id': 'P05', 'report_id': 'r5'})
    package = {'athlete': {'id': 'a', 'name': 'A'}, 'team': {'id': 't', 'name': 'T'}, 'generated_at': 'now', 'reports': ['r1', 'r5'],
               'excluded': [], 'missing_pipelines': [], 'counts': {'deviations': 0, 'within_range': 0, 'descriptive': 0},
               'sections': [sec[p] for p in evidence.SECTION_ORDER], 'evidence_hash': 'h'}
    html = evidence.render_ai_report('rid', package, {'analysis_markdown': md, 'model': 'm'}, [])
    assert html.index('P01 Physiological') < html.index('P01 text.') < html.index('P05 Recovery') < html.index('P05 text.')
    assert html.index('P05 text.') < html.index('Integrated analysis: all pipelines together') < html.index('Combined text.')
    assert html.index('Combined text.') < html.index('Follow-up</h2>') < html.index('Follow text.') < html.index('Technical details')
    # unstructured AI text is still shown whole
    html2 = evidence.render_ai_report('rid', package, {'analysis_markdown': 'just text', 'model': 'm'}, [])
    assert 'AI interpretation' in html2 and 'just text' in html2


def test_cut_off_answer_is_flagged_and_prompt_limits_length():
    from backend.atlas import evidence
    assert 'You MUST reach and finish the integrated analysis' in evidence.PROMPT
    pkg = {'athlete': {'id': 'a', 'name': 'A'}, 'team': {'id': 't', 'name': 'T'}, 'generated_at': 'x', 'reports': [],
           'excluded': [], 'missing_pipelines': [], 'counts': {'deviations': 0, 'within_range': 0, 'descriptive': 0},
           'sections': [], 'evidence_hash': 'h', 'prompt_version': 'p', 'schema_version': 's'}
    cut = evidence.render_ai_report('rid', pkg, {'analysis_markdown': '## P01 Physiological\ntext', 'truncated': True}, [])
    ok = evidence.render_ai_report('rid', pkg, {'analysis_markdown': '## P01 Physiological\ntext', 'truncated': False}, [])
    assert 'was cut off' in cut and 'was cut off' not in ok


# ---------------------------------------------------------------- owner 2026-12-08: structured report (prompt 7)

def test_prompt_asks_for_plain_english_trends_per_pipeline_without_statistics_jargon():
    """Owner 2026-12-09: no z-scores or jargon in the AI report; describe the trends in plain English per pipeline."""
    p = evidence.PROMPT
    for h in evidence.PIPELINE_SUBHEADINGS + evidence.INTEGRATED_SUBHEADINGS:
        assert f'### {h}' in p
    order = [p.index(f'### {h}') for h in evidence.PIPELINE_SUBHEADINGS + evidence.INTEGRATED_SUBHEADINGS]
    assert order == sorted(order)
    for area in ('Injury resistance', 'Recovery', 'Progression', 'Strength', 'Endurance', 'Health', 'Well-being', 'Optimisation'):
        assert area in p
    assert 'NO statistics vocabulary' in p and 'No tables' in p and 'Never calculate' in p and 'em dash' in p
    assert 'Statistics explained' not in p and evidence.PROMPT_VERSION == 'atlas-ai-prompt/8'


def test_statistics_leftovers_are_removed_from_displayed_ai_text():
    html = evidence.markdown_html('- RMSSD fell to 41.5 ms (z = -3.4), lower than usual.\n- HRV dropped, z -2.1, on 2026-11-20.\n'
                                  '- Outside ±3 SD of normal.\n- Squat 3 x 5 at 80%.')
    assert 'z =' not in html and 'z -2.1' not in html and ' SD' not in html and '±' not in html
    assert 'RMSSD fell to 41.5 ms, lower than usual.' in html and 'Squat 3 x 5 at 80%' in html


def test_graphs_are_read_from_the_report_html():
    from backend.atlas import render
    page = (render.line_svg([(0, 1), (1, 2)], title='RMSSD: baseline sessions and test', x_label='x', y_label='y')
            + '<p class="note">RMSSD: blue line = 2 baseline session(s); red dot(s) = test.</p>'
            + render.line_svg([(0, 1), (1, 3)], title='Second chart', x_label='x', y_label='y')
            + '<img src="data:image/png;base64,AAAA" alt="Figure 3: alpha topography">'
            + render.line_svg([(0, 1), (1, 2)], title='RMSSD: baseline sessions and test', x_label='x', y_label='y'))
    g = evidence.graphs_from_html(page)
    assert [x['title'] for x in g] == ['RMSSD: baseline sessions and test', 'Second chart', 'Figure 3: alpha topography']
    assert g[0]['caption'].startswith('RMSSD: blue line = 2 baseline') and g[1]['caption'] == ''


def _row(metric, value, z, flag, **kw):
    return {'evidence_id': f'abcd1234-ev{metric[-1]}', 'report_id': 'r1', 'metric_id': metric, 'label': metric.upper(),
            'unit': 'ms', 'value': value, 'baseline': 60.0, 'baseline_low': 45.0, 'baseline_high': 75.0, 'z': z,
            'flag': flag, 'date': '2026-11-20', **kw}


def test_progression_lists_each_baseline_file_in_order_then_the_test():
    snaps = [{'metric_id': 'm1', 'values': [58.0, 61.5, 60.5], 'input_ids': ['s1', 's2:sess-a', 's3'],
              'excluded': [{'input_id': 's4', 'reason': 'quality poor'}]},
             {'metric_id': 'm2', 'values': [1.0, 1.2], 'input_ids': ['s1', 's2:sess-a']}]
    shelves = {'s1': {'label': 'Baseline 1', 'measurement_date': '2026-10-01'},
               's2': {'label': 'Baseline 2', 'measurement_date': '2026-10-08'}}
    rows = [_row('m2', 1.1, 0.4, 'within_range_lower'), _row('m1', 40.2, -3.6, 'below_personal_range', test_file='Test 1'),
            _row('m9', 5.0, None, 'descriptive')]
    prog = evidence.progression_from_snapshots(snaps, rows, shelves)
    assert [p['metric_id'] for p in prog] == ['m1', 'm2']          # deviation first, metric without a baseline left out
    m1 = prog[0]
    assert m1['baseline_files'] == [['Baseline 1', '2026-10-01', 58.0], ['Baseline 2', '2026-10-08', 61.5],
                                    ['Baseline file (deleted)', None, 60.5]]
    assert m1['test'] == {'file': 'Test 1', 'date': '2026-11-20', 'value': 40.2, 'z': -3.6, 'flag': 'below_personal_range'}
    assert m1['baseline_excluded'] == 1


def _package_with_progression():
    sec = evidence.section_skeleton()
    rows = [_row('m1', 40.2, -3.6, 'below_personal_range')]
    prog = evidence.progression_from_snapshots([{'metric_id': 'm1', 'values': [58.0, 61.5, 60.5], 'input_ids': ['s1', 's2', 's3']}],
                                               rows, {'s1': {'label': 'B1', 'measurement_date': '2026-10-01'}})
    athlete, team = {'id': 'a', 'name': 'A'}, {'id': 't', 'name': 'T'}
    rep = {'report_id': 'r1', 'pipeline_id': 'P01', 'module_id': 'hrv', 'title': 'HRV comparison', 'role': 'comparison',
           'evidence': rows, 'progression': prog, 'graphs': [{'title': 'RMSSD trend', 'caption': 'blue line'}]}
    return evidence.build_athlete_package(athlete, team, [rep], [], scope={})


def test_package_carries_graphs_and_progression_and_the_number_check_accepts_them():
    pkg = _package_with_progression()
    p01 = pkg['sections'][0]
    assert p01['graphs'] == [{'title': 'RMSSD trend', 'caption': 'blue line', 'report_id': 'r1', 'report': 'HRV comparison'}]
    assert len(p01['progression']) == 1 and len(p01['progression'][0]['baseline_files']) == 3
    # 61.5 only exists as a baseline file value: allowed. 12.3 is not in the evidence: flagged.
    assert evidence.unmatched_numbers('Baseline 2 read 61.5 ms, test 40.2 ms, z -3.6; it fell 12.3 ms.', pkg) == ['12.3']


def test_report_is_plain_text_per_pipeline_with_no_stat_tables_and_integrated_at_the_bottom():
    pkg = _package_with_progression()
    md = ('## Athlete and evidence scope\nScope.\n## P01 Physiological\n### What was tested\nHRV, 3 mornings.\n'
          '### How things changed\n- HRV was steady, then dropped on test day.\n### What it may mean\n- Tiredness.\n'
          '## P05 Recovery and readiness\nNo reports in scope.\n'
          '## Integrated analysis: all pipelines together\n### How the pipelines fit together\n- One date.\n'
          '## Follow-up and traceability\n- Re-test HRV.')
    html = evidence.render_ai_report('rid', pkg, {'analysis_markdown': md, 'model': 'm'}, ['12.3'])
    i = html.index
    assert i('P01 Physiological') < i('What was tested') < i('How things changed') < i('What it may mean') < i('id="integrated"')
    assert '<h2>P02' not in html and 'No data yet for:' in html
    body = html[i('P01 Physiological'):i('id="integrated"')]
    assert '<svg' not in body and '<table' not in body and 'z score' not in body.lower()
    assert 'From: HRV comparison' in body
    assert i('id="integrated"') < i('One date.') < i('Follow-up</h2>') < i('Re-test HRV.') \
        < i('do not match the pipeline reports') < i('Technical details')
