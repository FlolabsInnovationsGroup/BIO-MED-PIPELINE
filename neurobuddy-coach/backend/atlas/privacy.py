"""Privacy choices and the facts every consent screen must state (policy review 2026-12-24).

- One place for who runs the app, the public policy and the contact address, so the screens and the policy agree.
- "Leave me out of AI": one switch per athlete. The athlete sets it on their own page, or the coach sets it for them.
  When the athlete switched AI off, only the athlete can switch it on again. While it is off nothing about the athlete
  goes to the AI: the routes refuse or skip the athlete, and names_left_out() is a second net in front of every AI
  request (it refuses a request that holds the athlete's full name).

Limits, said plainly: the second net only knows names. A figure typed into a chat without a name is not recognised.
AI reports written earlier stay until the coach deletes them.
"""
from __future__ import annotations

import os
import re
from typing import Callable

APP_NAME = 'Athletic Performance Intelligence'
COMPANY = 'FloLabs Innovations Group'
POLICY_URL = 'https://www.athleticperformanceintelligence.com/privacy'
CONTACT = 'john@flolabsinnovations.com'

SCHEMA = '''
CREATE TABLE IF NOT EXISTS athlete_privacy (
  athlete_id TEXT PRIMARY KEY REFERENCES athletes(id), ai_off INTEGER NOT NULL DEFAULT 0, set_by TEXT NOT NULL,
  updated_at TEXT NOT NULL);
'''
AI_OFF = 'This athlete is left out of AI, so nothing about them is sent to it.'

_names: Callable[[], tuple[list[str], list[str]]] | None = None   # -> (names left out of AI, every other known name)


def configure(names) -> None:
    global _names
    _names = names


def athlete_form() -> bool:
    """Does the athlete's page ask before it opens (age, agreement) and before it uses what an app sends (storing, sharing with the
    coach)? Owner 2026-12-27: "get rid of the form on the athlete side for now". ATLAS_ATHLETE_FORM=0 is only for a test server on
    which people use their own data. A no still counts, nothing is recorded as a yes, and the AI needs its own yes as before."""
    return os.environ.get('ATLAS_ATHLETE_FORM', '1').strip() != '0'


def names_are_coded() -> bool:
    """True when athlete and team names are replaced by codes before anything goes to the AI (pseudonyms.py)."""
    return os.environ.get('ATLAS_AI_PSEUDONYMS', '1').strip() != '0'


# ---------------------------------------------------------------- the switch
def state(db, athlete_id: str) -> dict:
    row = db.execute('SELECT ai_off, set_by, updated_at FROM athlete_privacy WHERE athlete_id=?', (athlete_id,)).fetchone()
    if row is None:
        return {'ai_off': False, 'set_by': None, 'updated_at': None}
    return {'ai_off': bool(row['ai_off']), 'set_by': row['set_by'], 'updated_at': row['updated_at']}


def ai_off(db, athlete_id: str | None) -> bool:
    from . import age_gate, signup                   # no agreement yet, the athlete's or a parent's: also nothing to the AI
    return bool(athlete_id) and (state(db, athlete_id)['ai_off'] or age_gate.held(db, athlete_id) is not None or signup.ai_waits(db, athlete_id))


def left_out(db) -> set[str]:
    from . import age_gate, signup
    waits = {r['id'] for r in db.execute('SELECT id FROM athletes').fetchall() if signup.ai_waits(db, r['id'])} if signup.enabled() else set()
    return {r['athlete_id'] for r in db.execute('SELECT athlete_id FROM athlete_privacy WHERE ai_off=1')} | age_gate.held_ids(db) | waits


class AthleteDecides(Exception):
    """The coach may not switch AI on again for an athlete who switched it off themselves."""


def set_ai(db, athlete_id: str, off: bool, by: str, now: str) -> dict:
    """by: 'athlete' | 'coach' | 'parent' (of an athlete under 18)."""
    from . import age_gate
    cur = state(db, athlete_id)
    if cur['ai_off'] and cur['set_by'] == 'parent' and by != 'parent' and age_gate.is_minor(db, athlete_id):
        if not off:
            raise AthleteDecides('A parent or legal guardian left this athlete out of AI. It can only change when they sign for it: Input, the athlete, Age and parent.')
        return cur
    if by == 'parent' and not off and cur['ai_off'] and cur['set_by'] == 'athlete':
        return cur                                   # the parent allows AI, the athlete still does not want it
    if by == 'coach' and cur['ai_off'] and cur['set_by'] == 'athlete':
        if not off:
            raise AthleteDecides('The athlete switched AI off themselves, so only they can switch it on again, on their own page.')
        return cur                                   # already off, and it stays the athlete's own choice
    db.execute('INSERT INTO athlete_privacy(athlete_id, ai_off, set_by, updated_at) VALUES(?,?,?,?) ON CONFLICT(athlete_id) '
               'DO UPDATE SET ai_off=excluded.ai_off, set_by=excluded.set_by, updated_at=excluded.updated_at',
               (athlete_id, int(off), by, now))
    return state(db, athlete_id)


# ---------------------------------------------------------------- the second net, in front of every AI request
def _find(name: str) -> re.Pattern:
    return re.compile(r'(?<![\w-])' + r'\s+'.join(re.escape(p) for p in name.split()) + r'(?![\w-])', re.I)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, (list, tuple)):
        for x in obj:
            yield from _strings(x)
    elif isinstance(obj, dict):
        if obj.get('type') in ('image', 'document') and 'source' in obj:
            return
        for v in obj.values():
            yield from _strings(v)


def names_left_out(obj) -> bool:
    """True when the outgoing request holds the full name of an athlete who is left out of AI. A name shared with an
    athlete who is not left out, or a one-word name that is also a word of the Atlas's own prompts, cannot decide."""
    if _names is None:
        return False
    out, others = _names()
    if not out:
        return False
    from .pseudonyms import _vocabulary
    known = {' '.join(n.split()).lower() for n in others}
    names = {' '.join(n.split()) for n in out if len(n.strip()) >= 2}
    names = [n for n in names if n.lower() not in known and not (' ' not in n and n.lower() in _vocabulary())]
    if not names:
        return False
    text = '\n'.join(_strings(obj))
    for n in names:
        if not _find(n).search(text):
            continue
        rest = text                                   # "Sam" is left out, "Sam Lee" is not: do not mistake one for the other
        for longer in sorted((k for k in known if n.lower() in k), key=len, reverse=True):
            rest = _find(longer).sub(' ', rest)
        if _find(n).search(rest):
            return True
    return False


# ---------------------------------------------------------------- what the screens say
def ai_text(off: bool = False) -> str:
    if off:
        return 'You are left out of AI: nothing about you is sent to it. You can change this on your athlete page.'
    who = 'with a code in place of your name' if names_are_coded() else 'together with your name'
    return (f'Your results can be included in AI reports and answers made with Claude, from the US company Anthropic, {who}. '
            'You can leave yourself out of AI on your athlete page, under Your privacy choices.')


def who_text() -> str:
    return f'{APP_NAME} (the Atlas) is run by {COMPANY}.'


def keep_text() -> str:
    return ('What your coach imports is kept until your coach deletes it or you ask us to delete it. What is not imported is '
            f'deleted after about a year. This is health data: ask your coach or {CONTACT} for a copy or to delete it.')


def policy_html() -> str:
    return (f'<p class="small">Read our <a href="{POLICY_URL}" target="_blank" rel="noopener noreferrer">privacy policy</a>. '
            f'Questions: <a href="mailto:{CONTACT}">{CONTACT}</a></p>')
