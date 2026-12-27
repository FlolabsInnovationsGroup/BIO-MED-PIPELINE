"""What the phone sends: samples from Apple Health or Android Health Connect, and live signals from Bluetooth sensors
(Polar H10, Polar Verity Sense, Movesense).

A phone is paired with ONE athlete by a short code from that athlete's own page. It then holds a random key; the athlete
always comes from the key, never from the message. Batches can be sent again safely: a sample is known by the id Apple
gave it, and a piece of a stream by its number.

A stream is kept piece by piece as it arrived and becomes one signal when the phone closes it. Pieces that never arrived
are listed as gaps. No sample is ever added.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import vault
from .base import Device
from .canonical import METRICS, Session, UnitError, Value, convert, standardize
from .gateway import digest, plain
from .recordings import Series

CODE_MIN = 10
MAX_BATCH_BYTES = 20 * 1024 * 1024
UTC = dt.timezone.utc
ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'          # no 0/O, 1/I/L


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class PhoneDevice(Strict):
    name: str = Field(min_length=1, max_length=120)
    id: str | None = Field(default=None, max_length=120)          # the maker's identifier (Polar device id); HealthKit's local id
    manufacturer: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=80)
    hardware: str | None = Field(default=None, max_length=80)


class Sample(Strict):
    uuid: str = Field(min_length=8, max_length=64)
    type: str = Field(max_length=80)
    value: float | None = Field(default=None, allow_inf_nan=False)
    unit: str | None = Field(default=None, max_length=20)
    category: str | None = Field(default=None, max_length=40)
    start: dt.datetime
    end: dt.datetime
    utc_offset_min: int | None = Field(default=None, ge=-840, le=840)
    device: PhoneDevice | None = None
    source: str | None = Field(default=None, max_length=120)       # the app that wrote it to Apple Health
    label: str | None = Field(default=None, max_length=80)         # workout type
    distance_m: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    energy_kcal: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class Piece(Strict):
    """One piece of a live signal."""
    recording_id: str = Field(min_length=8, max_length=64)
    signal: Literal['ecg', 'rr', 'hr', 'acc_x', 'acc_y', 'acc_z', 'ppi', 'ppg_0', 'ppg_1', 'ppg_2', 'ppg_ambient', 'gyr_x', 'gyr_y', 'gyr_z']
    seq: int = Field(ge=0, le=10_000_000)
    start_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)   # first sample, by the sensor's clock, after the recording's start
    values: list[float] = Field(min_length=1, max_length=20_000)


class Recording(Strict):
    recording_id: str = Field(min_length=8, max_length=64)
    start: dt.datetime
    utc_offset_min: int | None = Field(default=None, ge=-840, le=840)
    ecg_hz: float | None = Field(default=None, gt=0, le=2000)
    acc_hz: float | None = Field(default=None, gt=0, le=2000)
    ppg_hz: float | None = Field(default=None, gt=0, le=2000)
    gyr_hz: float | None = Field(default=None, gt=0, le=2000)
    units: dict[str, str] = Field(default_factory=dict, max_length=14)
    synthetic: bool = False


class Batch(Strict):
    connector: Literal['applehealth', 'health_connect', 'polar_h10', 'polar_sense', 'movesense']
    batch_id: str = Field(min_length=8, max_length=64)
    device: PhoneDevice | None = None
    synthetic: bool = False
    samples: list[Sample] = Field(default_factory=list, max_length=5000)
    deleted: list[str] = Field(default_factory=list, max_length=5000)
    recording: Recording | None = None
    pieces: list[Piece] = Field(default_factory=list, max_length=500)
    close: dict[str, int] | None = None                            # signal -> number of pieces the phone sent; ends the recording


class PairBody(Strict):
    code: str = Field(min_length=6, max_length=20)
    label: str = Field(default='Phone', min_length=1, max_length=60)


# HealthKit type -> (metric, units it may come in)
APPLE = {'HKQuantityTypeIdentifierHeartRate': ('heart_rate', ('count/min',)),
         'HKQuantityTypeIdentifierRestingHeartRate': ('heart_rate.resting', ('count/min',)),
         'HKQuantityTypeIdentifierHeartRateVariabilitySDNN': ('hrv.sdnn', ('ms',)),
         'HKQuantityTypeIdentifierRespiratoryRate': ('respiratory_rate', ('count/min',)),
         # HealthKit writes 97 % as 0.97 and calls the unit "%": the app must send it as a fraction, so that it cannot be misread
         'HKQuantityTypeIdentifierOxygenSaturation': ('spo2', ('fraction',)),
         'HKQuantityTypeIdentifierBodyMass': ('body.mass', ('kg', 'g', 'lb')),
         'HKQuantityTypeIdentifierBodyFatPercentage': ('body.fat', ('fraction',)),
         'HKQuantityTypeIdentifierStepCount': ('steps', ('count',)),
         'HKQuantityTypeIdentifierActiveEnergyBurned': ('activity.energy', ('kcal', 'kJ')),
         'HKQuantityTypeIdentifierDietaryWater': ('water_intake', ('mL', 'L'))}
SLEEP = {'inBed': 'sleep.in_bed', 'awake': 'sleep.awake', 'asleepCore': 'sleep.light', 'asleepDeep': 'sleep.deep', 'asleepREM': 'sleep.rem',
         'asleepUnspecified': 'sleep.duration'}
# Android Health Connect record -> (metric, units). Its percentages are 0 to 100, unlike Apple's. Skin temperature is left out:
# the record holds changes from a baseline, not a temperature.
HEALTH_CONNECT = {'HeartRateRecord': ('heart_rate', ('bpm',)), 'RestingHeartRateRecord': ('heart_rate.resting', ('bpm',)),
                  'HeartRateVariabilityRmssdRecord': ('hrv.rmssd', ('ms',)), 'RespiratoryRateRecord': ('respiratory_rate', ('1/min',)),
                  'OxygenSaturationRecord': ('spo2', ('%',)), 'WeightRecord': ('body.mass', ('kg', 'g', 'lb')), 'BodyFatRecord': ('body.fat', ('%',)),
                  'StepsRecord': ('steps', ('count',)), 'ActiveCaloriesBurnedRecord': ('activity.energy', ('kcal', 'kJ')),
                  'HydrationRecord': ('water_intake', ('mL', 'L')), 'BloodGlucoseRecord': ('glucose', ('mmol/L', 'mg/dL')),
                  'BodyTemperatureRecord': ('temperature.body', ('degC',))}
HC_SLEEP = {'STAGE_TYPE_AWAKE': 'sleep.awake', 'STAGE_TYPE_AWAKE_IN_BED': 'sleep.awake', 'STAGE_TYPE_SLEEPING': 'sleep.duration', 'STAGE_TYPE_LIGHT': 'sleep.light',
            'STAGE_TYPE_DEEP': 'sleep.deep', 'STAGE_TYPE_REM': 'sleep.rem'}


@dataclass(frozen=True)
class Store:
    """A health store on the phone: the types that are read, and the names it uses for sleep and workouts."""
    types: dict
    stages: dict
    sleep: str
    workout: str
    prefix: str


STORES = {'applehealth': Store(APPLE, SLEEP, 'HKCategoryTypeIdentifierSleepAnalysis', 'HKWorkoutType', 'apple'),
          'health_connect': Store(HEALTH_CONNECT, HC_SLEEP, 'SleepSessionRecord', 'ExerciseSessionRecord', 'android')}
# live sensors: name of the recording, how their device ids are marked, and the signals each one has
SENSORS = {'polar_h10': ('Polar H10', 'polar', ('ecg', 'rr', 'hr', 'acc_x', 'acc_y', 'acc_z')),
           'polar_sense': ('Polar Verity Sense', 'polar', ('hr', 'ppi', 'ppg_0', 'ppg_1', 'ppg_2', 'ppg_ambient', 'acc_x', 'acc_y', 'acc_z', 'gyr_x', 'gyr_y', 'gyr_z')),
           'movesense': ('Movesense', 'movesense', ('ecg', 'rr', 'hr', 'acc_x', 'acc_y', 'acc_z', 'gyr_x', 'gyr_y', 'gyr_z'))}
PHONE_CONNECTORS = (*STORES, *SENSORS)
BEATS = ('rr', 'ppi')                                  # one value per beat: order, not a rate
SIGNALS = {'ecg': ('ecg', 'uV'), 'rr': ('rr_interval', 'ms'), 'hr': ('heart_rate', 'bpm'), 'acc_x': ('acceleration.x', 'mg'),
           'acc_y': ('acceleration.y', 'mg'), 'acc_z': ('acceleration.z', 'mg'), 'ppi': ('ppi_interval', 'ms'), 'ppg_0': ('ppg', 'count'),
           'ppg_1': ('ppg', 'count'), 'ppg_2': ('ppg', 'count'), 'ppg_ambient': ('ppg', 'count'), 'gyr_x': ('angular_velocity.x', 'deg/s'),
           'gyr_y': ('angular_velocity.y', 'deg/s'), 'gyr_z': ('angular_velocity.z', 'deg/s')}


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _device(d: PhoneDevice | None, prefix: str) -> Device | None:
    return Device(d.name, f'{prefix}:{d.id}' if d.id else None, d.manufacturer, d.model, d.hardware) if d else None


class Phones:
    def __init__(self, gw):
        self.gw, self.database, self.lock, self.now = gw, gw.database, gw.lock, gw.now

    # ---- pairing
    def new_code(self, aid) -> dict:
        code = ''.join(secrets.choice(ALPHABET) for _ in range(8))
        now = dt.datetime.now(UTC)
        exp = (now + dt.timedelta(minutes=CODE_MIN)).isoformat()
        with self.lock, self.database() as db:
            db.execute('DELETE FROM connector_phone_codes WHERE athlete_id=? OR expires_at<?', (aid, now.isoformat()))
            db.execute('INSERT INTO connector_phone_codes VALUES(?,?,?,?,NULL)', (_hash(code), aid, now.isoformat(), exp))
        return {'code': f'{code[:4]}-{code[4:]}', 'expires_at': exp}

    def pair(self, body: PairBody) -> dict:
        code = body.code.upper().replace('-', '').replace(' ', '')
        key, now = secrets.token_urlsafe(32), dt.datetime.now(UTC).isoformat()
        with self.lock, self.database() as db:
            r = db.execute('SELECT * FROM connector_phone_codes WHERE code_hash=?', (_hash(code),)).fetchone()
            if r is None or r['used_at'] or r['expires_at'] < now:
                raise HTTPException(401, 'This code is not valid any more. Make a new one on your page.')
            db.execute('UPDATE connector_phone_codes SET used_at=? WHERE code_hash=?', (now, _hash(code)))
            pid = str(uuid4())
            db.execute('INSERT INTO connector_phones VALUES(?,?,?,?,?,NULL,NULL)', (pid, r['athlete_id'], body.label, _hash(key), now))
        return {'phone_id': pid, 'key': key}

    def of_key(self, authorization: str | None) -> dict:
        key = (authorization or '').removeprefix('Bearer ').strip()
        with self.database() as db:
            r = db.execute('SELECT * FROM connector_phones WHERE key_hash=? AND revoked_at IS NULL', (_hash(key),)).fetchone() if len(key) >= 32 else None
        if r is None:
            raise HTTPException(401, 'This phone is not paired. Pair it again from your page.')
        return dict(r)

    def unpair(self, aid, phone_id=None) -> int:
        with self.lock, self.database() as db:
            return db.execute('UPDATE connector_phones SET revoked_at=? WHERE athlete_id=? AND revoked_at IS NULL' + (' AND id=?' if phone_id else ''),
                              (self.now(), aid, *([phone_id] if phone_id else []))).rowcount

    def of_athlete(self, aid) -> list[dict]:
        with self.database() as db:
            return [dict(r) for r in db.execute('SELECT id, label, paired_at, last_seen_at FROM connector_phones WHERE athlete_id=? AND revoked_at IS NULL', (aid,))]

    # ---- batches
    def take(self, phone: dict, b: Batch) -> dict:
        aid = phone['athlete_id']
        with self.lock, self.database() as db:
            db.execute('UPDATE connector_phones SET last_seen_at=? WHERE id=?', (self.now(), phone['id']))
        if b.connector in STORES:
            if b.pieces or b.recording or b.close:
                raise HTTPException(422, 'A health store sends samples, not a live signal.')
            return self._samples(aid, b)
        if b.samples or b.deleted:
            raise HTTPException(422, 'A sensor sends a live signal, not samples.')
        return self._stream(aid, b)

    def _samples(self, aid, b: Batch) -> dict:
        gw, ready, refused, cid, store = self.gw, [], [], b.connector, STORES[b.connector]
        for s in b.samples:
            try:
                ready.append((s, *self._read(s, b.synthetic, store)))
            except (ValueError, UnitError) as exc:
                refused.append({'uuid': s.uuid, 'reason': str(exc)})
                gw.quarantine(aid, cid, f'{s.type}: {exc}', name=s.uuid, sha=_hash(s.uuid))
        domains = {METRICS[v.metric].domain for _, _, vs in ready for v in vs}
        oid = None
        if domains and gw._all_allowed(aid, cid, domains):
            oid, _ = gw.keep(aid, cid, data=plain(b.model_dump(mode='json')), kind='batch', name=b.batch_id, media='application/json', via='phone',
                             domains=domains, synthetic=b.synthetic)
        total = {'stored': 0, 'not_permitted': 0, 'out_of_range': 0, 'refused': refused}
        for s, session, values in ready:
            if s.type == store.workout:
                got = gw.record(aid, cid, session, values, [], _device(s.device, store.prefix), original_id=oid)
                total['stored'] += got['measurements']
                total['not_permitted'] += got['not_permitted']
        singles = [(s, x, vs) for s, x, vs in ready if s.type != store.workout]
        with self.lock, self.database() as db:
            may, devs = {}, {}
            for s, session, values in singles:
                for v in values:
                    d = METRICS[v.metric].domain
                    if d not in may:
                        may[d] = gw.may_collect(db, aid, cid, d)
                    if not may[d]:
                        total['not_permitted'] += 1
                        continue
                    key = (s.device.id, s.device.name) if s.device else None
                    if key not in devs:
                        devs[key] = gw.device(db, aid, cid, _device(s.device, store.prefix))
                    total['stored'] += gw._measure(db, aid, cid, None, devs[key], oid, s.uuid, session.local_date, session.start_utc,
                                                   round((s.end - s.start).total_seconds() * 1000), v, True, b.synthetic)
                    total['out_of_range'] += v.quality == 'rejected'
            for u in b.deleted:           # the athlete deleted it on the phone: the value goes here too
                db.execute('DELETE FROM connector_measurements WHERE athlete_id=? AND connector_id=? AND record_id=?', (aid, cid, u))
        total['deleted'] = len(b.deleted)
        return total

    @staticmethod
    def _read(s: Sample, synthetic, store: Store) -> tuple[Session, list[Value]]:
        if s.start.tzinfo is None or s.end.tzinfo is None:
            raise ValueError('the time has no time zone')
        if s.end < s.start:
            raise ValueError('it ends before it starts')
        if s.start.astimezone(UTC) > dt.datetime.now(UTC) + dt.timedelta(days=1):
            raise ValueError('it starts in the future')
        start, secs = s.start.astimezone(UTC), (s.end - s.start).total_seconds()
        off = s.utc_offset_min if s.utc_offset_min is not None else None
        local = (start + dt.timedelta(minutes=off or 0)).replace(tzinfo=None)
        meta = {k: v for k, v in (('written_by', s.source),) if v}
        if s.type == store.workout:
            values = [Value('activity.duration', f'{store.workout}.duration', s.value if s.value is not None else secs, 's', meta=meta)]
            if s.distance_m is not None:
                values.append(Value('activity.distance', f'{store.workout}.distance', s.distance_m, 'm', meta=meta))
            if s.energy_kcal is not None:
                values.append(Value('activity.energy', f'{store.workout}.energy', s.energy_kcal, 'kcal', meta=meta))
            kind = 'activity'
        elif s.type == store.sleep:
            if s.category not in store.stages:
                raise ValueError(f'unknown sleep stage {s.category}')
            values, kind = [Value(store.stages[s.category], f'{store.sleep}.{s.category}', secs, 's', meta={**meta, 'part': 'one stretch of the night'})], 'sample'
        elif s.type in store.types:
            metric, units = store.types[s.type]
            if s.value is None or s.unit not in units:
                raise ValueError(f'the unit must be {" or ".join(units)}')
            values, kind = [Value(metric, s.type, s.value, s.unit, meta=meta)], 'sample'
        else:
            raise ValueError('this type is not read')
        for v in values:
            if v.metric.startswith('sleep.') and 'part' in v.meta:       # a stretch can be shorter than a night's minimum
                v.value = v.source_value
                if not 0 < v.value <= 86400:
                    raise ValueError('a stretch of sleep of this length is not possible')
            else:
                standardize(v)
        return Session(s.uuid, kind, local.date().isoformat(), start.isoformat(), local.isoformat() if off is not None else None, off, secs or None,
                       s.label or '', synthetic), values

    # ---- live signals
    def _stream(self, aid, b: Batch) -> dict:
        gw, out, cid = self.gw, {'pieces': 0, 'repeated': 0, 'not_permitted': 0}, b.connector
        label, prefix, has = SENSORS[cid]
        rec = b.recording
        if rec is None:
            raise HTTPException(422, 'Each batch names its recording.')
        if rec.start.tzinfo is None:
            raise HTTPException(422, 'The recording start needs a time zone.')
        with self.lock, self.database() as db:
            dev = gw.device(db, aid, cid, _device(b.device, prefix)) if any(
                gw.may_collect(db, aid, cid, d) for d in ('biomedical', 'performance')) else None
            for p in b.pieces:
                if p.recording_id != rec.recording_id:
                    raise HTTPException(422, 'A piece belongs to another recording.')
                if p.signal not in has:
                    raise HTTPException(422, f'The {label} has no signal {p.signal}.')
                metric, unit = SIGNALS[p.signal]
                unit = rec.units.get(p.signal, unit)
                try:
                    convert(0, unit, METRICS[metric].unit)
                except UnitError as exc:
                    raise HTTPException(422, str(exc)) from None
                hz = getattr(rec, f'{p.signal.split("_")[0]}_hz', None)
                if hz is None and p.signal not in (*BEATS, 'hr'):
                    raise HTTPException(422, f'The sampling rate of {p.signal} is missing.')
                if p.start_ms is None and p.signal not in BEATS:
                    raise HTTPException(422, f'{p.signal} needs the time of its first sample.')
                if not gw.may_collect(db, aid, cid, METRICS[metric].domain):
                    out['not_permitted'] += 1
                    continue
                st = db.execute('SELECT * FROM connector_streams WHERE athlete_id=? AND connector_id=? AND recording_id=? AND signal=?',
                                (aid, cid, rec.recording_id, p.signal)).fetchone()
                if st is None:
                    sid = str(uuid4())
                    db.execute('INSERT INTO connector_streams VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)',
                               (sid, aid, cid, rec.recording_id, p.signal, unit, hz, rec.start.astimezone(UTC).isoformat(), rec.utc_offset_min, dev,
                                int(rec.synthetic or b.synthetic), self.now(), self.now()))
                elif (st['unit'], st['hz'], st['start_utc']) != (unit, hz, rec.start.astimezone(UTC).isoformat()):
                    raise HTTPException(409, 'The unit, rate or start of this recording changed. Start a new recording.')
                else:
                    sid = st['id']
                body = plain({'start_ms': p.start_ms, 'values': p.values})
                old = db.execute('SELECT sha256 FROM connector_chunks WHERE stream_id=? AND seq=?', (sid, p.seq)).fetchone()
                if old:
                    if old['sha256'] != digest(body):
                        raise HTTPException(409, f'Piece {p.seq} was sent before with other values.')
                    out['repeated'] += 1
                    continue
                db.execute('INSERT INTO connector_chunks VALUES(?,?,?,?,?,?,?,?)',
                           (sid, aid, p.seq, p.start_ms, len(p.values), digest(body), vault.seal(json.loads(body), f'chunk:{sid}:{p.seq}'), self.now()))
                db.execute('UPDATE connector_streams SET last_at=? WHERE id=?', (self.now(), sid))
                out['pieces'] += 1
        if b.close is not None:
            out['closed'] = self.close(aid, cid, rec.recording_id, b.close)
        return out

    def close(self, aid, cid, recording_id, expected: dict[str, int]) -> dict:
        """Put the pieces of a recording together. Closing again after late pieces arrived makes a new version of the signal."""
        gw = self.gw
        with self.database() as db:
            streams = [dict(r) for r in db.execute('SELECT * FROM connector_streams WHERE athlete_id=? AND connector_id=? AND recording_id=?', (aid, cid, recording_id))]
            pieces = {s['id']: [dict(r) for r in db.execute('SELECT * FROM connector_chunks WHERE stream_id=? ORDER BY seq', (s['id'],))] for s in streams}
            device = next((dict(r) for s in streams if s['device_id'] for r in db.execute('SELECT * FROM connector_devices WHERE id=?', (s['device_id'],))), None)
        if not streams:
            return {'signals': 0}
        count = {k: n for k, n in expected.items() if k in SIGNALS}
        series, missing, last = [], {}, 0.0
        for s in streams:
            t, values, rows = [], [], pieces[s['id']]
            for r in rows:
                p = vault.open_(r['body'], f'chunk:{s["id"]}:{r["seq"]}')
                values += p['values']
                if p['start_ms'] is not None:
                    step = 1000 / (s['hz'] or 1)
                    t += [round(p['start_ms'] + i * step, 3) for i in range(len(p['values']))]
            have = {r['seq'] for r in rows}
            lost = sorted(set(range(max(max(have) + 1, count.get(s['signal'], 0)))) - have)
            if lost:
                missing[s['signal']] = lost[:1000]
            source, metric = s['signal'], SIGNALS[s['signal']][0]
            note = f'{len(lost)} of {len(have) + len(lost)} pieces never arrived; nothing was filled in.' if lost else None
            if source in BEATS:
                note = ' '.join(x for x in (note, 'Beats are in order; the time of each one is not known.' if any(r['start_ms'] is None for r in rows) else None) if x) or None
                t = []
            series.append(Series(metric, source, s['unit'], t, values, note, s['hz'] or (1.0 if source == 'hr' else None)))
            last = max(last, t[-1] if t else 0)
        start, off = streams[0]['start_utc'], streams[0]['utc_offset_min']
        local = dt.datetime.fromisoformat(start) + dt.timedelta(minutes=off or 0)
        ses = Session(recording_id, 'recording', local.date().isoformat(), start, local.replace(tzinfo=None).isoformat() if off is not None else None, off,
                      round(last / 1000, 3) or None, f'{SENSORS[cid][0]} recording', bool(streams[0]['synthetic']))
        dev = Device(device['name'], None if device['device_key'].startswith('name:') else device['device_key'], device['manufacturer'], device['model']) if device else None
        got = gw.record(aid, cid, ses, [], series, dev)
        with self.lock, self.database() as db:
            for s in streams:
                db.execute('UPDATE connector_streams SET closed_at=?, expected=? WHERE id=?', (self.now(), count.get(s['signal']), s['id']))
        return {'signals': got['signals'], 'missing_pieces': missing}
