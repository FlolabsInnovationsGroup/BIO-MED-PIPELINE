"""IDUN Guardian in-ear EEG (owner 2027-01-01: "an EEG platform that has devices ... the EEG data will be sent when a recording is
added to that app"). The athlete records in IDUN's own app, IDUN keeps the recording in its cloud, and the Atlas fetches each
finished recording once (hourly check) and files it in P02 EEG.

OFF unless the server has ATLAS_IDUN=1: nothing here has met a real IDUN account or recording yet (docs/IDUN.md).

Sign-in: IDUN has no "sign in with IDUN" for other apps. The athlete makes an API key in the IDUN Console and pastes it once; it
is kept encrypted like the other apps' keys. The addresses were read in IDUN's published SDKs (PyPI idun-guardian-sdk 0.1.26,
npm @iduntech/idun-guardian-sdk 0.8.0). No SDK code is used or shipped.
- GET /api/user-info -> idun_id, device_id
- GET /api/recording?status=COMPLETED&pageSize=&lastEvaluatedKey= -> items, lastEvaluatedKey. recordingId is a time in ms.
- GET /api/recording/{id}/data/EEG/download -> url, a signed link that is fetched without the key

The EEG file (IDUN's documentation, seen in search excerpts only): CSV with timestamp (seconds since 1970) and ch1, one channel
measured between the ears, 250 a second. IDUN's page seems to give microvolts, but the SDKs name no unit: confirm with a real file.
One channel has no left, right or front, so nothing that compares places on the head can come from it."""
from __future__ import annotations

import datetime as dt
import os
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .base import ConnectorError, FileRefused, Provider, TokenSet, utc_now
from .mindmonitor import LABEL, MindMonitorError

API = 'https://api.idun.cloud'
CHANNEL = 'EEG EAR'
FS = 250
JUMP_S = 0.02                          # normal steps are 0.004 s; one lost packet (20 samples) gives 0.084 s
RATE_TOL = 0.02
MIN_S = 30
MAX_UV = 30000                         # the EDF step is still under 1 microvolt
FLAT_UV = 0.5                          # less variation than this is an empty signal, or not microvolts
MAX_FILE = 600 * 1024 ** 2             # a night is about 250 MB of text
PAGES = 50
BACKFILL_DAYS = 30


def _when_ms(rec: dict) -> float | None:
    """When a recording started, in ms since 1970. recordingId is that time in IDUN's own code."""
    for k in ('startTimestamp', 'startDeviceTimestamp', 'recordingId', 'createdAt'):
        try:
            v = float(rec.get(k) or 0)
        except (TypeError, ValueError):
            continue
        v = v * 1000 if 946684800 < v < 4102444800 else v
        if 946684800e3 < v < 4102444800e3:
            return v
    return None


class Idun(Provider):
    id, name = 'idun', 'IDUN Guardian'
    kinds = ('file',)                # files: routes.sync_files hands each one to the sorter
    file_source = True
    paste_key = True                 # the Connect button opens a page of ours that asks for the key
    pipelines = {}
    docs_url = 'https://sdk-docs.idunguardian.com'
    register_url = 'https://iduntechnologies.com'
    terms_note = 'IDUN\'s terms have not been read in full. Read them, and ask IDUN, before athletes use this.'
    history_note = f'Finished EEG recordings in the athlete\'s IDUN account, from {BACKFILL_DAYS} days before connecting.'
    athlete_title = 'IDUN Guardian (EEG earbuds)'
    connect_label = 'Connect IDUN'
    waiting_for = 'A test with a real IDUN account and recording, then ATLAS_IDUN=1 on the server.'
    limits = ('One channel: no left, right or frontal measures.', 'IDUN sends no message about a new recording: checked every hour.')
    raw_signals = ('EEG, 1 channel, 250 Hz',)

    def configured(self) -> bool:
        return os.environ.get('ATLAS_IDUN', '').strip() == '1'

    def describe(self) -> dict:
        return {**super().describe(), 'env': ['ATLAS_IDUN']}

    def sign_in(self) -> str:
        return 'An API key the athlete makes in the IDUN Console and pastes once'

    def sync_pattern(self) -> str:
        return 'Checked by the Atlas every hour'

    def _check(self, r, what):
        if r.status_code in (401, 403):
            raise ConnectorError('IDUN did not accept the key. Make a new API key in the IDUN Console, disconnect here and connect again.')
        return super()._check(r, what)

    def _get(self, client, tokens, path, what, params=None) -> dict:
        import httpx
        try:
            r = client.get(f'{API}{path}', headers={'Authorization': tokens.access_token}, params=params)
            d = self._check(r, what).json()
        except httpx.HTTPError:
            raise ConnectorError(f'IDUN did not answer in time for {what}.') from None
        except ValueError:
            raise ConnectorError(f'IDUN\'s answer for {what} could not be read.') from None
        return d if isinstance(d, dict) else {}

    def exchange_code(self, code, redirect_uri, code_verifier):
        """code: the API key the athlete pasted. It is kept only after IDUN said whose it is."""
        key = (code or '').strip()
        if not 8 <= len(key) <= 4096 or not key.isascii() or not key.isprintable() or ' ' in key:
            raise ConnectorError('That does not look like an IDUN API key. Copy the whole key from the IDUN Console.')
        t = TokenSet(key)
        with self.http() as c:
            who = str(self._get(c, t, '/api/user-info', 'your account').get('idun_id') or '').strip()
        if not who:
            raise ConnectorError('IDUN did not say whose key this is. Nothing was connected.')
        t.user_id = who
        t.extra = {'since_ms': (utc_now() - BACKFILL_DAYS * 86400) * 1000}
        return t

    def list_items(self, tokens, kind, start, end, cached=None):
        return []

    def test_connection(self, tokens):
        try:
            with self.http() as c:
                self._get(c, tokens, '/api/user-info', 'the account')
        except ConnectorError as exc:
            return {'ok': False, 'detail': str(exc)}
        return {'ok': True, 'detail': 'The key works.'}

    def list_files(self, tokens) -> list[dict]:
        """Finished recordings since BACKFILL_DAYS before connecting, oldest first."""
        since, out, after = float((tokens.extra or {}).get('since_ms') or 0), {}, None
        with self.http() as c:
            for _ in range(PAGES):
                d = self._get(c, tokens, '/api/recording', 'the list of recordings',
                              {'status': 'COMPLETED', 'pageSize': 200, **({'lastEvaluatedKey': after} if after else {})})
                for x in d.get('items') or []:
                    rid = str(x.get('recordingId') or '') if isinstance(x, dict) else ''
                    at = _when_ms(x) if rid else None
                    if not rid or x.get('status', 'COMPLETED') != 'COMPLETED' or at is not None and at < since:
                        continue
                    day = dt.datetime.fromtimestamp(at / 1000, dt.timezone.utc) if at is not None else None
                    meta = x.get('metadata') if isinstance(x.get('metadata'), dict) else {}
                    sleep = ' sleep' if meta.get('experimentName') == 'sleep' else ''
                    out[rid] = {'.tag': 'file', 'id': rid, 'at': at or 0, 'client_modified': day.isoformat() if day else None,
                                'name': f'IDUN {day:%Y-%m-%d %H-%M-%S} UTC{sleep}.csv' if day else f'IDUN recording {len(out) + 1}{sleep}.csv'}
                nxt = d.get('lastEvaluatedKey')
                if not nxt or nxt == after:
                    break
                after = nxt
            else:
                raise ConnectorError('IDUN\'s list of recordings did not end. Nothing was taken; it is tried again.')
        return sorted(out.values(), key=lambda f: f['at'])

    def download(self, tokens, file_id: str, fh) -> int:
        size = 0
        with self.http() as c:
            url = str(self._get(c, tokens, f'/api/recording/{quote(file_id, safe="")}/data/EEG/download', 'a recording').get('url') or '')
            if not url:
                raise ConnectorError('IDUN has not prepared this recording yet.')
            if urlsplit(url).scheme != 'https' or not urlsplit(url).hostname:
                raise ConnectorError('IDUN gave a download link that is not secure.')
            with c.stream('GET', url) as r:              # the link carries its own signature: the athlete's key is not sent there
                if r.status_code != 200:
                    raise ConnectorError(f'The recording could not be downloaded ({r.status_code}).')
                for chunk in r.iter_bytes(8 * 1024 * 1024):
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise FileRefused('The recording is too large; it was skipped.')
                    fh.write(chunk)
        return size


def to_edf(name: str, fh, tz: str | None = None) -> tuple[bytes, str, dict]:
    """fh: IDUN's EEG CSV, open for reading. -> (EDF bytes, new file name, facts), like mindmonitor.to_edf. Nothing is filled in and
    nothing is joined over a gap: the longest complete stretch is used. tz: the athlete's zone, for the day and hour in the EDF."""
    import numpy as np
    import pandas as pd
    from ..edf_io import write_signal_edf_data
    try:
        d = pd.read_csv(fh, usecols=lambda c: c.strip().lower() in ('timestamp', 'ch1'), dtype=float)
        d.columns = [c.strip().lower() for c in d.columns]
        t, x = d['timestamp'].to_numpy(), d['ch1'].to_numpy()
    except (ValueError, KeyError, pd.errors.ParserError, pd.errors.EmptyDataError):
        raise MindMonitorError('IDUN\'s file does not have the columns the Atlas reads (timestamp and ch1).') from None
    if len(t) < FS * MIN_S:
        raise MindMonitorError(f'The recording is shorter than {MIN_S} seconds of EEG.')
    good = np.isfinite(t) & np.isfinite(x)
    step = np.diff(t)
    cut = ~(np.abs(step) <= JUMP_S) | ~good[1:] | ~good[:-1]         # an empty value stands alone, so it is never inside a stretch
    edges = np.r_[0, np.flatnonzero(cut) + 1, len(t)]
    i = int(np.argmax(np.diff(edges)))
    a, b = int(edges[i]), int(edges[i + 1])
    seconds = (b - a) // FS
    if seconds < MIN_S:
        raise MindMonitorError(f'The recording has gaps, and no stretch of {MIN_S} seconds is complete.')
    if not 946684800 < t[a] < 4102444800:                  # 2000 to 2100
        raise MindMonitorError('The recording has no time of day in seconds.')
    fs = (b - a - 1) / (t[b - 1] - t[a]) if t[b - 1] > t[a] else 0
    if abs(fs - FS) / FS > RATE_TOL:
        raise MindMonitorError(f'The recording has about {fs:.0f} samples a second, not {FS}.')
    part = x[a:a + seconds * FS]
    top = float(np.abs(part).max())
    if top > MAX_UV or np.std(part) < FLAT_UV:
        raise MindMonitorError('The signal is empty, or its numbers are not microvolts of EEG.')
    try:
        zone = ZoneInfo(tz or 'UTC')
    except (ZoneInfoNotFoundError, ValueError, OSError):
        zone = dt.timezone.utc
    start = dt.datetime.fromtimestamp(float(t[a]), zone).replace(tzinfo=None)
    edf = write_signal_edf_data(start, 1.0, [(CHANNEL, FS, part)], phys=max(2000, int(np.ceil(top))))
    sleep = name.endswith(' sleep.csv')
    kind = 'sleep' if sleep else 'unspecified'
    why = ['One channel, between the ears: no left, right or frontal measures. Read as microvolts.',
           'Marked as sleep in IDUN.' if sleep else 'The file does not say what the athlete was doing.']
    if len(edges) > 2:
        why.append(f'The recording has gaps: the longest complete stretch is used, {seconds} s of {len(t) // FS} s.')
    return edf, f'{name.rsplit(".", 1)[0]}_task-{kind}_eeg.edf', {
        'fs_hz': FS, 'seconds': seconds, 'start': start.isoformat(), 'channels': [CHANNEL], 'gaps': len(edges) - 2,
        'kind': {'type': kind, 'label': LABEL[kind], 'parts': ['P02/eeg'], 'why': why, 'moving_share': None, 'device': 'IDUN'}}
