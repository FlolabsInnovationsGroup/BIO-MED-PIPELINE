"""Weigh-ins file themselves: with body fat (owner 2026-12-23: "automatically track the body fat scale if the athlete has
access to it") and without it (owner 2027-01-01).

A weigh-in that arrives from a connected account (Garmin, Withings, Polar, or the wellness page of Intervals.icu) becomes
one P07 weigh-in day on the athlete's shelf, filed like a day typed on the form. Without body fat it is a weight alone: no
body fat is filled in.

One weigh-in per date: the earliest reading of the day that has body fat, else the earliest weight (mornings are the
comparable ones; the P07 guidance is to weigh at the same time of day, before eating). A reading with body fat wins over
one without; after that a scale's own account (Garmin, Withings) wins over Intervals.icu, which only passes the reading on,
and both win over the weight typed in a Polar profile. So one step on the scale is never two days.
Scales differ from each other by several points of body fat, so the protocol carries the source and a day is only
compared with earlier days from the same source.
Roles as for the food-app days: baselines until the asked number is there, then the newest day is the test. When a newer
day arrives before the coach imported the last test, that one becomes a baseline: one test per round.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
from uuid import uuid4

from ..nutrition import BF_METHODS

KEY = 'P07/intake'
SUFFIX = ' weigh-in'                      # athlete_inbox.source of an automatic weigh-in: "<app> weigh-in"
RELAYS = ('intervals',)                   # pass on a reading another service took
PROFILES = ('polar',)                     # a weight typed in a profile, not a scale
KEEP_DAYS = 14                            # newest days of a first check, as the food-app days
WEIGHT_RANGE, FAT_RANGE = (25, 250), (2, 60)      # the P07 form's own limits

SCHEMA = '''
CREATE TABLE IF NOT EXISTS weighin_days (
  athlete_id TEXT NOT NULL, date TEXT NOT NULL, source TEXT NOT NULL, digest TEXT NOT NULL, role TEXT NOT NULL,
  iid TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(athlete_id, date));
'''


def has_weight(item) -> bool:
    kg = item.summary.get('body_mass_kg')
    return item.kind == 'weight' and isinstance(kg, (int, float)) and WEIGHT_RANGE[0] <= kg <= WEIGHT_RANGE[1]


def has_fat(item) -> bool:
    fat = item.summary.get('body_fat_pct')
    return has_weight(item) and isinstance(fat, (int, float)) and FAT_RANGE[0] <= fat <= FAT_RANGE[1]


def pick(items) -> dict:
    """{date: the earliest weigh-in of that date with a body fat reading, else the earliest weight}."""
    out, rank = {}, lambda i: (not has_fat(i), i.summary.get('time_local') or '99')
    for i in items:
        if has_weight(i) and (i.date not in out or rank(i) < rank(out[i.date])):
            out[i.date] = i
    return out


def newest_days(items) -> list:
    """Those of the newest KEEP_DAYS dates: an old list is not poured into P07 at once."""
    dates = sorted({i.date for i in items})[-KEEP_DAYS:]
    return [i for i in items if i.date in dates]


def strength(fat, source) -> tuple:
    """Which of two accounts' readings of one date is kept: the higher one."""
    return bool(fat), 0 if source in PROFILES else 1 if source in RELAYS else 2


def protocol(source: str) -> str:
    return f'weigh_in_{source}'[:40]


def entry(item, provider) -> tuple[dict, str]:
    """-> (P07 entry without foods, label)."""
    s = item.summary
    fat = s['body_fat_pct'] if has_fat(item) else None
    method = None if fat is None else s.get('body_fat_method') if s.get('body_fat_method') in BF_METHODS else 'other'
    doc = {'atlas_entry': 'p07.intake/1', 'date': item.date, 'body_mass_kg': s['body_mass_kg'], 'body_fat_pct': fat,
           'body_fat_method': method, 'day_type': 'not_given', 'foods': [],
           'weigh_in': {'route': provider.id, 'route_name': provider.name, 'device': s.get('device') or provider.name,
                        'time_local': s.get('time_local')},
           'source': {'provider': provider.id, 'provider_name': provider.name, 'item_id': item.id, 'device': s.get('device'),
                      'ai_allowed': bool(provider.ai_allowed)},
           'synthetic': bool(item.synthetic)}
    label = f'{provider.name} weigh-in {item.date} · {s["body_mass_kg"]:g} kg' + (f' · {fat:g} % fat' if fat is not None else '')
    return doc, ('SYNTHETIC ' if item.synthetic else '') + label + ('' if provider.ai_allowed else ' · no AI')


class WeighIns:
    def __init__(self, *, database, lock, now, keep_file, part, baselines, release):
        self.release = release                                   # release(aid, inbox id): autofile.py takes its own copy of a day back
        self.database, self.lock, self.now = database, lock, now
        self.keep_file, self.part, self.baselines = keep_file, part, baselines
        with lock, database() as db:
            db.executescript(SCHEMA)
            if 'fat' not in {r['name'] for r in db.execute('PRAGMA table_info(weighin_days)')}:      # before 2027-01-01 every day had body fat
                db.execute('ALTER TABLE weighin_days ADD COLUMN fat INTEGER NOT NULL DEFAULT 1')

    def _own_scale(self, db, aid) -> set[bool]:
        """A connected scale account already files this athlete's readings: {True} with body fat, {False} without, both or neither."""
        other = (*RELAYS, *PROFILES)
        return {bool(r[0]) for r in db.execute('SELECT DISTINCT d.fat FROM weighin_days d JOIN connector_accounts a ON a.athlete_id=d.athlete_id AND a.provider=d.source '
                                               f"WHERE d.athlete_id=? AND a.status='connected' AND d.source NOT IN ({','.join('?' * len(other))})", (aid, *other))}

    def file(self, aid, provider, items, listed=()) -> tuple[int, set[str]]:
        """listed: weigh-ins that came earlier and still wait in the list (a weight alone did, before 2027-01-01).
        -> (days filed or updated, ids of the weigh-ins dealt with here, which then need no food day)."""
        done = set()
        with self.database() as db:
            own = self._own_scale(db, aid) if provider.id in RELAYS else set()
            prior = {r['date']: dict(r) for r in db.execute('SELECT * FROM weighin_days WHERE athlete_id=?', (aid,))}
        mine = [r for r in prior.values() if r['source'] == provider.id]
        first = min((r['date'] for r in mine), default='')               # what the first check left in the list stays there
        items = [*items, *newest_days([i for i in listed if i.date >= first])]
        if own:                           # the scale's own account has these; nothing here waits for the coach
            done = {i.id for i in items if has_weight(i) and (True in own or not has_fat(i))}
        items = [i for i in items if has_weight(i) and i.id not in done]
        days = pick(items)
        if not mine:
            days = dict(sorted(days.items())[-KEEP_DAYS:])
        taken = done | {i.id for i in items if i.date in days}
        todo = []
        for date, item in sorted(days.items()):
            doc, label = entry(item, provider)
            digest = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:20]
            old = prior.get(date)
            new, was = strength(has_fat(item), provider.id), old and strength(old['fat'], old['source'])
            if old and (old['digest'] == digest or new < was or (new == was and old['source'] != provider.id)):
                continue
            todo.append((date, doc, label, digest, old))
        have = sum(r['role'] == 'baseline' for r in mine)
        newest = max((r['date'] for r in mine), default='')
        need, new_n, k, sent = self.baselines(aid), sum(x[4] is None or x[4]['source'] != provider.id for x in todo), 0, 0
        for date, doc, label, digest, old in todo:
            if old and old['source'] == provider.id:
                role = old['role']
            else:
                k += 1
                role = 'testing' if k == new_n and have + k - 1 >= need and date > newest else 'baseline'
            if old:                       # corrected in the app, or a better reading of this date
                self.release(aid, old['iid'])
                with self.lock, self.database() as db:
                    gone = db.execute('UPDATE athlete_inbox SET deleted_at=? WHERE id=? AND imported_at IS NULL AND deleted_at IS NULL',
                                      (self.now(), old['iid'])).rowcount
                if not gone:              # the coach imported or removed it: that decision stays
                    continue
            if role == 'testing':
                self._one_test(aid, provider.id)
            body = {**doc, 'atlas_form': {'protocol': protocol(provider.id), 'label': label[:120], 'via': 'auto_weighin'}}
            res = self.keep_file(aid, self.part(), io.BytesIO(json.dumps(body, indent=1).encode()),
                                 f'intake_entry_{date.replace("-", "")}.json', {'id': str(uuid4()), 'role': role, 'date': date},
                                 provider.name + SUFFIX)
            with self.lock, self.database() as db:
                db.execute('INSERT OR REPLACE INTO weighin_days VALUES(?,?,?,?,?,?,?,?)', (aid, date, provider.id, digest, role, res['iid'], self.now(), int(doc['body_fat_pct'] is not None)))
            sent += 1
        return sent, taken

    def _one_test(self, aid, source) -> None:
        with self.lock, self.database() as db:
            for r in db.execute("SELECT date, iid FROM weighin_days WHERE athlete_id=? AND source=? AND role='testing'", (aid, source)).fetchall():
                if db.execute("UPDATE athlete_inbox SET role='baseline' WHERE id=? AND imported_at IS NULL AND deleted_at IS NULL", (r['iid'],)).rowcount:
                    db.execute("UPDATE weighin_days SET role='baseline' WHERE athlete_id=? AND date=?", (aid, r['date']))
