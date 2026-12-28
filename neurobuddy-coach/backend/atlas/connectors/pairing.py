"""Exercise videos paired with the watch workout they belong to (owner 2026-12-26: "Heart rate data from garmin to be matched
with videos from dropbox based on the titles of the activities, the dates of the uploads, and the actual data patterns").

    Dropbox video  -> athlete_inbox (as before)  -> connector_pairs     what the file says about itself, and its workout
    watch workout  -> connector_sessions         -> connector_workouts  its title and label
                      connector_signals                                 heart rate sample by sample

Nothing is stored twice: the video stays in the athlete's folder, the workout and its signals in the gateway. refresh() looks at
everything again, so the order in which the watch and the video arrive does not matter. What a person decided is never changed
by it. The rules are in pairing_rules.py.

The start of the exercise is looked for in the paired video and in the watch recording, and the heart rate is lined up on it
(start_align.py). When that is not sure, a person confirms it or marks the moment.

A paired video whose sport the watch recorded goes to the matching movement part of P03, where the digital twin reads it.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..adapter_base import AdapterInputError
from . import activity_label, athlete_folder, canonical, lift_text, start_align, video_time
from . import movement_calc as calc
from . import pairing_rules as rules
from .base import ConnectorError, RateLimited
from .canonical import METRICS
from .gateway import plain
from .sports import p11_sport

LOOKBACK_DAYS = 14                 # a title or note can be corrected this long after the workout and still be read
MAX_STREAMS = 10                   # workouts whose samples are fetched in one check
MAX_TRIES = 5
ONE_SET_S = 180                    # a recording of one set of a lift is not longer than this
SAME_CHECK_MIN = 10                # workouts named in one check of an app are written within minutes of each other
PERSON = ('confirmed', 'rejected')
GUESSED = 'guessed'                # the likeliest workout, used until a person or better evidence says otherwise (rules.guess)
PAIRED = ('matched', 'confirmed', GUESSED)
PART_OF = {'running': 'P03/gait', 'strength': 'P03/lifting', 'cycling': 'P03/cycling', 'swimming': 'P03/swimming'}
BY_SIGHT = 2                    # connector_pairs.routed: 1 = filed by its workout, 2 = by what it shows, which a workout found later may still change
SEEN_PARTS = (*PART_OF.values(), 'P04/sprint', 'P04/endurance')      # where a clip is moved from when it shows something else
VIDEO_PARTS = ('P03', 'P04')       # a video already on another shelf (P11 event) stays there
ON_FOOT_ONE_LEG, ON_FOOT_STEPS = (50, 115), (120, 240)      # per minute: strides of one leg, or steps
SCHEMA = '''
CREATE TABLE IF NOT EXISTS connector_workouts (
  session_id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, title TEXT, label TEXT, lift TEXT,
  elapsed_s REAL, samples TEXT NOT NULL, tries INTEGER NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS connector_pairs (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), inbox_id TEXT NOT NULL, sha256 TEXT NOT NULL, filename TEXT NOT NULL,
  first_part TEXT NOT NULL, from_app INTEGER NOT NULL, facts TEXT NOT NULL, status TEXT NOT NULL, session_id TEXT, decided_by TEXT, answer TEXT NOT NULL,
  rejected TEXT NOT NULL, routed INTEGER NOT NULL, received_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(athlete_id, inbox_id));
CREATE TABLE IF NOT EXISTS connector_starts (
  pair_id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), kind TEXT NOT NULL, state TEXT NOT NULL, tries INTEGER NOT NULL,
  video TEXT, person TEXT, updated_at TEXT NOT NULL);
'''


class PairBody(BaseModel):
    action: Literal['confirm', 'not_this', 'no_workout', 'reopen']
    session_id: str | None = Field(default=None, max_length=64)


class StartBody(BaseModel):
    action: Literal['use', 'set', 'reset', 'again']
    video_s: float | None = Field(default=None, ge=0, le=86400, allow_inf_nan=False)
    watch_s: float | None = Field(default=None, ge=0, le=30 * 86400, allow_inf_nan=False)


def _before(at: str, minutes: int) -> str:
    return (dt.datetime.fromisoformat(at) - dt.timedelta(minutes=minutes)).isoformat() if at else ''


def sport_of(label: str | None) -> str | None:
    """The sport of a session from the word its source uses ("Run", "WeightTraining", "training strength_training")."""
    s = str(label or '').lower()
    if 'weight' in s or 'strength' in s or 'crossfit' in s:
        return 'strength'
    return p11_sport(label) or next((x for w in s.split() if (x := p11_sport(w))), None)


def steps_per_min(values: list[float]) -> float | None:
    """Watches write running cadence as strides of one leg or as steps. The two ranges do not overlap, so the size tells which."""
    v = [x for x in values if x > 0]
    if not v:
        return None
    mean = sum(v) / len(v)
    if ON_FOOT_ONE_LEG[0] <= mean <= ON_FOOT_ONE_LEG[1]:
        return 2 * mean
    return mean if ON_FOOT_STEPS[0] <= mean <= ON_FOOT_STEPS[1] else None


def guesses() -> bool:
    """Uncertain items go in with the likeliest answer, marked as a guess (owner 2026-12-27: "it all gets inputted immediately upon
    upload"). ATLAS_AUTO_GUESS=0: they wait for a person."""
    return (os.environ.get('ATLAS_AUTO_FILE') or '1') != '0' and (os.environ.get('ATLAS_AUTO_GUESS') or '1') != '0'


class Pairing:
    def __init__(self, ctx, gw, *, inbox_dir, role_for, tz_of, video_cadence=lambda sha: None, background=lambda fn, *a: fn(*a)):
        self.gw, self.database, self.lock, self.now = gw, ctx.database, ctx.LOCK, ctx.now
        self.inbox_dir, self.role_for, self.tz_of, self.video_cadence = inbox_dir, role_for, tz_of, video_cadence
        self.background, self.reading, self.jobs = background, threading.Lock(), set()      # one video is read at a time
        self.when_read = lambda pair_id: None            # set by routes.py: the video can go into its pipeline now
        self.busy = threading.RLock()                    # two checks at once would each decide on half of the news
        gw.on_forget.append(self.forget)
        with self.lock, self.database() as db:
            db.executescript(SCHEMA)

    # ---------------------------------------------------------------- workouts
    def take_workouts(self, aid, provider, account_id, rows: list[dict]) -> int:
        """rows: provider.workouts(). A workout the import list does not offer (weight training) still becomes a session here."""
        extra = [r['item'] for r in rows if r['item'].summary.get('sport') is None]
        if extra:
            self.gw.take_items(aid, provider, account_id, extra)
        n = 0
        with self.lock, self.database() as db:
            for r in rows:
                s = db.execute('SELECT id FROM connector_sessions WHERE athlete_id=? AND connector_id=? AND external_id=?', (aid, provider.id, r['item'].id)).fetchone()
                if s is None:
                    continue                             # the athlete does not allow this kind of data, or it was not readable
                label = activity_label.read(r['title'], r['notes'])
                db.execute('INSERT INTO connector_workouts VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET title=excluded.title, label=excluded.label, lift=excluded.lift, '
                           'elapsed_s=excluded.elapsed_s, updated_at=excluded.updated_at',
                           (s['id'], aid, provider.id, (r['title'] or '')[:120] or None, json.dumps(label) if label else None,
                            lift_text.lift_of(r['title'], r['notes'], (label or {}).get('exercise')), r['elapsed_s'], 'waiting', 0, self.now()))
                n += 1
        return n

    def missing_samples(self, aid, connector) -> list[dict]:
        """Workouts of this connector that carry a label or fall on the day of a video, and whose samples are not here yet."""
        with self.database() as db:
            heart = self.gw.may_collect(db, aid, connector, 'biomedical')      # allowed later than the rest: ask once more
            days = {d for r in db.execute('SELECT facts FROM connector_pairs WHERE athlete_id=?', (aid,)) for d in self._days(json.loads(r['facts']))}
            return [dict(r) for r in db.execute(
                "SELECT s.*, w.label AS workout_label, w.elapsed_s FROM connector_workouts w JOIN connector_sessions s ON s.id=w.session_id WHERE w.athlete_id=? AND w.connector_id=? "
                "AND w.tries<? AND (w.samples='waiting' OR (w.samples='no_heart' AND ?)) ORDER BY s.local_date DESC", (aid, connector, MAX_TRIES, int(heart))) if r['workout_label'] or r['local_date'] in days][:MAX_STREAMS]

    @staticmethod
    def _days(facts) -> set[str]:
        """The day of the clip and its neighbours: the exact local day is only known once the workout is."""
        if not facts['day']:
            return set()
        d = dt.date.fromisoformat(facts['day'])
        return {(d + dt.timedelta(days=k)).isoformat() for k in (-1, 0, 1)}

    def fetch_samples(self, aid, provider, tokens) -> tuple[int, list[str], float | None]:
        """Heart rate, speed and cadence of the workouts that need them, as the provider holds them. -> (workouts, problems, pause asked in s)"""
        got, errors, wait = 0, [], None
        for s in self.missing_samples(aid, provider.id):
            with self.database() as db:
                may = [d for d in ('biomedical', 'performance') if self.gw.may_collect(db, aid, provider.id, d)]
            if not may:
                break
            state = 'waiting'
            try:
                raw, series = provider.samples(tokens, s['external_id'], may, max(s['elapsed_s'] or 0, s['duration_s'] or 0))
                if series:
                    oid, _ = self.gw.keep(aid, provider.id, data=plain(raw), kind='record:samples', name=s['external_id'], media='application/json', via='sync',
                                          domains={METRICS[x.metric].domain for x in series}, ai_allowed=provider.ai_allowed, synthetic=bool(s['synthetic']))
                    session = canonical.Session(s['external_id'], s['kind'], s['local_date'], s['start_utc'], s['start_local'], s['utc_offset_min'],
                                                s['duration_s'], s['label'], bool(s['synthetic']))
                    self.gw.record(aid, provider.id, session, [], series, None, original_id=oid, ai_allowed=provider.ai_allowed)
                    got += 1
                    state = 'stored' if 'biomedical' in may else 'no_heart'
            except RateLimited as exc:
                errors.append(str(exc))
                wait = exc.retry_after or 0
                break
            except (ConnectorError, canonical.UnitError) as exc:
                errors.append(f'Heart rate of {s["local_date"]}: {exc}')
            except httpx.HTTPError as exc:
                errors.append(f'Heart rate of {s["local_date"]}: no answer ({type(exc).__name__}). It is tried again.')
            with self.lock, self.database() as db:
                db.execute('UPDATE connector_workouts SET samples=?, tries=tries+1 WHERE session_id=?', (state, s['id']))
        return got, errors, wait

    def workouts(self, db, aid) -> list[dict]:
        """One row per workout. The same workout from two sources is one: the row with a label, then with samples, comes first."""
        rows = [dict(r) for r in db.execute(
            "SELECT s.id, s.group_id, s.connector_id, s.label AS source_sport, s.local_date, s.start_utc, s.start_local, s.utc_offset_min, s.duration_s, s.detail, s.synthetic, "
            "w.title, w.label, w.lift, w.elapsed_s, w.updated_at AS named_at, (SELECT COALESCE(SUM(m.end_ms - m.start_ms), 0) FROM connector_marks m WHERE m.session_id=s.id AND m.kind='pause' AND m.superseded_at IS NULL) AS paused_ms, "
            "EXISTS (SELECT 1 FROM connector_signals g WHERE g.session_id=s.id AND g.metric='heart_rate' AND g.superseded_at IS NULL) AS heart "
            "FROM connector_sessions s LEFT JOIN connector_workouts w ON w.session_id=s.id WHERE s.athlete_id=? AND s.kind='activity' ORDER BY s.start_utc, s.received_at", (aid,))]
        groups: dict = {}
        for r in rows:
            r['label'] = json.loads(r['label']) if r['label'] else None
            r['sport'] = sport_of(r['source_sport'])
            if r['sport'] is None and (r['lift'] or (r['label'] or {}).get('category') == 'lift'):
                r['sport'] = 'strength'              # Garmin watches without a strength app save lifts as "Cardio"; the label or the name of the lift says so
            r['length_s'] = max(r['elapsed_s'] or 0, (r['duration_s'] or 0) + r['paused_ms'] / 1000) or None
            groups.setdefault(r['group_id'], []).append(r)
        out = []
        for g in groups.values():
            # an activity that was deleted in the app and sent again is here twice: only the copy the app still has says what it is called now
            newest = {c: max((r['named_at'] or '' for r in g if r['connector_id'] == c), default='') for c in {r['connector_id'] for r in g}}
            for r in g:
                if (r['named_at'] or '') < _before(newest[r['connector_id']], SAME_CHECK_MIN):
                    r.update(title=None, label=None, lift=None, gone=True)
            g.sort(key=lambda r: (r['label'] is None, r['title'] is None, not r['detail']))
            first = g[0] | {'members': [r['id'] for r in g], 'sport': next((r['sport'] for r in g if r['sport']), None)}
            first['length_s'] = max((r['length_s'] or 0) for r in g) or None
            first['has_samples'] = any(r['detail'] for r in g)
            first['has_heart_rate'] = any(r['heart'] for r in g)
            for k in ('start_utc', 'utc_offset_min'):
                first[k] = first[k] if first[k] is not None else next((r[k] for r in g if r[k] is not None), None)
            out.append(first)
        # "Row" alone can also be a rowing machine. A recording of one set, among other lifts of that day, is the barbell row.
        lifted = {w['local_date'] for w in out if w['lift'] and w['lift'] != 'several'}
        for w in out:
            if w['sport'] in (None, 'strength') and not w['lift'] and re.fullmatch(r'rows?', (w['title'] or '').strip().lower()) and 0 < (w['length_s'] or 0) <= ONE_SET_S and w['local_date'] in lifted:
                w |= {'sport': 'strength', 'lift': 'bent_over_row'}
        return out

    # ---------------------------------------------------------------- videos
    def _register(self, aid):
        """Every video in the athlete's folder gets a row with what its file says about itself."""
        with self.database() as db:
            rows = [dict(r) for r in db.execute(
                "SELECT i.* FROM athlete_inbox i WHERE i.athlete_id=? AND i.kind='file' AND i.deleted_at IS NULL AND NOT EXISTS "
                '(SELECT 1 FROM connector_pairs p WHERE p.athlete_id=i.athlete_id AND p.inbox_id=i.id)', (aid,))]
        for r in rows:
            path = Path(self.inbox_dir()) / r['id'] / (r['stored_name'] or '')
            if not athlete_folder.is_video(r['filename']) or not path.is_file():
                continue
            with open(path, 'rb') as fh:
                facts = video_time.facts(fh)
            day, day_from = video_time.filmed_day(r['filename'], facts, self.tz_of(aid))
            if not day:
                day, day_from = video_time.local_day(r['received_at'], None, self.tz_of(aid)), 'upload'
            facts |= {'day': day, 'day_from': day_from}
            with self.lock, self.database() as db:
                db.execute('INSERT OR IGNORE INTO connector_pairs VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL,?,?,0,?,?)',
                           (str(uuid4()), aid, r['id'], r['sha256'], r['filename'], f'{r["pipeline_id"]}/{r["module_id"]}', int(bool(r.get('source'))), json.dumps(facts), 'unmatched',
                            '{}', '[]', r['received_at'], self.now()))

    @staticmethod
    def _video(p) -> dict:
        return {**json.loads(p['facts']), 'uploaded_utc': p['received_at'], 'label': activity_label.from_file_name(p['filename']),
                'shows': activity_label.shown_sport(p['filename']), 'rejected': json.loads(p['rejected'])}

    def refresh(self, aid) -> dict:
        """Look at every video again. -> {status: number of videos}"""
        with self.busy:
            with self.database() as db:
                if self.gw.held(db, aid):
                    return {}
            self._register(aid)
            with self.database() as db:
                # a video someone removed from the folder before importing it is gone here too
                gone = [r['id'] for r in db.execute('SELECT p.id FROM connector_pairs p LEFT JOIN athlete_inbox i ON i.id=p.inbox_id WHERE p.athlete_id=? '
                                                    'AND (i.id IS NULL OR (i.deleted_at IS NOT NULL AND i.imported_at IS NULL))', (aid,))]
                pairs = [dict(r) for r in db.execute('SELECT * FROM connector_pairs WHERE athlete_id=? ORDER BY received_at', (aid,)) if r['id'] not in gone]
                workouts = self.workouts(db, aid)
            if gone:
                with self.lock, self.database() as db:
                    db.executemany('DELETE FROM connector_pairs WHERE id=?', [(x,) for x in gone])
                    db.executemany('DELETE FROM connector_starts WHERE pair_id=?', [(x,) for x in gone])
            counts: dict = {}
            known = [self._video(p) | {'id': p['id'], 'confirmed': p['session_id'] if p['status'] == 'confirmed' else None} for p in pairs if p['status'] != 'rejected']
            answers = rules.arrange(known, lambda v: [w | {'movement': self._movement(aid, v, w)} for w in workouts if w['local_date'] in self._days(v)])
            if guesses():
                was = {p['id']: p['session_id'] for p in pairs if p['status'] == GUESSED}
                for k, wid in rules.guess(known, answers, workouts, was).items():
                    answers[k] = answers[k] | {'status': GUESSED, 'workout': wid}
            for p in pairs:
                if p['status'] not in PERSON:
                    got = answers[p['id']]
                    routed = p['routed'] if p['session_id'] == got['workout'] else 0        # another workout: file it again
                    if (p['status'], p['session_id'], p['answer']) != (got['status'], got['workout'], json.dumps(got)):
                        with self.lock, self.database() as db:
                            db.execute("UPDATE connector_pairs SET status=?, session_id=?, answer=?, routed=?, updated_at=? WHERE id=? AND status NOT IN ('confirmed', 'rejected')",
                                       (got['status'], got['workout'], json.dumps(got), routed, self.now(), p['id']))
                    p.update(status=got['status'], session_id=got['workout'], routed=routed, answer=json.dumps(got))
                counts[p['status']] = counts.get(p['status'], 0) + 1
                if p['status'] in PAIRED:
                    w = next((w for w in workouts if p['session_id'] in w['members']), None)
                    self._route(aid, p, w)
                    self._look_for_start(aid, p, w)
                elif p['from_app'] and p['first_part'] in SEEN_PARTS:
                    self._look_for_start(aid, p, None, kind='any')
                    self._route_seen(aid, p)
                else:
                    self._stop_waiting(p)
            return counts

    def _stop_waiting(self, p):
        """A clip that is not read any more (its workout is gone) does not wait for a reading that a restart cut off."""
        if p['id'] not in self.jobs:
            with self.lock, self.database() as db:
                db.execute("UPDATE connector_starts SET state=CASE WHEN video IS NULL THEN 'failed' ELSE 'done' END, video=COALESCE(video, ?), updated_at=? WHERE pair_id=? AND state='waiting'",
                           (json.dumps({'state': 'none', 'why': 'Reading the video was interrupted.'}), self.now(), p['id']))

    @staticmethod
    def would_move(p) -> bool:
        """_route_seen puts this clip somewhere else once it is back in the folder. Not when the athlete moved it: the folder then has it elsewhere than where the Atlas put it."""
        return bool(p['from_app'] and p['status'] not in PAIRED and not p['routed'] and p['first_part'] in SEEN_PARTS and f'{p["in_pipeline"]}/{p["in_module"]}' == p['first_part']
                    and PART_OF.get(p['start_kind']) not in (None, p['first_part']))

    def _route_seen(self, aid, p):
        """A clip without a workout goes to the part of what it shows (start_align.read_any), not to whichever part still lacks clips."""
        if p['routed']:
            return
        with self.database() as db:
            row = db.execute('SELECT video FROM connector_starts WHERE pair_id=?', (p['id'],)).fetchone()
            i = db.execute('SELECT * FROM athlete_inbox WHERE id=? AND deleted_at IS NULL AND imported_at IS NULL', (p['inbox_id'],)).fetchone()
        key = PART_OF.get(json.loads((row and row['video']) or '{}').get('kind') or '')
        if key is None or i is None or f'{i["pipeline_id"]}/{i["module_id"]}' != p['first_part'] or not athlete_folder.part(*key.split('/')):
            return
        role = self.role_for(aid, key, i['trial_date'], p['inbox_id'])
        with self.lock, self.database() as db:
            db.execute('UPDATE athlete_inbox SET pipeline_id=?, module_id=?, role=? WHERE id=? AND imported_at IS NULL', (*key.split('/'), role, p['inbox_id']))
            db.execute('UPDATE connector_pairs SET routed=?, first_part=? WHERE id=?', (BY_SIGHT, key, p['id']))

    def _route(self, aid, p, w):
        """The movement part of the paired sport, and the day the workout says. Only for a file an app sent, once, and not when
        somebody has moved or imported it."""
        if w is None or not p['from_app'] or p['routed'] not in (0, BY_SIGHT):
            return
        to = PART_OF.get(w['sport'] or '')
        with self.database() as db:
            i = db.execute('SELECT * FROM athlete_inbox WHERE id=? AND deleted_at IS NULL AND imported_at IS NULL', (p['inbox_id'],)).fetchone()
        if i is None or f'{i["pipeline_id"]}/{i["module_id"]}' != p['first_part'] or i['pipeline_id'] not in VIDEO_PARTS:
            return
        key = to if to and athlete_folder.part(*to.split('/')) else p['first_part']
        facts, day = json.loads(p['facts']), w['local_date']
        if facts['day'] and facts['day_from'] == 'video' and json.loads(p['answer']).get('by') == 'gaps':
            day = facts['day']                               # the watch has another date than the phone: the phone sets its clock by itself
        role = self.role_for(aid, key, day, p['inbox_id'])
        with self.lock, self.database() as db:
            db.execute('UPDATE athlete_inbox SET pipeline_id=?, module_id=?, role=?, trial_date=? WHERE id=? AND imported_at IS NULL',
                       (*key.split('/'), role, day, p['inbox_id']))
            db.execute('UPDATE connector_pairs SET routed=1, first_part=? WHERE id=?', (key, p['id']))     # where the Atlas put it, so a later correction can move it

    # ---------------------------------------------------------------- what the watch recorded
    def _signal(self, aid, w, metric) -> tuple[list[float], list[float], str | None]:
        """(ms after the start of workout w, values in the standard unit, session it is from); impossible values left out."""
        q = ','.join('?' * len(w['members']))
        with self.database() as db:
            r = db.execute(f'SELECT g.id, g.session_id, s.start_utc FROM connector_signals g JOIN connector_sessions s ON s.id=g.session_id WHERE g.athlete_id=? AND g.metric=? '
                           f'AND g.superseded_at IS NULL AND g.session_id IN ({q}) ORDER BY g.samples DESC LIMIT 1',
                           (aid, metric, *w['members'])).fetchone()
        if r is None:
            return [], [], None
        row, data = self.gw.signal(aid, r['id'])
        shift = 0                                            # two sources of one workout can start up to 90 s apart
        if r['start_utc'] and w['start_utc']:
            shift = round((dt.datetime.fromisoformat(r['start_utc']) - dt.datetime.fromisoformat(w['start_utc'])).total_seconds() * 1000)
        m, t, v = METRICS[metric], [], []
        for a, x in zip(data['t_ms'], data['values']):
            y = canonical.convert(x, row['source_unit'], m.unit)
            if m.low <= y <= m.high:
                t.append(a + shift)
                v.append(y)
        return t, v, r['session_id']

    def _during(self, aid, win, w, metric) -> list[float]:
        if win is None:
            return []
        t, x, _ = self._signal(aid, w, metric)
        return [b for a, b in zip(t, x) if win[0] <= a <= win[1]]

    def _movement(self, aid, v, w) -> str:
        if w['sport'] not in rules.NEEDS_MOVING or not w['has_samples'] or not v['recorded_utc'] or rules.inside(v, w) != 'yes':
            return 'no_data'
        lo, hi = rules.window_ms(v, w)
        win = lo - rules.SLACK_S * 1000, hi + rules.slack_s(w) * 1000       # the clocks may be this far apart, so standing still must hold for all of it
        return rules.movement(self._during(aid, win, w, 'speed'), self._during(aid, win, w, 'cadence'))

    def rhythm(self, aid, p, w, win) -> dict | None:
        """Step rhythm: the video analysis against the watch, when both exist. Supporting evidence only."""
        if w['sport'] != 'running':
            return None
        video, watch = self.video_cadence(p['sha256']), steps_per_min(self._during(aid, win, w, 'cadence'))
        if not video or not watch:
            return None
        limit = calc.CRITERIA['cadence_difference_spm']
        return {'video_spm': round(video, 1), 'watch_spm': round(watch, 1), 'limit_spm': limit, 'agrees': abs(video - watch) <= limit}

    # ---------------------------------------------------------------- the start of the exercise
    def _look_for_start(self, aid, p, w, again=False, kind=None):
        """Read the paired video once, in the background, and again when the reading itself has improved (start_align.VERSION); until then the old answer stays.
        A read that was cut off by a restart is tried once more."""
        kind = kind or (start_align.KINDS.get(w['sport'] or '') if w else None)
        if kind is None:
            return self._stop_waiting(p)
        with self.lock, self.database() as db:
            row = db.execute('SELECT * FROM connector_starts WHERE pair_id=?', (p['id'],)).fetchone()
            if p['id'] in self.jobs:
                return
            new = row is None or row['kind'] != kind and kind != 'any'
            older = not new and row['state'] == 'done' and not again and (json.loads(row['video'] or '{}').get('version') or start_align.VERSION) != start_align.VERSION
            if not new and not again and not older and (row['state'] != 'waiting' or row['tries'] >= 2):
                if row['state'] == 'waiting' and row['video']:
                    db.execute("UPDATE connector_starts SET state='done', video=?, updated_at=? WHERE pair_id=?",
                               (self._kept(row['video'], 'Reading the video again was interrupted twice.'), self.now(), p['id']))
                elif row['state'] == 'waiting':
                    db.execute("UPDATE connector_starts SET state='failed', video=?, updated_at=? WHERE pair_id=?",
                               (json.dumps({'state': 'none', 'why': 'Reading the video was interrupted twice.'}), self.now(), p['id']))
                return
            keep = older or not new and not again and row['state'] == 'waiting'                  # the answer of the older reading, if there is one
            db.execute("INSERT INTO connector_starts VALUES(?,?,?,'waiting',1,NULL,NULL,?) ON CONFLICT(pair_id) DO UPDATE SET kind=excluded.kind, state='waiting', "
                       'tries=?, video=CASE WHEN ? THEN video END, updated_at=excluded.updated_at', (p['id'], aid, kind, self.now(), 1 if new or again or older else row['tries'] + 1, keep))
            i = db.execute('SELECT id, stored_name FROM athlete_inbox WHERE id=?', (p['inbox_id'],)).fetchone()
            self.jobs.add(p['id'])
        path = Path(self.inbox_dir()) / p['inbox_id'] / ((i and i['stored_name']) or 'missing')
        try:
            self.background(self._read_video, p['id'], path, kind)
        except BaseException:
            self.jobs.discard(p['id'])
            raise

    def _read_video(self, pair_id, path, kind):
        try:
            state, got = self._read_start(path, kind)
            with self.lock, self.database() as db:
                old = db.execute('SELECT video FROM connector_starts WHERE pair_id=? AND kind=?', (pair_id, kind)).fetchone()
                if old and old['video'] and (state == 'failed' or not path.is_file()):            # a reading that did not work does not take a good answer away
                    state, got = 'done', json.loads(self._kept(old['video'], got['why']))
                db.execute('UPDATE connector_starts SET state=?, video=?, updated_at=?, kind=? WHERE pair_id=? AND kind=?',
                           (state, json.dumps(got), self.now(), got.get('kind') or kind, pair_id, kind))
        finally:
            self.jobs.discard(pair_id)                      # only now, or a look in between would read the video again
        self.when_read(pair_id)

    @staticmethod
    def _kept(video: str, why: str) -> str:
        """The older answer, marked with this version so that it is not read again and again."""
        return json.dumps({**json.loads(video), 'version': start_align.VERSION, 'kept': why})

    def _read_start(self, path, kind) -> tuple[str, dict]:
        try:
            with self.reading:
                return 'done', (start_align.read_any(path) if kind == 'any' else start_align.read(path, kind)) if path.is_file() else {'state': 'none', 'why': 'The video is no longer in the folder of the athlete.'}
        except AdapterInputError as exc:
            return 'failed', {'state': 'none', 'why': str(exc).replace(path.name, 'The video')}
        except Exception as exc:  # noqa: BLE001 - the coach sees the reason; the server goes on
            print(f'[atlas connectors] start of the exercise: {type(exc).__name__}: {exc}', flush=True)
            return 'failed', {'state': 'none', 'why': f'The video could not be read ({type(exc).__name__}).'}

    def start_of(self, aid, p, v, w) -> dict | None:
        """The start of the exercise in both recordings, and how the video lies on the watch's clock.
        state: waiting | failed | none | video_only | check | assumed | aligned | person"""
        if w is None or p['status'] not in PAIRED:
            return None
        kind = start_align.KINDS.get(w['sport'] or '')
        with self.database() as db:
            row = db.execute('SELECT * FROM connector_starts WHERE pair_id=?', (p['id'],)).fetchone()
        video = start_align.with_lift(json.loads(row['video']), f'lift_{w["lift"]}') if row and row['video'] and row['kind'] == kind else None
        person = json.loads(row['person']) if row and row['person'] else None
        out = {'state': 'waiting', 'gap_ms': None, 'u_ms': None, 'reasons': [], 'video': None, 'watch': None, 'person': None}
        if kind is None:
            out.update(state='none', reasons=['The start is looked for only in running and lifting.'])
        watch = {} if kind is None else start_align.in_watch(kind, self._signal(aid, w, 'speed')[:2], self._signal(aid, w, 'cadence')[:2], w['length_s'])
        keep = lambda x: {k: x.get(k) for k in ('state', 'start_s', 'end_s', 'count', 'read_s')}  # noqa: E731
        out['watch'] = keep(watch)
        if video:
            out |= start_align.compare({'start_s': None, 'end_s': None, **video}, watch, w['length_s']) | {'video': keep(video)}
            if row['state'] == 'failed':
                out['state'] = 'failed'
        if person and person['session_id'] in w['members']:
            out.update(state='person', gap_ms=round((person['watch_s'] - person['video_s']) * 1000), u_ms=None, reasons=[], person={k: person[k] for k in ('video_s', 'watch_s', 'how')})
        return out

    @staticmethod
    def clip_on_watch(v, start) -> dict | None:
        """The filmed part of the workout, in ms of the watch recording. by: person | movement (both exercise starts) | watch_start (assumed: the
        watch was started with the first repetition). Never by the time of day."""
        if start and start['state'] in ('person', 'aligned', 'assumed'):
            length = v['duration_s'] or (start['video'] or {}).get('read_s') or 0             # some files do not say how long they are
            return {'from_ms': start['gap_ms'], 'to_ms': start['gap_ms'] + round(length * 1000), 'exact': start['state'] != 'assumed',
                    'by': {'person': 'person', 'aligned': 'movement'}.get(start['state'], 'watch_start'), 'u_ms': start['u_ms']}
        return None

    def set_start(self, aid, pid, body: StartBody) -> dict:
        """A person confirms the suggestion, marks one moment both recordings have, or takes that back."""
        if 'performance' not in self.gw.shared(aid):
            raise HTTPException(403, 'The athlete does not share their training data, so their workouts are not shown.')
        with self.busy:
            with self.database() as db:
                p = db.execute('SELECT * FROM connector_pairs WHERE id=? AND athlete_id=?', (pid, aid)).fetchone()
                w = next((x for x in self.workouts(db, aid) if p and p['session_id'] in x['members']), None)
            now = self.start_of(aid, p, self._video(p), w) if p and w else None
            if now is None:
                raise HTTPException(404, 'This video has no workout yet.')
            if body.action == 'again' and w['sport'] in start_align.KINDS:
                self._look_for_start(aid, p, w, again=True)
                return self.listing(aid)
            person = None
            if body.action == 'use':
                if now['state'] != 'check':
                    raise HTTPException(409, 'There is no suggestion to confirm any more.')
                person = {'video_s': now['video']['start_s'], 'watch_s': now['watch']['start_s'], 'session_id': w['id'], 'how': 'confirmed'}
            elif body.action == 'set':
                length = self._video(p)['duration_s']
                if body.video_s is None or body.watch_s is None or (length and body.video_s > length) or (w['length_s'] and body.watch_s > w['length_s'] + 1):
                    raise HTTPException(422, 'Give a moment inside the video and the same moment inside the watch recording.')
                person = {'video_s': body.video_s, 'watch_s': body.watch_s, 'session_id': w['id'], 'how': 'marked'}
            with self.lock, self.database() as db:
                db.execute("INSERT INTO connector_starts VALUES(?,?,?,'waiting',0,NULL,?,?) ON CONFLICT(pair_id) DO UPDATE SET person=excluded.person, updated_at=excluded.updated_at",
                           (pid, aid, start_align.KINDS.get(w['sport'] or '', 'other'), json.dumps(person) if person else None, self.now()))
            return self.listing(aid)

    # ---------------------------------------------------------------- the coach's screen
    def listing(self, aid) -> dict:
        self.refresh(aid)
        shared = self.gw.shared(aid)
        with self.database() as db:
            workouts = self.workouts(db, aid)
            pairs = [dict(r) for r in db.execute('SELECT * FROM connector_pairs WHERE athlete_id=? ORDER BY received_at DESC', (aid,))]
            inbox = {r['id']: dict(r) for r in db.execute("SELECT * FROM athlete_inbox WHERE athlete_id=? AND kind='file'", (aid,))}
        out = []
        for p in pairs:
            v, i, answer = self._video(p), inbox.get(p['inbox_id']) or {}, json.loads(p['answer'])
            w = next((x for x in workouts if p['session_id'] and p['session_id'] in x['members']), None)
            part = athlete_folder.part(i.get('pipeline_id') or '', i.get('module_id') or '') or {}
            start = self.start_of(aid, p, v, w) if 'performance' in shared else None
            clip = self.clip_on_watch(v, start) if w else None
            out.append({'id': p['id'], 'filename': p['filename'], 'status': p['status'], 'decided_by': p['decided_by'], 'reasons': answer.get('reasons', []), 'by': answer.get('by'),
                        'recorded_utc': v['recorded_utc'], 'time_is': v['stamp'], 'duration_s': v['duration_s'], 'day': v['day'], 'day_from': v['day_from'],
                        'label': activity_label.text(v['label']), 'received_at': p['received_at'], 'workout': self.public(w) if w else None,
                        'options': [self.public(x) for x in workouts if x['local_date'] in self._days(v) and not set(x['members']) & set(v['rejected'])],
                        'part': {'key': f'{i.get("pipeline_id")}/{i.get("module_id")}', 'name': part.get('name'), 'imported': bool(i.get('imported_at')), 'role': i.get('imported_role') or i.get('role')},
                        'rhythm': self.rhythm(aid, p, w, (clip['from_ms'], clip['to_ms']) if clip else None) if w and 'performance' in shared else None,
                        'start': start, 'file': f'/connectors/athletes/{aid}/inbox/{p["inbox_id"]}/file' if i and not i['deleted_at'] else None,
                        'heart_rate': 'not_shared' if 'biomedical' not in shared else 'none' if not w or not w['has_heart_rate'] else 'ready'})
        if 'performance' not in shared:                      # the workouts are the athlete's training data: not shown until they share it
            for x in out:
                x.update(status='not_shared', decided_by=None, reasons=[], by=None, workout=None, options=[], rhythm=None, start=None, heart_rate='none')
        ask = sum(x['status'] in ('pending', 'ambiguous') for x in out)
        return {'videos': out, 'to_answer': ask, 'guessed': sum(x['status'] == GUESSED for x in out), 'waits': not guesses(), 'needs_yes': [name for _, name in self.gw.unasked(aid)], 'not_shared': [d for d in ('performance', 'biomedical') if d not in shared], 'rules': rules.RULES_VERSION}

    @staticmethod
    def public(w) -> dict:
        lab = w['label']
        return {'id': w['id'], 'title': w['title'], 'sport': w['sport'], 'local_date': w['local_date'], 'start_local': w['start_local'], 'length_s': w['length_s'],
                'label': activity_label.text(lab), 'label_status': lab['status'] if lab else None, 'missing': lab.get('missing') if lab else None, 'synthetic': bool(w['synthetic'])}

    def conditions(self, aid) -> dict[str, str]:
        """{file: the condition its workout's label names}, such as "sprint" or "lift_squat". Clips are compared only within one
        condition, so a sprint is not stored under the default of its part (an easy treadmill run). Without a complete label or a known lift: absent."""
        if 'performance' not in self.gw.shared(aid):
            return {}
        with self.database() as db:
            workouts = self.workouts(db, aid)
            pairs = db.execute(f"SELECT inbox_id, session_id FROM connector_pairs WHERE athlete_id=? AND status IN ({','.join('?' * len(PAIRED))})", (aid, *PAIRED)).fetchall()
        out = {}
        for p in pairs:
            w = next((w for w in workouts if p['session_id'] in w['members']), None)
            lab = w and w['label']
            if w and w['sport'] == 'strength' and w['lift'] and w['lift'] != 'several':
                out[p['inbox_id']] = f'lift_{w["lift"]}'[:40]                       # "Squat" and "Back Squat" are one lift
            elif lab and lab['status'] == 'complete':
                out[p['inbox_id']] = re.sub(r'[^a-z0-9]+', '_', f"{lab['category']} {lab.get('exercise') or ''}".lower()).strip('_')[:40]
        return out

    def decide(self, aid, pid, body: PairBody) -> dict:
        if 'performance' not in self.gw.shared(aid):
            raise HTTPException(403, 'The athlete does not share their training data, so their workouts are not shown.')
        with self.busy:
            with self.database() as db:
                p = db.execute('SELECT * FROM connector_pairs WHERE id=? AND athlete_id=?', (pid, aid)).fetchone()
                ids = {w['id']: w['members'] for w in self.workouts(db, aid)}
            if p is None:
                raise HTTPException(404, 'This video is no longer here.')
            if body.action in ('confirm', 'not_this') and body.session_id not in ids:
                raise HTTPException(422, 'Choose one of this athlete\'s workouts.')
            rejected = json.loads(p['rejected'])
            status, session, by = {'confirm': ('confirmed', body.session_id, 'coach'), 'no_workout': ('rejected', None, 'coach')}.get(body.action, ('unmatched', None, None))
            if body.action == 'not_this':
                rejected = sorted({*rejected, body.session_id})
            elif body.action == 'reopen':
                rejected = []
            else:
                rejected = [x for x in rejected if x not in ids.get(session, ())]
            with self.lock, self.database() as db:
                db.execute('UPDATE connector_pairs SET status=?, session_id=?, decided_by=?, rejected=?, routed=CASE WHEN session_id IS ? THEN routed ELSE 0 END, updated_at=? WHERE id=?',
                           (status, session, by, json.dumps(rejected), session, self.now(), pid))
            return self.listing(aid)

    def heart(self, aid, pid) -> dict:
        """Heart rate of the paired workout, and of the part in which the video was filmed."""
        if 'biomedical' not in self.gw.shared(aid):
            raise HTTPException(403, 'The athlete does not share their body and health data, so the heart rate is not shown.')
        with self.database() as db:
            p = db.execute('SELECT * FROM connector_pairs WHERE id=? AND athlete_id=?', (pid, aid)).fetchone()
            w = next((x for x in self.workouts(db, aid) if p and p['session_id'] in x['members']), None)
        if p is None or w is None:
            raise HTTPException(404, 'This video has no workout yet.')
        v = self._video(p)
        t, x, sid = self._signal(aid, w, 'heart_rate')
        if not t:
            raise HTTPException(404, 'This workout has no heart rate sample by sample.')
        out = {'unit': METRICS['heart_rate'].unit, 'samples': len(t), 'length_ms': (w['length_s'] or 0) * 1000, 'workout': _stats(x), 'clip': None, 'exercise': None, 'seconds': [], 'moments': [], 'why': None,
               'line': calc.envelope(t, x, 600) if len(t) > 1200 else {'t_ms': t, 'low': x, 'high': x}}
        start = self.start_of(aid, p, v, w) if 'performance' in self.gw.shared(aid) else None
        clip = self.clip_on_watch(v, start)
        if clip is None:
            out['why'] = 'The start of the exercise is not known in both recordings yet, so only the whole workout is shown. Mark one moment that both have.'
            return out
        within = lambda a, b: [y for m, y in zip(t, x) if a <= m <= b]  # noqa: E731
        during = within(clip['from_ms'], clip['to_ms'])
        out['moments'] = [[m, y] for m, y in zip(t, x) if clip['from_ms'] - 3000 <= m <= clip['to_ms'] + 3000][:7200]        # for the video, second by second
        out['clip'] = clip | (_stats(during) if during else {'samples': 0})
        part, film = None, (start or {}).get('video') or {}
        if clip['by'] in ('person', 'watch_start') and film.get('start_s') is not None:      # the run or set in the video, through the mark or the rule
            part = (film['start_s'] * 1000 + clip['from_ms'], film['end_s'] * 1000 + clip['from_ms'] if film['end_s'] is not None else clip['to_ms'])
        elif clip['by'] == 'movement':                                              # the watch's own account of the run
            part = (start['watch']['start_s'] * 1000, start['watch']['end_s'] * 1000 if start['watch']['end_s'] is not None else w['length_s'] * 1000 if w['length_s'] else t[-1])
        if part:
            a, b = part
            got = within(a, b)
            out['exercise'] = {'from_ms': a, 'to_ms': b, **(_stats(got) if got else {'samples': 0})}
            out['seconds'] = [{'s': s, 'bpm': round(x[k])} for s in _ticks((b - a) / 1000) for k in [min(range(len(t)), key=lambda i: abs(t[i] - a - 1000 * s))] if abs(t[k] - a - 1000 * s) <= 2000]
        if not during:
            out['why'] = 'The watch recorded no heart rate while this video was filmed.'
        return out

    # ---------------------------------------------------------------- deleting
    def forget(self, aid, connector=None):
        """The workouts of a deleted connector go; its videos wait for another workout, also when a person had paired them."""
        with self.lock, self.database() as db:
            only, args = (' AND connector_id=?', (aid, connector)) if connector else ('', (aid,))
            db.execute(f'UPDATE connector_starts SET person=NULL WHERE pair_id IN (SELECT id FROM connector_pairs WHERE session_id IN '
                       f'(SELECT id FROM connector_sessions WHERE athlete_id=?{only}))', args)
            db.execute(f"UPDATE connector_starts SET person=NULL WHERE json_extract(person, '$.session_id') IN "      # also marks of an earlier pairing
                       f'(SELECT id FROM connector_sessions WHERE athlete_id=?{only})', args)
            db.execute(f"UPDATE connector_pairs SET status='unmatched', session_id=NULL, decided_by=NULL, answer='{{}}' WHERE session_id IN "
                       f'(SELECT id FROM connector_sessions WHERE athlete_id=?{only})', args)
            db.execute(f'DELETE FROM connector_workouts WHERE athlete_id=?{only}', args)


def _ticks(length_s: float) -> range:
    """Seconds of the exercise at which the heart rate is written out: at most about ten."""
    return range(0, int(length_s) + 1, next((k for k in (5, 10, 15, 30, 60, 120, 300) if length_s / k <= 10), 600))


def _stats(x: list[float]) -> dict:
    return {'samples': len(x), 'mean': round(sum(x) / len(x), 1), 'low': round(min(x)), 'high': round(max(x))}


def install(router, ctx, pairs: Pairing, wanted, decided) -> None:
    """wanted(athlete): called after a look that found a workout without its samples, so they are fetched. decided(athlete): after a person's answer."""
    def athlete(aid):
        with ctx.database() as db:
            ctx.must(db, 'athletes', aid, 'Athlete')

    @router.get('/connectors/athletes/{aid}/pairs')
    def listing(aid: str):
        """Every video of the athlete with its workout, or the workouts to choose from."""
        athlete(aid)
        return pairs.listing(aid)

    @router.post('/connectors/athletes/{aid}/pairs/{pid}')
    def decide(aid: str, pid: str, body: PairBody):
        athlete(aid)
        out = pairs.decide(aid, pid, body)
        decided(aid)
        return out

    @router.post('/connectors/athletes/{aid}/pairs/{pid}/start')
    def start(aid: str, pid: str, body: StartBody):
        """The moment the exercise starts in the video and in the watch recording: use the suggestion, set both, reset, or read the video again."""
        athlete(aid)
        return pairs.set_start(aid, pid, body)

    @router.get('/connectors/athletes/{aid}/pairs/{pid}/heart-rate')
    def heart(aid: str, pid: str):
        athlete(aid)
        return pairs.heart(aid, pid)
