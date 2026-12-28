"""What an athlete sends goes into the pipelines by itself, without the coach's Import (owner 2026-12-27: "make it so all data is
automatically entered into the pipelines, the coach doesnt need to press import").

It files exactly what the Import button filed: every file of the athlete's folder as a baseline or test of its part, and the nights
and workouts of connected apps. Then it starts the analysis of every new test, and of every exercise video on its own, so the digital
twin can show it. No AI report is started here.

Nothing waits for an answer that can be guessed (owner 2026-12-27: "it all gets inputted immediately upon upload"): a video goes in with
its likeliest workout, marked as a guess, or without one. A lift nobody named goes in as "lifting_unnamed", which is compared with
nothing. When a later match or a person says otherwise, what went in by itself is taken out and filed again. ATLAS_AUTO_GUESS=0 lets these wait
for a person instead. Always with a person, because they cannot be guessed:

- parts that need typed values (the foods of a day, a sprint time, the weight on the bar);
- a file its part refused, and anything a coach took out again.

Each filed item can be taken out again, or filed again with the other role. ATLAS_AUTO_FILE=0 switches all of this off.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import threading
import time
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field

from .. import body_motion, strength
from . import athlete_folder, auto_weather, mapping, start_align
from .pairing import GUESSED, PAIRED, guesses

SCHEMA = '''
CREATE TABLE IF NOT EXISTS connector_filings (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), kind TEXT NOT NULL, ref TEXT NOT NULL, name TEXT NOT NULL,
  source TEXT, pipeline_id TEXT NOT NULL, module_id TEXT NOT NULL, role TEXT NOT NULL, day TEXT, protocol TEXT, state TEXT NOT NULL, target_id TEXT,
  note TEXT, analysed INTEGER NOT NULL DEFAULT 0, by_person INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, workout TEXT,
  UNIQUE(athlete_id, kind, ref));
'''
FORM_ENTRY = re.compile(r'_entry_\d{8}\.json$', re.I)
FILE_ONLY = ('recovery_blood', 'lab_pdf', 'injury_eeg', 'morning_hr')        # forms whose only field is the file itself
NOT_A_WATCH = ('dropbox', 'fhir', 'withings', 'googlehealth')
VIDEO_PARTS = ('P03',)
READ_S = 20                                                                  # the longest part of a clip that is measured (gait.py max_seconds)
SET_S = 45                                                                  # a set of repetitions is measured to its last one, or the count would be wrong
MIN_READ_S = 5                                                               # body tracking needs 3 s without a gap
KIND_OF = {'gait': 'running', 'lifting': 'strength'}                         # module: what start_align looks for
MIN_ON_FILE = 2                                                              # baselines a later test is compared with
IDLE_MAX_S = 45 * 60
SWEEP_S = 3600
MAX_TESTS = 7                                                                # tests filed in one look, the newest ones
MODEL_WEATHER_H = 96                                                         # a station record can still replace a model value (auto_weather.SETTLE_H + a day)
NEW, DONE, LATER = 0, 1, 2                                                   # analysed: not looked at, finished, refused so far (too few baselines)


WHY = {                                                                      # why an item waits; PERSON: only a person can go on with it
    'values': 'This part needs values that a person types.',
    'match': 'Say which workout this video belongs to, in "Match exercise videos".',
    'workout': 'No workout from the watch fits this video yet. It goes in when one arrives, or file it without a workout.',
    'reading': 'The video is being read to find the start of the exercise.',
    'lift': 'The workout does not say which lift this is. Choose it here, or name it in the title of the workout.',
    'weather': 'The weather station has no record of this day yet. It goes in when the record is there, or after four days.',
}
UNNAMED = '_unnamed'                                                         # end of the condition of a clip nobody named: compared with nothing
OLD = '?'                                                                    # connector_filings.workout of a row made before it was kept
TYPED = 'typed_values'                                                       # connector_filings.protocol of a file whose values a person typed
PERSON = ('values', 'match', 'workout', 'lift')


class FilingBody(BaseModel):
    action: str = Field(pattern='^(undo|file)$')
    role: str | None = Field(default=None, pattern='^(baseline|testing)$')
    lift: str | None = Field(default=None, max_length=40)


def enabled() -> bool:
    return (os.environ.get('ATLAS_AUTO_FILE') or '1') != '0'


def settle_s() -> float:
    """A short wait, so that files sent together arrive together."""
    return float(os.environ.get('ATLAS_AUTO_FILE_WAIT_S') or 15)


def move_s() -> float:
    """A video the athlete put on the page: time to move it when the Atlas guessed the wrong part, which nothing corrects later."""
    return float(os.environ.get('ATLAS_AUTO_FILE_WAIT_S') or 120)


class WaitingBody(BaseModel):
    role: str = Field(pattern='^(baseline|testing)$')
    lift: str | None = Field(default=None, max_length=40)


class SeriesBody(BaseModel):
    series: str = Field(max_length=120)


class AutoFile:
    """ctx: database, LOCK, now, held(db, aid), file_shelf, drop_shelf, drop_shelf_checked, add_recording, drop_recording, run_eeg,
    run_part, busy(aid), adapter(pid, mid), upload_limit(pid, mid), shelves(aid, pid, mid).
    trials(aid), exports(aid), export_items(row), file_items(...), plan(aid), mark(aid, trial, role, batch) -> False when somebody
    else filed it first, unmark(aid, trial): routes.py."""

    def __init__(self, ctx, gw, pairs, *, inbox_dir, trials, exports, export_items, file_items, plan, mark, unmark, background):
        self.ctx, self.gw, self.pairs = ctx, gw, pairs
        self.database, self.lock, self.now = ctx.database, ctx.LOCK, ctx.now
        self.inbox_dir, self.trials, self.exports, self.export_items, self.file_items = inbox_dir, trials, exports, export_items, file_items
        self.plan, self.mark, self.unmark, self.background = plan, mark, unmark, background
        self.guard, self.queued, self.running, self.again = threading.Lock(), set(), set(), set()
        self.locks: dict[str, threading.RLock] = {}
        self.swept, self.sweeping = None, threading.Lock()
        with self.lock, self.database() as db:
            db.executescript(SCHEMA)
            if 'workout' not in {r['name'] for r in db.execute('PRAGMA table_info(connector_filings)')}:
                db.execute('ALTER TABLE connector_filings ADD COLUMN workout TEXT')
                db.execute('UPDATE connector_filings SET workout=?', (OLD,))

    # ---------------------------------------------------------------- when
    def kick(self, aid, delay=None, by_person=False):
        """Something new is here: look once, a little later. News that arrives during a look gets one more look.
        by_person: a coach filed something, so its analysis runs also where filing by itself is off."""
        if not enabled() and not by_person:
            return
        with self.guard:
            if aid in self.running:
                self.again.add(aid)
                return
            if aid in self.queued:
                return
            self.queued.add(aid)
        try:
            self.background(self._turn, aid, delay=settle_s() + 1 if delay is None else delay)
        except BaseException:
            with self.guard:
                self.queued.discard(aid)
            raise

    def _turn(self, aid):
        with self.guard:
            self.queued.discard(aid)
            self.running.add(aid)
        try:
            for _ in range(5):
                with self.guard:
                    self.again.discard(aid)
                young = self.file_all(aid)['young'] if enabled() else 0
                self.analyse(aid)
                with self.guard:
                    if aid not in self.again:
                        break
        except Exception as exc:  # noqa: BLE001 - tried again with the next file or the hourly look
            print(f'[atlas connectors] filing by itself: {type(exc).__name__}: {exc}', flush=True)
            young = 0
        finally:
            with self.guard:
                self.running.discard(aid)
                more = aid in self.again
                self.again.discard(aid)
        if young or more:
            self.kick(aid)

    def sweep(self):
        """After a restart, and then every hour: athletes with something waiting or not analysed yet, one after another."""
        now = time.monotonic()
        if not enabled() or self.swept is not None and now - self.swept < SWEEP_S:
            return
        first, self.swept = self.swept is None, now
        self.background(self._sweep, first)

    def _sweep(self, first):
        if not self.sweeping.acquire(blocking=False):
            return
        try:
            now = _utc().isoformat()
            with self.database() as db:
                aids = {r[0] for r in db.execute("SELECT DISTINCT athlete_id FROM athlete_inbox WHERE kind='file' AND imported_at IS NULL AND deleted_at IS NULL AND expires_at>=?", (now,))}
                aids |= {r[0] for r in db.execute("SELECT DISTINCT athlete_id FROM connector_filings WHERE state='filing' OR state='filed' AND analysed<>?", (DONE,))}
                if first:                                                       # later, every sync looks for itself
                    aids |= {r[0] for r in db.execute("SELECT DISTINCT athlete_id FROM connector_exports WHERE via='athlete' AND expires_at>=?", (now,))}
            for aid in sorted(aids):
                with self.guard:
                    if aid in self.queued or aid in self.running:
                        continue
                    self.queued.add(aid)
                self._turn(aid)
        finally:
            self.sweeping.release()

    def one(self, aid) -> threading.RLock:
        with self.guard:
            return self.locks.setdefault(aid, threading.RLock())

    # ---------------------------------------------------------------- filing
    def file_all(self, aid, by_person=False) -> dict:
        """File everything that is ready. by_person: the coach pressed Import, so a short series is used too."""
        moving = 0 if by_person else self._refile(aid)
        with self.one(aid):
            with self.database() as db:
                if db.execute('SELECT 1 FROM athletes WHERE id=?', (aid,)).fetchone() is None or self.ctx.held(db, aid):
                    return {'filed': [], 'young': 0}
            self._tidy(aid)
            self.pairs.refresh(aid)
            filed, young, known = [], moving, self._known(aid)
            since = lambda s: (_utc() - dt.timedelta(seconds=s)).isoformat()  # noqa: E731
            for t, why in self._waiting_files(aid, by_person):
                if why:
                    continue
                if not by_person and max(f['received_at'] for f in t['files']) > since(move_s() if t['pair'] and not t['pair']['from_app'] and t['pipeline_id'] in VIDEO_PARTS else settle_s()):
                    young += 1
                elif ('file', t['trial_id']) not in known:
                    got = self._file_trial(aid, t, self._role(aid, t), by_person)
                    filed += [got] if got else []
            filed += self._file_sessions(aid, known, by_person)
            return {'filed': [x for x in filed if x['state'] == 'filed'], 'failed': [x for x in filed if x['state'] == 'failed'], 'young': young}

    def _tidy(self, aid):
        """Finish what a stop of the server left half done, and note what a coach deleted on the page of a pipeline: that stays out."""
        with self.one(aid):
            with self.database() as db:
                rows = [dict(r) for r in db.execute("SELECT * FROM connector_filings WHERE athlete_id=? AND state IN ('filing', 'filed')", (aid,))]
                alive = self._alive(db, aid)
                half = {r['id']: self._made(db, aid, r) for r in rows if r['state'] == 'filing'}
            for r in rows:
                if r['state'] == 'filed':
                    if r['target_id'] not in alive:
                        if r['protocol'] == TYPED:
                            self._wait_again(aid, r)
                            continue
                        if r['kind'] == 'file':
                            self.unmark(aid, r['ref'])
                        self._keep(aid, r, 'undone', None, 'Deleted by a coach.', True)
                    continue
                made = half[r['id']]
                if made and (r['kind'] == 'session' or r['pipeline_id'] == 'P02'):      # these are written in one step, so it is complete
                    self._keep(aid, r, 'filed', made, None, r['by_person'])
                    continue
                if made:
                    self.ctx.drop_shelf(made)                                   # its files may be missing: once more from the start
                if r['kind'] == 'file':
                    self.unmark(aid, r['ref'])
                with self.lock, self.database() as db:
                    db.execute('DELETE FROM connector_filings WHERE id=?', (r['id'],))

    @staticmethod
    def _alive(db, aid) -> set:
        return {r[0] for t in ('atlas_shelves', 'recordings') for r in db.execute(f'SELECT id FROM {t} WHERE athlete_id=?', (aid,))}

    @staticmethod
    def _made(db, aid, r) -> str | None:
        if r['kind'] == 'session':
            x = db.execute("SELECT s.id FROM connector_imports i JOIN atlas_shelves s ON s.id=i.shelf_id WHERE i.athlete_id=? AND i.item_id=? AND i.account_id LIKE 'export:%'", (aid, r['ref'])).fetchone()
        elif r['pipeline_id'] == 'P02':
            x = db.execute('SELECT id FROM recordings WHERE athlete_id=? AND created_at>=? AND id NOT IN (SELECT target_id FROM connector_filings WHERE target_id IS NOT NULL) '
                           'ORDER BY created_at LIMIT 1', (aid, r['updated_at'])).fetchone()
        else:
            x = db.execute('SELECT id FROM atlas_shelves WHERE id=?', (r['target_id'],)).fetchone()
        return x and x[0]

    def _wait_again(self, aid, r):
        with self.lock, self.database() as db:
            db.execute('DELETE FROM connector_filings WHERE id=?', (r['id'],))
        self.unmark(aid, r['ref'])

    def typed(self, aid, ref, role, shelf_id):
        """A person typed the values of a waiting file: it went in as this session."""
        with self.one(aid):
            t = next((t for t in self.trials(aid) if t['trial_id'] == ref), None)
            with self.database() as db:
                s = db.execute('SELECT pipeline_id, module_id FROM atlas_shelves WHERE id=? AND athlete_id=?', (shelf_id, aid)).fetchone()
            if t and s and (s['pipeline_id'], s['module_id']) == (t['pipeline_id'], t['module_id']):
                self._keep(aid, {'kind': 'file', 'ref': ref, 'name': ', '.join(f['filename'] for f in t['files'])[:200], 'source': t.get('source'), 'pipeline_id': t['pipeline_id'],
                                 'module_id': t['module_id'], 'role': role, 'day': t['date'], 'protocol': TYPED}, 'filed', shelf_id, None, True, DONE)

    def back(self, aid, ref):
        """A file goes back to the folder as if it was never filed (its session was deleted)."""
        with self.one(aid):
            self._tidy(aid)
            with self.lock, self.database() as db:
                if db.execute("SELECT 1 FROM connector_filings WHERE athlete_id=? AND kind='file' AND ref=? AND state IN ('filing', 'filed')", (aid, ref)).fetchone():
                    raise HTTPException(409, 'This is in a pipeline. Take it out in "What went in".')
                db.execute("DELETE FROM connector_filings WHERE athlete_id=? AND kind='file' AND ref=?", (aid, ref))
            self.unmark(aid, ref)
        self.kick(aid)

    def _known(self, aid) -> dict:
        """Refused files and files a coach took out are never filed again without a person."""
        with self.database() as db:
            return {(r['kind'], r['ref']): dict(r) for r in db.execute("SELECT * FROM connector_filings WHERE athlete_id=? AND state IN ('failed', 'undone')", (aid,))}

    def release(self, aid, iid) -> bool:
        """A newer version of a day an app or the weather sent is here. What went in by itself makes room for it; what a person
        filed stays. -> True when the old version is back in the folder, so that its sender can replace it."""
        self._idle(aid, 120)                                                    # a day that is being analysed cannot be taken out
        with self.one(aid):
            with self.database() as db:
                r = db.execute("SELECT f.* FROM connector_filings f JOIN athlete_inbox i ON i.athlete_id=f.athlete_id AND COALESCE(i.trial_id, i.id)=f.ref "
                               "WHERE f.athlete_id=? AND i.id=? AND f.kind='file' AND f.state='filed' AND f.by_person=0 AND i.deleted_at IS NULL", (aid, iid)).fetchone()
                twins = [dict(x) for x in db.execute('SELECT * FROM connector_filings WHERE athlete_id=? AND target_id=? AND id<>?', (aid, r['target_id'], r['id']))] if r else []
            if r is None or any(x['by_person'] for x in twins) or not (Path(self.inbox_dir()) / iid / self._stored(iid)).is_file():
                return False                                                    # without the original, the filed copy is the last one
            try:
                self.ctx.drop_shelf_checked(r['target_id'])
            except HTTPException as exc:
                if exc.status_code != 404:                                      # 404: a coach deleted it, which stays so
                    print(f'[atlas connectors] a newer version could not replace a filed day: {exc.detail}', flush=True)
                return False
            for x in (r, *twins):                                               # the same file sent twice is one session: both look for their place again
                self._wait_again(aid, x)
            return True

    def _refile(self, aid) -> int:
        """Clips that went in by themselves under a workout or a lift that is known better now go back to the folder, so this look files
        them in the right place. Also clips measured in another part of the video than where the exercise is, or before arms, trunk
        and legs were read (body_motion.reading). What a person filed stays. -> how many are still being analysed (tried again soon)"""
        if not guesses():
            return 0
        with self.database() as db:
            if self.ctx.held(db, aid) or not db.execute("SELECT 1 FROM connector_filings WHERE athlete_id=? AND kind='file' AND state='filed' AND by_person=0 AND pipeline_id IN "
                                                        f"({','.join('?' * len(VIDEO_PARTS))})", (aid, *VIDEO_PARTS)).fetchone():
                return 0
        self._tidy(aid)
        self.pairs.refresh(aid)
        named, busy = self.pairs.conditions(aid), 0
        with self.database() as db:
            group = {i: w['id'] for w in self.pairs.workouts(db, aid) for i in w['members']}      # a workout can come from two apps, under either id
            rows = [dict(r) for r in db.execute(
                'SELECT f.*, p.inbox_id, p.status, p.from_app, p.session_id, p.routed, p.first_part, i.pipeline_id AS in_pipeline, i.module_id AS in_module, s.provenance, b.kind AS start_kind, b.video AS start_video FROM connector_filings f JOIN atlas_shelves s ON s.id=f.target_id '
                'JOIN athlete_inbox i ON i.athlete_id=f.athlete_id AND COALESCE(i.trial_id, i.id)=f.ref JOIN connector_pairs p ON p.inbox_id=i.id AND p.athlete_id=f.athlete_id '
                'LEFT JOIN connector_starts b ON b.pair_id=p.id '
                "WHERE f.athlete_id=? AND f.kind='file' AND f.state='filed' AND f.by_person=0 AND i.deleted_at IS NULL AND s.created_at>=f.created_at", (aid,))]     # an older session was put in by hand
        rows, move = [r for r in rows if r['pipeline_id'] in VIDEO_PARTS and r['workout'] != OLD], []
        for r in rows:
            workout, lift = r['session_id'] if r['status'] in PAIRED else None, named.get(r['inbox_id'])
            part, was = _part_with_exercise(r, r['module_id'], lift or r['protocol']), json.loads(r['provenance'] or '{}')
            elsewhere = part and part[:2] != (was.get('exercise_start_s'), was.get('exercise_read_s'))
            seen = KIND_OF.get(r['module_id']) != r['start_kind'] and r['start_kind'] in KIND_OF.values() and self.pairs.would_move(r)      # no workout, and it shows another exercise
            if elsewhere or seen or was.get('reading') != body_motion.reading() or r['from_app'] and (group.get(workout, workout) != group.get(r['workout'], r['workout']) or lift and lift != r['protocol']):
                move.append(r)
        kind = lambda r: (r['pipeline_id'], r['module_id'], r['protocol'])  # noqa: E731
        changed = {kind(r) for r in move if r['role'] == 'baseline'}            # their tests are compared once more, with the baselines of now
        for r in rows:
            if r in move or r['role'] == 'testing' and kind(r) in changed:
                busy += not self.release(aid, r['inbox_id']) and self.ctx.busy(aid)
        return busy

    def _role(self, aid, t) -> str:
        """The role the Atlas gave it. A clip from an app is a test only when two baselines of the same movement are there."""
        if t['role'] != 'testing' or (t.get('condition') or '').endswith(UNNAMED):
            return 'baseline'
        if guesses() and t.get('pair') and t['pair']['from_app']:
            same = [s for s in self.ctx.shelves(aid, t['pipeline_id'], t['module_id']) if s['role'] == 'baseline' and s['protocol'] == t.get('condition')]
            if t.get('condition') and len(same) < MIN_ON_FILE:
                return 'baseline'
        return 'testing'

    def _waiting_files(self, aid, by_person=False):
        """[(trial, why it waits (a key of WHY) or None)], baselines first, oldest first."""
        with self.database() as db:
            pair = {r['inbox_id']: dict(r) for r in db.execute('SELECT p.*, s.state AS start_state, s.kind AS start_kind, s.video AS start_video FROM connector_pairs p '
                                                              'LEFT JOIN connector_starts s ON s.pair_id=p.id WHERE p.athlete_id=?', (aid,))}
            watch = db.execute(f"SELECT 1 FROM connector_accounts WHERE athlete_id=? AND status='connected' AND provider NOT IN ({','.join('?' * len(NOT_A_WATCH))}) LIMIT 1",
                               (aid, *NOT_A_WATCH)).fetchone() is not None
        out = []
        for t in self.trials(aid):
            if t['imported_at']:
                continue
            p = next((pair[f['id']] for f in t['files'] if f['id'] in pair), None)
            t['pair'] = p
            if guesses() and p and p['from_app'] and t['pipeline_id'] in VIDEO_PARTS and (p['status'] not in PAIRED or t['module_id'] == 'lifting'):
                t['condition'] = t.get('condition') or t['module_id'] + UNNAMED
            out.append((t, self._why_waiting(t, p, watch, by_person) or (None if by_person else self._model_weather(t))))
        return sorted(out, key=lambda x: (x[0]['role'] == 'testing', str(x[0]['date']), x[0]['received_at']))

    def _why_waiting(self, t, p, watch, by_person) -> str | None:
        ad = self.ctx.adapter(t['pipeline_id'], t['module_id'])
        form = getattr(ad, 'entry_form', None)
        if form and form not in FILE_ONLY and not any(FORM_ENTRY.search(f['filename']) for f in t['files']) and t['pipeline_id'] != 'P02':
            return 'values'
        if p is None or t['pipeline_id'] not in VIDEO_PARTS:
            return None
        if p['from_app'] and not guesses():
            if p['status'] in ('pending', 'ambiguous'):
                return 'match'
            if p['status'] == 'unmatched' and watch and not by_person:
                return 'workout'
        if p['start_state'] == 'waiting':
            return 'reading'
        return 'lift' if self._ask_lift(t) else None

    @staticmethod
    def _ask_lift(t) -> bool:
        """A lifting clip from an app or Dropbox whose lift nobody named: the part would call it a back squat."""
        return bool(t.get('pair') and t['pair']['from_app'] and t['module_id'] == 'lifting' and not t.get('condition'))

    def _model_weather(self, t) -> str | None:
        if t['pipeline_id'] != 'P08' or t.get('source') != auto_weather.SOURCE or (_utc() - _noon(t['date'])).total_seconds() > MODEL_WEATHER_H * 3600:
            return None
        f = t['files'][0]
        try:
            kind = json.loads((Path(self.inbox_dir()) / f['id'] / self._stored(f['id'])).read_text(encoding='utf-8'))['weather']['kind']
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return None if kind == 'observed' else 'weather'

    def _file_trial(self, aid, t, role, by_person) -> dict | None:
        """The filing, or None when somebody else filed this one a moment ago."""
        files = [(f['filename'], Path(self.inbox_dir()) / f['id'] / self._stored(f['id'])) for f in t['files']]
        name = ', '.join(n for n, _ in files)[:200]
        row = {'kind': 'file', 'ref': t['trial_id'], 'name': name, 'source': t.get('source'), 'pipeline_id': t['pipeline_id'], 'module_id': t['module_id'], 'role': role, 'day': t['date'], 'protocol': t.get('condition'),
               'workout': t['pair']['session_id'] if t.get('pair') and t['pair']['status'] in PAIRED else None}
        if not self.mark(aid, t['trial_id'], role, self.now()[:19] if by_person else self.now()[:10]):
            return None
        self._keep(aid, row, 'filing', None, None, by_person)                 # a stop from here on is put right by _tidy
        try:
            limit = self.ctx.upload_limit(t['pipeline_id'], t['module_id'])
            big = next((n for n, p in files if p.stat().st_size > limit), None)
            if big:
                raise HTTPException(413, f'{big} is larger than {limit // (1024 * 1024)} MB.')
            twin = self._same_files(aid, t)
            if twin and by_person:
                raise HTTPException(409, 'The same file is in this pipeline already.')
            if twin:                                                            # put in by hand, or sent twice: one copy counts once
                other = None if twin['role'] == role else f"This file was in already as {'a test' if twin['role'] == 'testing' else 'a baseline'}, so it was not added again."
                return self._keep(aid, row | {'role': twin['role'], 'module_id': twin['module_id']}, 'filed', twin['id'], other, by_person)
            if t['pipeline_id'] == 'P02':
                target, note = self.ctx.add_recording(aid, role, files), None
            else:
                target, note = self._file_shelf(aid, t, role, files, lambda sid: self._keep(aid, row, 'filing', sid, None, by_person))
        except Exception as exc:  # noqa: BLE001 - one bad file never keeps the others out
            self.unmark(aid, t['trial_id'])
            return self._keep(aid, row, 'failed', None, _why(exc), by_person)
        return self._keep(aid, row, 'filed', target, note, by_person)

    def _same_files(self, aid, t, but=None) -> dict | None:
        """The session that already holds exactly these files, in this part (a video: in any part of its pipeline). but: leave this one out."""
        want = {f['sha256'] for f in t['files']}
        with self.database() as db:
            filed = {r['ref']: dict(r) for r in db.execute("SELECT ref, target_id AS id, role, module_id FROM connector_filings WHERE athlete_id=? AND kind='file' AND state='filed' AND pipeline_id=? AND ref<>?",
                                                          (aid, t['pipeline_id'], t['trial_id']))}
            rows = db.execute('SELECT s.id, s.role, s.module_id, f.sha256 FROM atlas_shelves s JOIN atlas_files f ON f.shelf_id=s.id WHERE s.athlete_id=? AND s.pipeline_id=? '
                              'ORDER BY s.created_at', (aid, t['pipeline_id'])).fetchall()
        for x in self.trials(aid):                                               # EEG files and typed sessions are stored in another form: compare what was sent
            r = filed.get(x['trial_id'])
            if r and r['id'] and r['id'] != but and r['module_id'] == t['module_id'] and {f['sha256'] for f in x['files']} == want:
                return r
        have = {}
        for r in rows:
            if r['id'] == but:
                continue
            if r['module_id'] == t['module_id'] or t['pipeline_id'] in VIDEO_PARTS:
                have.setdefault(r['id'], (dict(r), set()))[1].add(r['sha256'])
        return next((r for r, shas in have.values() if shas == want), None)

    def _stored(self, iid) -> str:
        with self.database() as db:
            r = db.execute('SELECT stored_name FROM athlete_inbox WHERE id=?', (iid,)).fetchone()
        return (r and r['stored_name']) or 'missing'

    def _file_shelf(self, aid, t, role, files, made) -> tuple[str, str | None]:
        pid, mid, day, first = t['pipeline_id'], t['module_id'], t['date'], files[0][0]
        payload = [(n, p.read_bytes()) for n, p in files]
        ad, prov = self.ctx.adapter(pid, mid), None
        form = getattr(ad, 'entry_form', None)
        entry = next((i for i, (n, _) in enumerate(payload) if FORM_ENTRY.search(n)), None)
        if entry is not None:                                                  # the athlete's form wrote the entry of a typed session
            doc = json.loads(payload[entry][1])
            meta = doc.pop('atlas_form', None) or {}
            payload[entry] = (payload[entry][0], json.dumps(doc, indent=1).encode())
            protocol, label, day = meta.get('protocol') or 'form', meta.get('label') or payload[entry][0], doc.get('date') or None
        elif form == 'injury_eeg':
            protocol, label = 'rest_eyes_closed', f'Resting EEG {day or ""} (eyes closed)'
        elif form == 'morning_hr':
            day = _day_in(first) or day
            protocol, label = 'supine_waking', f'Morning recording {day or ""}'
        elif form in FILE_ONLY:
            protocol, label = self._protocol(aid, pid, mid, ad) or 'lab_report', f'Lab report {day or ""}'
        else:
            protocol = t.get('condition') or self._protocol(aid, pid, mid, ad) or 'default'
            label = re.sub(r'\.[^.]+$', '', first)[:100] + (f' (+{len(files) - 1})' if len(files) > 1 else '')
            part = _part_with_exercise(t.get('pair'), mid, protocol)
            if t.get('pair') and pid in VIDEO_PARTS:
                prov = {'provider': 'athlete_file', 'provider_name': t.get('source') or 'File of the athlete', 'reading': body_motion.reading()}
                if part:
                    prov |= {'record': f'· exercise starts at {"" if part[2] else "about "}{part[0]} s', 'exercise_start_s': part[0], 'exercise_read_s': part[1]}
        return self.ctx.file_shelf(aid, pid, mid, role, protocol[:40], label[:120], day or _day_in(first), payload, prov, made)

    def _protocol(self, aid, pid, mid, ad) -> str | None:
        """The one this athlete's sessions of the part already have (a coach may have chosen it), else the default of the part."""
        have = [] if pid in VIDEO_PARTS else self.ctx.shelves(aid, pid, mid)
        return have[-1]['protocol'] if have else 'resting' if mid == 'hrv' else (getattr(ad, 'default_params', None) or {}).get('protocol')

    # ---- nights and workouts of connected apps
    def _series(self, aid, known) -> list[dict]:
        """The nights and workouts of the athlete's apps, per comparison (all nights at home, all "5 km run")."""
        new, seen = {}, set()
        for r in self.exports(aid):
            try:
                items = sorted(self.export_items(r).values(), key=lambda x: x.date, reverse=True)
            except Exception as exc:  # noqa: BLE001 - one damaged export never keeps the others out
                print(f'[atlas connectors] export not read: {type(exc).__name__}', flush=True)
                continue
            for i in items:
                if i.kind not in mapping.TARGET or i.id in seen or ('session', i.id) in known:
                    continue
                seen.add(i.id)
                event = mapping.suggested_event(i) if i.kind == 'activity' else None
                if event == '':
                    continue                                                    # no distance: not an event of P11
                try:
                    entry, protocol, _ = mapping.build(i.kind, i, {'event': event, 'setting': 'home'}, {'provider_name': ''}, '')
                except (ValueError, KeyError, TypeError):
                    continue
                best = -(entry.get('sleep_h') or 0) if i.kind == 'sleep' else entry['time_s']
                new.setdefault((i.kind, protocol, event), []).append((i, r, best))
        with self.database() as db:
            done = {r[0] for r in db.execute("SELECT i.item_id FROM connector_imports i JOIN atlas_shelves s ON s.id=i.shelf_id WHERE i.athlete_id=? AND i.account_id LIKE 'export:%'", (aid,))}
            begun = {tuple(r) for r in db.execute("SELECT DISTINCT pipeline_id, module_id, protocol FROM connector_filings WHERE athlete_id=? AND kind='session' AND state<>'failed'", (aid,))}
            out_day = {tuple(r)[:3]: r[3] for r in db.execute("SELECT pipeline_id, module_id, protocol, MAX(day) FROM connector_filings WHERE athlete_id=? AND kind='session' AND state='undone' GROUP BY 1, 2, 3", (aid,))}
        plan, out = self.plan(aid), []
        for (kind, protocol, event), items in new.items():
            pid, mid = mapping.TARGET[kind]
            on_file = [s for s in self.ctx.shelves(aid, pid, mid) if s['protocol'] == protocol]
            days, by_day = {str(s['measurement_date'])[:10] for s in on_file}, {}
            for i, r, best in items:                                            # one a day: the longest night, the fastest time over the distance
                if i.id not in done and i.date not in days and (i.date not in by_day or best < by_day[i.date][2]):
                    by_day[i.date] = (i, r, best)
            wait = [by_day[d][:2] for d in sorted(by_day)]
            out.append({'kind': kind, 'pipeline_id': pid, 'module_id': mid, 'protocol': protocol, 'event': event, 'new': wait, 'last': max(days, default=''), 'taken_out': out_day.get((pid, mid, protocol)) or '',
                        'unfiled': sum(i.id not in done for i, *_ in items), 'begun': (pid, mid, protocol) in begun, 'tests': sum(s['role'] == 'testing' for s in on_file),
                        'baselines': sum(s['role'] == 'baseline' for s in on_file), 'need': max(MIN_ON_FILE, plan.get(f'{pid}/{mid}') or 3)})
        return out

    @staticmethod
    def _pick(s, by_person) -> list[tuple]:
        """[(item, export, role)]. First round: the asked number of baselines, then the newest is the test. Later: every newer one is a
        test. A test is always newer than everything on file, and a round a coach has changed is never filled up again by itself."""
        newer = [x for x in s['new'] if x[0].date > s['last']]
        if not newer:
            return []
        if guesses() and not by_person and not s['tests'] and s['baselines'] < s['need'] and (s['begun'] or s['baselines'] < MIN_ON_FILE):
            newer = [x for x in newer if x[0].date > s.get('taken_out', '')]    # what a coach took out is not replaced by older ones
            fill = s['need'] - s['baselines']                                   # each one goes in when it arrives: first the baselines, then tests
            return [(i, r, 'baseline' if n < fill else 'testing') for n, (i, r) in enumerate(newer[-(fill + 1):])]
        if s['baselines'] >= MIN_ON_FILE:                                       # a history that was there before this began: only its newest one
            return [(i, r, 'testing') for i, r in newer[-(MAX_TESTS if s['begun'] else 1):]]
        if (s['begun'] or s['tests']) and not by_person:
            return []
        need = s['need'] - s['baselines']
        if by_person:                                                           # the coach's Import also takes a shorter series
            need = max(MIN_ON_FILE - s['baselines'], min(need, len(s['new']) - 1))
        if len(s['new']) < need + 1:
            return []
        take = s['new'][-(need + 1):]
        return [(i, r, 'baseline') for i, r in take[:-1]] + [(*take[-1], 'testing')]

    def _file_sessions(self, aid, known, by_person) -> list[dict]:
        out = []
        for s in self._series(aid, known):
            for i, r, role in self._pick(s, by_person):
                out.append(self._file_session(aid, s, i, r, role, by_person))
        return out

    def _file_session(self, aid, s, i, r, role, by_person) -> dict:
        row = {'kind': 'session', 'ref': i.id, 'name': i.title[:200], 'source': r['source_name'], 'pipeline_id': s['pipeline_id'], 'module_id': s['module_id'], 'role': role, 'day': i.date, 'protocol': s['protocol']}
        self._keep(aid, row, 'filing', None, None, by_person)
        try:
            got = self.file_items(aid, r, i, s['kind'], role, s['event'])
        except Exception as exc:  # noqa: BLE001 - one bad session never keeps the others out
            return self._keep(aid, row, 'failed', None, _why(exc), by_person)
        return self._keep(aid, row, 'filed', got, None, by_person)

    def _keep(self, aid, row, state, target, note, by_person, analysed=0) -> dict:
        now = self.now()
        with self.lock, self.database() as db:
            db.execute('INSERT INTO connector_filings VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(athlete_id, kind, ref) DO UPDATE SET name=excluded.name, '
                       'source=excluded.source, pipeline_id=excluded.pipeline_id, module_id=excluded.module_id, role=excluded.role, day=excluded.day, protocol=excluded.protocol, state=excluded.state, '
                       'target_id=excluded.target_id, note=excluded.note, analysed=excluded.analysed, by_person=excluded.by_person, updated_at=excluded.updated_at, workout=excluded.workout',
                       (str(uuid4()), aid, row['kind'], row['ref'], row['name'], row['source'], row['pipeline_id'], row['module_id'], row['role'], row['day'], row.get('protocol'), state, target,
                        (note or None) and note[:500], analysed, int(by_person), now, now, row.get('workout')))
            return dict(db.execute('SELECT * FROM connector_filings WHERE athlete_id=? AND kind=? AND ref=?', (aid, row['kind'], row['ref'])).fetchone())

    # ---------------------------------------------------------------- analysis
    def analyse(self, aid):
        """Every new test against its baselines, one after another; an exercise video also on its own, so the digital twin can show a
        first clip. An item counts as analysed when its job has ended, so a stop of the server loses nothing."""
        with self.database() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM connector_filings WHERE athlete_id=? AND state='filed' AND analysed<>? ORDER BY day, created_at", (aid, DONE))]
            if not rows or self.ctx.held(db, aid):
                return
        for r in rows:
            part = (r['pipeline_id'], r['module_id'])
            film, test = part[0] in VIDEO_PARTS, r['role'] == 'testing'
            ran = why = None
            if test:
                ran, why = self._run(aid, part, r['target_id'], 'athlete')
            if film and not ran and r['analysed'] == NEW:
                ran, alone = self._run(aid, part, r['target_id'], 'single')
                why = why or alone
                ran = ran and (LATER if test else ran)                          # seen on its own; compared when there are baselines
            if ran is False:
                return                                                          # still busy: the next look goes on from here
            state = ran or (LATER if test else DONE)
            note = f'Not compared yet. {why}' if test and state == LATER and why else why or (r['note'] if state != DONE or not test else None)
            with self.lock, self.database() as db:
                db.execute("UPDATE connector_filings SET analysed=?, note=? WHERE id=? AND state='filed' AND target_id=?", (state, note and note[:500], r['id'], r['target_id']))
        rows = [r for r in rows if r['role'] == 'baseline' and r['analysed'] == NEW]
        if rows:                                                                # tests a coach added by hand and never ran wait for these baselines
            for part in dict.fromkeys((r['pipeline_id'], r['module_id']) for r in rows if r['pipeline_id'] != 'P02'):
                if not self._idle(aid):
                    return
                for s in self.ctx.shelves(aid, *part):
                    if s['role'] == 'testing' and s['status'] == 'Ready' and self._job(part, s['id'], 'athlete') is None:
                        self._run(aid, part, s['id'], 'athlete')

    def _run(self, aid, part, target, mode):
        """-> (DONE, None or why it failed) | (None, why it was refused) | (False, None) when the server is still busy."""
        for turn in range(2):
            if not self._idle(aid):
                return False, None
            job = self._job(part, target, mode)
            if job and job['status'] == 'completed':
                return DONE, None
            if job and job['status'] == 'failed':                               # the same file again would fail again
                return DONE, f'The analysis failed. {job["error"] or ""}'.strip()
            if turn:
                return False, None
            why = self.ctx.run_eeg(aid, target) if part[0] == 'P02' else self.ctx.run_part(aid, *part, target, mode)
            if why:
                return None, why

    def _job(self, part, target, mode) -> dict | None:
        where = 'target_id=?' if mode == 'single' else 'test_recording_id=?' if part[0] == 'P02' else 'test_shelf_id=?'
        with self.database() as db:
            r = db.execute(f"SELECT status, error FROM {'jobs' if part[0] == 'P02' else 'atlas_jobs'} WHERE mode=? AND {where} ORDER BY created_at DESC LIMIT 1", (mode, target)).fetchone()
        return r and dict(r)

    def _idle(self, aid, most=IDLE_MAX_S) -> bool:
        """A running analysis marks all shelves of the athlete as in use, so analyses run one after another."""
        end = time.monotonic() + most
        while time.monotonic() < end:
            if not self.ctx.busy(aid):
                return True
            time.sleep(0.5)
        return False

    # ---------------------------------------------------------------- the coach's list
    def listing(self, aid) -> dict:
        self._tidy(aid)
        with self.database() as db:
            held = self.ctx.held(db, aid)
            rows = [dict(r) for r in db.execute('SELECT * FROM connector_filings WHERE athlete_id=? ORDER BY updated_at DESC', (aid,))]
            pair = {r['ref']: r['status'] for r in db.execute('SELECT COALESCE(i.trial_id, i.id) AS ref, p.status FROM connector_pairs p JOIN athlete_inbox i ON i.id=p.inbox_id '
                                                              'WHERE p.athlete_id=? AND p.from_app=1', (aid,))}
        part = lambda x: {'part': f"{x['pipeline_id']} {(athlete_folder.part(x['pipeline_id'], x['module_id']) or {}).get('name', x['module_id'])}"}  # noqa: E731
        film = lambda r: r['kind'] == 'file' and r['state'] == 'filed' and r['pipeline_id'] in VIDEO_PARTS  # noqa: E731
        open_ = lambda r: {'match': {GUESSED: 'guess', 'matched': None, 'confirmed': None, 'rejected': None}.get(pair[r['ref']], 'none') if film(r) and r['ref'] in pair else None,  # noqa: E731
                           'lift': film(r) and r['module_id'] == 'lifting' and (r['protocol'] or '').endswith(UNNAMED)}
        show = lambda r: {k: r[k] for k in ('id', 'kind', 'name', 'source', 'role', 'day', 'state', 'note')} | {'at': r['updated_at'], 'by_person': bool(r['by_person'])} | open_(r) | part(r)  # noqa: E731
        by_hand = {t['trial_id'] for t in self.trials(aid) if t['imported_at']}          # imported by hand after all
        rows = [r for r in rows if r['state'] == 'filed' or r['kind'] != 'file' or r['ref'] not in by_hand]
        known = {(r['kind'], r['ref']) for r in rows if r['state'] in ('failed', 'undone')}
        old = ' and '.join(name for _, name in self.gw.unasked(aid))
        whys = WHY | ({'workout': f'{old} was connected before the app was updated. The athlete has to agree once more, at the top of their own page, before workouts can be matched.'} if old else {})
        waiting = [{'ref': t['trial_id'], 'role': 'testing' if t['role'] == 'testing' else 'baseline', 'pipeline_id': t['pipeline_id'], 'module_id': t['module_id'], 'need': why,
                    'name': ', '.join(f['filename'] for f in t['files']), 'day': t['date'], 'why': whys.get(why, 'Filed in a moment.'), 'person': why in PERSON, 'lift': why in ('lift', 'workout') and self._ask_lift(t)} | part(t)
                   for t, why in ([] if held else self._waiting_files(aid)) if ('file', t['trial_id']) not in known]
        series = [] if held else [(s, len(self._pick(s, False))) for s in self._series(aid, known) if s['new'] or s['unfiled']]
        few = lambda s: s['baselines'] < MIN_ON_FILE  # noqa: E731
        first = lambda s: few(s) and not s['begun'] and not s['tests']  # noqa: E731
        name = lambda s: {'name': s['event'] or 'Nights', 'series': _key(s), 'can': bool(self._pick(s, True))} | part(s)  # noqa: E731
        short = [name(s) | {'have': s['baselines'] + len(s['new']), 'need': s['need'] + 1} for s, n in series if first(s) and not n and s['baselines'] + len(s['new']) <= s['need']]
        left = [name(s) | {'n': s['unfiled'] - n, 'few': few(s)} for s, n in series if s['unfiled'] > n and (n or not any(x['series'] == _key(s) for x in short))]
        return {'on': enabled(), 'held': held, 'filed': [show(r) for r in rows if r['state'] == 'filed'][:200],
                'out': [show(r) for r in rows if r['state'] in ('failed', 'undone')], 'waiting': waiting, 'collecting': short, 'left': left,
                'lifts': [{'id': e[0], 'label': e[1]} for e in strength.EXERCISES] if any(x['lift'] for x in waiting) or any(open_(r)['lift'] for r in rows) else []}

    def _person_may(self, aid):
        self._tidy(aid)
        with self.database() as db:
            held = self.ctx.held(db, aid)
        if held:
            raise HTTPException(409, held)

    def file_waiting(self, aid, ref, body: WaitingBody) -> dict:
        """A person files one waiting item: a video without a workout, or a lift they name."""
        with self.one(aid):
            self._person_may(aid)
            t, why = next(((t, why) for t, why in self._waiting_files(aid) if t['trial_id'] == ref), (None, None))
            if t is None:
                raise HTTPException(409, 'This is no longer waiting. Look at the list again.')
            if why in ('values', 'match', 'reading'):
                raise HTTPException(422, WHY[why])
            if self._ask_lift(t):
                if body.lift not in {e[0] for e in strength.EXERCISES}:
                    raise HTTPException(422, 'Choose which lift this is.')
                t['condition'] = f'lift_{body.lift}'[:40]
            got = self._file_trial(aid, t, body.role, True)
            if got is None:
                raise HTTPException(409, 'This was filed by somebody else a moment ago. Look at the list again.')
            if got['state'] == 'failed':
                raise HTTPException(422, got['note'])
        self.kick(aid, delay=1, by_person=True)
        return self.listing(aid)

    def file_series(self, aid, key) -> dict:
        """A person starts a comparison with fewer app sessions than were asked for (at least 2 baselines and a newer test)."""
        with self.one(aid):
            self._person_may(aid)
            s = next((s for s in self._series(aid, self._known(aid)) if _key(s) == key), None)
            picked = self._pick(s, True) if s else []
            if not picked:
                raise HTTPException(422, 'This needs at least 2 baselines and one newer session.')
            got = [self._file_session(aid, s, i, r, role, True) for i, r, role in picked]
            bad = next((x for x in got if x['state'] == 'failed'), None)
        self.kick(aid, delay=1, by_person=True)
        if bad:
            raise HTTPException(422, bad['note'])
        return self.listing(aid)

    def change(self, aid, fid, body: FilingBody) -> dict:
        """Take a filed item out of its pipeline, or file one again, as a baseline or as a test."""
        with self.one(aid):
            self._tidy(aid)
            with self.database() as db:
                r = db.execute('SELECT * FROM connector_filings WHERE id=? AND athlete_id=?', (fid, aid)).fetchone()
                held = self.ctx.held(db, aid)
            if r is None:
                raise HTTPException(404, 'This item is no longer here.')
            r = dict(r)
            if body.action == 'undo' and r['state'] != 'filed' or body.action == 'file' and r['state'] == 'filed' and body.role in (None, r['role']) and not body.lift:
                raise HTTPException(409, 'This was changed already. Look at the list again.')
            if body.action == 'file' and held:
                raise HTTPException(409, held)
            if body.action == 'file' and r['protocol'] == TYPED:
                raise HTTPException(409, 'Its values were typed. Take it out, then type them again in the other role.')
            if body.lift and (body.lift not in {e[0] for e in strength.EXERCISES} or r['module_id'] != 'lifting' or r['kind'] != 'file'):
                raise HTTPException(422, 'Choose which lift this is.')
            if body.action == 'file' and body.role == 'testing' and not body.lift and (r['protocol'] or '').endswith(UNNAMED):
                raise HTTPException(422, 'A test is compared with the same movement. First choose the lift, or the workout this clip belongs to.')
            again = self._again(aid, r, body.lift) if body.action == 'file' else None        # before anything is taken out: is the original still here?
            if r['state'] == 'filed':
                (self.ctx.drop_recording if r['pipeline_id'] == 'P02' else self.ctx.drop_shelf_checked)(r['target_id'])
                if r['kind'] == 'file':
                    self.unmark(aid, r['ref'])
                if r['protocol'] == TYPED:
                    self._wait_again(aid, r)
                    return self.listing(aid)
                self._keep(aid, r, 'undone', None, 'Taken out by a coach.', True)
            if again:
                got = again(body.role or r['role'])
                if got is None:
                    raise HTTPException(409, 'This was filed by somebody else a moment ago. Look at the list again.')
                if got['state'] == 'failed':
                    raise HTTPException(422, got['note'])
        if body.action == 'file':
            self.kick(aid, delay=1, by_person=True)
        return self.listing(aid)

    def _again(self, aid, r, lift=None):
        if r['kind'] == 'file':
            t = next((t for t in self.trials(aid) if t['trial_id'] == r['ref']), None)
            if t and self._same_files(aid, t, but=r['target_id']):
                raise HTTPException(409, 'The same file is in this pipeline a second time. Delete that copy on the page of the pipeline first.')
            if t:
                with self.database() as db:
                    p = db.execute('SELECT p.*, s.state AS start_state, s.kind AS start_kind, s.video AS start_video FROM connector_pairs p LEFT JOIN connector_starts s ON s.pair_id=p.id WHERE p.inbox_id=?',
                                   (t['files'][0]['id'],)).fetchone()
                t['pair'] = p and dict(p)
                t['condition'] = f'lift_{lift}'[:40] if lift else t.get('condition') or r['protocol']            # the lift a person chose
                return lambda role: self._file_trial(aid, t, role, True)
        else:
            for e in self.exports(aid):
                i = self.export_items(e).get(r['ref'])
                if i:
                    event = mapping.suggested_event(i) if i.kind == 'activity' else None
                    return lambda role: self._file_session(aid, {**r, 'kind': i.kind, 'event': event}, i, e, role, True)
        raise HTTPException(409, 'The original is no longer in the folder of the athlete, so it cannot be filed again. Ask the athlete to send it again.')


def _key(s) -> str:
    return f"{s['pipeline_id']}/{s['module_id']}/{s['protocol']}"


def _utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _noon(day) -> dt.datetime:
    return dt.datetime.fromisoformat(f'{str(day)[:10]}T12:00:00+00:00')


def _why(exc) -> str:
    """What the coach reads about a file that did not go in. A full or locked database is no fault of the file: tried again later."""
    if type(exc).__name__ in ('OperationalError', 'MemoryError'):
        raise exc
    if isinstance(exc, HTTPException):
        return str(exc.detail)
    print(f'[atlas connectors] a file could not be filed: {type(exc).__name__}', flush=True)
    return 'The file is no longer in the folder.' if isinstance(exc, FileNotFoundError) else 'The file could not be read.'


def _day_in(name) -> str | None:
    x = re.search(r'(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})', name)
    try:
        return x and dt.date(*map(int, x.groups())).isoformat()
    except ValueError:
        return None


def _part_with_exercise(pair, module, lift=None) -> tuple[int, int, bool] | None:
    """(first second, seconds to read, is the start certain) of the part of this clip that shows the exercise, or None when the first READ_S are right. A run is read for READ_S, a set of a lift whole.
    Only when the start was looked for as the exercise of this part.
    An uncertain start is good enough to choose what to measure: without it the first seconds are read, in which the athlete may still be
    setting up. It is never used by itself to line up the heart rate (start_align.compare)."""
    if not pair or pair['start_kind'] != KIND_OF.get(module):
        return None
    v = start_align.with_lift(json.loads(pair['start_video'] or '{}'), lift)
    if v.get('state') not in start_align.SEEN:
        return None
    start, last = int(v.get('look_from_s', v['start_s'])), int(v.get('read_s') or v.get('end_s') or 0)
    if module == 'lifting' and (v.get('end_s') or last):                                 # a second more on both sides: a repetition counts from rest to rest
        start = max(0, start - 1)
        end = v.get('end_s') if v['state'] == 'found' else None                          # an uncertain end is not used: it may be the end of setting up
        seconds = min(SET_S, last - start, max(MIN_READ_S, math.ceil(end or last) + 1 - start))
    else:
        seconds = min(READ_S, last - start, max(MIN_READ_S, math.ceil(v.get('end_s') or last) - start))      # a short run: some seconds around it
    if module == 'lifting' and seconds == READ_S:                                        # READ_S is what is read when nothing is known: body_motion._cut_off takes such a part for one that stopped too early
        seconds += 1
    if seconds < MIN_READ_S or start == 0 and seconds == READ_S:
        return None
    return start, seconds, v['state'] == 'found'


def install(router, ctx, auto: AutoFile) -> None:
    def athlete(aid):
        with ctx.database() as db:
            ctx.must(db, 'athletes', aid, 'Athlete')

    @router.get('/connectors/athletes/{aid}/filings')
    def filings(aid: str):
        """What went into the pipelines by itself, what waits for a person and why."""
        athlete(aid)
        return auto.listing(aid)

    @router.post('/connectors/athletes/{aid}/filings/now')
    def file_now(aid: str):
        """Everything that is ready goes in now: the button of a server where filing by itself is switched off."""
        athlete(aid)
        got = auto.file_all(aid, by_person=True)
        auto.kick(aid, delay=1, by_person=True)
        return auto.listing(aid) | {'now': [{'name': x['name'], 'pipeline_id': x['pipeline_id'], 'module_id': x['module_id'], 'role': x['role']} for x in got['filed']],
                                    'refused': [{'name': x['name'], 'why': x['note']} for x in got.get('failed', [])]}

    @router.post('/connectors/athletes/{aid}/filings/waiting/{ref}')
    def file_waiting(aid: str, ref: str, body: WaitingBody):
        athlete(aid)
        return auto.file_waiting(aid, ref, body)

    @router.post('/connectors/athletes/{aid}/filings/series')
    def file_series(aid: str, body: SeriesBody):
        athlete(aid)
        return auto.file_series(aid, body.series)

    @router.post('/connectors/athletes/{aid}/filings/{fid}')
    def filing(aid: str, fid: str, body: FilingBody):
        athlete(aid)
        return auto.change(aid, fid, body)
