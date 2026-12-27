"""Age question, and under 18 a decision by the company with a parent's written agreement. The owner's words: "Athletes are
over 18, under 18 needs parent agreement" (2026-12-24); "its not in the app, its a written agreement", "the company will be
provided it", "make the mimium age case by case, with direct conversation with the parents reuired" (2026-12-25).

- The athlete's page asks the month and year of birth before anything else, in neutral words (it does not say which
  answer opens the page). 18 or over: the page opens. Under 18 there is no fixed minimum age: the company decides case by
  case. The page stays closed until it is recorded that the company talked directly with a parent or legal guardian,
  decided yes, and has their signed agreement.
- Until then the athlete is held: no files, forms, check-ins, connected apps, face scan or AI, and the coach cannot add
  new sessions for them. Whoever records it copies the parent's choices about AI and the face scan from the paper. A no,
  from the parent or the company, and an agreement taken back are recorded in the same place.
- A child who answers under 13 (US children's privacy rules): only that fact is kept, not the birth month. The birth month
  then comes from the signed paper.
- An athlete who lives or trains in Washington or Illinois also needs that state's own page signed by the parent.
- The company keeps the paper itself, outside the app.

Limits, said plainly: the birth date is what the athlete types, and the app cannot check the signature or the conversation.
The app has no logins, so it cannot tell company staff from coaches: anyone who can open the coach side can record an
agreement. An athlete who has never opened a page has not been asked; the coach sees that.
ATLAS_AGE_CHECK=0 switches the check off. privacy.athlete_form() False (a test server): nobody is asked, and who answered under 18 before
stays held.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from html import escape

from . import privacy

ADULT = 18
CHILD = 13                           # under this age US children's privacy rules (COPPA) apply: keep nothing the child typed
CONSENT_VERSION = 'atlas-parent-paper/3'           # /3 (2026-12-25): the page for Washington or Illinois
RELATIONS = {'parent': 'Parent', 'guardian': 'Legal guardian'}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS athlete_age (
  athlete_id TEXT PRIMARY KEY REFERENCES athletes(id), birth_month TEXT, under_13 INTEGER NOT NULL DEFAULT 0,
  answered_at TEXT NOT NULL, agreed INTEGER, parent_name TEXT, relation TEXT, signed_on TEXT,
  talked_with TEXT, talked_by TEXT, talked_on TEXT, refused_by TEXT,
  face_ok INTEGER NOT NULL DEFAULT 0, decided_at TEXT, consent TEXT);
'''
HELD = {'waiting': 'This athlete is under 18. The company has to talk with a parent or legal guardian, decide, and have their signed '
                   'agreement first. That has not been recorded yet.',
        'declined': 'This athlete is under 18 and a parent or legal guardian, or the company, said no or took the agreement back.'}


def enabled() -> bool:
    return os.environ.get('ATLAS_AGE_CHECK', '1').strip() != '0'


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
    """unknown | adult | waiting | agreed | declined"""
    if r is None:
        return 'unknown'
    if r['birth_month'] and age_from(r['birth_month']) >= ADULT:
        return 'adult'
    if r['agreed'] is not None:
        return 'agreed' if r['agreed'] else 'declined'
    return 'waiting'


def status(db, aid) -> str:
    return status_of(row_of(db, aid))


def is_open(db, aid) -> bool:
    """May the athlete's own pages open?"""
    return not enabled() or status(db, aid) in (('adult', 'agreed') if privacy.athlete_form() else ('adult', 'agreed', 'unknown'))


def held(db, aid) -> str | None:
    """Why nothing new may be collected about this athlete, or None: the age rules, then the agreement at sign-up (signup.py).
    Athletes who were never asked are not held."""
    from . import signup
    return (HELD.get(status(db, aid)) if enabled() else None) or signup.held(db, aid)


def held_ids(db) -> set[str]:
    from . import signup
    young = {r['athlete_id'] for r in db.execute('SELECT * FROM athlete_age').fetchall() if status_of(dict(r)) in HELD} if enabled() else set()
    return young | signup.held_ids(db)


def is_minor(db, aid) -> bool:
    return enabled() and status(db, aid) in ('waiting', 'declined', 'agreed')


def face_allowed(db, aid) -> bool:
    """A face scan of someone under 18 needs the parent's own yes."""
    if not enabled():
        return True
    r = row_of(db, aid)
    return status_of(r) == 'adult' or (status_of(r) == 'agreed' and bool(r['face_ok']))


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
        young = age_from(birth) < CHILD
        db.execute('INSERT INTO athlete_age(athlete_id, birth_month, under_13, answered_at) VALUES(?,?,?,?)',
                   (aid, None if young else birth, int(young), now))
    return status(db, aid)


def _name(raw, what: str) -> str:
    name = ' '.join(str(raw or '').split())[:120]
    if len(name) < 3:
        raise ValueError(f'Type the full name of {what}.')
    return name


def _day(raw, what: str) -> str:
    try:
        day = dt.date.fromisoformat(str(raw or '').strip())
    except ValueError:
        raise ValueError(f'Type the date {what} as year-month-day, for example 2026-12-25.') from None
    if day > today():
        raise ValueError(f'The date {what} is in the future.')
    if day < today() - dt.timedelta(days=ADULT * 366):
        raise ValueError(f'The date {what} does not look right.')
    return day.isoformat()


def clean_agreement(r: dict, given: dict) -> dict:
    """The conversation with the parent and what is copied from the paper, checked. r: the athlete's row."""
    from . import signup
    if given['relation'] not in RELATIONS:
        raise ValueError('Say if a parent or a legal guardian signed.')
    out = {'talked_with': _name(given['talked_with'], 'the parent or legal guardian the company talked with'),
           'talked_by': _name(given['talked_by'], 'the person from the company who talked with them'),
           'talked_on': _day(given['talked_on'], 'of the conversation'),
           'parent_name': _name(given['parent_name'], 'the parent or legal guardian who signed'),
           'relation': given['relation'], 'signed_on': _day(given['signed_on'], 'on the agreement'), 'birth_month': r['birth_month']}
    states = given['states']
    if states is None or not set(states) <= set(signup.SIGNED):
        raise ValueError('Say if the athlete lives or trains in Washington or Illinois.')
    out['states'] = [c for c in signup.SIGNED if c in states]
    if out['states'] and not given['state_pages_signed']:
        raise ValueError('The parent or legal guardian also has to sign the page for ' + ' and '.join(signup.SIGNED[c][0] for c in out['states']) + '.')
    if not out['birth_month']:                       # under 13: not kept when the child typed it
        y, _, m = str(given['birth_month'] or '').strip().partition('-')
        out['birth_month'] = clean_birth(m, y)
        if age_from(out['birth_month']) >= ADULT:
            raise ValueError('With that birth month the athlete is 18 or over. If it is right, clear the answer and let the athlete answer again.')
    return out


def record(db, aid, agreement: dict, ai: bool, face: bool, now: str) -> None:
    """The company talked with a parent, decided yes and has the signed paper. A newer record replaces the earlier one."""
    a = agreement
    consent = json.dumps({'version': CONSENT_VERSION, 'agreed': True, 'company_agreed': True, 'company_has_paper': True, 'ai': ai, 'face': face,
                          'recorded_at': now} | {k: a[k] for k in ('talked_with', 'talked_by', 'talked_on', 'signed_on', 'states')})
    db.execute('UPDATE athlete_age SET agreed=1, refused_by=NULL, birth_month=?, talked_with=?, talked_by=?, talked_on=?, parent_name=?, '
               'relation=?, signed_on=?, face_ok=?, decided_at=?, consent=? WHERE athlete_id=?',
               (a['birth_month'], a['talked_with'], a['talked_by'], a['talked_on'], a['parent_name'], a['relation'], a['signed_on'],
                int(face), now, consent, aid))
    privacy.set_ai(db, aid, not ai, 'parent', now)


def refuse(db, aid, by: str, now: str) -> None:
    """by 'parent': said no, or took the agreement back. by 'company': decided no for this athlete."""
    db.execute('UPDATE athlete_age SET agreed=0, refused_by=?, face_ok=0, decided_at=?, consent=? WHERE athlete_id=?',
               (by, now, json.dumps({'version': CONSENT_VERSION, 'agreed': False, 'refused_by': by, 'recorded_at': now}), aid))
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
        return _doc('We need to talk with a parent first', f"""<h1>We need to talk with a parent first</h1><div class="card">
<p>{hi}You are under 18, so {escape(privacy.COMPANY)} talks with your parent or legal guardian and decides with them if you can use the app.
If the answer is yes, your parent or legal guardian signs a written agreement.</p>
<p>Ask your parent or legal guardian to contact us at {escape(privacy.CONTACT)}, or ask your coach. Your page opens once the agreement is recorded.</p>
<p class="small">If you picked the wrong date of birth, ask your coach to reset it.</p></div>{privacy.policy_html()}""")
    return _doc('Your page is closed', f"""<h1>Your page is closed</h1><div class="card"><p>{hi}You are under 18, and your page needs a yes from your
parent or legal guardian and from {escape(privacy.COMPANY)}. Right now it does not have both. If you think this is a mistake, talk to your parent
or legal guardian or your coach.</p></div>{privacy.policy_html()}""")
