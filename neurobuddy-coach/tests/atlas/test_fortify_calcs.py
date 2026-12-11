"""Calculation fixes from the research review of 2026-12-11 (owner: keep the +/- k SD flags, make the maths correct).

Known answers by hand. All inputs are SYNTHETIC numbers written in this file.
"""
import pytest

from backend.atlas import baseline, render, sprint


# ------------------------------------------------------------------ shared baseline service
def test_baseline_after_test_is_left_out():
    h = [({'id': 'a'}, {'date': '2026-01-01'}), ({'id': 'b'}, {'date': '2026-03-01'}), ({'id': 'c'}, {'date': None})]
    kept, later, first = baseline.split_after_test(h, [{'date': '2026-02-01T08:00'}])
    assert [s['id'] for s, _ in kept] == ['a', 'c'] and [s['id'] for s, _ in later] == ['b'] and first == '2026-02-01'
    kept, later, first = baseline.split_after_test(h, [{'date': None}])
    assert len(kept) == 3 and later == [] and first is None


def test_flag_rule_unchanged_mean_3sd_ddof1():
    cfg = baseline.MetricConfig('m', 'M', 'u', threshold_sd=3.0)
    snap = baseline.fit(cfg, [('1', 10.0, 'valid'), ('2', 12.0, 'valid')])
    sd = 2 ** 0.5                                      # sample SD of 10 and 12 (ddof = 1)
    row = baseline.compare(cfg, 11.0 + 3 * sd + 0.01, 'valid', snap)
    assert snap.mean == pytest.approx(11.0) and snap.sd == pytest.approx(sd) and row['flag'] == 'above_personal_range'


# ------------------------------------------------------------------ charts
def test_nice_ticks_and_open_ranges():
    assert render.nice_ticks(0, 9.3) == [0, 2.5, 5, 7.5]      # step 2.325 rounds up to 2.5
    assert render.range_text(None, 5.0).startswith('no lower limit')


# ------------------------------------------------------------------ P04 sprint: quality per metric
def _entry(dist, splits):
    return sprint.clean_entry({'distance_m': dist, 'time_s': splits[-1][1], 'timing': 'gates',
                               'splits': [{'distance_m': d, 'time_s': t} for d, t in splits[:-1]]})


def test_short_sprint_limits_only_top_speed_metrics():
    from scipy.optimize import brentq
    pts = [(d, brentq(lambda t: float(sprint.position(t, 9.0, 1.2)) - d, 1e-6, 30)) for d in (5, 10, 20)]
    r = sprint.analyse_entry(_entry(20, pts))
    assert r['quality'] == 'valid'
    assert r['metric_quality']['sprint.vmax_m_s'] == 'limited' and r['metric_quality']['sprint.drf_pct'] == 'limited'
    assert 'sprint.tau_s' not in r['metric_quality'] and 'sprint.time_s' not in r['metric_quality']


# ------------------------------------------------------------------ connectors (PR 7 bugs)
def test_withings_sleep_notify_code_and_no_ai():
    from backend.atlas.connectors import withings
    assert withings.NOTIFY_APPLI == {1: 'weigh-ins', 4: 'sleep'}       # 44 is ECG in the Withings notify list
    assert withings.Withings.ai_allowed is False and '11.2' in withings.Withings.terms_note


def test_polar_nightly_recharge_and_profile_weight():
    from backend.atlas.connectors import polar
    assert {'NIGHTLY_RECHARGE', 'PHYSICAL_INFORMATION'} <= set(polar.WEBHOOK_EVENTS)
    p = polar.Polar()
    i = p._recharge({'date': '2026-12-01', 'heart_rate_variability_avg': 61, 'heart_rate_avg': 48, 'synthetic': True})
    assert i.kind == 'hrv' and i.summary['hrv_ms'] == 61 and i.summary['sleeping_hr'] == 48 and i.summary['resting_hr'] is None
    assert p._recharge({'date': '2026-12-01', 'heart_rate_variability_avg': 900}) is None     # implausible, nothing else
    w = p._weight({'weight': 72.4, 'modified': '2026-12-02T07:00:00', 'synthetic': True})
    assert w.kind == 'weight' and w.date == '2026-12-02' and w.summary['body_mass_kg'] == 72.4
    assert p._weight({'weight': 10, 'modified': '2026-12-02'}) is None
