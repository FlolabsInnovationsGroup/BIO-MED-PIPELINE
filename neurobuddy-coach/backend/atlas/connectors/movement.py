"""One training session on one clock: watch signals, laps, video measurements and weather (person's request 2026-12-26).

Everything hangs on the session a wearable file created in the gateway. This module adds the video of that session, the sync
between the two clocks, the weather of those hours, and one view of all of it. It stores no second copy of a signal: the
timeline and the unified rows are read from what the gateway holds, each value with where it came from.

    kind of value    what it is
    device           recorded by a device, only the unit is converted
    calculated       calculated here from device values
    video            estimated from the video by a pose model (2D, one camera)
    context          weather of the hour at a place near the session

Consent: the video needs its own yes from the athlete to be stored (session_video, collect) and another to be seen by a coach
(session_video, share_coach). The route needs its own yes as well (session_route, share_coach). The athlete gives and takes
back all three on their page. Videos are kept encrypted and deleted after ATLAS_VIDEO_KEEP_DAYS (90).

Only SYNTHETIC videos are taken until the person who runs the server sets ATLAS_MOVEMENT_REAL_DATA=1. That waits for login
and permissions (person's rule 2026-12-25).
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import hmac
import io
import json
import os
import re
import tempfile
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

import numpy as np
from fastapi import File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from .. import environment, gait, places
from ..adapter_base import AdapterInputError
from . import canonical, vault
from . import movement_calc as calc
from .canonical import METRICS

VIDEO, ROUTE = 'session_video', 'session_route'               # their own names in connector_consents
MEDIA = {'.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm'}
MAX_VIDEO_BYTES = 1024 ** 3
POSITION = ('position.latitude', 'position.longitude')
DRAW_POINTS = 2000                                            # a longer signal is drawn as its lowest and highest values
PLACE_MAX_KM = 50
WEATHER_HOURS = 8
SCHEMA_VERSION = 'atlas-samples/1'
FIELDS = ('athlete_id', 'session_id', 'sample_id', 'timestamp_utc', 'stream_type', 'metric_name', 'value', 'unit', 'source_id',
          'recording_rate_hz', 'processing_method', 'quality_flag')
JOINTS = {'knee_left': ('video.knee_flexion.left', 'Knee flexion, left'), 'knee_right': ('video.knee_flexion.right', 'Knee flexion, right'),
          'hip_left': ('video.hip_flexion.left', 'Hip flexion, left'), 'hip_right': ('video.hip_flexion.right', 'Hip flexion, right'),
          'trunk': ('video.trunk_lean', 'Trunk lean')}
CORE = gait.CORE
TIMING = ('cadence', 'stride_time_s')          # the values that matched the drawn test runner; contact time and left/right did not (movement_pilot.py)
WEATHER = (('temp_c', 'environment.temperature'), ('rh_pct', 'environment.humidity'), ('wind_ms', 'environment.wind'))


def keep_days() -> int:
    return max(1, int(os.environ.get('ATLAS_VIDEO_KEEP_DAYS') or 90))


def real_data_on() -> bool:
    return os.environ.get('ATLAS_MOVEMENT_REAL_DATA') == '1'


class EventBody(BaseModel):
    """One thing seen in the video whose time in the session is known: exactly one of session_ms, utc or lap."""
    video_s: float = Field(ge=0, le=86400)
    session_ms: float | None = Field(default=None, ge=-86400_000, le=30 * 86400_000)
    utc: dt.datetime | None = None
    lap: int | None = Field(default=None, ge=1, le=10_000)                 # the press that ended this lap
    uncertainty_ms: float | None = Field(default=None, ge=20, le=60_000)


class SyncBody(BaseModel):
    events: list[EventBody] = Field(min_length=1, max_length=50)
    note: str | None = Field(default=None, max_length=300)


class PoseBody(BaseModel):
    model: Literal['lite', 'full', 'heavy'] = 'full'
    start_s: float = Field(default=0, ge=0, le=86400)
    max_seconds: float = Field(default=20, ge=3, le=60)


class Movement:
    def __init__(self, ctx, gw):
        self.gw, self.database, self.lock, self.now = gw, ctx.database, ctx.LOCK, ctx.now
        self.cache: OrderedDict = OrderedDict()
        self.cache_lock = threading.Lock()
        self.pool = ThreadPoolExecutor(1, thread_name_prefix='atlas-pose')           # one video at a time: pose tracking uses every core
        gw.on_forget.append(self.forget)
        with self.lock, self.database() as db:
            db.execute("UPDATE connector_videos SET pose_status='interrupted' WHERE pose_status IN ('waiting', 'running')")

    # ---------------------------------------------------------------- permission
    def allowed(self, aid, what, purpose) -> bool:
        with self.database() as db:
            return not self.gw.held(db, aid) and bool(self.gw._latest(db, aid, what, 'performance', purpose))

    def route_shared(self, aid) -> bool:
        return 'performance' in self.gw.shared(aid) and self.allowed(aid, ROUTE, 'share_coach')

    def video_shared(self, aid) -> bool:
        return self.allowed(aid, VIDEO, 'share_coach')

    @staticmethod
    def code(aid) -> str:
        """The same athlete always gets the same code, and nobody without the server's key can go back to the athlete."""
        return 'ATH-' + hmac.new(vault.derive('movement-pseudonyms/1'), str(aid).encode(), hashlib.sha256).hexdigest()[:12].upper()

    # ---------------------------------------------------------------- reading the session
    def session(self, aid, sid) -> dict:
        with self.database() as db:
            r = db.execute('SELECT s.*, o.name AS original_name, d.name AS device FROM connector_sessions s LEFT JOIN connector_originals o ON o.id=s.original_id '
                           'LEFT JOIN connector_devices d ON d.id=s.device_id WHERE s.id=? AND s.athlete_id=?', (sid, aid)).fetchone()
        if r is None:
            raise HTTPException(404, 'Session not found.')
        if 'performance' not in self.gw.shared(aid):
            raise HTTPException(403, 'The athlete does not share their performance data.')
        return dict(r)

    def _load(self, aid, gid):
        """One signal in the standard unit. Values a device cannot have measured stay, marked in `bad`."""
        with self.cache_lock:
            if gid in self.cache:
                self.cache.move_to_end(gid)
                return self.cache[gid]
        row, data = self.gw.signal(aid, gid)
        m = METRICS[row['metric']]
        v = [canonical.convert(x, row['source_unit'], m.unit) for x in data['values']]
        got = (data['t_ms'], v, {i for i, x in enumerate(v) if not m.low <= x <= m.high})
        with self.cache_lock:
            self.cache[gid] = got
            while len(self.cache) > 40:
                self.cache.popitem(last=False)
        return got

    def signals(self, aid, s) -> list[dict]:
        """The session's own signals, and those of other recordings that ran at the same time (a foot pod, a chest strap) when
        this session has no such signal itself. Those come with their own device clock, which nobody compared: marked."""
        shared, route = set(self.gw.shared(aid)), self.route_shared(aid)
        q = ('SELECT g.*, s.start_utc AS s_start, s.duration_s AS s_dur, d.name AS device FROM connector_signals g JOIN connector_sessions s ON s.id=g.session_id '
             'LEFT JOIN connector_devices d ON d.id=g.device_id WHERE g.athlete_id=? AND g.superseded_at IS NULL')
        with self.database() as db:
            own = [dict(r) for r in db.execute(q + ' AND g.session_id=? ORDER BY g.metric', (aid, s['id']))]
            near = [dict(r) for r in db.execute(q + ' AND g.session_id<>? AND s.start_utc IS NOT NULL AND s.local_date BETWEEN date(?, "-1 day") AND date(?, "+1 day") '
                                                'ORDER BY s.start_utc, g.metric'.replace('"', "'"), (aid, s['id'], s['local_date'], s['local_date']))] if s['start_utc'] else []
        have, out = {r['metric'] for r in own}, []
        names = {'activity.distance': 'distance', 'cadence': 'cadence of one leg' if calc.step_factor(s['original_name'], s['label']) == 2 else 'cadence'}
        for r in own + near:
            other = r['session_id'] != s['id']
            shift = 0.0
            if other:
                shift = (dt.datetime.fromisoformat(r['s_start']) - dt.datetime.fromisoformat(s['start_utc'])).total_seconds() * 1000
                if r['metric'] in have or r['metric'] in POSITION or shift > (s['duration_s'] or 0) * 1000 or shift + (r['s_dur'] or 0) * 1000 < 0:
                    continue
            if r['domain'] not in shared or r['metric'] == 'cadence.fraction' or r['metric'] in ('rr_interval', 'ppi_interval'):
                continue
            if r['metric'] in POSITION and not route:
                continue
            t, v, bad = self._load(aid, r['id'])
            if not t or len(t) != len(v):
                continue
            t = [x + shift for x in t] if shift else t
            out.append({'id': r['id'], 'kind': 'device', 'metric': r['metric'], 'label': names.get(r['metric']) or r['metric'].replace('_', ' ').replace('.', ' '), 'unit': r['unit'],
                        'domain': r['domain'], 't_ms': t, 'values': v, 'bad': bad, 'hz': r['nominal_hz'], 'step_ms': calc.step_of(t, r['nominal_hz']),
                        'gaps': json.loads(r['gaps']), 'source': r['device'] or r['connector_id'], 'source_id': r['original_id'] or r['connector_id'],
                        'method': f'{r["source_metric"]} [{r["source_unit"]}], {r["mapping_version"]}', 'flag': 'clock_not_checked' if other else None})
        return out

    def series(self, aid, sid, metric):
        """(t_ms, values) of one signal of the session for a calculation; impossible values left out. Not for showing."""
        with self.database() as db:
            r = db.execute('SELECT id FROM connector_signals WHERE athlete_id=? AND session_id=? AND metric=? AND superseded_at IS NULL', (aid, sid, metric)).fetchone()
        if r is None:
            return [], []
        t, v, bad = self._load(aid, r['id'])
        keep = [i for i in range(min(len(t), len(v))) if i not in bad]
        return [t[i] for i in keep], [v[i] for i in keep]

    def track(self, aid, sid):
        """Positions with both numbers at the same moment."""
        (t, lat), (t2, lon) = self.series(aid, sid, POSITION[0]), self.series(aid, sid, POSITION[1])
        east = dict(zip(t2, lon))
        rows = [(a, b, east[a]) for a, b in zip(t, lat) if a in east]
        return ([r[i] for r in rows] for i in range(3))

    def calculated(self, aid, s) -> list[dict]:
        """What the file does not hold but its positions give: distance and speed."""
        t, lat, lon = self.track(aid, s['id'])
        if len(t) < 2:
            return []
        got, out = calc.from_positions(t, lat, lon), []
        for metric, key in (('activity.distance', 'distance'), ('speed', 'speed')):
            if not self.series(aid, s['id'], metric)[0] and got[key][0]:
                ts, vs = got[key]
                out.append({'id': f'{s["id"]}:{key}', 'kind': 'calculated', 'metric': metric, 'label': key, 'unit': METRICS[metric].unit, 'domain': 'performance',
                            't_ms': ts, 'values': vs, 'bad': set(), 'hz': None, 'step_ms': calc.step_of(ts), 'gaps': [], 'source': 'Atlas', 'source_id': s['original_id'],
                            'method': f'great-circle distance between recorded positions, {calc.CALC_VERSION}', 'flag': None})
        return out

    def marks(self, aid, sid) -> list[dict]:
        with self.database() as db:
            rows = [dict(r) for r in db.execute('SELECT kind, start_ms, end_ms, source, detail FROM connector_marks WHERE athlete_id=? AND session_id=? AND superseded_at IS NULL '
                                                'ORDER BY start_ms, rowid', (aid, sid))]
        n = 0
        for r in rows:
            r['detail'] = json.loads(r['detail'])
            if r['kind'] == 'lap':
                n += 1
                r['number'] = n
        return rows

    def segments(self, aid, s) -> dict:
        dist = self.series(aid, s['id'], 'activity.distance')
        if not dist[0]:
            t, lat, lon = self.track(aid, s['id'])
            dist = calc.from_positions(t, lat, lon)['distance'] if len(t) > 1 else ([], [])
        shared = self.gw.shared(aid)
        others = {k: self.series(aid, s['id'], m) for k, m in (('heart_rate', 'heart_rate'), ('power', 'power')) if METRICS[m].domain in shared}
        steps, factor = self.cadence(aid, s)
        if steps[0] and factor:
            others['cadence_spm'] = (steps[0], [x * factor for x in steps[1]])
        return calc.grade_segments(dist, self.series(aid, s['id'], 'altitude'), {k: v for k, v in others.items() if v[0]})

    def cadence(self, aid, s):
        """The watch's cadence with its decimals, and the factor that makes it steps per minute (None: the file does not say)."""
        t, v = self.series(aid, s['id'], 'cadence')
        more = dict(zip(*self.series(aid, s['id'], 'cadence.fraction')))
        return (t, [y + more.get(x, 0) for x, y in zip(t, v)]), calc.step_factor(s['original_name'], s['label'])

    # ---------------------------------------------------------------- video
    def videos(self, aid, sid) -> list[dict]:
        self.sweep()
        with self.database() as db:
            return [dict(r) for r in db.execute('SELECT * FROM connector_videos WHERE athlete_id=? AND session_id=? ORDER BY received_at', (aid, sid))]

    def video(self, aid, vid) -> dict:
        self.sweep()
        with self.database() as db:
            r = db.execute('SELECT * FROM connector_videos WHERE id=? AND athlete_id=?', (vid, aid)).fetchone()
        if r is None:
            raise HTTPException(404, 'Video not found.')
        if not self.video_shared(aid):
            raise HTTPException(403, 'The athlete does not share their videos with a coach.')
        return dict(r)

    def add_video(self, aid, s, upload, view, note) -> dict:
        name = upload.filename or ''
        suffix = Path(name).suffix.lower()
        if not self.allowed(aid, VIDEO, 'collect'):
            raise HTTPException(403, 'The athlete has not agreed to store videos. They can do that on their page, under My wearable data.')
        synthetic = 'synthetic' in name.lower()
        if not synthetic and not real_data_on():
            raise HTTPException(403, 'Only SYNTHETIC videos are accepted on this server. Real recordings wait for login and permissions.')
        if synthetic != bool(s['synthetic']):
            raise HTTPException(422, 'A synthetic and a real recording cannot be put together.')
        if suffix not in MEDIA:
            raise HTTPException(422, 'Use an MP4, MOV, M4V or WebM video.')
        upload.file.seek(0, 2)
        size = upload.file.tell()
        if size > MAX_VIDEO_BYTES:
            raise HTTPException(413, 'The video is larger than 1 GB. Cut it to the part you need.')
        with tempfile.TemporaryDirectory(prefix='atlas-video-') as d:
            path, h = Path(d) / f'v{suffix}', hashlib.sha256()
            upload.file.seek(0)
            with open(path, 'wb') as out:
                while block := upload.file.read(4 * 1024 * 1024):
                    h.update(block)
                    out.write(block)
            try:
                info = gait.probe_video(path)
            except AdapterInputError as exc:
                raise HTTPException(422, re.sub(r'\bv\.\w+\b', 'The file', str(exc))) from None
            if not info['duration_s']:
                raise HTTPException(422, 'The file does not say how long it is. Save it again as MP4.')
            with self.database() as db:
                old = db.execute('SELECT id FROM connector_videos WHERE athlete_id=? AND session_id=? AND sha256=?', (aid, s['id'], h.hexdigest())).fetchone()
            if old:
                return {'id': old['id'], 'new': False}
            with open(path, 'rb') as fh:
                header = calc.header_time(fh) if suffix != '.webm' else None
            vid = str(uuid4())
            with open(path, 'rb') as fh:
                self.gw._write(aid, vid, fh)
        until = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=keep_days())).isoformat()
        with self.lock, self.database() as db:
            n = db.execute('INSERT OR IGNORE INTO connector_videos VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,\'none\',NULL)',
                           (vid, aid, s['id'], MEDIA[suffix], h.hexdigest(), size, view, note or None, info['fps'], info['frames'], info['width'], info['height'],
                            info['duration_s'], header.isoformat() if header else None, int(synthetic), self.now(), until)).rowcount
            if not n:                                                # the same file arrived twice at the same moment
                self.gw._file(aid, vid).unlink(missing_ok=True)
                vid = db.execute('SELECT id FROM connector_videos WHERE athlete_id=? AND session_id=? AND sha256=?', (aid, s['id'], h.hexdigest())).fetchone()['id']
        return {'id': vid, 'new': bool(n)}

    def _delete(self, rows):
        with self.lock, self.database() as db:
            for r in rows:
                db.execute('DELETE FROM connector_syncs WHERE video_id=?', (r['id'],))
                db.execute('DELETE FROM connector_videos WHERE id=?', (r['id'],))
        for r in rows:
            for x in (r['id'], r['pose_id']):
                if x:
                    self.gw._file(r['athlete_id'], x).unlink(missing_ok=True)

    def sweep(self) -> int:
        """Delete the videos whose time is over, with everything measured in them."""
        with self.database() as db:
            rows = [dict(r) for r in db.execute('SELECT id, athlete_id, pose_id FROM connector_videos WHERE delete_after<?', (dt.datetime.now(dt.timezone.utc).isoformat(),))]
        self._delete(rows)
        return len(rows)

    def forget(self, aid, connector=None):
        """Deleting a connector's data takes the videos, syncs and weather of its sessions with it."""
        with self.database() as db:
            mine = {r['id'] for r in db.execute('SELECT id FROM connector_sessions WHERE athlete_id=?' + (' AND connector_id=?' if connector else ''),
                                                (aid, *([connector] if connector else [])))}
            rows = [dict(r) for r in db.execute('SELECT id, athlete_id, pose_id, session_id FROM connector_videos WHERE athlete_id=?', (aid,))]
        self._delete([r for r in rows if connector is None or r['session_id'] in mine])
        with self.lock, self.database() as db:
            db.executemany('DELETE FROM connector_context WHERE session_id=?', [(x,) for x in mine])
        with self.cache_lock:
            self.cache.clear()

    def forget_videos(self, aid) -> int:
        with self.database() as db:
            rows = [dict(r) for r in db.execute('SELECT id, athlete_id, pose_id FROM connector_videos WHERE athlete_id=?', (aid,))]
        self._delete(rows)
        return len(rows)

    # ---------------------------------------------------------------- pose
    def start_pose(self, aid, v, body: PoseBody):
        with self.lock, self.database() as db:
            n = db.execute("UPDATE connector_videos SET pose_status='waiting' WHERE id=? AND pose_status NOT IN ('waiting', 'running')", (v['id'],)).rowcount
        if n:
            self.pool.submit(self._pose_job, aid, v, body)
        return bool(n)

    def _pose_job(self, aid, v, body):
        say = lambda status, pose=None: self._pose_state(v['id'], status, pose)  # noqa: E731
        try:
            say('running')
            with tempfile.TemporaryDirectory(prefix='atlas-pose-') as d:
                path = Path(d) / ('v.webm' if v['media_type'] == 'video/webm' else 'v.mp4')
                with open(path, 'wb') as out:
                    for block in vault.read_range(self.gw._file(aid, v['id']), f'original:{v["id"]}', v['size'], 0, v['size'] - 1):
                        out.write(block)
                track = gait.video_landmarks(path, model=body.model, max_seconds=body.max_seconds, start_s=body.start_s)
            summary, frames = measure(track, v['view'], v['fps'])
            pid = str(uuid4())
            self.gw._write(aid, pid, io.BytesIO(gzip.compress(json.dumps(frames).encode(), 5)))
            with self.lock, self.database() as db:
                n = db.execute("UPDATE connector_videos SET pose_id=?, pose_status='done', pose=? WHERE id=?", (pid, json.dumps(summary), v['id'])).rowcount
            for old in ([v['pose_id']] if n else [pid]):               # n = 0: the video was deleted while it was being read
                if old:
                    self.gw._file(aid, old).unlink(missing_ok=True)
        except AdapterInputError as exc:
            say('failed', {'error': re.sub(r'\bv\.\w+\b', 'The video', str(exc))})
        except Exception as exc:  # noqa: BLE001 - the reason is stored for the person who asked; the server goes on
            print(f'[atlas movement] pose: {type(exc).__name__}: {exc}', flush=True)
            say('failed', {'error': f'The video could not be measured ({type(exc).__name__}).'})

    def _pose_state(self, vid, status, pose=None):
        with self.lock, self.database() as db:
            if pose is None:
                db.execute('UPDATE connector_videos SET pose_status=? WHERE id=?', (status, vid))
            else:                                                        # a failed new try leaves no older numbers looking current
                db.execute('UPDATE connector_videos SET pose_status=?, pose=?, pose_id=NULL WHERE id=?', (status, json.dumps(pose), vid))

    def frames(self, aid, v) -> dict | None:
        if not v['pose_id']:
            return None
        with self.cache_lock:
            if v['pose_id'] in self.cache:
                return self.cache[v['pose_id']]
        got = json.loads(gzip.decompress(vault.read_file(self.gw._file(aid, v['pose_id']), f'original:{v["pose_id"]}')))
        with self.cache_lock:
            self.cache[v['pose_id']] = got
        return got

    # ---------------------------------------------------------------- sync
    def sync(self, s, v) -> dict | None:
        """The sync in use: the last one a person set, else a first guess from the video file's own header, else none."""
        with self.database() as db:
            r = db.execute('SELECT * FROM connector_syncs WHERE video_id=? AND superseded_at IS NULL ORDER BY at DESC, rowid DESC LIMIT 1', (v['id'],)).fetchone()
        if r:
            return {**json.loads(r['result']), 'id': r['id'], 'events': json.loads(r['events']), 'note': r['note'], 'at': r['at'], 'method': 'events'}
        if v['header_utc'] and s['start_utc']:
            off = (dt.datetime.fromisoformat(v['header_utc']) - dt.datetime.fromisoformat(s['start_utc'])).total_seconds() * 1000
            if -v['duration_s'] * 1000 < off < (s['duration_s'] or 0) * 1000:
                return {**calc.guess_sync(off, 'First guess from the time in the video file. Not checked: mark a moment that both show.'),
                        'id': None, 'events': [], 'note': None, 'at': None, 'method': 'file_header'}
        return None

    def set_sync(self, s, v, body: SyncBody) -> dict:
        laps, events = {m['number']: m for m in self.marks(s['athlete_id'], s['id']) if m['kind'] == 'lap'}, []
        for e in body.events:
            if sum(x is not None for x in (e.session_ms, e.utc, e.lap)) != 1:
                raise HTTPException(422, 'Give each event exactly one time in the session: session_ms, utc or lap.')
            u, at, how = e.uncertainty_ms or calc.STAMP_MS, e.session_ms, 'session_ms'
            if e.lap is not None:
                if e.lap not in laps:
                    raise HTTPException(422, f'This session has no lap {e.lap}.')
                at, u, how = laps[e.lap]['end_ms'], max(u, calc.STAMP_MS), f'end of lap {e.lap}'
            elif e.utc is not None:
                if e.utc.tzinfo is None or not s['start_utc']:
                    raise HTTPException(422, 'A clock time needs its time zone, and a session whose UTC start is known.')
                at, how = (e.utc - dt.datetime.fromisoformat(s['start_utc'])).total_seconds() * 1000, e.utc.isoformat()
            events.append({'video_s': e.video_s, 'session_ms': at, 'u_ms': u, 'given_as': how})
        try:
            result = calc.fit_sync(events, v['duration_s'])
        except calc.SyncError as exc:
            raise HTTPException(422, str(exc)) from None
        if result['status'] == 'refused':
            raise HTTPException(422, ' '.join(result['notes']))
        a, b = calc.to_session(result, 0), calc.to_session(result, v['duration_s'] * 1000)
        if b < 0 or a > (s['duration_s'] or 0) * 1000:
            raise HTTPException(422, 'With these events the video lies completely outside the session. Check the times.')
        with self.lock, self.database() as db:
            if not db.execute('SELECT 1 FROM connector_videos WHERE id=?', (v['id'],)).fetchone():
                raise HTTPException(404, 'Video not found.')
            db.execute('UPDATE connector_syncs SET superseded_at=? WHERE video_id=? AND superseded_at IS NULL', (self.now(), v['id']))
            db.execute('INSERT INTO connector_syncs VALUES(?,?,?,?,?,?,?,?,NULL)',
                       (str(uuid4()), s['athlete_id'], v['id'], s['id'], json.dumps(events), json.dumps(result), body.note, self.now()))
        return self.sync(s, v)

    def video_streams(self, aid, s, v, sync) -> list[dict]:
        """The measured angles on the session's clock. Without a sync they have no place there, so none are given."""
        f = self.frames(aid, v)
        if not f or sync is None:
            return []
        flag, model, out = None if sync['status'] == 'aligned' else 'sync_uncertain', json.loads(v['pose']), []
        for key, (metric, label) in JOINTS.items():
            if key in f['joints']:
                t = [calc.to_session(sync, x) for x in f['joints']['t_ms']]
                out.append({'id': f'{v["id"]}:{key}', 'kind': 'video', 'metric': metric, 'label': label, 'unit': 'deg', 'domain': 'performance', 't_ms': t,
                            'values': f['joints'][key], 'bad': set(), 'hz': v['fps'], 'step_ms': 1000 / v['fps'], 'gaps': [], 'source': 'Video', 'source_id': v['id'],
                            'method': f'{model["model"]}, {model["engine"]}, 2D estimate', 'flag': flag, 'video_t_ms': f['joints']['t_ms']})
        return out

    def check(self, aid, s, v, sync) -> dict | None:
        if v['pose_status'] != 'done' or sync is None:
            return None
        p, (watch, factor) = json.loads(v['pose']), self.cadence(aid, s)
        a, b = (calc.to_session(sync, x * 1000) for x in p['analysed_s'])
        return calc.compare_cadence(watch, factor, (p['values'].get('cadence') or {}).get('value'), a, b, sync['status'])

    # ---------------------------------------------------------------- weather
    def context(self, sid) -> dict | None:
        with self.database() as db:
            r = db.execute('SELECT * FROM connector_context WHERE session_id=? AND superseded_at IS NULL ORDER BY at DESC, rowid DESC LIMIT 1', (sid,)).fetchone()
        return {'id': r['id'], 'place': r['place'], 'place_from': r['place_from'], 'rows': json.loads(r['rows']), 'notes': json.loads(r['notes']), 'at': r['at']} if r else None

    def fetch_weather(self, aid, s) -> dict:
        """Weather of each hour of the session at the nearest listed town. Only the town's own coordinates leave the server."""
        if not s['start_utc']:
            raise HTTPException(422, 'The file does not say its time zone, so the hour of the weather is not known.')
        t, lat, lon = self.track(aid, s['id'])
        place, notes = None, []
        if t and self.route_shared(aid):
            p, km = places.nearest(sum(lat) / len(lat), sum(lon) / len(lon))
            if km <= PLACE_MAX_KM:
                place, came = p, f'nearest listed town to the route, {km:.0f} km away'
            else:
                notes.append(f'The nearest listed town is {km:.0f} km from the route, which is too far.')
        if place is None:
            with self.database() as db:
                r = db.execute('SELECT place_id FROM weather_athlete_place WHERE athlete_id=?', (aid,)).fetchone() or db.execute(
                    'SELECT p.place_id FROM weather_team_place p JOIN athletes a ON a.team_id=p.team_id WHERE a.id=?', (aid,)).fetchone()
            place, came = places.get(r['place_id']) if r else None, 'the training town set for this athlete or team, not the route'
        if place is None:
            raise HTTPException(422, ' '.join([*(notes or ['The route is not shared or not recorded.']), 'No training town is set for this athlete or team either, so there is no place to look up.']))
        start = dt.datetime.fromisoformat(s['start_utc'])
        end, rows = start + dt.timedelta(seconds=s['duration_s'] or 0), []
        hour = (start + dt.timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
        last = (end + dt.timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
        if (last - hour).total_seconds() / 3600 >= WEATHER_HOURS:
            notes.append(f'Only the first {WEATHER_HOURS} hours were looked up.')
        while hour <= last and len(rows) < WEATHER_HOURS:
            local = hour.astimezone(ZoneInfo(place['timezone']))
            try:
                w = environment.weather_at(place['geonameid'], local.date().isoformat(), local.strftime('%H:%M'))
                values = {m: w[k] for k, m in WEATHER if w.get(k) is not None}
                rows.append({'t_ms': (hour - start).total_seconds() * 1000, 'utc': hour.isoformat(), 'values': values, 'kind': w['kind'], 'source': w['credit']})
            except AdapterInputError as exc:
                notes.append(str(exc))
            try:
                sun = environment.solar_hour(place, hour)
            except Exception as exc:  # noqa: BLE001 - sunlight is an extra; its absence is said, not hidden
                sun = None
                notes.append(f'Sunlight for {hour:%H:%M} UTC could not be read ({type(exc).__name__}).')
            if sun:
                rows.append({'t_ms': (hour - start).total_seconds() * 1000, 'utc': hour.isoformat(), 'values': {'environment.solar_radiation': sun['solar_w_m2']},
                             'kind': sun['kind'], 'source': environment.SOURCE_CREDIT[sun['source']]})
            hour += dt.timedelta(hours=1)
        if not rows:
            raise HTTPException(422, ' '.join(dict.fromkeys(notes)) or 'No weather was found.')
        with self.lock, self.database() as db:
            db.execute('UPDATE connector_context SET superseded_at=? WHERE session_id=? AND superseded_at IS NULL', (self.now(), s['id']))
            db.execute('INSERT INTO connector_context VALUES(?,?,?,?,?,?,?,?,NULL)',
                       (str(uuid4()), aid, s['id'], places.label(place), came, json.dumps(rows), json.dumps(list(dict.fromkeys(notes))), self.now()))
        return self.context(s['id'])

    def weather_streams(self, s) -> list[dict]:
        c, out = self.context(s['id']), {}
        for r in (c or {}).get('rows', []):
            for m, v in r['values'].items():
                x = out.setdefault((m, r['kind'], r['source']), {'id': f'{c["id"]}:{m}:{r["kind"]}', 'kind': 'context', 'metric': m, 'label': m.split('.')[1].replace('_', ' '),
                                   'unit': METRICS[m].unit, 'domain': 'performance', 't_ms': [], 'values': [], 'bad': set(), 'hz': None, 'step_ms': 3600_000, 'gaps': [],
                                   'source': f'{r["source"]}, {c["place"]}', 'source_id': c['id'], 'method': f'{r["kind"]}, one value per hour, {c["place_from"]}', 'flag': None,
                                   'context_kind': r['kind']})
                x['t_ms'].append(r['t_ms'])
                x['values'].append(v)
        return list(out.values())

    # ---------------------------------------------------------------- everything together
    def streams(self, aid, s) -> tuple[list[dict], list[tuple[dict, dict | None]]]:
        vids = [(v, self.sync(s, v)) for v in self.videos(aid, s['id'])] if self.video_shared(aid) else []
        return self.signals(aid, s) + self.calculated(aid, s) + [x for v, y in vids for x in self.video_streams(aid, s, v, y)] + self.weather_streams(s), vids

    def route(self, aid, s) -> dict:
        """The shape of the route in metres from its first point. The place itself is not in it."""
        t, lat, lon = self.track(aid, s['id'])
        if not t:
            return {'state': 'not_recorded'}
        if not self.route_shared(aid):
            return {'state': 'not_shared'}
        k = max(1, len(t) // DRAW_POINTS + 1)
        east = np.cos(np.radians(lat[0])) * 111_320
        return {'state': 'shown', 't_ms': t[::k], 'x_m': [round((x - lon[0]) * east, 1) for x in lon[::k]], 'y_m': [round((y - lat[0]) * 110_574, 1) for y in lat[::k]]}

    def timeline(self, aid, sid) -> dict:
        s = self.session(aid, sid)
        streams, vids = self.streams(aid, s)
        shown = []
        for x in streams:
            if x['metric'] in POSITION:
                continue
            row = {k: x[k] for k in ('id', 'kind', 'metric', 'label', 'unit', 'source', 'method', 'hz', 'step_ms', 'gaps', 'flag')} | {
                'samples': len(x['t_ms']), 'out_of_range': len(x['bad']), 'context_kind': x.get('context_kind')}
            if len(x['t_ms']) > 2 * DRAW_POINTS:
                row['envelope'] = calc.envelope(x['t_ms'], x['values'], DRAW_POINTS // 2)
            else:
                row |= {'t_ms': [round(t, 1) for t in x['t_ms']], 'values': [round(v, 4) for v in x['values']]}
            shown.append(row)
        off = s['utc_offset_min']
        return {'athlete': self.code(aid), 'session': {k: s[k] for k in ('id', 'label', 'local_date', 'start_utc', 'start_local', 'utc_offset_min', 'duration_s', 'device', 'connector_id')}
                | {'synthetic': bool(s['synthetic']), 'time_zone': 'as the file states' if off is not None else 'the file does not state one' if s['start_utc'] else 'UTC is not known'},
                'streams': shown, 'route': self.route(aid, s), 'marks': self.marks(aid, sid), 'segments': self.segments(aid, s), 'context': self.context(sid),
                'videos': [self.public(v) | {'sync': y, 'cadence_check': self.check(aid, s, v, y)} for v, y in vids],
                'video_access': {'store': self.allowed(aid, VIDEO, 'collect'), 'show': self.video_shared(aid), 'real_data': real_data_on(), 'keep_days': keep_days()},
                'not_shared': [d for d in canonical.DOMAINS[:2] if d not in self.gw.shared(aid)], 'criteria': calc.CRITERIA,
                'versions': {'sync': calc.SYNC_VERSION, 'calculations': calc.CALC_VERSION, 'mapping': canonical.MAPPING_VERSION, 'pose': gait.ENGINE_VERSION}}

    @staticmethod
    def public(v) -> dict:
        return {k: v[k] for k in ('id', 'media_type', 'size', 'view', 'note', 'fps', 'frames', 'width', 'height', 'duration_s', 'header_utc', 'received_at', 'delete_after',
                                  'pose_status')} | {'synthetic': bool(v['synthetic']), 'pose': json.loads(v['pose']) if v['pose'] else None}

    def moment(self, aid, sid, at_ms: float) -> dict:
        """What each source says at one moment: the nearest recorded sample, or why there is none."""
        s = self.session(aid, sid)
        streams, vids = self.streams(aid, s)
        out = []
        for x in streams:
            if x['metric'] in POSITION:
                continue
            i = calc.nearest(x['t_ms'], at_ms, x['step_ms'])
            inside = x['t_ms'][0] <= at_ms <= x['t_ms'][-1]
            flag = (('no_sample' if inside else 'outside_recording') if i is None else 'out_of_range' if i in x['bad'] else x['flag'] or 'ok')
            out.append({'stream_id': x['id'], 'kind': x['kind'], 'metric': x['metric'], 'label': x['label'], 'unit': x['unit'], 'source': x['source'],
                        'value': None if i is None else round(x['values'][i], 4), 'sample_ms': None if i is None else round(x['t_ms'][i], 1),
                        'away_ms': None if i is None else round(x['t_ms'][i] - at_ms, 1), 'quality_flag': flag, 'context_kind': x.get('context_kind')})
        seen = []
        for v, y in vids:
            if y is None:
                continue
            ms, f = calc.to_video(y, at_ms), self.frames(aid, v)
            row = {'video_id': v['id'], 'video_s': round(ms / 1000, 3), 'inside': 0 <= ms <= v['duration_s'] * 1000, 'sync_status': y['status'], 'uncertainty_ms': calc.uncertainty_ms(y, ms)}
            if f and row['inside']:
                i = calc.nearest(f['t_ms'], ms, 1000 / v['fps'])
                if i is not None:
                    row['frame'] = {'video_s': f['t_ms'][i] / 1000, 'found': f['found'][i], 'visibility': f['visibility'][i], 'missing': f['missing'][i],
                                    'landmarks': dict(zip(f['names'], f['landmarks'][i])) if f['found'][i] else None}
            seen.append(row)
        start = dt.datetime.fromisoformat(s['start_utc']) if s['start_utc'] else None
        return {'t_ms': at_ms, 'utc': (start + dt.timedelta(milliseconds=at_ms)).isoformat() if start else None, 'values': out, 'videos': seen}

    def rows(self, aid, s, metric=None):
        """The unified rows, one recorded or calculated value each, in the order of the streams."""
        code, start = self.code(aid), dt.datetime.fromisoformat(s['start_utc']) if s['start_utc'] else None
        for x in self.streams(aid, s)[0]:
            if metric and x['metric'] != metric:
                continue
            for i, (t, v) in enumerate(zip(x['t_ms'], x['values'])):
                yield (code, s['id'], f'{x["id"]}:{i}', (start + dt.timedelta(milliseconds=t)).isoformat(timespec='milliseconds') if start else None, x['kind'], x['metric'],
                       v, x['unit'], x['source_id'], x['hz'], x['method'], 'out_of_range' if i in x['bad'] else x['flag'] or 'ok')

    def sources(self, aid, s) -> dict:
        """What the rows were made from, kept apart from them: originals, devices, videos, models, versions, permissions, syncs."""
        with self.database() as db:
            get = lambda q, *a: [dict(r) for r in db.execute(q, a)]  # noqa: E731
            consents = get("SELECT connector_id, domain, purpose, allowed, via, text_version, at FROM connector_consents WHERE athlete_id=? ORDER BY at, rowid", aid)
            originals = get('SELECT id, connector_id, kind, media_type, sha256, size, received_at, mapping_version, synthetic FROM connector_originals WHERE id IN '
                            '(SELECT original_id FROM connector_signals WHERE session_id=?)', s['id'])
            devices = get('SELECT id, name, manufacturer, model, identified FROM connector_devices WHERE id=?', s['device_id'])
            syncs = get('SELECT id, video_id, events, result, note, at, superseded_at FROM connector_syncs WHERE session_id=? ORDER BY at, rowid', s['id']) if self.video_shared(aid) else []
        vids = self.videos(aid, s['id']) if self.video_shared(aid) else []
        return {'originals': originals, 'devices': devices, 'videos': [self.public(v) | {'sha256': v['sha256']} for v in vids], 'consents': consents,
                'syncs': [r | {'events': json.loads(r['events']), 'result': json.loads(r['result'])} for r in syncs],
                'time': {k: s[k] for k in ('start_utc', 'start_local', 'utc_offset_min')},
                'versions': {'schema': SCHEMA_VERSION, 'sync': calc.SYNC_VERSION, 'calculations': calc.CALC_VERSION, 'mapping': canonical.MAPPING_VERSION, 'pose': gait.ENGINE_VERSION}}


def measure(track: dict, view: str, fps: float) -> tuple[dict, dict]:
    """The pose track as (summary, frames). Angles, cadence and contact time come from gait.py and only for a side view: from
    another angle a 2D angle is not the joint's angle."""
    t, names = np.asarray(track['t'], float), list(gait.LANDMARKS)
    xy = np.stack([track['xy'][k] for k in names], axis=1)
    vis = np.stack([track['vis'][k] for k in names], axis=1)
    core = [names.index(k) for k in CORE]
    seen = np.isfinite(xy).all(axis=2) & (vis >= gait.VIS_OK)
    found = np.isfinite(xy).all(axis=2).any(axis=1)
    info = track.get('video') or {}
    scale_w = info.get('resized_width') or info.get('width') or 1
    scale_h = scale_w * (info.get('height') or 1) / (info.get('width') or 1)
    norm = xy / np.array([scale_w, scale_h])
    frames = {'names': names, 't_ms': [round(x * 1000, 2) for x in t], 'found': [bool(x) for x in found], 'visibility': [round(float(x), 3) for x in vis[:, core].mean(axis=1)],
              'missing': [[names[j] for j in core if not row[j]] for row in seen],
              'landmarks': [[None if not np.isfinite(p).all() else [round(float(p[0]), 4), round(float(p[1]), 4), round(float(w), 2)] for p, w in zip(a, b)] for a, b in zip(norm, vis)],
              'joints': {'t_ms': []}}
    out = {'model': info.get('model') or track.get('form'), 'model_sha256': info.get('model_sha256'), 'engine': gait.ENGINE_VERSION, 'view': view, 'fps': fps,
           'frames': len(t), 'frames_with_pose_pct': round(100 * float(found.mean()), 1), 'core_visible_pct': round(100 * float(seen[:, core].all(axis=1).mean()), 1),
           'mean_visibility': round(float(vis[found][:, core].mean()), 3) if found.any() else None,
           'missing_by_landmark_pct': {names[j]: round(100 * float((~seen[:, j]).mean()), 1) for j in core if not seen[:, j].all()},
           'analysed_s': [round(float(t[0]), 3), round(float(t[-1]), 3)], 'values': {}, 'notes': [], 'quality': None,
           'claim': 'Estimates from one 2D camera. Not compared with a motion-capture system.'}
    out['pose_enough'] = out['frames_with_pose_pct'] >= calc.CRITERIA['pose_found_pct']
    if view != 'side':
        out['notes'].append('Angles and timing are measured only in a side view. Here only the landmarks and their visibility are kept.')
        return out, frames
    try:
        got = gait.analyze_track(track)
    except AdapterInputError as exc:
        out['notes'].append(str(exc))
        return out, frames
    d = got['detail']
    seg_t, seg, _, _ = gait._clean(track)
    joints = gait.joint_series(seg, 1 if d['direction'] == 'right' else -1)
    frames['joints'] = {'t_ms': [round(float(x) * 1000, 2) for x in seg_t]}
    for k in JOINTS:
        side = k.rsplit('_', 1)[-1]
        if np.isfinite(joints[k]).all() and (side not in ('left', 'right') or side in d['legs_used']):
            frames['joints'][k] = [round(float(x), 2) for x in joints[k]]
    for m in gait.POSE_METRICS:
        v = got['values'].get(m.metric_id)
        if v is not None:
            key = m.metric_id.split('.')[1].removesuffix('_spm').removesuffix('_deg')
            out['values'][key] = {'value': round(v, 2), 'unit': m.unit, 'label': m.label, 'trust': 'timing' if key in TIMING else 'rough'}
    out.update(quality=got['quality'], analysed_s=[round(float(seg_t[0]), 3), round(float(seg_t[-1]), 3)], strides={k: v['strides'] for k, v in d['legs'].items()})
    out['notes'] += got['notes']
    return out, frames


def install(router, ctx, gw) -> Movement:
    mv = Movement(ctx, gw)

    def session(aid, sid):
        return mv.session(aid, sid)

    @router.get('/connectors/athletes/{aid}/sessions')
    def sessions(aid: str, limit: int = Query(100, ge=1, le=500)):
        """The workouts and recordings that have signals, newest first."""
        with ctx.database() as db:
            ctx.must(db, 'athletes', aid, 'Athlete')
        if 'performance' not in gw.shared(aid):
            return {'sessions': [], 'not_shared': ['performance']}
        with ctx.database() as db:
            rows = [dict(r) for r in db.execute(
                "SELECT s.id, s.label, s.local_date, s.start_utc, s.start_local, s.duration_s, s.synthetic, s.connector_id, d.name AS device FROM connector_sessions s "
                "LEFT JOIN connector_devices d ON d.id=s.device_id WHERE s.athlete_id=? AND s.detail=1 AND s.kind IN ('activity', 'recording') "
                'ORDER BY s.local_date DESC, s.start_utc DESC LIMIT ?', (aid, limit))]
        return {'sessions': [{**r, 'synthetic': bool(r['synthetic'])} for r in rows], 'not_shared': []}

    @router.get('/connectors/athletes/{aid}/sessions/{sid}/timeline')
    def timeline(aid: str, sid: str):
        return mv.timeline(aid, sid)

    @router.get('/connectors/athletes/{aid}/sessions/{sid}/moment')
    def moment(aid: str, sid: str, t_ms: float = Query(ge=-86400_000, le=30 * 86400_000)):
        return mv.moment(aid, sid, t_ms)

    @router.get('/connectors/athletes/{aid}/sessions/{sid}/samples')
    def samples(aid: str, sid: str, metric: str | None = Query(default=None, max_length=60), offset: int = Query(0, ge=0), limit: int = Query(2000, ge=1, le=20000)):
        """The unified rows with what they were made from. Rows come in pages: `next` is the offset of the next one."""
        s, rows = session(aid, sid), []
        more = False
        for n, r in enumerate(mv.rows(aid, s, metric)):
            if n >= offset + limit:
                more = True
                break
            if n >= offset:
                rows.append(dict(zip(FIELDS, r)))
        return {'fields': FIELDS, 'rows': rows, 'next': offset + limit if more else None, 'sources': mv.sources(aid, s)}

    @router.get('/connectors/athletes/{aid}/sessions/{sid}/samples.csv')
    def samples_csv(aid: str, sid: str, metric: str | None = Query(default=None, max_length=60)):
        s = session(aid, sid)

        def lines():
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator='\n')
            w.writerow(FIELDS)
            for n, r in enumerate(mv.rows(aid, s, metric)):
                w.writerow(['' if x is None else x for x in r])
                if n % 2000 == 1999:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate()
            yield buf.getvalue()
        mark = 'SYNTHETIC_' if s['synthetic'] else ''
        return StreamingResponse(lines(), media_type='text/csv; charset=utf-8',
                                 headers={'Content-Disposition': f'attachment; filename="{mark}{mv.code(aid)}_{s["local_date"]}_samples.csv"', 'Cache-Control': 'no-store'})

    @router.post('/connectors/athletes/{aid}/sessions/{sid}/weather', status_code=201)
    def weather(aid: str, sid: str):
        return mv.fetch_weather(aid, session(aid, sid))

    @router.post('/connectors/athletes/{aid}/sessions/{sid}/videos', status_code=201)
    def add_video(aid: str, sid: str, upload: UploadFile = File(...), view: Literal['side', 'front', 'back', 'other'] = Form(...), note: str = Form('', max_length=300)):
        """The video of this session. view: where the camera stood. note: height, distance, anything about the camera."""
        return mv.add_video(aid, session(aid, sid), upload, view, note)

    @router.get('/connectors/athletes/{aid}/videos/{vid}')
    def one_video(aid: str, vid: str):
        return mv.public(mv.video(aid, vid))

    @router.get('/connectors/athletes/{aid}/videos/{vid}/file')
    def video_file(aid: str, vid: str, request: Request):
        """The video as it was added, in the pieces a browser asks for."""
        v = mv.video(aid, vid)
        size, path, aad = v['size'], gw._file(aid, vid), f'original:{vid}'
        head = {'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
        m = re.fullmatch(r'bytes=(\d*)-(\d*)', request.headers.get('range') or '')
        if not m or not any(m.groups()):
            return StreamingResponse(vault.read_range(path, aad, size, 0, size - 1), media_type=v['media_type'], headers={**head, 'Content-Length': str(size)})
        a, b = (int(m[1]), min(int(m[2] or size - 1), size - 1)) if m[1] else (max(0, size - int(m[2])), size - 1)
        if a > b:
            return Response(status_code=416, headers={**head, 'Content-Range': f'bytes */{size}'})
        return StreamingResponse(vault.read_range(path, aad, size, a, b), 206, media_type=v['media_type'],
                                 headers={**head, 'Content-Range': f'bytes {a}-{b}/{size}', 'Content-Length': str(b - a + 1)})

    @router.post('/connectors/athletes/{aid}/videos/{vid}/pose', status_code=202)
    def pose(aid: str, vid: str, body: PoseBody):
        """Measure up to 60 s of the video in the background. Read `pose_status` of the video to see when it is done."""
        v = mv.video(aid, vid)
        if not mv.start_pose(aid, v, body):
            raise HTTPException(409, 'This video is already being measured.')
        return {'pose_status': 'waiting'}

    @router.post('/connectors/athletes/{aid}/videos/{vid}/sync', status_code=201)
    def sync(aid: str, vid: str, body: SyncBody):
        """Say which moment of the video is which moment of the session. A new sync replaces the last one, which stays on record."""
        v = mv.video(aid, vid)
        return mv.set_sync(session(aid, v['session_id']), v, body)

    @router.delete('/connectors/athletes/{aid}/videos/{vid}')
    def delete_video(aid: str, vid: str):
        mv._delete([mv.video(aid, vid)])
        return {'deleted': vid}

    return mv
