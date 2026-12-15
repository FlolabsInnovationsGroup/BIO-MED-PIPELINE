"""What is seen in each part of the body as time goes on (owner 2026-12-14 06:45Z: "below the 3D model, put an
explanation of what is observed in the various body parts as time goes on in the recordings").

story() walks the 3D Body's session dates (body_map.build frames) and, for every result recorded on that date, says in
plain words what changed in the part of the body where it is drawn, compared with the athlete's own baselines and with
the previous test session: newly far outside the usual range (beyond ±3 SD, the pipeline's own flag), still far outside,
back inside, a change since the last session larger than usual, a trend over the sessions. Blood markers also say which
organs they "may be related to". Deterministic (no AI, no new statistics): every number is one the pipelines computed.
The 3D Body panel shows the entry for the date on the slider and follows Play. Claude can retell it in plain English
(body_explain.explain_story), from these entries only.
"""
from __future__ import annotations

import re

from . import registry

OUTSIDE = 3.0
ORDER = {'new_flag': 0, 'jump': 1, 'back': 2, 'still_flag': 3, 'trend': 4, 'first': 5, 'steady': 6}


def nice(v):
    """A readable number for a coach: 3 significant figures at most (40.885 -> 40.9, 1234.5 -> 1235, 0.6321 -> 0.63)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    a = abs(x)
    nd = 0 if a >= 100 else 1 if a >= 10 else 2
    y = round(x, nd)
    return int(y) if nd == 0 or y == int(y) else y


def _pipe(pid: str) -> str:
    return f'{pid} {(registry.pipeline(pid) or {}).get("name") or ""}'.strip()


def _where(labels: list[str]) -> str:
    return ', '.join(labels)                         # every part named, however many (owner 2026-12-14 07:23Z)


def _side(z) -> str:
    return 'above' if (z or 0) > 0 else 'below'


def _fmt(v, unit: str) -> str:
    n = nice(v)
    return '' if n is None else f'{n} {unit}'.strip()


def event(B: dict, key: str, row: dict, prev: dict | None) -> dict | None:
    """One result recorded on this date, as a plain sentence about the body part where it is drawn."""
    m = B['metrics'][key]
    s = next((x for x in reversed(m['series']) if x['date'] == row['date']), None)
    if s is None:
        return None
    labels = [B['regions'][p]['label'] for p in m['parts'] if p in B['regions']]
    status, z = row['status'], row.get('z')
    val, usual = _fmt(s['value'], m.get('unit') or ''), _fmt(s.get('baseline'), m.get('unit') or '')
    vs = f'{val} against a usual {usual}' if val and usual else val
    tr = row.get('trend') or {}
    ch = row.get('change_sd')
    context = 'not flagged' in str(m['label']).lower() or str(m['label']).lower().startswith('signal quality')
    if context:                                      # shown for context in the reports, never told as a change
        kind = 'steady'
        lab = re.sub(r'\s*\(shown, not flagged\)', '', m['label']).strip()   # say it once (owner screenshot 07:38Z)
        text = f'{lab} (for context, not flagged): {val}.'
    elif status == 'outside' and (prev or {}).get('status') != 'outside':
        kind = 'new_flag'
        text = f'{m["label"]} moved far outside the athlete\'s usual range ({_side(z)}): {vs}.'
    elif status == 'outside':
        kind = 'still_flag'
        text = f'{m["label"]} is still far outside the usual range ({_side(z)}): {vs}.'
    elif (prev or {}).get('status') == 'outside' and status != 'descriptive':
        kind = 'back'
        text = f'{m["label"]} came back inside the usual range: {vs}.'
    elif ch is not None and abs(ch) >= OUTSIDE:
        kind = 'jump'
        text = (f'{m["label"]} {"rose" if ch > 0 else "fell"} more than usual since the previous session, '
                f'though it is still inside the usual range: {vs}.')
    elif tr.get('direction') in ('rising', 'falling'):
        kind = 'trend'
        text = f'{m["label"]} has been {tr["direction"]} steadily over the last {tr.get("n")} sessions: now {vs}.'
    elif prev is None:
        kind = 'first'
        text = (f'{m["label"]} was measured for the first time here: {vs}.' if status != 'descriptive' else
                f'{m["label"]} was measured: {val} (no personal baseline comparison yet).')
    elif status == 'descriptive':
        kind = 'steady'
        text = f'{m["label"]}: {val} (no personal baseline comparison yet).'
    else:
        kind = 'steady'
        text = f'{m["label"]} stayed inside the athlete\'s usual range: {vs}.'
    if kind != 'trend' and not context and tr.get('direction') in ('rising', 'falling'):
        text += f' It has been {tr["direction"]} over the last {tr.get("n")} sessions.'
    organs = [B['regions'][o]['label'] for o in (m.get('organs') or {}) if o in B['regions']]
    if organs and kind in ('new_flag', 'still_flag', 'jump', 'back'):
        text += f' As a blood marker it may be related to the work of the {_where([o.lower() for o in organs])}.'
    return {'kind': kind, 'metric': key, 'parts': m['parts'], 'where': _where(labels), 'measure': m['label'],
            'pipeline': _pipe(m['pipeline_id']), 'flag': status == 'outside', 'text': text,
            'value': nice(s['value']), 'usual': nice(s.get('baseline')), 'unit': m.get('unit') or '',
            'organs': list((m.get('organs') or {}).keys())}


def story(B: dict) -> list[dict]:
    """One entry per session date of the 3D Body (same order as B['frames'])."""
    out = []
    for f in B.get('frames') or []:
        events = []
        for key, row in f['rows'].items():
            if row['date'] != f['date']:
                continue                                     # not re-measured on this date: nothing new to tell
            series = B['metrics'][key]['series']
            i = next((j for j, s in enumerate(series) if s['date'] == row['date']), None)
            prev = series[i - 1] if i else None
            e = event(B, key, row, prev)
            if e:
                events.append(e)
        events.sort(key=lambda e: (ORDER[e['kind']], e['where'], e['measure']))
        new = [e for e in events if e['kind'] == 'new_flag']
        still = [e for e in events if e['kind'] == 'still_flag']
        back = [e for e in events if e['kind'] == 'back']
        measured = sum(1 for k, r in f['rows'].items() if r['date'] == f['date'])
        pipes = sorted({B['metrics'][k]['pipeline_id'] for k, r in f['rows'].items() if r['date'] == f['date']})
        if not measured:
            summary = 'No new test results on this date; the body shows the latest results from earlier sessions.'
        else:
            bits = [f'{measured} new result(s) from {", ".join(pipes)}']
            if new:
                bits.append(f'newly far outside the usual range in the {_where(sorted({e["where"] for e in new}))}')
            if still:
                bits.append(f'still far outside in the {_where(sorted({e["where"] for e in still}))}')
            if back:
                bits.append(f'back inside the usual range in the {_where(sorted({e["where"] for e in back}))}')
            if not (new or still or back):
                bits.append('everything inside the athlete\'s usual range')
            summary = '; '.join(bits) + '.'
        together = [{'a': B['regions'][ln['a']]['label'], 'b': B['regions'][ln['b']]['label'], 'pipelines': ln['pipelines']}
                    for ln in f.get('links') or [] if ln['a'] in B['regions'] and ln['b'] in B['regions']]
        out.append({'date': f['date'], 'summary': summary, 'events': events, 'more': 0, 'flagged_together': together})
    return out
