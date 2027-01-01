"""Muse headband recordings made on a computer with muselsl (github.com/alexandrebarachant/muse-lsl, BSD) -> EDF for P02 EEG
(owner 2026-12-31: the headset's file reaches the Atlas by itself). The athlete saves the CSV into the Atlas folder in Dropbox.

`muselsl record_direct` (2.5.3, code read and its writer run on SYNTHETIC packets 2026-12-31) writes one CSV when the recording ends:
a row number without a name, TP9, AF7, AF8, TP10, Right AUX (microvolts around 0) and timestamps (seconds since 1970, UTC, 3 decimals).
`muselsl record` has the timestamps first, counted from the computer's start, and grows every 5 s, so Dropbox could send it
unfinished: it is refused with the right command.

Samples are 256 a second. A lost Bluetooth packet (12 samples) leaves a jump of 0.14 s or more in the timestamps. Nothing is filled in
and nothing is joined over a jump: the longest stretch without one is used, and the text says so. No movement sensor is in the file,
so the kind of EEG stays "unspecified" and it goes to P02 only.

EEG Recorder (github.com/itayinbarr/eeg-recorder-app) is recognised and refused: it reads the headband on a browser timer, which runs
at 250 a second against the headband's 256. Samples are lost at places its file does not mark, and an empty moment is written as 0."""
from __future__ import annotations

import datetime as dt
import io
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .mindmonitor import CHANNELS, LABEL, MindMonitorError, _edf_plus

FS = 256
JUMP_S = 0.04                          # normal steps stay under 0.01 s; one lost packet gives 0.14 s
MIN_S = 30
COMMAND = 'muselsl record_direct'


def which(name: str, head: bytes) -> str | None:
    """'direct', 'stream' (muselsl record), 'eeg_recorder' or None."""
    if not name.lower().endswith('.csv'):
        return None
    cols = [c.strip().strip('"') for c in head[:4096].decode('utf-8-sig', errors='replace').split('\n', 1)[0].split(',')]
    if cols[0] == 'Timestamp (ms)' and [c.split(' ')[0] for c in cols[1:5]] == list(CHANNELS):
        return 'eeg_recorder'
    if 'timestamps' in cols and all(c in cols for c in CHANNELS):
        return 'stream' if cols[0] == 'timestamps' else 'direct'
    return None


def to_edf(name: str, data: bytes, tz: str | None = None) -> tuple[bytes, str, dict]:
    """-> (EDF bytes, new file name, facts), like mindmonitor.to_edf. tz: the athlete's zone, for the day and hour in the EDF."""
    import numpy as np
    import pandas as pd
    kind = which(name, data[:4096])
    if kind == 'eeg_recorder':
        raise MindMonitorError('EEG Recorder loses samples without marking where, so its file cannot be measured. Record with '
                               f'"{COMMAND}" on the computer, or with Mind Monitor on a phone.')
    if kind != 'direct':
        raise MindMonitorError(f'Record with "{COMMAND}" instead of "muselsl record": its file is complete and has the time of day.')
    try:
        d = pd.read_csv(io.BytesIO(data), usecols=[*CHANNELS, 'timestamps'], dtype=float)
    except (ValueError, pd.errors.ParserError):
        raise MindMonitorError('The recording could not be read. It may be incomplete: save it again.') from None
    t, sig = d['timestamps'].to_numpy(), d[list(CHANNELS)].to_numpy()
    if len(t) < FS * MIN_S:
        raise MindMonitorError(f'The recording is shorter than {MIN_S} seconds of raw EEG.')
    if not np.isfinite(t).all() or not np.isfinite(sig).all():
        raise MindMonitorError('The recording has empty values. It may be incomplete: save it again.')
    if not 946684800 < t[0] < 4102444800:                  # 2000 to 2100
        raise MindMonitorError(f'The recording has no time of day. Record with "{COMMAND}".')
    cuts = np.flatnonzero(np.abs(np.diff(t)) > JUMP_S) + 1
    edges = np.r_[0, cuts, len(t)]
    i = int(np.argmax(np.diff(edges)))
    a, b = int(edges[i]), int(edges[i + 1])
    seconds = (b - a) // FS
    if seconds < MIN_S:
        raise MindMonitorError(f'The Bluetooth connection dropped {len(cuts)} time(s), and no stretch of {MIN_S} seconds is complete. '
                               'Sit closer to the computer and record again.')
    fs = (b - a - 1) / (t[b - 1] - t[a]) if t[b - 1] > t[a] else 0
    if abs(fs - FS) / FS > 0.05:
        raise MindMonitorError(f'The recording has about {fs:.0f} samples a second, not {FS}.')
    try:
        zone = ZoneInfo(tz or 'UTC')
    except (ZoneInfoNotFoundError, ValueError, OSError):
        zone = dt.timezone.utc
    start = dt.datetime.fromtimestamp(float(t[a]), zone).replace(tzinfo=None)
    part = sig[a:a + seconds * FS]
    edf = _edf_plus(start, FS, [part[:, k] for k in range(len(CHANNELS))], [])
    why = ['The file has no movement sensor and no task markers: the task cannot be told from the recording.']
    if len(cuts):
        why.append(f'The Bluetooth connection dropped {len(cuts)} time(s): the longest complete stretch is used, {seconds} s of '
                   f'{len(t) // FS} s.')
    stem = name.rsplit('/', 1)[-1].rsplit('.', 1)[0]
    return edf, f'{stem}_task-unspecified_eeg.edf', {
        'fs_hz': FS, 'seconds': seconds, 'start': start.isoformat(), 'channels': list(CHANNELS), 'drops': len(cuts),
        'kind': {'type': 'unspecified', 'label': LABEL['unspecified'], 'parts': ['P02/eeg'], 'why': why, 'moving_share': None}}
