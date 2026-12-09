"""Ideal training protocol from the AI analysis (owner request 2026-12-07 02:39Z).

"Create an ideal training protocol for where the athlete is based on the data." One saved protocol per AI report (P10).
The model sees the same evidence package and AI report text as the coach chat (coach_chat.system_blocks), so it can only
use this athlete's numbers from the evidence; the result is number-checked with evidence.unmatched_numbers and never
shows evidence or report IDs. It is coaching guidance for the coach to adapt, not medical advice.

Owner 2026-12-08 (atlas-protocol/2): the plan is built to BULLETPROOF the athlete. It is organised around eight areas,
always in this order: injury resistance, recovery, progression, strength, endurance, health, well-being, optimisation.
"""
from __future__ import annotations

import json

from . import evidence

PROTOCOL_VERSION = 'atlas-protocol/3'

PILLARS = {
    'injury_resistance': 'Injury resistance',
    'recovery': 'Recovery',
    'progression': 'Progression',
    'strength': 'Strength',
    'endurance': 'Endurance',
    'health': 'Health',
    'well_being': 'Well-being',
    'optimisation': 'Optimisation',
}

_str_list = {'type': 'array', 'items': {'type': 'string'}}

SCHEMA = {
    'type': 'object',
    'properties': {
        'title': {'type': 'string'},
        'where_now': _str_list,
        'goal': {'type': 'string'},
        'pillars': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {'pillar': {'type': 'string', 'enum': list(PILLARS)}, 'where_now': {'type': 'string'},
                           'aim': {'type': 'string'}, 'actions': _str_list, 'measure': {'type': 'string'}},
            'required': ['pillar', 'where_now', 'aim', 'actions', 'measure'], 'additionalProperties': False}},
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
    'required': ['title', 'where_now', 'goal', 'pillars', 'phases', 'week', 'daily_routine', 'recovery_and_nutrition',
                 'conditions_and_travel', 'monitoring', 'retest', 'cautions'],
    'additionalProperties': False,
}

REQUEST = """Create the ideal training protocol for this athlete, for where the athlete is NOW according to every pipeline's
latest findings in the evidence package and the AI report. The protocol exists to BULLETPROOF the athlete (owner
2026-12-08): make them harder to injure, quicker to recover, steadily progressing, stronger, fitter, healthier, mentally
well and optimised. Every choice in the plan serves one or more of these eight areas, and the plan says which.

Standing rule (owner 2026-12-06): DETAILED AND CONCISE. Every line carries a fact, a number or an action. Name the
finding each choice answers (pipeline, metric, value vs the athlete's own baseline, date). Doses are concrete: sets,
reps, load or %1RM, intensity (heart rate zone, RPE, pace or power), duration, rest, frequency, timing in the day.
No preamble, no generic wellness filler, no evidence or report IDs, no em dashes. Plain English (owner 2026-12-09):
no statistics jargon (no z-scores, SD, "baseline mean", "delta"); describe findings as "lower than usual for them" with the
everyday value and unit.

Return one JSON object:
- title: short, e.g. "6-week bulletproofing block: rebuild aerobic base while sleep recovers".
- where_now: 4-8 bullets, the current status that drives the plan (strengths and limiters), each with its metric, value
  vs baseline and date. Say once if the data are SYNTHETIC.
- goal: one or two sentences, what this block should achieve and how it will be measured.
- pillars: EXACTLY eight entries, one per area, in this order: injury_resistance, recovery, progression, strength,
  endurance, health, well_being, optimisation. For each:
  where_now: one sentence with the findings for this area (pipeline, metric, value vs baseline, date), or the inputs that
  are missing if no pipeline covers it (then keep the actions to safe general practice and say it is general).
  aim: one sentence, what this block changes in this area.
  actions: 2-4 concrete actions with full doses and timing. Injury resistance: prehab, tissue capacity, asymmetry and
  landing or running-mechanics work, load management (for example weekly load change limits). Recovery: sleep, deloads,
  session spacing, recovery modalities. Progression: how load and intensity rise and when to hold or back off.
  Strength: lifts, sets, reps, %1RM, frequency. Endurance: zones, durations, intervals, weekly volume. Health: blood,
  nutrition, body mass, heat and travel. Well-being: stress, mood, motivation, check-ins, mental skills. Optimisation:
  the small, specific gains that fit this athlete (technique cues, pacing, fuelling, timing, niche techniques).
  measure: the metric and pipeline that shows this area is improving, and the threshold that changes the plan.
- phases: 2-4 phases in order. weeks like "Weeks 1-2". aim: one sentence naming the areas it builds first.
  key_sessions: 2-4 sessions with full doses. progression: how load rises week to week (numbers). move_on_when: the
  objective criterion to start the next phase.
- week: the template week for phase 1, Monday to Sunday (7 entries, rest days included), each with session, dose,
  intensity and why (the finding it answers and the area it builds, for example "Injury resistance: hop asymmetry").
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
    by_pillar = {}
    for p in data.get('pillars') or []:
        if isinstance(p, dict) and p.get('pillar') in PILLARS and p['pillar'] not in by_pillar:
            by_pillar[p['pillar']] = {'pillar': p['pillar'], 'name': PILLARS[p['pillar']],
                                      **{k: evidence.strip_citations(str(p.get(k, ''))).strip()[:600]
                                         for k in ('where_now', 'aim', 'measure')},
                                      'actions': strs(p.get('actions'), 5)}
    return {
        'title': evidence.strip_citations(str(data.get('title') or 'Training protocol')).strip()[:160],
        'where_now': strs(data.get('where_now'), 10),
        'goal': evidence.strip_citations(str(data.get('goal') or '')).strip()[:800],
        'pillars': [by_pillar[k] for k in PILLARS if k in by_pillar],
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
    out += ['', f'**Goal.** {p["goal"]}']
    if p.get('pillars'):
        out += ['', '### Bulletproofing the athlete, area by area']
        for pl in p['pillars']:
            out += ['', f'**{pl["name"]}.** {pl["aim"]}', f'- Now: {pl["where_now"]}']
            out += [f'- {a}' for a in pl['actions']]
            out += [f'- Measure: {pl["measure"]}']
    out += ['', '### Phases']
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
    status_text = '\n'.join(p['where_now'] + [p['goal']] + [pl['where_now'] for pl in p.get('pillars') or []])
    return evidence.unmatched_numbers(status_text, package)


def out(row: dict) -> dict:
    data = json.loads(row['data']) if row.get('data') else None
    return {'report_id': row['id'], 'status': row['status'], 'error': row.get('error'), 'version': PROTOCOL_VERSION,
            'updated_at': row.get('updated_at'), 'model': row.get('model'),
            'protocol': data, 'html': evidence.markdown_html(to_markdown(data)) if data else '',
            'markdown': to_markdown(data) if data else '',
            'numeric_warnings': json.loads(row['warnings']) if row.get('warnings') else []}
