"""Runs of a similar distance are one P11 event (owner 2027-01-01). All data SYNTHETIC."""
import pytest

from backend.atlas import competition as comp
from backend.atlas.connectors import mapping
from backend.atlas.connectors.base import Item

from test_atlas_api import cli  # noqa: F401
from test_auto_weather import ath, wx  # noqa: F401
from test_autofile import idle, jobs, look, on, shelves  # noqa: F401
from test_connector_autosync import _demo_env  # noqa: F401
from test_video_pairing import db, world  # noqa: F401


def event(m, known=(), sport='running'):
    return mapping.same_event(Item('i', 'activity', '2026-01-01', 't', {'sport': sport, 'distance_m': m}), known)


def test_five_percent_of_the_first_distance_known_answers():
    five = ['running_5_km_run']
    assert [event(m, five) for m in (4750, 4980, 5130, 5250)] == ['5 km run'] * 4
    assert [event(m, five) for m in (4749, 5251)] == ['4.7 km run', '5.3 km run']
    assert event(5130) == '5.1 km run'                                      # the first one names the event
    assert event(5160, ['running_5_km_run', 'running_5_2_km_run']) == '5.2 km run'   # the nearest
    assert event(1609.3, ['running_1500_m_run']) == '1609 m run'             # the mile is not the 1500 m
    assert event(91.4, ['swimming_100_m_swim'], 'swimming') == '91 m swim'   # 100 yards are not 100 m
    assert event(5000, ['cycling_5_km_ride', 'running_5_km_tempo', 'running_5000_m', 'day']) == '5 km run'     # another sport, or a name a person typed
    assert event(21097, ['running_21_1_km_run']) == '21.1 km run' and event(None, five) == ''


def test_the_group_does_not_creep():
    known = {'running_5_km_run'}
    for m in (5200, 5400, 5600):
        known.add(f'running_{mapping.slug(event(m, known))}')
    assert known == {'running_5_km_run', 'running_5_4_km_run'}               # 5.2 joins 5.0; 5.4 is 8 % from 5.0: new; 5.6 joins 5.4


@pytest.mark.parametrize('value, pct', [(None, 5), ('10', 10), ('0', 0), ('x', 5), ('nan', 5), ('-3', 0), ('90', 25)])
def test_the_one_setting(monkeypatch, value, pct):
    monkeypatch.delenv('ATLAS_SAME_DISTANCE_PCT', raising=False)
    if value:
        monkeypatch.setenv('ATLAS_SAME_DISTANCE_PCT', value)
    assert mapping.same_distance_pct() == pct
    assert event(5400, ['running_5_km_run']) == ('5 km run' if pct >= 10 else '5.4 km run')
    assert event(172, ['running_160_m_run']) == ('160 m run' if pct >= 10 else '172 m run')


def test_names_read_back():
    assert mapping.event_of('running_21_1_km_run') == ('running', '21.1 km run', 21100)
    assert mapping.event_of('other_timed_800_m_session') == ('other_timed', '800 m session', 800)
    assert mapping.event_of('rowing_2000_m_row') == ('rowing', '2000 m row', 2000)
    assert mapping.event_of('running_5_km_ride') is None and mapping.event_of(None) is None


def _session(m, s, date='2026-01-01'):
    v, _, _ = comp.ADAPTER.values_for(comp.ADAPTER.clean({'date': date, 'sport': 'running', 'event': '5 km run', 'distance_m': m, 'time_s': s}))
    v.pop('_metric_quality')
    return {'date': date, 'values': v}


def test_pace_is_compared_when_the_distances_differ():
    ids = lambda *d: {m.metric_id: m for m in comp.ADAPTER.metrics_for([{'sessions': [_session(m, 1500)]} for m in d])}  # noqa: E731
    same = ids(5000, 5050, 5010)
    assert not same['comp.time_s'].descriptive and same['comp.pace_s_per_km'].descriptive        # within 1 %: as before
    apart = ids(5000, 5100)
    assert 'comp.time_s' not in apart and not apart['comp.pace_s_per_km'].descriptive and apart['comp.pace_s_per_km'].higher_is == 'worse'
    lift = {'sessions': [{'values': {'comp.weight_kg': 100.0}}]}
    assert comp.ADAPTER.metrics_for([lift, lift]) is comp.ADAPTER.metrics


def test_a_shorter_run_is_not_a_personal_best():
    # 4800 m in 1460 s = 304.17 s/km; 5000 m in 1500 s = 300 s/km: less time, but slower
    b = comp.best_marks([_session(5000, 1500, '2026-01-01')], _session(4800, 1460, '2026-01-08'))
    assert b['paced'] and b['pb'] == pytest.approx(300) and b['pct_pb'] == pytest.approx(98.63, abs=.01)
    b = comp.best_marks([_session(5000, 1500, '2026-01-01')], _session(5000, 1460, '2026-01-08'))
    assert not b['paced'] and b['pb'] == 1460 and b['pct_pb'] == 100


def test_runs_of_about_5_km_make_one_comparison_on_pace(world):
    for k, (m, mins) in enumerate([(5020, 25), (4900, 24.5), (5130, 25.6), (5060, 23)]):
        world.run(f'r{k}', days=k - 4, distance=m, moving_time=mins * 60, title='Easy')
    world.run('far', days=0, distance=6000, title='Long')
    world.connect('intervals')
    got = sorted(shelves(world, 'event'), key=lambda s: s['measurement_date'])
    assert [s['role'] for s in got] == ['baseline'] * 3 + ['testing'] and {s['protocol'] for s in got} == {'running_5_km_run'}
    assert [x['name'] for x in look(world)['collecting']] == ['6 km run']
    assert len(jobs(world)) == 1
    idle(world)
    rid = next(r for r in world.c.get('/api/v3/reports').json()['reports'] if r['pipeline_id'] == 'P11' and r['role'] == 'comparison')['report_id']
    ev = {e['metric_id']: e for e in world.c.get(f'/api/v3/reports/{rid}/evidence').json()['evidence']}
    # 1500/5.02 = 298.80, 1470/4.9 = 300, 1536/5.13 = 299.42; the test 1380/5.06 = 272.73 s/km
    pace = ev['comp.pace_s_per_km']
    assert 'comp.time_s' not in ev and pace['value'] == pytest.approx(272.73, abs=.01) and pace['baseline'] == pytest.approx(299.41, abs=.01)
    assert pace['flag'] == 'below_personal_range'
    html = world.c.get(f'/api/v3/reports/{rid}/html').text
    assert 'The distances in this comparison run from' in html and 'so <strong>pace</strong> is' in html


def test_a_taken_out_run_is_filed_again_in_its_own_event(world):
    for k, m in enumerate((5000, 4900, 5130, 5200)):
        world.run(f'r{k}', days=k - 4, distance=m, title='Easy')
    world.connect('intervals')
    from test_autofile import change
    test = next(x for x in look(world)['filed'] if x['role'] == 'testing')
    assert change(world, test['id'], action='undo').status_code == 200
    assert change(world, test['id'], action='file', role='testing').status_code == 200
    assert {s['protocol'] for s in shelves(world, 'event')} == {'running_5_km_run'} and len(shelves(world, 'event')) == 4
