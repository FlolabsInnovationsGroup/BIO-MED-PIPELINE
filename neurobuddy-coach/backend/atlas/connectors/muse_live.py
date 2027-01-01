"""Muse headband straight into the athlete's Atlas (owner 2026-12-31: "Yes, let us build a connection to muse").

OFF unless the server has ATLAS_MUSE_DIRECT=1, and it stays off until Muse (InteraXon) agrees in writing: docs/MUSE_DIRECT.md.

The athlete's browser (v2/muse.js, Web Bluetooth) sends the headband's raw 12-bit numbers every 5 seconds in numbered pieces, so a
closed tab loses at most the last seconds and a piece sent twice counts once. Here the pieces are put together:
- 256 samples a second, 12 per packet, channels TP9, AF7, AF8, TP10, 0.48828125 microvolts per step. Packets are placed by the
  headband's own counter, which its channels share, never by arrival time.
- A sample counts only when all 4 channels have it. Nothing is filled in and nothing is joined over a loss: the longest complete
  stretch of 30 s or more becomes the EDF, and the text says what was lost.
- The counter is checked against the browser's clock: more than 5% apart is refused.
- The accelerometer (52 Hz) says whether the head moved, as in a Mind Monitor file (mindmonitor.classify)."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import threading
import time
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .mindmonitor import CHANNELS, MindMonitorError, _edf_plus, classify, moving_share

FS, PER_PACKET, ACC_FS = 256, 12, 52
UV = 0.48828125
MIN_S = 30
MAX_PACKETS = 10 * 3600 * FS // PER_PACKET           # 10 h
MAX_PIECES = 9000                                    # 10 h in pieces of 5 s, and some
PIECE_ROWS = 4000
PIECE_BYTES = 512 * 1024
MAX_KEPT = 40                                        # recordings of one athlete within KEEP_DAYS
IDLE_S = 30 * 60                                     # no piece for this long: the tab is gone
KEEP_DAYS = 7
REASONS = ('stop', 'bluetooth')


def enabled() -> bool:
    return os.environ.get('ATLAS_MUSE_DIRECT', '') == '1'


def waiting() -> bool:
    """ATLAS_MUSE_DIRECT=waiting: the athlete's page names the button and says why it does nothing. Every address stays 404."""
    return os.environ.get('ATLAS_MUSE_DIRECT', '') == 'waiting'


class MuseLiveError(ValueError):
    """Said to the athlete as it is."""


def _whole(x, low, high):
    return type(x) is int and low <= x <= high


def check_piece(p) -> dict:
    """{'eeg': [[packet, channel, 12 numbers]], 'acc': [[ms, 3 magnitudes in milli-g]], 'last': [packet, ms]} or MuseLiveError."""
    ok = isinstance(p, dict) and isinstance(p.get('eeg'), list) and isinstance(p.get('acc'), list) and isinstance(p.get('last'), list)
    ok = ok and 0 < len(p['eeg']) <= PIECE_ROWS and len(p['acc']) <= PIECE_ROWS and len(p['last']) == 2
    ok = ok and _whole(p['last'][0], 0, MAX_PACKETS - 1) and _whole(p['last'][1], 0, 2 ** 31)
    ok = ok and all(isinstance(r, list) and len(r) == 2 + PER_PACKET and _whole(r[0], 0, MAX_PACKETS - 1) and _whole(r[1], 0, 3)
                    and all(_whole(v, -2048, 2047) for v in r[2:]) for r in p['eeg'])
    ok = ok and all(isinstance(r, list) and len(r) == 4 and _whole(r[0], 0, 2 ** 31) and all(_whole(v, 0, 100000) for v in r[1:])
                    for r in p['acc'])
    if not ok:
        raise MuseLiveError('This piece of the recording is not readable.')
    return {k: p[k] for k in ('eeg', 'acc', 'last')}


def build(pieces, started: dt.datetime, tz: str | None = None) -> tuple[bytes, str, dict]:
    """-> (EDF bytes, file name, facts). started: when the first packet came, with its time zone."""
    import numpy as np
    eeg, moves, clock = [], [], []
    for p in pieces:                                 # one at a time: 10 hours of numbers as Python lists would not fit in memory
        eeg.append(np.array(p['eeg'], dtype=np.int32))
        moves += p['acc']
        clock.append(p['last'])
    if not eeg:
        raise MuseLiveError('No EEG arrived from the headband.')
    a = np.concatenate(eeg)
    n = int(a[:, 0].max()) + 1
    sig = np.zeros((n, 4, PER_PACKET), dtype=np.int16)
    have = np.zeros((n, 4), dtype=bool)
    sig[a[:, 0], a[:, 1]] = a[:, 2:]
    have[a[:, 0], a[:, 1]] = True
    full = have.all(axis=1)
    edge = np.flatnonzero(np.diff(np.r_[False, full, False].astype(np.int8)))
    starts, ends = edge[::2], edge[1::2]
    seconds = 0
    if len(starts):
        i = int(np.argmax(ends - starts))
        seconds = int(ends[i] - starts[i]) * PER_PACKET // FS
    lost = int(n - full.sum())
    total = n * PER_PACKET / FS
    if seconds < MIN_S:
        raise MuseLiveError(f'The recording is shorter than {MIN_S} seconds.' if total < MIN_S else
                            f'Too much was lost over Bluetooth: no stretch of {MIN_S} seconds is complete. Sit closer to this device.')
    last, ms = max(clock, key=lambda x: x[1])
    fs = last * PER_PACKET / (ms / 1000) if ms else 0
    if abs(fs - FS) / FS > 0.05:
        raise MuseLiveError(f'The headband sent about {fs:.0f} samples a second, not {FS}.')
    first = int(starts[i])
    offset = first * PER_PACKET / FS
    part = sig[first:int(ends[i])].transpose(1, 0, 2).reshape(4, -1)[:, :seconds * FS] * UV
    acc = [v / 1000 for r in sorted(moves) if offset <= r[0] / 1000 < offset + seconds for v in r[1:]]
    kind = classify(seconds, [], moving_share(acc, ACC_FS))
    if lost:
        kind['why'].append(f'{lost} of {n} Bluetooth packets were lost ({lost / n:.1%}). The longest complete stretch is used: {seconds} s '
                           f'of {total:.0f} s.')
    try:
        zone = ZoneInfo(tz or 'UTC')
    except (ZoneInfoNotFoundError, ValueError, OSError):
        zone = dt.timezone.utc
    start = (started + dt.timedelta(seconds=offset)).astimezone(zone).replace(tzinfo=None)
    return (_edf_plus(start, FS, list(part), []), f'Muse {start:%Y-%m-%d %H-%M-%S}_task-{kind["type"]}_eeg.edf',
            {'fs_hz': FS, 'seconds': seconds, 'start': start.isoformat(), 'channels': list(CHANNELS), 'lost': lost, 'packets': n, 'kind': kind})


class Recordings:
    """Pieces on disk until the recording ends: _muse_live/<athlete>/<recording>/. file_it(row, edf, name, kind) files the EDF."""

    def __init__(self, root: Path, file_it):
        self.root, self.file_it, self.locks = Path(root) / '_muse_live', file_it, {}

    def _dir(self, aid, rid) -> Path:
        try:
            d = self.root / str(aid) / str(UUID(str(rid)))
        except ValueError:
            raise KeyError(rid) from None
        if not (d / 'meta.json').is_file():
            raise KeyError(rid)
        return d

    @staticmethod
    def _write(path: Path, doc):
        tmp = path.with_name(f'{path.name}.{uuid4().hex}.tmp')
        tmp.write_text(json.dumps(doc, separators=(',', ':')), encoding='utf-8')
        os.replace(tmp, path)

    @staticmethod
    def _meta(d):
        return json.loads((d / 'meta.json').read_text(encoding='utf-8'))

    def start(self, row) -> str:
        home = self.root / row['athlete_id']
        home.mkdir(parents=True, exist_ok=True)
        if sum(1 for _ in home.iterdir()) >= MAX_KEPT:
            raise MuseLiveError('That is a lot of recordings for one week. Ask your coach.')
        rid = str(uuid4())
        (home / rid).mkdir()
        self._write(home / rid / 'meta.json', {'row': {k: row.get(k) for k in ('athlete_id', 'athlete_name', 'tz', 'token_hash')},
                                               'started': dt.datetime.now(dt.timezone.utc).isoformat(), 'result': None})
        return rid

    def add(self, aid, rid, n, piece) -> dict | None:
        """None when kept (or already there), else the result of a recording that has ended."""
        d = self._dir(aid, rid)
        if not 0 <= n < MAX_PIECES:
            raise MuseLiveError('This recording is too long.')
        piece = check_piece(piece)
        with self.locks.setdefault(d.name, threading.Lock()):
            done = self._meta(d)['result']
            if not done and not (d / f'p{n:05d}.json').exists():
                self._write(d / f'p{n:05d}.json', piece)
        return done

    def finish(self, aid, rid, reason) -> dict:
        """Once per recording: asked again, the same answer comes back."""
        d = self._dir(aid, rid)
        with self.locks.setdefault(d.name, threading.Lock()):
            meta = self._meta(d)
            if meta['result']:
                return meta['result']
            paths = sorted(d.glob('p*.json'))
            try:
                edf, name, facts = build((json.loads(p.read_text(encoding='utf-8')) for p in paths),
                                         dt.datetime.fromisoformat(meta['started']), meta['row']['tz'])
                filed = self.file_it(meta['row'], edf, name, facts['kind'])
                if filed.get('error'):
                    raise MuseLiveError(filed['error'])
                result = {'ok': True, 'seconds': facts['seconds'], 'lost': facts['lost'], 'packets': facts['packets'],
                          'name': name, 'where': filed['sorted']['name'], 'reason': reason}
            except (MuseLiveError, MindMonitorError) as exc:
                result = {'ok': False, 'error': str(exc), 'reason': reason}
            meta['result'] = result
            self._write(d / 'meta.json', meta)
            for p in paths:
                p.unlink(missing_ok=True)
        return result

    def sweep(self, now: float | None = None):
        """Recordings whose tab was closed are finished with what arrived; finished ones are forgotten after a week."""
        now = now or time.time()
        for m in list(self.root.glob('*/*/meta.json')):
            try:
                idle = now - max(x.stat().st_mtime for x in m.parent.iterdir())
                if not self._meta(m.parent)['result'] and idle > IDLE_S and idle <= KEEP_DAYS * 86400:
                    self.finish(m.parent.parent.name, m.parent.name, 'closed')
                elif idle > KEEP_DAYS * 86400:
                    shutil.rmtree(m.parent, ignore_errors=True)
            except Exception as exc:  # noqa: BLE001 - one recording never stops the others; its pieces stay for KEEP_DAYS
                print(f'[atlas muse] {type(exc).__name__}', flush=True)


def remove_athletes(root: Path, aids):
    for aid in aids:
        if aid:
            shutil.rmtree(Path(root) / '_muse_live' / str(aid), ignore_errors=True)
