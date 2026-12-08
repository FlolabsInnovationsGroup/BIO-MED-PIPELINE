"""Ideal training protocol from the AI analysis (owner request 2026-12-07 02:39Z).

"Create an ideal training protocol for where the athlete is based on the data." One saved protocol per AI report (P10).
The model sees the same evidence package and AI report text as the coach chat (coach_chat.system_blocks), so it can only
use this athlete's numbers from the evidence; the result is number-checked with evidence.unmatched_numbers and never
shows evidence or report IDs. It is coaching guidance for the coach to adapt, not medical advice.
"""
from __future__ import annotations

import json

from . import evidence

PROTOCOL_VERSION = 'atlas-protocol/1'

_str_list = {'type': 'array', 'items': {'type': 'string'}}

SCHEMA = {
    'type': 'object',
    'properties': {
        'title': {'type': 'string'},
        'where_now': _str_list,
        'goal': {'type': 'string'},
        'phases': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {'name': {'type': 'string'}, 'weeks': {'type': 'string'}, 'aim': {'type': 'string'},
                           'key_sessions': _str_list, 'progression': {'type': 'string'},
                           'move_on_when': {'type': 'string'}},
            'required': ['name', 'weeks', 'aim', 'key_sessions', 'progression', 'move_on_when'],
            'additionalProperties': False}},
        'week': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {'day': {'type': 'string'}, 'session': {'type': 'string'}, 'dose': {'type': 'string'},
                           'intensity': {'type': 'string'}, 'why': {'type': 'string'}},
            'required': ['day', 'session', 'dose', 'intensity', 'why'], 'additionalProperties': False}},
        'daily_routine': _str_list,
        'recovery_and_nutrition': _str_list,
        'conditions_and_travel': _str_list,
        'monitoring': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {'measure': {'type': 'string'}, 'how_often': {'type': 'string'},
                           'act_when': {'type': 'string'}},
            'required': ['measure', 'how_often', 'act_when'], 'additionalProperties': False}},
        'retest': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {'test': {'type': 'string'}, 'when': {'type': 'string'}, 'worked_if': {'type': 'string'}},
            'required': ['test', 'when', 'worked_if'], 'additionalProperties': False}},
        'cautions': _str_list,
    },
    'required': ['title', 'where_now', 'goal', 'phases', 'week', 'daily_routine', 'recovery_and_nutrition',
                 'conditions_and_travel', 'monitoring', 'retest', 'cautions'],
    'additionalProperties': False,
}

REQUEST = """Create the ideal training protocol for this athlete, for where the athlete is NOW according to every pipeline's
latest findings in the evidence package and the AI report.

Standing rule (owner 2026-12-06): DETAILED AND CONCISE. Every line carries a fact, a number or an action. Name the
finding each choice answers (pipeline, metric, value vs the athlete's own baseline, date). Doses are concrete: sets,
reps, load or %1RM, intensity (heart rate zone, RPE, pace or power), duration, rest, frequency, timing in the day.
No preamble, no generic wellness filler, no evidence or report IDs.

Return one JSON object:
- title: short, e.g. "6-week protocol: rebuild aerobic base while sleep recovers".
- where_now: 4-8 bullets, the current status that drives the plan (strengths and limiters), each with its metric, value
  vs baseline and date. Say once if the data are SYNTHETIC.
- goal: one or two sentences, what this block should achieve and how it will be measured.
- phases: 2-4 phases in order. weeks like "Weeks 1-2". aim: one sentence. key_sessions: 2-4 sessions with full doses.
  progression: how load rises week to week (numbers). move_on_when: the objective criterion to start the next phase.
- week: the template week for phase 1, Monday to Sunday (7 entries, rest days included), each with session, dose,
  intensity and why (the finding it answers).
- daily_routine: 4-7 bullets (sleep timing, morning measures, mobility or activation, meal timing), concrete times/doses.
- recovery_and_nutrition: 3-6 bullets tied to the recovery, nutrition and blood findings (general guidance figures allowed,
  say they are general guidance).
- conditions_and_travel: 2-5 bullets for the heat, weather and jet-lag findings (what to change on hot or travel days).
- monitoring: 4-7 rows: what to track, how often, and the threshold that changes the plan (e.g. "morning RMSSD below
  the athlete's baseline range 2 days running: swap the interval day for zone 1").
- retest: 3-6 rows: which pipeline test to repeat, when, and the result that shows the protocol worked.
- cautions: 1-4 bullets: lab or clinical findings for the team doctor, injury-screen asymmetries to clear with the
  physio, and the note that this is coaching guidance, not medical advice.

Only pipelines with reports may drive the plan. If a pipeline has no report, do not invent its values; say in where_now
which inputs are missing if they would change the plan."""


def messages() -> list[dict]:
    return [{'role': 'user', 'content': REQUEST}]


def clean(data: dict) -> dict:
    def strs(v, n):
        return [evidence.strip_citations(str(x)).strip()[:600] for x in (v or []) if str(x).strip()][:n]

    def rows(v, keys, n):
        return [{k: evidence.strip_citations(str(r.get(k, ''))).strip()[:600] for k in keys}
                for r in (v or []) if isinstance(r, dict)][:n]

    phases = []
    for p in (data.get('phases') or [])[:6]:
        if isinstance(p, dict):
            phases.append({**{k: evidence.strip_citations(str(p.get(k, ''))).strip()[:600]
                              for k in ('name', 'weeks', 'aim', 'progression', 'move_on_when')},
                           'key_sessions': strs(p.get('key_sessions'), 6)})
    return {
        'title': evidence.strip_citations(str(data.get('title') or 'Training protocol')).strip()[:160],
        'where_now': strs(data.get('where_now'), 10),
        'goal': evidence.strip_citations(str(data.get('goal') or '')).strip()[:800],
        'phases': phases,
        'week': rows(data.get('week'), ('day', 'session', 'dose', 'intensity', 'why'), 7),
        'daily_routine': strs(data.get('daily_routine'), 8),
        'recovery_and_nutrition': strs(data.get('recovery_and_nutrition'), 8),
        'conditions_and_travel': strs(data.get('conditions_and_travel'), 6),
        'monitoring': rows(data.get('monitoring'), ('measure', 'how_often', 'act_when'), 8),
        'retest': rows(data.get('retest'), ('test', 'when', 'worked_if'), 8),
        'cautions': strs(data.get('cautions'), 5),
    }


def _cell(s: str) -> str:
    return s.replace('|', '/').replace('\n', ' ')


def to_markdown(p: dict) -> str:
    out = [f'## {p["title"]}', '', '### Where the athlete is now'] + [f'- {x}' for x in p['where_now']]
    out += ['', f'**Goal.** {p["goal"]}', '', '### Phases']
    for ph in p['phases']:
        out += ['', f'**{ph["name"]}** ({ph["weeks"]}). {ph["aim"]}'] + [f'- {s}' for s in ph['key_sessions']]
        out += [f'- Progression: {ph["progression"]}', f'- Move on when: {ph["move_on_when"]}']
    if p['week']:
        out += ['', '### Template week (phase 1)', '', '| Day | Session | Dose | Intensity | Why |', '|---|---|---|---|---|']
        out += ['| ' + ' | '.join(_cell(r[k]) for k in ('day', 'session', 'dose', 'intensity', 'why')) + ' |' for r in p['week']]
    for head, key in (('Daily routine', 'daily_routine'), ('Recovery and nutrition', 'recovery_and_nutrition'),
                      ('Weather, heat and travel', 'conditions_and_travel')):
        if p[key]:
            out += ['', f'### {head}'] + [f'- {x}' for x in p[key]]
    if p['monitoring']:
        out += ['', '### Monitoring', '', '| Measure | How often | Change the plan when |', '|---|---|---|']
        out += ['| ' + ' | '.join(_cell(r[k]) for k in ('measure', 'how_often', 'act_when')) + ' |' for r in p['monitoring']]
    if p['retest']:
        out += ['', '### Re-test', '', '| Test | When | It worked if |', '|---|---|---|']
        out += ['| ' + ' | '.join(_cell(r[k]) for k in ('test', 'when', 'worked_if')) + ' |' for r in p['retest']]
    if p['cautions']:
        out += ['', '### Cautions'] + [f'- {x}' for x in p['cautions']]
    return '\n'.join(out) + '\n'


def warnings(p: dict, package: dict) -> list[str]:
    """Numbers that match no evidence value. In a protocol most are doses or general guidance, so these are a prompt to
    check the 'where now' lines, not an error."""
    status_text = '\n'.join(p['where_now'] + [p['goal']])
    return evidence.unmatched_numbers(status_text, package)


def out(row: dict) -> dict:
    data = json.loads(row['data']) if row.get('data') else None
    return {'report_id': row['id'], 'status': row['status'], 'error': row.get('error'), 'version': PROTOCOL_VERSION,
            'updated_at': row.get('updated_at'), 'model': row.get('model'),
            'protocol': data, 'html': evidence.markdown_html(to_markdown(data)) if data else '',
            'markdown': to_markdown(data) if data else '',
            'numeric_warnings': json.loads(row['warnings']) if row.get('warnings') else []}
