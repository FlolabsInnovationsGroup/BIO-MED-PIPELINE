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
from .canonical import METRICS, Mark, Session, UnitError, Value, convert, standardize
from .exports import ExportError, _gunzip, _local_tag, _utc, _xml_root

EXT = ('.fit', '.tcx', '.gpx')
MAX_MEMBER = 200 * 1024 ** 2
MAX_FILES = 3000
UTC = dt.timezone.utc

# FIT field -> metric. Units come from the file's own profile; these are what each is expected to be.
FIT_RECORD = {'heart_rate': 'heart_rate', 'power': 'power', 'cadence': 'cadence', 'fractional_cadence': 'cadence.fraction',
              'distance': 'activity.distance', 'enhanced_speed': 'speed',
              'speed': 'speed', 'enhanced_altitude': 'altitude', 'altitude': 'altitude', 'temperature': 'temperature.device',
              'position_lat': 'position.latitude', 'position_long': 'position.longitude',
              'stance_time': 'ground_contact_time', 'stance_time_balance': 'ground_contact_balance', 'vertical_oscillation': 'vertical_oscillation',
              'vertical_ratio': 'vertical_ratio', 'step_length': 'step_length', 'saturated_hemoglobin_percent': 'smo2',
              'total_hemoglobin_conc': 'total_haemoglobin', 'core_temperature': 'temperature.core', 'enhanced_respiration_rate': 'respiratory_rate'}
# Fields a sensor's own app adds to the watch's file. The maker writes which standard field it is (native_field_num); that is
# used first. These are the documented names without such a number: CORE ("the exact names should be used") and Stryd.
FIT_NATIVE = {3: 'heart_rate', 4: 'cadence', 7: 'power', 39: 'vertical_oscillation', 41: 'ground_contact_time', 54: 'total_haemoglobin', 57: 'smo2',
              83: 'vertical_ratio', 84: 'ground_contact_balance', 85: 'step_length', 139: 'temperature.core'}
FIT_APP = {'skin_temperature': 'temperature.skin', 'core_temperature': 'temperature.core', 'heat_strain_index': 'vendor.heat_strain_index',
           'core_data_quality': 'vendor.core_quality', 'form power': 'power.form', 'air power': 'power.air', 'leg spring stiffness': 'leg_spring_stiffness'}
FIT_UNIT = {'°c': 'C', '°f': 'F', 'watts': 'W', 'milliseconds': 'ms', 'centimeters': 'cm', 'millimeters': 'mm', 'percent': '%', 'breaths/min': '1/min', 'kn/m': 'kN/m',
            'q': 'code', 'rpm': 'rpm', 'bpm': 'bpm', 'g/dl': 'g/dL', 'm/s': 'm/s', 'meters': 'm'}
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
    marks: list[Mark] = field(default_factory=list)      # laps and pauses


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


def _ms(t, start) -> int:
    return round((t - start).total_seconds() * 1000)


def _fit_marks(laps, stops, start, end) -> list[Mark]:
    """The laps and pauses of one session. A lap ends when the button was pressed (trigger "manual") or when the watch
    split by itself. A pause runs from the timer's stop to its next start; one that never starts again is the end."""
    out = []
    for x in laps:
        if isinstance(x['start'], dt.datetime) and isinstance(x['end'], dt.datetime) and start <= x['start'] <= x['end'] and x['start'] < end:
            out.append(Mark('lap', _ms(x['start'], start), _ms(x['end'], start), 'lap', {k: v for k, v in x.items() if k not in ('start', 'end') and v is not None}))
    since = None
    for t, kind in sorted(stops, key=lambda p: p[0]):
        if not start <= t <= end:
            continue
        if kind.startswith('stop'):
            since = since or t
        elif kind == 'start' and since:
            if t > since:
                out.append(Mark('pause', _ms(since, start), _ms(t, start), 'event.timer'))
            since = None
    return out


def _unit(u) -> str:
    return FIT_UNIT.get(str(u or '').strip().lower(), str(u or ''))


def _app_field(x) -> tuple[str, str, str] | None:
    """(metric, name, unit) of a field that a sensor's app added, or None when neither its number nor its name is known."""
    d = x.field_def
    metric = FIT_NATIVE.get(getattr(x.field, 'native_field_num', None)) or FIT_APP.get(str(x.name).lower())
    if metric is None:
        return None
    unit = _unit(x.units)
    try:
        convert(0, unit, METRICS[metric].unit)
    except UnitError:
        return None                                           # a unit nobody knows: the field stays in the original only
    return metric, f'{x.name} (sensor app {d.dev_data_index})', unit


def read_fit(data: bytes, name: str, synthetic=False) -> ParsedFile:
    import fitdecode
    ids, infos, sessions, rows, beats, units, offset, laps, stops = {}, [], [], [], [], {}, None, [], []
    names, unread = dict(FIT_RECORD), set()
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
                        if getattr(x.field_def, 'is_dev', False):
                            got = _app_field(x)
                            if got is None:
                                unread.add(str(x.name))
                            elif isinstance(x.value, (int, float)):
                                names[got[1]], units[got[1]], row[got[1]] = got[0], got[2], x.value
                        elif x.name in FIT_RECORD and isinstance(x.value, (int, float)) and x.name not in row:
                            row[x.name] = x.value * semi if x.units == 'semicircles' else x.value
                            units[x.name] = 'deg' if x.units == 'semicircles' else _unit(x.units)
                    if isinstance(t, dt.datetime) and row:
                        rows.append((t, row))
                elif f.name == 'lap':
                    laps.append({'start': _aware(g('start_time')), 'end': _aware(g('timestamp')), 'trigger': str(g('lap_trigger')) if g('lap_trigger') is not None else None,
                                 'distance_m': g('total_distance'), 'timer_s': g('total_timer_time')})
                elif f.name == 'event' and g('event') == 'timer' and isinstance(g('timestamp'), dt.datetime):
                    stops.append((_aware(g('timestamp')), str(g('event_type'))))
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
        # some watches write the start again as the session's own time, so the elapsed time counts too
        end = max([s['start'] + dt.timedelta(seconds=durations.get('total_elapsed_time') or secs or 0),
                   *([s['end']] if isinstance(s['end'], dt.datetime) else [])])
        ses = Session(f'fit:{s["start"].isoformat()}', 'activity', (s['start'] + dt.timedelta(minutes=offset or 0)).date().isoformat(),
                      s['start'].isoformat(), (s['start'] + dt.timedelta(minutes=offset)).replace(tzinfo=None).isoformat() if offset is not None else None,
                      offset, secs, f'{s["sport"] or ""} {s["sub_sport"] or ""}'.replace('generic', '').strip(), synthetic)
        vals = [standardize(Value(FIT_SESSION[k], f'session.{k}', v, 'TSS' if k == 'training_stress_score' else u)) for k, v, u in s['v']]
        series = _series(rows, s['start'], end, names, units)
        if beats and len(sessions) == 1:
            series.append(Series('rr_interval', 'hrv.time', 's', [], beats, 'The file gives the order of the beats, not the time of each one.'))
        recs.append(Recording(ses, vals, series, _fit_marks(laps, stops, s['start'], end)))
        if n == 0 and beats and len(sessions) > 1:
            notes.append(f'{name}: beat intervals were left out because the file has several sessions and does not say which beats belong to which.')
    if unread:
        notes.append(f'{name}: these fields of a sensor app are kept in the original but not read: {", ".join(sorted(unread))}.')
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
            began = dt.datetime.fromisoformat(rec.session.start_utc)
            for lap in (e for e in act if _local_tag(e.tag) == 'Lap'):
                a, c = _utc(lap.get('StartTime') or ''), {_local_tag(x.tag): x for x in lap}
                took = _num(c['TotalTimeSeconds']) if 'TotalTimeSeconds' in c else None
                if a and took and a + dt.timedelta(seconds=took) > began:                 # the first point can come just after the lap began
                    trigger = (c['TriggerMethod'].text or '').strip().lower() if 'TriggerMethod' in c else None
                    d = {'trigger': trigger, 'distance_m': _num(c['DistanceMeters']) if 'DistanceMeters' in c else None, 'timer_s': took}
                    rec.marks.append(Mark('lap', max(0, _ms(a, began)), _ms(a, began) + round(took * 1000), 'Lap', {k: v for k, v in d.items() if v is not None}))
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
