"""Owner 2026-12-12: research studies behind the implications of abnormal values, in every pipeline section and the
integrated analysis; the coach chat opens as a full-length window. Citations come only from the checked library."""
import re
from pathlib import Path

from backend.atlas import coach_chat, evidence, research

ROOT = Path(__file__).resolve().parents[2]


def _row(metric, value, z, flag):
    return {'evidence_id': 'abcd1234-ev1', 'report_id': 'r1', 'metric_id': metric, 'label': metric, 'unit': 'ms',
            'value': value, 'baseline': 60.0, 'baseline_low': 45.0, 'baseline_high': 75.0, 'z': z, 'flag': flag,
            'date': '2026-11-20'}


def _package():
    athlete, team = {'id': 'a', 'name': 'A'}, {'id': 't', 'name': 'T'}
    reps = [{'report_id': 'r1', 'pipeline_id': 'P01', 'module_id': 'hrv', 'title': 'HRV', 'role': 'comparison',
             'evidence': [_row('hrv.rmssd_ms', 40.2, -3.6, 'below_personal_range')]},
            {'report_id': 'r2', 'pipeline_id': 'P05', 'module_id': 'sleep', 'title': 'Sleep', 'role': 'comparison',
             'evidence': [_row('sleep.total_sleep_h', 5.1, -3.2, 'below_personal_range'),
                          _row('sleep.efficiency_pct', 88.0, 0.4, 'within_range_upper')]}]
    return evidence.build_athlete_package(athlete, team, reps, [], scope={})


def test_every_library_entry_is_complete_and_every_topic_points_at_real_entries():
    assert len(research.REFERENCES) >= 70
    for key, r in research.REFERENCES.items():
        assert re.fullmatch(r'[a-z0-9]+', key), key
        assert r['authors'] and r['title'] and r['journal'] and r['pages'] and 1950 < r['year'] <= 2026, key
        assert re.fullmatch(r'10\.\d{4,9}/\S+', r['doi']), key
        assert r['finding'] and len(r['finding']) < 220, key
        assert '—' not in r['finding'] + r['title']
    used = set()
    for tid, _label, rx, refs in research.TOPICS:
        re.compile(rx)
        assert refs and all(k in research.REFERENCES for k in refs), tid
        used.update(refs)
    assert used == set(research.REFERENCES)        # no orphan entries


def test_known_metrics_map_to_the_right_studies():
    def keys(m):
        return research.topic_for(m)[2]
    assert 'plews2013' in keys('hrv.rmssd_ms') and 'plews2013' in keys('heart.ln_rmssd')
    assert keys('heart.resting_hr_bpm') == ['buchheit2014', 'meeusen2013']
    assert 'dijk2009' in keys('eeg.delta_n3_uv2')            # sleep EEG, not waking EEG
    assert 'cajochen1995' in keys('eeg.rel_theta')            # resting EEG (P09)
    assert keys('eeg.alpha_peak_hz') == ['klimesch1999'] and keys('eeg.aperiodic_exponent') == ['donoghue2020']
    assert 'brancaccio2007' in keys('blood.ck') and 'brancaccio2007' in keys('inj.ck')
    assert 'sim2019' in keys('inj.ferritin') and keys('inj.vitd') == ['owens2018']
    assert 'tyler2001' in keys('scr.add_abd_ratio') and 'opar2015' in keys('scr.nordic_asym_pct')
    assert 'grindem2016' in keys('scr.hop_lsi_pct') and keys('scr.ybal_ant_diff_cm') == ['plisky2006']
    assert 'racinais2015' in keys('env.wbgt_est_c') and keys('env.altitude_m') == ['wehrlin2006']
    assert 'mountjoy2023' in keys('diet.ea_kcal_per_kg_ffm') and keys('diet.caffeine_mg_per_kg') == ['guest2021']
    assert 'samozino2016' in keys('sprint.f0_n_kg') and 'heiderscheit2011' in keys('gait.cadence_spm.pose2d')
    assert research.topic_for('vid.swim_stroke_rate_cpm') is None     # no checked study: no citation offered


def test_package_offers_checked_studies_per_section_and_for_the_integrated_analysis():
    pkg = _package()
    p01 = next(s for s in pkg['sections'] if s['pipeline_id'] == 'P01')
    p05 = next(s for s in pkg['sections'] if s['pipeline_id'] == 'P05')
    assert [e['key'] for e in p01['research']] == ['plews2013', 'buchheit2014', 'shaffer2017']
    first = p01['research'][0]
    assert first['cite_as'] == '[ref:plews2013]' and first['url'] == 'https://doi.org/10.1007/s40279-013-0071-8'
    assert first['short'] == 'Plews et al., 2013' and first['topics'] == ['Heart rate variability']
    assert p05['research'][0]['key'] == 'fullagar2015'
    lib = [e['key'] for e in pkg['research_library']]
    assert lib[:3] == ['plews2013', 'buchheit2014', 'shaffer2017'] and 'fullagar2015' in lib
    assert 'research' in evidence.PROMPT and 'never cite' in evidence.PROMPT and evidence.PROMPT_VERSION == 'atlas-ai-prompt/13'


def test_report_turns_markers_into_linked_references_and_drops_invented_ones():
    pkg = _package()
    md = ('## P01 Physiological\n### What it may mean\n- Lower HRV may be related to fatigue [ref:plews2013] [ref:buchheit2014].\n'
          '- Invented support [ref:smith2099]. Also (Jones et al., 2019) says so.\n'
          '## Integrated analysis: all pipelines together\n### Where the pipelines agree\n- Short sleep with low HRV [ref:fullagar2015].\n')
    html = evidence.render_ai_report('rid', pkg, {'analysis_markdown': md, 'model': 'm'}, [])
    assert 'href="https://doi.org/10.1007/s40279-013-0071-8"' in html and '(Plews et al.' in html and 'Buchheit, 2014)' in html
    assert 'smith2099' not in html and 'Jones et al., 2019' not in html
    refs = html.split('id="references"')[1]                    # owner 2026-12-16: every study used is in References
    assert 'Training adaptation and heart rate variability' in refs and 'doi.org/10.1007/s40279-013-0071-8' in refs
    assert '[ref:' not in html
    assert html.count('Research cited</h4>') == 2           # one list under P01, one under the integrated analysis
    assert 'Training adaptation and heart rate variability in elite endurance athletes' in html
    assert 'They were removed from the text above.' in html
    assert research.citation_warnings(md) == ['unchecked citation "(Jones et al., 2019)"', 'unknown reference "smith2099"']
    # markers (and their years) never trip the number check
    assert evidence.unmatched_numbers('HRV 40.2 ms fell [ref:plews2013].', pkg) == []


def test_chat_shows_checked_citations_as_readable_text_and_links():
    assert 'never cite from memory' in coach_chat.PROMPT or 'never write author names' in coach_chat.PROMPT
    t = coach_chat.turn_out({'role': 'assistant', 'data': {
        'pipelines': [{'pipeline_id': 'P01', 'name': 'P', 'abnormal': 'HRV lower than usual.',
                       'interpretation': 'May be tiredness from training [ref:plews2013] [ref:fake1].'}],
        'combined': 'Short sleep and low HRV together [ref:fullagar2015].', 'reply': 'Rest more [ref:walsh2021].',
        'options': [], 'coach_questions': []}})
    assert t['pipelines'][0]['interpretation'] == 'May be tiredness from training (Plews et al., 2013).'
    assert t['combined'].endswith('(Fullagar et al., 2015).')
    assert 'href="https://doi.org/10.1136/bjsports-2020-102025"' in t['reply_html']
    assert [r['key'] for r in t['research']] == ['plews2013', 'fullagar2015', 'walsh2021']
    assert t['citation_warnings'] == ['unknown reference "fake1"']


def test_old_packages_get_research_for_the_chat_without_changing_the_stored_package():
    pkg = _package()
    old = {k: v for k, v in pkg.items() if k not in ('research_library', 'research_note')}
    old['sections'] = [{k: v for k, v in s.items() if k != 'research'} for s in pkg['sections']]
    fixed = evidence.ensure_research(old)
    assert 'research_library' in fixed and 'research_library' not in old and 'research' not in old['sections'][0]
    assert '[ref:plews2013]' in coach_chat.system_blocks(old, '')[1]['text']


def test_chat_opens_full_length_with_a_full_window_toggle_and_the_report_reachable():
    html = (ROOT / 'Index.html').read_text(encoding='utf-8')
    css = (ROOT / 'v2' / 'atlas.css').read_text(encoding='utf-8')
    js = (ROOT / 'v2' / 'atlas.js').read_text(encoding='utf-8')
    assert 'id="ai-chat-full"' in html and 'id="ai-drawer-toggle"' in html
    assert re.search(r'\.ai-chat\{[^}]*height:calc\(100vh - 40px\)', css)
    assert '.ai-workspace.full{position:fixed;inset:0' in css
    assert "setChatFull" in js and "e.key === 'Escape'" in js and 'Research behind this answer' in js
