"""Athlete Visualization Buddy (owner 2026-12-15 20:00Z): known answers for the athlete's direction over time, the
sessions in order, the plain sentences, the API on the SYNTHETIC biosignal fixtures and the front end."""
from pathlib import Path

import pytest
from scipy import stats

from backend.atlas import viz

from test_atlas_api import cli, wait  # noqa: F401
from test_biosignals import _athlete, _run, _shelf

ROOT = Path(__file__).resolve().parents[2]


def rep(pid, mod, rows, prog=None, date='2026-12-01', role='comparison', rid='r1'):
    return {'report_id': rid, 'pipeline_id': pid, 'module_id': mod, 'submodule': None, 'role': role, 'title': f'{pid} {mod}',
            'measurement_date': date, 'created_at': date + 'T08:00:00', 'evidence': rows, 'progression': prog or []}


def row(mid, value, z, flag=None, date='2026-12-01', mean=10.0, label=None):
    return {'metric_id': mid, 'label': label or mid, 'value': value, 'z': z, 'unit': 'u',
            'flag': flag or ('within_range_higher' if z >= 0 else 'within_range_lower'), 'baseline': mean,
            'baseline_low': mean - 3, 'baseline_high': mean + 3, 'baseline_n': 3, 'date': date, 'synthetic': True}


def prog(mid, files, test_file='T'):
    return {'metric_id': mid, 'baseline_files': files, 'test': {'file': test_file}}


def test_status_position_and_trend_known_answers():
    assert viz.status('above_personal_range', 4) == 'outside' and viz.status('below_personal_range', -3.2) == 'outside'
    assert viz.status('within_range_higher', 2.5) == 'near' and viz.status('within_range_lower', -2.0) == 'near'
    assert viz.status('within_range_higher', 1.99) == 'within' and viz.status('descriptive', None) == 'none'
    assert viz.position(0.99) == 'usual' and viz.position(-1.0) == 'below' and viz.position(1.5) == 'above'
    assert viz.trend([1, 2, 3, 4]) == {'n': 4, 'direction': 'too_few'}            # 4 sessions: no trend claimed
    t = viz.trend([1, 2, 3, 4, 5])                                                # perfectly rising: tau 1
    tau, p = stats.kendalltau(range(5), [1, 2, 3, 4, 5])
    assert t['direction'] == 'rising' and t['tau'] == 1.0 and t['p'] == round(p, 4) and p < 0.05
    assert viz.trend([5, 4, 3, 2, 1])['direction'] == 'falling'
    assert viz.trend([1, 3, 2, 3, 1])['direction'] == 'steady'                    # no clear order
    assert viz.trend([2, 2, 2, 2, 2]) == {'n': 5, 'direction': 'steady', 'tau': 0.0, 'p': 1.0}


def test_direction_uses_better_only_where_it_is_known():
    up, flat = {'direction': 'rising'}, {'direction': 'too_few'}
    assert viz.direction('better', up, 'below') == 'improving'          # a significant trend decides over the last position
    assert viz.direction('worse', up, 'above') == 'declining'
    assert viz.direction(None, up, 'above') == 'rising'                 # HRV, heart rate...: no "better" claimed
    assert viz.direction('better', flat, 'below') == 'declining'        # no trend: the latest test's position
    assert viz.direction('worse', flat, 'below') == 'improving'
    assert viz.direction('better', flat, 'usual') == 'steady'
    assert viz.direction('better', {'direction': 'steady'}, 'above') == 'improving'


def test_sessions_run_baselines_then_tests_in_date_order():
    files = [['B1', '2026-11-01', 10.0], ['B2', '2026-11-08', 11.0], ['B3', None, 12.0]]
    r1 = rep('P04', 'sprint', [row('sprint.vmax_m_s', 13.0, 1.5, date='2026-11-20')],
             [prog('sprint.vmax_m_s', files, 'T1')], date='2026-11-20', rid='a')
    r2 = rep('P04', 'sprint', [row('sprint.vmax_m_s', 14.0, 2.5, date='2026-12-01')],
             [prog('sprint.vmax_m_s', files + [['T1 as baseline', '2026-11-20', 13.0]], 'T2')], date='2026-12-01', rid='b')
    V = viz.build([r1, r2])
    m = V['metrics']['P04/sprint|sprint.vmax_m_s']
    assert [(s['kind'], s['label'], s['value']) for s in m['sessions']] == [
        ('baseline', 'B1', 10.0), ('baseline', 'B2', 11.0), ('baseline', 'B3', 12.0),
        ('test', 'T1', 13.0), ('test', 'T2', 14.0)]                    # T1 reused as a baseline is kept once
    assert m['trend']['n'] == 5 and m['trend']['direction'] == 'rising'
    assert m['higher_is'] == 'better' and m['direction'] == 'improving' and m['status'] == 'near'
    assert m['latest']['report_id'] == 'b' and m['latest']['z'] == 2.5
    assert 'Higher is better' in m['text'] and 'improvement' in m['text'] and 'close to its edge' in m['text']
    assert 'Across 5 sessions it is rising steadily' in m['text'] and 'on 1 Dec 2026' in m['text']


def test_pipeline_and_athlete_summaries_count_known_answers():
    rows = [row('sprint.time_s', 3.5, -4.0, 'below_personal_range', label='10 m time'),    # lower time = better
            row('sprint.vmax_m_s', 9.0, -3.5, 'below_personal_range', label='Top speed'),    # lower speed = worse
            row('hr.mean_bpm', 70, 1.2, label='Heart rate'),                                  # no better direction
            row('sprint.avg_speed_m_s', 7.0, 0.5, label='Average speed')]                     # about usual
    V = viz.build([rep('P04', 'sprint', rows), rep('P07', 'intake', [row('nutrition.fluid_ml', 5, 3.4, 'above_personal_range', date='2026-12-05')],
                                                   date='2026-12-05', rid='e'),
                   rep('P05', 'sleep', [], role='baseline', date='2026-11-10', rid='s')])
    p = next(x for x in V['pipelines'] if x['id'] == 'P04')
    assert p['n_metrics'] == 4 and p['outside'] == 2
    assert p['counts'] == {'improving': 1, 'declining': 1, 'rising': 1, 'falling': 0, 'steady': 1, 'unknown': 0}
    assert p['metric_keys'][0] == 'P04/sprint|sprint.time_s'               # outside first, largest |z| first
    assert p['text'].startswith('2 of 4 measures are outside the personal range')
    assert 'Biggest change: 10 m time (4 SD below usual)' in p['text']
    assert V['totals']['improving'] == 1 and V['totals']['declining'] == 1
    assert [x['id'] for x in V['pipelines']] == ['P04', 'P05', 'P07']    # a single-file pipeline is listed too
    assert next(x for x in V['pipelines'] if x['id'] == 'P05')['n_metrics'] == 0
    assert V['links'] == [{'a': 'P04', 'a_date': '2026-12-01', 'b': 'P07', 'b_date': '2026-12-05', 'days': 4}]
    cell = next(c for c in V['timeline'] if c['pipeline_id'] == 'P04')
    assert cell['test'] == 4 and cell['outside'] == 2 and cell['flagged'] == ['10 m time', 'Top speed']
    assert next(c for c in V['timeline'] if c['pipeline_id'] == 'P05')['single'] == 1
    assert V['synthetic'] is True and V['rules']['flag_sd'] == 3 and V['rules']['trend_min'] == 5
    hr = V['metrics']['P04/sprint|hr.mean_bpm']
    assert 'Whether higher is good here depends on context' in hr['text'] and 'A trend needs 5 sessions (1 so far)' in hr['text']


def test_each_event_keeps_its_own_line_over_time():
    run = rep('P11', 'event', [row('comp.time_s', 1072, -4, 'below_personal_range')], rid='run')
    run['title'] = 'Sport and event performance · running 5000 m comparison: S5'
    swim = rep('P11', 'event', [row('comp.time_s', 61.3, 0.5)], rid='swim')
    swim['title'] = 'Sport and event performance · swimming 100 m freestyle comparison: S5'
    V = viz.build([run, swim])
    assert set(V['metrics']) == {'P11/event|comp.time_s#running 5000 m', 'P11/event|comp.time_s#swimming 100 m freestyle'}
    assert V['metrics']['P11/event|comp.time_s#running 5000 m']['label'] == 'comp.time_s · running 5000 m'
    assert viz.context({'title': 'Muscle activity (surface EMG) comparison: emg_D'}) == ''


def test_no_comparison_value_says_so():
    V = viz.build([rep('P07', 'intake', [{**row('body.mass_kg', 70, 0), 'z': None, 'flag': 'not_available'}])])
    m = V['metrics']['P07/intake|body.mass_kg']
    assert m['status'] == 'none' and m['direction'] == 'unknown' and 'No personal range' in m['text']
    V = viz.build([rep('P04', 'strength', [{**row('strength.top_set_kg', 100, 0), 'z': None, 'flag': 'no_variance'},
                                           {**row('strength.reps', None, 0), 'z': None}])])
    assert 'no spread' in V['metrics']['P04/strength|strength.top_set_kg']['text']
    assert 'P04/strength|strength.reps' not in V['metrics']                     # a test without a value is left out


def test_api_shows_the_synthetic_biosignals_over_time(cli):
    ath = _athlete(cli)
    for k in 'ABC':
        _shelf(cli, ath, 'P03', 'emg', 'baseline', f'emg_{k}', 'vastus_lateralis_squat')
    _shelf(cli, ath, 'P03', 'emg', 'testing', 'emg_D', 'vastus_lateralis_squat')
    _run(cli, ath, 'P03', 'emg')
    V = cli.get(f'/api/v3/viz/athletes/{ath["id"]}').json()
    assert V['athlete']['id'] == ath['id'] and V['synthetic'] is True and 'never a cause' in V['note']
    m = V['metrics']['P03/emg|emg.rms_right_mv']
    assert [s['kind'] for s in m['sessions']] == ['baseline'] * 3 + ['test']
    assert [s['label'] for s in m['sessions'][:3]] == ['emg_A', 'emg_B', 'emg_C'] or all('emg_' in s['label'] for s in m['sessions'][:3])
    assert m['status'] == 'outside' and m['latest']['z'] < -3 and m['text']
    assert V['pipelines'][0]['id'] == 'P03' and V['pipelines'][0]['outside'] >= 1
    assert cli.get('/api/v3/viz/athletes/nobody').status_code == 404


def test_front_end_has_the_visualization_buddy_button_and_view():
    page = (ROOT / 'Index.html').read_text()
    assert 'data-buddy="viz"' in page and 'Athlete Visualization Buddy' in page and 'id="view-viz"' in page
    assert 'v2/viz.js' in page and 'v2/viz.css' in page
    # the fifth big button comes right after the other buddies, no images on it (owner 2026-12-15 07:46Z)
    btn = page.split('data-buddy="viz"')[1].split('</button>')[0]
    assert '<img' not in btn
    js = (ROOT / 'v2' / 'viz.js').read_text()
    assert '/v3/viz/athletes/' in js and 'may be related to' in js
    app = (ROOT / 'v2' / 'atlas.js').read_text()
    assert "viz: 'viz'" in app and "view === 'viz'" in app


def test_plain_english_has_no_statistics_words():                    # owner 2026-12-15 20:26Z
    assert [viz.size_words(z) for z in (0.5, 1.5, -2.5, 4, -12)] == [
        'about the same as usual', 'a little higher than usual', 'noticeably lower than usual', 'much higher than usual',
        'far lower than usual']
    assert viz.good_words(-4, 'worse') == ' (better)' and viz.good_words(4, 'worse') == ' (worse)'
    assert viz.good_words(4, None) == '' and viz.good_words(0.5, 'better') == ''
    files = [['B1', '2026-11-01', 10.0], ['B2', '2026-11-08', 11.0], ['B3', '2026-11-15', 10.5]]
    rows = [row('sprint.time_s', 9.0, -4.0, 'below_personal_range', label='10 m time'),
            row('hr.mean_bpm', 10.6, 0.4, label='Heart rate')]
    V = viz.build([rep('P04', 'sprint', rows, [prog('sprint.time_s', files), prog('hr.mean_bpm', files)]),
                   rep('P04', 'sprint', [], role='baseline', date='2026-11-20', rid='s')])
    t = V['metrics']['P04/sprint|sprint.time_s']['plain']
    assert t.startswith('At the latest test (1 Dec 2026), 10 m time was much lower than usual, which is better for this measure.')
    assert 'lower than every one of the 3 baseline sessions' in t and 'flagged for the coach' in t
    assert 'not enough sessions yet' in t and '(4 of 5)' in t
    h = V['metrics']['P04/sprint|hr.mean_bpm']['plain']
    assert 'about the same as usual.' in h and 'among the values seen in the 3 baseline sessions' in h
    for m in V['metrics'].values():
        assert not any(w in m['plain'] for w in (' SD', 'z-score', 'Kendall', ' p ', '±'))
    cell = next(c for c in V['timeline'] if c['date'] == '2026-12-01')
    assert cell['plain'] == ("On 1 Dec 2026, Endurance and performance tested 2 measures against this athlete's usual range. "
                             '1 changed enough to be flagged: 10 m time was much lower than usual (better). '
                             'The other 1 stayed within the usual range.')
    base = next(c for c in V['timeline'] if c['date'] == '2026-11-01')
    assert 'baseline values were recorded' in base['plain'] and 'nothing is judged on a baseline day' in base['plain']
    assert 'single file recorded' in next(c for c in V['timeline'] if c['date'] == '2026-11-20')['plain']
    p = V['pipelines'][0]
    assert p['plain'].startswith("1 of 2 measures moved far enough from this athlete's usual to be flagged.")
    assert 'Biggest moves: 10 m time was much lower than usual (better).' in p['plain'] and 'Latest data: 1 Dec 2026.' in p['plain']
