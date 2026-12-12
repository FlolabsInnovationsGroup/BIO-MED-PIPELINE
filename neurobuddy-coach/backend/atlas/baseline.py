"""Shared personal-baseline service. Each metric is configured separately.

Rules from the specification (section 12):
- sample SD with explicit degrees of freedom (ddof=1);
- zero variance or too few sessions never divide; the baseline reads "building" or z is omitted;
- the test session is never part of its own reference (no leakage);
- % change only where the denominator is meaningful;
- every snapshot is versioned and records its inputs and exclusions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import statistics

METHOD_VERSION = 'atlas-baseline/2'
# Owner decision 2026-12-05: at least 2 earlier sessions (any number more is used), exactly 1 test per comparison.
# With n = 2 the sample SD has 1 degree of freedom: it is imprecise and often SMALLER than the true day-to-day spread,
# so the range can be narrow. Reports say so; each added baseline makes it more reliable.
MIN_BASELINE_SESSIONS = 2
MAD_MIN_SESSIONS = 5


def is_standard(cfg) -> bool:
    return cfg.spread == 'sd' and cfg.window is None and cfg.change_rule == 'z'


def method_label(cfg) -> str:
    """Plain words for the comparison method, shown in reports and given to the Reports chatbot."""
    if cfg.change_rule == 'pct':
        rule = f'flag when the change is at least {cfg.pct_threshold:g}% of the baseline'
    elif cfg.change_rule == 'abs':
        rule = f'flag when the change is at least {cfg.abs_threshold:g} {cfg.unit}'.rstrip()
    else:
        rule = f'flag at {cfg.threshold_sd:g} x the baseline spread'
    spread = 'median and MAD' if cfg.spread == 'mad' else 'mean and SD'
    window = f'last {cfg.window} baselines' if cfg.window else 'all baselines'
    return f'{spread} of {window}{" (log scale)" if cfg.transform == "log" else ""}; {rule}'


@dataclass(frozen=True)
class MetricConfig:
    metric_id: str
    label: str
    unit: str
    min_sessions: int = MIN_BASELINE_SESSIONS
    transform: str | None = None          # 'log' models ln(value); the reference is reported back in the original unit
    threshold_sd: float = 3.0             # flag when |z| >= threshold (configurable hypothesis, not a validated cut-off)
    pct_meaningful: bool = True           # False for metrics where % of the mean is not meaningful
    higher_is: str | None = None          # optional context only; flags stay purely directional
    descriptive: bool = False             # shown with its change but never flagged (for example pace = 1 / speed,
                                          # so one change would otherwise raise two flags; review 2026-12-11)
    min_change: float | None = None       # single rating items: a flag also needs at least this many points of change
    # Coach-made Atlas versions (owner 2026-12-12): how the baselines are summarised and what counts as a change.
    # The defaults are the Standard Atlas and give exactly the numbers the Atlas gave before versions existed.
    spread: str = 'sd'                    # 'sd' sample SD | 'mad' 1.4826 x median absolute deviation (needs 5+ baselines)
    window: int | None = None             # use only the last N baselines (None = all)
    change_rule: str = 'z'                # 'z' (|z| >= threshold_sd) | 'pct' (|% change| >= pct_threshold) | 'abs'
    pct_threshold: float | None = None
    abs_threshold: float | None = None


@dataclass
class Snapshot:
    metric_id: str
    version: str
    method: str
    n: int
    mean: float | None
    sd: float | None
    ddof: int
    transform: str | None
    reference_value: float | None         # in the metric's own unit (inverse-transformed if needed)
    reference_low: float | None
    reference_high: float | None
    values: list[float]
    input_ids: list[str]
    excluded: list[dict] = field(default_factory=list)
    state: str = 'established'            # or 'building'
    method_note: str | None = None        # set when a version's method could not be used and the Standard one was

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _forward(x: float, transform: str | None) -> float:
    return math.log(x) if transform == 'log' else x


def _inverse(x: float, transform: str | None) -> float:
    return math.exp(x) if transform == 'log' else x


def fit(cfg: MetricConfig, history: list[tuple[str, float | None, str]], *, exclude_ids: set[str] = frozenset()) -> Snapshot:
    """history: (input_id, value, quality). Invalid, excluded and non-finite values are left out with a reason."""
    used, ids, excluded = [], [], []
    for input_id, value, quality in history:
        if input_id in exclude_ids:
            excluded.append({'input_id': input_id, 'reason': 'test session cannot be part of its own reference'})
        elif value is None or not math.isfinite(value):
            excluded.append({'input_id': input_id, 'reason': 'metric not available'})
        elif quality not in ('valid',):
            excluded.append({'input_id': input_id, 'reason': f'quality {quality}'})
        elif cfg.transform == 'log' and value <= 0:
            excluded.append({'input_id': input_id, 'reason': 'non-positive value cannot be log-transformed'})
        else:
            used.append(float(value))
            ids.append(input_id)
    if cfg.window and len(used) > cfg.window:
        for input_id in ids[:-cfg.window]:
            excluded.append({'input_id': input_id, 'reason': f'version uses only the last {cfg.window} baselines'})
        used, ids = used[-cfg.window:], ids[-cfg.window:]
    key = [cfg.metric_id, METHOD_VERSION, ids, used]
    if not is_standard(cfg):
        key.append([cfg.spread, cfg.window])
    digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:12]
    version = f'b-{digest}'
    if len(used) < cfg.min_sessions:
        return Snapshot(cfg.metric_id, version, METHOD_VERSION, len(used), None, None, 1, cfg.transform,
                        None, None, None, used, ids, excluded, state='building')
    xs = [_forward(v, cfg.transform) for v in used]
    note = None
    if cfg.spread == 'mad' and len(xs) >= MAD_MIN_SESSIONS:
        mean = statistics.median(xs)
        sd = 1.4826 * statistics.median(abs(x - mean) for x in xs)
    else:
        if cfg.spread == 'mad':
            note = f'median and MAD need {MAD_MIN_SESSIONS} or more baselines (has {len(xs)}); mean and SD used instead'
        mean = statistics.fmean(xs)
        sd = statistics.stdev(xs) if len(xs) >= 2 else 0.0
    ref = _inverse(mean, cfg.transform)
    if cfg.change_rule == 'pct' and cfg.pct_threshold is not None and cfg.pct_meaningful and ref:
        low, high = ref - abs(ref) * cfg.pct_threshold / 100.0, ref + abs(ref) * cfg.pct_threshold / 100.0
    elif cfg.change_rule == 'abs' and cfg.abs_threshold is not None:
        low, high = ref - cfg.abs_threshold, ref + cfg.abs_threshold
    else:
        k = cfg.threshold_sd
        low = _inverse(mean - k * sd, cfg.transform) if sd > 0 else None
        high = _inverse(mean + k * sd, cfg.transform) if sd > 0 else None
    return Snapshot(cfg.metric_id, version, METHOD_VERSION, len(used), mean, sd, 1, cfg.transform,
                    ref, low, high, used, ids, excluded, method_note=note)


def compare(cfg: MetricConfig, value: float | None, quality: str, snap: Snapshot) -> dict:
    """Deterministic comparison of one test value against a snapshot. Never invents a deviation."""
    row = {'metric_id': cfg.metric_id, 'label': cfg.label, 'unit': cfg.unit, 'value': value, 'quality': quality,
           'baseline_state': snap.state, 'baseline_version': snap.version, 'baseline_n': snap.n,
           'baseline': snap.reference_value, 'baseline_low': snap.reference_low, 'baseline_high': snap.reference_high,
           'delta': None, 'delta_pct': None, 'z': None, 'flag': 'not_established',
           'threshold_sd': cfg.threshold_sd, 'transform': cfg.transform}
    if not is_standard(cfg):
        row['method'] = method_label(cfg)
        if snap.method_note:
            row['method_note'] = snap.method_note
    if snap.state != 'established':
        return row
    if value is None or not math.isfinite(value):
        row['flag'] = 'not_available'
        return row
    if quality != 'valid':
        row['flag'] = 'not_compared_quality'
        return row
    ref = snap.reference_value
    row['delta'] = value - ref
    if cfg.pct_meaningful and ref not in (None, 0) and abs(ref) > 1e-12:
        row['delta_pct'] = 100.0 * (value - ref) / ref
    rule_only = cfg.change_rule in ('pct', 'abs') and (cfg.pct_threshold if cfg.change_rule == 'pct' else cfg.abs_threshold) is not None
    if not snap.sd or snap.sd <= 0 or (cfg.transform == 'log' and value <= 0):
        if not rule_only:
            row['flag'] = 'no_variance'
            return row
        z = 0.0                                # no spread: the version's % or fixed-amount rule still applies
    else:
        z = (_forward(value, cfg.transform) - snap.mean) / snap.sd
        row['z'] = z
    small = cfg.min_change is not None and abs(value - ref) < cfg.min_change
    up, down = z >= cfg.threshold_sd, z <= -cfg.threshold_sd
    if cfg.change_rule == 'pct' and cfg.pct_threshold is not None:
        if row['delta_pct'] is None:
            row['method_note'] = '% change is not meaningful for this metric; the spread rule was used'
        else:
            up, down = row['delta_pct'] >= cfg.pct_threshold, row['delta_pct'] <= -cfg.pct_threshold
    elif cfg.change_rule == 'abs' and cfg.abs_threshold is not None:
        up, down = row['delta'] >= cfg.abs_threshold, row['delta'] <= -cfg.abs_threshold
    if cfg.descriptive:
        row['flag'] = 'descriptive'
    elif up and not small:
        row['flag'] = 'above_personal_range'
    elif down and not small:
        row['flag'] = 'below_personal_range'
    elif (z or row['delta']) > 0:
        row['flag'] = 'within_range_higher'
    elif (z or row['delta']) < 0:
        row['flag'] = 'within_range_lower'
    else:
        row['flag'] = 'within_range'
    return row


def split_after_test(hist: list[tuple], test_sessions: list[dict]) -> tuple[list, list, str | None]:
    """hist: (shelf, session) pairs. -> (kept, later, first test date). A baseline must come BEFORE the test: a session
    dated after the earliest test date is moved to `later`. Undated sessions (either side) are kept, as before."""
    dates = sorted(str(t['date'])[:10] for t in test_sessions if t.get('date'))
    if not dates:
        return list(hist), [], None
    later = [x for x in hist if x[1].get('date') and str(x[1]['date'])[:10] > dates[0]]
    return [x for x in hist if x not in later], later, dates[0]
