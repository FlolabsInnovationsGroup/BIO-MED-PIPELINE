"""Age question and a parent's agreement (owner 2026-12-24: "Athletes are over 18, under 18 needs parent agreement").

- The athlete's page asks the month and year of birth before anything else, in neutral words (it does not say which
  answer opens the page). 18 or over: the page opens. Under 18: a parent or legal guardian gets their own link by email
  and must agree first. Under the minimum age (ATLAS_MIN_AGE, 13): the page stays closed and the birth month is not kept.
- Until the parent agrees the athlete is held: no files, forms, check-ins, connected apps, face scan or AI, and the coach
  cannot add new sessions for them. The parent chooses about AI and the face scan separately, and can take the agreement
  back on the same link.
- The parent's link is never shown to the athlete. Without email set up, the coach passes it on by hand.

Limits, said plainly: the birth date is what the athlete types, and an email address does not prove who the parent is.
An athlete who has never opened a page has not been asked; the coach sees that. ATLAS_AGE_CHECK=0 switches the check off.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
from html import escape

from . import privacy

ADULT = 18
LINK_DAYS = 30                       # how long a parent has to answer; after agreeing, the link stays the parent's page
CONSENT_VERSION = 'atlas-parent-consent/1'
RELATIONS = {'parent': 'Parent', 'guardian': 'Legal guardian'}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS athlete_age (
  athlete_id TEXT PRIMARY KEY REFERENCES athletes(id), birth_month TEXT, too_young INTEGER NOT NULL DEFAULT 0,
  answered_at TEXT NOT NULL, parent_email TEXT, link_hash TEXT UNIQUE, asked_at TEXT, link_expires TEXT, delivery TEXT,
  agreed INTEGER, parent_name TEXT, relation TEXT, face_ok INTEGER NOT NULL DEFAULT 0, decided_at TEXT, consent TEXT);
'''
HELD = {'need_parent': 'This athlete is under 18 and has not given a parent\'s email yet.',
        'waiting': 'This athlete is under 18 and a parent or legal guardian has not agreed yet.',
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
    """unknown | adult | too_young | need_parent | waiting | agreed | declined"""
    if r is None:
        return 'unknown'
    if r['too_young']:
        return 'too_young'
    if age_from(r['birth_month']) >= ADULT:
        return 'adult'
    if r['agreed'] is not None:
        return 'agreed' if r['agreed'] else 'declined'
    return 'waiting' if r['parent_email'] else 'need_parent'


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
    return enabled() and status(db, aid) in ('need_parent', 'waiting', 'declined', 'agreed')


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


def link_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def decide(db, aid, agree: bool, name: str, relation: str, ai: bool, face: bool, text: list[str], now: str) -> None:
    import json
    consent = json.dumps({'version': CONSENT_VERSION, 'agreed': agree, 'ai': ai, 'face': face, 'at': now, 'text': text})
    db.execute('UPDATE athlete_age SET agreed=?, parent_name=?, relation=?, face_ok=?, decided_at=?, consent=? WHERE athlete_id=?',
               (int(agree), name, relation, int(agree and face), now, consent, aid))
    privacy.set_ai(db, aid, not (agree and ai), 'parent', now)


# ---------------------------------------------------------------- what the parent reads
def parent_text(face_lock_on: bool = True) -> list[str]:
    out = [privacy.who_text(),
           'What is collected: what your child or their coach adds, such as training sessions, test results, sleep, weight, food, '
           'mood and stress check-ins, blood results, videos, and, if your child connects them, data from sports apps and watches.',
           'Why: so the coach can follow training and recovery and compare your child only with their own earlier results. '
           'It is not medical advice and not a diagnosis.',
           'Who sees it: the coaches who use the app for your child\'s team. It is not sold, and not shown to other athletes.',
           privacy.keep_text().replace('your coach', 'the coach'),
           'You can take your agreement back at any time on this same page. Then nothing new is collected, nothing is sent to the '
           'AI, and the face scan is deleted. What is already stored stays until you ask for it to be deleted.']
    return out


AI_CHOICE = ('AI: my child\'s results may be included in AI reports made with Claude, from the US company Anthropic')
FACE_CHOICE = ('Face scan: my child may open their page with a scan of their face. The app keeps 128 numbers that describe the face, '
               'encrypted, and no photo. They are deleted after 12 months without use')


def _style() -> str:
    return ('<style>.age label{display:block;margin:12px 0;font-weight:600}.age input[type=text],.age input[type=email],.age select{display:block;'
            'width:100%;max-width:340px;font:inherit;padding:9px 11px;border:1px solid #b9c3cf;border-radius:9px;margin-top:4px;background:#fff}'
            '.age label.tick{font-weight:400;display:flex;gap:10px;align-items:flex-start}.age label.tick input{margin-top:5px;flex:none}'
            '.age button{font:inherit;font-weight:600;border:0;border-radius:10px;background:#1f6feb;color:#fff;padding:10px 16px;margin:6px 8px 0 0;cursor:pointer}'
            '.age button.alt{background:#fff;color:#8a1c12;border:1px solid #d9a5a0}.age .bad{color:#8a1c12;font-weight:600}</style>')


def _doc(title: str, body: str) -> str:
    from .connectors.pages import _shell
    return _shell(title, _style() + f'<div class="age">{body}</div>')


def _err(error: str) -> str:
    return f'<p class="bad" role="alert">{escape(error)}</p>' if error else ''


def athlete_page(state: str, first: str, base: str, parent_email: str | None = None, error: str = '') -> str:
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
    if state in ('need_parent', 'waiting'):
        sent = (f'<p>We are waiting for the answer from <b>{escape(parent_email or "")}</b>. If the email did not arrive, ask your coach, '
                'or correct the address below.</p>' if state == 'waiting' else '')
        return _doc('A parent needs to agree', f"""<h1>A parent needs to agree first</h1>
<p>{hi}You are under 18, so a parent or legal guardian has to agree before you can use your page.</p>
<div class="card">{sent}{_err(error)}<form method="post" action="{escape(base)}/parent">
<label>Email of your parent or legal guardian<input type="email" name="email" maxlength="200" required></label>
<button type="submit">{'Send it again' if state == 'waiting' else 'Ask my parent'}</button></form>
<p class="small">We use this address only to ask for the agreement and to send notices about it.</p></div>{privacy.policy_html()}""")
    if state == 'declined':
        return _doc('Your page is closed', f"""<h1>Your page is closed</h1><div class="card"><p>{hi}Your parent or legal guardian did not agree,
or took the agreement back. They can change this on their own link. If you think this is a mistake, talk to them or your coach.</p></div>{privacy.policy_html()}""")
    return _doc('You cannot use this page', f"""<h1>You cannot use this page yet</h1><div class="card"><p>{hi}This app is for athletes aged {min_age()} and over.
If you picked the wrong date, ask your coach to reset it.</p></div>{privacy.policy_html()}""")


def parent_page(r: dict, child: str, team: str, token: str, ai_on: bool, face_lock_on: bool, error: str = '', saved: bool = False) -> str:
    state = status_of(r)
    if state == 'adult':
        return _doc('No agreement needed', f'<h1>No agreement needed any more</h1><div class="card"><p>{escape(child)} is 18 or over and decides now.</p></div>')
    agreed = state == 'agreed'
    note = ''
    if agreed:
        note = (f'<div class="card"><p><b>You agreed on {escape((r["decided_at"] or "")[:10])}.</b> '
                f'AI: {"yes" if ai_on else "no"}. {("Face scan: " + ("yes" if r["face_ok"] else "no") + ".") if face_lock_on else ""} '
                'You can change your choices or take your agreement back below.</p></div>')
    elif state == 'declined':
        note = '<div class="card"><p><b>You have not agreed.</b> The page of your child is closed and nothing new is collected.</p></div>'
    if saved:
        note = '<p role="status"><b>Saved.</b> Keep this link: it is where you can change your mind.</p>' + note
    lines = ''.join(f'<li>{escape(x)}</li>' for x in parent_text())
    code = ', with a code in place of the name' if privacy.names_are_coded() else ', together with the name'
    rel = ''.join(f'<option value="{k}"{" selected" if r["relation"] == k else ""}>{v}</option>' for k, v in RELATIONS.items())
    face = (f'<label class="tick"><input type="checkbox" name="face" value="1"{" checked" if r["face_ok"] else ""}><span>{escape(FACE_CHOICE)}. '
            'Optional. Without it, the page opens with the link alone.</span></label>') if face_lock_on else ''
    act = f'/parent/{escape(token)}'
    stop = (f'<form method="post" action="{act}"><input type="hidden" name="answer" value="no">'
            f'<button type="submit" class="alt">{"Take my agreement back" if agreed else "I do not agree"}</button></form>') if state != 'declined' else ''
    return _doc('Agreement of a parent or legal guardian', f"""<h1>May {escape(child)} use this app?</h1>
<p>{escape(child)}{f" ({escape(team)})" if team else ""} is under 18 and wants to use {escape(privacy.APP_NAME)}. That needs the agreement of a parent or legal guardian.</p>
{note}<div class="card"><ul>{lines}</ul>{privacy.policy_html()}</div>
<div class="card">{_err(error)}<form method="post" action="{act}"><input type="hidden" name="answer" value="yes">
<label>Your full name<input type="text" name="name" maxlength="120" autocomplete="name" value="{escape(r['parent_name'] or '')}" required></label>
<label>You are the<select name="relation">{rel}</select></label>
<label class="tick"><input type="checkbox" name="sure" value="1" required><span>I am a parent or legal guardian of {escape(child)}, I am 18 or over, and I agree that the app collects and uses the data above.</span></label>
<label class="tick"><input type="checkbox" name="ai" value="1"{" checked" if agreed and ai_on else ""}><span>{escape(AI_CHOICE + code)}. Optional.</span></label>
{face}<button type="submit">{"Save my choices" if agreed else "I agree"}</button></form>{stop}</div>""")


def parent_gone() -> str:
    return _doc('Link not active', '<h1>This link is not active</h1><div class="card err"><p>It has expired or was replaced by a newer one. '
                                   'Ask the coach for a new link.</p></div>')


def mail(to: str, child: str, team: str, link: str):
    from email.message import EmailMessage
    msg = EmailMessage()
    msg['Subject'] = f'Your agreement is needed: {privacy.APP_NAME}'
    msg['To'] = to
    msg.set_content(f'Hello,\n\n{child}{f" ({team})" if team else ""} wants to use {privacy.APP_NAME}, a training app run by {privacy.COMPANY}, '
                    f'and gave this address for a parent or legal guardian. Athletes under 18 need your agreement first.\n\n'
                    f'Read what is collected and answer here:\n{link}\n\nThe link works for {LINK_DAYS} days. After you agree, it stays your page to '
                    f'change your mind. Please do not forward it.\n\nIf you do not know {child}, ignore this email and nothing happens. '
                    f'Questions: {privacy.CONTACT}\nPrivacy policy: {privacy.POLICY_URL}\n')
    return msg
