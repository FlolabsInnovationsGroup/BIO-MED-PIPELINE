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
