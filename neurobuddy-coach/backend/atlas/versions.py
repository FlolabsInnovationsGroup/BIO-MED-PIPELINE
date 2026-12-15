"""Coach-made Atlas versions (owner 2026-12-12 22:02Z).

A version is the same Atlas (same pipelines, uploads, teams, athletes, AI analysis and page) with different statistics
inside the pipelines: how each metric's test value is compared with the athlete's own baselines. A version is a small
JSON object of settings. Nothing here calls Claude: the Reports chatbot may PROPOSE settings, and `validate` checks every
one against the catalogue below before anything is saved, so a version can only use methods the engine really runs.

Settings resolve from general to specific: all -> pipeline (P01) -> part (P01/hrv) -> metric (P01/hrv/hrv.rmssd_ms).
Anything not set keeps the Standard Atlas value, so the Standard Atlas numbers never change.
"""
from __future__ import annotations

import dataclasses
import re

from . import baseline, steering

STANDARD_ID = 'standard'
STANDARD_NAME = 'Standard Atlas'
MAX_NAME = 80
MAX_DESCRIPTION = 2000

# rule presets: names coaches know, computed by the same spread engine (no new statistics)
PRESETS = {
    'swc': 0.5,      # smallest worthwhile change: half the athlete's own day-to-day spread (individual monitoring practice)
}
# 'mdc95' is not a fixed number: one test against the mean of n baselines has a 95 % limit of 1.96 x sqrt(1 + 1/n) spreads
# (baseline.threshold_k). The old fixed 2.77 (= 1.96 x sqrt 2) is right only against ONE earlier test (review 2026-12-13).

CATALOGUE = {
    'threshold_sd': {
        'label': 'Flag threshold (x the baseline spread)', 'type': 'number', 'min': 0.5, 'max': 5.0, 'standard': 3.0,
        'explain': 'A test value is flagged when it is this many baseline spreads from the baseline. Lower = more '
                   'sensitive (more flags, more false alarms); higher = only large changes. Standard is 3.'},
    'change_rule': {
        'label': 'What counts as a real change', 'type': 'choice', 'standard': 'z',
        'choices': {
            'z': 'Spread rule: flag at the flag threshold (Standard).',
            'swc': 'Smallest worthwhile change: flag at 0.5 x the baseline spread. Sensitive; used for daily monitoring '
                   'such as morning HRV.',
            'mdc95': 'Minimal detectable change (95%): flag at 1.96 x sqrt(1 + 1/n) x the baseline spread (2.40 with 2 '
                     'baselines, 2.15 with 5), the change unlikely to be '
                     'measurement noise. Needs baselines recorded under the same conditions.',
            'pct': 'Percent change: flag when the test differs from the baseline by at least pct_threshold %. Only for '
                   'metrics where a % of the baseline makes sense.',
            'abs': 'Fixed amount: flag when the test differs by at least abs_threshold in the metric\'s own unit. Best '
                   'set per metric, since units differ.'}},
    'pct_threshold': {'label': 'Percent change that counts', 'type': 'number', 'min': 0.5, 'max': 100.0, 'standard': None,
                      'explain': 'Used with change_rule pct.'},
    'abs_threshold': {'label': 'Fixed change that counts (metric unit)', 'type': 'number', 'min': 0.0001, 'max': 1e6,
                      'standard': None, 'explain': 'Used with change_rule abs; set it per metric.'},
    'spread': {
        'label': 'How the baseline and its spread are measured', 'type': 'choice', 'standard': 'sd',
        'choices': {'sd': 'Mean and sample SD of the baselines (Standard).',
                    'mad': f'Median and MAD (x 1.4826): one odd baseline barely moves it. Needs '
                           f'{baseline.MAD_MIN_SESSIONS}+ baselines; with fewer the report says so and uses mean and SD.'}},
    'window': {'label': 'Which baselines count', 'type': 'integer', 'min': 2, 'max': 60, 'standard': None,
               'explain': 'Use only the most recent N baselines (a rolling baseline). Empty = all baselines (Standard).'},
    'transform': {'label': 'Scale', 'type': 'choice', 'standard': 'metric default',
                  'choices': {'none': 'Raw values.', 'log': 'Log scale (for skewed metrics such as RMSSD or CK); needs '
                                                            'positive values.'}},
    'min_sessions': {'label': 'Minimum baselines before comparing', 'type': 'integer', 'min': 2, 'max': 30, 'standard': 2,
                     'explain': 'Never fewer than 2 (owner rule 2026-12-05).'},
    'hidden': {'label': 'Hide this metric', 'type': 'boolean', 'standard': False,
               'explain': 'Leave the metric out of this version\'s reports.'},
}

CANNOT = [
    'Measures a pipeline does not extract today (new features need new pipeline code).',
    'New sensors or data types that are not uploaded now.',
    'Classic significance tests (t-test, ANOVA) on one athlete: with 2 to 5 baselines they have almost no power.',
    'Links between pipelines over time (for example sleep against HRV across weeks): needs a new engine step.',
    'P02 EEG: it runs on its own older engine, so versions do not change it yet.',
    'Changes to the page, the uploads, the AI analysis or the pipelines themselves: a version only changes statistics.',
]

LEVELS = ('all', 'pipelines', 'modules', 'metrics')
EXTRAS = ('addons', 'focus')   # graphs, extra numbers and focus of the plain steering (steering.py)
_PID = re.compile(r'^P\d{2}$')
_MOD = re.compile(r'^P\d{2}/[a-z0-9_]+$')
_MET = re.compile(r'^P\d{2}/[a-z0-9_]+/[A-Za-z0-9_.\-]+$')


class VersionError(ValueError):
    pass


def _check_settings(where: str, raw) -> tuple[dict, list[str]]:
    if not isinstance(raw, dict):
        raise VersionError(f'{where}: settings must be an object.')
    out, problems = {}, []
    for key, val in raw.items():
        spec = CATALOGUE.get(key)
        if spec is None:
            problems.append(f'{where}: "{key}" is not a setting the Atlas can run.')
            continue
        if val is None:
            continue
        t = spec['type']
        if t == 'number':
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not (spec['min'] <= val <= spec['max']):
                problems.append(f'{where}: {key} must be a number from {spec["min"]:g} to {spec["max"]:g}.')
                continue
            out[key] = float(val)
        elif t == 'integer':
            if isinstance(val, bool) or not isinstance(val, int) or not (spec['min'] <= val <= spec['max']):
                problems.append(f'{where}: {key} must be a whole number from {spec["min"]} to {spec["max"]}.')
                continue
            out[key] = int(val)
        elif t == 'boolean':
            if not isinstance(val, bool):
                problems.append(f'{where}: {key} must be true or false.')
                continue
            out[key] = val
        else:
            if val not in spec['choices']:
                problems.append(f'{where}: {key} must be one of {", ".join(spec["choices"])}.')
                continue
            out[key] = val
    if out.get('change_rule') == 'pct' and 'pct_threshold' not in out:
        problems.append(f'{where}: change_rule pct needs pct_threshold.')
    if out.get('change_rule') == 'abs' and 'abs_threshold' not in out:
        problems.append(f'{where}: change_rule abs needs abs_threshold.')
    if out.get('change_rule') == 'abs' and where.count('/') < 2 and not where.startswith('metric'):
        problems.append(f'{where}: a fixed-amount rule must be set per metric, since every metric has its own unit.')
    return out, problems


def validate(settings, known_metrics: set[str] | None = None) -> tuple[dict, list[str]]:
    """-> (clean settings, problems). Problems name every setting the engine cannot run; nothing unknown is kept."""
    if settings in (None, {}):
        return {}, []
    if not isinstance(settings, dict):
        raise VersionError('Settings must be an object.')
    clean, problems = {}, []
    for level in settings:
        if level not in LEVELS and level not in EXTRAS:
            problems.append(f'"{level}" is not a level; use all, pipelines, modules or metrics.')
    extras, p = steering.check_extras(settings)
    clean.update(extras)
    problems += p
    if 'all' in settings:
        clean['all'], p = _check_settings('all', settings['all'])
        problems += p
    for level, pattern in (('pipelines', _PID), ('modules', _MOD), ('metrics', _MET)):
        block = settings.get(level)
        if block is None:
            continue
        if not isinstance(block, dict):
            problems.append(f'{level} must map names to settings.')
            continue
        clean[level] = {}
        for name, raw in block.items():
            if not pattern.match(str(name)):
                problems.append(f'{level}: "{name}" is not a valid name.')
                continue
            if level == 'metrics' and known_metrics is not None and name not in known_metrics:
                problems.append(f'metrics: "{name}" is not a metric the Atlas computes.')
                continue
            s, p = _check_settings(f'metric {name}' if level == 'metrics' else name, raw)
            problems += p
            if s:
                clean[level][name] = s
        if not clean[level]:
            clean.pop(level)
    if 'all' in clean and not clean['all']:
        clean.pop('all')
    return clean, problems


def resolve(settings: dict, pipeline_id: str, module_id: str, metric_id: str) -> dict:
    out = {}
    for part in (settings.get('all') or {},
                 (settings.get('pipelines') or {}).get(pipeline_id) or {},
                 (settings.get('modules') or {}).get(f'{pipeline_id}/{module_id}') or {},
                 (settings.get('metrics') or {}).get(f'{pipeline_id}/{module_id}/{metric_id}') or {}):
        out.update(part)
    return out


def apply(cfg: baseline.MetricConfig, settings: dict, pipeline_id: str, module_id: str):
    """One metric's config under a version, or None when the version hides it."""
    s = resolve(settings or {}, pipeline_id, module_id, cfg.metric_id)
    if not s:
        return cfg
    if s.get('hidden'):
        return None
    ch = {}
    rule = s.get('change_rule')
    if rule in PRESETS:
        ch.update(change_rule='z', threshold_sd=PRESETS[rule])
    elif rule:
        ch['change_rule'] = rule
    if 'threshold_sd' in s and rule not in PRESETS and rule != 'mdc95':
        ch['threshold_sd'] = s['threshold_sd']
    for key in ('pct_threshold', 'abs_threshold', 'spread', 'window'):
        if key in s:
            ch[key] = s[key]
    if 'transform' in s:
        ch['transform'] = 'log' if s['transform'] == 'log' else None
    if 'min_sessions' in s:
        ch['min_sessions'] = max(baseline.MIN_BASELINE_SESSIONS, s['min_sessions'])
    return dataclasses.replace(cfg, **ch)


def apply_all(metrics, settings, pipeline_id, module_id):
    return [c for c in (apply(m, settings, pipeline_id, module_id) for m in metrics) if c is not None]


def summary(settings: dict) -> list[str]:
    """Plain lines (no statistics jargon, owner 2026-12-13) for the version banner, the dropdown and the chat."""
    lines = []
    def words(s):
        parts = []
        rule = s.get('change_rule')
        if s.get('window'):
            parts.append(f'compared with the last {s["window"]} sessions')
        if s.get('spread') == 'mad':
            parts.append('one-off odd sessions ignored')
        if rule == 'pct':
            parts.append(f'warns at a {s.get("pct_threshold", 0):g}% change from usual')
        elif rule == 'abs':
            parts.append(f'warns at a change of {s.get("abs_threshold", 0):g} (in the measure\'s unit)')
        elif rule == 'swc':
            parts.append('warns at the smallest change that matters')
        elif rule == 'mdc95':
            parts.append('warns only at changes bigger than day-to-day noise')
        if 'threshold_sd' in s and rule not in PRESETS and rule not in ('pct', 'abs', 'mdc95'):
            t = s['threshold_sd']
            parts.append('only big changes marked' if t > 3 else 'smaller changes marked too' if t < 3 else 'balanced warnings')
        if s.get('transform'):
            parts.append('adjusted scale' if s['transform'] == 'log' else 'raw values')
        if 'min_sessions' in s:
            parts.append(f'needs at least {s["min_sessions"]} earlier sessions')
        if s.get('hidden'):
            parts.append('hidden')
        return ', '.join(parts) or 'no change'
    if settings.get('all'):
        lines.append('All pipelines: ' + words(settings['all']))
    for level in ('pipelines', 'modules', 'metrics'):
        for name, s in (settings.get(level) or {}).items():
            lines.append(f'{name}: ' + words(s))
    lines += steering.summary(settings)
    return lines or ['Same statistics as the Standard Atlas.']


def catalogue_for_ai(metric_index: list[dict]) -> dict:
    return {'settings': CATALOGUE, 'presets': PRESETS, 'levels': list(LEVELS), 'cannot_do': CANNOT,
            'standard': {'threshold_sd': 3.0, 'change_rule': 'z', 'spread': 'sd', 'window': None, 'min_sessions': 2},
            'metrics': metric_index}
