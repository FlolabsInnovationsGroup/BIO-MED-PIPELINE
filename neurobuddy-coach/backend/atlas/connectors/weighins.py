"""Body fat scales file themselves (owner 2026-12-23): "automatically track the body fat scale if the athlete has
access to it".

A weigh-in with a body fat reading that arrives from a connected account (Garmin Index, Withings, or the wellness page of
Intervals.icu) becomes one P07 weigh-in day on the athlete's shelf, where the coach's Import files it like a day typed on
the form. An athlete without such a scale sees no change: a weigh-in without body fat waits as before, for the coach's
food day.

One weigh-in per date: the earliest reading of the day that has body fat (mornings are the comparable ones; the P07
guidance is to weigh at the same time of day, before eating). A scale's own account (Garmin, Withings) wins over
Intervals.icu, which only passes the reading on, so one step on the scale is never two days.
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
KEEP_DAYS = 14                            # newest days of a first check, as the food-app days
WEIGHT_RANGE, FAT_RANGE = (25, 250), (2, 60)      # the P07 form's own limits

SCHEMA = '''
CREATE TABLE IF NOT EXISTS weighin_days (
  athlete_id TEXT NOT NULL, date TEXT NOT NULL, source TEXT NOT NULL, digest TEXT NOT NULL, role TEXT NOT NULL,
  iid TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(athlete_id, date));
'''


def has_fat(item) -> bool:
    s = item.summary
    kg, fat = s.get('body_mass_kg'), s.get('body_fat_pct')
    return (item.kind == 'weight' and isinstance(kg, (int, float)) and WEIGHT_RANGE[0] <= kg <= WEIGHT_RANGE[1]
            and isinstance(fat, (int, float)) and FAT_RANGE[0] <= fat <= FAT_RANGE[1])


def pick(items) -> dict:
    """{date: the earliest weigh-in of that date with a body fat reading}."""
    out = {}
    for i in items:
        if has_fat(i) and (i.date not in out or (i.summary.get('time_local') or '99') < (out[i.date].summary.get('time_local') or '99')):
            out[i.date] = i
    return out


def protocol(source: str) -> str:
    return f'weigh_in_{source}'[:40]


def entry(item, provider) -> tuple[dict, str]:
    """-> (P07 entry without foods, label)."""
    s = item.summary
    method = s.get('body_fat_method') if s.get('body_fat_method') in BF_METHODS else 'other'
    doc = {'atlas_entry': 'p07.intake/1', 'date': item.date, 'body_mass_kg': s['body_mass_kg'], 'body_fat_pct': s['body_fat_pct'],
           'body_fat_method': method, 'day_type': 'not_given', 'foods': [],
           'weigh_in': {'route': provider.id, 'route_name': provider.name, 'device': s.get('device') or provider.name,
                        'time_local': s.get('time_local')},
           'source': {'provider': provider.id, 'provider_name': provider.name, 'item_id': item.id, 'device': s.get('device'),
                      'ai_allowed': bool(provider.ai_allowed)},
           'synthetic': bool(item.synthetic)}
    label = f'{provider.name} weigh-in {item.date} · {s["body_mass_kg"]:g} kg · {s["body_fat_pct"]:g} % fat'
    return doc, ('SYNTHETIC ' if item.synthetic else '') + label + ('' if provider.ai_allowed else ' · no AI')


class WeighIns:
    def __init__(self, *, database, lock, now, keep_file, part, baselines, release):
        self.release = release                                   # release(aid, inbox id): autofile.py takes its own copy of a day back
        self.database, self.lock, self.now = database, lock, now
        self.keep_file, self.part, self.baselines = keep_file, part, baselines
        with lock, database() as db:
            db.executescript(SCHEMA)

    def _own_scale(self, db, aid) -> bool:
        """A connected scale account already files this athlete's readings."""
        marks = ','.join('?' * len(RELAYS))
        return bool(db.execute('SELECT 1 FROM weighin_days d JOIN connector_accounts a ON a.athlete_id=d.athlete_id AND a.provider=d.source '
                               f"WHERE d.athlete_id=? AND a.status='connected' AND d.source NOT IN ({marks})", (aid, *RELAYS)).fetchone())

    def file(self, aid, provider, items) -> tuple[int, set[str]]:
        """-> (days filed or updated, ids of the weigh-ins dealt with here, which then need no food day)."""
        days = pick(items)
        with self.database() as db:
            prior = {r['date']: dict(r) for r in db.execute('SELECT * FROM weighin_days WHERE athlete_id=?', (aid,))}
            relayed = provider.id in RELAYS and self._own_scale(db, aid)
        if relayed:                       # the scale's own account has them; nothing here waits for the coach
            return 0, {i.id for i in items if has_fat(i)}
        mine = [r for r in prior.values() if r['source'] == provider.id]
        if not mine:
            days = dict(sorted(days.items())[-KEEP_DAYS:])
        taken = {i.id for i in items if has_fat(i) and i.date in days}
        todo = []
        for date, item in sorted(days.items()):
            doc, label = entry(item, provider)
            digest = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:20]
            old = prior.get(date)
            if old and (old['digest'] == digest or (old['source'] != provider.id and old['source'] not in RELAYS)):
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
            if old:                       # corrected in the app, or the scale's own account now has this date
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
                db.execute('INSERT OR REPLACE INTO weighin_days VALUES(?,?,?,?,?,?,?)', (aid, date, provider.id, digest, role, res['iid'], self.now()))
            sent += 1
        return sent, taken

    def _one_test(self, aid, source) -> None:
        with self.lock, self.database() as db:
            for r in db.execute("SELECT date, iid FROM weighin_days WHERE athlete_id=? AND source=? AND role='testing'", (aid, source)).fetchall():
                if db.execute("UPDATE athlete_inbox SET role='baseline' WHERE id=? AND imported_at IS NULL AND deleted_at IS NULL", (r['iid'],)).rowcount:
                    db.execute("UPDATE weighin_days SET role='baseline' WHERE athlete_id=? AND date=?", (aid, r['date']))
