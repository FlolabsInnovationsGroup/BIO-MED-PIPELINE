"""Muse headband recordings from the Mind Monitor app (mind-monitor.com) -> EDF, so P02 EEG and P09 resting EEG read
them like any EDF (owner 2026-12-11: an EEG connector; the file arrives through Dropbox or the any-file box).

Mind Monitor CSV (FAQ, checked 2026-12-11): TimeStamp "YYYY-MM-DD HH:MM:SS.mmm", band powers per sensor, RAW_TP9,
RAW_AF7, RAW_AF8, RAW_TP10 (microvolts), AUX, motion, HeadBandOn, HSI, Battery, Elements (marker rows with no RAW
values). Raw EEG is 256 Hz on every Muse except the first MU-01 (220 Hz), but ONLY when Settings > Recording Interval
is "Constant"; the default 1 s interval keeps one sample per second, which is not EEG and is refused with that advice.
Recordings can come zipped (one CSV inside). Nothing is resampled: the rate is measured from the timestamps and must
match 256 or 220 Hz.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import zipfile

CHANNELS = ('TP9', 'AF7', 'AF8', 'TP10')
RATES = (256, 220)
MAX_ZIP_MEMBER = 1024 ** 3


class MindMonitorError(ValueError):
    """Shown to the athlete as is."""


def is_mind_monitor(name: str, head: bytes) -> bool:
    low = name.lower()
    if low.endswith('.zip'):
        try:
            with zipfile.ZipFile(io.BytesIO(head)) as z:      # head may be the whole small zip; else check the name
                return any(n.lower().endswith('.csv') and 'mindmonitor' in n.lower().replace('_', '') for n in z.namelist())
        except zipfile.BadZipFile:
            return 'mindmonitor' in low.replace('_', '').replace('-', '')
    if low.endswith('.csv'):
        first = head[:4096].decode('utf-8-sig', errors='replace').split('\n', 1)[0]
        return 'TimeStamp' in first and all(f'RAW_{c}' in first for c in CHANNELS)
    return False


def _csv_text(name: str, data: bytes) -> str:
    if name.lower().endswith('.zip'):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members = [i for i in z.infolist() if i.filename.lower().endswith('.csv')]
            if len(members) != 1:
                raise MindMonitorError('The zip should hold one Mind Monitor CSV recording.')
            if members[0].file_size > MAX_ZIP_MEMBER:
                raise MindMonitorError('The recording inside the zip is larger than 1 GB.')
            data = z.read(members[0])
    return data.decode('utf-8-sig', errors='replace')


def to_edf(name: str, data: bytes) -> tuple[bytes, str, dict]:
    """-> (EDF bytes, new file name, facts). Raises MindMonitorError with advice the athlete can act on."""
    import numpy as np
    from ..edf_io import write_signal_edf_data
    rows = csv.DictReader(io.StringIO(_csv_text(name, data)))
    if not rows.fieldnames or not all(f'RAW_{c}' in rows.fieldnames for c in CHANNELS):
        raise MindMonitorError('This is not a Mind Monitor recording (no RAW_TP9 ... RAW_TP10 columns).')
    times, sig = [], {c: [] for c in CHANNELS}
    for r in rows:
        vals = [r.get(f'RAW_{c}') for c in CHANNELS]
        if any(v in (None, '') for v in vals):
            continue                                # marker / band-only rows
        try:
            t = dt.datetime.strptime(str(r['TimeStamp']).strip()[:23], '%Y-%m-%d %H:%M:%S.%f')
            nums = [float(v) for v in vals]
        except (KeyError, ValueError):
            continue
        times.append(t)
        for c, v in zip(CHANNELS, nums):
            sig[c].append(v)
    if len(times) < 60:
        raise MindMonitorError('The recording has almost no raw EEG. In Mind Monitor, set Settings > Recording Interval to '
                               '"Constant" and record again.')
    span = (times[-1] - times[0]).total_seconds()
    fs_meas = (len(times) - 1) / span if span > 0 else 0
    fs = next((r for r in RATES if abs(fs_meas - r) / r < 0.05), None)
    if fs is None:
        raise MindMonitorError(f'The raw EEG was recorded at about {fs_meas:.1f} samples a second. In Mind Monitor, set '
                               'Settings > Recording Interval to "Constant" (256 per second) and record again.')
    n = len(times) // fs * fs
    if n < fs * 30:
        raise MindMonitorError('The recording is shorter than 30 seconds of raw EEG.')
    edf = write_signal_edf_data(times[0], 1.0, [(f'EEG {c}', float(fs), np.asarray(sig[c][:n])) for c in CHANNELS],
                                phys=2000.0)          # Muse raw range 0 to about 1683 uV
    stem = name.rsplit('/', 1)[-1].rsplit('.', 1)[0]
    return edf, f'{stem}.edf', {'fs_hz': fs, 'seconds': n // fs, 'start': times[0].isoformat(), 'channels': list(CHANNELS)}
