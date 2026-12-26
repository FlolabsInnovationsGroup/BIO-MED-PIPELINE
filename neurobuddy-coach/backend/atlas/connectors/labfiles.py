"""Recordings from laboratory and medical devices: EDF/BDF, XDF (Lab Streaming Layer), OpenSignals text (PLUX), OpenBCI
text and Empatica Avro. Each format is one that its maker documents, and a file says itself what each channel is.

A channel whose name or unit is not known is left out and named in the notes; the original keeps it. Lost samples are found
from the counters or times in the file and stay lost. Values keep the unit of the file; raw converter counts are not turned
into volts, because the factor belongs to the sensor and is not in the file.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import logging
import re
import zipfile
from collections import Counter
from pathlib import Path

import numpy as np

from .base import Device
from .canonical import METRICS, Session, UnitError, convert
from .exports import ExportError
from .recordings import MAX_FILES, MAX_MEMBER, ParsedFile, Recording, Series

MAX_VALUES = 12_000_000                       # about 8 hours of three channels at 130 Hz, or 1.6 hours of eight at 250 Hz
UTC = dt.timezone.utc
CONNECTOR = 'lab_file'

UNIT = {'uv': 'uV', 'µv': 'uV', 'μv': 'uV', 'microvolt': 'uV', 'microvolts': 'uV', 'mv': 'mV', 'millivolt': 'mV', 'millivolts': 'mV', 'v': 'V',
        'volt': 'V', 'volts': 'V', 'nv': 'nV', 'g': 'g', 'mg': 'mg', 'm/s^2': 'm/s2', 'm/s2': 'm/s2', 'm/s²': 'm/s2', 'deg/s': 'deg/s', 'dps': 'deg/s', '°/s': 'deg/s',
        'rad/s': 'rad/s', 'bpm': 'bpm', '1/min': '1/min', '%': '%', 'us': 'uS', 'µs': 'uS', 'μs': 'uS', 'microsiemens': 'uS', 'degc': 'degC', '°c': 'degC', 'c': 'degC'}
TEN_TWENTY = re.compile(r'(fp|af|f|fc|ft|t|c|cp|tp|p|po|o)(z|\d{1,2})', re.I)
# first match wins. (pattern, metric with a physical unit, metric for the device's own scale)
KINDS = [(re.compile(p, re.I), m, raw) for p, m, raw in (
    (r'acc(el\w*)?\b|acc[_ ]?[xyz]\b', 'acceleration.', None), (r'gyr(o\w*)?\b|gyr[_ ]?[xyz]\b|angular', 'angular_velocity.', None),
    (r'\bemg', 'emg', 'emg.raw'), (r'\b(ecg|ekg)', 'ecg', 'ecg.raw'), (r'\b(eda|gsr)\b|electrodermal|skin.?cond', 'eda', 'eda.raw'),
    (r'spo2|sao2', 'spo2', None), (r'\b(ppg|bvp)|pleth', None, 'ppg'), (r'\bresp|thora|abdom|breath', None, 'respiration'),
    (r'\beeg', 'eeg', 'eeg.raw'), (r'\b(hr|heart.?rate)\b', 'heart_rate', None))]


def channel(label: str, unit: str, kind: str = '') -> tuple[str, str] | None:
    """(metric, unit) of a channel, from its own name, unit and stream type. None: not known well enough to use."""
    text, u = f'{label} {kind}'.replace('_', ' ').replace('-', ' '), UNIT.get(unit.strip().lower())
    hit = next(((m, raw) for p, m, raw in KINDS if p.search(text)), None)
    if hit is None and u in ('uV', 'mV', 'V', 'nV') and TEN_TWENTY.fullmatch(re.sub(r'(?i)[- ](ref|a1|a2|m1|m2|le|avg)$', '', label.strip())):
        hit = ('eeg', None)
    if hit is None:
        return None
    m, raw = hit
    if m and m.endswith('.'):
        axis = re.search(r'(?:^|[^a-z])([xyz])(?:$|[^a-z])|(?:acc|gyr|gyro|accel|accelerometer|gyroscope)([xyz])\b', text, re.I)
        if not axis:
            return None
        m += (axis[1] or axis[2]).lower()
    if m and u:
        try:
            convert(0, u, METRICS[m].unit)
            return m, u
        except UnitError:
            pass
    return (raw, unit.strip() or 'a.u.') if raw and (not u or not m) else None


def _times(n: int, hz: float, first=0.0) -> list[float]:
    return np.round(first + np.arange(n) * 1000.0 / hz, 3).tolist()


def _counted(counter: np.ndarray, cycle: int, step: int, hz: float, stamps_s: np.ndarray | None = None) -> np.ndarray:
    """Sample times (ms) from the device's own running number, which starts again after `cycle`. Numbers that are missing are
    lost samples: the times jump over them. A loss of whole cycles shows only in the clock, when the file has one."""
    jump = np.diff(counter.astype(np.int64)) % cycle
    jump = np.where(jump == 0, cycle, jump) / step
    if stamps_s is not None and len(stamps_s) > 1:
        whole = cycle / step
        jump += whole * np.maximum(0, np.round((np.diff(stamps_s) * hz - jump) / whole))
    return np.round(np.concatenate([[0.0], np.cumsum(jump)]) * 1000.0 / hz, 3)


def _limit(n, name):
    if n > MAX_VALUES:
        raise ExportError(f'{name}: {n:,} samples. One file can hold up to {MAX_VALUES:,} here; export a shorter part.')


def _left_out(name, labels) -> list[str]:
    return [f'{name}: these channels are kept in the original but not read, because their name or unit is not known: {", ".join(sorted(set(labels)))}.'] if labels else []


def _session(data, start: dt.datetime, seconds, label, synthetic, offset=None) -> Session:
    """`start` with a time zone gives UTC; without one the file does not say it, and UTC stays empty."""
    key = f'lab:{hashlib.sha256(data).hexdigest()[:32]}'
    if start.tzinfo is None:
        return Session(key, 'recording', start.date().isoformat(), None, start.isoformat(), None, seconds, label, synthetic)
    if offset is None and start.utcoffset():
        offset = round(start.utcoffset().total_seconds() / 60)
    u = start.astimezone(UTC)
    local = (u + dt.timedelta(minutes=offset or 0)).replace(tzinfo=None)
    return Session(key, 'recording', local.date().isoformat(), u.isoformat(), local.isoformat() if offset is not None else None, offset, seconds, label, synthetic)


# ---------------------------------------------------------------- EDF and BDF
def read_edf(data: bytes, name: str, synthetic=False) -> ParsedFile:
    """European Data Format (edfplus.info): blocks of 16-bit samples (BDF: 24-bit) with a linear scale for each channel."""
    bdf = data[:1] == b'\xff'
    try:
        head = data[:256].decode('latin-1')
        at = lambda a, n: head[a:a + n].strip()  # noqa: E731
        ns, blocks, block_s, plus = int(at(252, 4)), int(at(236, 8)), float(at(244, 8)), at(192, 44)
        day, clock = (re.findall(r'\d\d', at(a, 8)) for a in (168, 176))
        d, m, y = (int(x) for x in day)
        start = dt.datetime(1900 + y if y >= 85 else 2000 + y, m, d, *(int(x) for x in clock))
        text = data[256:256 + 256 * ns].decode('latin-1')
        cols, pos = {}, 0
        for key, width in (('label', 16), ('transducer', 80), ('unit', 8), ('pmin', 8), ('pmax', 8), ('dmin', 8), ('dmax', 8), ('filter', 80), ('n', 8)):
            cols[key] = [text[pos + i * width:pos + (i + 1) * width].strip() for i in range(ns)]
            pos += ns * width
        per = [int(x) for x in cols['n']]
        scale = [tuple(float(cols[k][i]) for k in ('pmin', 'pmax', 'dmin', 'dmax')) for i in range(ns)]
    except (ValueError, TypeError, IndexError) as exc:
        raise ExportError(f'{name}: the EDF header cannot be read ({exc}).') from None
    if plus.startswith(('EDF+D', 'BDF+D')):
        raise ExportError(f'{name}: this EDF+ file has pauses inside (EDF+D), which this reader does not support. Export it as one unbroken recording.')
    size, row = 3 if bdf else 2, sum(per)
    body = np.frombuffer(data, np.uint8, offset=256 * (ns + 1))
    have = len(body) // (row * size) if row else 0
    notes = []
    if blocks != have:
        if blocks > have:
            notes.append(f'{name}: the header promises {blocks} blocks and the file holds {have}. Only what is there was read.')
        elif blocks < 0:
            blocks = have
        have = min(have, blocks)
    if not have or block_s <= 0:
        raise ExportError(f'{name}: no signal in this file.')
    body = body[:have * row * size].reshape(have, row, size)
    if bdf:
        wide = body.astype(np.int32)
        raw = ((wide[..., 0] | wide[..., 1] << 8 | wide[..., 2] << 16) ^ 0x800000) - 0x800000
    else:
        raw = body.copy().view('<i2')[..., 0]
    series, unread, col, total = [], [], 0, 0
    for i, n in enumerate(per):
        part, label, unit = raw[:, col:col + n], cols['label'][i], cols['unit'][i]
        col += n
        if 'annotations' in label.lower():
            continue
        got, (p0, p1, d0, d1) = channel(label, unit, cols['transducer'][i]), scale[i]
        if got is None or n == 0 or d1 == d0:
            unread.append(label or f'channel {i + 1}')
            continue
        total += part.size
        _limit(total, name)
        hz = n / block_s
        series.append(Series(got[0], label, got[1], _times(part.size, hz), ((part.reshape(-1) - d0) * (p1 - p0) / (d1 - d0) + p0).tolist(), None, hz))
    if start.date() == dt.date(1985, 1, 1):
        notes.append(f'{name}: the date in the file is 1 January 1985, which EDF uses when the real date was removed.')
    rec = Recording(_session(data, start, have * block_s, 'BDF recording' if bdf else 'EDF recording', synthetic), [], series)
    return ParsedFile(CONNECTOR, None, [rec] if series else [], [], notes + _left_out(name, unread))


# ---------------------------------------------------------------- OpenSignals (PLUX)
PLUX = {'ECG': 'ecg.raw', 'EMG': 'emg.raw', 'EDA': 'eda.raw', 'BVP': 'ppg', 'RESPIRATION': 'respiration', 'RESP': 'respiration', 'PZT': 'respiration', 'RIP': 'respiration',
        'EEG': 'eeg.raw'}


def read_opensignals(data: bytes, name: str, synthetic=False) -> ParsedFile:
    """OpenSignals (r)evolution text file: a JSON line describes each device and column, then tab-separated samples."""
    lines = data.split(b'\n', 3)
    try:
        doc = json.loads(lines[1].decode('utf-8').lstrip('# '))
        if not lines[2].startswith(b'# EndOfHeader'):
            raise ValueError('no end of the header')
        devices = sorted(doc.items(), key=lambda kv: kv[1].get('position', 0))
        table = np.loadtxt(io.BytesIO(lines[3]), ndmin=2)
        first = devices[0][1]
        start = dt.datetime.strptime(f'{first["date"]} {first["time"]}', '%Y-%m-%d %H:%M:%S.%f' if '.' in first['time'] else '%Y-%m-%d %H:%M:%S')
        if table.shape[0] < 2 or table.shape[1] < sum(len(d['column']) for _, d in devices):
            raise ValueError('columns are missing')
    except (ValueError, KeyError, IndexError, AttributeError, TypeError) as exc:
        raise ExportError(f'{name}: not a complete OpenSignals text file ({type(exc).__name__}: {str(exc)[:120]}).') from None
    if any(d.get('convertedValues') for _, d in devices):
        raise ExportError(f'{name}: this file holds converted values but does not say in which unit. Export the raw file from OpenSignals, or use the table import and name the unit.')
    _limit(table.size, name)
    series, unread, found, col = [], [], [], 0
    for mac, d in devices:
        columns, hz = d['column'], float(d['sampling rate'])
        block = table[:, col:col + len(columns)]
        col += len(columns)
        seq = block[:, columns.index('nSeq')] if 'nSeq' in columns else None
        t = _counted(seq, 16 if seq.max() <= 15 else 65536, 1, hz) if seq is not None else np.asarray(_times(len(block), hz))
        found.append(Device(str(d.get('device') or 'PLUX device'), f'plux:{mac}', 'PLUX', str(d.get('device') or '') or None))
        channels = len(d['sensor'])
        for i, sensor in enumerate(d['sensor']):
            label, metric = str(columns[len(columns) - channels + i]), PLUX.get(str(sensor).upper())
            if metric is None:
                unread.append(f'{label} ({sensor})')
                continue
            bits = d.get('resolution') or []
            series.append(Series(metric, f'{mac} {label} ({sensor})', 'count', t.tolist(), block[:, len(columns) - channels + i].tolist(),
                                 f'Converter counts{f" ({bits[i]} bit)" if i < len(bits) else ""}, not converted to a physical unit.', hz))
    rec = Recording(_session(data, start, len(table) / float(first['sampling rate']), 'OpenSignals recording', synthetic), [], series)
    return ParsedFile(CONNECTOR, found[0], [rec] if series else [], found[1:], _left_out(name, unread))


# ---------------------------------------------------------------- OpenBCI
def read_openbci(data: bytes, name: str, synthetic=False) -> ParsedFile:
    """OpenBCI GUI 5 and later: '%' header lines, a line of column names, then one line per sample. Microvolts from BrainFlow."""
    lines = data.decode('utf-8', 'replace').splitlines()
    head = [x for x in lines[:20] if x.startswith('%')]
    field = lambda word: next((x.split('=', 1)[1].strip() for x in head if word in x and '=' in x), '')  # noqa: E731
    try:
        hz = float(field('Sample Rate').split()[0])
        cols = [c.strip() for c in lines[len(head)].split(',')]
        exg = [i for i, c in enumerate(cols) if c.startswith('EXG Channel')]
        accel = [i for i, c in enumerate(cols) if c.startswith('Accel Channel')]
        idx, stamp, use = cols.index('Sample Index'), cols.index('Timestamp'), [*exg, *accel]
        _limit((len(lines) - len(head)) * len(use), name)
        table = np.loadtxt(lines[len(head) + 1:], delimiter=',', usecols=[idx, stamp, *use], ndmin=2)
        if len(table) < 2 or not exg:
            raise ValueError('no samples')
        stamps = table[:, 1] / (1000 if table[0, 1] > 1e11 else 1)         # seconds; the maker's own sample file has milliseconds
        start = dt.datetime.fromtimestamp(stamps[0], UTC)
    except (ValueError, IndexError, OverflowError, OSError) as exc:
        raise ExportError(f'{name}: not a complete OpenBCI file ({str(exc)[:120]}).') from None
    board = re.sub(r'^.*Board', '', field('Board').replace('$', '.').split('.')[-1])
    counter = table[:, 0]
    steps = Counter((np.diff(counter) % 256).astype(int).tolist())
    step, common = steps.most_common(1)[0]
    if counter.max() > 255 or step not in (1, 2) or common < 0.5 * len(counter):
        raise ExportError(f'{name}: the sample numbers do not run the way this reader knows (0 to 255). Export from an OpenBCI Cyton board.')
    t, notes = _counted(counter, 256, step, hz, stamps).tolist(), []
    series = [Series('exg', cols[i], 'uV', t, table[:, 2 + k].tolist(), 'The file does not say where the electrode was: brain, heart or muscle.', hz) for k, i in enumerate(exg)]
    for k, i in enumerate(accel[:3]):                          # the board repeats its last motion value between two readings
        series.append(Series(f'acceleration.{"xyz"[k]}', cols[i], 'g', t, table[:, 2 + len(exg) + k].tolist(), None, hz))
    dev = Device(f'OpenBCI {"Cyton" if "Cyton" in board else board}'.strip(), None, 'OpenBCI', 'Cyton' if 'Cyton' in board else None)
    return ParsedFile(CONNECTOR, dev, [Recording(_session(data, start, round(t[-1] / 1000 + 1 / hz, 3), 'OpenBCI recording', synthetic), [], series)], [], notes)


class _Faults(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.seen = False

    def emit(self, record):
        self.seen = True


# ---------------------------------------------------------------- XDF (Lab Streaming Layer)
def read_xdf(data: bytes, name: str, synthetic=False) -> ParsedFile:
    """Streams that LabRecorder saved. pyxdf puts all streams on the recorder's clock and evens out transport jitter."""
    import pyxdf
    one = lambda d, *path: _dig(d, path)  # noqa: E731
    log, faults = logging.getLogger('pyxdf'), _Faults()       # pyxdf reads what it can of a broken file and only writes that to its log
    log.addHandler(faults)
    try:
        streams, header = pyxdf.load_xdf(io.BytesIO(data))
        when = one(header, 'info', 'datetime')
    except Exception as exc:  # noqa: BLE001 - a broken file raises many kinds of error here
        raise ExportError(f'{name}: not a complete XDF file ({type(exc).__name__}).') from None
    finally:
        log.removeHandler(faults)
    try:
        start = dt.datetime.fromisoformat(str(when))
    except ValueError:
        raise ExportError(f'{name}: the file does not say on which day it was recorded, so it cannot be placed. Record with LabRecorder, which writes the date.') from None
    good = [s for s in streams if len(s['time_stamps']) and isinstance(s['time_series'], np.ndarray)]
    zero = min((float(s['time_stamps'][0]) for s in good), default=0.0)
    series, unread, sensors, last, total = [], [], [], 0.0, 0
    for s in streams:
        label, kind = str(one(s, 'info', 'name') or 'stream'), str(one(s, 'info', 'type') or '')
        if all(s is not g for g in good):
            if len(s['time_stamps']):
                unread.append(f'{label} ({kind})')
            continue
        hz = float(one(s, 'info', 'nominal_srate') or 0) or None
        listed = one(s, 'info', 'desc', 'channels')
        chans = listed.get('channel') or [] if isinstance(listed, dict) else []
        t = np.round((np.asarray(s['time_stamps'], float) - zero) * 1000, 3)
        used = 0
        for i in range(s['time_series'].shape[1]):
            c = chans[i] if i < len(chans) and isinstance(chans[i], dict) else {}
            ch = str(_dig(c, ('label',)) or f'channel {i + 1}')
            got = channel(ch, str(_dig(c, ('unit',)) or ''), f'{_dig(c, ("type",)) or ""} {kind}')
            if got is None:
                unread.append(f'{label}: {ch}')
                continue
            v = np.asarray(s['time_series'][:, i], float)
            ok = np.isfinite(v)
            total += int(ok.sum())
            _limit(total, name)
            series.append(Series(got[0], f'{label}: {ch}', got[1], t[ok].tolist(), v[ok].tolist(), 'Times on the recorder\'s clock, evened out by the XDF reader.', hz))
            used += 1
        if used:
            last = max(last, float(t[-1]))
            source = _dig(s, ('info', 'source_id'))
            sensors.append(Device(label, f'lsl:{source}' if source else None))
    if not series:
        return ParsedFile(CONNECTOR, None, [], [], _left_out(name, unread) or [f'{name}: no signal in this file.'])
    rec = Recording(_session(data, start, round(last / 1000, 3), 'LSL recording', synthetic), [], series)
    return ParsedFile(CONNECTOR, sensors[0], [rec], sensors[1:],
                      [f'{name}: the start is the time the recorder wrote into the file; the first sample can be a moment later.',
                       *([f'{name}: the file is damaged or breaks off. Only the part before that was read.'] if faults.seen else []), *_left_out(name, unread)])


def _dig(d, path):
    """XDF headers are XML turned into lists of one."""
    for p in path:
        d = d.get(p) if isinstance(d, dict) else None
        if isinstance(d, list):
            d = d[0] if d else None
    return d


# ---------------------------------------------------------------- Empatica EmbracePlus
def read_empatica(data: bytes, name: str, synthetic=False) -> ParsedFile:
    """The Avro files of the Empatica cloud (one uninterrupted stretch of up to about 30 minutes each)."""
    import fastavro
    try:
        doc = next(iter(fastavro.reader(io.BytesIO(data))))
        raw, version = doc['rawData'], tuple(int(doc['schemaVersion'][k]) for k in ('major', 'minor', 'patch'))
        offset = int(doc.get('timezone') or 0)                 # seconds
    except Exception as exc:  # noqa: BLE001
        raise ExportError(f'{name}: not an Empatica raw data file ({type(exc).__name__}).') from None
    found, unread, notes = [], [], []                          # (metric, source, unit, hz, start in µs, values)

    def add(metric, source, unit, s, values):
        if values and s.get('samplingFrequency') and s.get('timestampStart'):
            found.append((metric, source, unit, float(s['samplingFrequency']), int(s['timestampStart']), values))
    try:
        for stream, metric, unit in (('accelerometer', 'acceleration', 'g'), ('gyroscope', 'angular_velocity', 'deg/s')):
            s = raw.get(stream) or {}
            if not s.get('x'):
                continue
            p = s['imuParams']
            if version >= (6, 5, 0):
                factor, shift = float(p['conversionFactor']), 0.0
            else:
                factor = (p['physicalMax'] - p['physicalMin']) / (p['digitalMax'] - p['digitalMin'])
                shift = p['physicalMin'] - p['digitalMin'] * factor
            for axis in 'xyz':
                add(f'{metric}.{axis}', f'{stream}.{axis}', unit, s, (np.asarray(s[axis], float) * factor + shift).tolist())
        for stream, metric, unit in (('eda', 'eda', 'uS'), ('temperature', 'temperature.skin', 'degC'), ('bvp', 'ppg', 'nW')):
            add(metric, stream, unit, raw.get(stream) or {}, [float(x) for x in (raw.get(stream) or {}).get('values') or []])
        unread = [k for k in ('steps', 'systolicPeaks', 'tags') if any((raw.get(k) or {}).get(x) for x in ('values', 'peaksTimeNanos', 'tagsTimeMicros'))]
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        raise ExportError(f'{name}: a signal in this Empatica file has another form than this reader knows ({type(exc).__name__}: {exc}).') from None
    if not found:
        return ParsedFile(CONNECTOR, None, [], [], [f'{name}: no signal in this file.'])
    _limit(sum(len(f[5]) for f in found), name)
    zero = min(f[4] for f in found)
    series = [Series(m, src, u, _times(len(v), hz, (t0 - zero) / 1000), v, None, hz) for m, src, u, hz, t0, v in found]
    if unread:
        notes.append(f'{name}: kept in the original but not read: {", ".join(unread)}.')
    serial = str(doc.get('deviceSn') or '') or None
    dev = Device('Empatica EmbracePlus', f'empatica:{serial}' if serial else None, 'Empatica', 'EmbracePlus')
    start = dt.datetime.fromtimestamp(zero / 1e6, UTC)
    return ParsedFile(CONNECTOR, dev, [Recording(_session(data, start, round(max(s.t_ms[-1] for s in series) / 1000, 3), 'Empatica recording', synthetic, round(offset / 60)), [], series)], [], notes)


# ---------------------------------------------------------------- which reader
READERS = {'edf': read_edf, 'xdf': read_xdf, 'opensignals': read_opensignals, 'openbci': read_openbci, 'empatica': read_empatica}


def kind_of(name: str, head: bytes) -> str | None:
    """The format, from the first bytes; the name decides only for EDF, whose first bytes are just a version number."""
    low = name.lower()
    if low.endswith('.edf') and head[:8] == b'0       ' or low.endswith('.bdf') and head[:8] == b'\xffBIOSEMI':
        return 'edf'
    if head[:4] == b'XDF:':
        return 'xdf'
    if head[:4] == b'Obj\x01' and low.endswith('.avro'):
        return 'empatica'
    if head.startswith(b'# OpenSignals Text File Format'):
        return 'opensignals'
    return 'openbci' if head.startswith(b'%OpenBCI Raw') else None


def read(data: bytes, name: str, synthetic=False) -> ParsedFile:
    kind = kind_of(name, data[:64])
    if kind is None:
        raise ExportError(f'{name}: not a laboratory file this reader knows.')
    return READERS[kind](data, Path(name).name, synthetic)


def members(path: Path, name: str):
    """(name, bytes) of every laboratory file: the file itself, or those in a zip."""
    if not zipfile.is_zipfile(path):
        with open(path, 'rb') as fh:
            known = kind_of(name, fh.read(64))
        if known:
            if path.stat().st_size > MAX_MEMBER:
                raise ExportError(f'{name}: larger than {MAX_MEMBER // 1024 ** 2} MB. Export a shorter part.')
            yield name, path.read_bytes()
        return
    with zipfile.ZipFile(path) as zf:
        for i in [i for i in zf.infolist() if i.filename.lower().endswith(('.edf', '.bdf', '.xdf', '.avro', '.txt'))][:MAX_FILES]:
            if i.file_size <= MAX_MEMBER:
                with zf.open(i) as fh:
                    known = kind_of(i.filename, fh.read(64))
                if known:
                    yield i.filename, zf.read(i)


def is_lab(path: Path, name: str) -> bool:
    try:
        return next(members(path, name), None) is not None
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError):
        return False


def listing(name: str) -> dict:
    """What the import window gets for such a file: no sessions to file, because the recording goes to the wearable store."""
    return {'source': CONNECTOR, 'source_name': 'laboratory recording', 'items': [], 'synthetic': 'synthetic' in name.lower(), 'ai_allowed': True,
            'notes': ['This recording goes to the wearable data of the athlete. It is not listed here as a session to file.']}
