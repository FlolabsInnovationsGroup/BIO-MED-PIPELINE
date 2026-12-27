"""Agreement at sign-up: two separate, empty boxes, and a signed section for Washington and Illinois. The owner's words
(2026-12-25): "yes for washington, illinois, should have their own section where they need to clearly sign and agree to
the terms in order to be provided the app".

- After the age question an athlete of 18 or over says where they live and if they also train in Washington or Illinois
  (Washington's law, RCW 19.373.010(7), also covers people whose health data is collected there).
- Then they agree, each with its own box that starts empty: sharing with the coach (needed: the app exists to do that, and
  the page says so) and the AI (optional: no leaves everything else working).
- Washington: its own text with two boxes, collecting and sharing (RCW 19.373.030 wants two separate yeses; the second
  replaces the general coach box). Illinois: its own text about the face scan. Both need the full name typed and "Sign",
  before the page opens and before any face scan is made.
- Every agreement is a new row with the exact texts, boxes, typed names and the time. Rows are never changed. They go only
  when the athlete is deleted (whether a signed copy must be kept after that is a question for the lawyer).
- Taking it back closes the page, stops new data and the AI, and deletes the face scan.

Under 18 the parent signs on paper, with the state's own page (age_gate.py), so nobody under 18 sees these boxes.
The state texts are the files in signup_texts/ (line 1 the title, line 2 the version). Change the version line only when the
meaning changes or the lawyer approved it: athletes who signed another version are asked again on their next visit.

Limits, said plainly: the app cannot check where someone lives or that the typed name is theirs. An athlete who has never
opened a page has not been asked; the coach sees that, and the AI stays off for them until they say yes. ATLAS_SIGNUP=0 switches this off.
privacy.athlete_form() False (a test server): nobody is asked. Nothing is recorded as an agreement, the AI stays off for who never
said yes to it, and an agreement that was taken back still counts.
"""
from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from html import escape
from pathlib import Path
from uuid import uuid4

from . import privacy

TEXT_VERSION = 'atlas-signup/1'                      # of the two general boxes below
SIGNED = {'WA': ('Washington', 'washington.txt'), 'IL': ('Illinois', 'illinois.txt')}
STATES = {'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas', 'CA': 'California', 'CO': 'Colorado', 'CT': 'Connecticut',
          'DE': 'Delaware', 'DC': 'District of Columbia', 'FL': 'Florida', 'GA': 'Georgia', 'HI': 'Hawaii', 'ID': 'Idaho', 'IL': 'Illinois',
          'IN': 'Indiana', 'IA': 'Iowa', 'KS': 'Kansas', 'KY': 'Kentucky', 'LA': 'Louisiana', 'ME': 'Maine', 'MD': 'Maryland',
          'MA': 'Massachusetts', 'MI': 'Michigan', 'MN': 'Minnesota', 'MS': 'Mississippi', 'MO': 'Missouri', 'MT': 'Montana', 'NE': 'Nebraska',
          'NV': 'Nevada', 'NH': 'New Hampshire', 'NJ': 'New Jersey', 'NM': 'New Mexico', 'NY': 'New York', 'NC': 'North Carolina',
          'ND': 'North Dakota', 'OH': 'Ohio', 'OK': 'Oklahoma', 'OR': 'Oregon', 'PA': 'Pennsylvania', 'RI': 'Rhode Island',
          'SC': 'South Carolina', 'SD': 'South Dakota', 'TN': 'Tennessee', 'TX': 'Texas', 'UT': 'Utah', 'VT': 'Vermont', 'VA': 'Virginia',
          'WA': 'Washington', 'WV': 'West Virginia', 'WI': 'Wisconsin', 'WY': 'Wyoming', 'US': 'A US territory'}
ELSEWHERE = {'EU': 'Europe (EU, Iceland, Liechtenstein, Norway or Switzerland)', 'UK': 'United Kingdom', 'OTHER': 'Another country'}
PLACES = STATES | ELSEWHERE

SCHEMA = '''
CREATE TABLE IF NOT EXISTS athlete_signups (
  n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, athlete_id TEXT NOT NULL REFERENCES athletes(id), at TEXT NOT NULL,
  event TEXT NOT NULL, version TEXT, record TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_athlete_signups ON athlete_signups(athlete_id, n);
'''
AI_WAITS = 'The AI stays off for this athlete until they say yes to it on their own page.'
NOT_YET = 'This athlete has not agreed at sign-up yet. They are asked when they open their page.'
LEFT = 'This athlete took back their agreement and has not agreed again.'
EVENTS = {'joined': 'Agreed at sign-up', 'left': 'Took the agreement back', 'ai_on': 'Said yes to the AI', 'ai_off': 'Said no to the AI'}
NAMES = 'By typing my full name and pressing Sign'     # the line above the signature in each state's text


def enabled() -> bool:
    return os.environ.get('ATLAS_SIGNUP', '1').strip() != '0'


# ---------------------------------------------------------------- the texts
@lru_cache
def state_text(code: str) -> dict:
    """{title, version, paragraphs, boxes, sign}: the state's file, word for word."""
    raw = (Path(__file__).parent / 'signup_texts' / SIGNED[code][1]).read_text(encoding='utf-8')
    title, version, *rest = [x.strip() for x in raw.splitlines() if x.strip()]
    boxes = [x.split(']', 1)[1].strip() for x in rest if x.startswith('[Box')]
    return {'title': title, 'version': version.removeprefix('Version:').strip(), 'boxes': boxes,
            'paragraphs': [x for x in rest if not x.startswith(('[Box', NAMES))], 'sign': next(x for x in rest if x.startswith(NAMES))}


def coach_box() -> str:
    return (f'I agree that {privacy.COMPANY} shares my health and training data with my coach, and others who use the coach side of the '
            'app for my team.')


def ai_box() -> str:
    who = 'with a code in place of my name' if privacy.names_are_coded() else 'together with my name'
    return (f'I agree that my health and training data is sent to Claude, the AI of the US company Anthropic, {who}, to explain my results, '
            "answer my coach's questions and draft training schedules.")


COACH_NOTE = 'Needed. The app exists to show your data to your coach, so it cannot work without this.'
AI_NOTE = ('Optional. If you leave it empty, nothing about you goes to the AI and the rest of the app works the same. It covers your results, charts, '
           'and background such as check-in answers, medicines or conditions you entered. Your videos and face template are never sent. '
           'You can change your mind at any time on your page, under Your privacy choices.')


def terms(places) -> dict:
    """What an athlete in these places is asked. places: the codes of where they live and train."""
    signed = [c for c in SIGNED if c in places]
    t = {'coach': None if any(state_text(c)['boxes'] for c in signed) else {'text': coach_box(), 'note': COACH_NOTE},
         'ai': {'text': ai_box(), 'note': AI_NOTE}, 'states': {c: state_text(c) for c in signed}}
    version = '; '.join([TEXT_VERSION, *(f'{SIGNED[c][0]} {t["states"][c]["version"]}' for c in signed)])
    return t | {'version': version, 'digest': hashlib.sha256(json.dumps(t, sort_keys=True).encode()).hexdigest()}


# ---------------------------------------------------------------- the record
def rows(db, aid) -> list[dict]:
    return [dict(r) | {'record': json.loads(r['record'])} for r in
            db.execute('SELECT * FROM athlete_signups WHERE athlete_id=? ORDER BY n', (aid,)).fetchall()]


def add(db, aid, event: str, now: str, record: dict, version: str | None = None) -> str:
    rid = str(uuid4())
    db.execute('INSERT INTO athlete_signups(id, athlete_id, at, event, version, record) VALUES(?,?,?,?,?,?)',
               (rid, aid, now, event, version, json.dumps(record)))
    return rid


def current(db, aid) -> dict | None:
    r = db.execute("SELECT * FROM athlete_signups WHERE athlete_id=? AND event IN ('joined','left') ORDER BY n DESC LIMIT 1", (aid,)).fetchone()
    return dict(r) | {'record': json.loads(r['record'])} if r else None


def status(db, aid) -> str:
    """none | joined | renew (the texts changed since) | left"""
    r = current(db, aid)
    if r is None:
        return 'none'
    if r['event'] == 'left':
        return 'left'
    return 'joined' if r['version'] == terms(r['record']['places'])['version'] else 'renew'


def _by_paper(db, aid) -> bool:
    """Under 18: the parent's signed paper decides, not the athlete."""
    from . import age_gate
    return age_gate.is_minor(db, aid)


def is_open(db, aid) -> bool:
    if not enabled() or _by_paper(db, aid):
        return True
    s = status(db, aid)
    return s == 'joined' or s != 'left' and not privacy.athlete_form()


def held(db, aid) -> str | None:
    """Why nothing new may be collected, or None. Held: who took it back, and who answered the age question (so was asked) but has not
    agreed. Not held: who was never asked, and who still has to read a newer text."""
    from . import age_gate
    if not enabled() or _by_paper(db, aid):
        return None
    s = status(db, aid)
    if s == 'left':
        return LEFT
    return NOT_YET if s == 'none' and privacy.athlete_form() and age_gate.enabled() and age_gate.status(db, aid) == 'adult' else None


def ai_waits(db, aid) -> bool:
    """The AI box starts empty, so the AI stays off until the athlete said yes: also for who was never asked."""
    return enabled() and not _by_paper(db, aid) and status(db, aid) in ('none', 'left')


def held_ids(db) -> set[str]:
    if not enabled():
        return set()
    asked = db.execute('SELECT athlete_id FROM athlete_age UNION SELECT athlete_id FROM athlete_signups').fetchall()
    return {r[0] for r in asked if held(db, r[0])}


class Again(ValueError):
    """Not complete, or the texts are not the ones that were shown: show the page again."""


def clean_places(form) -> list[str]:
    live = str(form.get('live') or '')
    if live not in PLACES:
        raise Again('Pick where you live.')
    return [live, *(c for c in SIGNED if c != live and form.get(f'train_{c}'))]


def _typed(form, field: str) -> str:
    return ' '.join(str(form.get(field) or '').split())[:120]


def clean(form) -> dict:
    """The filled-in page as the record to keep, or Again with what is missing."""
    places = clean_places(form)
    t = terms(places)
    if form.get('digest') != t['digest']:
        raise Again('The text on this page changed while you were reading. Please read it again.')
    out = {'version': t['version'], 'digest': t['digest'], 'places': places, 'agreed': [], 'signed': [],
           'ai': {'text': t['ai']['text'], 'note': t['ai']['note'], 'yes': bool(form.get('ai'))}}
    if t['coach']:
        if not form.get('coach'):
            raise Again('Without sharing with your coach the app cannot work. Tick that box if you agree, or close this page if you do not.')
        out['agreed'].append(t['coach'])
    for c, s in t['states'].items():
        name = SIGNED[c][0]
        if not all(form.get(f'box_{c}_{i}') for i in range(len(s['boxes']))):
            raise Again(f'The app cannot work without each box in the {name} section. Tick them if you agree, or close this page if you do not.')
        signature = _typed(form, f'sign_{c}')
        if len(signature) < 3:
            raise Again(f'Type your full name to sign the {name} section.')
        out['signed'].append({'state': c, 'name': signature} | s)
    return out


def join(db, aid, record: dict, now: str) -> None:
    add(db, aid, 'joined', now, record, record['version'])
    privacy.set_ai(db, aid, not record['ai']['yes'], 'athlete', now)


def leave(db, aid, now: str) -> None:
    add(db, aid, 'left', now, {'text': 'Take back my agreement'})


# ---------------------------------------------------------------- what the athlete reads
def _doc(title: str, body: str) -> str:
    from .connectors.pages import _shell
    return _shell(title, '''<style>.su p{overflow-wrap:anywhere}.su label{display:block;margin:12px 0}.su label.f{font-weight:600}.su select,.su input[type=text]{display:block;width:100%;
max-width:380px;font:inherit;padding:9px 11px;border:1px solid #b9c3cf;border-radius:9px;margin-top:4px;background:#fff}
.su label.tick{display:grid;grid-template-columns:22px 1fr;gap:10px;align-items:start;border:1px solid #cfd7e0;border-radius:10px;padding:12px;background:#fafbfc}
.su label.tick input{width:20px;height:20px;margin:2px 0 0}.su button{margin:6px 8px 0 0}.su .state{border:2px solid #1c2430}.su .link{background:none;color:#1f6feb;
text-decoration:underline;padding:6px 0}.su p.sig{font-size:1.2rem;font-style:italic;margin:.2em 0}</style>''' + f'<div class="su">{body}</div>')


def _err(error: str) -> str:
    return f'<p class="err" role="alert">{escape(error)}</p>' if error else ''


def _tick(name: str, text: str, form) -> str:
    return (f'<label class="tick"><input type="checkbox" name="{name}" value="yes"{" checked" if form.get(name) else ""}>'
            f'<span>{escape(text)}</span></label>')


def _paragraph(text: str) -> str:
    head, sep, rest = text.partition(': ')
    if sep and len(head) < 60 and '.' not in head:
        return f'<p><b>{escape(head)}:</b> {escape(rest)}</p>'
    return f'<p>{escape(text)}</p>'


def where_page(first: str, base: str, state: str = 'none', error: str = '') -> str:
    hi = f'Hi {escape(first)}. ' if first else ''
    why = {'left': 'You took back your agreement, so your page is closed. If you want to use the app again, start here.',
           'renew': 'Our terms changed since you agreed. Please read them again.'}.get(state, '')
    opts = ''.join(f'<option value="{c}">{escape(n)}</option>' for c, n in STATES.items())
    opts = f'<optgroup label="Outside the United States">{"".join(f"<option value={chr(34)}{c}{chr(34)}>{escape(n)}</option>" for c, n in ELSEWHERE.items())}</optgroup><optgroup label="United States">{opts}</optgroup>'
    train = ''.join(f'<label class="tick"><input type="checkbox" name="train_{c}" value="yes"><span>I train or get tested in {n}</span></label>' for c, (n, _) in SIGNED.items())
    return _doc('Where do you live?', f"""<h1>Where do you live?</h1><p>{hi}{why or 'Some places have their own rules about health data, so this decides what you read next.'}</p>
<div class="card">{_err(error)}<form method="post" action="{escape(base)}/signup/where">
<label class="f">I live in<select name="live" required><option value="">Pick a place</option>{opts}</select></label>
<p>Tick these only if they are true for you:</p>{train}
<button type="submit">Continue</button></form></div>{privacy.policy_html()}""")


def agree_page(first: str, base: str, form, error: str = '') -> str:
    """The boxes, and the section to sign for Washington and Illinois. form: the answers so far; nothing is ticked for the athlete."""
    places = clean_places(form)
    t = terms(places)
    keep = ''.join(f'<input type="hidden" name="{k}" value="{escape(v)}">' for k, v in
                   [('live', places[0]), *((f'train_{c}', 'yes') for c in places[1:]), ('digest', t['digest'])])
    parts = []
    if t['coach']:
        parts.append(f'<section class="card"><h2>Sharing with your coach</h2>{_tick("coach", t["coach"]["text"], form)}<p class="small">{escape(t["coach"]["note"])}</p></section>')
    parts.append(f'<section class="card"><h2>The AI</h2>{_tick("ai", t["ai"]["text"], form)}<p class="small">{escape(t["ai"]["note"])}</p></section>')
    for c, s in t['states'].items():
        parts.append(f"""<section class="card state" id="{c}"><h2>{escape(s['title'])}</h2><p class="small">Version: {escape(s['version'][:10])}</p>
{''.join(map(_paragraph, s['paragraphs']))}{''.join(_tick(f'box_{c}_{i}', b, form) for i, b in enumerate(s['boxes']))}<p>{escape(s['sign'])}</p>
<label class="f">Your full name<input type="text" name="sign_{c}" maxlength="120" autocomplete="name" value="{escape(_typed(form, f'sign_{c}'))}"></label></section>""")
    button = 'Sign' if t['states'] else 'Agree and continue'
    hi = f'Hi {escape(first)}. ' if first else ''
    return _doc('Your agreement', f"""<h1>Your agreement</h1><p>{hi}{escape(privacy.who_text())} Read this before you start. Each box is a separate choice,
and nothing is ticked for you.</p>{_err(error)}<form method="post" action="{escape(base)}/signup">{keep}{''.join(parts)}
<button type="submit">{button}</button></form>
<p class="small">We keep what you agreed to, with the text and the time, and you can read it again on your page. If you do not agree, close this page:
the app does not open and nothing new is collected. To have data about you deleted, write to {escape(privacy.CONTACT)}.</p>
<p class="small">You live in {escape(PLACES[places[0]])}. <a href="{escape(base)}">Not right? Start again</a></p>{privacy.policy_html()}""")


def record_page(name: str, history: list[dict], back: str = '') -> str:
    """The proof: every agreement with its exact text, for the athlete and the coach side."""
    out = []
    for r in reversed(history):
        x, body = r['record'], ''
        if r['event'] == 'joined':
            where = ', also trains in '.join([PLACES[x['places'][0]], *([' and '.join(PLACES[p] for p in x['places'][1:])] if x['places'][1:] else [])])
            body = f'<p>Lives in {escape(where)}.</p>' + ''.join(f'<p>&#9745; {escape(a["text"])}</p>' for a in x['agreed'])
            body += f'<p>{"&#9745;" if x["ai"]["yes"] else "&#9744; Not agreed:"} {escape(x["ai"]["text"])}</p>'
            for s in x['signed']:
                body += (f'<h3>{escape(s["title"])}</h3><p class="small">Version: {escape(s["version"])}</p>{"".join(map(_paragraph, s["paragraphs"]))}'
                         + ''.join(f'<p>&#9745; {escape(b)}</p>' for b in s['boxes']) + f'<p>{escape(s["sign"])}</p><p class="sig">{escape(s["name"])}</p>'
                         f'<p class="small">Typed name, signed {escape(_when(r["at"]))}</p>')
            body += f'<p class="small">Text version: {escape(r["version"])}. Fingerprint of the text: {escape(x["digest"][:16])}</p>'
        out.append(f'<section class="card"><h2>{EVENTS[r["event"]]}</h2><p class="small">{escape(_when(r["at"]))}</p>{body}</section>')
    link = f'<p><a href="{escape(back)}">Back to my page</a></p>' if back else ''
    return _doc('Agreement', f'<h1>Agreement of {escape(name)}</h1>{link}{"".join(out) or "<p>Nothing has been agreed yet.</p>"}')


def _when(at: str) -> str:
    return at[:16].replace('T', ' ') + ' UTC'
