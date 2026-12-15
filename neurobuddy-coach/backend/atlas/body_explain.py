"""Plain-English explanation of one clicked site of the 3D body (owner 2026-12-14 04:30Z: "a description of what is
happening in the body at each site. include information from the claude API with special instructions to explain it
in plain english in the context of the part of the body that is clicked").

site_facts() collects, for one region and one session date, only what the Atlas already computed (body_map.build): the
results drawn there with their value, the athlete's own baseline and how far outside it they are, the change and trend,
the blood markers that may be related to that organ, and what was flagged together. describe() turns those facts into
a short plain sentence without AI. explain() sends the same facts to Claude (backend.ai_analysis.call_anthropic_json:
names pseudonymised, prompt-injection guard, structured JSON answer) with the instructions in PROMPT, removes any
statistics jargon and IDs, and checks every number in the answer against the facts. Answers are cached on disk by a
hash of the facts, so clicking the same site again costs nothing. Exploratory, never a diagnosis.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import evidence, registry

PROMPT_VERSION = 'atlas-body-site/3'
OUTSIDE = 3.0

PROMPT = """You explain ONE part of a 3D model of an athlete's body to a coach, in plain English. The coach clicked this \
part. SITE FACTS (JSON in the user message) hold everything the athlete's recordings say about it on one date.

Write for a coach with no statistics or medical training:
- what_it_is: one or two sentences on what this body part is and what it does during sport. General anatomy knowledge \
is fine here; no athlete numbers.
- what_the_recordings_show: one short item for EVERY result and blood marker in SITE FACTS, however many (most unusual first; leave none out). \
Say what was measured in everyday words, the athlete's value with its unit and their own usual value (baseline), and \
whether it sits inside their usual range, a bit above or below it, or far outside it ("far outside" = flag true). \
Compare only with the athlete's own baseline, never with population norms.
- what_it_may_mean: connect the findings to what this body part does, in two to four sentences. Use "may be related \
to"; give the most likely everyday explanation (training load, recovery, sleep, hydration, heat, travel, timing of the \
test, the device or the lab) and one alternative. Blood markers are measured in the blood: for an organ, say the \
marker may be related to this organ's work (making, storing, clearing or controlling it), never that the organ is \
damaged or diseased. EEG electrodes sit on the scalp over this area: say the signal is picked up there, not that it \
comes from this exact spot.
- what_to_check_next: one or two concrete, practical next steps for the coach (for example re-test after 48 hours of \
easy training, same time of day; check sleep and fluids; ask how the athlete feels). No medication or treatment advice; \
if a value is far outside the range on more than one occasion, suggest asking the team doctor.
- headline: one plain sentence (at most 20 words) summing up this body part today.

Rules:
- Numbers: use only numbers that appear in SITE FACTS, written exactly as given (same rounding). Never compute new \
numbers, percentages or differences. Dates may be written as in the facts.
- No statistics words: never write z, z-score, SD, standard deviation, sigma, p-value, tau, Kendall, regression or \
"confidence". Say "their usual range", "far outside their usual range", "rising over the last sessions".
- Never diagnose. Never write "not assessable", "stress score" or "diagnosis".
- Never write report, evidence or athlete IDs.
- If facts.synthetic is true, say once in what_it_may_mean that these are SYNTHETIC (made-up test) \
data. Do not use the word "demo" (athlete names are hidden from you and a common word can stand for one).
- If some pipelines are switched off (facts.pipelines_switched_off), do not guess what they would show.
- Detailed yet concise: about 120 to 200 words in total, no filler, no greetings."""

SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['headline', 'what_it_is', 'what_the_recordings_show', 'what_it_may_mean', 'what_to_check_next'],
    'properties': {
        'headline': {'type': 'string'},
        'what_it_is': {'type': 'string'},
        'what_the_recordings_show': {'type': 'array', 'items': {'type': 'string'}},
        'what_it_may_mean': {'type': 'string'},
        'what_to_check_next': {'type': 'string'},
    },
}
_Z = re.compile(r'\s*\b(?:at\s+)?(?:a\s+)?z(?:-score)?\s*(?:of\s*|[=:≈]\s*)\d+(?:\.\d+)?', re.I)
BANNED = re.compile(r'not assessable|stress score|\bdiagnos', re.I)


def _r(v, nd=2):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, nd)


def _pipe_name(pid: str) -> str:
    return (registry.pipeline(pid) or {}).get('name') or pid


def _status(z, status) -> str:
    if status == 'descriptive' or z is None:
        return 'measured, no personal baseline comparison yet'
    if status == 'outside' or abs(z) >= OUTSIDE:
        return 'far outside the usual range (flagged), ' + ('above' if z > 0 else 'below')
    if abs(z) >= 1.5:
        return 'inside the usual range, towards the ' + ('high' if z > 0 else 'low') + ' end'
    return 'close to the usual value'


def site_facts(B: dict, key: str, date: str | None = None, off: list[str] | None = None) -> dict | None:
    """Everything the Atlas computed about one region on one date (the newest when date is missing). None = unknown region."""
    if key not in B['regions']:
        return None
    frames = B.get('frames') or []
    f = next((x for x in frames if x['date'] == date), frames[-1] if frames else None)
    r = (f or {}).get('regions', {}).get(key)
    o = (f or {}).get('organs', {}).get(key)
    results = []
    for mk in (r or {}).get('metrics', []):
        m, row = B['metrics'][mk], f['rows'][mk]
        s = next((x for x in reversed(m['series']) if x['date'] == row['date']), m['series'][-1])
        tr = row.get('trend') or {}
        results.append({
            'measure': m['label'], 'pipeline': f'{m["pipeline_id"]} {_pipe_name(m["pipeline_id"])}', 'date': s['date'],
            'value': _r(s['value'], 3), 'unit': m.get('unit') or '', 'usual_value': _r(s.get('baseline'), 3),
            'usual_range_low': _r(s.get('baseline_low'), 3), 'usual_range_high': _r(s.get('baseline_high'), 3),
            'baseline_sessions': s.get('baseline_n'), 'flag': row['status'] == 'outside',
            'where_it_sits': _status(_r(row.get('z')), row['status']),
            'change_since_previous_session': ('first test session' if row.get('change_sd') is None else
                                              'larger than usual' if abs(row['change_sd']) >= OUTSIDE else 'within usual'),
            'trend': tr.get('text') or tr.get('direction') or '', 'quality': s.get('quality') or '',
            'why_drawn_here': B['why'].get(m.get('why'), ''),
        })
    results.sort(key=lambda x: (not x['flag'], x['where_it_sits'].startswith('close')))
    markers = []
    for x in (o or {}).get('markers', []):
        m = B['metrics'][x['metric']]
        when = f['rows'][x['metric']]['date']
        s = next((y for y in reversed(m['series']) if y['date'] == when), {})
        markers.append({'marker': m['label'], 'pipeline': f'{m["pipeline_id"]} {_pipe_name(m["pipeline_id"])}',
                        'value': _r(s.get('value'), 3), 'unit': m.get('unit') or '', 'usual_value': _r(s.get('baseline'), 3),
                        'flag': x['status'] == 'outside', 'where_it_sits': _status(_r(x.get('z')), x['status']),
                        'why_it_may_relate_to_this_organ': x['why'], 'date': s.get('date')})
    markers.sort(key=lambda x: not x['flag'])
    links = [{'other_site': B['regions'].get(ln['b'] if ln['a'] == key else ln['a'], {}).get('label'),
              'pipelines': ln['pipelines']} for ln in (f or {}).get('links', []) if key in (ln['a'], ln['b'])]
    reg = B['regions'][key]
    return {'site': reg['label'], 'kind': reg['group'], 'date': (f or {}).get('date'), 'synthetic': bool(B.get('synthetic')),
            'results': results, 'related_blood_markers': markers, 'flagged_together_with': links,
            'pipelines_switched_off': sorted(off or [])}


def describe(facts: dict) -> str:
    """One or two plain sentences without AI (always shown, also when no AI key is set)."""
    res, mk = facts['results'], facts['related_blood_markers']
    if not res and not mk:
        return f'No recording in the Atlas measures the {facts["site"].lower()} yet.'
    parts = []
    if res:
        hot = [x for x in res if x['flag']]
        parts.append(f'{len(res)} result(s) are drawn here' + (f'; {len(hot)} far outside the athlete\'s usual range: '
                     + ', '.join(f'{x["measure"]} ({x["where_it_sits"].split(", ")[-1]})' for x in hot) if hot
                     else '; all inside the athlete\'s usual range') + '.')
    if mk:
        hot = [x for x in mk if x['flag']]
        parts.append(f'{len(mk)} blood marker(s) may be related to this organ' + (
            f'; far outside the usual range: ' + ', '.join(f'{x["marker"]} ({x["where_it_sits"].split(", ")[-1]})' for x in hot)
            if hot else '; none far outside the usual range') + '.')
    return ' '.join(parts)


def _numbers(obj) -> list[float]:
    out = []
    if isinstance(obj, dict):
        for v in obj.values():
            out += _numbers(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _numbers(v)
    elif isinstance(obj, bool):
        pass
    elif isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, str):
        out += [float(m.replace('−', '-')) for m in re.findall(r'[-−]?\d+(?:\.\d+)?', obj)]
    return out


def _clean(text: str) -> str:
    text = evidence.strip_stats(evidence.strip_citations(text or ''))
    text = _Z.sub('', text)                                   # unsigned "at z = 4.1" too (the shared helper wants a sign)
    return re.sub(r'\s{2,}', ' ', re.sub(r'\s+([,.;])', r'\1', text)).strip()


def cache_key(facts: dict, model: str, version: str = PROMPT_VERSION) -> str:
    return hashlib.sha256(json.dumps([version, model, facts], sort_keys=True).encode()).hexdigest()[:32]


def explain(facts: dict, cache_dir: Path, call=None, model: str = '') -> dict:
    """Claude's plain-English reading of the site facts, cached by their hash. call: ai_analysis.call_anthropic_json."""
    key = cache_key(facts, model)
    path = cache_dir / f'{key}.json'
    if path.is_file():
        try:
            return {**json.loads(path.read_text()), 'cached': True}
        except ValueError:
            pass
    if call is None:
        from backend import ai_analysis
        call = ai_analysis.call_anthropic_json
    system = [{'type': 'text', 'text': PROMPT, 'cache_control': {'type': 'ephemeral'}}]
    messages = [{'role': 'user', 'content': 'SITE FACTS:\n' + json.dumps(facts, ensure_ascii=False, indent=1)}]
    res = call(system, messages, SCHEMA, max_tokens=32000)
    d = res['data']
    out = {'headline': _clean(d.get('headline')), 'what_it_is': _clean(d.get('what_it_is')),
           'what_the_recordings_show': [_clean(x) for x in d.get('what_the_recordings_show') or []],
           'what_it_may_mean': _clean(d.get('what_it_may_mean')), 'what_to_check_next': _clean(d.get('what_to_check_next'))}
    numbered = ' '.join([out['headline'], *out['what_the_recordings_show'], out['what_it_may_mean'], out['what_to_check_next']])
    known = _numbers(facts) + [48.0, 24.0, 72.0, 1.0, 2.0, 3.0, 7.0]     # everyday re-test intervals and counts
    result = {'explanation': out, 'number_check': evidence.unmatched_against(numbered, known),
              'wording_check': sorted({m.group(0).lower() for m in BANNED.finditer(numbered + ' ' + out['what_it_is'])}),
              'model': res.get('model'), 'prompt_version': PROMPT_VERSION, 'site': facts['site'], 'date': facts['date']}
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result))
    return {**result, 'cached': False}


# ------------------------------------------------- the body over time (owner 2026-12-14 06:45Z)
STORY_VERSION = 'atlas-body-story/2'
STORY_PROMPT = """You retell, in plain English, what an athlete's recordings show in the different parts of their body \
as time goes on. STORY FACTS (JSON in the user message) list each test session date with what changed where (the \
3D body of the Atlas). Each event names the body part, the measure, the pipeline, what happened and the value against \
the athlete's own usual value.

Write for a coach with no statistics or medical training:
- headline: one plain sentence (at most 25 words) on how the body changed over these sessions.
- over_time: one item for EVERY session date in STORY FACTS, oldest first, leave none out. date exactly as \
given; what_happened = one to three sentences on which parts of the body changed and how ("the right thigh muscles", \
"the heart", "the liver"), compared with the athlete's own usual range and with the session before. Name every body part and result that changed on that date, however many.
- body_parts_to_watch: EVERY part of the body that moved outside the usual range or changed more than usual at any \
time, however many: body_part and what_changed \
(one sentence across the sessions: when it first moved outside the usual range, whether it came back, the direction).
- what_it_may_mean: two to four sentences. Use "may be related to"; give the most likely everyday explanation \
(training load, recovery, sleep, hydration, heat, travel, timing of the test, the device or the lab) and one \
alternative. When different parts of the body changed in the same session, say they changed together and may be \
related, never that one caused the other. Blood markers are measured in the blood: say they may be related to an \
organ's work, never that an organ is damaged. EEG is picked up from the scalp over an area.
- what_to_check_next: one or two concrete, practical next steps. No medication or treatment advice; if something \
stays far outside the usual range over several sessions, suggest asking the team doctor.

Rules:
- Numbers: use only numbers that appear in STORY FACTS, written exactly as given. Never compute new numbers, \
percentages or differences. Dates exactly as given.
- No statistics words: never write z, z-score, SD, standard deviation, sigma, p-value, tau, Kendall, regression or \
"confidence". Say "their usual range", "far outside their usual range", "rising over the last sessions".
- Never diagnose. Never write "not assessable", "stress score" or "diagnosis". Never write report, evidence or IDs.
- If facts.synthetic is true, say once in what_it_may_mean that these are SYNTHETIC (made-up test) data. Do not use \
the word "demo" (athlete names are hidden from you and a common word can stand for one).
- If some pipelines are switched off (facts.pipelines_switched_off), do not guess what they would show.
- Detailed yet concise: list everything, however long that makes the answer, in short plain sentences; no filler, no greetings."""

STORY_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['headline', 'over_time', 'body_parts_to_watch', 'what_it_may_mean', 'what_to_check_next'],
    'properties': {
        'headline': {'type': 'string'},
        'over_time': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['date', 'what_happened'],
            'properties': {'date': {'type': 'string'}, 'what_happened': {'type': 'string'}}}},
        'body_parts_to_watch': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['body_part', 'what_changed'],
            'properties': {'body_part': {'type': 'string'}, 'what_changed': {'type': 'string'}}}},
        'what_it_may_mean': {'type': 'string'},
        'what_to_check_next': {'type': 'string'},
    },
}


def story_facts(B: dict, story: list[dict], off: list[str] | None = None) -> dict:
    """The deterministic story, trimmed for Claude: the last 12 session dates, the most telling events first."""
    sessions = []
    for s in story:                                   # every session and every result (owner 2026-12-14 07:23Z)
        ev = [{'body_part': e['where'], 'measure': e['measure'], 'pipeline': e['pipeline'],
               'what_happened': e['kind'].replace('_', ' '), 'value': e['value'], 'usual_value': e['usual'],
               'unit': e['unit'], 'far_outside_usual_range': e['flag'], 'sentence': e['text']}
              for e in s['events']]
        sessions.append({'date': s['date'], 'summary': s['summary'], 'events': ev,
                         'flagged_together': s['flagged_together']})
    return {'synthetic': bool(B.get('synthetic')), 'sessions': sessions, 'pipelines_switched_off': sorted(off or [])}


def explain_story(facts: dict, cache_dir: Path, call=None, model: str = '') -> dict:
    """Claude's plain-English retelling of the body over time, cached by the facts' hash; numbers and wording checked."""
    key = cache_key(facts, model, STORY_VERSION)
    path = cache_dir / f'story-{key}.json'
    if path.is_file():
        try:
            return {**json.loads(path.read_text()), 'cached': True}
        except ValueError:
            pass
    if call is None:
        from backend import ai_analysis
        call = ai_analysis.call_anthropic_json
    system = [{'type': 'text', 'text': STORY_PROMPT, 'cache_control': {'type': 'ephemeral'}}]
    messages = [{'role': 'user', 'content': 'STORY FACTS:\n' + json.dumps(facts, ensure_ascii=False, indent=1)}]
    res = call(system, messages, STORY_SCHEMA, max_tokens=64000)
    d = res['data']
    known_dates = {s['date'] for s in facts['sessions']}
    out = {'headline': _clean(d.get('headline')),
           'over_time': [{'date': x.get('date'), 'what_happened': _clean(x.get('what_happened'))}
                         for x in d.get('over_time') or [] if x.get('date') in known_dates],
           'body_parts_to_watch': [{'body_part': _clean(x.get('body_part')), 'what_changed': _clean(x.get('what_changed'))}
                                   for x in d.get('body_parts_to_watch') or []],
           'what_it_may_mean': _clean(d.get('what_it_may_mean')), 'what_to_check_next': _clean(d.get('what_to_check_next'))}
    text = ' '.join([out['headline'], *(x['what_happened'] for x in out['over_time']),
                     *(x['what_changed'] for x in out['body_parts_to_watch']), out['what_it_may_mean'], out['what_to_check_next']])
    known = _numbers(facts) + [48.0, 24.0, 72.0, 1.0, 2.0, 3.0, 7.0]
    result = {'explanation': out, 'number_check': evidence.unmatched_against(text, known),
              'wording_check': sorted({m.group(0).lower() for m in BANNED.finditer(text)}),
              'model': res.get('model'), 'prompt_version': STORY_VERSION}
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result))
    return {**result, 'cached': False}
