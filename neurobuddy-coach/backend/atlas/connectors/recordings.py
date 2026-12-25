"""Full recordings from FIT, TCX and GPX files: device, sessions and every recorded sample as the file holds it.

exports.py lists the sessions of a file for the import window. This reader keeps what that list leaves out: the device
(maker, product, serial number), the samples with their own times, and beat-to-beat intervals when the watch recorded
them. Nothing is resampled or filled in: a second without a sample stays without one.
"""
from __future__ import annotations

import datetime as dt
import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .base import Device
from .canonical import Session, Value, standardize
from .exports import ExportError, _gunzip, _local_tag, _utc, _xml_root

EXT = ('.fit', '.tcx', '.gpx')
MAX_MEMBER = 200 * 1024 ** 2
MAX_FILES = 3000
UTC = dt.timezone.utc

# FIT field -> metric. Units come from the file's own profile; these are what each is expected to be.
FIT_RECORD = {'heart_rate': 'heart_rate', 'power': 'power', 'cadence': 'cadence', 'distance': 'activity.distance', 'enhanced_speed': 'speed',
              'speed': 'speed', 'enhanced_altitude': 'altitude', 'altitude': 'altitude', 'temperature': 'temperature.device',
              'position_lat': 'position.latitude', 'position_long': 'position.longitude'}
FIT_SESSION = {'total_timer_time': 'activity.duration', 'total_elapsed_time': 'activity.elapsed', 'total_distance': 'activity.distance',
               'avg_heart_rate': 'heart_rate.mean', 'max_heart_rate': 'heart_rate.max', 'avg_power': 'power.mean',
               'normalized_power': 'power.weighted', 'total_calories': 'activity.energy', 'total_ascent': 'activity.elevation_gain',
               'training_stress_score': 'training.tss'}
# FIT manufacturer -> the connector that owns the data. Others are kept under the general file connector.
MAKERS = {'garmin': 'garmin', 'coros': 'coros', 'coros_byte': 'coros', 'polar_electro': 'polar', 'wahoo_fitness': 'wahoo'}


@dataclass
class Series:
    metric: str
    source_metric: str
    source_unit: str
    t_ms: list[int] = field(default_factory=list)       # milliseconds after the session's start; empty for RR (order only)
    values: list[float] = field(default_factory=list)   # as recorded, in source_unit
    note: str | None = None
    hz: float | None = None                             # the sampling rate, when the source states one


@dataclass
class Recording:
    session: Session
    values: list[Value]
    series: list[Series]


@dataclass
class ParsedFile:
    connector: str
    device: Device | None
    recordings: list[Recording]
    sensors: list[Device] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _aware(t):
    return t.replace(tzinfo=UTC) if isinstance(t, dt.datetime) and t.tzinfo is None else t


def _series(rows, start, end, names, units) -> list[Series]:
    out = {}
    for t, row in rows:
        if not (start <= t <= end):
            continue
        for src, val in row.items():
            metric = names[src]
            if metric in ('speed', 'altitude') and f'enhanced_{src}' in row:
                continue                                      # the same value in a coarser field
            s = out.setdefault(src, Series(metric, src, units.get(src) or ''))
            s.t_ms.append(round((t - start).total_seconds() * 1000))
            s.values.append(val)
    return list(out.values())


def read_fit(data: bytes, name: str, synthetic=False) -> ParsedFile:
    import fitdecode
    ids, infos, sessions, rows, beats, units, offset = {}, [], [], [], [], {}, None
    # 'deg' for positions: semicircles are FIT's way to write degrees in 32 bits (180 / 2**31)
    semi = 180 / 2 ** 31
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.RAISE) as fr:
            for f in fr:
                if not isinstance(f, fitdecode.FitDataMessage):
                    continue
                g = lambda k, fr_=f: fr_.get_value(k, fallback=None)  # noqa: E731
                if f.name == 'file_id' and not ids:
                    ids = {k: g(k) for k in ('type', 'manufacturer', 'product', 'garmin_product', 'serial_number', 'product_name', 'time_created')}
                elif f.name == 'device_info':
                    infos.append({k: g(k) for k in ('device_index', 'manufacturer', 'product', 'garmin_product', 'serial_number', 'product_name')})
                elif f.name == 'session':
                    s = {'start': _aware(g('start_time')), 'sport': g('sport'), 'sub_sport': g('sub_sport'), 'end': _aware(g('timestamp')), 'v': []}
                    for x in f.fields:
                        if x.name in FIT_SESSION and isinstance(x.value, (int, float)):
                            s['v'].append((x.name, x.value, x.units or ''))
                    sessions.append(s)
                elif f.name == 'record':
                    t, row = _aware(g('timestamp')), {}
                    for x in f.fields:
                        if x.name in FIT_RECORD and isinstance(x.value, (int, float)) and x.name not in row:
                            row[x.name] = x.value * semi if x.units == 'semicircles' else x.value
                            units[x.name] = 'deg' if x.units == 'semicircles' else x.units
                    if isinstance(t, dt.datetime) and row:
                        rows.append((t, row))
                elif f.name == 'hrv':
                    for x in f.fields:
                        if x.name == 'time':
                            beats += [v for v in (x.value if isinstance(x.value, (list, tuple)) else [x.value]) if isinstance(v, (int, float))]
                elif f.name == 'activity':
                    ts, lt = g('timestamp'), g('local_timestamp')
                    if isinstance(ts, dt.datetime) and isinstance(lt, (dt.datetime, int)):
                        lt = lt if isinstance(lt, dt.datetime) else dt.datetime(1989, 12, 31) + dt.timedelta(seconds=lt)
                        offset = round((lt.replace(tzinfo=None) - ts.replace(tzinfo=None)).total_seconds() / 60)
    except (fitdecode.FitError, ValueError, TypeError, IndexError) as exc:
        raise ExportError(f'{name}: not a complete FIT file ({type(exc).__name__}: {exc}).') from None
    maker = str(ids.get('manufacturer') or '')
    connector = MAKERS.get(maker, 'activity_file')

    def device(d):
        mk, product = str(d.get('manufacturer') or ''), d.get('garmin_product') or d.get('product')
        if not mk:
            return None
        label = str(d.get('product_name') or f'{mk} {product if product is not None else ""}').strip()
        serial = d.get('serial_number')
        return Device(label, f'fit:{mk}:{serial}' if serial else None, mk, str(d.get('product_name') or '') or None, None,
                      str(product) if product is not None else None)
    main = device(ids)
    sensors = {}
    for i in infos:
        d = device(i)
        if d and d.key and (main is None or d.key != main.key):
            sensors[d.key] = d
    notes, recs = [], []
    for n, s in enumerate(sessions):
        if not isinstance(s['start'], dt.datetime):
            notes.append(f'{name}: a session without a start time was left out.')
            continue
        durations = {k: v for k, v, _ in s['v']}
        secs = durations.get('total_timer_time') or durations.get('total_elapsed_time')
        end = s['end'] if isinstance(s['end'], dt.datetime) and s['end'] >= s['start'] else \
            s['start'] + dt.timedelta(seconds=durations.get('total_elapsed_time') or secs or 0)
        ses = Session(f'fit:{s["start"].isoformat()}', 'activity', (s['start'] + dt.timedelta(minutes=offset or 0)).date().isoformat(),
                      s['start'].isoformat(), (s['start'] + dt.timedelta(minutes=offset)).replace(tzinfo=None).isoformat() if offset is not None else None,
                      offset, secs, f'{s["sport"] or ""} {s["sub_sport"] or ""}'.replace('generic', '').strip(), synthetic)
        vals = [standardize(Value(FIT_SESSION[k], f'session.{k}', v, 'TSS' if k == 'training_stress_score' else u)) for k, v, u in s['v']]
        series = _series(rows, s['start'], end, FIT_RECORD, units)
        if beats and len(sessions) == 1:
            series.append(Series('rr_interval', 'hrv.time', 's', [], beats, 'The file gives the order of the beats, not the time of each one.'))
        recs.append(Recording(ses, vals, series))
        if n == 0 and beats and len(sessions) > 1:
            notes.append(f'{name}: beat intervals were left out because the file has several sessions and does not say which beats belong to which.')
    if not recs:
        notes.append(f'{name}: no session in this FIT file (type {ids.get("type") or "not stated"}).')
    return ParsedFile(connector, main, recs, list(sensors.values()), notes)


def _num(e):
    try:
        return float(e.text)
    except (TypeError, ValueError, AttributeError):
        return None


def _track(prefix, key, label, pts, vals, synthetic) -> Recording | None:
    """pts: [(time, {source: value})] in file order."""
    names = {'hr': 'heart_rate', 'cadence': 'cadence', 'watts': 'power', 'ele': 'altitude', 'distance': 'activity.distance',
             'lat': 'position.latitude', 'lon': 'position.longitude'}
    units = {'hr': 'bpm', 'cadence': 'rpm', 'watts': 'watts', 'ele': 'm', 'distance': 'm', 'lat': 'deg', 'lon': 'deg'}
    if not pts:
        return None
    pts = sorted(pts, key=lambda p: p[0])
    start, end = pts[0][0], pts[-1][0]
    ses = Session(f'{prefix}:{(key or start).isoformat()}', 'activity', start.date().isoformat(), start.astimezone(UTC).isoformat(), None, None,
                  (end - start).total_seconds() or None, label, synthetic)
    return Recording(ses, vals, _series(pts, start, end, names, units))


def read_tcx(data: bytes, name: str, synthetic=False) -> ParsedFile:
    root, recs, device = _xml_root(data, name), [], None
    for act in (e for e in root.iter() if _local_tag(e.tag) == 'Activity'):
        pts, secs, dist = [], 0.0, None
        for lap in (e for e in act if _local_tag(e.tag) == 'Lap'):
            for c in lap:
                if _local_tag(c.tag) == 'TotalTimeSeconds':
                    secs += _num(c) or 0
                elif _local_tag(c.tag) == 'DistanceMeters' and _num(c) is not None:
                    dist = (dist or 0) + _num(c)
        for p in (e for e in act.iter() if _local_tag(e.tag) == 'Trackpoint'):
            t, row = None, {}
            for e in p.iter():
                tag = _local_tag(e.tag)
                if tag == 'Time':
                    t = _utc(e.text)
                elif tag == 'HeartRateBpm':
                    row['hr'] = next((_num(c) for c in e if _local_tag(c.tag) == 'Value'), None)
                elif tag in ('Cadence', 'RunCadence'):
                    row['cadence'] = _num(e)
                else:
                    key = {'Watts': 'watts', 'AltitudeMeters': 'ele', 'DistanceMeters': 'distance', 'LatitudeDegrees': 'lat', 'LongitudeDegrees': 'lon'}.get(tag)
                    if key:
                        row[key] = _num(e)
            row = {k: v for k, v in row.items() if v is not None}
            if t and row:
                pts.append((t, row))
        vals = [standardize(Value('activity.duration', 'Lap.TotalTimeSeconds', secs, 's'))] if secs else []
        if dist is not None:
            vals.append(standardize(Value('activity.distance', 'Lap.DistanceMeters', dist, 'm')))
        start = next((_utc(e.text) for e in act if _local_tag(e.tag) == 'Id' and e.text), None)
        rec = _track('tcx', start, act.get('Sport') or '', pts, vals, synthetic)
        if rec is None and start and vals:
            rec = Recording(Session(f'tcx:{start.isoformat()}', 'activity', start.date().isoformat(), start.astimezone(UTC).isoformat(), None, None,
                                    secs or None, act.get('Sport') or '', synthetic), vals, [])
        if rec:
            if secs:
                rec.session.duration_s = secs
            recs.append(rec)
        for c in (e for e in act if _local_tag(e.tag) == 'Creator'):
            f = {_local_tag(x.tag): (x.text or '').strip() for x in c}
            if f.get('Name'):
                unit = f.get('UnitId')
                device = Device(f['Name'], f'tcx:{f["Name"]}:{unit}' if unit and unit != '0' else None, None, f['Name'])
    return ParsedFile('activity_file', device, recs, [], [] if recs else [f'{name}: no activity with a time was found.'])


def read_gpx(data: bytes, name: str, synthetic=False) -> ParsedFile:
    root, recs = _xml_root(data, name), []
    for trk in (e for e in root.iter() if _local_tag(e.tag) == 'trk'):
        pts = []
        label = next((e.text for e in trk if _local_tag(e.tag) == 'type' and e.text), '') or ''
        for p in (e for e in trk.iter() if _local_tag(e.tag) == 'trkpt'):
            t, row = None, {}
            try:
                row['lat'], row['lon'] = float(p.get('lat')), float(p.get('lon'))
            except (TypeError, ValueError):
                row = {}
            for e in p.iter():
                tag = _local_tag(e.tag)
                if tag == 'time':
                    t = _utc(e.text)
                elif tag in ('ele', 'hr', 'cad', 'power'):
                    row[{'cad': 'cadence', 'power': 'watts'}.get(tag, tag)] = _num(e)
            row = {k: v for k, v in row.items() if v is not None}
            if t and row:
                pts.append((t, row))
        rec = _track('gpx', None, label, pts, [], synthetic)
        if rec:
            recs.append(rec)
    return ParsedFile('activity_file', None, recs, [], [] if recs else [f'{name}: no track with times was found.'])


def read(data: bytes, name: str, synthetic=False) -> ParsedFile:
    low = name.lower()
    if low.endswith('.gz'):
        return read(_gunzip(data, name), name[:-3], synthetic)
    return {'.fit': read_fit, '.tcx': read_tcx, '.gpx': read_gpx}[low[-4:]](data, Path(name).name, synthetic)


def is_recording(name: str) -> bool:
    low = name.lower()
    return low.removesuffix('.gz').endswith(EXT)


def members(path: Path, name: str):
    """(name, bytes) of every activity file: the file itself, or those in a zip (and in the zips inside it, as Garmin does)."""
    if is_recording(name):
        if path.stat().st_size <= MAX_MEMBER:
            yield name, path.read_bytes()
        return
    if not zipfile.is_zipfile(path):
        return
    n = 0
    with zipfile.ZipFile(path) as zf:
        for i in zf.infolist():
            if n >= MAX_FILES or i.file_size > MAX_MEMBER:
                continue
            if is_recording(i.filename):
                n += 1
                yield i.filename, zf.read(i)
            elif i.filename.lower().endswith('.zip'):
                try:
                    with zipfile.ZipFile(io.BytesIO(zf.read(i))) as inner:
                        for j in inner.infolist():
                            if n < MAX_FILES and is_recording(j.filename) and j.file_size <= MAX_MEMBER:
                                n += 1
                                yield j.filename, inner.read(j)
                except zipfile.BadZipFile:
                    continue
