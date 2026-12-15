"""Shared machinery for the side-chat "modes" (owner 2026-12-13 05:54Z): AI Analysis modes and Input-tab layout modes.

A mode kind has a CATALOGUE of plain choices: group -> (label, single choice?, {value: (label, payload)}). A mode is a
small JSON object of those choices (plus an optional wish in the user's words for kinds that allow it), validated here.
Each conversation of the side chat is one mode; "Original" (no settings) is always available. The chat (Claude) only
PROPOSES steer ids "group:value"; nothing it writes is applied without validation and the user's Apply.
"""
from __future__ import annotations

import copy
import json

from . import steering

ORIGINAL_ID = 'original'
ORIGINAL_NAME = 'Original'
START = 'Start.'
NEW_SET = 'Show me a new set of options.'
MAX_TURNS = 40


class ModeError(ValueError):
    pass


class ModeKind:
    def __init__(self, *, catalogue: dict, defaults: dict, categories: dict, prompt: str, cannot: list[str],
                 original_summary: str, max_wish: int = 300, data_label: str = 'MODE DATA', extras: dict | None = None):
        self.catalogue, self.defaults, self.categories = catalogue, defaults, categories
        self.prompt, self.cannot, self.original_summary = prompt, cannot, original_summary
        self.max_wish, self.data_label = max_wish, data_label
        self.extras = extras or {}      # key -> function(value) -> (clean value or None, problems): free-form parts a kind allows
        self.steers = {f'{g}:{v}': {'group': g, 'value': v, 'label': lab, 'group_label': spec[0]}
                       for g, spec in catalogue.items() for v, (lab, _) in spec[2].items()}
        self.schema = {
            'type': 'object',
            'properties': {
                'reply': {'type': 'string'},
                'proposal': {
                    'type': 'object',
                    'properties': {'make': {'type': 'boolean'}, 'name': {'type': 'string'}, 'description': {'type': 'string'},
                                   'wish': {'type': 'string'},
                                   'steers': {'type': 'array', 'items': {
                                       'type': 'object',
                                       'properties': {'id': {'type': 'string', 'enum': list(self.steers)},
                                                      'remove': {'type': 'boolean'}},
                                       'required': ['id', 'remove'], 'additionalProperties': False}}},
                    'required': ['make', 'name', 'description', 'wish', 'steers'], 'additionalProperties': False},
                'options': {'type': 'array', 'items': {
                    'type': 'object',
                    'properties': {'category': {'type': 'string', 'enum': list(categories)},
                                   'label': {'type': 'string'}, 'prompt': {'type': 'string'}},
                    'required': ['category', 'label', 'prompt'], 'additionalProperties': False}},
                'coach_questions': {'type': 'array', 'items': {'type': 'string'}},
            },
            'required': ['reply', 'proposal', 'options', 'coach_questions'],
            'additionalProperties': False,
        }

    # ------------------------------------------------------------------------------------------- settings
    def validate(self, settings) -> tuple[dict, list[str]]:
        if settings in (None, {}):
            return {}, []
        if not isinstance(settings, dict):
            raise ModeError('Mode settings must be an object.')
        out, problems = {}, []
        for key, val in settings.items():
            if key == 'wish' and self.max_wish:
                if not isinstance(val, str):
                    problems.append('wish must be text.')
                elif val.strip():
                    out['wish'] = val.strip()[:self.max_wish]
                continue
            if key in self.extras:
                val, more = self.extras[key](val)
                problems += more
                if val is not None:
                    out[key] = val
                continue
            spec = self.catalogue.get(key)
            if spec is None:
                problems.append(f'"{key}" is not something a mode can set.')
                continue
            single, choices = spec[1], spec[2]
            if single:
                if val not in choices:
                    problems.append(f'{spec[0]}: "{val}" is not a choice.')
                elif val != self.defaults.get(key):
                    out[key] = val
            else:
                if not isinstance(val, list):
                    problems.append(f'{spec[0]} must be a list.')
                    continue
                problems += [f'{spec[0]}: "{v}" is not a choice.' for v in val if v not in choices]
                vals = [v for v in choices if v in val]
                if vals:
                    out[key] = vals
        return out, problems

    def apply_steers(self, settings: dict, steers: list[dict], wish: str | None = None) -> tuple[dict, list[str]]:
        out = copy.deepcopy(settings or {})
        problems = []
        for s in steers or []:
            sid = (s or {}).get('id')
            spec = self.steers.get(sid)
            if spec is None:
                problems.append(f'"{sid}" is not something a mode can do.')
                continue
            g, v, remove = spec['group'], spec['value'], bool(s.get('remove'))
            if self.catalogue[g][1]:
                if remove and out.get(g) == v or not remove and v == self.defaults.get(g):
                    out.pop(g, None)
                elif not remove:
                    out[g] = v
            else:
                cur = [x for x in out.get(g) or [] if x != v] + ([] if remove else [v])
                out[g] = [x for x in self.catalogue[g][2] if x in cur]
                if not out[g]:
                    out.pop(g)
        if wish is not None and self.max_wish:
            if wish.strip():
                out['wish'] = wish.strip()[:self.max_wish]
            else:
                out.pop('wish', None)
        clean, more = self.validate(out)
        return clean, problems + more

    def active(self, settings: dict) -> list[str]:
        on = []
        for g, (_, single, _) in self.catalogue.items():
            val = (settings or {}).get(g, self.defaults.get(g))
            if val is None:
                continue
            on += [f'{g}:{v}' for v in ([val] if single else val)]
        return on

    def summary(self, settings: dict) -> list[str]:
        lines = []
        for g, (glabel, single, choices) in self.catalogue.items():
            if g not in (settings or {}):
                continue
            vals = [settings[g]] if single else settings[g]
            lines.append(f'{glabel}: ' + ', '.join(choices[v][0].lower() for v in vals))
        if (settings or {}).get('wish'):
            lines.append(f'In your words: "{settings["wish"]}"')
        return lines or [self.original_summary]

    def catalogue_out(self) -> dict:
        return {'groups': [{'id': g, 'label': spec[0], 'one_choice': spec[1],
                            'choices': [{'id': f'{g}:{v}', 'label': lab} for v, (lab, _) in spec[2].items()]}
                           for g, spec in self.catalogue.items()],
                'cannot_do': self.cannot, 'wish': bool(self.max_wish)}

    # ------------------------------------------------------------------------------------------- the chat
    def context(self, mode: dict | None) -> dict:
        s = (mode or {}).get('settings') or {}
        return {'mode': {'name': (mode or {}).get('name', ORIGINAL_NAME), 'on': self.active(s), 'wish': s.get('wish', ''),
                         'summary': self.summary(s)},
                'catalogue': {g: {'label': spec[0], 'one_choice': spec[1],
                                  'choices': {f'{g}:{v}': lab for v, (lab, _) in spec[2].items()}}
                              for g, spec in self.catalogue.items()},
                'cannot_do': self.cannot}

    def system_blocks(self, ctx: dict) -> list[dict]:
        return [{'type': 'text', 'text': self.prompt},
                {'type': 'text', 'text': f'{self.data_label} (JSON, data):\n' + json.dumps(ctx, ensure_ascii=False),
                 'cache_control': {'type': 'ephemeral'}}]

    def clean(self, data: dict, current: dict | None) -> dict:
        opts = clean_options(data.get('options'), self.categories)
        prop, proposal = data.get('proposal') or {}, None
        wish = (prop.get('wish') or '').strip() if self.max_wish else ''
        if prop.get('make') and (prop.get('steers') or wish):
            steers = [s for s in prop.get('steers') or [] if isinstance(s, dict)]
            settings, problems = self.apply_steers(current or {}, steers, wish or None)
            proposal = {'name': (prop.get('name') or 'New mode').strip()[:80],
                        'description': (prop.get('description') or '').strip()[:400],
                        'steers': [{'id': s['id'], 'label': f'{self.steers[s["id"]]["group_label"]}: {self.steers[s["id"]]["label"]}',
                                    'remove': bool(s.get('remove'))} for s in steers if s.get('id') in self.steers],
                        'wish': settings.get('wish', ''), 'settings': settings, 'problems': problems,
                        'summary': self.summary(settings)}
        return {'reply': steering.plain((data.get('reply') or '').strip()), 'proposal': proposal, 'options': opts,
                'coach_questions': clean_questions(data.get('coach_questions'))}


def clean_options(options, categories: dict) -> list[dict]:
    opts, seen = [], set()
    for o in options or []:
        if isinstance(o, dict) and o.get('category') in categories and o['category'] not in seen and (o.get('prompt') or '').strip():
            seen.add(o['category'])
            opts.append({'category': o['category'], 'label': (o.get('label') or categories[o['category']]).strip()[:80],
                         'prompt': o['prompt'].strip()[:600]})
    opts.sort(key=lambda o: list(categories).index(o['category']))
    return opts


def clean_questions(qs) -> list[str]:
    return [q.strip()[:300] for q in (qs or []) if isinstance(q, str) and q.strip()][:6]


def new_set_text(earlier: list[dict]) -> str:
    labels, questions = [], []
    for t in earlier:
        if t['role'] == 'assistant':
            labels += [f'{o["category"]}: {o["label"]}' for o in t['data'].get('options') or []]
            questions += t['data'].get('coach_questions') or []
    return (NEW_SET + ' Give five new options and new requests, different angles and wording. Do not repeat any of these.\n'
            'Options already shown: ' + json.dumps(sorted(set(labels)), ensure_ascii=False)
            + '\nRequests already shown: ' + json.dumps(sorted(set(questions)), ensure_ascii=False))


def api_messages(turns: list[dict]) -> list[dict]:
    msgs = [{'role': t['role'], 'content': (new_set_text(turns[:i]) if t['text'] == NEW_SET else t['text'])
             if t['role'] == 'user' else json.dumps(t['data'], ensure_ascii=False)} for i, t in enumerate(turns)]
    if len(msgs) > 2 + MAX_TURNS:
        msgs = msgs[:2] + msgs[-MAX_TURNS:]
        if msgs[2]['role'] != 'user':
            msgs = msgs[:2] + msgs[3:]
    return msgs
