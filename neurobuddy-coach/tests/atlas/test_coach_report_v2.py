"""HPI coach report v2 (owner 2026-12-16, "HPI AI Report Implementation Specification v2"): the server plans the
findings, Claude explains them in a JSON schema, validate() is the publish gate. SYNTHETIC rows only."""
import copy

from backend.atlas import evidence, report_coach, report_plan as rp


def row(pid, mod, metric, value, unit, day, flag='above_personal_range', z=4.0, n=5, base=50.0, low=40.0, high=60.0, ev=None):
    return {'evidence_id': ev or f'{pid}{metric}{day}', 'report_id': f'rep-{pid}-{mod}', 'pipeline_id': pid, 'module_id': mod,
            'metric_id': metric, 'label': metric, 'value': value, 'unit': unit, 'baseline': base, 'baseline_low': low,
            'baseline_high': high, 'baseline_n': n, 'baseline_state': 'established', 'z': z, 'flag': flag, 'threshold_sd': 3,
            'quality': 'valid', 'date': day, 'source': 'synthetic_fixture', 'synthetic': True}


def report(pid, mod, rows, day):
    return {'report_id': f'rep-{pid}-{mod}', 'pipeline_id': pid, 'module_id': mod, 'title': f'{pid} {mod} (SYNTHETIC)',
            'role': 'comparison', 'measurement_date': day, 'created_at': day, 'quality': 'valid', 'source': 'synthetic_fixture',
            'revision': 1, 'evidence': rows}


HEALTH = {'synthetic': True, 'never_tested': ['TSH'], 'due_again': [], 'attention': [{
    'measure': 'Creatine kinase', 'system': 'inflammation', 'unit': 'U/L', 'tier': 'athlete', 'attention': 'act',
    'plain': 'Creatine kinase was 690 U/L, above the lab range.', 'reading': '',
    'latest': {'date': '2025-09-08', 'value': 690.0, 'role': 'testing'},
    'lab_range': {'low': 47, 'high': 513, 'check': 'above the lab range', 'source': 'lab'},
    'values_in_order': [['2025-08-04', 168.0, 'baseline'], ['2025-09-08', 690.0, 'testing']],
    'athlete_usual': {'mean': 152.5, 'low': 97.6, 'high': 207.4, 'baselines': 6, 'z': 29.4, 'status': 'outside'}}]}


def package():
    reps = [
        report('P01', 'biomarkers', [row('P01', 'biomarkers', 'bio.ck', 690.0, 'U/L', '2025-09-08', z=29.4, n=6)], '2025-09-08'),
        report('P01', 'hrv', [row('P01', 'hrv', 'hrv.rmssd', 38.0, 'ms', '2026-11-08', flag='below_personal_range', z=-4.2, n=2)], '2026-11-08'),
        report('P05', 'sleep', [row('P05', 'sleep', 'sleep.hours', 5.8, 'h', '2026-11-09', flag='below_personal_range', z=-3.5, n=6),
                                row('P05', 'sleep', 'wellness.sleep', 2.0, 'points', '2026-11-09', flag='below_personal_range'),
                                row('P05', 'sleep', 'wellness.stress', 2.0, 'points', '2026-11-09', flag='below_personal_range')], '2026-11-09'),
        report('P02', 'eeg', [row('P02', 'eeg', f'eeg.shared.channel.EEG {c}.total_band_power', v, 'uV2', '2026-11-10', z=5)
                              for c, v in (('C3', 11.0), ('C4', 12.0), ('Pz', 13.0))], '2026-11-10'),
    ]
    return evidence.build_athlete_package({'id': 'a1', 'name': 'Athlete (SYNTHETIC)'}, {'id': 't1', 'name': 'Team'}, reps, [],
                                          scope={}, health=copy.deepcopy(HEALTH))


def good_coach(plan):
    pri = plan['priority']
    hf = next(f for f in pri if f['pipeline_id'] == 'HF')
    hrv = next(f for f in pri if f['title'] == 'hrv.rmssd')
    sleep = next(f for f in pri if f['pipeline_id'] == 'P05')
    return {
        'overview': {'plain_english': 'SYNTHETIC test data. Creatine kinase is above the lab range and needs a doctor.',
                     'first_priority': 'Show the creatine kinase result to the team doctor.', 'main_uncertainty': 'Two-session HRV baseline.'},
        'priority_findings': [{'finding_id': f['finding_id'], 'headline': 'Changed', 'plain_english':
                               ('Creatine kinase was 690 U/L, above the lab range of 47 to 513.' if f is hf else 'Lower than usual.'),
                               'interpretation_status': 'health_review' if f is hf else 'ambiguous', 'alternatives': ['a', 'b'],
                               'evidence_strength': 'weak', 'action': 'Review.', 'next_check': 'Repeat in 2 weeks.', 'research_ids': []}
                              for f in pri],
        'optimization_opportunities': [{'title': 'Sleep opportunity', 'finding_ids': [sleep['finding_id']],
                                        'opportunity': 'More sleep.', 'how': 'Earlier bedtime.', 'measure': 'Sleep hours.'}],
        'integrated_patterns': [{'title': 'Recovery', 'finding_ids': [hrv['finding_id']], 'agreeing_ids': [hrv['finding_id'], sleep['finding_id']],
                                 'conflicting_ids': [], 'time_basis': 'Measured one day apart in November 2026.',
                                 'possible_explanation': 'Higher recovery demand.', 'alternatives': ['illness'],
                                 'what_would_discriminate': 'A repeat HRV week.'}],
        'actions': [{'horizon': 'now', 'type': 'clinician_review', 'action': 'Show the creatine kinase result to the team doctor.',
                     'linked_findings': [hf['finding_id']], 'general_guidance': '', 'monitor': 'Creatine kinase',
                     'reevaluation': 'Repeat after 3 easy days.', 'stop_or_escalate': 'Dark urine or weakness: urgent care.'},
                    {'horizon': 'now', 'type': 'coach_decision', 'action': 'Aim for 8 to 9 hours in bed.',
                     'linked_findings': [sleep['finding_id']], 'general_guidance': 'General sleep guidance, not computed for this athlete.',
                     'monitor': 'Sleep hours', 'reevaluation': 'After 7 nights.', 'stop_or_escalate': 'Persistent insomnia: refer.'}],
        'limitations': ['Two-session HRV baseline.'],
    }


def test_plan_priorities_reliability_same_sample_and_eeg_groups():
    plan = rp.build(package())
    pri = plan['priority']
    assert pri[0]['pipeline_id'] == 'HF' and pri[0]['class'] == 'lab_attention'          # lab range first
    assert pri[0]['relationships']['also_seen_in'] == ['P01'] and pri[0]['relationships']['origin_group']
    ck_p01 = next(f for f in plan['others'] if f['metric_id'] == 'bio.ck')
    assert ck_p01['relationships']['origin_group'] == pri[0]['relationships']['origin_group']   # one sample, two views
    assert not any(f['metric_id'] == 'bio.ck' for f in pri)                                 # not prioritised twice
    hrv = next(f for f in plan['priority'] + plan['others'] if f['metric_id'] == 'hrv.rmssd')
    assert hrv['interpretability']['baseline_reliability'] == 'preliminary'
    assert [rp.reliability(n) for n in (2, 3, 4, 5, None)] == ['preliminary', 'limited', 'limited', 'established', 'none']
    eeg = [f for f in pri + plan['others'] if f['pipeline_id'] == 'P02']
    assert len(eeg) == 1 and eeg[0]['channels'] == ['EEG C3', 'EEG C4', 'EEG Pz'] and len(eeg[0]['relationships']['members']) == 3
    wellness = [f for f in pri + plan['others'] if f['metric_id'].startswith('wellness.')]
    assert all(not f['relationships']['same_origin_as'] for f in wellness)   # equal values in one questionnaire are not one sample
    p02 = next(c for c in plan['coverage'] if c['pipeline_id'] == 'P02')
    assert {m['module_id']: m['state'] for m in p02['modules']}['reaction_time'] == 'planned'
    assert next(c for c in plan['coverage'] if c['pipeline_id'] == 'P04')['state'] == 'no reports'
    assert plan['synthetic'] and plan['data_age']['newest'] == '2026-11-10'
    assert 690.0 in rp.fact_numbers(pri[0]) and 513 in rp.fact_numbers(pri[0])


def test_publish_gate_passes_a_good_answer_and_names_each_failure():
    plan = rp.build(package())
    ok = rp.validate(plan, good_coach(plan))
    assert ok['status'] == 'checked', rp.problems(ok)

    def fails(mutate, check):
        c = good_coach(plan)
        mutate(c)
        v = rp.validate(plan, c)
        assert v['status'] == 'needs_review' and check in v['failed'], (check, v['failed'], rp.problems(v))

    fails(lambda c: c['priority_findings'].pop(), 'completeness')
    fails(lambda c: c['priority_findings'][0].update(plain_english='Creatine kinase was 790 U/L.'), 'metric_binding')
    fails(lambda c: c['priority_findings'][0].update(research_ids=['smith2099']), 'reference_binding')
    fails(lambda c: c['priority_findings'][0].update(interpretation_status='ambiguous'), 'safety')   # lab value stays a health review
    fails(lambda c: c['actions'].append({**c['actions'][0], 'action': 'Take 100 mg iron daily.'}), 'safety')
    fails(lambda c: c['overview'].update(plain_english='The athlete has iron deficiency.'), 'safety')
    fails(lambda c: c['overview'].update(plain_english='They are cleared to return to play.'), 'safety')
    fails(lambda c: c['actions'].append({**c['actions'][0], 'linked_findings': [], 'general_guidance': ''}), 'action_provenance')
    fails(lambda c: c['actions'].append({**c['actions'][1], 'general_guidance': ''}), 'action_provenance')   # 8 to 9 hours
    hf = plan['priority'][0]['finding_id']
    p01_ck = next(f for f in plan['others'] if f['metric_id'] == 'bio.ck')['finding_id']
    fails(lambda c: c['integrated_patterns'][0].update(agreeing_ids=[hf, p01_ck]), 'deduplication')
    fails(lambda c: c['integrated_patterns'][0].update(agreeing_ids=[hf, c['integrated_patterns'][0]['finding_ids'][0]],
                                                      time_basis='Same block.'), 'temporal')      # 2025-09 vs 2026-11
    fails(lambda c: c['integrated_patterns'][0].update(finding_ids=['F-nothere']), 'reference_binding')
    # negated wording is allowed
    c = good_coach(plan)
    c['overview']['plain_english'] += ' This does not mean the athlete has iron deficiency.'
    assert rp.validate(plan, c)['status'] == 'checked'
    assert rp.validate(plan, None)['status'] == 'needs_review'


def test_report_shows_the_coach_part_first_with_server_facts_and_the_chapters_after():
    pkg = package()
    plan = rp.build(pkg)
    coach = good_coach(plan)
    v = rp.validate(plan, coach)
    html = evidence.render_ai_report('rid', pkg, {'analysis_markdown': '## P01 Physiological\nText.', 'model': 'm'}, [],
                                     plan=plan, coach=coach, validation=v, coach_meta={'schema': rp.COACH_VERSION, 'attempts': 1})
    i = html.index
    assert i('id="overview"') < i('id="priority"') < i('id="opportunities"') < i('id="timeline"') < i('id="actions"') \
        < i('id="all-findings"') < i('id="chapters"') < i('P01 Physiological</h2>') < i('id="references"')
    assert 'traceability' not in html.lower()
    assert 'Checked.' in html and 'SYNTHETIC test data' in html and 'Needs attention' in html
    assert '<b>Lab range:</b> 47 to 513 U/L' in html                         # Layer A printed by the server
    assert 'Same sample also shown in P01' in html and 'preliminary baseline' in html
    assert 'Sports-dietitian review' not in html and 'Clinician / physiotherapist review' in html
    bad = copy.deepcopy(coach)
    bad['priority_findings'].pop()
    html = evidence.render_ai_report('rid', pkg, {'analysis_markdown': '', 'model': 'm'}, [], plan=plan, coach=bad,
                                     validation=rp.validate(plan, bad), coach_meta={})
    assert 'Draft: needs review' in html and 'Priority findings without an explanation' in html
    legacy = evidence.render_ai_report('rid', pkg, {'analysis_markdown': '## P01 Physiological\nText.', 'model': 'm'}, [])
    assert 'id="overview"' not in legacy and 'AI analysis of every pipeline' in legacy   # old saved reports unchanged
    assert report_coach.fact_html(plan['priority'][0]).count('<b>') >= 3


def test_coach_prompt_carries_the_spec_limits():
    p = rp.COACH_PROMPT
    for words in ('same_origin_as', 'no supplement, medication or hormone doses', 'Findings more than 6 weeks apart',
                  'planned modules' if False else 'Planned modules', 'SYNTHETIC', '100 to 200 words'):
        assert words in p
    assert set(rp.COACH_SCHEMA['required']) == {'overview', 'priority_findings', 'optimization_opportunities',
                                                'integrated_patterns', 'actions', 'limitations'}
    assert 'Same sample, one observation' in evidence.PROMPT and evidence.PROMPT_VERSION == 'atlas-ai-prompt/13'
    assert 'Follow-up and traceability' not in evidence.PROMPT and '[ref:plews2013]' in p


def test_references_list_every_source_used():
    pkg = package()
    plan = rp.build(pkg)
    coach = good_coach(plan)
    coach['priority_findings'][0]['plain_english'] += ' Hard exercise raises it for days [ref:brancaccio2007].'
    coach['priority_findings'][1]['research_ids'] = ['[ref:plews2013]']
    assert rp.validate(plan, coach)['status'] == 'checked'
    html = evidence.render_ai_report('rid', pkg, {'analysis_markdown': '## P01 Physiological\nHRV [ref:buchheit2014].', 'model': 'm'},
                                     [], plan=plan, coach=coach, validation=rp.validate(plan, coach), coach_meta={})
    refs = html.split('<h2 id="references">References</h2>')[1]
    for k in ('buchheit2014', 'brancaccio2007', 'plews2013'):
        assert f'id="ref-{k}"' in refs                          # chapters, inline coach markers and research_ids
    assert 'Creatine kinase lab range: lab' in refs and 'atlas-baseline/2' in refs
    assert 'General guidance: General sleep guidance, not computed for this athlete.' in refs
    assert refs.count('/api/v3/reports/rep-') == 4               # every pipeline report the analysis read
    assert 'research-cite' in html.split('id="opportunities"')[0]  # citations are linked inside the coach part
    bad = copy.deepcopy(coach)
    bad['priority_findings'][0]['plain_english'] += ' [ref:smith2099] (Jones et al., 2019).'
    v = rp.validate(plan, bad)
    assert v['status'] == 'needs_review' and len(v['checks']['reference_binding']['problems']) == 2
