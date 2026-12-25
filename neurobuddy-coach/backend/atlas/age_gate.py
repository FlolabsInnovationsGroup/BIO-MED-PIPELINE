"""Age question and a parent's written agreement (owner 2026-12-24: "Athletes are over 18, under 18 needs parent
agreement"; 2026-12-25: "its not in the app, its a written agreement", "the company will be provided it").

- The athlete's page asks the month and year of birth before anything else, in neutral words (it does not say which
  answer opens the page). 18 or over: the page opens. Under 18: the page stays closed until it is recorded that
  the company has the signed agreement of a parent or legal guardian. Under the minimum age (ATLAS_MIN_AGE, 13): the page stays
  closed and the birth month is not kept.
- Until then the athlete is held: no files, forms, check-ins, connected apps, face scan or AI, and the coach cannot add
  new sessions for them. Whoever records it copies the parent's choices about AI and the face scan from the paper, and
  also records it when a parent takes the agreement back.
- The company keeps the paper itself, outside the app. The app keeps who signed, the date on the paper, the choices and when they
  were recorded.

Limits, said plainly: the birth date is what the athlete types, and the app cannot check the signature. The app has no
logins, so it cannot tell company staff from coaches: anyone who can open the coach side can record an agreement. An athlete who has never opened a page has not been asked; the coach sees that.
ATLAS_AGE_CHECK=0 switches the check off.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from html import escape

from . import privacy

ADULT = 18
CONSENT_VERSION = 'atlas-parent-paper/1'
RELATIONS = {'parent': 'Parent', 'guardian': 'Legal guardian'}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS athlete_age (
  athlete_id TEXT PRIMARY KEY REFERENCES athletes(id), birth_month TEXT, too_young INTEGER NOT NULL DEFAULT 0,
  answered_at TEXT NOT NULL, agreed INTEGER, parent_name TEXT, relation TEXT, signed_on TEXT,
  face_ok INTEGER NOT NULL DEFAULT 0, decided_at TEXT, consent TEXT);
'''
HELD = {'waiting': 'This athlete is under 18 and the signed agreement of a parent or legal guardian has not been recorded yet.',
        'declined': 'A parent or legal guardian did not agree, or took the agreement back.',
        'too_young': 'This athlete is under the minimum age for the app.'}


def enabled() -> bool:
    return os.environ.get('ATLAS_AGE_CHECK', '1').strip() != '0'


def min_age() -> int:
    try:
        return min(ADULT, max(13, int(os.environ.get('ATLAS_MIN_AGE', '') or 13)))     # never under 13: US COPPA rules start there
    except ValueError:
        return 13


def today() -> dt.date:
    return dt.date.today()


def age_from(birth_month: str, on: dt.date | None = None) -> int:
    """Whole years, counted as if born on the last day of the month: never older than the athlete really is."""
    on = on or today()
    y, m = (int(x) for x in birth_month.split('-'))
    return on.year - y - (0 if on.month > m else 1)


def row_of(db, aid):
    r = db.execute('SELECT * FROM athlete_age WHERE athlete_id=?', (aid,)).fetchone()
    return dict(r) if r else None


def status_of(r) -> str:
    """unknown | adult | too_young | waiting | agreed | declined"""
    if r is None:
        return 'unknown'
    if r['too_young']:
        return 'too_young'
    if age_from(r['birth_month']) >= ADULT:
        return 'adult'
    if r['agreed'] is not None:
        return 'agreed' if r['agreed'] else 'declined'
    return 'waiting'


def status(db, aid) -> str:
    return status_of(row_of(db, aid))


def is_open(db, aid) -> bool:
    """May the athlete's own pages open?"""
    return not enabled() or status(db, aid) in ('adult', 'agreed')


def held(db, aid) -> str | None:
    """Why nothing new may be collected about this athlete, or None. Athletes who were never asked are not held."""
    return HELD.get(status(db, aid)) if enabled() else None


def held_ids(db) -> set[str]:
    if not enabled():
        return set()
    return {r['athlete_id'] for r in db.execute('SELECT * FROM athlete_age').fetchall() if status_of(dict(r)) in HELD}


def is_minor(db, aid) -> bool:
    return enabled() and status(db, aid) in ('waiting', 'declined', 'agreed')


def face_allowed(db, aid) -> bool:
    """A face scan of someone under 18 needs the parent's own yes."""
    if not enabled():
        return True
    r = row_of(db, aid)
    return status_of(r) == 'adult' or (status_of(r) == 'agreed' and bool(r['face_ok']))


def face_refused(db, aid) -> bool:
    """The parent agreed to the app but not to the face scan: the page opens with the link alone. Only in this one case."""
    r = row_of(db, aid)
    return enabled() and status_of(r) == 'agreed' and not r['face_ok']


# ---------------------------------------------------------------- answers
def clean_birth(month: str, year: str) -> str:
    m, y = str(month or '').strip(), str(year or '').strip()
    if not (re.fullmatch(r'\d{1,2}', m) and 1 <= int(m) <= 12 and re.fullmatch(r'\d{4}', y)):
        raise ValueError('Pick the month and type the year of birth, for example 1998.')
    b = f'{int(y):04d}-{int(m):02d}'
    if int(y) < today().year - 110 or b > today().isoformat()[:7]:
        raise ValueError('That year of birth does not look right.')
    return b


def save_birth(db, aid, birth: str, now: str) -> str:
    """Answered once; only the coach can clear a wrong answer."""
    if row_of(db, aid) is None:
        young = age_from(birth) < min_age()
        db.execute('INSERT INTO athlete_age(athlete_id, birth_month, too_young, answered_at) VALUES(?,?,?,?)',
                   (aid, None if young else birth, int(young), now))
    return status(db, aid)


def clean_agreement(name: str, relation: str, signed_on: str) -> tuple[str, str, str]:
    """What is copied from the paper: who signed, as what, and the date written next to the signature."""
    name = ' '.join(str(name or '').split())[:120]
    if len(name) < 3:
        raise ValueError('Type the full name of the parent or legal guardian who signed.')
    if relation not in RELATIONS:
        raise ValueError('Say if a parent or a legal guardian signed.')
    try:
        day = dt.date.fromisoformat(str(signed_on or '').strip())
    except ValueError:
        raise ValueError('Type the date on the agreement as year-month-day, for example 2026-12-25.') from None
    if day > today():
        raise ValueError('The date on the agreement is in the future.')
    if day < today() - dt.timedelta(days=ADULT * 366):
        raise ValueError('The date on the agreement does not look right.')
    return name, relation, day.isoformat()


def record(db, aid, name: str, relation: str, signed_on: str, ai: bool, face: bool, now: str) -> None:
    """The company has the signed paper. Recording a newer paper replaces the earlier entry."""
    consent = json.dumps({'version': CONSENT_VERSION, 'agreed': True, 'company_has_paper': True, 'signed_on': signed_on, 'ai': ai, 'face': face, 'recorded_at': now})
    db.execute('UPDATE athlete_age SET agreed=1, parent_name=?, relation=?, signed_on=?, face_ok=?, decided_at=?, consent=? WHERE athlete_id=?',
               (name, relation, signed_on, int(face), now, consent, aid))
    privacy.set_ai(db, aid, not ai, 'parent', now)


def withdraw(db, aid, now: str) -> None:
    """The parent said no, or took the agreement back."""
    db.execute('UPDATE athlete_age SET agreed=0, face_ok=0, decided_at=?, consent=? WHERE athlete_id=?',
               (now, json.dumps({'version': CONSENT_VERSION, 'agreed': False, 'recorded_at': now}), aid))
    privacy.set_ai(db, aid, True, 'parent', now)


# ---------------------------------------------------------------- what the athlete reads
def _style() -> str:
    return ('<style>.age label{display:block;margin:12px 0;font-weight:600}.age input[type=text],.age input[type=email],.age select{display:block;'
            'width:100%;max-width:340px;font:inherit;padding:9px 11px;border:1px solid #b9c3cf;border-radius:9px;margin-top:4px;background:#fff}'
            '.age button{font:inherit;font-weight:600;border:0;border-radius:10px;background:#1f6feb;color:#fff;padding:10px 16px;margin:6px 8px 0 0;cursor:pointer}'
            '.age .bad{color:#8a1c12;font-weight:600}</style>')


def _doc(title: str, body: str) -> str:
    from .connectors.pages import _shell
    return _shell(title, _style() + f'<div class="age">{body}</div>')


def _err(error: str) -> str:
    return f'<p class="bad" role="alert">{escape(error)}</p>' if error else ''


def athlete_page(state: str, first: str, base: str, error: str = '') -> str:
    """What an athlete's page shows instead of the page itself. base: the page's own address, such as /drop/<token>."""
    hi = f'Hi {escape(first)}. ' if first else ''
    if state == 'unknown':
        months = ''.join(f'<option value="{i}">{dt.date(2000, i, 1):%B}</option>' for i in range(1, 13))
        return _doc('Before you start', f"""<h1>Before you start</h1><p>{hi}When were you born?</p>
<div class="card">{_err(error)}<form method="post" action="{escape(base)}/age">
<label>Month<select name="month" required><option value="">Pick a month</option>{months}</select></label>
<label>Year<input type="text" name="year" inputmode="numeric" maxlength="4" autocomplete="bday-year" required></label>
<button type="submit">Continue</button></form>
<p class="small">We use this only to know which rules apply to you. You answer it once.</p></div>{privacy.policy_html()}""")
    if state == 'waiting':
        return _doc('A parent needs to sign first', f"""<h1>A parent needs to sign first</h1><div class="card">
<p>{hi}You are under 18, so a parent or legal guardian has to sign a written agreement before you can use your page.</p>
<p>Ask your coach for the agreement. The signed copy goes to {escape(privacy.COMPANY)}. Your page opens once it is recorded that they have it.</p>
<p class="small">If you picked the wrong date of birth, ask your coach to reset it.</p></div>{privacy.policy_html()}""")
    if state == 'declined':
        return _doc('Your page is closed', f"""<h1>Your page is closed</h1><div class="card"><p>{hi}Your parent or legal guardian did not agree,
or took the agreement back. If you think this is a mistake, talk to them or your coach.</p></div>{privacy.policy_html()}""")
    return _doc('You cannot use this page', f"""<h1>You cannot use this page yet</h1><div class="card"><p>{hi}This app is for athletes aged {min_age()} and over.
If you picked the wrong date, ask your coach to reset it.</p></div>{privacy.policy_html()}""")
