"""P04 lifts from a workout's description (owner 2026-12-23: "it should take the weight and reps from the description of
the activity"). The provider hands over its weight training activities (Intervals.icu: lift_sessions); lift_text.py reads
them; nothing reaches P04 until the athlete (on their page) or the coach (in the chat) has compared the reading with the
text and said it is right. Only where athletes are not asked anything (privacy.athlete_form) does file_clear() skip that check.

One activity = one session here. Confirming it files one P04 strength entry per exercise, with all its working sets, on
the athlete's shelf, where the coach's Import picks it up like an entry typed on the form.
- An edited description is read again and asks for a new check; entries not imported yet are then replaced, imported ones stay.
- An exercise that already has a P04 entry for that date (typed on the form, or imported) is not added a second time.
- A strength workout's FIT file (COROS, Wahoo, Dropbox, added by hand) gives the same kind of session (fit_lifts.py, 2027-01-01). It is
  always checked by a person (`check`), because no real file of those apps has been seen yet. So are Polar Flow notes (polarnotes.py).
- The description can hold private notes: its text is erased here as soon as the session is confirmed or left out.
"""
from __future__ import annotations

import hashlib
import io
import json
from html import escape
from uuid import uuid4

from . import lift_text

KEY = 'P04/strength'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS lift_sessions (
  athlete_id TEXT NOT NULL, item_id TEXT NOT NULL, provider TEXT NOT NULL, date TEXT NOT NULL, record TEXT NOT NULL,
  digest TEXT NOT NULL, state TEXT NOT NULL, iids TEXT NOT NULL DEFAULT '[]', at TEXT NOT NULL, PRIMARY KEY(athlete_id, provider, item_id));
'''


class FILES:
    """Stands in for the provider when the workout came as a file (Dropbox, or added on the page)."""
    id, name = 'file', 'Workout file'


class LiftError(ValueError):
    """Shown to the person who pressed the button."""


def digest(s: dict) -> str:
    return hashlib.sha256(json.dumps([s['date'], s.get('text') or '', s.get('strength'), *([s['name']] if titled(s) else [])], sort_keys=True).encode()).hexdigest()[:16]


def reading(s: dict, unit: str | None = None) -> dict:
    """The sets the app keeps itself win over the text; without them the description is read."""
    text = s.get('text') or ''
    return lift_text.read_sets(s.get('strength')) or lift_text.read(f'{s["name"]}\n{text}' if titled(s) else text, unit)


def titled(s: dict) -> bool:
    """The title names the lift ("Back Squat") and the description holds only the sets ("100 kg x 5")."""
    text = s.get('text') or ''
    return bool(text.strip() and lift_text.named(s.get('name')) and not lift_text.read(text)['lifts'])


def from_file(s: dict) -> bool:
    """Sets out of a workout file, not typed text: there is nothing the athlete can correct and have read again."""
    return bool(s.get('check')) and not s.get('text')


def worth_keeping(s: dict) -> bool:
    r = reading(s)
    return bool(r['lifts'] or (r['unread'] and not s.get('loose')))


class Lifts:
    """state of a session: waiting (for a person), filed, left (a person said not to use it)."""

    def __init__(self, *, database, lock, now, seal, open_, keep_file, part, baselines, inbox_dir, release):
        self.release = release                                   # release(aid, inbox id): autofile.py takes its own copy of a day back
        self.database, self.lock, self.now, self.seal, self.open = database, lock, now, seal, open_
        self.keep_file, self.part, self.baselines, self.inbox_dir = keep_file, part, baselines, inbox_dir
        with lock, database() as db:
            db.executescript(SCHEMA)
            if 'refused' not in {r['name'] for r in db.execute('PRAGMA table_info(lift_sessions)')}:
                db.execute('ALTER TABLE lift_sessions ADD COLUMN refused INTEGER NOT NULL DEFAULT 0')
                db.execute("UPDATE lift_sessions SET refused=1 WHERE state='left'")

    @staticmethod
    def _aad(aid, provider, item_id):
        return f'lift:{aid}:{provider}:{item_id}'

    def take(self, aid, provider, sessions: list[dict]) -> int:
        """Weight training sessions from a sync -> how many now wait for a check (new, or edited since)."""
        n = 0
        for s in sessions:
            dg, key = digest(s), (aid, provider.id, s['id'])
            with self.lock, self.database() as db:
                old = db.execute('SELECT digest, state FROM lift_sessions WHERE athlete_id=? AND provider=? AND item_id=?', key).fetchone()
                if old and old['digest'] == dg:
                    continue
                if not worth_keeping(s):
                    if old and old['state'] == 'waiting':
                        db.execute('DELETE FROM lift_sessions WHERE athlete_id=? AND provider=? AND item_id=?', key)
                    continue
                rec = self.seal({**s, 'provider_name': provider.name}, self._aad(*key))
                db.execute('INSERT INTO lift_sessions(athlete_id, provider, item_id, date, record, digest, state, at) VALUES(?,?,?,?,?,?,?,?) '
                           "ON CONFLICT(athlete_id, provider, item_id) DO UPDATE SET date=excluded.date, record=excluded.record, "
                           "digest=excluded.digest, state='waiting', at=excluded.at", (*key, s['date'], rec, dg, 'waiting', self.now()))
                n += 1
        return n

    def waiting(self, aid) -> list[dict]:
        """Oldest first, so that the first sessions become the baselines."""
        with self.database() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM lift_sessions WHERE athlete_id=? AND state='waiting' ORDER BY date, at", (aid,))]
        out = []
        for r in rows:
            s = self.open(r['record'], self._aad(aid, r['provider'], r['item_id']))
            x = reading(s)
            out.append({'provider': r['provider'], 'provider_name': s.get('provider_name') or r['provider'], 'item_id': r['item_id'],
                        'digest': r['digest'], 'date': r['date'], 'name': s.get('name') or '', 'text': s.get('text') or '',
                        'from_sets': bool(lift_text.read_sets(s.get('strength'))), 'changed': r['iids'] != '[]', 'refused': bool(r['refused']), 'check': bool(s.get('check')),
                        'synthetic': bool(s.get('synthetic')), 'needs_unit': x['needs_unit'], 'unread': x['unread'],
                        'lifts': [{**y, 'line': lift_text.set_line(y['sets'])} for y in x['lifts']]})
        return out

    def file_clear(self, aid) -> list[str]:
        """File every session that was read completely, without a person's check. A weight without a unit, or a line that could not be
        read, still waits: kg or lb cannot be guessed. -> labels of what went in"""
        out = []
        for s in self.waiting(aid):
            if not s['refused'] and not s['check'] and s['lifts'] and not s['needs_unit'] and not s['unread']:
                try:
                    out += self.confirm(aid, s['provider'], s['item_id'], s['digest'], by='nobody')['filed']
                except LiftError:                                # only warm-ups, or answered a moment ago
                    continue
        return out

    def leave(self, aid, provider, item_id, dg) -> None:
        self._claim(aid, provider, item_id, dg, 'left')
        with self.lock, self.database() as db:                   # an edited text is asked about again, never filed by itself
            db.execute('UPDATE lift_sessions SET refused=1 WHERE athlete_id=? AND provider=? AND item_id=?', (aid, provider, item_id))
        self._forget(aid, provider, item_id)

    def confirm(self, aid, provider, item_id, dg, unit=None, by='athlete') -> dict:
        """The person says the reading is right -> {'filed': [labels], 'skipped': [labels]}."""
        with self.database() as db:
            r = db.execute('SELECT * FROM lift_sessions WHERE athlete_id=? AND provider=? AND item_id=?', (aid, provider, item_id)).fetchone()
        if r is None or r['state'] != 'waiting' or r['digest'] != dg:
            raise LiftError('This workout was changed or already answered. Look at it again.')
        s = self.open(r['record'], self._aad(aid, provider, item_id))
        x = reading(s, unit if unit in ('kg', 'lb') else None)
        if x['needs_unit']:
            raise LiftError('Say whether the weights without a unit are in kg or lb.')
        work = [(y, [z for z in y['sets'] if not z['warmup']]) for y in x['lifts']]
        work = [(y, sets) for y, sets in work if sets]
        if not work:
            raise LiftError('No working set could be read.' + ('' if from_file(s) else ' Correct the description in the app; it is read again at the next check.'))
        self._claim(aid, provider, item_id, dg, 'filed')
        filed, skipped, iids = [], [], []
        try:
            self._replace(aid, json.loads(r['iids']))
            for y, sets in work:
                role = self._role(aid, y['exercise'], r['date'])
                if role is None:
                    skipped.append(y['label'])
                    continue
                doc = {'atlas_entry': 'p04.strength/1', 'date': r['date'], 'exercise': y['exercise'],
                       'sets': [{k: z[k] for k in ('load_kg', 'reps', 'rpe', 'typed')} for z in sets],
                       'source': {'provider': provider, 'provider_name': s.get('provider_name'), 'item_id': item_id,
                                  'device': s.get('device'), 'read_from': 'sets in the workout file' if from_file(s) else 'sets in the app' if lift_text.read_sets(s.get('strength')) else 'activity description',
                                  'checked_by': by, 'checked_at': self.now()},
                       'synthetic': bool(s.get('synthetic'))}
                top = max(z['load_kg'] for z in sets)
                label = f'{"SYNTHETIC " if doc["synthetic"] else ""}{y["label"]} {top:g} kg {r["date"]} ({s.get("provider_name")})'
                doc['atlas_form'] = {'protocol': y['exercise'], 'label': label[:120], 'via': 'workout_file' if from_file(s) else 'activity_description'}
                res = self.keep_file(aid, self.part(), io.BytesIO(json.dumps(doc, indent=1).encode()),
                                     f'strength_entry_{r["date"].replace("-", "")}.json',
                                     {'id': str(uuid4()), 'role': role, 'date': r['date']}, s.get('provider_name'))
                iids.append(res['iid'])
                filed.append(y['label'])
        except BaseException:
            self._replace(aid, iids)
            with self.lock, self.database() as db:
                db.execute("UPDATE lift_sessions SET state='waiting' WHERE athlete_id=? AND provider=? AND item_id=?", (aid, provider, item_id))
            raise
        with self.lock, self.database() as db:
            db.execute('UPDATE lift_sessions SET iids=? WHERE athlete_id=? AND provider=? AND item_id=?', (json.dumps(iids), aid, provider, item_id))
        self._forget(aid, provider, item_id)
        return {'filed': filed, 'skipped': skipped}

    # ---- helpers
    def _claim(self, aid, provider, item_id, dg, state) -> None:
        """Two people, or two taps: only the first answer counts, and only for the text it was given on."""
        with self.lock, self.database() as db:
            n = db.execute("UPDATE lift_sessions SET state=?, at=? WHERE athlete_id=? AND provider=? AND item_id=? AND digest=? AND state='waiting'",
                           (state, self.now(), aid, provider, item_id, dg)).rowcount
        if not n:
            raise LiftError('This workout was changed or already answered. Look at it again.')

    def _forget(self, aid, provider, item_id) -> None:
        with self.lock, self.database() as db:
            db.execute("UPDATE lift_sessions SET record='' WHERE athlete_id=? AND provider=? AND item_id=? AND state<>'waiting'", (aid, provider, item_id))

    def _replace(self, aid, iids) -> None:
        for i in iids:
            self.release(aid, i)
        with self.lock, self.database() as db:
            db.executemany('UPDATE athlete_inbox SET deleted_at=? WHERE id=? AND athlete_id=? AND imported_at IS NULL AND deleted_at IS NULL',
                           [(self.now(), i, aid) for i in iids])

    def _role(self, aid, ex, date) -> str | None:
        """Baselines are counted per exercise (a squat is only compared with squats); then the newest session is the
        test, one waiting test at a time. None = this exercise already has an entry for that date."""
        with self.database() as db:
            have = [(r['role'], r['measurement_date'], False) for r in db.execute(
                "SELECT role, measurement_date FROM atlas_shelves WHERE athlete_id=? AND pipeline_id='P04' AND module_id='strength' AND protocol=?", (aid, ex))]
            rows = [dict(r) for r in db.execute(
                "SELECT id, stored_name, role, trial_date FROM athlete_inbox WHERE athlete_id=? AND pipeline_id='P04' AND module_id='strength' "
                'AND imported_at IS NULL AND deleted_at IS NULL', (aid,))]
        for r in rows:
            try:
                doc = json.loads((self.inbox_dir() / r['id'] / r['stored_name']).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if doc.get('exercise') == ex:
                have.append((r['role'], r['trial_date'], True))
        if any(d == date for _, d, _ in have):
            return None
        if sum(role == 'baseline' for role, _, _ in have) < self.baselines(aid) or any(role == 'testing' and w for role, _, w in have):
            return 'baseline'
        return 'testing' if date > max((d or '' for _, d, _ in have), default='') else 'baseline'


# ------------------------------------------------------------------ the athlete's page (plain HTML, no script)
HOW = ('The Atlas reads the weight and reps from Intervals.icu, and from the file of a strength workout when the app writes them into it. In Intervals.icu, add an activity, choose Weight Training, and type each lift in the description with its weight, unit and reps, '
       'for example: Squat 100 kg x 5, Bench 80 kg x 8. For several sets: Squat 3x5 @ 100 kg.')

FILE_WRONG = 'If something is wrong, choose Do not use it, and type the lifts in an Intervals.icu activity instead.'


def card(token: str, sessions: list[dict], linked: bool, error: str = '', done: str = '') -> str:
    if not (sessions or linked or error or done):
        return ''
    rows = []
    for s in sessions:
        lifts = ''.join(f'<li><b>{escape(x["label"])}</b>: {escape(x["line"])}</li>' for x in s['lifts'])
        unread = ''.join(f'<li>{escape(u[:200])}</li>' for u in s['unread'][:20])
        unit = ('<label>The weights without a unit are in <select name="unit" required><option value="">choose</option>'
                '<option value="kg">kg</option><option value="lb">lb</option></select></label> ' if s['needs_unit'] else '')
        text = f'<p class="small">You typed:</p><blockquote class="small">{escape(s["text"][:1500]).replace(chr(10), "<br>")}</blockquote>' if s['text'] and not s['from_sets'] else ''
        yes = '<button type="submit" name="answer" value="yes">Yes, this is right</button> ' if s['lifts'] else ''
        rows.append(f'<div class="app"><div class="app-head"><b>{"SYNTHETIC " if s["synthetic"] else ""}{escape(s["name"] or "Weight training")}, {escape(s["date"])}</b>'
                    f'<span class="off">{"Changed, check again" if s["changed"] else "Check this"}</span></div>{text}'
                    + (f'<p class="small">The Atlas read:</p><ul class="small">{lifts}</ul>' if lifts else '<p class="small">The Atlas could not read a lift in this workout.</p>')
                    + (f'<p class="small warn">Not read, so not used:</p><ul class="small">{unread}</ul>' if unread else '')
                    + f'<form method="post" action="/drop/{escape(token)}/lifts"><input type="hidden" name="provider" value="{escape(s["provider"])}">'
                      f'<input type="hidden" name="item" value="{escape(s["item_id"])}"><input type="hidden" name="digest" value="{s["digest"]}">{unit}{yes}'
                      '<button type="submit" name="answer" value="no" formnovalidate>Do not use it</button></form>'
                      f'<span class="small">{FILE_WRONG if from_file(s) else "If something is wrong, correct the text in the app. The Atlas reads it again."}</span></div>')
    head = f'<p class="small">{len(sessions)} workout{"s" if len(sessions) != 1 else ""} to check. Your coach gets the lifts after you say they are right.</p>' if sessions else ''
    return (f'<section class="apps-connect" id="lifts"><h2>Your lifts</h2><p class="small">{escape(HOW)}</p>'
            + (f'<p class="app"><span class="warn">{escape(error)}</span></p>' if error else '') + (f'<p class="small"><b>{escape(done)}</b></p>' if done else '')
            + head + ''.join(rows) + '</section>')
