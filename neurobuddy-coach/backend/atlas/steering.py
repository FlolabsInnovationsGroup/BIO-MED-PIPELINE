"""Plain-language steering of the statistics engine (owner 2026-12-13 05:13Z).

The coach builds their own statistics engine by switching on plain-language choices, with no statistics jargon:
  * compare  - ways the test is compared with the athlete's own sessions (the usual level, the last few sessions, ...)
  * graph    - extra graphs drawn in each report of the version (trend over time, change bars, traffic lights, now vs best)
  * stat     - extra numbers next to each metric (% change, which way it is heading, how steady the athlete is, gap to best)
  * focus    - which kind of insight comes first (fatigue, stress, sleep, recovery, performance, health)

Every choice maps onto settings that the engine really runs (versions.CATALOGUE for comparisons, ADDONS and THEMES
here for graphs, numbers and focus). The chatbot can only propose ids from STEERS, and `apply_steers` turns them into
version settings, so nothing the Atlas cannot compute can be switched on. Nothing here calls Claude.
"""
from __future__ import annotations

import copy
import html
import math
import re
import statistics

# ------------------------------------------------------------------------------------------------- the catalogue
GROUPS = {
    'compare': 'Ways to compare',
    'graph': 'Graphs',
    'stat': 'Extra numbers',
    'focus': 'Focus of the analysis',
}

# The aspects of athletic performance a coach can steer towards (owner 2026-12-13 05:18Z: a family of options, one
# per aspect). Each aspect lists the pipelines its measures come from, so "another way to compare" can be set for them.
THEMES = {
    'fatigue': 'Fatigue',
    'sleep': 'Sleep',
    'recovery': 'Recovery and readiness',
    'mental_health': 'Mental health and mood',
    'stress': 'Stress',
    'endurance': 'Endurance and fitness',
    'strength_power': 'Strength and power',
    'speed': 'Speed',
    'technique': 'Technique and movement',
    'injury': 'Injury risk',
    'nutrition': 'Nutrition and energy',
    'body': 'Body composition',
    'health': 'Health markers',
    'environment': 'Heat, altitude and travel',
}

# (aspect, pipeline, part, metric pattern); first match wins, so specific rules come first.
_THEME_RULES = [
    ('sleep', None, None, r'^(sleep|psg)\.|^wellness\.sleep_quality$'),
    ('stress', None, None, r'^(dass\.|wellness\.stress$|atlas\.demand$|blood\.cortisol$|hrv\.lf_hf_ratio$)'),
    ('mental_health', None, None, r'^(brums\.(tension|depression|anger|confusion|tmd)|who5\.|wellness\.(mood|total)$|atlas\.(mindset|motivation)$)'),
    ('fatigue', None, None, r'^(wellness\.(fatigue|soreness)$|soreness\.|brums\.(fatigue|vigour)$|blood\.(ck|t_c_ratio|testosterone)$|inj\.ck$|atlas\.workload$|strength\.volume_load_kg$)'),
    ('recovery', None, None, r'^(hrv\.|heart\.|recovery\.|hr\.(resting_bpm|rest_pre_exercise_bpm|recovery_60s_bpm|hrr\d+_bpm)$|blood\.(crp|bun)$)'),
    ('injury', 'P09', 'injury_screen', r'.'), ('injury', 'P09', 'injury_eeg', r'.'),
    ('injury', None, None, r'_si_pct|asym|lsi|inj\.crp'),
    ('health', None, None, r'^inj\.'),
    ('technique', 'P03', None, r'.'),
    ('technique', None, None, r'^(vid\.|endurance\.(cadence_spm|step_length_m|contact_time_ms|duty_factor_pct|vertical_osc_pct_leg|trunk_lean_deg|knee_flex_peak_deg)$|sprint\.(step_|contact_|flight_))'),
    ('strength_power', None, None, r'^(strength\.|sprint\.(f0|pmax|rf|drf|sfv)|comp\.(e1rm|weight)|power\.)'),
    ('speed', None, None, r'^(sprint\.|comp\.(time|speed|pace))'),
    ('endurance', 'P01', None, r'.'), ('endurance', None, None, r'^endurance\.'),
    ('nutrition', None, None, r'^diet\.'), ('body', None, None, r'^body\.'),
    ('environment', 'P08', None, r'.'),
]
_THEME_RX = [(t, p, m, re.compile(rx)) for t, p, m, rx in _THEME_RULES]
_PIPELINE_THEME = {'P01': 'endurance', 'P03': 'technique', 'P04': 'endurance', 'P05': 'recovery', 'P06': 'mental_health',
                   'P07': 'nutrition', 'P08': 'environment', 'P09': 'injury', 'P11': 'speed'}


def theme_of(pipeline_id: str, module_id: str, metric_id: str, label: str = '') -> str:
    for theme, pid, mid, rx in _THEME_RX:
        if (pid is None or pid == pipeline_id) and (mid is None or mid == module_id) and rx.search(metric_id):
            return theme
    return _PIPELINE_THEME.get(pipeline_id, 'endurance')


def theme_pipelines(metric_index: list[dict]) -> dict:
    """Aspect -> the pipelines whose measures speak to it (from the Atlas's own metric list)."""
    out = {t: set() for t in THEMES}
    for m in metric_index:
        pid, mid, met = m['name'].split('/', 2)
        out[theme_of(pid, mid, met)].add(pid)
    return {t: sorted(p) for t, p in out.items()}


# id -> definition. `sets` is the comparison setting at the "all" level; `exclusive` names a slot that only one choice
# may fill (so "show only big changes" replaces "show smaller changes too").
STEERS = {
    # ways to compare
    'compare_usual': {'group': 'compare', 'slot': 'reference', 'label': "Compare with the athlete's usual level",
                      'explain': 'Each test is set against the average of all of the athlete\'s earlier sessions. This is how the Standard Atlas compares.',
                      'sets': {}},
    'compare_recent': {'group': 'compare', 'slot': 'reference', 'label': 'Compare with the last few sessions',
                       'explain': 'Only the most recent sessions count as the usual level, so the comparison follows the athlete through the season.',
                       'value': {'label': 'How many recent sessions', 'min': 2, 'max': 60, 'default': 4, 'integer': True},
                       'sets': {'window': '{value}'}},
    'compare_ignore_odd': {'group': 'compare', 'slot': 'odd', 'label': 'Ignore one-off odd sessions',
                           'explain': 'One unusual session (a bad night, a sick day) barely moves the usual level. Needs 5 or more earlier sessions; with fewer the report says so.',
                           'sets': {'spread': 'mad'}},
    'flags_big_only': {'group': 'compare', 'slot': 'sensitivity', 'label': 'Only show big changes',
                       'explain': 'Fewer warnings: only changes well outside the athlete\'s normal ups and downs are marked.',
                       'sets': {'threshold_sd': 4.0}},
    'flags_balanced': {'group': 'compare', 'slot': 'sensitivity', 'label': 'Balanced warnings (Standard)',
                       'explain': 'The Standard Atlas setting.', 'sets': {}},
    'flags_small_too': {'group': 'compare', 'slot': 'sensitivity', 'label': 'Also show smaller changes',
                        'explain': 'Earlier warnings, with more false alarms. Suits daily checks such as morning heart rate.',
                        'sets': {'threshold_sd': 2.0}},
    'flags_beyond_noise': {'group': 'compare', 'slot': 'sensitivity', 'label': 'Only changes bigger than day-to-day noise',
                           'explain': 'A change is marked only when it is larger than the normal session-to-session wobble of the measurement.',
                           'sets': {'change_rule': 'mdc95'}},
    'flags_percent': {'group': 'compare', 'slot': 'sensitivity', 'label': 'Warn at a set % change',
                      'explain': 'A change is marked when the test is this many % above or below the athlete\'s usual level. Easy to read; not used where a % makes no sense.',
                      'value': {'label': 'Percent', 'min': 1, 'max': 100, 'default': 10, 'integer': False},
                      'sets': {'change_rule': 'pct', 'pct_threshold': '{value}'}},
    # graphs
    'graph_trend': {'group': 'graph', 'label': 'Trend over time',
                    'explain': 'A line of every session with the test, and the athlete\'s normal band shaded behind it.'},
    'graph_change_bars': {'group': 'graph', 'label': 'Change from usual, as bars',
                          'explain': 'One bar per measure: how far the test is above or below the usual level, in %.'},
    'graph_traffic_light': {'group': 'graph', 'label': 'Traffic-light summary',
                            'explain': 'Green, amber or red for each area (fatigue, stress, sleep, recovery, performance, health).'},
    'graph_best': {'group': 'graph', 'label': 'Now versus personal best',
                   'explain': 'The test next to the athlete\'s best earlier session, for measures where better has a clear direction.'},
    # extra numbers
    'stat_percent': {'group': 'stat', 'label': '% change from usual',
                     'explain': 'How much higher or lower the test is than the athlete\'s usual level.'},
    'stat_direction': {'group': 'stat', 'label': 'Which way it is heading',
                       'explain': 'Rising, falling or steady across the recent sessions and the test (needs 3 or more sessions).'},
    'stat_consistency': {'group': 'stat', 'label': 'How steady the athlete is',
                         'explain': 'How much the measure usually moves from session to session: very steady, steady or variable.'},
    'stat_best_gap': {'group': 'stat', 'label': 'Gap to personal best',
                      'explain': 'How far the test is from the athlete\'s best earlier session, in %.'},
}
for _t, _name in THEMES.items():
    STEERS[f'focus_{_t}'] = {'group': 'focus', 'label': f'Focus on {_name.lower()}',
                             'explain': f'Measures about {_name.lower()} come first in the reports and in this chat, with their own traffic light.'}

ADDONS = [k for k, v in STEERS.items() if v['group'] in ('graph', 'stat')]
FOCUS = list(THEMES)

# Words a coach should not have to read in this chat (owner 2026-12-13): each is replaced by plain words.
JARGON = [
    (re.compile(r'\bz[- ]?scores?\b', re.I), 'distance from usual'),
    (re.compile(r'\bstandard deviations?\b', re.I), 'normal ups and downs'),
    (re.compile(r'\bSDs?\b'), 'normal ups and downs'),
    (re.compile(r'\bmedian absolute deviation\b', re.I), 'typical wobble'),
    (re.compile(r'\bMAD\b'), 'typical wobble'),
    (re.compile(r'\bsmallest worthwhile change\b', re.I), 'smallest change that matters'),
    (re.compile(r'\bSWC\b'), 'smallest change that matters'),
    (re.compile(r'\bminimal detectable change\b', re.I), 'change bigger than day-to-day noise'),
    (re.compile(r'\bMDC(95)?\b'), 'change bigger than day-to-day noise'),
    (re.compile(r'\bcoefficient of variation\b', re.I), 'session-to-session variation'),
    (re.compile(r'\bCV\b'), 'session-to-session variation'),
    (re.compile(r'\bp[- ]values?\b', re.I), 'chance result'),
    (re.compile(r'\blog[- ]transform(ed|ation)?\b', re.I), 'adjusted scale'),
    (re.compile(r'\bsigmas?\b', re.I), 'normal ups and downs'),
]


def plain(text: str) -> str:
    for rx, words in JARGON:
        text = rx.sub(words, text)
    return text


def jargon_found(text: str) -> list[str]:
    return sorted({m.group(0) for rx, _ in JARGON for m in rx.finditer(text or '')})


# --------------------------------------------------------------------------------------------- steers -> settings
class SteerError(ValueError):
    pass


def _value(spec: dict, value):
    v = spec.get('value')
    if not v:
        return None
    if value in (None, '', 0):
        value = v['default']
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SteerError(f'{spec["label"]}: {v["label"].lower()} must be a number.')
    if not (v['min'] <= value <= v['max']):
        raise SteerError(f'{spec["label"]}: {v["label"].lower()} must be from {v["min"]} to {v["max"]}.')
    return int(round(value)) if v['integer'] else float(value)


def _fill(sets: dict, value) -> dict:
    out = {}
    for k, v in sets.items():
        out[k] = value if v == '{value}' else v
    return out


_COMPARE_KEYS = {'window', 'spread', 'threshold_sd', 'change_rule', 'pct_threshold', 'abs_threshold'}
_SLOT_KEYS = {'reference': {'window'}, 'odd': {'spread'}, 'sensitivity': {'threshold_sd', 'change_rule', 'pct_threshold', 'abs_threshold'}}


def apply_steers(settings: dict, steers: list[dict]) -> tuple[dict, list[str]]:
    """Current version settings + steers [{id, value?, pipeline?, remove?}] -> (new settings, problems)."""
    out = copy.deepcopy(settings or {})
    problems = []
    for s in steers or []:
        sid = (s or {}).get('id')
        spec = STEERS.get(sid)
        if spec is None:
            problems.append(f'"{sid}" is not something the Atlas can do.')
            continue
        remove = bool(s.get('remove'))
        group = spec['group']
        if group == 'compare':
            pipe = (s.get('pipeline') or '').strip()
            if pipe and not re.match(r'^P\d{2}$', pipe):
                problems.append(f'{spec["label"]}: "{pipe}" is not a pipeline.')
                continue
            try:
                val = _value(spec, s.get('value'))
            except SteerError as exc:
                problems.append(str(exc))
                continue
            if pipe:
                block = out.setdefault('pipelines', {}).setdefault(pipe, {})
            else:
                block = out.setdefault('all', {})
            for k in _SLOT_KEYS[spec['slot']]:          # one choice per slot: clear what the slot held
                block.pop(k, None)
            if not remove:
                block.update(_fill(spec['sets'], val))
            if pipe and not block:
                out['pipelines'].pop(pipe)
                if not out['pipelines']:
                    out.pop('pipelines')
            if not pipe and not block:
                out.pop('all')
        elif group in ('graph', 'stat'):
            cur = [a for a in out.get('addons') or [] if a != sid]
            if not remove:
                cur.append(sid)
            out['addons'] = [a for a in ADDONS if a in cur]
            if not out['addons']:
                out.pop('addons')
        else:
            theme = sid.split('_', 1)[1]
            cur = [f for f in out.get('focus') or [] if f != theme]
            if not remove:
                cur.append(theme)
            out['focus'] = [f for f in FOCUS if f in cur]
            if not out['focus']:
                out.pop('focus')
    return out, problems


def check_extras(settings: dict) -> tuple[dict, list[str]]:
    """Validates the steering keys of a version (addons, focus); the comparison keys go through versions.validate."""
    out, problems = {}, []
    adds = settings.get('addons')
    if adds is not None:
        if not isinstance(adds, list):
            problems.append('addons must be a list.')
        else:
            bad = [a for a in adds if a not in ADDONS]
            problems += [f'"{a}" is not a graph or number the Atlas can draw.' for a in bad]
            if [a for a in adds if a in ADDONS]:
                out['addons'] = [a for a in ADDONS if a in adds]
    foc = settings.get('focus')
    if foc is not None:
        if not isinstance(foc, list):
            problems.append('focus must be a list.')
        else:
            problems += [f'"{f}" is not a focus the Atlas has.' for f in foc if f not in FOCUS]
            if [f for f in foc if f in FOCUS]:
                out['focus'] = [f for f in FOCUS if f in foc]
    return out, problems


def active(settings: dict) -> list[dict]:
    """Which steers a version has switched on, for the toggles in the side panel."""
    settings = settings or {}
    on = []
    def match(block, pipe=''):
        for sid, spec in STEERS.items():
            if spec['group'] != 'compare' or not spec['sets']:
                continue
            keys = _SLOT_KEYS[spec['slot']]
            want = {k: v for k, v in spec['sets'].items()}
            if all(k in block and (v == '{value}' or block[k] == v) for k, v in want.items()):
                val = next((block[k] for k, v in want.items() if v == '{value}'), None)
                if spec['slot'] == 'sensitivity' and sid != 'flags_percent' and block.get('change_rule') == 'pct':
                    continue
                on.append({'id': sid, 'value': val, 'pipeline': pipe})
            del keys
    match(settings.get('all') or {})
    for pipe, block in (settings.get('pipelines') or {}).items():
        match(block, pipe)
    on += [{'id': a, 'value': None, 'pipeline': ''} for a in settings.get('addons') or []]
    on += [{'id': f'focus_{f}', 'value': None, 'pipeline': ''} for f in settings.get('focus') or []]
    return on


def catalogue(metric_index: list[dict] | None = None) -> dict:
    """The plain catalogue the side panel and the chatbot use: one family of steering per aspect of performance."""
    pipes = theme_pipelines(metric_index or [])
    return {'groups': GROUPS, 'themes': THEMES,
            'aspects': [{'id': t, 'label': name, 'pipelines': pipes.get(t, [])} for t, name in THEMES.items()],
            'steers': [{'id': k, 'group': v['group'], 'label': v['label'], 'explain': v['explain'],
                        **({'value': v['value']} if v.get('value') else {})} for k, v in STEERS.items()]}


def available(rows: list[dict]) -> dict:
    """What each graph, number and focus can show for these comparison rows (so the chat never promises more)."""
    themes = {}
    for r in rows:
        pid, mid, met = (r.get('metric') or '//').split('/', 2)
        t = theme_of(pid, mid, met)
        themes[t] = themes.get(t, 0) + 1
    return {'measures_per_focus': {t: themes.get(t, 0) for t in THEMES},
            'notes': ['Trend over time and which way it is heading need 3 or more sessions of a measure.',
                      'Now versus personal best only covers measures where better clearly means higher or lower.',
                      'Ignore one-off odd sessions needs 5 or more earlier sessions.']}


# ------------------------------------------------------------------------------------------- engine: the add-ons
def _f(v, d=3):
    if v is None or not isinstance(v, (int, float)) or not math.isfinite(v):
        return '–'
    return f'{v:.{d}g}' if abs(v) < 1000 else f'{v:,.0f}'


def direction(values: list[float], pct_ok: bool = True) -> str | None:
    """Least-squares slope over the sessions in order. Ratio-scale metrics: the fitted change across them as % of their
    average (3 % or more = rising / falling). Metrics where % means nothing (temperature in C, clock times, angles, scores
    that can be 0 or negative): the fitted change in the metric's own unit against the sessions' SD (one SD or more).
    (statistics review 2026-12-13: a % of an average near 0 made "rising" out of noise.)"""
    vs = [v for v in values if isinstance(v, (int, float)) and math.isfinite(v)]
    if len(vs) < 3:
        return None
    n = len(vs)
    xm, ym = (n - 1) / 2, statistics.fmean(vs)
    den = sum((i - xm) ** 2 for i in range(n))
    slope = sum((i - xm) * (v - ym) for i, v in enumerate(vs)) / den
    change = slope * (n - 1)
    if pct_ok:
        rel = change / abs(ym) * 100 if ym else 0.0
        return 'rising' if rel >= 3 else 'falling' if rel <= -3 else 'steady'
    sd = statistics.stdev(vs)
    if not sd:
        return 'steady'
    return 'rising' if change >= sd else 'falling' if change <= -sd else 'steady'


def steadiness(values: list[float], pct_ok: bool = True) -> tuple[str, float, str] | None:
    """-> (word, spread, unit kind). Ratio-scale metrics: SD as % of the mean (CV). Others: the SD in the metric's own
    unit, with no steady/variable word, since there is no scale-free yardstick for them."""
    vs = [v for v in values if isinstance(v, (int, float)) and math.isfinite(v)]
    if len(vs) < 2:
        return None
    sd = statistics.stdev(vs)
    if not pct_ok:
        return 'spread', sd, 'unit'
    m = statistics.fmean(vs)
    if not m:
        return None
    pct = sd / abs(m) * 100
    return ('very steady' if pct < 5 else 'steady' if pct < 10 else 'variable'), pct, '%'


def best(values: list[float], higher_is: str | None):
    vs = [v for v in values if isinstance(v, (int, float)) and math.isfinite(v)]
    if not vs or higher_is not in ('better', 'worse'):
        return None
    return max(vs) if higher_is == 'better' else min(vs)


FLAGGED = ('above_personal_range', 'below_personal_range')
_WORD = {'above_personal_range': 'well above usual', 'below_personal_range': 'well below usual',
         'within_range_higher': 'a little above usual', 'within_range_lower': 'a little below usual',
         'within_range': 'at usual', 'descriptive': 'shown only', 'not_established': 'not enough sessions yet',
         'no_variance': 'no change in earlier sessions', 'not_available': 'no value', 'not_compared_quality': 'quality too low'}


def _svg_trend(label, unit, series, test, band):
    pts = [(lbl, v) for lbl, v in series if isinstance(v, (int, float)) and math.isfinite(v)]
    if test is not None and math.isfinite(test):
        pts = pts + [('test', test)]
    if len(pts) < 2 or len({v for _, v in pts}) == 1:      # a flat line says nothing: the table shows "no change"
        return ''
    vals = [v for _, v in pts] + [b for b in (band or ()) if b is not None]
    lo, hi = min(vals), max(vals)
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    W, H, P = 420, 150, 28
    x = lambda i: P + i * (W - 2 * P) / (len(pts) - 1)
    y = lambda v: H - P - (v - lo) / (hi - lo) * (H - 2 * P)
    parts = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px" role="img"><title>{html.escape(label)}: trend over time</title>']
    if band and band[0] is not None and band[1] is not None:
        parts.append(f'<rect x="{P}" y="{y(band[1]):.1f}" width="{W - 2 * P}" height="{max(1, y(band[0]) - y(band[1])):.1f}" fill="#4fd1c5" opacity=".15"/>')
    path = ' '.join(f'{"M" if i == 0 else "L"}{x(i):.1f},{y(v):.1f}' for i, (_, v) in enumerate(pts))
    parts.append(f'<path d="{path}" fill="none" stroke="#7c83f5" stroke-width="2"/>')
    for i, (lbl, v) in enumerate(pts):
        is_test = i == len(pts) - 1 and test is not None
        parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="{5 if is_test else 3}" fill="{"#f6ad55" if is_test else "#7c83f5"}"><title>{html.escape(str(lbl))}: {_f(v)} {html.escape(unit or "")}</title></circle>')
    parts.append('</svg>')
    return ''.join(parts) + f'<figcaption style="font-size:12px">{html.escape(label)} ({html.escape(unit or "")}): shaded = the athlete\'s normal band, orange = the test</figcaption>'


def _svg_bars(items, title):
    """items: (label, pct, flagged). Horizontal bars around zero."""
    items = [i for i in items if i[1] is not None and math.isfinite(i[1])][:14]
    if not items:
        return ''
    m = max(5.0, max(abs(p) for _, p, _ in items))
    W, row = 420, 20
    H = 24 + row * len(items)
    mid = 230
    scale = (W - mid - 10) / m
    parts = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px" role="img"><title>{html.escape(title)}</title>',
             f'<line x1="{mid}" y1="16" x2="{mid}" y2="{H}" stroke="#99a"/>']
    left_scale = (mid - 150) / m
    for k, (lbl, p, flag) in enumerate(items):
        yy = 20 + k * row
        w = abs(p) * (scale if p >= 0 else left_scale)
        xx = mid if p >= 0 else mid - w
        parts.append(f'<text x="4" y="{yy + 12}" font-size="11" fill="#334">{html.escape(lbl[:26])}</text>'
                     f'<rect x="{xx:.1f}" y="{yy + 2}" width="{max(1, w):.1f}" height="13" fill="{"#e53e3e" if flag else "#7c83f5"}"/>'
                     f'<text x="{(mid + w + 4) if p >= 0 else (mid - w - 4):.1f}" y="{yy + 12}" font-size="10" fill="#334" text-anchor="{"start" if p >= 0 else "end"}">{p:+.1f}%</text>')
    parts.append(f'<text x="4" y="12" font-size="11" fill="#667">{html.escape(title)}; red = outside the normal band</text></svg>')
    return ''.join(parts)


def render(settings: dict, pipeline_id: str, module_id: str, rows: list[dict], series: dict, higher: dict | None = None) -> str:
    """The coach's added graphs and numbers for one report of a version. rows = engine comparison rows (compare());
    series = {metric_id: [(date or label, value), ...]} of the earlier sessions; higher = {metric_id: 'better'|'worse'}."""
    adds = set((settings or {}).get('addons') or [])
    focus = list((settings or {}).get('focus') or [])
    if not adds and not focus:
        return ''
    higher = higher or {}
    rows = [r for r in rows if r.get('value') is not None and r.get('flag') != 'descriptive' or r.get('flag') == 'descriptive' and r.get('value') is not None]
    for r in rows:
        r['_theme'] = theme_of(pipeline_id, module_id, r['metric_id'], r.get('label') or '')
    order = {t: i for i, t in enumerate(focus + [t for t in THEMES if t not in focus])}
    rows.sort(key=lambda r: (order.get(r['_theme'], 99), r.get('flag') not in FLAGGED, r.get('flag') == 'descriptive', r.get('label') or ''))
    out = ['<section class="card" style="border-color:#6c7bd9"><h2>Added by the coach in this version</h2>']
    if focus:
        out.append('<p>Focus: ' + ', '.join(THEMES[f].lower() for f in focus) + '. These measures come first.</p>')
    if 'graph_traffic_light' in adds or focus:
        cells = []
        for t in (focus or [t for t in THEMES]):
            rs = [r for r in rows if r['_theme'] == t]
            if not rs:
                cells.append(f'<td style="padding:6px 10px;border:1px solid #ccd">{THEMES[t]}<br><small>no measures in this report</small></td>')
                continue
            red = sum(r.get('flag') in FLAGGED for r in rs)
            amber = sum(r.get('flag') in ('within_range_higher', 'within_range_lower') and abs(r.get('delta_pct') or 0) >= 5 for r in rs)
            colour, word = ('#e53e3e', 'red') if red else ('#dd6b20', 'amber') if amber else ('#38a169', 'green')
            cells.append(f'<td style="padding:6px 10px;border:1px solid #ccd"><span style="display:inline-block;width:12px;height:12px;border-radius:6px;background:{colour}"></span> '
                         f'<strong>{THEMES[t]}</strong> {word}<br><small>{len(rs)} measure(s): {red} well outside usual, {amber} moved 5% or more</small></td>')
        out.append('<h3>Traffic lights</h3><table style="border-collapse:collapse"><tr>' + ''.join(cells) + '</tr></table>'
                   '<p><small>Red: at least one measure is outside the athlete\'s normal band. Amber: one moved 5% or more but stays inside it. Green: all near usual.</small></p>')
    if 'graph_change_bars' in adds:
        svg = _svg_bars([(r.get('label') or r['metric_id'], r.get('delta_pct'), r.get('flag') in FLAGGED) for r in rows], 'Change from usual, %')
        out.append('<h3>Change from usual</h3>' + (svg or '<p>No measure has a % change here.</p>'))
    if 'graph_trend' in adds:
        figs = []
        for r in rows:
            band = (r.get('baseline_low'), r.get('baseline_high'))
            svg = _svg_trend(r.get('label') or r['metric_id'], r.get('unit'), series.get(r['metric_id']) or [], r.get('value'), band)
            if svg:
                figs.append(f'<figure style="margin:6px 0">{svg}</figure>')
            if len(figs) >= 8:
                break
        out.append('<h3>Trend over time</h3>' + (''.join(figs) or '<p>No measure here changed across the sessions, so there is no trend to draw.</p>'))
    if 'graph_best' in adds:
        items = []
        for r in rows:
            b = best([v for _, v in series.get(r['metric_id']) or []], higher.get(r['metric_id']))
            if b is not None and b and r.get('value') is not None and r.get('pct_meaningful', True):
                items.append((r.get('label') or r['metric_id'], 100.0 * (r['value'] - b) / abs(b), False))
        svg = _svg_bars(items, 'Test compared with personal best, %')
        out.append('<h3>Now versus personal best</h3>' + (svg or '<p>No measure here has a clear "better" direction, so there is no best to show.</p>'))
    stat_cols = [s for s in ('stat_percent', 'stat_direction', 'stat_consistency', 'stat_best_gap') if s in adds]
    if stat_cols or focus:
        head = ['Measure', 'Area', 'Test', 'Usual', 'Reading'] + [STEERS[s]['label'] for s in stat_cols]
        body = []
        for r in rows:
            vals = [v for _, v in series.get(r['metric_id']) or []]
            pct_ok = r.get('pct_meaningful', True)
            cells = [html.escape(r.get('label') or r['metric_id']), THEMES[r['_theme']],
                     f'{_f(r.get("value"))} {html.escape(r.get("unit") or "")}', _f(r.get('baseline')), _WORD.get(r.get('flag'), r.get('flag') or '')]
            for s in stat_cols:
                if s == 'stat_percent':
                    cells.append(f'{r["delta_pct"]:+.1f}%' if r.get('delta_pct') is not None else '–')
                elif s == 'stat_direction':
                    cells.append(direction(vals + [r.get('value')], pct_ok) or 'needs 3+ sessions')
                elif s == 'stat_consistency':
                    st = steadiness(vals, pct_ok)
                    if not st:
                        cells.append('needs 2+ sessions')
                    elif st[2] == '%':
                        cells.append(f'{st[0]} (moves about {st[1]:.1f}% between sessions)')
                    else:
                        cells.append(f'moves about {_f(st[1])} {html.escape(r.get("unit") or "")} between sessions')
                else:
                    b = best(vals, higher.get(r['metric_id']))
                    if b is None or r.get('value') is None:
                        cells.append('no clear best')
                    elif pct_ok and b:
                        cells.append(f'{100.0 * (r["value"] - b) / abs(b):+.1f}% vs best {_f(b)}')
                    else:
                        cells.append(f'{r["value"] - b:+.3g} {html.escape(r.get("unit") or "")} vs best {_f(b)}')
            body.append('<tr>' + ''.join(f'<td style="padding:3px 8px;border-bottom:1px solid #eef">{c}</td>' for c in cells) + '</tr>')
        out.append('<h3>Measures</h3><table style="border-collapse:collapse;font-size:13px"><tr>'
                   + ''.join(f'<th style="text-align:left;padding:3px 8px">{h}</th>' for h in head) + '</tr>' + ''.join(body) + '</table>')
    out.append('<p><small>Every number here is computed by the Atlas engine from this report\'s own sessions; nothing is estimated by AI.</small></p></section>')
    return ''.join(out)


def summary(settings: dict) -> list[str]:
    """Plain lines for the extras (graphs, numbers, focus)."""
    lines = []
    if settings.get('addons'):
        lines.append('Adds: ' + ', '.join(STEERS[a]['label'].lower() for a in settings['addons']))
    if settings.get('focus'):
        lines.append('Focus: ' + ', '.join(THEMES[f].lower() for f in settings['focus']))
    return lines
