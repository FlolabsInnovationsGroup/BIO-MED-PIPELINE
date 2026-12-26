"""Table files (CSV, TSV, TXT) from devices whose export format no maker documents: a person says once what each column is.

    look -> the columns and first rows, nothing stored
    take -> the same file with a layout: which row holds the names, how time is written, and metric + unit per column

Nothing is guessed: a column without a metric and a unit is not read, and the file itself stays as the original. A layout
is saved per device, never changed afterwards, and offered again only for files with exactly the same column names.

Two shapes: 'signal' (one row per sample: insoles, motion sensors, breath by breath) and 'rows' (one row per test, swing or
session). Empty cells stay empty; a cell that is not a number is counted, not replaced.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import re
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import device_registry
from .base import Device
from .canonical import METRICS, UNITS, Session, UnitError, Value, convert, standardize
from .exports import ExportError
from .recordings import ParsedFile, Recording, Series

CONNECTOR = 'table_file'
MAX_BYTES = 100 * 1024 * 1024
MAX_ROWS, MAX_VALUES = 2_000_000, 6_000_000
MAX_TESTS = 5000                               # rows of a 'rows' table: each one becomes a session
UTC = dt.timezone.utc
FORMATS = {'iso': 'Date and time, year first (2026-12-31 14:05:00)', 'dmy': 'Date and time, day first (31/12/2026 14:05:00)',
           'mdy': 'Date and time, month first (12/31/2026 14:05:00)', 'unix_s': 'Unix time in seconds', 'unix_ms': 'Unix time in milliseconds',
           'elapsed_s': 'Seconds since the start', 'elapsed_ms': 'Milliseconds since the start', 'elapsed_clock': 'Time since the start (h:mm:ss)',
           'none': 'No time column: a fixed number of samples per second'}
GROUPED = re.compile(r'[-+]?\d{1,3}(\.\d{3})+(,\d+)?')
RELATIVE = ('elapsed_s', 'elapsed_ms', 'elapsed_clock', 'none')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS connector_table_layouts (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, device_row INTEGER, columns_key TEXT NOT NULL, layout TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS connector_table_files (
  original_id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), layout_id TEXT NOT NULL, tz TEXT NOT NULL, start_at TEXT);
'''


class Column(BaseModel):
    model_config = ConfigDict(extra='forbid')
    column: int = Field(ge=0, le=999)
    metric: str = Field(max_length=60)
    unit: str = Field(max_length=20)

    @model_validator(mode='after')
    def known(self):
        if self.metric not in METRICS:
            raise ValueError(f'Unknown measurement {self.metric}.')
        try:
            convert(0, self.unit, METRICS[self.metric].unit)
        except UnitError as exc:
            raise ValueError(str(exc)) from None
        return self


class Layout(BaseModel):
    model_config = ConfigDict(extra='forbid')
    shape: Literal['signal', 'rows']
    header_line: int = Field(ge=1, le=200)                 # line with the column names, counted from 1
    skip_after: int = Field(default=0, ge=0, le=20)        # lines after it without data (often the units)
    delimiter: Literal[',', ';', '\t', '|']
    decimal: Literal['.', ',']
    time_format: Literal['iso', 'dmy', 'mdy', 'unix_s', 'unix_ms', 'elapsed_s', 'elapsed_ms', 'elapsed_clock', 'none']
    time_column: int | None = Field(default=None, ge=0, le=999)
    clock_column: int | None = Field(default=None, ge=0, le=999)      # when date and time stand in two columns
    hz: float | None = Field(default=None, gt=0, le=20_000)
    columns: list[Column] = Field(min_length=1, max_length=64)
    device_row: int | None = Field(default=None, ge=1, le=72)
    name: str = Field(min_length=1, max_length=80)

    @model_validator(mode='after')
    def fits(self):
        if (self.time_format == 'none') != (self.time_column is None):
            raise ValueError('Name the time column, or say that there is none.')
        if self.time_format == 'none' and (not self.hz or self.shape == 'rows'):
            raise ValueError('Without a time column a signal needs its samples per second; a table of tests needs a date.')
        if self.shape == 'rows' and self.time_format in RELATIVE:
            raise ValueError('A table of tests needs the date of each test.')
        if self.delimiter == self.decimal:
            raise ValueError('The same sign cannot separate columns and decimals.')
        used = [c.column for c in self.columns]
        if len(set(used)) != len(used) or self.time_column in used or self.clock_column in used:
            raise ValueError('A column can have one meaning only.')
        if self.shape == 'rows' and len({c.metric for c in self.columns}) != len(self.columns):
            raise ValueError('In a table of tests each measurement can stand once.')
        return self


def metric_choices() -> list[dict]:
    """Measurements and the units each can come in."""
    return [{'metric': k, 'domain': m.domain, 'unit': m.unit, 'units': [m.unit, *sorted({a for a, b in UNITS if b == m.unit} - {m.unit})]}
            for k, m in sorted(METRICS.items())]


def text_of(data: bytes, name: str) -> str:
    if len(data) > MAX_BYTES:
        raise ExportError(f'{name}: larger than {MAX_BYTES // 1024 ** 2} MB. Export a shorter part.')
    try:
        text = data.decode('utf-16') if data[:2] in (b'\xff\xfe', b'\xfe\xff') else data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('cp1252', 'replace')
    if '\x00' in text[:4096]:
        raise ExportError(f'{name}: not a text file. Export it as CSV or TXT from the maker\'s program.')
    return text


def columns_key(header: list[str]) -> str:
    return hashlib.sha256('\x1f'.join(c.strip().lower() for c in header).encode()).hexdigest()


def look(data: bytes, name: str) -> dict:
    """The first lines cut into columns: the separator that gives the same number of columns on most lines."""
    lines = text_of(data, name).splitlines()[:60]
    best = (0, 1, ',')
    for sep in '\t;,|':
        widths = [len(r) for r in csv.reader(lines, delimiter=sep) if r]
        top = max(set(widths), key=lambda w: (widths.count(w) * (w > 1), w), default=1)
        best = max(best, (widths.count(top) * (top > 1), top, sep))
    n, width, sep = best
    if not n:
        raise ExportError(f'{name}: no columns were found in this file.')
    rows = [next(csv.reader([x], delimiter=sep), []) for x in lines]
    head = next(i for i, r in enumerate(rows) if len(r) == width)
    return {'delimiter': sep, 'header_line': head + 1, 'columns': [c.strip() for c in rows[head]], 'rows': [[c.strip()[:60] for c in r] for r in rows[head + 1:head + 7]],
            'first_lines': [x[:200] for x in lines[:12]], 'columns_key': columns_key(rows[head])}


def header_of(data: bytes, name: str, layout: Layout) -> list[str]:
    lines = text_of(data, name).splitlines()
    return next(csv.reader(lines[layout.header_line - 1:layout.header_line], delimiter=layout.delimiter), [])


def _stamp(text: str, clock: str | None, fmt: str, tz: ZoneInfo) -> dt.datetime:
    text = f'{text.strip()} {clock.strip()}' if clock is not None else text.strip()
    if fmt == 'iso':
        t = dt.datetime.fromisoformat(text.replace('/', '-').replace(',', '.'))
    else:
        day, _, rest = text.replace(',', ' ').replace('T', ' ').partition(' ')
        a, b, y = (int(x) for x in day.replace('.', '/').replace('-', '/').split('/'))
        rest = rest.strip()
        t = dt.datetime.combine(dt.date(y + 2000 if y < 100 else y, *((b, a) if fmt == 'dmy' else (a, b))), dt.time())
        if rest:
            half = rest[-2:].lower() if rest[-2:].lower() in ('am', 'pm') else ''
            clock = (rest[:-2] if half else rest).strip()
            c = dt.time.fromisoformat(f'0{clock}' if clock.index(':') == 1 else clock)
            t = t.replace(hour=c.hour % 12 + 12 * (half == 'pm') if half else c.hour, minute=c.minute, second=c.second, microsecond=c.microsecond)
    return t if t.tzinfo else t.replace(tzinfo=tz)


def read(data: bytes, name: str, layout: Layout, tz_name: str, start: dt.datetime | None = None, synthetic=False) -> tuple[ParsedFile, dict]:
    """-> (the sessions, counts of what was not read). `start`: needed when the file only counts from its own beginning."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001
        raise ExportError(f'Unknown time zone {tz_name[:60]}.') from None
    if layout.time_format in RELATIVE:
        if start is None:
            raise ExportError('This file counts from its own beginning: say when the recording started.')
        start = start if start.tzinfo else start.replace(tzinfo=tz)
    lines = text_of(data, name).splitlines()
    header = header_of(data, name, layout)
    need = [c.column for c in layout.columns] + [c for c in (layout.time_column, layout.clock_column) if c is not None]
    if not header or max(need) >= len(header):
        raise ExportError(f'{name}: line {layout.header_line} has {len(header)} columns; this layout needs {max(need) + 1}.')
    first = layout.header_line + layout.skip_after
    if len(lines) - first > MAX_ROWS or (len(lines) - first) * len(layout.columns) > MAX_VALUES:
        raise ExportError(f'{name}: too many rows. Export a shorter part.')
    seen = {'rows': 0, 'empty': 0, 'not_a_number': 0, 'out_of_range': 0, 'rows_without_time': 0}

    def number(s: str):
        s = s.strip().replace('\u00a0', '')
        if not s or s.lower() in ('nan', 'na', 'n/a', '-', '--', 'null', 'none'):
            seen['empty'] += 1
            return None
        if layout.decimal == ',':                              # 1.234,5 is a number; 12.5 is not, because the point only groups thousands
            s = s.replace('.', '').replace(',', '.') if '.' not in s or GROUPED.fullmatch(s) else 'x'
        try:
            v = float(s)
        except ValueError:
            v = float('nan')
        if v != v or abs(v) == float('inf'):
            seen['not_a_number'] += 1
            return None
        return v

    rows = []                                             # (time, [values])
    for i, row in enumerate(csv.reader(lines[first:], delimiter=layout.delimiter)):
        if not any(c.strip() for c in row):
            continue
        cell = lambda c, r=row: r[c] if c is not None and c < len(r) else ''  # noqa: E731
        raw = cell(layout.time_column)
        try:
            if layout.time_format == 'none':
                t = i / layout.hz
            elif layout.time_format in ('unix_s', 'unix_ms', 'elapsed_s', 'elapsed_ms'):
                t = float(raw.replace(',', '.') if layout.decimal == ',' else raw)
                t = t / 1000 if layout.time_format.endswith('_ms') else t
                t = dt.datetime.fromtimestamp(t, UTC) if layout.time_format.startswith('unix') else t
            elif layout.time_format == 'elapsed_clock':
                t = 0.0
                for part in raw.strip().replace(',', '.').split(':'):
                    t = t * 60 + float(part)
            else:
                t = _stamp(raw, cell(layout.clock_column) if layout.clock_column is not None else None, layout.time_format, tz)
        except (ValueError, OverflowError, OSError):
            seen['rows_without_time'] += 1
            continue
        seen['rows'] += 1
        rows.append((t, [number(cell(c.column)) for c in layout.columns]))
    if not rows:
        raise ExportError(f'{name}: no row has a time in the form you chose.')
    if seen['rows_without_time'] > len(rows):
        raise ExportError(f'{name}: {seen["rows_without_time"]} rows have no time in the form you chose, only {len(rows)} do. Check the time format.')
    device = _device(layout)
    labels = [(header[c.column].strip() or f'column {c.column + 1}') for c in layout.columns]

    def session(key, t, seconds, kind):
        u = t.astimezone(UTC)
        local = u.astimezone(tz)
        return Session(key, kind, local.date().isoformat(), u.isoformat(), local.replace(tzinfo=None).isoformat(), round(local.utcoffset().total_seconds() / 60),
                       seconds, layout.name, synthetic)
    recs = []
    if layout.shape == 'signal':
        if layout.time_format in RELATIVE:
            zero = start
            offsets = [(round(t * 1000, 3), v) for t, v in rows]
        else:
            zero = rows[0][0]
            offsets = [(round((t - zero).total_seconds() * 1000, 3), v) for t, v in rows]
        if any(b[0] < a[0] for a, b in zip(offsets, offsets[1:])):
            raise ExportError(f'{name}: the times go backwards. Check the time column and its form.')
        series = []
        for k, c in enumerate(layout.columns):
            pts = [(t, v[k]) for t, v in offsets if v[k] is not None]
            if pts:
                m = METRICS[c.metric]
                seen['out_of_range'] += sum(not m.low <= convert(v, c.unit, m.unit) <= m.high for _, v in pts)
                series.append(Series(c.metric, labels[k], c.unit, [t for t, _ in pts], [v for _, v in pts], 'Column and unit confirmed by a person.', layout.hz))
        if series:
            recs.append(Recording(session(f'table:{hashlib.sha256(data).hexdigest()[:32]}', zero, round(offsets[-1][0] / 1000, 3) or None, 'recording'), [], series))
    else:
        if len(rows) > MAX_TESTS:
            raise ExportError(f'{name}: {len(rows)} rows of tests; up to {MAX_TESTS} are read at once. If each row is a sample, choose "one row per sample".')
        same: dict = {}
        for t, vals in rows:
            n = same[t] = same.get(t, -1) + 1                 # two tests in the same second stay two
            values = [standardize(Value(c.metric, labels[k], v, c.unit, meta={'mapping': 'confirmed by a person'})) for k, (c, v) in enumerate(zip(layout.columns, vals)) if v is not None]
            seen['out_of_range'] += sum(v.quality == 'rejected' for v in values)
            if values:
                recs.append(Recording(session(f'table:{layout.name}:{t.astimezone(UTC).isoformat()}:{n}', t, None, 'recording'), values, []))
    if not recs:
        raise ExportError(f'{name}: the chosen columns hold no numbers.')
    return ParsedFile(CONNECTOR, device, recs), seen


def _device(layout: Layout) -> Device | None:
    if layout.device_row is None:
        return None
    d = next(d for d in device_registry.load()['devices'] if d['row'] == layout.device_row)
    return Device(f'{d["manufacturer"]} {d["model"]}', None, d['manufacturer'], d['model'], row=layout.device_row)


def save(db, layout: Layout, header: list[str], now: str) -> str:
    """The id comes from the content, so the same layout is saved once and a saved one never changes."""
    body = json.dumps({**layout.model_dump(), 'header': [c.strip() for c in header]}, sort_keys=True, ensure_ascii=False)
    lid = hashlib.sha256(body.encode()).hexdigest()[:24]
    db.execute('INSERT OR IGNORE INTO connector_table_layouts VALUES(?,?,?,?,?,?)', (lid, layout.name, layout.device_row, columns_key(header), body, now))
    return lid


def saved(db, key: str | None = None) -> list[dict]:
    rows = db.execute('SELECT * FROM connector_table_layouts' + (' WHERE columns_key=?' if key else '') + ' ORDER BY created_at DESC, rowid DESC LIMIT 100', (key,) if key else ())
    return [{'id': r['id'], 'name': r['name'], 'device_row': r['device_row'], 'created_at': r['created_at'], 'layout': json.loads(r['layout'])} for r in rows]


def one(db, lid: str) -> Layout | None:
    r = db.execute('SELECT layout FROM connector_table_layouts WHERE id=?', (lid,)).fetchone()
    return Layout(**{k: v for k, v in json.loads(r['layout']).items() if k != 'header'}) if r else None
