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


# ------------------------------------------------------------------ P01 HRV
def _rr_series(rr, normal=None):
    t, out = 0.0, []
    for k, v in enumerate(rr):
        t += v / 1000.0
        out.append((t, v, True if normal is None else normal[k]))
    return out


def test_hrv_filter_follows_a_real_change_of_rhythm():
    from backend.atlas import hrv
    rr = [1000.0] * 60 + [700.0] * 60            # a genuine step from 60 to ~86 bpm (SYNTHETIC)
    f = hrv.features(_rr_series(rr), hrv.clean_params({'window_s': 0}))
    # old rule (compare with last KEPT beat) rejected all 60 beats after the step; the local median rejects 3
    assert f['exclusion_reasons']['sudden_change'] == 3 and f['n_nn'] == 117


def test_hrv_valid_only_with_5_percent_or_fewer_corrected():
    from backend.atlas import hrv
    P = hrv.clean_params({'window_s': 0})
    ok = [800.0] * 200
    for k in range(5, 200, 20):                  # 10 lone long beats in 200 = 5 %
        ok[k] = 1100.0
    assert hrv.features(_rr_series(ok), P)['quality'] == 'valid'
    bad = list(ok)
    bad[198] = 1100.0                            # 11 in 200 = 5.5 %
    assert hrv.features(_rr_series(bad), P)['quality'] == 'limited'


def test_lf_and_hf_never_share_a_bin():
    from backend.atlas import hrv
    import numpy as np
    t = np.cumsum(np.full(400, 0.8))
    rr = 800 + 30 * np.sin(2 * np.pi * 0.15 * t)  # all power sits on the 0.15 Hz edge (SYNTHETIC)
    f = hrv.features(_rr_series(list(rr)), hrv.clean_params({'window_s': 300}))['frequency']
    total = sum(p for fr, p in f['psd'] if 0.04 <= fr < 0.40) * f['resolution_hz']
    assert f['hrv.lf_ms2'] + f['hrv.hf_ms2'] == pytest.approx(total, rel=1e-9)


def _cpet(rise_per_s, plateau_s=0, hr_end=185, n=600, hr_peak_mid=None):
    rows = ['# synthetic: true', '# body_mass_kg: 70', 'time_s,vo2_ml_min,hr_bpm,workload_w,phase']
    for t in range(0, n + 1, 5):
        v = 1000 + rise_per_s * min(t, n - plateau_s)
        hr = 100 + (hr_end - 100) * t / n
        if hr_peak_mid:                          # HR peaks halfway, then sags to hr_end (stopped well below max)
            hr = 100 + (hr_peak_mid - 100) * t / (n / 2) if t <= n / 2 else hr_peak_mid - (hr_peak_mid - hr_end) * (t - n / 2) / (n / 2)
        rows.append(f'{t},{v:.1f},{hr:.1f},{100 + t / 4:.1f},exercise')
    for t in range(n + 5, n + 125, 5):
        rows.append(f'{t},{1500:.1f},{hr_end - (t - n) * 0.5:.1f},50,recovery')
    return '\n'.join(rows)


def test_vo2_plateau_threshold_scales_to_a_gentle_ramp():
    from backend.atlas import vo2
    # VO2 rises a steady 100 mL/min every 30 s to the end: no plateau, but under Taylor's fixed 150 mL/min
    r = vo2.cpet_features(vo2.load(_cpet(100 / 30), 'auto'), 30.0)
    assert r['plateau']['delta'] == pytest.approx(100, abs=1) and r['plateau']['threshold'] == pytest.approx(50, abs=1)
    assert r['label'] == 'VO2peak'
    flat = vo2.cpet_features(vo2.load(_cpet(100 / 30, plateau_s=60), 'auto'), 30.0)
    assert flat['label'] == 'VO2max'


def test_hrr60_not_compared_when_exercise_ended_below_peak_hr():
    from backend.atlas import vo2
    r = vo2.cpet_features(vo2.load(_cpet(100 / 30), 'auto'), 30.0)
    assert r['values']['hr.recovery_60s_bpm'] == pytest.approx(30, abs=1) and r['metric_quality'] == {}
    low = vo2.cpet_features(vo2.load(_cpet(100 / 30, hr_end=150, hr_peak_mid=190), 'auto'), 30.0)
    assert low['metric_quality'] == {'hr.recovery_60s_bpm': 'limited'} and '90 %' in low['hr_note']


def _hr_file(peak, end):
    rows = ['# synthetic: true', 'time_s,hr_bpm,phase']
    rows += [f'{t},60,rest' for t in range(0, 121, 5)]
    for t in range(125, 725, 5):                 # HR climbs to `peak` at 420 s, then drifts to `end` at 720 s
        h = 60 + (peak - 60) * (t - 120) / 300 if t <= 420 else peak - (peak - end) * (t - 420) / 300
        rows.append(f'{t},{h:.1f},exercise')
    rows += [f'{t},{end - (t - 720) * 0.5:.1f},recovery' for t in range(725, 865, 5)]
    return '\n'.join(rows)


def test_cardio_hrr_needs_exercise_to_end_near_peak():
    from backend.atlas import cardio
    ok = cardio.features(cardio.parse(_hr_file(180, 178)))
    assert ok['metric_quality'] == {} and ok['values']['hr.hrr60_bpm'] is not None
    low = cardio.features(cardio.parse(_hr_file(180, 150)))     # 150 < 0.9 x 180
    assert low['metric_quality']['hr.hrr60_bpm'] == 'limited' and any('90 %' in n for n in low['notes'])


def test_line_chart_draws_a_dashed_fitted_curve():
    svg = render.line_svg([(1, 1.0), (2, 2.0)], title='t', x_label='x', y_label='y', overlays=[[(1, 0.5), (2, 3.0)]])
    assert 'stroke-dasharray' in svg


# ------------------------------------------------------------------ P02 / P09 EEG
def test_alpha_peak_is_none_without_a_peak_and_refined_with_one():
    import numpy as np
    from neurobuddy_v2.legacy_combined import alpha_peak
    f = np.arange(0, 30.25, 0.25)
    assert alpha_peak(f, 1 / (1 + f)) is None                  # 1/f only: no alpha peak (the old code said 8 Hz)
    psd = 1 / (1 + f) + np.exp(-((f - 10.1) ** 2) / 0.5)
    assert alpha_peak(f, psd) == pytest.approx(10.1, abs=0.06)  # between bins, found by the parabola


def test_eeg_spectrum_leaves_artefact_segments_out():
    import numpy as np
    from neurobuddy_v2.legacy_combined import eeg_statistics
    fs, t = 250.0, np.arange(0, 120, 1 / 250.0)
    x = 20e-6 * np.sin(2 * np.pi * 10 * t) + np.random.default_rng(1).normal(0, 2e-6, t.size)   # SYNTHETIC
    clean = eeg_statistics(x, fs)
    y = x.copy()
    y[int(30 * fs):int(31 * fs)] += 2e-3                       # one 1 s electrode pop, 100x the signal
    pop = eeg_statistics(y, fs)
    assert pop['spectral_segments_rejected'] >= 1
    assert pop['alpha_power'] == pytest.approx(clean['alpha_power'], rel=0.1)
    assert pop['delta_power'] < 3 * clean['delta_power']



def test_erd_averages_power_over_trials_before_the_percentage(tmp_path):
    import mne
    import numpy as np
    from neurobuddy_v2 import analysis
    from neurobuddy_v2.events import Event
    fs = 250.0
    amp = [0.1e-6, 2e-6]                      # trial 1 tiny mu, trial 2 large (SYNTHETIC)
    post = [0.3e-6, 1e-6]                     # trial 1 +800 % power, trial 2 -75 %
    t = np.arange(0, 40, 1 / fs)
    x = np.zeros_like(t)
    onsets = [10.0, 25.0]
    for on, a, b in zip(onsets, amp, post):
        pre_m = (t >= on - 1.5) & (t < on - 0.25)
        post_m = (t >= on + 0.5) & (t < on + 2.5)
        x[pre_m] = a * np.sin(2 * np.pi * 10 * t[pre_m])
        x[post_m] = b * np.sin(2 * np.pi * 10 * t[post_m])
    raw = mne.io.RawArray(np.vstack([x, x]), mne.create_info(['C3', 'C4'], fs, ['eeg', 'eeg']), verbose='ERROR')
    ev = [Event(on, None, None, 'x', 'left_hand', 'motor', 'test', i) for i, on in enumerate(onsets)]
    for e in ev:
        e.alignment = 'verified_within_recording'
    r = analysis.motor(raw, raw, ev, tmp_path, ['C3', 'C4'], 'imagery')
    got = r['metrics']['per_condition']['left_hand']['C3_mu_mean_erd_ers_pct']
    pre_p = np.mean([a ** 2 for a in amp]); post_p = np.mean([b ** 2 for b in post])
    assert got == pytest.approx(100 * (post_p - pre_p) / pre_p, rel=0.05)   # about -73 %; per-trial mean said about +360 %


# ------------------------------------------------------------------ P04 / P11
def test_sprint_fits_the_clock_start_delay_from_4_points():
    from scipy.optimize import brentq
    true = [(d, brentq(lambda t: float(sprint.position(t, 9.0, 1.2)) - d, 1e-6, 30)) for d in (5, 10, 20, 30)]
    late = [(d, t - 0.25) for d, t in true]      # gates start the clock 0.25 s after the first movement (SYNTHETIC)
    m = sprint.fit_profile(late, fit_shift=True)
    assert m['shift_s'] == pytest.approx(0.25, abs=1e-3) and m['vmax'] == pytest.approx(9.0, abs=1e-3)
    assert m['tau'] == pytest.approx(1.2, abs=1e-3)
    naive = sprint.fit_profile(late)
    assert naive['f0'] > 1.2 * m['f0']           # without the shift F0 is inflated


def test_p11_e1rm_follows_p04_rules():
    from backend.atlas import competition as comp
    AD = comp.ADAPTER
    v, _, _ = AD.values_for(AD.clean({'sport': 'weightlifting', 'event': 'Back squat', 'weight_kg': 100, 'reps': 12}))
    assert v['comp.e1rm_kg'] is None and v['_metric_quality'] == {'comp.weight_kg': 'limited'}
    v, _, _ = AD.values_for(AD.clean({'sport': 'weightlifting', 'event': 'Snatch', 'weight_kg': 80, 'reps': 3}))
    assert v['comp.e1rm_kg'] is None
    v, _, _ = AD.values_for(AD.clean({'sport': 'weightlifting', 'event': 'Back squat', 'weight_kg': 150, 'reps': 1}))
    assert v['comp.e1rm_kg'] == 150 and v['_metric_quality'] == {}


def test_pace_is_shown_but_never_flagged():
    cfg = baseline.MetricConfig('p', 'Pace', 's/km', descriptive=True)
    snap = baseline.fit(cfg, [('1', 300.0, 'valid'), ('2', 302.0, 'valid')])
    row = baseline.compare(cfg, 250.0, 'valid', snap)
    assert row['flag'] == 'descriptive' and row['delta'] == pytest.approx(-51.0)


def test_riegel_stops_at_the_half_marathon():
    from backend.atlas import endurance
    e = endurance.clean_entry({'distance_m': 42195, 'duration_s': 3 * 3600, 'effort': 'race'})
    assert endurance.analyse_entry(e)['values']['endurance.riegel_10k_s'] is None


# ------------------------------------------------------------------ P05 / P06 / P09
def test_single_rating_item_needs_two_points_to_flag():
    cfg = baseline.MetricConfig('recovery.prs', 'PRS', 'points', min_change=2.0)
    snap = baseline.fit(cfg, [('1', 7.0, 'valid'), ('2', 7.0, 'valid'), ('3', 7.0, 'valid'), ('4', 7.2, 'valid')])
    assert baseline.compare(cfg, 6.0, 'valid', snap)['flag'] == 'within_range_lower'      # z about -8.5, but only 1.05 points
    assert baseline.compare(cfg, 5.0, 'valid', snap)['flag'] == 'below_personal_range'


def test_day_sleep_midpoint_does_not_jump_negative():
    from backend.atlas import recovery
    a = recovery.SLEEP
    v, _, _ = a.values_for(a.clean({'bedtime': '09:00', 'wake_time': '17:00', 'sleep_h': 7}))
    assert v['sleep.midpoint_h'] == pytest.approx(13.0)
    v, _, _ = a.values_for(a.clean({'bedtime': '19:00', 'wake_time': '04:00', 'sleep_h': 8}))
    assert v['sleep.midpoint_h'] == pytest.approx(-0.5)


def test_hop_lsi_note_only_after_acl():
    from backend.atlas import injury
    A = injury.SCREEN
    _, notes, _ = A.values_for(A.clean({'hop_left_cm': 150, 'hop_right_cm': 120}))
    assert not any('Hop limb symmetry' in n for n in notes)
    _, notes, _ = A.values_for(A.clean({'hop_left_cm': 150, 'hop_right_cm': 120, 'previous_injury': 'Right ACL reconstruction 2025'}))
    assert any('Hop limb symmetry 80 %' in n for n in notes)


# ------------------------------------------------------------------ P07 / P08
def test_reference_intakes_by_age():
    from backend.atlas import nutrition
    assert nutrition.dri_for('magnesium_mg', 'male', 35) == 420 and nutrition.dri_for('magnesium_mg', 'male', None) == 400
    assert nutrition.dri_for('calcium_mg', 'female', 16) == 1300 and nutrition.dri_for('iron_mg', 'female', 55) == 8


def test_jet_lag_east_is_slower_and_dst_is_not_a_zone():
    from backend.atlas import environment as env
    assert env.adapt_days(9, 'eastward') == 8 and env.adapt_days(9, 'westward') == 7 and env.adapt_days(4.5, 'eastward') == 5


def test_dst_change_during_a_flight_is_not_a_time_zone():
    from backend.atlas import environment as env
    from test_p08_environment import LON
    # inside one zone across the October clock change: 00:30 BST -> 02:00 GMT is 2.5 h and 0 zones (was -1)
    f = env.flight_summary({'from_id': LON, 'to_id': LON, 'depart_local': '2026-10-25T00:30', 'arrive_local': '2026-10-25T02:00'}, None)
    assert f['flight_h'] == pytest.approx(2.5) and f['shift_h'] == 0


def test_heat_index_and_wbgt_only_where_they_apply():
    from backend.atlas import environment as env
    from test_p08_environment import LON
    A = env.ADAPTER
    v, _, _ = A.values_for(A.clean({'date': '2026-12-04', 'place_id': LON, 'weather': {'temp_c': 5, 'rh_pct': 80}}))
    assert v['env.heat_index_c'] is None and v['env.wbgt_est_c'] is not None
    v, _, _ = A.values_for(A.clean({'date': '2026-12-04', 'place_id': LON, 'setting': 'indoor', 'weather': {'temp_c': 30, 'rh_pct': 50}}))
    assert v['env.heat_index_c'] is not None and v['env.wbgt_est_c'] is None
