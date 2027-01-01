"""P08 weather fills itself in (owner 2026-12-23: P08 "should automatically be filled in").

Every workout that reaches an athlete's Atlas with a start time (a connected app or an uploaded app export) is queued
here. For each day the Atlas looks up the weather of that hour (environment.weather_at: MET Norway, Meteostat, NASA
POWER) and puts the day on the athlete's P08 shelf, where the coach's Import files it like a day typed on the form.

Where: the TRAINING CITY, set once per team, or per athlete when it differs. GPS is not used: the start point of a run
can be someone's home, and most apps only list the workout, without its position. What follows from that:
- no training city set: the workouts wait, nothing is guessed;
- the app's own UTC offset does not match the training city at that moment: the athlete was elsewhere, so the day is
  left for the coach or athlete ("away"). A trip within the same UTC offset cannot be seen this way.
When: the workout's start time. A workout without a clock time is not looked up. Indoor workouts (treadmill, trainer,
rowing machine, pool) are left out: the weather outside is not what the athlete trained in (owner 2027-01-01: "if it was
indoor, then there should be no weather").
Intervals.icu marks every run or ride without GPS as indoor, so for a workout without GPS the watch's own file decides
(recheck): treadmill = left out, street or trail = filled in. A file that says neither (a plain "Run") while Intervals.icu
says indoor stays "unclear" and is left out, until the athlete unticks Indoor there.
One P08 day per date: the longest outdoor workout. A P08 day the athlete or coach entered always wins.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import re
import threading
from uuid import uuid4
from zoneinfo import ZoneInfo

from .. import environment, places
from ..adapter_base import AdapterInputError
from .base import ConnectorError, RateLimited

KEY = 'P08/conditions'
SOURCE = 'Weather (automatic)'            # athlete_inbox.source of an automatic day
KEEP_DAYS = 28                            # training days taken from one batch (as the food-app files)
RETRY_H = 3                               # station records can arrive hours later
GIVE_UP_H = 5 * 24                        # after this, a day without any weather record is left to a person
SETTLE_H = 72                             # a forecast or model value is checked again for this long, then kept
INDOOR = re.compile(r'TREADMILL|INDOOR|VIRTUAL|SPIN|TRAINER|LAP_?\s?SWIM|POOL|ERG\b|ROWER|\bDYNAMIC\b|\bSLIDES\b')


def is_indoor(*labels) -> bool:
    return any(INDOOR.search(str(x or '').upper().replace('-', '_')) for x in labels)


def when(s: dict, tz: str) -> tuple[dt.datetime | None, str]:
    """The workout's start on the clock of the training city -> (local start, reason when there is none).

    s: start_utc (ISO, from the app), utc_offset_min (the athlete's own offset, only when the app gave it), date +
    start_local (the clock time as the app shows it)."""
    zone = ZoneInfo(tz)
    local = None
    if s.get('date') and s.get('start_local'):
        try:
            local = dt.datetime.fromisoformat(f'{s["date"]}T{s["start_local"]}')
        except ValueError:
            local = None
    off = s.get('utc_offset_min')
    utc = None
    if s.get('start_utc'):
        try:
            utc = dt.datetime.fromisoformat(str(s['start_utc']).replace('Z', '+00:00'))
            utc = utc.replace(tzinfo=dt.timezone.utc) if utc.tzinfo is None else utc.astimezone(dt.timezone.utc)
        except ValueError:
            utc = None
    if utc is None and local is not None and off is not None:
        utc = (local - dt.timedelta(minutes=off)).replace(tzinfo=dt.timezone.utc)
    if utc is not None:
        there = utc.astimezone(zone)
        if off is not None and abs(there.utcoffset().total_seconds() / 60 - off) >= 30:
            return None, 'away'
        return there.replace(tzinfo=None), ''
    return (local, '') if local is not None else (None, 'no time')


def session_of(item) -> dict:
    s = item.summary
    return {'date': item.date, 'start_local': s.get('start_local'), 'start_utc': s.get('start_utc'),
            'utc_offset_min': s.get('utc_offset_min'), 'sport': s.get('sport'), 'time_s': s.get('time_s'),
            'indoor': bool(s.get('indoor')) or is_indoor(s.get('source_sport')), 'synthetic': bool(item.synthetic),
            'check': bool(s.get('check_file')) and not is_indoor(s.get('source_sport'))}


def state_of(s: dict) -> str:
    """s: session_of(), with `file` once the watch's own file was read ('indoor', 'outdoor' or '')."""
    if s.get('check'):
        if 'file' not in s:
            return 'checking'
        return {'indoor': 'indoor', 'outdoor': 'waiting'}.get(s['file'], 'unclear' if s['indoor'] else 'waiting')
    return 'indoor' if s['indoor'] else 'waiting'


def entry(day: str, start: dt.datetime, place: dict, w: dict, synthetic: bool) -> tuple[dict, str, str]:
    """-> (P08 entry, protocol, label), the same entry the coach's form and the athlete's form write."""
    lab = places.label(place)
    weather = {k: w.get(k) for k in ('temp_c', 'rh_pct', 'wind_ms', 'precip_mm', 'cloud_pct', 'source', 'kind',
                                     'forecast_time', 'fetched_at', 'station')}
    weather['session_time'] = start.strftime('%H:%M')
    label = f'{lab.split(",")[0]} {day} · {w["temp_c"]:g} °C {w["rh_pct"]:g} % (automatic)'
    return ({'date': day, 'setting': 'outdoor', 'place_id': str(place['geonameid']), 'place': lab, 'place_from': 'training_city',
             'weather': weather, 'flight': None, 'jet_lag_rating': None, 'synthetic': synthetic},
            'conditions_outdoor', ('SYNTHETIC ' if synthetic else '') + label)


SCHEMA = '''
CREATE TABLE IF NOT EXISTS weather_team_place (
  team_id TEXT PRIMARY KEY, place_id TEXT NOT NULL, label TEXT NOT NULL, set_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS weather_athlete_place (
  athlete_id TEXT PRIMARY KEY, place_id TEXT NOT NULL, label TEXT NOT NULL, set_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS weather_sessions (
  athlete_id TEXT NOT NULL, item_id TEXT NOT NULL, record TEXT NOT NULL, state TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0,
  next_at TEXT, at TEXT NOT NULL, PRIMARY KEY(athlete_id, item_id));
CREATE TABLE IF NOT EXISTS weather_days (
  athlete_id TEXT NOT NULL, date TEXT NOT NULL, digest TEXT NOT NULL, role TEXT NOT NULL, iid TEXT, time_s REAL NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY(athlete_id, date));
'''


class AutoWeather:
    """state of a queued workout: waiting (not looked up yet, or will be again), done, indoor, no time, away, not found,
    checking (the watch's file was not read yet), unclear (no GPS, and the file does not say indoors or outdoors)."""

    def __init__(self, *, database, lock, now, utc, seal, open_, keep_file, part, baselines, background, release):
        self.release = release                                   # release(aid, inbox id): autofile.py takes its own copy of a day back
        self.database, self.lock, self.now, self.utc = database, lock, now, utc
        self.seal, self.open = seal, open_
        self.keep_file, self.part, self.baselines, self.background = keep_file, part, baselines, background
        self._guard = threading.Lock()
        self._busy: dict[str, threading.Lock] = {}
        with lock, database() as db:
            db.executescript(SCHEMA)

    # ---- where
    def place(self, db, aid) -> dict | None:
        r = db.execute('SELECT place_id, label FROM weather_athlete_place WHERE athlete_id=?', (aid,)).fetchone()
        if r:
            return {**dict(r), 'from': 'athlete'}
        r = db.execute('SELECT p.place_id, p.label FROM weather_team_place p JOIN athletes a ON a.team_id=p.team_id WHERE a.id=?', (aid,)).fetchone()
        return {**dict(r), 'from': 'team'} if r else None

    def set_place(self, table, col, key, place_id, aids) -> None:
        """table/col are this module's own names, never input. A new city applies to workouts not filled in yet."""
        with self.lock, self.database() as db:
            if place_id is None:
                db.execute(f'DELETE FROM {table} WHERE {col}=?', (key,))
            else:
                p = places.get(place_id)
                if p is None:
                    raise AdapterInputError('Pick the city from the list.')
                db.execute(f'INSERT OR REPLACE INTO {table} VALUES(?,?,?,?)', (key, str(p['geonameid']), places.label(p), self.now()))
            for aid in aids:
                db.execute("UPDATE weather_sessions SET state='waiting', tries=0, next_at=NULL WHERE athlete_id=? "
                           "AND state IN ('waiting','away','not found')", (aid,))
        for aid in aids:
            self.background(self.fill, aid, name='atlas-weather')

    def status(self, db, aid) -> dict:
        n = {r['state']: r['n'] for r in db.execute('SELECT state, COUNT(*) n FROM weather_sessions WHERE athlete_id=? GROUP BY state', (aid,))}
        days = db.execute('SELECT COUNT(*) n FROM weather_days WHERE athlete_id=?', (aid,)).fetchone()['n']
        return {'place': self.place(db, aid), 'days_filled': days, 'waiting': n.get('waiting', 0) + n.get('checking', 0), 'indoor': n.get('indoor', 0),
                'unclear': n.get('unclear', 0),
                'no_time': n.get('no time', 0), 'away': n.get('away', 0), 'not_found': n.get('not found', 0)}

    # ---- what
    def queue(self, aid, items) -> None:
        """New workouts (connectors.base.Item) for this athlete. Never raises into the sync or upload that brought them."""
        try:
            acts = [i for i in items if i.kind == 'activity']
            days = set(sorted({i.date for i in acts}, reverse=True)[:KEEP_DAYS])
            new = 0
            with self.lock, self.database() as db:
                for i in acts:
                    if i.date not in days:
                        continue
                    s = session_of(i)
                    new += db.execute('INSERT OR IGNORE INTO weather_sessions(athlete_id, item_id, record, state, at) VALUES(?,?,?,?,?)',
                                      (aid, i.id, self.seal(s, f'weather:{aid}:{i.id}'), state_of(s), self.now())).rowcount
            if new:
                self.background(self.fill, aid, name='atlas-weather')
        except Exception as exc:  # noqa: BLE001 - the weather is an extra: the workout itself must always arrive
            print(f'[atlas weather] queue: {type(exc).__name__}: {exc}', flush=True)

    def recheck(self, aid, items, ask) -> None:
        """Workouts of the last two weeks that were left out or not decided: ask(item id) reads the watch's own file, once;
        an Indoor box the athlete has changed since counts too. A file that cannot be read now is
        asked for again at the next check, and does not hold up the others."""
        with self.database() as db:
            left = {r['item_id']: dict(r) for r in db.execute("SELECT * FROM weather_sessions WHERE athlete_id=? AND state IN ('checking','indoor','unclear')", (aid,))}
        filling, problem = False, None
        try:
            for i in items:
                r = left.get(i.id)
                if r is None or i.kind != 'activity':
                    continue
                s, old = session_of(i), self.open(r['record'], f'weather:{aid}:{i.id}')
                if s['check']:
                    try:
                        s['file'] = old['file'] if 'file' in old else ask(i.id)
                    except RateLimited:
                        raise
                    except ConnectorError as exc:
                        problem = exc
                        continue
                state = state_of(s)
                if state == r['state'] and s == old:
                    continue
                with self.lock, self.database() as db:
                    db.execute('UPDATE weather_sessions SET record=?, state=?, tries=0, next_at=NULL, at=? WHERE athlete_id=? AND item_id=?',
                               (self.seal(s, f'weather:{aid}:{i.id}'), state, self.now(), aid, i.id))
                filling = filling or state == 'waiting'
        finally:
            if filling:
                self.background(self.fill, aid, name='atlas-weather')
        if problem:
            raise problem

    def fill_due(self) -> None:
        """The hourly check: workouts whose weather was not there yet."""
        with self.database() as db:
            aids = [r['athlete_id'] for r in db.execute("SELECT DISTINCT athlete_id FROM weather_sessions WHERE state='waiting' "
                                                        'AND (next_at IS NULL OR next_at<=?)', (self.utc().isoformat(),))]
        for aid in aids:
            self.fill(aid)

    def fill(self, aid) -> int:
        """Look up and file every due day of this athlete -> days filed."""
        with self._guard:
            lock = self._busy.setdefault(aid, threading.Lock())
        with lock:
            return self._fill(aid)

    def _fill(self, aid) -> int:
        now = self.utc()
        with self.database() as db:
            pl = self.place(db, aid)
            rows = [dict(r) for r in db.execute("SELECT * FROM weather_sessions WHERE athlete_id=? AND state='waiting' "
                                                'AND (next_at IS NULL OR next_at<=?)', (aid, now.isoformat()))]
        place = places.get(pl['place_id']) if pl else None
        if place is None or not rows:
            return 0
        by_day: dict[str, list] = {}
        for r in rows:
            s = self.open(r['record'], f'weather:{aid}:{r["item_id"]}')
            start, why = when(s, place['timezone'])
            if start is None:
                self._mark(aid, [r], why)
                continue
            by_day.setdefault(start.date().isoformat(), []).append((float(s.get('time_s') or 0), start, s, r))
        todo = []
        for day, xs in by_day.items():
            xs.sort(key=lambda x: (-x[0], x[1]))
            secs, start, s, _ = xs[0]
            every = [x[3] for x in xs]
            with self.database() as db:
                old = db.execute('SELECT * FROM weather_days WHERE athlete_id=? AND date=?', (aid, day)).fetchone()
                old = dict(old) if old else None
                keep = self._typed(db, aid, day) or (old and (self._settled(db, old) or old['time_s'] > secs))
            if keep:                       # a typed day, a day the coach has imported, or a longer workout already filled it
                self._mark(aid, every, 'done')
                continue
            age_h = (now - start.replace(tzinfo=ZoneInfo(place['timezone'])).astimezone(dt.timezone.utc)).total_seconds() / 3600
            try:
                w = environment.weather_at(pl['place_id'], day, start.strftime('%H:%M'))
                if w.get('temp_c') is None or w.get('rh_pct') is None:
                    raise AdapterInputError('The record has no temperature or humidity.')
            except Exception as exc:  # noqa: BLE001 - no record yet, or the service is down: tried again later
                if not isinstance(exc, AdapterInputError):
                    print(f'[atlas weather] {type(exc).__name__}: {exc}', flush=True)
                self._later(aid, every, now, give_up=age_h > GIVE_UP_H)
                continue
            todo.append((day, start, s, secs, w, every, old, w.get('kind') != 'observed' and age_h < SETTLE_H))
        return self._file(aid, place, sorted(todo, key=lambda x: x[0]), now)

    def _file(self, aid, place, todo, now) -> int:
        """Roles as for the food-app days: baselines until the asked number is there, then the newest day is the test."""
        with self.database() as db:
            prior = [dict(r) for r in db.execute('SELECT * FROM weather_days WHERE athlete_id=?', (aid,))]
        have, newest = sum(r['role'] == 'baseline' for r in prior), max((r['date'] for r in prior), default='')
        need, new_n, k, sent = self.baselines(aid), sum(x[6] is None for x in todo), 0, 0
        for day, start, s, secs, w, rows, old, again in todo:
            if old:
                role = old['role']
            else:
                k += 1
                role = 'testing' if k == new_n and have + k - 1 >= need and day > newest else 'baseline'
            doc, protocol, label = entry(day, start, place, w, s['synthetic'])
            sig = {**doc, 'weather': {a: b for a, b in doc['weather'].items() if a != 'fetched_at'}}
            digest = hashlib.sha256(json.dumps(sig, sort_keys=True).encode()).hexdigest()[:16]
            if not (old and old['digest'] == digest):
                if old and old['iid']:
                    with self.lock, self.database() as db:       # the coach may have imported it during the lookup
                        gone = db.execute('UPDATE athlete_inbox SET deleted_at=? WHERE id=? AND imported_at IS NULL', (self.now(), old['iid'])).rowcount
                    if not gone:
                        self._mark(aid, rows, 'done')
                        continue
                body = {'atlas_entry': 'p08.conditions/1', **doc, 'atlas_form': {'protocol': protocol, 'label': label[:120], 'via': 'auto_weather'}}
                res = self.keep_file(aid, self.part(), io.BytesIO(json.dumps(body, indent=1).encode()),
                                     f'conditions_entry_{day.replace("-", "")}.json', {'id': str(uuid4()), 'role': role, 'date': day}, SOURCE)
                with self.lock, self.database() as db:
                    db.execute('INSERT OR REPLACE INTO weather_days VALUES(?,?,?,?,?,?,?)', (aid, day, digest, role, res['iid'], secs, self.now()))
                sent += 1
            if again:
                self._later(aid, rows, now)
            else:
                self._mark(aid, rows, 'done')
        return sent

    # ---- helpers
    @staticmethod
    def _typed(db, aid, day) -> bool:
        """The athlete's form or the coach already gave this day."""
        return bool(db.execute("SELECT 1 FROM athlete_inbox WHERE athlete_id=? AND pipeline_id='P08' AND module_id='conditions' AND trial_date=? "
                               'AND deleted_at IS NULL AND (source IS NULL OR source<>?)', (aid, day, SOURCE)).fetchone()
                    or db.execute("SELECT 1 FROM atlas_shelves WHERE athlete_id=? AND pipeline_id='P08' AND module_id='conditions' "
                                  'AND measurement_date=?', (aid, day)).fetchone())

    @staticmethod
    def _settled(db, old) -> bool:
        """Imported by the coach, or removed by hand: an automatic day is then never written again."""
        r = db.execute('SELECT imported_at, deleted_at FROM athlete_inbox WHERE id=?', (old['iid'],)).fetchone()
        return r is None or bool(r['imported_at'] or r['deleted_at'])

    def _mark(self, aid, rows, state) -> None:
        with self.lock, self.database() as db:
            db.executemany('UPDATE weather_sessions SET state=?, next_at=NULL, at=? WHERE athlete_id=? AND item_id=?',
                           [(state, self.now(), aid, r['item_id']) for r in rows])

    def _later(self, aid, rows, now, give_up=False) -> None:
        nxt = (now + dt.timedelta(hours=RETRY_H)).isoformat()
        with self.lock, self.database() as db:
            for r in rows:
                done = give_up and r['tries'] >= 2       # an old workout still gets three tries, in case the service was down
                db.execute('UPDATE weather_sessions SET state=?, tries=tries+1, next_at=? WHERE athlete_id=? AND item_id=?',
                           ('not found' if done else 'waiting', None if done else nxt, aid, r['item_id']))

    def typed_day(self, aid, day) -> None:
        """The athlete sent their own P08 day: the automatic one for that date, if no coach imported it, gives way."""
        with self.database() as db:
            old = [r[0] for r in db.execute("SELECT id FROM athlete_inbox WHERE athlete_id=? AND pipeline_id='P08' AND module_id='conditions' "
                                            'AND trial_date=? AND source=? AND imported_at IS NOT NULL AND deleted_at IS NULL', (aid, day, SOURCE))]
        for iid in old:
            self.release(aid, iid)
        with self.lock, self.database() as db:
            db.execute("UPDATE athlete_inbox SET deleted_at=? WHERE athlete_id=? AND pipeline_id='P08' AND module_id='conditions' "
                       'AND trial_date=? AND source=? AND imported_at IS NULL AND deleted_at IS NULL', (self.now(), aid, day, SOURCE))

    def complete(self, aid, doc: dict, inbox_dir) -> dict:
        """A form day with only a jet-lag rating or a flight takes the weather already found for that date. With a
        flight, only when it landed in the training city: otherwise the athlete trained somewhere else."""
        if (doc.get('weather') or {}).get('temp_c') is not None or doc.get('place_id') or doc.get('setting') == 'indoor':
            return doc
        with self.database() as db:
            r = db.execute('SELECT id, stored_name FROM athlete_inbox WHERE athlete_id=? AND source=? AND trial_date=? '
                           'AND deleted_at IS NULL ORDER BY received_at DESC', (aid, SOURCE, doc['date'])).fetchone()
        path = inbox_dir / r['id'] / r['stored_name'] if r else None
        if path is None or not path.is_file():
            return doc
        auto = json.loads(path.read_text(encoding='utf-8'))
        if doc.get('flight') and str(doc['flight'].get('to_id')) != auto['place_id']:
            return doc
        return {**doc, **{k: auto[k] for k in ('place_id', 'place', 'place_from', 'weather')}}
