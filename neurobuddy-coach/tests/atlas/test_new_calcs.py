"""New calculations added 2026-12-11 after the review (owner: add them once the fixes are validated).

Known answers by hand or from well-known properties. All inputs are SYNTHETIC numbers written in this file.
"""
import math

import numpy as np
import pytest

from backend.atlas import hrv


def _rr_series(rr):
    t, out = 0.0, []
    for v in rr:
        t += v / 1000.0
        out.append((t, float(v), True))
    return out


P0 = hrv.clean_params({'window_s': 0})


# ------------------------------------------------------------------ P01 HRV: Poincare and DFA alpha1
def test_poincare_known_answer():
    rr = [800.0 + 40 * math.sin(2 * math.pi * i / 50) + (10 if i % 2 else -10) for i in range(200)]
    v = hrv.features(_rr_series(rr), P0)['values']
    d = [b - a for a, b in zip(rr, rr[1:])]
    sd1 = math.sqrt(statistics_var(d) / 2)       # Brennan 2001: SD1^2 = var(successive differences) / 2
    assert v['hrv.sd1_ms'] == pytest.approx(sd1)
    assert v['hrv.sd2_ms'] == pytest.approx(math.sqrt(2 * v['hrv.sdnn_ms'] ** 2 - sd1 ** 2))


def statistics_var(x):
    import statistics
    return statistics.variance(x)


def test_dfa_alpha1_white_noise_and_random_walk():
    rng = np.random.default_rng(7)
    white = 800 + 20 * rng.standard_normal(4000)
    walk = 800 + np.cumsum(rng.standard_normal(4000))
    assert hrv.dfa_alpha1(list(white)) == pytest.approx(0.5, abs=0.1)     # uncorrelated
    assert hrv.dfa_alpha1(list(walk)) == pytest.approx(1.5, abs=0.12)     # Brownian
    assert hrv.dfa_alpha1(list(white[:20])) is None                       # 20 beats: only 2 scales have 4 boxes


# ------------------------------------------------------------------ P01 lactate: modified Dmax
def test_modified_dmax_starts_after_the_first_rise():
    from backend.atlas import lactate
    xs = [100, 150, 200, 250, 300, 350, 400]
    ys = [1.0, 1.1, 1.3, 1.9, 2.8, 4.4, 7.0]     # first rise > 0.4 is 1.3 -> 1.9, so the chord starts at 200 W
    assert lactate.moddmax_start(ys) == 2
    d, m = lactate.dmax(xs, ys), lactate.dmax(xs, ys, 2)
    assert 200 < d < m < 400                     # the shorter chord moves the threshold to a higher intensity
    # by hand: farthest point of the same cubic from the 200-400 W chord
    c = np.polyfit(xs, ys, 3)
    g = np.linspace(200, 400, 2001)
    dist = ((ys[-1] - ys[2]) * g - 200 * np.polyval(c, g)) / math.hypot(ys[-1] - ys[2], 200)
    assert m == pytest.approx(g[np.argmax(dist)], abs=1e-9)


# ------------------------------------------------------------------ P07: energy availability and weight trend
def test_energy_availability_known_answer():
    from backend.atlas import foods, nutrition
    AD = nutrition.ADAPTER
    e = AD.clean({'date': '2026-12-01', 'body_mass_kg': 60, 'body_fat_pct': 20, 'body_fat_method': 'dxa',
                  'training_kcal': 800, 'foods': [{'fdc_id': '173944', 'grams': 500}]})
    v, notes, _ = AD.values_for(e)
    kcal = foods.get('173944')['n']['energy_kcal'] * 5
    assert v['diet.ea_kcal_per_kg_ffm'] == pytest.approx((kcal - 800) / 48)          # FFM = 60 x 0.8 = 48 kg
    assert any('Energy availability' in n for n in notes) == ((kcal - 800) / 48 < 30)
    e = AD.clean({'date': '2026-12-01', 'body_mass_kg': 60, 'training_kcal': 800, 'foods': [{'fdc_id': '173944', 'grams': 500}]})
    assert AD.values_for(e)[0]['diet.ea_kcal_per_kg_ffm'] is None                     # no body fat: no FFM


def test_weight_7_day_mean():
    from backend.atlas import nutrition
    days = [('2026-12-01', 70.0), ('2026-12-03', 71.0), ('2026-12-07', 72.0), ('2026-12-09', 70.0)]
    m = dict(nutrition.weight_means(days))
    assert m['2026-12-07'] == pytest.approx(71.0)                # 1st, 3rd and 7th are within 7 days
    assert m['2026-12-09'] == pytest.approx((71 + 72 + 70) / 3)  # the 1st has left the window


# ------------------------------------------------------------------ P05: weekly HRV and sleep regularity
def test_rolling_ln_rmssd_mean_and_cv():
    import statistics
    from backend.atlas import recovery
    days = [('2026-12-01', 4.0), ('2026-12-02', 4.2), ('2026-12-03', 3.8), ('2026-12-09', 4.4)]
    r = {d: (m, cv, n) for d, m, cv, n in recovery.rolling_ln_rmssd(days)}
    assert r['2026-12-03'][0] == pytest.approx(4.0) and r['2026-12-03'][2] == 3
    assert r['2026-12-03'][1] == pytest.approx(statistics.stdev([4.0, 4.2, 3.8]) / 4.0 * 100)
    assert r['2026-12-09'] == (pytest.approx(4.1), None, 2)          # 12-03 is 6 days back (inside), 12-01/02 are out


def test_sleep_regularity_index():
    from backend.atlas import recovery
    same = [('2026-12-01', 23 * 60, 7 * 60), ('2026-12-02', 23 * 60, 7 * 60), ('2026-12-03', 23 * 60, 7 * 60)]
    sri, pairs = recovery.sleep_regularity_index(same)
    # pairs (12-01, 12-02) and (12-02, 12-03); day 12-03 has no night to 12-04, so 23:00-24:00 differs on that pair
    assert pairs == 2 and sri == pytest.approx(200 * (1440 + 1380) / 2880 - 100)
    nights = [('2026-12-02', 23 * 60, 7 * 60), ('2026-12-03', 1 * 60, 9 * 60)]
    sri, pairs = recovery.sleep_regularity_index(nights)
    # 12-02: in bed 00:00-07:00 and 01:00-... no: 23:00-24:00 (night to 12-03 starts 01:00 on 12-03, so 12-02 has only
    # 00:00-07:00); 12-03: in bed 01:00-09:00. Differ 00:00-01:00 and 07:00-09:00 = 180 minutes.
    assert pairs == 1 and sri == pytest.approx(200 * (1440 - 180) / 1440 - 100)


def test_critical_speed_recovers_known_cs_and_d_prime():
    from backend.atlas import endurance as en
    # SYNTHETIC efforts made from CS 4.5 m/s and D' 200 m: the fit must give them back exactly
    fit = en.critical_speed([(t, 4.5 * t + 200) for t in (180, 420, 720)])
    assert fit['cs_m_s'] == pytest.approx(4.5) and fit['d_prime_m'] == pytest.approx(200) and fit['r2'] == pytest.approx(1)
    # two efforts: exact line, no R2; outside 2-20 min dropped; durations too close -> None
    two = en.critical_speed([(180, 1010), (720, 3440), (60, 400)])
    assert two['n'] == 2 and two['r2'] is None and two['cs_m_s'] == pytest.approx(4.5)
    assert en.critical_speed([(300, 1550), (360, 1820)]) is None


def test_critical_speed_card_uses_history_within_60_days():
    from backend.atlas import endurance as en

    def sess(d, t, dist, effort='time_trial'):
        return {'date': d, 'detail': {'entry': {'date': d, 'duration_s': t, 'distance_m': dist, 'effort': effort}}}
    hist = [sess('2026-08-01', 300, 1550),            # more than 60 days before: dropped
            sess('2026-11-01', 180, 4.5 * 180 + 200), sess('2026-11-10', 720, 4.5 * 720 + 200),
            sess('2026-11-12', 600, 2000, 'steady')]  # not an all-out effort: dropped
    html = en.EnduranceAdapter._cs_html({'_history_sessions': hist, 'sessions': [sess('2026-11-20', 420, 4.5 * 420 + 200)]})
    assert '4.50 m/s' in html and '200 m' in html and '3 efforts' in html and '16.2 km/h' in html


# ---------------------------------------------------------------- round 2 (owner 2026-12-11 05:48Z)
def test_t30_and_end_pct_max_known_answer():
    from backend.atlas import cardio
    # SYNTHETIC: HR = 160 exp(-(t)/50) after exercise -> ln HR slope -1/50 -> T30 = 50 s exactly
    rec = [(100 + t, 160 * math.exp(-t / 50)) for t in range(0, 121, 5)]
    assert cardio.t30_fit(rec, 100)['t30_s'] == pytest.approx(50)
    assert cardio.t30_fit(rec[:3], 100) is None                     # too short
    assert cardio.end_pct_max(171, 180) == pytest.approx(95) and cardio.end_pct_max(171, 180, 190) == pytest.approx(90)


def test_o2_pulse_known_answer():
    from backend.atlas import vo2
    means = [(30.0, 3.0, 5), (60.0, 3.6, 5)]                       # L/min
    hr = [(t, 150.0) for t in range(0, 61, 5)]
    out = vo2.o2_pulse_series(means, hr, 30.0, 'L/min', None)
    assert out[0][1] == pytest.approx(20.0) and out[1][1] == pytest.approx(24.0)
    assert vo2.o2_pulse_series(means, hr, 30.0, 'mL/kg/min', None) == []   # relative VO2 without mass: no O2 pulse


def test_hrv_hr_pattern_known_answer():
    from backend.atlas import recovery as rc
    days = [f'2026-11-0{k}' for k in range(1, 7)]
    lnr = list(zip(days, [4.0, 4.0, 4.0, 4.4, 4.4, 4.4]))
    rhr = list(zip(days, [50.0, 50.0, 50.0, 45.0, 45.0, 45.0]))
    pat = rc.hrv_hr_pattern(lnr, rhr)
    d, x, y, n = pat[-1]                                          # last 7 days = all 6 mornings -> equals the overall mean
    assert d == '2026-11-06' and n == 6 and x == pytest.approx(0) and y == pytest.approx(0)
    assert pat[0][0] == '2026-11-03' and pat[0][1] == pytest.approx((50 - 47.5) / 47.5 * 100)


def test_aperiodic_fit_and_alpha_cog_known_answer():
    from neurobuddy_v2.legacy_combined import aperiodic_fit, alpha_cog
    f = np.arange(0.25, 50, 0.25)
    psd = 10 ** 1.5 * f ** -2.0                                    # pure 1/f^2: exponent 2, offset 1.5
    ap = aperiodic_fit(f, psd)
    assert ap['exponent'] == pytest.approx(2.0) and ap['offset'] == pytest.approx(1.5)
    assert alpha_cog(f, psd) is None                               # nothing above the 1/f line
    bump = psd + 5 * np.exp(-0.5 * ((f - 10.0) / 0.8) ** 2)        # symmetric alpha bump at 10 Hz
    assert alpha_cog(f, bump) == pytest.approx(10.0, abs=0.05)


def test_eeg_rejection_summary():
    from backend.atlas import injury
    bad = [np.array([False, False])] * 25 + [np.array([True, False])] * 5 + [np.array([False, False])] * 30
    r = injury.rejection_summary(bad, 2.0)                         # 30 epochs per minute
    assert r['per_minute'] == [(1, pytest.approx(100 * 5 / 30)), (2, 0.0)]
    assert r['per_channel_pct'] == [pytest.approx(100 * 5 / 60), 0.0]


def test_stride_variability_known_answer():
    from backend.atlas import gait
    legs = {'left': {'strides': [{'stride_s': v, 'contact_s': None, 'knee_peak': 40.0} for v in (0.7, 0.72, 0.68, 0.7, 0.7)]},
            'right': {'strides': [{'stride_s': 0.7, 'contact_s': None, 'knee_peak': 40.0}] * 4}}
    rows = {r['what']: r for r in gait.stride_variability(legs, contact_ok=False)}
    sd = float(np.std([0.7, 0.72, 0.68, 0.7, 0.7], ddof=1))
    assert rows['Stride time']['left'] == pytest.approx(sd / 0.7 * 100)
    assert rows['Stride time']['right'] is None                    # only 4 strides
    assert rows['Peak knee flexion in contact']['left'] == pytest.approx(0)
    assert 'Ground contact time' not in rows                       # under 100 fps


def test_sprint_fv_slope_and_split_residuals():
    from backend.atlas import sprint
    assert sprint.fv_slope(8.0, 10.0) == pytest.approx(-0.8) and sprint.fv_slope(None, 10) is None
    m = {'vmax': 10.0, 'tau': 1.0, 'shift_s': 0.2}
    # SYNTHETIC splits made from the model on the measured clock (model time minus the 0.2 s start delay): residuals 0
    pts = [(d, sprint._model_time(d, m) - 0.2) for d in (10.0, 20.0, 30.0)]
    assert all(abs(r[3]) < 1e-6 for r in sprint.split_residuals(pts, m))


def test_e1rm_range():
    from backend.atlas import strength
    v = {'strength.e1rm_epley_kg': strength.epley(100, 5), 'strength.e1rm_brzycki_kg': strength.brzycki(100, 5)}
    lo, hi = strength.e1rm_range(v)
    assert lo == pytest.approx(100 * 36 / 32) and hi == pytest.approx(100 * (1 + 5 / 30))
    assert strength.e1rm_range({'strength.e1rm_epley_kg': 110}) is None


def test_personal_race_exponent():
    from backend.atlas import endurance as en
    # SYNTHETIC: T = 1000 x (D / 5000)^1.08 -> b = 1.08 exactly
    fit = en.personal_exponent([(d, 1000 * (d / 5000) ** 1.08) for d in (3000, 5000, 10000)])
    assert fit['b'] == pytest.approx(1.08) and fit['r2'] == pytest.approx(1)
    assert en.personal_exponent([(5000, 1000), (6000, 1220)]) is None      # distances too close (ratio 1.2)


def test_sleep_cycles_transitions_and_swa_decay():
    from backend.atlas import sleep_study as ss
    # SYNTHETIC night: 3 cycles of 60 min NREM (N2 20 min, N3 40 min) + 10 min REM, then 20 min N2
    cyc = ['N2'] * 40 + ['N3'] * 80 + ['REM'] * 20
    stages = cyc * 3 + ['N2'] * 40
    cycles = ss.sleep_cycles(stages)
    assert cycles == [(0, 140), (140, 280), (280, 420), (420, 460)]
    tr = ss.stage_transitions(stages)
    assert tr['shifts'] == 3 * 3 and tr['matrix']['REM']['N2'] == 3 and tr['per_hour'] == pytest.approx(9 / (460 * 30 / 3600))
    # delta halves every cycle -> 50 % fall per cycle
    delta = [(k, 100.0 * 0.5 ** (k // 140)) for k, s in enumerate(stages) if s in ('N2', 'N3')]
    rows, decay = ss.swa_by_cycle(stages, delta)
    assert [r['delta'] for r in rows][:3] == [100.0, 50.0, 25.0] and decay == pytest.approx(50.0)


def test_wellness_z_and_raster_rows():
    from backend.atlas import recovery as rc
    days = {'2026-11-01': {'mood': 3}, '2026-11-02': {'mood': 4}, '2026-11-03': {'mood': 5}}
    z = rc.wellness_z(days, ['mood', 'fatigue'])
    assert z[('mood', '2026-11-03')] == pytest.approx(1.0) and ('fatigue', '2026-11-01') not in z
    assert rc.sleep_raster_rows([('2026-11-02', 23 * 60, 7 * 60)]) == [('2026-11-02', 300.0, 780.0)]


def test_caffeine_per_kg_and_multi_day_means():
    from backend.atlas import nutrition as nu
    hist = [{'date': '2026-11-01', 'values': {'diet.energy_kcal': 2000}}, {'date': '2026-11-03', 'values': {'diet.energy_kcal': 2600}},
            {'date': '2026-10-20', 'values': {'diet.energy_kcal': 9999}}]           # outside the 7 days
    sess = {'date': '2026-11-05', 'values': {'diet.energy_kcal': 2300}}
    r = nu.multi_day_means(sess, hist, ['diet.energy_kcal'])['diet.energy_kcal']
    assert r['n'] == 3 and r['mean'] == pytest.approx(2300) and (r['min'], r['max']) == (2000, 2600)
    assert nu.multi_day_means(sess, hist[:1], ['diet.energy_kcal']) == {}            # 2 days only


def test_jetlag_curve():
    from backend.atlas import environment as env
    c = env.jetlag_curve(6, 6.0, step=1.0)
    assert c[0] == (0.0, 6.0) and c[3] == (3.0, 3.0) and c[-1] == (6.0, 0.0)
    assert env.jetlag_curve(2, 0.0) == []


def test_pb_and_season_best():
    from backend.atlas import competition as cp
    hist = [{'date': '2025-06-01', 'values': {'comp.time_s': 900.0}}, {'date': '2026-03-01', 'values': {'comp.time_s': 950.0}},
            {'date': '2026-12-30', 'values': {'comp.time_s': 800.0}}]               # after this result: ignored
    b = cp.best_marks(hist, {'date': '2026-06-01', 'values': {'comp.time_s': 1000.0}})
    assert b['pb'] == 900 and b['sb'] == 950 and b['pct_pb'] == pytest.approx(90.0) and b['pct_sb'] == pytest.approx(95.0)
    lift = cp.best_marks([{'date': '2026-01-01', 'values': {'comp.e1rm_kg': 200.0}}],
                         {'date': '2026-02-01', 'values': {'comp.e1rm_kg': 180.0}})
    assert lift['pct_pb'] == pytest.approx(90.0)
