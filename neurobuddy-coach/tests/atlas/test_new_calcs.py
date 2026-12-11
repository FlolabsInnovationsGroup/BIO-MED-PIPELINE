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
