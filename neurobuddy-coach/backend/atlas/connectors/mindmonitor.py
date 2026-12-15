"""Muse headband recordings from the Mind Monitor app (mind-monitor.com) -> EDF, so P02 EEG and P09 resting EEG read
them like any EDF (owner 2026-12-11: an EEG connector; the file arrives through Dropbox or the any-file box).

Mind Monitor CSV (FAQ, checked 2026-12-11): TimeStamp "YYYY-MM-DD HH:MM:SS.mmm", band powers per sensor, RAW_TP9,
RAW_AF7, RAW_AF8, RAW_TP10 (microvolts), AUX, motion, HeadBandOn, HSI, Battery, Elements (marker rows with no RAW
values). Raw EEG is 256 Hz on every Muse except the first MU-01 (220 Hz), but ONLY when Settings > Recording Interval
is "Constant"; the default 1 s interval keeps one sample per second, which is not EEG and is refused with that advice.
Recordings can come zipped (one CSV inside). Nothing is resampled: the rate is measured from the timestamps and must
match 256 or 220 Hz.

The official Muse app exports no raw EEG (Muse support, 2021-2024 threads); Mind Monitor (CSV, or .muse protobuf, not
read) is the way to get the recording out. Owner 2026-12-11: the Atlas decides the kind of EEG from the contents and
files it on every pipeline it fits. The owner's own definitions (2026-12-11):
  "motor imagery" = EEG recorded during EXERCISE; "oddball" = the athlete doing a distinct task, usually several.
classify() is deterministic and says why; when the evidence is weak or conflicting it answers "unspecified":
  sleep          >= 2 h of raw EEG and the head mostly still        -> P02 EEG (task-sleep) + P05 sleep study
  motor imagery  the headband's accelerometer shows movement (magnitude SD > 0.05 g) in >= 60 % of 10-s windows over
                 >= 2 min                                            -> P02 EEG (task-exercise)
  oddball        numbered Mind Monitor markers (the app's 1-5 buttons) split the recording into >= 2 task blocks of
                 >= 30 s each, head mostly still                     -> P02 EEG (task-oddball), markers kept as EDF+
                 annotations "task_block_<n>". Without markers the tasks cannot be told apart from the EEG.
  unspecified    everything else, or exercise and task blocks at once -> P02 EEG, plus P09 resting EEG when still, no
                 markers and 1-20 minutes long.
Muse has 4 sensors (TP9, AF7, AF8, TP10): no central channels, so sleep staging from it is an estimate.
"""
from __future__ import annotations

import csv
import re
import statistics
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
    rows = csv.DictReader(io.StringIO(_csv_text(name, data)))
    if not rows.fieldnames or not all(f'RAW_{c}' in rows.fieldnames for c in CHANNELS):
        raise MindMonitorError('This is not a Mind Monitor recording (no RAW_TP9 ... RAW_TP10 columns).')
    times, sig, marks, acc = [], {c: [] for c in CHANNELS}, [], []
    acc_cols = [c for c in rows.fieldnames if c.lower().startswith('accelerometer_')][:3]
    for r in rows:
        el = str(r.get('Elements') or '')
        m = MARKER.search(el)
        if m:
            try:
                marks.append((dt.datetime.strptime(str(r['TimeStamp']).strip()[:23], '%Y-%m-%d %H:%M:%S.%f'), m.group(1)))
            except (KeyError, ValueError):
                pass
        vals = [r.get(f'RAW_{c}') for c in CHANNELS]
        if any(v in (None, '') for v in vals):
            continue                                # marker / band-only rows
        try:
            t = dt.datetime.strptime(str(r['TimeStamp']).strip()[:23], '%Y-%m-%d %H:%M:%S.%f')
            nums = [float(v) for v in vals]
        except (KeyError, ValueError):
            continue
        times.append(t)
        try:
            acc.append(sum(float(r[c]) ** 2 for c in acc_cols) ** .5 if len(acc_cols) == 3 else None)
        except (TypeError, ValueError):
            acc.append(None)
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
    seconds = n // fs
    marks = [((t - times[0]).total_seconds(), k) for t, k in marks if 0 <= (t - times[0]).total_seconds() < seconds]
    kind = classify(seconds, marks, moving_share(acc[:n], fs))
    events = [(t, f'task_block_{k}') for t, k in marks] if kind['type'] == 'oddball' else []
    edf = _edf_plus(times[0], fs, [np.asarray(sig[c][:n]) for c in CHANNELS], events)
    stem = name.rsplit('/', 1)[-1].rsplit('.', 1)[0]
    task = {'sleep': 'sleep', 'oddball': 'oddball', 'motor_imagery': 'exercise'}.get(kind['type'], 'unspecified')
    return edf, f'{stem}_task-{task}_eeg.edf', {'fs_hz': fs, 'seconds': seconds, 'start': times[0].isoformat(),
                                                 'channels': list(CHANNELS), 'kind': kind}


MARKER = re.compile(r'marker\D{0,3}([1-9])', re.I)
MOVE_G, MOVE_SHARE = 0.05, 0.6
LABEL = {'sleep': 'sleep', 'oddball': 'oddball (task blocks)', 'motor_imagery': 'motor imagery (exercise)',
         'unspecified': 'unspecified'}


def moving_share(acc: list, fs: int) -> float | None:
    """Share of 10-s windows in which the accelerometer magnitude varies by more than MOVE_G (SD, in g)."""
    win = 10 * fs
    flags = []
    for i in range(0, len(acc) - win + 1, win):
        w = [x for x in acc[i:i + win] if x is not None]
        if len(w) >= win // 2:
            flags.append(statistics.pstdev(w) > MOVE_G)
    return sum(flags) / len(flags) if flags else None


def classify(seconds: int, marks: list[tuple[float, str]], moving: float | None) -> dict:
    """-> {'type', 'label', 'why': [...], 'parts': [shelf keys]}. Rules in the module text."""
    hours = seconds / 3600
    still = moving is not None and moving < 0.2
    move_txt = ('no accelerometer columns' if moving is None else f'head moving in {moving:.0%} of 10-s windows')
    bounds = [0.0] + [t for t, _ in marks] + [float(seconds)]
    blocks = [b - a for a, b in zip(bounds, bounds[1:]) if b - a >= 30]
    exercise = moving is not None and moving >= MOVE_SHARE and seconds >= 120
    tasks = len(marks) >= 1 and len(blocks) >= 2

    def out(kind, parts, why):
        return {'type': kind, 'label': LABEL[kind], 'parts': parts, 'why': why, 'moving_share': moving}
    if hours >= 2 and still:
        return out('sleep', ['P02/eeg', 'P05/sleep_study'],
                   [f'{hours:.1f} h of EEG with the head still ({move_txt}): an overnight sleep recording.',
                    'Not staged here: P05 needs a hypnogram, or YASA staging chosen on the shelf (an estimate: Muse has '
                    'no central channels).'])
    if exercise and tasks:
        return out('unspecified', ['P02/eeg'], [f'Both movement ({move_txt}) and {len(marks)} task markers: unclear '
                                                'whether this is exercise or a task recording.'])
    if exercise:
        return out('motor_imagery', ['P02/eeg'],
                   [f'{move_txt} over {seconds // 60} min: EEG recorded during exercise.',
                    'Movement adds artefacts to the EEG; values are shown with the segments that were kept.'])
    if tasks:
        return out('oddball', ['P02/eeg'],
                   [f'{len(marks)} Mind Monitor marker(s) split the recording into {len(blocks)} task blocks of 30 s or '
                    'more: a task recording.',
                    'The markers are button presses; the Atlas does not know what each task was. Name them for your coach.'])
    if hours >= 2:
        why = [f'{hours:.1f} h long but the head was not still ({move_txt}): not treated as sleep.']
    elif marks:
        why = [f'{len(marks)} marker(s) but fewer than 2 blocks of 30 s: no task structure.']
    else:
        why = [f'No markers and {move_txt}: the task cannot be told from the recording.']
    parts = ['P02/eeg'] + (['P09/injury_eeg'] if still and not marks and 60 <= seconds <= 20 * 60 else [])
    return out('unspecified', parts, why)


def _edf_plus(start: dt.datetime, fs: int, chans: list, events: list[tuple[float, str]]) -> bytes:
    """EDF+C, 1-s records: the 4 EEG channels (+-2000 uV; Muse raw is 0 to about 1683 uV) and, when there are events,
    an "EDF Annotations" signal holding each event in the record of its second."""
    import numpy as np
    from ..edf_io import _header
    n_rec = len(chans[0]) // fs
    tals = [[f'+{i}'.encode() + b'\x14\x14\x00'] for i in range(n_rec)]
    for t, label in events:
        tals[min(int(t), n_rec - 1)].append(f'+{t:.4f}'.encode() + b'\x14' + label.encode() + b'\x14\x00')
    layout = [(f'EEG {c}', 'uV', fs) for c in CHANNELS]
    ann = max(len(b''.join(x)) for x in tals) // 2 + 2 if events else 0
    if ann:
        layout.append(('EDF Annotations', '', ann))
    out = [_header(start, n_rec, 1.0, layout, reserved='EDF+C' if ann else '', phys=2000)]
    digs = [np.clip(np.round((np.asarray(x[:n_rec * fs], float) + 2000) / 4000 * 65535 - 32768), -32768, 32767)
            .astype('<i2').reshape(n_rec, fs) for x in chans]
    for i in range(n_rec):
        out.append(b''.join(d[i].tobytes() for d in digs))
        if ann:
            out.append(b''.join(tals[i]).ljust(ann * 2, b'\x00'))
    return b''.join(out)
