"""Sleep statistics shared by P02 Neuro-Buddy (``analysis.sleep``) and P05 Sleep study (``backend/atlas/sleep_study``).

Owner request (2026-12-11): the two pipelines must give the same answers on the same night. Everything both report
is calculated here, once:

- 30 s epochs, only inside the sleep period (first to last sleep epoch);
- artifact rule: an epoch with any sample beyond +-500 uV, a flat epoch (SD < 0.3 uV) or a non-finite sample is left
  out of band power (the same rule as the YASA detector windows in ``sleep_advanced.microstructure``);
- band power per epoch: Welch PSD of the whole 30 s epoch, 4 s segments, integrated by ``legacy_combined.band_power``,
  in uV² (input in uV); stage value = mean over that stage's clean epochs;
- stage shifts per hour of the sleep period (unscored or movement epochs are skipped, they do not break a run);
- spindle and slow-wave values on the reference EEG channel: spindles per minute of N2, slow waves per minute of N3,
  mean spindle amplitude and mean slow-wave peak-to-peak amplitude.

Only numpy and scipy are imported here, so P05 can read the constants without loading MNE.
"""
from __future__ import annotations

import numpy as np
from scipy import signal

EPOCH_S = 30.0
STAGES = ('W', 'N1', 'N2', 'N3', 'REM')
SLEEP = ('N1', 'N2', 'N3', 'REM')
BANDS = {'delta': (0.5, 4.0), 'theta': (4.0, 8.0), 'sigma': (11.0, 16.0), 'beta': (13.0, 30.0)}
TOTAL_BAND = (0.5, 30.0)
WELCH_SEGMENT_S = 4.0
ART_MAX_UV, ART_FLAT_SD_UV = 500.0, 0.3
BAND_POWER_UNIT = 'µV²'


def sleep_eeg_channels(raw) -> list[str]:
    """EEG channels in reference order (C4-M1, C3-M2, ... first). Channel 0 is the reference channel for band power and
    for the spindle / slow-wave values."""
    from .sleep_advanced import _eeg_candidates     # also drops temperature, event, SpO2, position and light channels
    return _eeg_candidates(raw)


def is_artifact(x_uv: np.ndarray) -> bool:
    return (not np.isfinite(x_uv).all()) or float(np.max(np.abs(x_uv))) > ART_MAX_UV or float(np.std(x_uv)) < ART_FLAT_SD_UV


def epoch_band_powers(x_uv: np.ndarray, sf: float) -> dict:
    """Band powers (uV²) of one epoch given in uV, plus 'total' (0.5-30 Hz)."""
    from .legacy_combined import band_power
    f, psd = signal.welch(x_uv, fs=sf, nperseg=min(len(x_uv), int(WELCH_SEGMENT_S * sf)))
    out = {k: band_power(f, psd, lo, hi) for k, (lo, hi) in BANDS.items()}
    out['total'] = band_power(f, psd, *TOTAL_BAND)
    return out


class StageBandPower:
    """Collects epochs one at a time; ``add`` returns the epoch's band powers, or None when it was rejected."""

    def __init__(self):
        self.rows = {s: [] for s in STAGES}
        self.rejected = {s: 0 for s in STAGES}

    def add(self, stage: str, x_uv: np.ndarray, sf: float) -> dict | None:
        if stage not in self.rows:
            return None
        if is_artifact(x_uv):
            self.rejected[stage] += 1
            return None
        bands = epoch_band_powers(x_uv, sf)
        self.rows[stage].append(bands)
        return bands

    def mean(self, stages, band: str) -> float | None:
        vals = [r[band] for s in stages for r in self.rows[s]]
        return float(np.mean(vals)) if vals else None

    def table(self) -> dict:
        """{stage: {delta, theta, sigma, beta, total}} for stages with at least one clean epoch."""
        return {s: {b: self.mean((s,), b) for b in (*BANDS, 'total')} for s in STAGES if self.rows[s]}


def sleep_period(stages: list[str]) -> tuple[int, int] | None:
    """[first sleep epoch, last sleep epoch + 1), or None without sleep."""
    idx = [i for i, s in enumerate(stages) if s in SLEEP]
    return (idx[0], idx[-1] + 1) if idx else None


def stage_shifts(stages: list[str]) -> int:
    """Changes between W, N1, N2, N3 and REM; unscored ('?') and movement ('MT') epochs are skipped."""
    scored = [s for s in stages if s in STAGES]
    return sum(a != b for a, b in zip(scored, scored[1:]))


def stage_shifts_per_hour(period_stages: list[str]) -> float | None:
    hours = len(period_stages) * EPOCH_S / 3600
    return stage_shifts(period_stages) / hours if hours else None


def reference_events(spindles: list[dict], slow_waves: list[dict], ref: str, n2_min: float, n3_min: float) -> dict:
    """Spindle and slow-wave values on the reference channel (events as ``sleep_advanced.microstructure`` lists them)."""
    sp = [e for e in spindles if e.get('channel') == ref]
    sw = [e for e in slow_waves if e.get('channel') == ref]

    def amp(rows, key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        return float(np.mean(vals)) if vals else None
    return {'spindle_density_n2': sum(1 for e in sp if e.get('stage') == 'N2') / n2_min if n2_min else None,
            'spindle_amplitude_uv': amp(sp, 'amplitude_uv'),
            'sw_density_n3': sum(1 for e in sw if e.get('stage') == 'N3') / n3_min if n3_min else None,
            'sw_amplitude_uv': amp(sw, 'peak_to_peak_uv'),
            'n_spindles': len(sp), 'n_slow_waves': len(sw)}
