"""P08 weather fills itself in (owner 2026-12-23: P08 "should automatically be filled in").

Every workout that reaches an athlete's Atlas with a start time (a connected app or an uploaded app export) is queued
here. For each day the Atlas looks up the weather of that hour (environment.weather_at: MET Norway, Meteostat, NASA
POWER) and puts the day on the athlete's P08 shelf, where the coach's Import files it like a day typed on the form.

Where: the TRAINING CITY, set once per team, or per athlete when it differs. GPS is not used: the start point of a run
can be someone's home, and most apps only list the workout, without its position. What follows from that:
- no training city set: the workouts wait, nothing is guessed;
- the app's own UTC offset does not match the training city at that moment: the athlete was elsewhere, so the day is
  left for the coach or athlete ("away"). A trip within the same UTC offset cannot be seen this way.
When: the workout's start time. A workout without a clock time is not looked up.
Indoors (owner 2027-01-01, "the weather pipeline should be filled automatically"): a treadmill, trainer, rowing machine, pool or
gym workout also gives its day. It is an INDOOR day: the values are the weather outside, the report says so, and indoor days are
only compared with indoor days. Intervals.icu also marks a run or ride as indoor when it has no GPS track.
One P08 day per date: the longest outdoor workout, else the longest indoor one. A day the athlete or coach entered always wins.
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

KEY = 'P08/conditions'
SOURCE = 'Weather (automatic)'            # athlete_inbox.source of an automatic day
KEEP_DAYS = 28                            # training days taken from one batch (as the food-app files)
RETRY_H = 3                               # station records can arrive hours later
GIVE_UP_H = 5 * 24                        # after this, a day without any weather record is left to a person
SETTLE_H = 72                             # a forecast or model value is checked again for this long, then kept
INDOOR = re.compile(r'TREADMILL|INDOOR|VIRTUAL|SPIN|TRAINER|LAP_?\s?SWIM|POOL|ERG\b|ROWER|\bDYNAMIC\b|\bSLIDES\b')
GYM = re.compile(r'WEIGHT|STRENGTH|^WORKOUT$|CARDIO|CROSSFIT|HIGH_?INTENSITY|PILATES|YOGA|ELLIPTICAL|STAIR')     # no place given: taken as indoors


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
            'source_sport': s.get('source_sport'), 'indoor': bool(s.get('indoor')) or is_indoor(s.get('source_sport')), 'synthetic': bool(item.synthetic)}


def indoors(s: dict) -> bool:
    return bool(s.get('indoor')) or (not s.get('sport') and bool(GYM.search(str(s.get('source_sport') or '').upper().replace('-', '_'))))


def entry(day: str, start: dt.datetime, place: dict, w: dict, synthetic: bool, indoor: bool = False) -> tuple[dict, str, str]:
    """-> (P08 entry, protocol, label), the same entry the coach's form and the athlete's form write."""
    lab = places.label(place)
    weather = {k: w.get(k) for k in ('temp_c', 'rh_pct', 'wind_ms', 'precip_mm', 'cloud_pct', 'source', 'kind',
                                     'forecast_time', 'fetched_at', 'station')}
    weather['session_time'] = start.strftime('%H:%M')
    label = f'{lab.split(",")[0]} {day} · {w["temp_c"]:g} °C {w["rh_pct"]:g} % {"outside, trained indoors " if indoor else ""}(automatic)'
    return ({'date': day, 'setting': 'indoor' if indoor else 'outdoor', 'place_id': str(place['geonameid']), 'place': lab, 'place_from': 'training_city',
             'weather': weather, 'flight': None, 'jet_lag_rating': None, 'synthetic': synthetic},
            'conditions_indoor' if indoor else 'conditions_outdoor', ('SYNTHETIC ' if synthetic else '') + label)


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
  indoor INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(athlete_id, date));
'''


class AutoWeather:
    """state of a queued workout: waiting (not looked up yet, or will be again), done, no time, away, not found."""

    def __init__(self, *, database, lock, now, utc, seal, open_, keep_file, part, baselines, background, release):
        self.release = release                                   # release(aid, inbox id): autofile.py takes its own copy of a day back
        self.database, self.lock, self.now, self.utc = database, lock, now, utc
        self.seal, self.open = seal, open_
        self.keep_file, self.part, self.baselines, self.background = keep_file, part, baselines, background
        self._guard = threading.Lock()
        self._busy: dict[str, threading.Lock] = {}
        with lock, database() as db:
            db.executescript(SCHEMA)
            if 'indoor' not in {r[1] for r in db.execute('PRAGMA table_info(weather_days)')}:
                db.execute('ALTER TABLE weather_days ADD COLUMN indoor INTEGER NOT NULL DEFAULT 0')
            db.execute("UPDATE weather_sessions SET state='waiting', tries=0, next_at=NULL WHERE state='indoor'")     # left out before 2027-01-01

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
        d = db.execute('SELECT COUNT(*) n, COALESCE(SUM(indoor), 0) indoor FROM weather_days WHERE athlete_id=?', (aid,)).fetchone()
        return {'place': self.place(db, aid), 'days_filled': d['n'], 'waiting': n.get('waiting', 0), 'indoor': d['indoor'],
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
                                      (aid, i.id, self.seal(s, f'weather:{aid}:{i.id}'), 'waiting', self.now())).rowcount
            if new:
                self.background(self.fill, aid, name='atlas-weather')
        except Exception as exc:  # noqa: BLE001 - the weather is an extra: the workout itself must always arrive
            print(f'[atlas weather] queue: {type(exc).__name__}: {exc}', flush=True)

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
            xs.sort(key=lambda x: (indoors(x[2]), -x[0], x[1]))
            secs, start, s, _ = xs[0]
            every, inside = [x[3] for x in xs], indoors(s)
            with self.database() as db:
                old = db.execute('SELECT * FROM weather_days WHERE athlete_id=? AND date=?', (aid, day)).fetchone()
                old = dict(old) if old else None
                swap = self._outside_now(db, aid, day, old, inside)
                keep = not swap and (self._typed(db, aid, day) or (old and (self._settled(db, old) or inside > old['indoor'] or old['time_s'] > secs)))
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
            if swap and (not self._take_back(aid, old) or self._on_file(aid, day)):
                self._mark(aid, every, 'done')
                continue
            todo.append((day, start, s, secs, w, every, old, w.get('kind') != 'observed' and age_h < SETTLE_H, inside))
        return self._file(aid, place, sorted(todo, key=lambda x: x[0]), now)

    def _file(self, aid, place, todo, now) -> int:
        """Roles as for the food-app days: baselines until the asked number is there, then the newest day is the test.
        Counted apart for outdoor and indoor days, because they are never compared with each other."""
        with self.database() as db:
            prior = [dict(r) for r in db.execute('SELECT * FROM weather_days WHERE athlete_id=?', (aid,))]
        need, sent, k = self.baselines(aid), 0, {True: 0, False: 0}
        new = lambda old, inside: old is None or bool(old['indoor']) != inside  # noqa: E731
        have = {i: sum(r['role'] == 'baseline' and bool(r['indoor']) == i for r in prior) for i in k}
        newest = {i: max((r['date'] for r in prior if bool(r['indoor']) == i), default='') for i in k}
        total = {i: sum(x[8] == i and new(x[6], i) for x in todo) for i in k}
        for day, start, s, secs, w, rows, old, again, inside in todo:
            if new(old, inside):
                k[inside] += 1
                role = 'testing' if k[inside] == total[inside] and have[inside] + k[inside] - 1 >= need and day > newest[inside] else 'baseline'
            else:
                role = old['role']
            doc, protocol, label = entry(day, start, place, w, s['synthetic'], inside)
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
                    db.execute('INSERT OR REPLACE INTO weather_days(athlete_id, date, digest, role, iid, time_s, at, indoor) VALUES(?,?,?,?,?,?,?,?)',
                               (aid, day, digest, role, res['iid'], secs, self.now(), int(inside)))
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
    def _outside_now(db, aid, day, old, inside) -> bool:
        """An indoor day went in first and an outdoor workout of that date is here now: it takes the day over. Not when the
        day was removed by hand, or when a person gave this day themselves."""
        if not old or not old['indoor'] or inside:
            return False
        r = db.execute('SELECT deleted_at FROM athlete_inbox WHERE id=?', (old['iid'],)).fetchone()
        return r is not None and not r['deleted_at'] and not db.execute(
            "SELECT 1 FROM athlete_inbox WHERE athlete_id=? AND pipeline_id='P08' AND module_id='conditions' AND trial_date=? "
            'AND deleted_at IS NULL AND (source IS NULL OR source<>?)', (aid, day, SOURCE)).fetchone()

    def _on_file(self, aid, day) -> bool:
        with self.database() as db:
            return self._typed(db, aid, day)

    def _take_back(self, aid, old) -> bool:
        with self.database() as db:
            r = db.execute('SELECT imported_at FROM athlete_inbox WHERE id=?', (old['iid'],)).fetchone()
        return r is not None and (not r['imported_at'] or self.release(aid, old['iid']))      # what a person filed stays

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
