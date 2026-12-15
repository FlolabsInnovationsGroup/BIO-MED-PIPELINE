"""Athlete Visualization Buddy (owner 2026-12-15 20:00Z): every pipeline's results for one athlete, laid out over time so a
coach sees the athlete's DIRECTION, with a short plain interpretation next to each picture.

Nothing is re-measured here. Each point is a value the pipelines already stored:
  baseline sessions  the files the personal range was fitted from (stored baseline snapshot: input ids and values)
  test sessions      each comparison report's test value with its z and flag (the pipeline's own ±3 SD rule)

What this module adds, all deterministic (known-answer tests in tests/atlas/test_viz_buddy.py):
  position   where the latest test sits against the athlete's usual: z from the pipeline. |z| < 1 = "about usual",
             otherwise above / below. Flags stay the pipeline's own (outside = beyond ±3 SD). 2 <= |z| < 3 is shown as
             "close to the edge" (display only, never a flag).
  trend      Kendall's tau of value against session order over ALL sessions (baselines + tests), when there are at least
             TREND_MIN; p < 0.05 = rising or falling, otherwise "no clear trend". Below TREND_MIN no trend is claimed.
  direction  improving / declining only where baseline.HIGHER_IS says which way is better (sport-science meaning not in
             doubt). Everywhere else the words are rising / falling ("which way is better depends on context").
             A significant trend decides the direction; without one, the latest test's position does.
Links between pipelines are "flagged together within LINK_DAYS days, may be related to", never a cause.
"""
from __future__ import annotations

import math
from datetime import date

from scipy import stats

from . import baseline, body_map, registry

TREND_MIN = 5            # sessions (baselines + tests) before a trend is claimed
ABOUT_USUAL = 1.0        # |z| below this = about the athlete's usual (display only)
NEAR_EDGE = 2.0          # 2 <= |z| < 3: close to the edge of the personal range (display only, never a flag)
LINK_DAYS = body_map.LINK_DAYS
OUTSIDE = ('above_personal_range', 'below_personal_range')
ORDER = ['P01', 'P02', 'P03', 'P04', 'P05', 'P06', 'P07', 'P08', 'P09', 'P11']


def _f(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _day(d) -> str | None:
    try:
        return date.fromisoformat(str(d)[:10]).isoformat()
    except (TypeError, ValueError):
        return None


def nice(v) -> str:
    """Numbers for sentences: 3 significant digits, no scientific notation for everyday sizes."""
    v = _f(v)
    if v is None:
        return '-'
    a = abs(v)
    if a == 0:
        return '0'
    if a >= 1000:
        return f'{v:,.0f}'
    if a >= 1e-3:
        s = f'{v:.3g}'
        return s if 'e' not in s else f'{v:.4f}'.rstrip('0').rstrip('.')
    return f'{v:.2e}'


# ------------------------------------------------------------------ per-metric statistics

def status(flag, z) -> str:
    """outside (the pipeline's flag) | near (2 <= |z| < 3, display only) | within | none (no comparison)."""
    if flag in OUTSIDE:
        return 'outside'
    z = _f(z)
    if not str(flag or '').startswith('within') or z is None:
        return 'none'
    return 'near' if abs(z) >= NEAR_EDGE else 'within'


def position(z) -> str:
    z = _f(z)
    if z is None:
        return 'unknown'
    if abs(z) < ABOUT_USUAL:
        return 'usual'
    return 'above' if z > 0 else 'below'


def trend(values: list[float]) -> dict:
    """Kendall's tau of value against session order. Needs TREND_MIN sessions; p < 0.05 = rising/falling."""
    ys = [v for v in (_f(x) for x in values) if v is not None]
    n = len(ys)
    if n < TREND_MIN:
        return {'n': n, 'direction': 'too_few'}
    if max(ys) == min(ys):
        return {'n': n, 'direction': 'steady', 'tau': 0.0, 'p': 1.0}
    tau, p = stats.kendalltau(list(range(n)), ys)
    if not (math.isfinite(tau) and math.isfinite(p)):
        return {'n': n, 'direction': 'steady', 'tau': 0.0, 'p': 1.0}
    d = ('rising' if tau > 0 else 'falling') if p < 0.05 else 'steady'
    return {'n': n, 'direction': d, 'tau': round(float(tau), 3), 'p': round(float(p), 4)}


def direction(higher_is: str | None, tr: dict, pos: str) -> str:
    """improving | declining (good direction known) | rising | falling (context) | steady | unknown."""
    move = tr.get('direction') if tr.get('direction') in ('rising', 'falling') else \
        {'above': 'rising', 'below': 'falling', 'usual': 'steady'}.get(pos, 'unknown')
    if move in ('steady', 'unknown') or higher_is not in ('better', 'worse'):
        return move
    up_good = higher_is == 'better'
    return 'improving' if (move == 'rising') == up_good else 'declining'


NO_RANGE = {
    'no_variance': 'The baselines were all the same, so there is no spread to compare it with.',
    'descriptive': 'Shown for context only; this measure is not compared with a personal range.',
    'not_established': 'The personal range is still being built (needs at least 2 baselines).',
}


def sentence(m: dict) -> str:
    """One plain interpretation of a metric, only from its own numbers."""
    L, u = m['latest'], (m.get('unit') or '').strip()
    unit = f' {u}' if u else ''
    lab, when = m['label'], fmt_day(L.get('date'))
    if L.get('z') is None:
        return (f'{lab}: latest {nice(L.get("value"))}{unit} on {when}. '
                + NO_RANGE.get(str(L.get('flag')), 'No personal range to compare it with yet (needs at least 2 baselines).'))
    z = L['z']
    where = {'usual': "about the athlete's usual", 'above': f"{nice(abs(z))} SD above the athlete's usual",
             'below': f"{nice(abs(z))} SD below the athlete's usual"}[position(z)]
    rng = ('outside the personal range (beyond ±3 SD), so it is flagged' if m['status'] == 'outside' else
           'still inside the personal range, but close to its edge' if m['status'] == 'near' else
           'inside the personal range')
    s = f'{lab}: latest {nice(L.get("value"))}{unit} on {when} is {where} ({nice(L.get("mean"))}{unit}), {rng}.'
    tr, d = m['trend'], m['direction']
    by_trend = tr['direction'] in ('rising', 'falling')
    better = f'{"Higher" if m["higher_is"] == "better" else "Lower"} is better for this measure'
    if d == 'improving':
        s += f' {better}, so this reads as an improvement.'
    elif d == 'declining':
        s += f' {better}, so this reads as a decline.'
    elif d in ('rising', 'falling') and not by_trend:
        s += f' Whether {"higher" if d == "rising" else "lower"} is good here depends on context.'
    if tr['direction'] == 'too_few':
        s += f' A trend needs {TREND_MIN} sessions ({tr["n"]} so far).'
    elif tr['direction'] == 'steady':
        s += (f' Across all {tr["n"]} sessions there is no steady upward or downward trend'
              + ('; the change is in the latest test.' if position(z) != 'usual' else '.'))
    else:
        s += (f' Across {tr["n"]} sessions it is {tr["direction"]} steadily (Kendall tau {nice(tr["tau"])}, '
              f'p {nice(tr["p"])})' + ('; whether that is good depends on context.' if d in ('rising', 'falling') else '.'))
    return s


def fmt_day(d) -> str:
    d = _day(d)
    if not d:
        return 'an undated session'
    y, mo, dd = d.split('-')
    return f'{int(dd)} {MONTHS[int(mo) - 1]} {y}'


MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


# ------------------------------------------------------------------ plain English (owner 2026-12-15 20:26Z)
# "On each of the cells and the drill down menu, include a plain English explanation for what is observed."
# No SD, z or statistics words here; the statistical sentence stays beside it. Size words follow |z| bands:

def size_words(z) -> str:
    """How far from usual, in words. |z| < 1 about usual, 1-2 a little, 2-3 noticeably, 3-10 much, >= 10 far."""
    z = _f(z)
    if z is None:
        return ''
    a, side = abs(z), ('higher' if z > 0 else 'lower')
    if a < ABOUT_USUAL:
        return 'about the same as usual'
    if a < NEAR_EDGE:
        return f'a little {side} than usual'
    if a < 3:
        return f'noticeably {side} than usual'
    if a < 10:
        return f'much {side} than usual'
    return f'far {side} than usual'


def good_words(z, higher_is) -> str:
    """'(better)' / '(worse)' only where it is clear which way is better and the value moved."""
    z = _f(z)
    if z is None or abs(z) < ABOUT_USUAL or higher_is not in ('better', 'worse'):
        return ''
    return ' (better)' if (z > 0) == (higher_is == 'better') else ' (worse)'


def plain(m: dict) -> str:
    """What is observed for one measure, in everyday words."""
    L, lab = m['latest'], m['label']
    bases = [s['value'] for s in m['sessions'] if s['kind'] == 'baseline' and s['value'] is not None]
    if L.get('z') is None:
        return (f'{lab} was recorded on {fmt_day(L.get("date"))}, but there is no usual range for this athlete yet, '
                'so it cannot be called high or low.')
    z, v = L['z'], L.get('value')
    s = f'At the latest test ({fmt_day(L.get("date"))}), {lab} was {size_words(z)}'
    if m['direction'] == 'improving':
        s += ', which is better for this measure.'
    elif m['direction'] == 'declining':
        s += ', which is worse for this measure.'
    elif abs(z) >= ABOUT_USUAL and m['higher_is'] is None:
        s += '. Whether that is good depends on the athlete and the context.'
    else:
        s += '.'
    if bases and v is not None and len(bases) >= 2:
        if v > max(bases):
            s += f' It is higher than every one of the {len(bases)} baseline sessions.'
        elif v < min(bases):
            s += f' It is lower than every one of the {len(bases)} baseline sessions.'
        else:
            s += f' It sits among the values seen in the {len(bases)} baseline sessions.'
    if m['status'] == 'outside':
        s += ' This is a big enough change to be flagged for the coach to look at.'
    elif m['status'] == 'near':
        s += ' Not flagged, but close to the point where it would be.'
    tr = m['trend']
    if tr['direction'] in ('rising', 'falling'):
        s += f' Over its {tr["n"]} sessions it has been going {"up" if tr["direction"] == "rising" else "down"} steadily.'
    elif tr['direction'] == 'steady':
        s += (f' Over its {tr["n"]} sessions there is no steady climb or drop'
              + ('; the change shows up at the latest test.' if abs(z) >= ABOUT_USUAL else '.'))
    else:
        s += f' There are not enough sessions yet to see a longer trend ({tr["n"]} of {TREND_MIN}).'
    return s


def cell_plain(c: dict, pipeline_name: str) -> str:
    """What happened in one pipeline on one date, in everyday words."""
    when = fmt_day(c['date'])
    parts = []
    if c['test']:
        parts.append(f'On {when}, {pipeline_name} tested {c["test"]} measure{"s" if c["test"] != 1 else ""} against this '
                     "athlete's usual range.")
        out = c['observed_outside']
        if out:
            shown = '; '.join(out[:4]) + ('; and others' if len(out) > 4 else '')
            parts.append(f'{len(out)} changed enough to be flagged: {shown}.')
        if c['near']:
            parts.append(f'{c["near"]} more {"was" if c["near"] == 1 else "were"} close to being flagged.')
        rest = c['test'] - len(out) - c['near']
        if rest > 0:
            parts.append(f'The other {rest} stayed within the usual range.' if out or c['near'] else
                         'All of them stayed within the usual range.')
    if c['baseline']:
        parts.append(f'{"Also on this date, " if c["test"] else f"On {when}, "}{c["baseline"]} baseline value'
                     f'{"s were" if c["baseline"] != 1 else " was"} recorded. Baselines build the athlete\'s usual range; '
                     'nothing is judged on a baseline day.')
    if c['single']:
        parts.append(f'{c["single"]} single file{"s" if c["single"] != 1 else ""} recorded with no baselines to compare '
                     'against yet.')
    return ' '.join(parts)


# ------------------------------------------------------------------ building the athlete's picture

def context(rep: dict) -> str:
    """The event or exercise a comparison is about, from its title ("Sprints · 30m standing gates comparison: ..."):
    the same metric for a 5000 m run and a 100 m swim must not share one line over time."""
    head = str(rep.get('title') or '').split(' comparison')[0]
    return head.rsplit(' · ', 1)[1].strip() if ' · ' in head else ''


def _key(rep: dict, row: dict) -> str:
    sub = rep.get('submodule') or ''
    ctx = context(rep)
    return (f'{rep.get("pipeline_id")}/{rep.get("module_id")}{"/" + sub if sub else ""}|{row.get("metric_id")}'
            + (f'#{ctx}' if ctx else ''))


def metric_series(entries: list[dict]) -> list[dict]:
    """entries: one per comparison report of the same metric: {'row': evidence row, 'baseline_files': [[label, date,
    value]], 'report': report}. Returns the sessions in order: baselines (union by label+value), then tests by date.
    Undated baselines keep their fitted order before the first test."""
    seen, bases, tests = set(), [], {}
    for e in sorted(entries, key=lambda e: (str(e['row'].get('date') or ''), str(e['report'].get('created_at') or ''))):
        for f in e.get('baseline_files') or []:
            label, d, v = (list(f) + [None, None, None])[:3]
            k = (label, _day(d), _f(v))
            if k in seen or _f(v) is None:
                continue
            seen.add(k)
            bases.append({'kind': 'baseline', 'label': label, 'date': _day(d), 'value': _f(v)})
        row, rep = e['row'], e['report']
        d = _day(row.get('date')) or _day(rep.get('measurement_date')) or _day(rep.get('created_at'))
        tests[d] = {'kind': 'test', 'label': row.get('test_file') or rep.get('title') or 'Test', 'date': d,
                    'value': _f(row.get('value')), 'z': _f(row.get('z')), 'flag': row.get('flag'),
                    'status': status(row.get('flag'), row.get('z')), 'mean': _f(row.get('baseline')),
                    'low': _f(row.get('baseline_low')), 'high': _f(row.get('baseline_high')),
                    'n': row.get('baseline_n'), 'report_id': rep.get('report_id'),
                    'synthetic': bool(row.get('synthetic'))}
    test_list = [tests[d] for d in sorted(tests, key=lambda d: d or '')]
    first_test = test_list[0]['date'] if test_list else None
    dated = sorted([b for b in bases if b['date']], key=lambda b: b['date'])
    undated = [b for b in bases if not b['date']]
    if first_test:     # a baseline dated after the first test belongs to a later round: keep date order
        early = [b for b in dated if b['date'] < first_test]
        later = [b for b in dated if b['date'] >= first_test]
    else:
        early, later = dated, []
    out = early + undated
    # a test that a later round reused as a baseline is the same session: keep it once, as the test
    taken = {(t['date'], t['value']) for t in test_list}
    later = [b for b in later if (b['date'], b['value']) not in taken]
    rest = sorted(later + test_list, key=lambda s: (s['date'] or '', s['kind'] == 'test'))
    return out + rest


def metric_view(key: str, entries: list[dict]) -> dict | None:
    row, rep = entries[-1]['row'], entries[-1]['report']
    sessions = metric_series(entries)
    tests = [s for s in sessions if s['kind'] == 'test']
    if not tests or tests[-1].get('value') is None:
        return None
    latest = tests[-1]
    mid = row.get('metric_id')
    higher_is = baseline.HIGHER_IS.get(mid)
    tr = trend([s['value'] for s in sessions])
    ctx = context(rep)
    label = body_map._label(row, rep) + (f' · {ctx}' if ctx else '')
    m = {'key': key, 'metric_id': mid, 'label': label, 'context': ctx, 'unit': row.get('unit') or '',
         'pipeline_id': rep.get('pipeline_id'), 'module_id': rep.get('module_id'), 'submodule': rep.get('submodule'),
         'higher_is': higher_is, 'sessions': sessions, 'latest': latest, 'status': latest['status'],
         'position': position(latest.get('z')), 'trend': tr,
         'synthetic': any(s.get('synthetic') for s in tests)}
    m['direction'] = direction(higher_is, tr, m['position'])
    if latest.get('z') is None:
        m['direction'] = 'unknown'
    m['text'] = sentence(m)
    m['plain'] = plain(m)
    return m


DIR_ORDER = ['improving', 'declining', 'rising', 'falling', 'steady', 'unknown']


def _rank(m: dict) -> tuple:
    st = {'outside': 0, 'near': 1, 'within': 2, 'none': 3}[m['status']]
    return (st, -abs(m['latest'].get('z') or 0), m['label'])


def pipeline_view(pid: str, metrics: list[dict], singles: list[dict]) -> dict:
    p = registry.pipeline(pid) or {}
    counts = {d: 0 for d in DIR_ORDER}
    for m in metrics:
        counts[m['direction']] += 1
    outside = [m for m in metrics if m['status'] == 'outside']
    near = [m for m in metrics if m['status'] == 'near']
    dates = sorted({s['date'] for m in metrics for s in m['sessions'] if s['date']} | {s['date'] for s in singles if s['date']})
    ranked = sorted(metrics, key=_rank)
    # headline: a measure with a known better direction and the most sessions, else the most changed one
    known = [m for m in metrics if m['higher_is'] and m['latest'].get('z') is not None]
    head = (max(known, key=lambda m: (len(m['sessions']), abs(m['latest']['z']))) if known else
            ranked[0] if ranked else None)
    n = len(metrics)
    if not n:
        text = (f'{p.get("name") or pid}: {len(singles)} single file(s) with no personal-range comparison yet.'
                if singles else f'{p.get("name") or pid}: no results yet.')
    else:
        parts = [f'{len(outside)} of {n} measures are outside the personal range at the latest test'
                 + (f', {len(near)} more close to its edge' if near else '') + '.']
        if counts['improving'] or counts['declining']:
            parts.append(f'Where better is clear, {counts["improving"]} improved and {counts["declining"]} declined.')
        if counts['rising'] or counts['falling']:
            parts.append(f'{counts["rising"] + counts["falling"]} other measures moved (direction depends on context).')
        if ranked and ranked[0]['latest'].get('z') is not None and abs(ranked[0]['latest']['z']) >= ABOUT_USUAL:
            top = ranked[0]
            parts.append(f'Biggest change: {top["label"]} ({nice(abs(top["latest"]["z"]))} SD '
                         f'{"above" if top["latest"]["z"] > 0 else "below"} usual).')
        text = ' '.join(parts)
    if not n:
        plain_text = text
    else:
        bits = []
        k = len(outside)
        bits.append(f'{k} of {n} measures moved far enough from this athlete\'s usual to be flagged.' if k else
                    f'None of the {n} measures moved far enough from this athlete\'s usual to be flagged.')
        if counts['improving'] or counts['declining']:
            bits.append(f'Of the measures where it is clear which way is better, {counts["improving"]} got better and '
                        f'{counts["declining"]} got worse.')
        movers = [m for m in ranked if m['latest'].get('z') is not None and abs(m['latest']['z']) >= ABOUT_USUAL][:2]
        if movers:
            bits.append('Biggest moves: ' + '; '.join(f'{m["label"]} was {size_words(m["latest"]["z"])}'
                                                      + good_words(m['latest']['z'], m['higher_is']) for m in movers) + '.')
        if dates:
            bits.append(f'Latest data: {fmt_day(dates[-1])}.')
        plain_text = ' '.join(bits)
    return {'id': pid, 'name': p.get('name') or pid, 'n_metrics': n, 'plain': plain_text, 'outside': len(outside), 'near': len(near),
            'counts': counts, 'first_date': dates[0] if dates else None, 'last_date': dates[-1] if dates else None,
            'headline': head['key'] if head else None, 'metric_keys': [m['key'] for m in ranked],
            'singles': singles, 'text': text}


def timeline(metrics: list[dict], singles: list[dict]) -> list[dict]:
    """One mark per pipeline per dated session: how many measures, how many outside, near, baseline or test."""
    cells: dict[tuple, dict] = {}
    for m in metrics:
        for s in m['sessions']:
            if not s['date']:
                continue
            c = cells.setdefault((m['pipeline_id'], s['date']), {'pipeline_id': m['pipeline_id'], 'date': s['date'],
                                                                'baseline': 0, 'test': 0, 'outside': 0, 'near': 0,
                                                                'single': 0, 'flagged': [], 'observed_outside': []})
            c[s['kind']] += 1
            if s['kind'] == 'test' and s.get('status') in ('outside', 'near'):
                c[s['status']] += 1
                if s['status'] == 'outside':
                    c['flagged'].append(m['label'])
                    c['observed_outside'].append(f'{m["label"]} was {size_words(s.get("z"))}'
                                                 + good_words(s.get('z'), m['higher_is']))
    for s in singles:
        if s['date']:
            c = cells.setdefault((s['pipeline_id'], s['date']), {'pipeline_id': s['pipeline_id'], 'date': s['date'],
                                                                'baseline': 0, 'test': 0, 'outside': 0, 'near': 0,
                                                                'single': 0, 'flagged': [], 'observed_outside': []})
            c['single'] += 1
    out = sorted(cells.values(), key=lambda c: (c['date'], c['pipeline_id']))
    for c in out:
        c['plain'] = cell_plain(c, (registry.pipeline(c['pipeline_id']) or {}).get('name') or c['pipeline_id'])
        c['flagged'] = c['flagged'][:6]
        c['observed_outside'] = c['observed_outside'][:8]
    return out


def links(cells: list[dict]) -> list[dict]:
    """Pipelines flagged within LINK_DAYS of each other: 'flagged together, may be related to', never a cause."""
    flagged = [c for c in cells if c['outside']]
    out, seen = [], set()
    for i, a in enumerate(flagged):
        for b in flagged[i + 1:]:
            if a['pipeline_id'] == b['pipeline_id']:
                continue
            gap = abs((date.fromisoformat(b['date']) - date.fromisoformat(a['date'])).days)
            k = tuple(sorted([(a['pipeline_id'], a['date']), (b['pipeline_id'], b['date'])]))
            if gap <= LINK_DAYS and k not in seen:
                seen.add(k)
                out.append({'a': a['pipeline_id'], 'a_date': a['date'], 'b': b['pipeline_id'], 'b_date': b['date'],
                            'days': gap})
    return out


def build(reports: list[dict]) -> dict:
    """reports: the athlete's active reports (references excluded), each with 'evidence' rows and 'progression'
    (evidence.progression_from_snapshots / progression_from_eeg, uncapped)."""
    groups: dict[str, list[dict]] = {}
    singles: dict[str, list[dict]] = {}
    for rep in reports:
        pid = rep.get('pipeline_id')
        if pid not in ORDER:
            continue
        if rep.get('role') != 'comparison':
            singles.setdefault(pid, []).append({'pipeline_id': pid, 'title': rep.get('title'), 'report_id': rep.get('report_id'),
                                                'date': _day(rep.get('measurement_date')) or _day(rep.get('created_at'))})
            continue
        prog = {p.get('metric_id'): p for p in rep.get('progression') or []}
        for row in rep.get('evidence') or []:
            if not body_map.eeg_shown(row, rep):
                continue
            p = prog.get(row.get('metric_id')) or {}
            groups.setdefault(_key(rep, row), []).append(
                {'row': {**row, 'test_file': (p.get('test') or {}).get('file')}, 'report': rep,
                 'baseline_files': p.get('baseline_files') or []})
    metrics = [m for m in (metric_view(k, v) for k, v in groups.items()) if m]
    by_pid: dict[str, list[dict]] = {}
    for m in metrics:
        by_pid.setdefault(m['pipeline_id'], []).append(m)
    pipes = [pipeline_view(pid, by_pid.get(pid, []), singles.get(pid, [])) for pid in ORDER
             if by_pid.get(pid) or singles.get(pid)]
    cells = timeline(metrics, [s for v in singles.values() for s in v])
    totals = {d: sum(p['counts'][d] for p in pipes) for d in DIR_ORDER}
    n = len(metrics)
    outside = sum(p['outside'] for p in pipes)
    dates = sorted({c['date'] for c in cells})
    summary = (f'{n} measures across {len(pipes)} pipelines'
               + (f', from {fmt_day(dates[0])} to {fmt_day(dates[-1])}' if dates else '') + '. '
               + f'{outside} are outside the athlete\'s personal range at their latest test. '
               + (f'Where better is clear, {totals["improving"]} measures improved and {totals["declining"]} declined. '
                  if totals['improving'] or totals['declining'] else '')
               + (f'{totals["rising"] + totals["falling"]} more moved in a direction that depends on context.'
                  if totals['rising'] or totals['falling'] else '')).strip() if n else 'No comparisons yet for this athlete.'
    return {'schema': 'atlas-viz/1', 'pipelines': pipes, 'metrics': {m['key']: m for m in metrics}, 'timeline': cells,
            'links': links(cells), 'dates': dates, 'totals': totals, 'summary': summary,
            'undated_baselines': sum(1 for m in metrics for s in m['sessions'] if not s['date']),
            'synthetic': any(m['synthetic'] for m in metrics),
            'rules': {'trend_min': TREND_MIN, 'about_usual_sd': ABOUT_USUAL, 'near_edge_sd': NEAR_EDGE, 'flag_sd': 3,
                      'link_days': LINK_DAYS}}
