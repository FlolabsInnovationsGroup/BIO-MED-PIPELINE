"""The ingestion gateway: one door for wearable data, whatever connector brings it.

    source -> connector -> gateway: consent -> validation -> original kept -> normalization -> domain -> measurements

- Originals: what arrived is kept exactly as it arrived, encrypted, and never changed. The same bytes are kept once.
- Consent: a domain (performance, biomedical, neuro) is recorded only while the athlete allows its collection for that
  connector, and shown to a coach only while the athlete shares it. An original that also holds a domain the athlete did
  not allow is not kept.
- Measurements: the standard value and unit, with the source's own field, value and unit beside it.
- Nothing is overwritten: a corrected record replaces an older one by marking it, and the same workout from two sources
  stays twice, linked by group_id; reading picks one source per domain.
- Records that cannot be read go to quarantine with the reason.

This store is separate from the shelves: a session still becomes a baseline or testing file only when a person files it.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import io
import json
import random
import re
import shutil
from pathlib import Path
from uuid import uuid4

from .. import privacy
from . import canonical, device_registry, exports, labfiles, recordings, tables, vault
from .base import Device, Item, error_kind
from .canonical import DOMAINS, MAPPING_VERSION, METRICS, Mark, Session, Value
from .recordings import Series

CONSENT_TEXT = 'atlas-wearables/1'
FILE_CONNECTORS = ('activity_file', 'account_export', 'lab_file', 'table_file', 'garmin', 'coros', 'polar', 'wahoo')      # a file someone chose to add
TABLES = ('connector_filings', 'connector_starts', 'connector_pairs', 'connector_workouts', 'connector_syncs', 'connector_videos', 'connector_context', 'connector_marks', 'connector_measurements', 'connector_signals', 'connector_chunks', 'connector_streams', 'connector_sessions', 'connector_originals',
          'connector_devices', 'connector_quarantine', 'connector_consents', 'connector_source_order', 'connector_sync_runs',
          'connector_phones', 'connector_phone_codes', 'connector_table_files')
SAME_START_S, SAME_NIGHT_S = 90, 45 * 60
IN_DB_BYTES = 256 * 1024                      # smaller originals live sealed in the database, larger ones as sealed files

SCHEMA = '''
CREATE TABLE IF NOT EXISTS connector_originals (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, account_id TEXT,
  kind TEXT NOT NULL, name TEXT, media_type TEXT, sha256 TEXT NOT NULL, size INTEGER NOT NULL, body TEXT, received_at TEXT NOT NULL,
  via TEXT NOT NULL, domains TEXT NOT NULL, mapping_version TEXT, ai_allowed INTEGER NOT NULL, synthetic INTEGER NOT NULL,
  UNIQUE(athlete_id, connector_id, sha256));
CREATE TABLE IF NOT EXISTS connector_devices (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, device_key TEXT NOT NULL,
  identified INTEGER NOT NULL, name TEXT NOT NULL, manufacturer TEXT, model TEXT, registry_row INTEGER, first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL, UNIQUE(athlete_id, connector_id, device_key));
CREATE TABLE IF NOT EXISTS connector_sessions (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, external_id TEXT NOT NULL,
  original_id TEXT, device_id TEXT, kind TEXT NOT NULL, label TEXT, local_date TEXT NOT NULL, start_utc TEXT, start_local TEXT,
  utc_offset_min INTEGER, duration_s REAL, group_id TEXT NOT NULL, detail INTEGER NOT NULL, synthetic INTEGER NOT NULL,
  received_at TEXT NOT NULL, UNIQUE(athlete_id, connector_id, external_id));
CREATE INDEX IF NOT EXISTS ix_connector_sessions ON connector_sessions(athlete_id, kind, local_date);
CREATE TABLE IF NOT EXISTS connector_measurements (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, session_id TEXT, device_id TEXT,
  original_id TEXT, record_id TEXT NOT NULL, domain TEXT NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL, unit TEXT NOT NULL,
  source_metric TEXT NOT NULL, source_value TEXT NOT NULL, source_unit TEXT NOT NULL, measured_at TEXT, local_date TEXT NOT NULL,
  duration_ms INTEGER, quality TEXT NOT NULL, flags TEXT, mapping_version TEXT NOT NULL, meta TEXT, ai_allowed INTEGER NOT NULL,
  synthetic INTEGER NOT NULL, received_at TEXT NOT NULL, superseded_at TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS ux_connector_measurements ON connector_measurements(athlete_id, connector_id, record_id, metric)
  WHERE superseded_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_connector_measurements ON connector_measurements(athlete_id, domain, metric, local_date);
CREATE TABLE IF NOT EXISTS connector_signals (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, session_id TEXT NOT NULL,
  device_id TEXT, original_id TEXT, domain TEXT NOT NULL, metric TEXT NOT NULL, unit TEXT NOT NULL, source_metric TEXT NOT NULL,
  source_unit TEXT NOT NULL, nominal_hz REAL, samples INTEGER NOT NULL, gaps TEXT NOT NULL, note TEXT, mapping_version TEXT NOT NULL,
  ai_allowed INTEGER NOT NULL, synthetic INTEGER NOT NULL, received_at TEXT NOT NULL, superseded_at TEXT);
CREATE INDEX IF NOT EXISTS ix_connector_signals ON connector_signals(athlete_id, session_id);
CREATE TABLE IF NOT EXISTS connector_marks (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, session_id TEXT NOT NULL, original_id TEXT,
  kind TEXT NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, source TEXT NOT NULL, detail TEXT NOT NULL, mapping_version TEXT NOT NULL,
  received_at TEXT NOT NULL, superseded_at TEXT);
CREATE INDEX IF NOT EXISTS ix_connector_marks ON connector_marks(session_id);
CREATE TABLE IF NOT EXISTS connector_videos (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), session_id TEXT NOT NULL, media_type TEXT NOT NULL, sha256 TEXT NOT NULL,
  size INTEGER NOT NULL, view TEXT NOT NULL, note TEXT, fps REAL NOT NULL, frames INTEGER, width INTEGER NOT NULL, height INTEGER NOT NULL,
  duration_s REAL NOT NULL, header_utc TEXT, synthetic INTEGER NOT NULL, received_at TEXT NOT NULL, delete_after TEXT NOT NULL,
  pose_id TEXT, pose_status TEXT NOT NULL, pose TEXT, UNIQUE(athlete_id, session_id, sha256));
CREATE TABLE IF NOT EXISTS connector_syncs (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), video_id TEXT NOT NULL, session_id TEXT NOT NULL,
  events TEXT NOT NULL, result TEXT NOT NULL, note TEXT, at TEXT NOT NULL, superseded_at TEXT);
CREATE INDEX IF NOT EXISTS ix_connector_syncs ON connector_syncs(video_id, at);
CREATE TABLE IF NOT EXISTS connector_context (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), session_id TEXT NOT NULL, place TEXT NOT NULL, place_from TEXT NOT NULL,
  rows TEXT NOT NULL, notes TEXT NOT NULL, at TEXT NOT NULL, superseded_at TEXT);
CREATE TABLE IF NOT EXISTS connector_streams (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, recording_id TEXT NOT NULL,
  signal TEXT NOT NULL, unit TEXT NOT NULL, hz REAL, start_utc TEXT NOT NULL, utc_offset_min INTEGER, device_id TEXT,
  synthetic INTEGER NOT NULL, opened_at TEXT NOT NULL, last_at TEXT NOT NULL, closed_at TEXT, expected INTEGER,
  UNIQUE(athlete_id, connector_id, recording_id, signal));
CREATE TABLE IF NOT EXISTS connector_chunks (
  stream_id TEXT NOT NULL, athlete_id TEXT NOT NULL, seq INTEGER NOT NULL, start_ms REAL, samples INTEGER NOT NULL, sha256 TEXT NOT NULL,
  body TEXT NOT NULL, received_at TEXT NOT NULL, PRIMARY KEY(stream_id, seq));
CREATE TABLE IF NOT EXISTS connector_quarantine (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, original_id TEXT, name TEXT,
  sha256 TEXT, reason TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS connector_consents (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), connector_id TEXT NOT NULL, domain TEXT NOT NULL,
  purpose TEXT NOT NULL, allowed INTEGER NOT NULL, via TEXT NOT NULL, text_version TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_connector_consents ON connector_consents(athlete_id, purpose, connector_id, domain, at);
CREATE TABLE IF NOT EXISTS connector_source_order (
  athlete_id TEXT NOT NULL REFERENCES athletes(id), domain TEXT NOT NULL, connector_id TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY(athlete_id, domain));
CREATE TABLE IF NOT EXISTS connector_sync_runs (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL, connector_id TEXT NOT NULL, account_id TEXT, mode TEXT NOT NULL, started_at TEXT NOT NULL,
  finished_at TEXT, status TEXT NOT NULL, counts TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS ix_connector_sync_runs ON connector_sync_runs(athlete_id, connector_id, started_at);
CREATE TABLE IF NOT EXISTS connector_backoff (
  account_id TEXT PRIMARY KEY, failures INTEGER NOT NULL, next_try_at TEXT NOT NULL, rate_limited INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS connector_phones (
  id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), label TEXT NOT NULL, key_hash TEXT UNIQUE NOT NULL,
  paired_at TEXT NOT NULL, last_seen_at TEXT, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS connector_phone_codes (
  code_hash TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT);
'''


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def plain(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str).encode()


def find_gaps(t_ms: list[float], step_ms: float | None = None) -> list[dict]:
    """Holes in a recording: more than 1.5 times the sampling step (the median step when none is given)."""
    steps = [b - a for a, b in zip(t_ms, t_ms[1:])]
    if not steps:
        return []
    step = step_ms or sorted(steps)[len(steps) // 2]
    if step <= 0:
        return []
    return [{'after_ms': round(a, 3), 'until_ms': round(b, 3), 'missing': round((b - a) / step) - 1}
            for a, b in zip(t_ms, t_ms[1:]) if b - a > 1.5 * step]


class Gateway:
    def __init__(self, *, database, lock, now, root: Path, held=lambda db, aid: None):
        self.database, self.lock, self.now, self.held = database, lock, now, held
        self.root = Path(root) / '_connector_originals'
        self.unasked = lambda aid: []          # set by routes.py: [(id, name)] of connected apps whose workouts wait for a yes
        self.on_forget = []                    # called with (athlete, connector or None) before sessions are deleted
        with lock, database() as db:
            db.executescript(SCHEMA + tables.SCHEMA)
            db.execute("UPDATE connector_sync_runs SET status='interrupted', finished_at=? WHERE status='running'", (now(),))      # the server stopped meanwhile

    # ------------------------------------------------------------------ consent and sharing
    def set_consent(self, aid, connector, domains, purpose, allowed, via, text_version=CONSENT_TEXT):
        """Every change is a new row, so what the athlete allowed at any time stays known."""
        with self.lock, self.database() as db:
            for d in domains:
                db.execute('INSERT INTO connector_consents VALUES(?,?,?,?,?,?,?,?,?)',
                           (str(uuid4()), aid, connector, d, purpose, int(allowed), via, text_version, self.now()))

    @staticmethod
    def _latest(db, aid, connector, domain, purpose):
        r = db.execute('SELECT allowed FROM connector_consents WHERE athlete_id=? AND connector_id=? AND domain=? AND purpose=? '
                       'ORDER BY at DESC, rowid DESC LIMIT 1', (aid, connector, domain, purpose)).fetchone()
        return None if r is None else bool(r['allowed'])

    def may_collect(self, db, aid, connector, domain, by_file=False) -> bool:
        """Stopping a domain for everything ('*') always wins. A connection or a phone needs a yes; a file that someone
        chose to add needs only the absence of a no."""
        if self._latest(db, aid, '*', domain, 'collect') is False:
            return False
        got = self._latest(db, aid, connector, domain, 'collect')
        return got is not False if by_file or not privacy.athlete_form() else bool(got)

    @staticmethod
    def asked(db, aid, connector) -> bool:
        """Was this athlete ever asked whether this connection may store data here? Not when it was made by a version before this store."""
        return db.execute("SELECT 1 FROM connector_consents WHERE athlete_id=? AND connector_id=? AND purpose='collect' LIMIT 1", (aid, connector)).fetchone() is not None

    def undecided(self, aid) -> list[str]:
        """The domains this athlete never said yes or no about, for the coach."""
        with self.database() as db:
            return [d for d in DOMAINS if self._latest(db, aid, '*', d, 'share_coach') is None]

    def shared(self, aid) -> list[str]:
        """The domains this athlete shares with the coach. None until they say so: being a coach gives no access. Where nobody is
        asked (privacy.athlete_form), all but those they said no to."""
        with self.database() as db:
            if self.held(db, aid):
                return []
            said = {d: self._latest(db, aid, '*', d, 'share_coach') for d in DOMAINS}
            return [d for d in DOMAINS if said[d] or said[d] is None and not privacy.athlete_form()]

    # ------------------------------------------------------------------ originals
    def _file(self, aid, oid) -> Path:
        if not (re.fullmatch(r'[\w-]{1,64}', aid) and re.fullmatch(r'[\w-]{36}', oid)):
            raise ValueError('Unexpected id.')
        return self.root / aid / f'{oid}.sealed'

    def _write(self, aid, oid, stream) -> None:
        path = self._file(aid, oid)
        path.parent.mkdir(parents=True, exist_ok=True)
        vault.seal_file(stream, path, f'original:{oid}')

    def keep(self, aid, connector, *, data: bytes | None = None, path: Path | None = None, kind, name=None, media=None, via, domains,
             account_id=None, ai_allowed=True, synthetic=False) -> tuple[str, bool]:
        """Store one original. -> (id, new). The same bytes from the same connector are stored once."""
        if data is not None:
            sha, size = digest(data), len(data)
        else:
            h, size = hashlib.sha256(), 0
            with open(path, 'rb') as fh:
                while block := fh.read(4 * 1024 * 1024):
                    h.update(block)
                    size += len(block)
            sha = h.hexdigest()
        with self.database() as db:
            old = db.execute('SELECT id FROM connector_originals WHERE athlete_id=? AND connector_id=? AND sha256=?', (aid, connector, sha)).fetchone()
        if old:
            return old['id'], False
        oid, body = str(uuid4()), None
        if data is not None and size <= IN_DB_BYTES:
            body = vault.seal({'hex': data.hex()}, f'original:{oid}')
        elif data is not None:
            self._write(aid, oid, io.BytesIO(data))
        else:
            with open(path, 'rb') as fh:
                self._write(aid, oid, fh)
        with self.lock, self.database() as db:
            n = db.execute('INSERT OR IGNORE INTO connector_originals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (oid, aid, connector, account_id, kind, (name or '')[:200] or None, media, sha, size, body, self.now(), via,
                            json.dumps(sorted(domains)), None, int(ai_allowed), int(synthetic))).rowcount
            if not n:                                            # the same bytes arrived twice at the same moment
                self._file(aid, oid).unlink(missing_ok=True)
                return db.execute('SELECT id FROM connector_originals WHERE athlete_id=? AND connector_id=? AND sha256=?',
                                  (aid, connector, sha)).fetchone()['id'], False
        return oid, True

    def read_original(self, row) -> bytes:
        data = (bytes.fromhex(vault.open_(row['body'], f'original:{row["id"]}')['hex']) if row['body'] else
                vault.read_file(self._file(row['athlete_id'], row['id']), f'original:{row["id"]}'))
        if digest(data) != row['sha256']:
            raise ValueError('The stored original does not match its checksum.')
        return data

    def original(self, aid, oid):
        with self.database() as db:
            r = db.execute('SELECT * FROM connector_originals WHERE id=? AND athlete_id=?', (oid, aid)).fetchone()
        return dict(r) if r else None

    def quarantine(self, aid, connector, reason, *, name=None, sha=None, original_id=None):
        with self.lock, self.database() as db:
            if sha and db.execute('SELECT 1 FROM connector_quarantine WHERE athlete_id=? AND connector_id=? AND sha256=? AND reason=?',
                                  (aid, connector, sha, reason[:300])).fetchone():
                return
            db.execute('INSERT INTO connector_quarantine VALUES(?,?,?,?,?,?,?,?)',
                       (str(uuid4()), aid, connector, original_id, (name or '')[:200] or None, sha, reason[:300], self.now()))

    # ------------------------------------------------------------------ devices
    def device(self, db, aid, connector, d: Device | None) -> str | None:
        """One row per physical device. Without the maker's identifier only the name is known: `identified` stays 0, because
        two watches of the same model would look the same."""
        if d is None or not d.name:
            return None
        key = d.key or f'name:{d.name}'
        row = db.execute('SELECT id FROM connector_devices WHERE athlete_id=? AND connector_id=? AND device_key=?', (aid, connector, key)).fetchone()
        if row:
            db.execute('UPDATE connector_devices SET last_seen=? WHERE id=?', (self.now(), row['id']))
            return row['id']
        did = str(uuid4())
        db.execute('INSERT INTO connector_devices VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (did, aid, connector, key, int(bool(d.key)), d.name[:120], d.manufacturer, d.model, device_registry.match(d), self.now(), self.now()))
        return did

    # ------------------------------------------------------------------ sessions and measurements
    @staticmethod
    def _group(db, aid, s: Session, connector) -> str | None:
        """The group of an earlier session from ANOTHER source that is the same workout, night or weigh-in."""
        if s.kind == 'recording':
            return None
        for r in db.execute("SELECT * FROM connector_sessions WHERE athlete_id=? AND kind=? AND NOT (connector_id=? AND external_id=?) "
                            "AND local_date BETWEEN date(?, '-1 day') AND date(?, '+1 day')",
                            (aid, s.kind, connector, s.external_id, s.local_date, s.local_date)):
            clock = 'start_utc' if s.start_utc and r['start_utc'] else 'start_local' if s.start_local and r['start_local'] else None
            if clock:
                apart = abs((dt.datetime.fromisoformat(getattr(s, clock)) - dt.datetime.fromisoformat(r[clock])).total_seconds())
                a, b = s.duration_s, r['duration_s']
                if apart <= (SAME_NIGHT_S if s.kind == 'sleep' else SAME_START_S) and (not a or not b or abs(a - b) <= max(120, 0.1 * max(a, b))):
                    return r['group_id']
            elif s.kind in ('sleep', 'hrv') and r['connector_id'] != connector and r['local_date'] == s.local_date:
                return r['group_id']
        return None

    def record(self, aid, connector, s: Session, values: list[Value], series: list[Series], device: Device | None, *, original_id=None,
               ai_allowed=True, by_file=False, extra_devices=(), marks: list[Mark] = ()) -> dict:
        """Write one session with its values and signals. Recording the same session again changes nothing; a corrected
        value marks the older one as superseded."""
        out = {'sessions': 0, 'measurements': 0, 'signals': 0, 'rejected': 0, 'not_permitted': 0}
        files = []
        with self.lock, self.database() as db:
            ok = {d: self.may_collect(db, aid, connector, d, by_file) for d in DOMAINS}
            keep_v = [v for v in values if ok[METRICS[v.metric].domain]]
            keep_s = [x for x in series if x.values and ok[METRICS[x.metric].domain]]
            out['not_permitted'] = len(values) + len(series) - len(keep_v) - len([x for x in series if ok[METRICS[x.metric].domain]])
            if not keep_v and not keep_s:
                return out
            did = self.device(db, aid, connector, device)
            for d in extra_devices:
                self.device(db, aid, connector, d)
            old = db.execute('SELECT id, original_id FROM connector_sessions WHERE athlete_id=? AND connector_id=? AND external_id=?',
                             (aid, connector, s.external_id)).fetchone()
            sid = old['id'] if old else str(uuid4())
            if old:
                db.execute('UPDATE connector_sessions SET original_id=?, device_id=COALESCE(?, device_id), label=?, local_date=?, start_utc=?, start_local=?, '
                           'utc_offset_min=?, duration_s=?, detail=MAX(detail, ?) WHERE id=?',
                           (original_id, did, s.label, s.local_date, s.start_utc, s.start_local, s.utc_offset_min, s.duration_s, int(bool(keep_s)), sid))
            else:
                group = self._group(db, aid, s, connector) or sid
                db.execute('INSERT INTO connector_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (sid, aid, connector, s.external_id, original_id, did, s.kind, s.label, s.local_date, s.start_utc, s.start_local,
                            s.utc_offset_min, s.duration_s, group, int(bool(keep_s)), int(s.synthetic), self.now()))
                out['sessions'] = 1
            if marks and ok['performance']:
                db.execute('UPDATE connector_marks SET superseded_at=? WHERE session_id=? AND superseded_at IS NULL', (self.now(), sid))
                db.executemany('INSERT INTO connector_marks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL)',
                               [(str(uuid4()), aid, connector, sid, original_id, m.kind, m.start_ms, m.end_ms, m.source, json.dumps(m.detail), MAPPING_VERSION, self.now())
                                for m in marks])
            for v in keep_v:
                out['measurements'] += self._measure(db, aid, connector, sid, did, original_id, s.external_id, s.local_date,
                                                     v.measured_at or s.start_utc, None, v, ai_allowed, s.synthetic)
                out['rejected'] += v.quality == 'rejected'
            if keep_s:
                db.execute('UPDATE connector_signals SET superseded_at=? WHERE session_id=? AND superseded_at IS NULL', (self.now(), sid))
            for x in keep_s:
                m, gid = METRICS[x.metric], str(uuid4())
                canonical.convert(0, x.source_unit, m.unit)                 # an unknown unit stops here, before anything is stored
                gaps = find_gaps(x.t_ms, 1000 / x.hz if x.hz else None)
                files.append((gid, x))
                db.execute('INSERT INTO connector_signals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)',
                           (gid, aid, connector, sid, did, original_id, m.domain, x.metric, m.unit, x.source_metric, x.source_unit,
                            x.hz, len(x.values), json.dumps(gaps), x.note, MAPPING_VERSION, int(ai_allowed), int(s.synthetic), self.now()))
                out['signals'] += 1
                self._write(aid, gid, io.BytesIO(gzip.compress(plain({'t_ms': x.t_ms, 'values': x.values}), 5)))
        return out

    def _measure(self, db, aid, connector, sid, did, oid, record_id, local_date, at, duration_ms, v: Value, ai_allowed, synthetic) -> int:
        m = METRICS[v.metric]
        cur = db.execute('SELECT id, value, source_value, source_unit, mapping_version FROM connector_measurements WHERE athlete_id=? AND connector_id=? '
                         'AND record_id=? AND metric=? AND superseded_at IS NULL', (aid, connector, record_id, v.metric)).fetchone()
        if cur:
            if (cur['value'], cur['source_value'], cur['source_unit'], cur['mapping_version']) == (v.value, str(v.source_value), v.source_unit, MAPPING_VERSION):
                return 0
            db.execute('UPDATE connector_measurements SET superseded_at=? WHERE id=?', (self.now(), cur['id']))
        db.execute('INSERT INTO connector_measurements VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)',
                   (str(uuid4()), aid, connector, sid, did, oid, record_id, m.domain, v.metric, v.value, m.unit, v.source_metric, str(v.source_value),
                    v.source_unit, at, local_date, duration_ms, v.quality, json.dumps(v.flags) if v.flags else None, MAPPING_VERSION,
                    json.dumps(v.meta) if v.meta else None, int(ai_allowed), int(synthetic), self.now()))
        return 1

    # ------------------------------------------------------------------ what connectors hand over
    def _all_allowed(self, aid, connector, domains, by_file=False) -> bool:
        with self.database() as db:
            return all(self.may_collect(db, aid, connector, d, by_file) for d in domains)

    def take_items(self, aid, provider, account_id, items: list[Item], via='sync') -> dict:
        """Sessions a provider API or push gave. The provider's record is the original."""
        total: dict = {}
        for item in items:
            try:
                values, s = canonical.values_of(provider.id, item), canonical.session_of(provider.id, item)
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                self.quarantine(aid, provider.id, f'{item.kind} {item.date}: {exc}', name=item.id, sha=digest(plain(item.raw or item.summary)))
                total['quarantined'] = total.get('quarantined', 0) + 1
                continue
            if not values:
                total['nothing_to_record'] = total.get('nothing_to_record', 0) + 1
                continue
            domains = {METRICS[v.metric].domain for v in values}
            oid, new = None, True
            if self._all_allowed(aid, provider.id, domains):
                body = item.raw or {'listed_by_reader': item.summary}
                oid, new = self.keep(aid, provider.id, data=plain(body), kind=f'record:{item.kind}', name=item.id, media='application/json', via=via,
                                     domains=domains, account_id=account_id, ai_allowed=provider.ai_allowed, synthetic=item.synthetic)
            if not new and self._mapped(oid):
                total['duplicates'] = total.get('duplicates', 0) + 1
                continue
            got = self.record(aid, provider.id, s, values, [], provider.device_of(item), original_id=oid, ai_allowed=provider.ai_allowed)
            self._set_mapped(oid)
            for k, n in got.items():
                total[k] = total.get(k, 0) + n
        return {k: n for k, n in total.items() if n}

    def _mapped(self, oid) -> bool:
        with self.database() as db:
            r = db.execute('SELECT mapping_version FROM connector_originals WHERE id=?', (oid,)).fetchone()
        return bool(r) and r['mapping_version'] == MAPPING_VERSION

    def _set_mapped(self, oid):
        if oid:
            with self.lock, self.database() as db:
                db.execute('UPDATE connector_originals SET mapping_version=? WHERE id=?', (MAPPING_VERSION, oid))

    def take_file(self, aid, path: Path, name: str, listed: dict | None, via: str) -> dict:
        """A file someone added. `listed` is what exports.read found in it. Activity files are read in full; other exports
        (sleep, weigh-ins, wearable CSVs) give the values that reader lists."""
        total: dict = {'connectors': []}
        synthetic = 'synthetic' in name.lower()
        single = recordings.is_recording(name)
        for reader, member, data in ((r, m, d) for r in (recordings, labfiles) for m, d in r.members(path, name)):
            sha = digest(data)
            try:
                f = reader.read(data, member, synthetic)
            except (exports.ExportError, canonical.UnitError) as exc:
                self.quarantine(aid, labfiles.CONNECTOR if reader is labfiles else 'activity_file', str(exc), name=member, sha=sha)
                total['quarantined'] = total.get('quarantined', 0) + 1
                continue
            total['notes'] = [*total.get('notes', []), *f.notes][:20]
            self._take_recording(aid, member, data, f, via, total)
        rest = [i for i in (listed or {}).get('items', []) if not (i.kind == 'activity' and i.id.startswith(('fit:', 'tcx:', 'gpx:')))]
        if rest and not single:
            source = listed['source']
            connector = {'garmin_export': 'garmin', 'apple_health': 'applehealth'}.get(source, 'account_export')
            rows = [(i, canonical.values_of('', i), canonical.session_of('', i)) for i in rest]
            domains = {METRICS[v.metric].domain for _, vs, _ in rows for v in vs}
            oid, new = None, True
            if domains and self._all_allowed(aid, connector, domains, True):
                oid, new = self.keep(aid, connector, path=path, kind='file', name=name, media='application/octet-stream', via=via, domains=domains,
                                     ai_allowed=listed['ai_allowed'], synthetic=synthetic)
            if not new and self._mapped(oid):
                total['duplicates'] = total.get('duplicates', 0) + 1
            else:
                for i, vs, s in rows:
                    if vs:
                        d = Device(str(i.summary['device'])) if i.summary.get('device') else None
                        self._add(total, self.record(aid, connector, s, vs, [], d, original_id=oid, by_file=True,
                                                     ai_allowed=listed['ai_allowed'] and not i.summary.get('no_ai')))
                self._set_mapped(oid)
            total['connectors'].append(connector)
        total['connectors'] = sorted(set(total['connectors']))
        return {k: n for k, n in total.items() if n}

    @staticmethod
    def _add(total, got):
        for k, n in got.items():
            total[k] = total.get(k, 0) + n

    def _take_recording(self, aid, member, data, f: recordings.ParsedFile, via, total):
        total['connectors'].append(f.connector)
        domains = {METRICS[x.metric].domain for r in f.recordings for x in (*r.values, *r.series)}
        if not domains:
            self.quarantine(aid, f.connector, '; '.join(f.notes) or 'Nothing to record in this file.', name=member, sha=digest(data))
            total['quarantined'] = total.get('quarantined', 0) + 1
            return
        oid, new = None, True
        if self._all_allowed(aid, f.connector, domains, True):
            oid, new = self.keep(aid, f.connector, data=data, kind='file', name=Path(member).name, media='application/octet-stream', via=via,
                                 domains=domains, synthetic=any(r.session.synthetic for r in f.recordings))
        if not new and self._mapped(oid):
            total['duplicates'] = total.get('duplicates', 0) + 1
            return
        for r in f.recordings:
            self._add(total, self.record(aid, f.connector, r.session, r.values, r.series, f.device, original_id=oid, by_file=True, extra_devices=f.sensors,
                                         marks=getattr(r, 'marks', ())))
        self._set_mapped(oid)

    # ---- tables: a person said what each column is
    def take_table(self, aid, data: bytes, name: str, layout: tables.Layout, tz: str, start: dt.datetime | None, via: str) -> dict:
        synthetic = 'synthetic' in name.lower()
        f, seen = tables.read(data, name, layout, tz, start, synthetic)
        header = tables.header_of(data, name, layout)
        domains = {METRICS[x.metric].domain for r in f.recordings for x in (*r.values, *r.series)}
        total: dict = {'not_read': seen}
        with self.lock, self.database() as db:
            total['layout_id'] = lid = tables.save(db, layout, header, self.now())
        oid, use = None, (lid, tz, start.isoformat() if start else None)
        if self._all_allowed(aid, f.connector, domains, True):
            oid, new = self.keep(aid, f.connector, data=data, kind='table', name=name, media='text/csv', via=via, domains=domains, synthetic=synthetic)
            with self.lock, self.database() as db:
                old = db.execute('SELECT * FROM connector_table_files WHERE original_id=?', (oid,)).fetchone()
                if old and (old['layout_id'], old['tz'], old['start_at']) == use and self._mapped(oid):
                    return {**total, 'duplicates': 1}
                if not new:               # the same file read in another way: what the earlier reading gave is marked, not mixed in
                    for t in ('connector_measurements', 'connector_signals'):
                        db.execute(f'UPDATE {t} SET superseded_at=? WHERE athlete_id=? AND original_id=? AND superseded_at IS NULL', (self.now(), aid, oid))
                    db.execute('UPDATE connector_originals SET domains=? WHERE id=?', (json.dumps(sorted(domains)), oid))
                db.execute('INSERT OR REPLACE INTO connector_table_files VALUES(?,?,?,?,?)', (oid, aid, *use))
        for r in f.recordings:
            self._add(total, self.record(aid, f.connector, r.session, r.values, r.series, f.device, original_id=oid, by_file=True))
        self._set_mapped(oid)
        return total

    def _table_again(self, row, data):
        with self.database() as db:
            use = db.execute('SELECT * FROM connector_table_files WHERE original_id=?', (row['id'],)).fetchone()
            layout = tables.one(db, use['layout_id']) if use else None
        if layout is None:
            raise ValueError('The layout of this table is not known any more. Add the file again.')
        return tables.read(data, row['name'], layout, use['tz'], dt.datetime.fromisoformat(use['start_at']) if use['start_at'] else None, bool(row['synthetic']))[0]

    def reprocess(self, aid, oid, provider=None) -> dict:
        """Read an original again with today's rules. The original does not change; values that differ replace the older ones."""
        row = self.original(aid, oid)
        if row is None:
            raise KeyError(oid)
        data, total = self.read_original(row), {'connectors': []}
        reader = recordings if recordings.is_recording(row['name'] or '') else labfiles if labfiles.kind_of(row['name'] or '', data[:64]) else None
        if row['kind'] == 'table':
            f = self._table_again(row, data)
        elif row['kind'] == 'file' and reader:
            f = reader.read(data, row['name'], bool(row['synthetic']))
        else:
            f = None
        if f:
            for r in f.recordings:
                self._add(total, self.record(aid, f.connector, r.session, r.values, r.series, f.device, original_id=oid, by_file=True, extra_devices=f.sensors,
                                             marks=getattr(r, 'marks', ())))
        elif row['kind'].startswith('record:') and provider is not None:
            kind, raw = row['kind'].split(':', 1)[1], json.loads(data)
            made = {'sleep': '_sleep', 'activity': '_activity', 'weight': '_weight', 'hrv': '_recharge'}
            read = getattr(provider, made.get(kind, ''), None) or (getattr(provider, '_exercise', None) if kind == 'activity' else None)
            item = read(raw) if read and 'listed_by_reader' not in raw else None
            if item is None:
                raise ValueError('This original holds only what an older reader listed, so there is nothing more to read from it.')
            self._add(total, self.record(aid, provider.id, canonical.session_of(provider.id, item), canonical.values_of(provider.id, item), [],
                                         provider.device_of(item), original_id=oid, ai_allowed=bool(row['ai_allowed'])))
        else:
            raise ValueError('This kind of original cannot be read again on its own yet. Add the file again instead.')
        self._set_mapped(oid)
        total.pop('connectors')
        return total

    # ------------------------------------------------------------------ sync runs and waiting after errors
    def run_start(self, aid, connector, account_id, mode) -> str:
        rid = str(uuid4())
        with self.lock, self.database() as db:
            db.execute("INSERT INTO connector_sync_runs VALUES(?,?,?,?,?,?,NULL,'running',NULL,NULL)", (rid, aid, connector, account_id, mode, self.now()))
        return rid

    def run_end(self, rid, status, counts=None, error=None):
        with self.lock, self.database() as db:
            db.execute('UPDATE connector_sync_runs SET finished_at=?, status=?, counts=?, error=? WHERE id=?',
                       (self.now(), status, json.dumps(counts or {}), (error or '')[:400] or None, rid))
            db.execute('DELETE FROM connector_sync_runs WHERE id IN (SELECT id FROM connector_sync_runs WHERE (athlete_id, connector_id)='
                       '(SELECT athlete_id, connector_id FROM connector_sync_runs WHERE id=?) ORDER BY started_at DESC LIMIT -1 OFFSET 200)', (rid,))

    def monitor(self, days: int = 7) -> list[dict]:
        """The working numbers of each connector, counted from its runs. No health value in it. The last 200 runs of each
        athlete and connector are kept, so a very busy connection can cover fewer days than asked."""
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
        with self.database() as db:
            runs = [dict(r) for r in db.execute('SELECT * FROM connector_sync_runs WHERE started_at>? ORDER BY started_at', (since,))]
            signals = [dict(r) for r in db.execute('SELECT connector_id, samples, gaps FROM connector_signals WHERE received_at>? AND superseded_at IS NULL', (since,))]
        out = {}
        for r in runs:
            m = out.setdefault(r['connector_id'], {'runs': 0, 'ok': 0, 'partial': 0, 'failed': 0, 'interrupted': 0, 'sign_in_failures': 0, 'rate_limits': 0,
                                                   'request_failures': 0, 'records_stored': 0, 'records_rejected': 0, 'duplicates': 0,
                                                   'last_success_at': None, '_took': []})
            if r['status'] in ('skipped', 'running'):
                continue
            m['runs'] += 1
            m[r['status']] += 1
            if r['status'] in ('ok', 'partial'):
                m['last_success_at'] = r['finished_at']
            if r['error'] and r['status'] in ('failed', 'partial'):
                m[{'rate_limit': 'rate_limits', 'sign_in': 'sign_in_failures', 'request': 'request_failures'}[error_kind(r['error'])]] += 1
            c = json.loads(r['counts'] or '{}')
            c = c.get('gateway') if isinstance(c.get('gateway'), dict) else c
            n = lambda *keys: sum(c[k] for k in keys if isinstance(c.get(k), int))  # noqa: E731
            m['records_stored'] += n('measurements', 'signals', 'stored', 'pieces')
            m['records_rejected'] += n('rejected', 'quarantined', 'refused', 'out_of_range')
            m['duplicates'] += n('duplicates', 'repeated')
            if r['finished_at'] and r['status'] != 'interrupted':
                m['_took'].append((dt.datetime.fromisoformat(r['finished_at']) - dt.datetime.fromisoformat(r['started_at'])).total_seconds())
        for cid, m in out.items():
            done, took = m['ok'] + m['partial'] + m['failed'], sorted(m.pop('_took'))
            m['success_rate_pct'] = round(100 * (m['ok'] + m['partial']) / done, 1) if done else None
            m['median_seconds'] = round((took[(len(took) - 1) // 2] + took[len(took) // 2]) / 2, 2) if took else None
        for cid in {s['connector_id'] for s in signals}:
            mine = [s for s in signals if s['connector_id'] == cid]
            lost, have = sum(g['missing'] for s in mine for g in json.loads(s['gaps'])), sum(s['samples'] for s in mine)
            out.setdefault(cid, {})['missing_samples_pct'] = round(100 * lost / (lost + have), 2) if lost + have else None
        return [{'connector_id': k, 'days': days, **out[k]} for k in sorted(out)]

    def failed(self, account_id, retry_after: float | None = None):
        """Wait longer after each failure (5 min doubling to 6 h, spread by chance); a provider's own waiting time comes first."""
        with self.lock, self.database() as db:
            r = db.execute('SELECT failures FROM connector_backoff WHERE account_id=?', (account_id,)).fetchone()
            n = (r['failures'] if r else 0) + 1
            wait = max(float(retry_after or 0), min(6 * 3600, 300 * 2 ** (n - 1)) * random.uniform(0.8, 1.2))
            until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=wait)
            db.execute('INSERT OR REPLACE INTO connector_backoff VALUES(?,?,?,?)', (account_id, n, until.isoformat(), int(retry_after is not None)))

    def worked(self, account_id):
        with self.lock, self.database() as db:
            db.execute('DELETE FROM connector_backoff WHERE account_id=?', (account_id,))

    def waiting(self, account_id) -> dict | None:
        with self.database() as db:
            r = db.execute('SELECT * FROM connector_backoff WHERE account_id=? AND next_try_at>?',
                           (account_id, dt.datetime.now(dt.timezone.utc).isoformat())).fetchone()
        return dict(r) if r else None

    # ------------------------------------------------------------------ reading
    def _order(self, db, aid) -> dict:
        return {r['domain']: r['connector_id'] for r in db.execute('SELECT * FROM connector_source_order WHERE athlete_id=?', (aid,))}

    def chosen(self, db, aid) -> dict:
        """group -> {domain: session to use}. The connector chosen for the domain first, then the source with the full
        recording, then the first that arrived. The others stay stored and are named as `also_from`."""
        order, have = self._order(db, aid), {}
        for r in db.execute('SELECT DISTINCT session_id, domain FROM connector_measurements WHERE athlete_id=? AND superseded_at IS NULL AND session_id IS NOT NULL '
                            'UNION SELECT DISTINCT session_id, domain FROM connector_signals WHERE athlete_id=? AND superseded_at IS NULL', (aid, aid)):
            have.setdefault(r['session_id'], set()).add(r['domain'])
        groups: dict = {}
        for s in db.execute('SELECT * FROM connector_sessions WHERE athlete_id=? ORDER BY received_at, rowid', (aid,)):
            groups.setdefault(s['group_id'], []).append(dict(s))
        out = {}
        for g, rows in groups.items():
            for d in DOMAINS:
                has = [s for s in rows if d in have.get(s['id'], ())]
                if has:
                    best = min(range(len(has)), key=lambda i, h=has, dd=d: (h[i]['connector_id'] != order.get(dd), -h[i]['detail'], i))
                    out.setdefault(g, {})[d] = (has[best]['id'], [s['connector_id'] for i, s in enumerate(has) if i != best])
        return out

    def measurements(self, aid, domains, metric=None, start=None, end=None, limit=1000, every_source=False) -> list[dict]:
        if not domains:
            return []
        q = f'SELECT m.*, s.group_id, d.name AS device FROM connector_measurements m LEFT JOIN connector_sessions s ON s.id=m.session_id ' \
            f'LEFT JOIN connector_devices d ON d.id=m.device_id WHERE m.athlete_id=? AND m.superseded_at IS NULL AND m.domain IN ({",".join("?" * len(domains))})'
        args = [aid, *domains]
        for sql, v in ((' AND m.metric=?', metric), (' AND m.local_date>=?', start), (' AND m.local_date<=?', end)):
            if v:
                q, args = q + sql, [*args, v]
        with self.database() as db:
            pick, rows = {} if every_source else self.chosen(db, aid), []
            for r in db.execute(q + ' ORDER BY m.local_date DESC, m.measured_at DESC, m.metric', args):
                use, others = pick.get(r['group_id'], {}).get(r['domain'], (None, []))
                if use and use != r['session_id']:
                    continue
                rows.append({'id': r['id'], 'connector_id': r['connector_id'], 'session_id': r['session_id'], 'original_id': r['original_id'],
                             'device': r['device'], 'domain': r['domain'], 'metric': r['metric'], 'value': r['value'], 'unit': r['unit'],
                             'source': {'metric': r['source_metric'], 'value': r['source_value'], 'unit': r['source_unit']}, 'measured_at': r['measured_at'],
                             'local_date': r['local_date'], 'duration_ms': r['duration_ms'], 'quality': r['quality'], 'flags': json.loads(r['flags'] or '[]'),
                             'mapping_version': r['mapping_version'], 'meta': json.loads(r['meta'] or '{}'), 'ai_allowed': bool(r['ai_allowed']),
                             'synthetic': bool(r['synthetic']), 'also_from': others})
                if len(rows) >= limit:
                    break
        return rows

    def signal(self, aid, gid) -> tuple[dict, dict] | None:
        with self.database() as db:
            r = db.execute('SELECT g.*, s.start_utc, s.start_local, s.kind AS session_kind FROM connector_signals g JOIN connector_sessions s ON s.id=g.session_id '
                           'WHERE g.id=? AND g.athlete_id=?', (gid, aid)).fetchone()
        if r is None:
            return None
        return dict(r), json.loads(gzip.decompress(vault.read_file(self._file(aid, gid), f'original:{gid}')))

    def overview(self, aid) -> dict:
        """What is stored, in numbers: no health value in it, so it needs no sharing."""
        with self.database() as db:
            rows = lambda q, *a: [dict(r) for r in db.execute(q, (aid, *a))]  # noqa: E731
            return {'devices': rows('SELECT id, connector_id, name, manufacturer, model, identified, registry_row, first_seen, last_seen FROM connector_devices WHERE athlete_id=? ORDER BY last_seen DESC'),
                    'counts': rows('SELECT connector_id, domain, COUNT(*) AS measurements, MIN(local_date) AS first, MAX(local_date) AS last FROM connector_measurements '
                                   'WHERE athlete_id=? AND superseded_at IS NULL GROUP BY connector_id, domain'),
                    'signals': rows('SELECT connector_id, domain, COUNT(*) AS n FROM connector_signals WHERE athlete_id=? AND superseded_at IS NULL GROUP BY connector_id, domain'),
                    'originals': rows('SELECT connector_id, COUNT(*) AS n, SUM(size) AS bytes FROM connector_originals WHERE athlete_id=? GROUP BY connector_id'),
                    'quarantine': rows('SELECT connector_id, name, reason, at FROM connector_quarantine WHERE athlete_id=? ORDER BY at DESC LIMIT 50'),
                    'source_order': self._order(db, aid)}

    # ------------------------------------------------------------------ deleting
    def forget(self, aid, connector=None) -> dict:
        """Delete what this store holds for the athlete (from one connector, or everything). Shelves are not touched."""
        for f in self.on_forget:
            f(aid, connector)
        only, args = (' AND connector_id=?', (aid, connector)) if connector else ('', (aid,))
        with self.lock, self.database() as db:
            files = [r['id'] for t in ('connector_originals', 'connector_signals') for r in db.execute(f'SELECT id FROM {t} WHERE athlete_id=?{only}', args)]
            db.execute(f'DELETE FROM connector_table_files WHERE original_id IN (SELECT id FROM connector_originals WHERE athlete_id=?{only})', args)
            db.execute(f'DELETE FROM connector_chunks WHERE stream_id IN (SELECT id FROM connector_streams WHERE athlete_id=?{only})', args)
            n = {}
            for t in ('connector_marks', 'connector_measurements', 'connector_signals', 'connector_streams', 'connector_sessions', 'connector_originals', 'connector_devices',
                      'connector_quarantine'):
                n[t.removeprefix('connector_')] = db.execute(f'DELETE FROM {t} WHERE athlete_id=?{only}', args).rowcount
        for f in files:
            self._file(aid, f).unlink(missing_ok=True)
        return n


def remove_files(root: Path, athlete_ids) -> None:
    """For the athlete and team delete: the sealed files of these athletes."""
    for aid in athlete_ids:
        if re.fullmatch(r'[\w-]{1,64}', str(aid)):
            shutil.rmtree(Path(root) / '_connector_originals' / str(aid), ignore_errors=True)
