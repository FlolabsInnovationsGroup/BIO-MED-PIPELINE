"""Pipeline Atlas API (/api/v3). Additive: every /api/v2 Neuro-Buddy route keeps working.

Shared directory: the existing `teams` and `athletes` tables ARE the Atlas directory, so a team
or athlete created in any pipeline (including the EEG workspace) is the same UUID everywhere.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import dataclasses
import csv
import hashlib
import json
import re
import shutil
import os
import threading
import time
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import adapter_base, adapters, baseline, checkin, checkin_page, datasets, environment, foods, places, stations, evidence, hrv, hrv_report, inputs, labpdf, physionet, registry, report_plan, research, steering, versions
from . import ai_modes, modes_common, ui_modes
from . import viz
from . import health
from . import age_gate, privacy, signup
import logging

log = logging.getLogger('atlas.api')

UUID = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
EEG_REPORT_ID = re.compile(r'^eeg-([0-9a-fA-F-]{36})(?:-([0-9a-fA-F-]{36}))?(?:~(b\d{1,4}|t))?$')
REPORT_COLS = ('id,job_id,team_id,athlete_id,pipeline_id,module_id,title,role,subject_key,revision,active,'
               'measurement_date,created_at,engine_version,quality,source,inputs,kind')
ROLES = ('baseline', 'testing', 'reference')   # reference = footage of a reference runner (P03)
HRV_SUFFIXES = ('.hea',) + hrv.ANNOTATION_SUFFIXES + hrv.RR_TABLE_SUFFIXES
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
REPORT_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
EEG_Z = 3.0


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class BulkShelfDelete(BaseModel):
    team_id: str | None = None
    athlete_id: str | None = None
    pipeline_id: str | None = None
    module_id: str | None = None
    role: str | None = None


class AthleteBody(BaseModel):
    team_id: str = Field(min_length=36, max_length=36)
    name: str = Field(min_length=1, max_length=120)


class ShelfBody(BaseModel):
    athlete_id: str = Field(min_length=36, max_length=36)
    pipeline_id: str = Field(pattern=r'^P\d{2}$')
    module_id: str = Field(min_length=1, max_length=40)
    role: str = 'baseline'
    protocol: str = Field(default='resting', max_length=40)
    label: str | None = Field(default=None, max_length=120)
    measurement_date: str | None = Field(default=None, max_length=40)


class ImportBody(BaseModel):
    shelf_id: str = Field(min_length=36, max_length=36)
    provider: str
    dataset: str = Field(max_length=40)
    record: str = Field(max_length=64)
    link: str | None = Field(default=None, max_length=300)
    acknowledge_license: bool = False


class SeriesBody(BaseModel):
    athlete_id: str = Field(min_length=36, max_length=36)
    module_id: str = Field(min_length=1, max_length=40)
    participant: str = Field(min_length=1, max_length=40)
    link: str | None = Field(default=None, max_length=300)
    acknowledge_license: bool = False
    max_baselines: int | None = Field(default=None, ge=1, le=200)


class ResolveBody(BaseModel):
    link: str = Field(default='', max_length=300)
    dataset_id: str | None = Field(default=None, max_length=40)
    module_id: str | None = Field(default=None, max_length=40)


class FixtureBody(BaseModel):
    fixture_id: str = Field(min_length=1, max_length=40)


class CheckinBody(BaseModel):
    athlete_id: str = Field(min_length=36, max_length=36)
    role: str = Field(pattern='^(baseline|testing)$')
    email: str = Field(min_length=3, max_length=254)
    days_valid: int = Field(default=7, ge=1, le=30)


class JobBody(BaseModel):
    mode: str = Field(pattern='^(single|athlete|team)$')
    target_id: str = Field(min_length=36, max_length=36)
    pipeline_id: str = Field(pattern=r'^P\d{2}$')
    module_id: str = Field(min_length=1, max_length=40)
    test_shelf_id: str | None = None
    params: dict = Field(default_factory=dict)
    version_id: str | None = Field(default=None, max_length=36)   # coach-made Atlas version (None = Standard Atlas)


class VersionBody(BaseModel):
    name: str = Field(default='', max_length=80)      # empty = "Conversation N"; each chat conversation is one version
    description: str = Field(default='', max_length=2000)
    settings: dict = Field(default_factory=dict)


class SteerItem(BaseModel):
    id: str = Field(max_length=60)
    value: float | None = None
    pipeline: str = Field(default='', max_length=3)
    remove: bool = False


class SteerBody(BaseModel):
    steers: list[SteerItem] = Field(default_factory=list, max_length=40)


class VersionPreviewBody(BaseModel):
    athlete_id: str | None = Field(default=None, min_length=36, max_length=36)
    team_id: str | None = Field(default=None, min_length=36, max_length=36)      # whole team: every athlete in it
    settings: dict = Field(default_factory=dict)


class VersionRunBody(BaseModel):
    athlete_id: str | None = Field(default=None, min_length=36, max_length=36)   # None = every athlete with reports


class AIItem(BaseModel):
    kind: str = Field(pattern='^(report|athlete|team|branch)$')
    id: str = Field(min_length=1, max_length=120)
    pipeline_id: str | None = None
    module_id: str | None = None


class AIBody(BaseModel):
    items: list[AIItem] = Field(min_length=1, max_length=200)
    date_range_days: int | None = Field(default=None, ge=1, le=3650)
    include_ai_reports: bool = False


class ScheduleGenerate(BaseModel):      # Scheduling Buddy (owner 2026-12-15)
    start: str | None = Field(default=None, max_length=10)       # local date YYYY-MM-DD (default today)
    weeks: int = Field(default=4, ge=1, le=12)


class ScheduleEvents(BaseModel):
    events: list[dict] = Field(default_factory=list, max_length=600)   # schedule.MAX_EVENTS
    title: str | None = Field(default=None, max_length=160)


class ScheduleChat(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    today: str | None = Field(default=None, max_length=10)


class ChatBody(BaseModel):
    message: str | None = Field(default=None, max_length=2000)   # coach_chat.MAX_MESSAGE_CHARS
    mode_id: str | None = Field(default=None, max_length=36)     # AI Analysis mode for this answer (None/'original' = Original)


class ModeBody(BaseModel):
    name: str = Field(default='', max_length=80)
    description: str = Field(default='', max_length=400)
    settings: dict = Field(default_factory=dict)


class AreaBody(BaseModel):
    selector: str = Field(max_length=300)
    label: str = Field(default='', max_length=80)
    page: str = Field(default='all', max_length=20)
    outline: str = Field(default='', max_length=4000)


class ModeSteerBody(BaseModel):
    steers: list[dict] = Field(default_factory=list, max_length=40)
    wish: str | None = Field(default=None, max_length=300)


def install(app, base):
    router = APIRouter(prefix='/api/v3')
    database, LOCK = base.database, base.LOCK
    ROOT = (base.STORAGE / 'atlas').resolve()
    SHELVES, REPORTS = ROOT / 'shelves', ROOT / 'reports'
    for folder in (ROOT, SHELVES, REPORTS):
        folder.mkdir(parents=True, exist_ok=True)
    datasets.CACHE_ROOT = ROOT / 'datasets'   # original public-dataset files, fetched on request only
    from . import gait
    gait.MODEL_DIR = ROOT / 'models'           # pose model files, downloaded once and checked by SHA-256
    foods.CACHE_DIR = ROOT / 'datasets' / 'usda-fdc-sr-legacy'   # P07 food table, downloaded once (public domain)
    places.CACHE_DIR = ROOT / 'datasets' / 'geonames'           # P08 places + time zones (CC BY 4.0)
    stations.CACHE_DIR = ROOT / 'datasets' / 'meteostat'        # P08 weather stations for past sessions (CC BY 4.0)
    workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='atlas-jobs')
    importers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='atlas-imports')
    ai_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix='atlas-ai')
    coach_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix='atlas-ai-coach')   # own pool: _ai_one waits on it
    app.state.atlas_executors = (workers, importers, ai_workers, coach_workers)

    with LOCK, database() as db:
        db.executescript('''
        ''' + privacy.SCHEMA + age_gate.SCHEMA + signup.SCHEMA + '''
        CREATE TABLE IF NOT EXISTS atlas_shelves (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), pipeline_id TEXT NOT NULL,
          module_id TEXT NOT NULL, role TEXT NOT NULL, protocol TEXT NOT NULL, label TEXT NOT NULL,
          measurement_date TEXT, source_id TEXT NOT NULL DEFAULT 'downloads', provenance TEXT,
          created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_atlas_shelves ON atlas_shelves(athlete_id, pipeline_id, module_id);
        CREATE TABLE IF NOT EXISTS atlas_files (
          id TEXT PRIMARY KEY, shelf_id TEXT NOT NULL REFERENCES atlas_shelves(id), name TEXT NOT NULL,
          sha256 TEXT NOT NULL, size_bytes INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS atlas_imports (
          id TEXT PRIMARY KEY, shelf_id TEXT NOT NULL, provider TEXT NOT NULL, dataset TEXT NOT NULL,
          record TEXT NOT NULL, status TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS atlas_jobs (
          id TEXT PRIMARY KEY, mode TEXT NOT NULL, target_id TEXT NOT NULL, pipeline_id TEXT NOT NULL,
          module_id TEXT NOT NULL, test_shelf_id TEXT, params TEXT NOT NULL, status TEXT NOT NULL,
          stage TEXT, error TEXT, idempotency_key TEXT NOT NULL, result TEXT, team_id TEXT, athlete_id TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS atlas_reports (
          id TEXT PRIMARY KEY, job_id TEXT, team_id TEXT NOT NULL, athlete_id TEXT NOT NULL,
          pipeline_id TEXT NOT NULL, module_id TEXT NOT NULL, title TEXT NOT NULL, role TEXT NOT NULL,
          subject_key TEXT NOT NULL, revision INTEGER NOT NULL, active INTEGER NOT NULL,
          measurement_date TEXT, created_at TEXT NOT NULL, engine_version TEXT NOT NULL,
          quality TEXT, source TEXT, inputs TEXT, kind TEXT NOT NULL DEFAULT 'pipeline');
        CREATE INDEX IF NOT EXISTS ix_atlas_reports ON atlas_reports(athlete_id, pipeline_id, module_id);
        CREATE TABLE IF NOT EXISTS atlas_baselines (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL, pipeline_id TEXT NOT NULL, module_id TEXT NOT NULL,
          metric_id TEXT NOT NULL, version TEXT NOT NULL, snapshot TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(athlete_id, metric_id, version));
        CREATE TABLE IF NOT EXISTS atlas_checkin_requests (
          id TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE, athlete_id TEXT NOT NULL, pipeline_id TEXT NOT NULL,
          module_id TEXT NOT NULL, role TEXT NOT NULL, protocol TEXT NOT NULL, email TEXT NOT NULL,
          created_at TEXT NOT NULL, expires_at TEXT NOT NULL, status TEXT NOT NULL, delivery TEXT,
          answered_at TEXT, shelf_id TEXT, note TEXT);
        CREATE INDEX IF NOT EXISTS ix_atlas_checkins ON atlas_checkin_requests(athlete_id, module_id);
        CREATE TABLE IF NOT EXISTS atlas_ai_runs (
          id TEXT PRIMARY KEY, scope TEXT NOT NULL, status TEXT NOT NULL, error TEXT, result TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS atlas_ai_chats (
          id TEXT PRIMARY KEY, turns TEXT NOT NULL, status TEXT NOT NULL, error TEXT, updated_at TEXT NOT NULL);
        UPDATE atlas_ai_chats SET status='failed', error='Server stopped while Claude was answering. Send it again.'
          WHERE status='thinking';
        CREATE TABLE IF NOT EXISTS atlas_ai_protocols (
          id TEXT PRIMARY KEY, data TEXT, status TEXT NOT NULL, error TEXT, warnings TEXT, model TEXT,
          updated_at TEXT NOT NULL);
        UPDATE atlas_ai_protocols SET status='failed', error='Server stopped while Claude was writing the protocol. Create it again.'
          WHERE status='thinking';
        CREATE TABLE IF NOT EXISTS atlas_schedules (
          athlete_id TEXT PRIMARY KEY, title TEXT, events TEXT NOT NULL, status TEXT NOT NULL, error TEXT, report_id TEXT,
          report_created_at TEXT, chat TEXT NOT NULL, history TEXT NOT NULL, model TEXT, updated_at TEXT NOT NULL);
        UPDATE atlas_schedules SET status='failed', error='Server stopped while Claude was working on the schedule. Try again.'
          WHERE status='thinking';
        UPDATE atlas_jobs SET status='interrupted', error='Server stopped before the job finished. Retry it.'
          WHERE status IN ('queued','running','generating_report');
        UPDATE atlas_imports SET status='failed', error='Server stopped during import. Import again.'
          WHERE status='importing';
        UPDATE atlas_ai_runs SET status='failed', error='Server stopped during AI processing.'
          WHERE status IN ('queued','running');
        ''')
        cols = {r['name'] for r in db.execute('PRAGMA table_info(atlas_reports)')}
        for col in ('parent_id', 'group_role'):   # report folders: longitudinal report -> its baseline/testing reports
            if col not in cols:
                db.execute(f'ALTER TABLE atlas_reports ADD COLUMN {col} TEXT')
        db.execute('CREATE INDEX IF NOT EXISTS ix_atlas_reports_parent ON atlas_reports(parent_id)')
        if 'version_id' not in cols:   # coach-made Atlas versions (owner 2026-12-12): NULL = Standard Atlas
            db.execute('ALTER TABLE atlas_reports ADD COLUMN version_id TEXT')
        db.execute('CREATE TABLE IF NOT EXISTS atlas_versions (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, '
                   'settings TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS atlas_version_chats (id TEXT PRIMARY KEY, turns TEXT NOT NULL, '
                   'status TEXT NOT NULL, error TEXT, updated_at TEXT NOT NULL)')
        db.execute("UPDATE atlas_version_chats SET status='failed', error='Server stopped while Claude was answering. Send it again.' "
                   "WHERE status='thinking'")
        # AI Analysis modes (owner 2026-12-13 05:54Z): each mode conversation is one mode of the coach chat
        db.execute('CREATE TABLE IF NOT EXISTS atlas_ai_modes (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, '
                   'settings TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS atlas_ai_mode_chats (id TEXT PRIMARY KEY, turns TEXT NOT NULL, '
                   'status TEXT NOT NULL, error TEXT, updated_at TEXT NOT NULL)')
        db.execute("UPDATE atlas_ai_mode_chats SET status='failed', error='Server stopped while Claude was answering. Send it again.' "
                   "WHERE status='thinking'")
        # Input-tab Guide chat: layout modes (same shape as AI modes) and the UI guide conversation
        for t in ('atlas_ui_modes',):
            db.execute(f'CREATE TABLE IF NOT EXISTS {t} (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, '
                       'settings TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)')
        for t in ('atlas_ui_mode_chats', 'atlas_ui_guide_chats'):
            db.execute(f'CREATE TABLE IF NOT EXISTS {t} (id TEXT PRIMARY KEY, turns TEXT NOT NULL, '
                       'status TEXT NOT NULL, error TEXT, updated_at TEXT NOT NULL)')
            db.execute(f"UPDATE {t} SET status='failed', error='Server stopped while Claude was answering. Send it again.' "
                       "WHERE status='thinking'")
        if 'job_id' not in {r['name'] for r in db.execute('PRAGMA table_info(atlas_checkin_requests)')}:
            db.execute('ALTER TABLE atlas_checkin_requests ADD COLUMN job_id TEXT')   # the auto-run of an answered testing check-in

    # ------------------------------------------------------------------ helpers
    def must(db, table, key, what):
        row = db.execute(f'SELECT * FROM {table} WHERE id=?', (key,)).fetchone()
        if row is None:
            raise HTTPException(404, f'{what} not found.')
        return dict(row)

    def runnable(pipeline_id, module_id):
        return module_id == 'hrv' and pipeline_id == 'P01' or adapters.get(pipeline_id, module_id) is not None

    def check_module(pipeline_id, module_id):
        mod = registry.module(pipeline_id, module_id)
        if mod is None:
            raise HTTPException(404, 'Unknown pipeline or sub-pipeline.')
        return mod

    def shelf_dir(shelf_id):
        p = (SHELVES / shelf_id).resolve()
        if not UUID.fullmatch(shelf_id) or not p.is_relative_to(SHELVES):
            raise HTTPException(422, 'Unknown shelf.')
        return p

    def report_dir(report_id):
        p = (REPORTS / report_id).resolve()
        if not UUID.fullmatch(report_id) or not p.is_relative_to(REPORTS):
            raise HTTPException(404, 'Report not found.')
        return p

    def shelf_files(db, shelf_id):
        return [dict(r) for r in db.execute('SELECT id,name,sha256,size_bytes FROM atlas_files WHERE shelf_id=? ORDER BY name', (shelf_id,))]

    def shelf_status(db, shelf):
        imp = db.execute('SELECT status,error FROM atlas_imports WHERE shelf_id=? ORDER BY created_at DESC LIMIT 1', (shelf['id'],)).fetchone()
        files = shelf_files(db, shelf['id'])
        busy = db.execute("SELECT 1 FROM atlas_jobs WHERE status IN ('queued','running','generating_report') AND "
                          "(test_shelf_id=? OR target_id=? OR (mode='athlete' AND target_id=?)) LIMIT 1",
                          (shelf['id'], shelf['id'], shelf['athlete_id'])).fetchone()
        if imp and imp['status'] == 'importing':
            return 'Importing', [], files
        if busy:
            return 'Processing', [], files
        if not files:
            if imp and imp['status'] == 'failed':
                return 'Failed', [imp['error'] or 'Import failed.'], files
            return 'No data', [], files
        if shelf['module_id'] == 'hrv':
            info = hrv.describe_inputs([f['name'] for f in files])
        else:
            ad = adapters.get(shelf['pipeline_id'], shelf['module_id'])
            info = ad.describe_inputs([f['name'] for f in files]) if ad else {'ready': False, 'missing': ['sub-pipeline has no adapter']}
        if not info['ready']:
            return 'Needs files', info['missing'], files
        done = db.execute("SELECT 1 FROM atlas_reports WHERE active=1 AND version_id IS NULL AND inputs LIKE ? LIMIT 1",
                          (f'%"test_shelf_id": "{shelf["id"]}"%',)).fetchone()   # a report was made FROM this shelf
        return ('Report ready' if done else 'Ready'), [], files

    def shelf_out(db, shelf):
        status, missing, files = shelf_status(db, shelf)
        out = {k: shelf[k] for k in ('id', 'athlete_id', 'pipeline_id', 'module_id', 'role', 'protocol', 'label',
                                     'measurement_date', 'source_id', 'created_at')}
        out.update(status=status, missing=missing, files=files,
                   provenance=json.loads(shelf['provenance']) if shelf.get('provenance') else None)
        return out

    def ready_shelves(db, athlete_id, module_id, role=None, protocol=None):
        rows = [dict(r) for r in db.execute('SELECT * FROM atlas_shelves WHERE athlete_id=? AND module_id=? ORDER BY created_at',
                                            (athlete_id, module_id))]
        out = []
        for r in rows:
            if role and r['role'] != role:
                continue
            if protocol and r['protocol'] != protocol:
                continue
            status, _, _ = shelf_status(db, r)
            if status in ('Ready', 'Report ready'):
                out.append(r)
        return out

    # ------------------------------------------------------------------ catalogue
    @router.get('/pipelines')
    def pipelines():
        with database() as db:
            shelf_counts = {(r['pipeline_id'], r['module_id']): r['n'] for r in db.execute(
                'SELECT pipeline_id,module_id,COUNT(*) n FROM atlas_shelves GROUP BY pipeline_id,module_id')}
            report_counts = {(r['pipeline_id'], r['module_id']): r['n'] for r in db.execute(
                'SELECT pipeline_id,module_id,COUNT(*) n FROM atlas_reports WHERE active=1 AND version_id IS NULL GROUP BY pipeline_id,module_id')}
            eeg_recordings = db.execute('SELECT COUNT(*) FROM recordings').fetchone()[0]
            eeg_reports = db.execute("SELECT COUNT(*) FROM jobs WHERE status='completed'").fetchone()[0]
        out = []
        for p in registry.PIPELINES:
            mods = []
            for m in p['modules']:
                key = (p['id'], m['id'])
                datasets, reports = shelf_counts.get(key, 0), report_counts.get(key, 0)
                if m['id'] == 'eeg':
                    datasets, reports = eeg_recordings, eeg_reports
                ad = adapters.get(p['id'], m['id'])
                extra = {'adapter': ad.catalogue()} if ad else {}
                if m['id'] == 'hrv':
                    extra = {'adapter': {'engine': hrv.ENGINE_VERSION, 'accept': ','.join(HRV_SUFFIXES), 'fixtures': [],
                                         'min_baseline_shelves': hrv.METRICS[0].min_sessions, 'synthetic_only': False}}
                extra['inputs'] = inputs.for_module(p['id'], m['id'])
                mods.append({**m, **extra, 'datasets': datasets, 'reports': reports,
                             'providers': [{'id': x['id'], 'name': x['name'], 'status': x['status'], 'kind': x['kind']}
                                           for x in registry.providers_for(p['id'], m['id'])]})
            out.append({**p, 'modules': mods, 'datasets': sum(m['datasets'] for m in mods),
                        'reports': sum(m['reports'] for m in mods)})
        return {'pipelines': out, 'status_labels': list(registry.STATUS_LABELS)}

    @router.get('/providers')
    def providers(pipeline_id: str | None = None, module_id: str | None = None):
        items = list(registry.PROVIDERS.values())
        if pipeline_id and module_id:
            items = registry.providers_for(pipeline_id, module_id)
        return {'providers': items}

    @router.get('/templates/{name}')
    def template(name: str):
        path = inputs.template_path(name)
        if path is None:
            raise HTTPException(404, 'Unknown template.')
        return FileResponse(path, media_type='text/csv', filename=name)

    # ------------------------------------------------------------------ directory
    @router.get('/directory')
    def directory(pipeline_id: str | None = None, module_id: str | None = None):
        with database() as db:
            teams = [dict(r) for r in db.execute('SELECT id,name,created_at FROM teams ORDER BY name COLLATE NOCASE, created_at')]
            athletes = [dict(r) for r in db.execute('SELECT id,team_id,name,created_at FROM athletes ORDER BY name COLLATE NOCASE, created_at')]
            q, args = 'SELECT * FROM atlas_shelves', []
            if pipeline_id and module_id:
                q, args = q + ' WHERE pipeline_id=? AND module_id=?', [pipeline_id, module_id]
            elif pipeline_id:   # the whole pipeline: every sub-pipeline's shelves under each athlete
                q, args = q + ' WHERE pipeline_id=?', [pipeline_id]
            shelves = [shelf_out(db, dict(r)) for r in db.execute(q + ' ORDER BY created_at', args)]
        by_athlete = {}
        for s in shelves:
            by_athlete.setdefault(s['athlete_id'], []).append(s)
        for t in teams:
            t['athletes'] = [{**a, 'shelves': by_athlete.get(a['id'], [])} for a in athletes if a['team_id'] == t['id']]
        return {'teams': teams}

    @router.post('/teams', status_code=201)
    def add_team(body: NameBody):
        key, name = str(uuid4()), body.name.strip()
        if not name:
            raise HTTPException(422, 'Team name is required.')
        with LOCK, database() as db:
            db.execute('INSERT INTO teams VALUES(?,?,?)', (key, name, base.now()))
        return {'id': key, 'name': name}

    @router.post('/athletes', status_code=201)
    def add_athlete(body: AthleteBody):
        key, name = str(uuid4()), body.name.strip()
        if not name:
            raise HTTPException(422, 'Athlete name is required.')
        with LOCK, database() as db:
            must(db, 'teams', body.team_id, 'Team')
            db.execute('INSERT INTO athletes VALUES(?,?,?,?)', (key, body.team_id, name, base.now()))
        return {'id': key, 'team_id': body.team_id, 'name': name}

    # ------------------------------------------------------------------ shelves
    def age_stop(db, athlete_id):
        why = age_gate.held(db, athlete_id)          # under 18 without a parent's agreement, or not agreed at sign-up
        if why:
            raise HTTPException(409, why + ' Nothing new can be added until then.')

    @router.post('/shelves', status_code=201)
    def add_shelf(body: ShelfBody):
        mod = check_module(body.pipeline_id, body.module_id)
        if not runnable(body.pipeline_id, body.module_id):
            raise HTTPException(422, f'{mod["name"]} has no Atlas input shelves ({mod["status"]}).')
        if body.role not in ROLES:
            raise HTTPException(422, 'Role must be baseline, testing or reference.')
        if body.role == 'reference' and not getattr(adapters.get(body.pipeline_id, body.module_id), 'reference_footage', False):
            raise HTTPException(422, f'{mod["name"]} has no reference footage; use baseline or testing.')
        key = str(uuid4())
        with LOCK, database() as db:
            must(db, 'athletes', body.athlete_id, 'Athlete')
            age_stop(db, body.athlete_id)
            n = db.execute('SELECT COUNT(*) FROM atlas_shelves WHERE athlete_id=? AND module_id=? AND role=?',
                           (body.athlete_id, body.module_id, body.role)).fetchone()[0]
            label = (body.label or '').strip() or f'{body.role.title()} {n + 1}'
            db.execute('INSERT INTO atlas_shelves(id,athlete_id,pipeline_id,module_id,role,protocol,label,measurement_date,created_at) '
                       'VALUES(?,?,?,?,?,?,?,?,?)', (key, body.athlete_id, body.pipeline_id, body.module_id, body.role,
                                                    body.protocol.strip() or 'resting', label, body.measurement_date, base.now()))
            shelf_dir(key).mkdir(parents=True, exist_ok=True)
            return shelf_out(db, must(db, 'atlas_shelves', key, 'Shelf'))

    @router.get('/shelves')
    def list_shelves(pipeline_id: str | None = None, module_id: str | None = None, athlete_id: str | None = None):
        q, args = 'SELECT * FROM atlas_shelves WHERE 1=1', []
        for col, val in (('pipeline_id', pipeline_id), ('module_id', module_id), ('athlete_id', athlete_id)):
            if val:
                q += f' AND {col}=?'
                args.append(val)
        with database() as db:
            return {'shelves': [shelf_out(db, dict(r)) for r in db.execute(q + ' ORDER BY created_at', args)]}

    def _drop_shelves(db, ids):
        """Delete shelves (rows + stored files). Reports made from them are kept. Caller holds LOCK."""
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            m = ','.join('?' * len(chunk))
            db.execute(f'DELETE FROM atlas_files WHERE shelf_id IN ({m})', chunk)
            db.execute(f'DELETE FROM atlas_imports WHERE shelf_id IN ({m})', chunk)
            db.execute(f'DELETE FROM atlas_shelves WHERE id IN ({m})', chunk)

    @router.delete('/shelves/{shelf_id}')
    def delete_shelf(shelf_id: str):
        with LOCK, database() as db:
            shelf = must(db, 'atlas_shelves', shelf_id, 'Shelf')
            status, _, _ = shelf_status(db, shelf)
            if status in ('Processing', 'Importing'):
                raise HTTPException(409, 'This shelf is in use. Try again when the job or import finishes.')
            _drop_shelves(db, [shelf_id])
        shutil.rmtree(shelf_dir(shelf_id), ignore_errors=True)
        return {'deleted': True, 'id': shelf_id, 'reports_kept': True}

    @router.post('/shelves/delete')
    def delete_shelves(body: BulkShelfDelete):
        """Delete every shelf of a team or an athlete, optionally only in one pipeline / part / role.
        Teams, athletes and reports are kept. Refused while any of those shelves is importing or being processed."""
        if not (body.team_id or body.athlete_id):
            raise HTTPException(400, 'Say whose shelves to delete: a team or an athlete.')
        if body.role and body.role not in ('baseline', 'testing', 'reference'):
            raise HTTPException(400, 'Role must be baseline, testing or reference.')
        if body.module_id and not body.pipeline_id:
            raise HTTPException(400, 'A part needs its pipeline.')
        with LOCK, database() as db:
            if body.athlete_id:
                a = must(db, 'athletes', body.athlete_id, 'Athlete')
                if body.team_id and a['team_id'] != body.team_id:
                    raise HTTPException(400, 'That athlete is not in that team.')
                aids = [body.athlete_id]
            else:
                must(db, 'teams', body.team_id, 'Team')
                aids = [r['id'] for r in db.execute('SELECT id FROM athletes WHERE team_id=?', (body.team_id,))]
            if not aids:
                return {'deleted': True, 'shelves': 0, 'reports_kept': True}
            q = f'SELECT * FROM atlas_shelves WHERE athlete_id IN ({",".join("?" * len(aids))})'
            args = list(aids)
            for col in ('pipeline_id', 'module_id', 'role'):
                val = getattr(body, col)
                if val:
                    q += f' AND {col}=?'
                    args.append(val)
            shelves = [dict(r) for r in db.execute(q, args)]
            busy = [s['label'] for s in shelves if shelf_status(db, s)[0] in ('Processing', 'Importing')]
            if busy:
                raise HTTPException(409, f'{len(busy)} of these shelves are in use (import or analysis running). '
                                         'Try again when it finishes. Nothing was deleted.')
            ids = [s['id'] for s in shelves]
            _drop_shelves(db, ids)
        for sid in ids:
            shutil.rmtree(shelf_dir(sid), ignore_errors=True)
        return {'deleted': True, 'shelves': len(ids), 'reports_kept': True}

    def _safe_name(name, shelf=None):
        name = Path(name or '').name
        ad = adapters.get(shelf['pipeline_id'], shelf['module_id']) if shelf else None
        suffixes = ad.suffixes if ad else HRV_SUFFIXES
        if (not name or name.startswith('.') or len(name) > 200 or not re.fullmatch(r'[A-Za-z0-9 _.()+-]+', name)
                or not name.lower().endswith(suffixes)):
            if ad:
                raise HTTPException(400, f'Unsupported file for {ad.name}: {name[:80]!r}. Expected: {ad.intake_note}')
            raise HTTPException(400, f'Unsupported file for HRV: {name[:80]!r}. Use RR CSV/TXT, or a WFDB .hea with its beat annotation file.')
        return name

    def _store_files(db, shelf_id, files):
        """files: [(name, bytes)]. Replaces same-named files atomically."""
        folder = shelf_dir(shelf_id)
        folder.mkdir(parents=True, exist_ok=True)
        stored = []
        for name, data in files:
            tmp = folder / f'.{uuid4().hex}.part'
            tmp.write_bytes(data)
            tmp.replace(folder / name)
            digest = hashlib.sha256(data).hexdigest()
            db.execute('DELETE FROM atlas_files WHERE shelf_id=? AND name=?', (shelf_id, name))
            db.execute('INSERT INTO atlas_files VALUES(?,?,?,?,?,?)', (str(uuid4()), shelf_id, name, digest, len(data), base.now()))
            stored.append({'name': name, 'sha256': digest, 'size_bytes': len(data)})
        return stored

    @router.post('/labpdf/extract')
    async def labpdf_extract(upload: UploadFile = File(...)):
        """Read a lab report PDF for the review form. Nothing is stored: the coach checks the values, then the PDF is
        saved with the session together with the confirmed values."""
        data = await upload.read(labpdf.MAX_BYTES + 1)
        try:
            return labpdf.read_lab_pdf(data, _safe_upload_name(upload.filename))
        except labpdf.LabPdfError as exc:
            raise HTTPException(422, str(exc)) from exc

    def _safe_upload_name(name):
        return re.sub(r'[^A-Za-z0-9._ -]+', '_', (name or 'lab.pdf'))[:120]

    @router.post('/shelves/{shelf_id}/files', status_code=201)
    async def upload_files(shelf_id: str, uploads: list[UploadFile] = File(...)):
        if not uploads or len(uploads) > 10:
            raise HTTPException(400, 'Choose 1 to 10 files.')
        with database() as db:
            shelf = must(db, 'atlas_shelves', shelf_id, 'Shelf')
        if not runnable(shelf['pipeline_id'], shelf['module_id']):
            raise HTTPException(422, 'This sub-pipeline does not accept file uploads yet.')
        payload = []
        for up in uploads:
            name = _safe_name(up.filename, shelf)
            ad_up = adapters.get(shelf['pipeline_id'], shelf['module_id'])
            limit_mb = getattr(ad_up, 'max_upload_mb', None) or MAX_UPLOAD_BYTES // (1024 * 1024)
            data = await up.read(limit_mb * 1024 * 1024 + 1)
            if len(data) > limit_mb * 1024 * 1024:
                raise HTTPException(413, f'{name} is larger than {limit_mb} MB.')
            if not data:
                raise HTTPException(400, f'{name} is empty.')
            payload.append((name, data))
        return _accept_files(shelf, payload, 'downloads', _entry_source(payload))

    def _entry_source(payload):
        """An entry the Atlas wrote from a connected account names its source. Kept as the shelf's provenance, so a source
        whose terms forbid AI use (Withings) stays out of the AI analysis after the coach's Import."""
        for name, data in payload:
            if not name.lower().endswith('.json') or b'"weigh_in"' not in data:
                continue
            try:
                doc = json.loads(data)
            except ValueError:
                continue
            src = doc.get('source') if isinstance(doc, dict) else None
            if isinstance(src, dict) and src.get('provider'):
                name_ = str(src.get('provider_name') or src['provider'])[:60]
                ok = src.get('ai_allowed') is not False
                return {'provider': str(src['provider'])[:40], 'provider_name': name_, 'item_id': str(src.get('item_id') or '')[:120],
                        'device': str(src.get('device') or '')[:120], 'synthetic': bool(doc.get('synthetic')), 'via': 'auto_weighin',
                        'ai_allowed': ok, **({} if ok else {'ai_note': f"{name_}'s terms forbid using its data in AI: this session is kept out of the AI analysis."})}
        return None

    def _accept_files(shelf, payload, source_id, provenance, replace=False):
        """Store files, then validate the content with the adapter. Invalid content is rolled back, so a
        failed intake never leaves a false Ready status."""
        shelf_id = shelf['id']
        ad = adapters.get(shelf['pipeline_id'], shelf['module_id'])
        folder = shelf_dir(shelf_id)
        with LOCK, database() as db:
            age_stop(db, shelf['athlete_id'])
            before = {f['name']: f for f in shelf_files(db, shelf_id)}
            backup = {n: (folder / n).read_bytes() for n in before if (folder / n).is_file()}
            if replace:
                for n in before:
                    (folder / n).unlink(missing_ok=True)
                db.execute('DELETE FROM atlas_files WHERE shelf_id=?', (shelf_id,))
            stored = _store_files(db, shelf_id, payload)
            names = [f['name'] for f in shelf_files(db, shelf_id)]
            error = None
            if ad and ad.describe_inputs(names)['ready']:
                try:
                    ad.inspect(folder, names)
                except (adapter_base.AdapterInputError, ValueError, UnicodeDecodeError) as exc:
                    error = str(exc)
            elif ad is None and shelf['module_id'] == 'hrv' and hrv.describe_inputs(names)['ready']:
                try:
                    hrv.load_beats(folder, names, hrv.clean_params({}))   # same validation as a run, before Ready
                except (ValueError, UnicodeDecodeError) as exc:
                    error = str(exc)
            if error:
                for f in stored:
                    (folder / f['name']).unlink(missing_ok=True)
                db.execute('DELETE FROM atlas_files WHERE shelf_id=?', (shelf_id,))
                for n, data in backup.items():
                    (folder / n).write_bytes(data)
                    f = before[n]
                    db.execute('INSERT INTO atlas_files VALUES(?,?,?,?,?,?)', (f['id'], shelf_id, n, f['sha256'], f['size_bytes'], base.now()))
                raise HTTPException(422, f'Validation failed, nothing was added: {error}')
            if provenance is not None:
                db.execute('UPDATE atlas_shelves SET source_id=?, provenance=? WHERE id=?', (source_id, json.dumps(provenance), shelf_id))
            else:
                db.execute("UPDATE atlas_shelves SET source_id=? WHERE id=?", (source_id, shelf_id))
            return {'stored': stored, 'shelf': shelf_out(db, must(db, 'atlas_shelves', shelf_id, 'Shelf'))}

    @router.post('/shelves/{shelf_id}/fixture', status_code=201)
    def load_fixture(shelf_id: str, body: FixtureBody):
        """Fill a shelf with a labelled synthetic fixture (spec: VO2 CPET, nutrition, context have no real source)."""
        with database() as db:
            shelf = must(db, 'atlas_shelves', shelf_id, 'Shelf')
        ad = adapters.get(shelf['pipeline_id'], shelf['module_id'])
        if ad is None or not ad.fixtures:
            raise HTTPException(422, 'This sub-pipeline has no synthetic fixtures.')
        try:
            files = adapter_base.fixture_files(ad, body.fixture_id)
        except adapter_base.AdapterInputError as exc:
            raise HTTPException(404, str(exc)) from exc
        fx = next(f for f in ad.fixtures if f['id'] == body.fixture_id)
        prov = {'provider': 'synthetic_fixture', 'provider_name': 'Synthetic fixture (labelled, not real data)',
                'fixture_id': body.fixture_id, 'record': fx['label'], 'synthetic': True,
                'files': [{'name': n, 'sha256': hashlib.sha256(d).hexdigest()} for n, d in files]}
        return _accept_files(shelf, files, 'synthetic_fixture', prov, replace=True)

    # ------------------------------------------------------------------ PhysioNet connector
    def _connector(fn, *args):
        try:
            return fn(*args)
        except physionet.ConnectorError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.get('/providers/physionet/{dataset}/records')
    def physionet_records(dataset: str):
        return _connector(physionet.records, dataset)

    @router.get('/providers/physionet/{dataset}/records/{record}')
    def physionet_record(dataset: str, record: str):
        return _connector(physionet.preview, dataset, record)

    def _run_import(import_id, shelf_id, dataset, record):
        try:
            got = physionet.download_record(dataset, record)
            with LOCK, database() as db:
                for f in shelf_files(db, shelf_id):
                    (shelf_dir(shelf_id) / f['name']).unlink(missing_ok=True)
                db.execute('DELETE FROM atlas_files WHERE shelf_id=?', (shelf_id,))
                _store_files(db, shelf_id, [(f['name'], f['data']) for f in got['files']])
                db.execute('UPDATE atlas_shelves SET source_id=?, provenance=?, measurement_date=COALESCE(measurement_date, ?) WHERE id=?',
                           (got['provenance']['provider'], json.dumps(got['provenance']), got['header'].get('base_date'), shelf_id))
                db.execute("UPDATE atlas_imports SET status='ready', error=NULL, updated_at=? WHERE id=?", (base.now(), import_id))
        except Exception as exc:
            msg = str(exc) if isinstance(exc, (physionet.ConnectorError, ValueError)) else f'{type(exc).__name__}: {exc}'
            with LOCK, database() as db:
                db.execute("UPDATE atlas_imports SET status='failed', error=?, updated_at=? WHERE id=?", (msg[:500], base.now(), import_id))

    # ------------------------------------------------------------------ public-dataset connectors (link + dataset ID)
    def _ds(fn, *args):
        try:
            return fn(*args)
        except (datasets.DatasetError, physionet.ConnectorError) as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.get('/datasets')
    def list_datasets(module_id: str):
        return {'datasets': datasets.for_part(module_id)}

    @router.post('/datasets/resolve')
    def resolve_dataset(body: ResolveBody):
        ds = _ds(datasets.resolve, body.link, body.dataset_id)
        if body.module_id and body.module_id not in ds.parts:
            raise HTTPException(422, f'{ds.title} does not feed this part. It feeds: {", ".join(ds.parts)}.')
        return ds.describe()

    @router.get('/datasets/{dataset_id}/records')
    def dataset_records(dataset_id: str, module_id: str, acknowledge_license: bool = False):
        ds = _ds(datasets.resolve, '', dataset_id)
        if module_id not in ds.parts:
            raise HTTPException(422, 'This dataset does not feed that part.')
        if ds.research_only and not acknowledge_license:
            raise HTTPException(403, f'{ds.license}: acknowledge the licence before the files are fetched. {ds.terms}')
        return {'dataset': ds.describe(), 'records': _ds(ds.records, module_id)}

    def _ds_for(dataset_id, module_id, ack, link=''):
        ds = _ds(datasets.resolve, link or '', dataset_id)
        if module_id not in ds.parts:
            raise HTTPException(422, 'This dataset does not feed that part.')
        if ds.research_only and not ack:
            raise HTTPException(403, f'{ds.license}: acknowledge the licence before the files are fetched. {ds.terms}')
        return ds

    @router.get('/datasets/{dataset_id}/participants')
    def dataset_participants(dataset_id: str, module_id: str, acknowledge_license: bool = False):
        """People with repeated sessions in this dataset (empty when the source has none)."""
        ds = _ds_for(dataset_id, module_id, acknowledge_license)
        return {'dataset': ds.describe(), 'participants': _ds(ds.participants, module_id)}

    @router.post('/datasets/{dataset_id}/series', status_code=202)
    def import_series(dataset_id: str, body: SeriesBody):
        """Import every session of one person into one athlete: earlier sessions on Baseline shelves (oldest first),
        the latest on a Testing shelf. One shelf per session, so each stays one independent observation."""
        ds = _ds_for(dataset_id, body.module_id, body.acknowledge_license, body.link)
        recs = _ds(ds.series, body.module_id, body.participant)
        bases, test = recs[:-1], recs[-1]
        if body.max_baselines:
            bases = bases[-body.max_baselines:]     # keep the most recent ones before the test
        protocol = ds.protocols.get(body.module_id) or test.get('protocol') or 'resting'   # P11: protocol per athlete's event
        pipeline_id = registry.pipeline_of(body.module_id) or 'P01'
        made = []
        with LOCK, database() as db:
            must(db, 'athletes', body.athlete_id, 'Athlete')
            age_stop(db, body.athlete_id)
            for role, r in [('baseline', x) for x in bases] + [('testing', test)]:
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', r['id']):
                    raise HTTPException(422, 'Invalid record ID.')
                sid, iid = str(uuid4()), str(uuid4())
                label = f'{r["id"]} ({"session" if ds.id != "physionet-mimic-iv-demo" else "draw"} {r["order"]})'[:120]
                db.execute('INSERT INTO atlas_shelves(id,athlete_id,pipeline_id,module_id,role,protocol,label,measurement_date,created_at) '
                           'VALUES(?,?,?,?,?,?,?,?,?)', (sid, body.athlete_id, pipeline_id, body.module_id, role,
                                                        r.get('protocol') or protocol, label, None, base.now()))
                shelf_dir(sid).mkdir(parents=True, exist_ok=True)
                db.execute('INSERT INTO atlas_imports VALUES(?,?,?,?,?,?,?,?,?)',
                           (iid, sid, 'dataset', ds.id, r['id'], 'importing', None, base.now(), base.now()))
                made.append({'shelf_id': sid, 'import_id': iid, 'role': role, 'record': r['id']})
        for m in made:
            importers.submit(_run_dataset_import, m['import_id'], m['shelf_id'], ds.id, m['record'])
        ad = adapters.get(pipeline_id, body.module_id)
        need_shelves = ad.min_baseline_shelves if ad else hrv.METRICS[0].min_sessions
        need_stats = ad.min_baseline_sessions if ad else hrv.METRICS[0].min_sessions
        protocol = test.get('protocol') or protocol   # a record can carry its own key (P04 strength: the exercise)
        return {'dataset': ds.id, 'participant': body.participant, 'protocol': protocol, 'shelves': made,
                'baselines': len(bases), 'testing_record': test['id'], 'series_note': ds.series_note,
                'min_baseline_shelves_to_run': need_shelves, 'min_baseline_sessions_for_deviation': need_stats}

    def _run_dataset_import(import_id, shelf_id, ds_id, record):
        try:
            with database() as db:
                shelf = must(db, 'atlas_shelves', shelf_id, 'Shelf')
            got = datasets.DATASETS[ds_id].convert(shelf['module_id'], record)
            _accept_files(shelf, got['files'], got['provenance']['provider'], got['provenance'], replace=True)
            with LOCK, database() as db:
                if got.get('measurement_date'):
                    db.execute('UPDATE atlas_shelves SET measurement_date=COALESCE(measurement_date, ?) WHERE id=?',
                               (got['measurement_date'], shelf_id))
                db.execute("UPDATE atlas_imports SET status='ready', error=NULL, updated_at=? WHERE id=?", (base.now(), import_id))
        except Exception as exc:
            if isinstance(exc, HTTPException):
                msg = str(exc.detail)
            elif isinstance(exc, (datasets.DatasetError, physionet.ConnectorError, ValueError)):
                msg = str(exc)
            else:
                msg = f'{type(exc).__name__}: {exc}'
            with LOCK, database() as db:
                db.execute("UPDATE atlas_imports SET status='failed', error=?, updated_at=? WHERE id=?", (msg[:500], base.now(), import_id))

    @router.post('/imports', status_code=202)
    def start_import(body: ImportBody):
        if body.provider == 'dataset':
            ds = _ds(datasets.resolve, body.link or '', body.dataset)
            if ds.research_only and not body.acknowledge_license:
                raise HTTPException(403, f'{ds.license}: acknowledge the licence before importing. {ds.terms}')
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', body.record):
                raise HTTPException(422, 'Invalid record ID.')
            key = str(uuid4())
            with LOCK, database() as db:
                shelf = must(db, 'atlas_shelves', body.shelf_id, 'Shelf')
                if shelf['module_id'] not in ds.parts or registry.pipeline_of(shelf['module_id']) != shelf['pipeline_id']:
                    raise HTTPException(422, f'{ds.title} does not feed this part.')
                busy = db.execute("SELECT 1 FROM atlas_imports WHERE shelf_id=? AND status='importing'", (body.shelf_id,)).fetchone()
                if busy:
                    raise HTTPException(409, 'An import is already running for this shelf.')
                db.execute('INSERT INTO atlas_imports VALUES(?,?,?,?,?,?,?,?,?)',
                           (key, body.shelf_id, 'dataset', ds.id, body.record, 'importing', None, base.now(), base.now()))
            importers.submit(_run_dataset_import, key, body.shelf_id, ds.id, body.record)
            return {'id': key, 'status': 'importing'}
        if body.provider != 'physionet_nsr2db' or body.dataset not in physionet.DATASETS:
            raise HTTPException(422, 'This provider is not available yet for this pipeline.')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', body.record):
            raise HTTPException(422, 'Invalid record name.')
        key = str(uuid4())
        with LOCK, database() as db:
            shelf = must(db, 'atlas_shelves', body.shelf_id, 'Shelf')
            ds = physionet.DATASETS[body.dataset]
            if (shelf['pipeline_id'], shelf['module_id']) != (ds['pipeline_id'], ds['module_id']):
                raise HTTPException(422, 'This dataset does not belong to the selected sub-pipeline.')
            busy = db.execute("SELECT 1 FROM atlas_imports WHERE shelf_id=? AND status='importing'", (body.shelf_id,)).fetchone()
            if busy:
                raise HTTPException(409, 'An import is already running for this shelf.')
            db.execute('INSERT INTO atlas_imports VALUES(?,?,?,?,?,?,?,?,?)',
                       (key, body.shelf_id, body.provider, body.dataset, body.record, 'importing', None, base.now(), base.now()))
        importers.submit(_run_import, key, body.shelf_id, body.dataset, body.record)
        return {'id': key, 'status': 'importing'}

    @router.get('/imports/{import_id}')
    def get_import(import_id: str):
        with database() as db:
            return must(db, 'atlas_imports', import_id, 'Import')

    # ------------------------------------------------------------------ jobs
    def _plan_athlete(db, athlete, module_id, test_shelf_id, mode):
        """Eligibility for one athlete. Returns (plan, reasons)."""
        reasons = []
        if mode == 'single':
            shelf = must(db, 'atlas_shelves', test_shelf_id, 'Shelf')
            status, missing, _ = shelf_status(db, shelf)
            if status not in ('Ready', 'Report ready'):
                reasons.append(f'Shelf "{shelf["label"]}" is {status.lower()}' + (f': {"; ".join(missing)}' if missing else '.'))
            return {'athlete_id': athlete['id'], 'athlete_name': athlete['name'], 'test_shelf_id': shelf['id'],
                    'test_label': shelf['label'], 'baseline_shelf_ids': [], 'protocol': shelf['protocol']}, reasons
        tests = ready_shelves(db, athlete['id'], module_id, role='testing')
        test = next((s for s in tests if s['id'] == test_shelf_id), None) if test_shelf_id else (tests[-1] if tests else None)
        if test is None:
            reasons.append('No ready testing shelf.')
            return {'athlete_id': athlete['id'], 'athlete_name': athlete['name'], 'test_shelf_id': None,
                    'baseline_shelf_ids': []}, reasons
        bases = ready_shelves(db, athlete['id'], module_id, role='baseline', protocol=test['protocol'])
        other = [s for s in ready_shelves(db, athlete['id'], module_id, role='baseline') if s['protocol'] != test['protocol']]
        # the same file on two shelves is one observation, not two (spec section 12: no false independence)
        fingerprint = lambda s: tuple(sorted(f['sha256'] for f in shelf_files(db, s['id'])))
        seen, unique, duplicates = {fingerprint(test): test['label']}, [], []
        for s in bases:
            fp = fingerprint(s)
            if fp in seen:
                duplicates.append({'shelf_id': s['id'], 'label': s['label'],
                                   'reason': f'same input files as "{seen[fp]}"; not an independent observation'})
            else:
                seen[fp] = s['label']
                unique.append(s)
        bases = unique
        ad = adapters.get(test['pipeline_id'], module_id)
        need = ad.min_baseline_shelves if ad else hrv.METRICS[0].min_sessions
        if len(bases) < need:
            reasons.append(f'Needs at least {need} ready baseline shel{"f" if need == 1 else "ves"} with protocol "{test["protocol"]}"; has {len(bases)}.')
        return {'athlete_id': athlete['id'], 'athlete_name': athlete['name'], 'test_shelf_id': test['id'],
                'test_label': test['label'], 'protocol': test['protocol'], 'baseline_shelf_ids': [s['id'] for s in bases],
                'excluded': [{'shelf_id': s['id'], 'label': s['label'], 'reason': f'protocol {s["protocol"]} differs'} for s in other]
                            + duplicates}, reasons

    def _plans_for(db, athlete, module_id, test_shelf_id):
        """Athlete-level plans. Most parts compare the latest testing shelf. Parts whose compatibility key is a
        different exercise or event (P04: back squat vs bench press, 30 m vs 60 m) get one comparison per key:
        the latest testing shelf of each protocol, each against its own baselines."""
        ad = adapters.get(registry.pipeline_of(module_id) or '', module_id)
        if test_shelf_id or not getattr(ad, 'one_test_per_protocol', False):
            plan, reasons = _plan_athlete(db, athlete, module_id, test_shelf_id, 'athlete')
            return [plan] if not reasons else [], reasons, [plan]
        latest = {}
        for t in ready_shelves(db, athlete['id'], module_id, role='testing'):
            latest[t['protocol']] = t                       # ordered by creation: the last one wins
        if not latest:
            plan, reasons = _plan_athlete(db, athlete, module_id, None, 'athlete')
            return [], reasons, [plan]
        ok, reasons, every = [], [], []
        for proto, t in latest.items():
            plan, why = _plan_athlete(db, athlete, module_id, t['id'], 'athlete')
            plan['excluded'] = [x for x in plan.get('excluded', []) if 'protocol' not in x['reason']]
            every.append(plan)
            (ok.append(plan) if not why else reasons.extend(f'{proto}: {w}' for w in why))
        return ok, ([] if ok else reasons), every

    def _validate(db, body: JobBody):
        mod = check_module(body.pipeline_id, body.module_id)
        if mod['id'] == 'eeg':
            return {'eligible': False, 'reasons': ['EEG runs in the Neuro-Buddy EEG workspace of P02.'], 'plans': []}
        if not runnable(body.pipeline_id, body.module_id):
            return {'eligible': False, 'reasons': [f'{mod["name"]} is {mod["status"]}; it has no processing of its own.'], 'plans': []}
        ad = adapters.get(body.pipeline_id, body.module_id)
        try:
            params = ad.clean_params(body.params) if ad else hrv.clean_params(body.params)
        except (hrv.HRVInputError, adapter_base.AdapterInputError) as exc:
            return {'eligible': False, 'reasons': [str(exc)], 'plans': []}
        if body.mode == 'single':
            shelf = must(db, 'atlas_shelves', body.target_id, 'Shelf')
            if shelf['module_id'] != body.module_id:
                return {'eligible': False, 'reasons': ['Wrong sub-pipeline: this shelf belongs to ' + shelf['module_id'] + '.'], 'plans': []}
            athlete = must(db, 'athletes', shelf['athlete_id'], 'Athlete')
            plan, reasons = _plan_athlete(db, athlete, body.module_id, shelf['id'], 'single')
            return {'eligible': not reasons, 'reasons': reasons, 'plans': [plan], 'params': params,
                    'team_id': athlete['team_id'], 'athlete_id': athlete['id']}
        if body.mode == 'athlete':
            athlete = must(db, 'athletes', body.target_id, 'Athlete')
            plans, reasons, every = _plans_for(db, athlete, body.module_id, body.test_shelf_id)
            return {'eligible': bool(plans) and not reasons, 'reasons': reasons, 'plans': plans or every, 'params': params,
                    'team_id': athlete['team_id'], 'athlete_id': athlete['id']}
        team = must(db, 'teams', body.target_id, 'Team')
        members = [dict(r) for r in db.execute('SELECT * FROM athletes WHERE team_id=? ORDER BY name', (team['id'],))]
        plans, blocked = [], []
        for a in members:
            ok, reasons, _ = _plans_for(db, a, body.module_id, None)
            (blocked.append({'athlete_id': a['id'], 'athlete_name': a['name'], 'reasons': reasons}) if not ok else plans.extend(ok))
        reasons = [] if plans else ['No athlete in this team is eligible.']
        return {'eligible': bool(plans), 'reasons': reasons, 'plans': plans, 'blocked': blocked, 'params': params,
                'team_id': team['id'], 'athlete_id': None}

    @router.post('/jobs/validate')
    def validate(body: JobBody):
        with database() as db:
            return _validate(db, body)

    def _idempotency(db, body, check):
        ids = []
        for plan in check['plans']:
            for sid in [plan['test_shelf_id']] + plan['baseline_shelf_ids']:
                ids.append([sid, sorted(f['sha256'] for f in shelf_files(db, sid))])
        ad = adapters.get(body.pipeline_id, body.module_id)
        cross = []
        if getattr(ad, 'cross_reference', False):
            # The report also shows P01 HRV/RHR: a new or deleted P01 report must give a new job, not reuse the old one.
            for aid in sorted({plan.get('athlete_id') for plan in check['plans'] if plan.get('athlete_id')}):
                cross.append([aid, sorted(f"{r['report_id']}:{r.get('revision')}" for r in all_reports(
                    db, athlete_id=aid, pipeline_id='P01', include_references=False, include_children=True)
                    if r['module_id'] == 'hrv')])
        raw = json.dumps([body.mode, body.target_id, body.module_id, ids, check['params'], check.get('version'),
                          ad.engine_version if ad else hrv.ENGINE_VERSION] + ([cross] if cross else [])
                         + ([gait.main_tracker()] if check['params'].get('pose_model') == gait.BEST and gait.main_tracker() else []), sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()

    @router.post('/jobs', status_code=202)
    def create_job(body: JobBody, response: Response):
        with LOCK, database() as db:
            check = _validate(db, body)
            if not check['eligible']:
                raise HTTPException(422, {'message': 'Not eligible for processing.', **check})
            if body.version_id:
                check['version'] = _version(db, body.version_id)
            key = _idempotency(db, body, check)
            existing = db.execute("SELECT * FROM atlas_jobs WHERE idempotency_key=? AND status IN ('queued','running','generating_report','completed') "
                                  'ORDER BY created_at DESC LIMIT 1', (key,)).fetchone()
            if existing:
                result = json.loads(existing['result']) if existing['result'] else {}
                ids = [c.get('report_id') for c in result.get('children', []) if c.get('report_id')]
                alive = all(db.execute('SELECT 1 FROM atlas_reports WHERE id=? AND active=1', (i,)).fetchone() for i in ids)
                if existing['status'] != 'completed' or alive:
                    response.status_code = 200
                    return {'id': existing['id'], 'status': existing['status'], 'reused': True}
            job_id = str(uuid4())
            db.execute('INSERT INTO atlas_jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (job_id, body.mode, body.target_id, body.pipeline_id, body.module_id, body.test_shelf_id,
                        json.dumps({'params': check['params'], 'plans': check['plans'], 'blocked': check.get('blocked', []),
                                    'version': check.get('version')}),
                        'queued', 'queued', None, key, None, check['team_id'], check['athlete_id'], base.now(), base.now()))
        workers.submit(_run_job, job_id)
        return {'id': job_id, 'status': 'queued', 'reused': False}

    def _set_job(job_id, **cols):
        cols['updated_at'] = base.now()
        with LOCK, database() as db:
            db.execute(f'UPDATE atlas_jobs SET {", ".join(k + "=?" for k in cols)} WHERE id=?', (*cols.values(), job_id))

    def _analyze_shelf(db, shelf_id, params):
        shelf = must(db, 'atlas_shelves', shelf_id, 'Shelf')
        files = shelf_files(db, shelf_id)
        res = hrv.analyze(shelf_dir(shelf_id), [f['name'] for f in files], params)
        return shelf, files, res

    def _run_hrv(job, plan, params, link=None, version=None):
        mode = 'single' if job['mode'] == 'single' else 'comparison'
        with database() as db:
            athlete = must(db, 'athletes', plan['athlete_id'], 'Athlete')
            team = must(db, 'teams', athlete['team_id'], 'Team')
            test_shelf, test_files, test = _analyze_shelf(db, plan['test_shelf_id'], params)
            history = []
            for sid in plan['baseline_shelf_ids']:
                if sid == test_shelf['id']:
                    continue
                s, _, r = _analyze_shelf(db, sid, params)
                history.append((s, r))
        # A baseline is an EARLIER recording: one dated after the test is left out, as in every other pipeline
        # (statistics review 2026-12-13; the generic runner has done this since 2026-12-11).
        if mode == 'comparison' and test_shelf.get('measurement_date'):
            kept, later, first_test = baseline.split_after_test(
                [(s, {'date': s.get('measurement_date')}) for s, _ in history], [{'date': test_shelf['measurement_date']}])
            if later:
                later_ids = {s['id'] for s, _ in later}
                history = [(s, r) for s, r in history if s['id'] not in later_ids]
                plan = {**plan, 'excluded': (plan.get('excluded') or []) + [
                    {'shelf_id': s['id'], 'label': f'{s["label"]} ({str(s["measurement_date"])[:10]})',
                     'reason': f'dated after the test ({first_test}); a baseline must come before the test'} for s, _ in later]}
        _set_job(job['id'], stage='generating_report', status='generating_report')
        q = test['features']['quality']
        comparisons, snapshots = [], []
        hrv_metrics = [dataclasses.replace(m, threshold_sd=params['threshold_sd']) for m in hrv.METRICS]
        if version:
            hrv_metrics = versions.apply_all(hrv_metrics, version['settings'], 'P01', 'hrv')
        for cfg in hrv_metrics:
            value = test['features']['values'].get(cfg.metric_id)
            if mode == 'single':
                snap = baseline.fit(cfg, [])
                row = baseline.compare(cfg, value, q, snap)
                row['flag'] = 'descriptive'
            else:
                snap = baseline.fit(cfg, [(s['id'], r['features']['values'].get(cfg.metric_id), r['features']['quality'])
                                          for s, r in history], exclude_ids={test_shelf['id']})
                row = baseline.compare(cfg, value, q, snap)
                snapshots.append(snap)
            comparisons.append(row)
        report_id = str(uuid4())
        meta = {'protocol': params['protocol'], 'measurement_date': test_shelf.get('measurement_date'),
                'source_label': test_shelf.get('source_id')}
        ev = hrv_report.evidence_rows(report_id, comparisons, meta)
        subject_key = link['subject_key'] if link else f'{athlete["id"]}|hrv|{mode}|{test_shelf["id"]}'
        if version:
            subject_key += f'|v={version["id"]}'
        with database() as db:
            prev = db.execute('SELECT MAX(revision) FROM atlas_reports WHERE subject_key=?', (subject_key,)).fetchone()[0] or 0
        title = f'HRV {"comparison" if mode == "comparison" else "single"}: {test_shelf["label"]}'
        if link:
            title = f'{link["title_prefix"]}: {test_shelf["label"]}'
        prov = json.loads(test_shelf['provenance']) if test_shelf.get('provenance') else {}
        ctx = {'report_id': report_id, 'title': title, 'team': team['name'], 'athlete': athlete['name'],
               'athlete_id': athlete['id'], 'role': mode, 'revision': prev + 1, 'generated_at': base.now(),
               'measurement_date': test_shelf.get('measurement_date'),
               'shelf': {'label': test_shelf['label'], 'role': test_shelf['role'], 'files': test_files,
                         'protocol': test_shelf['protocol']},
               'provenance': prov, 'analysis': test, 'comparisons': comparisons, 'evidence': ev, 'mode': mode,
               'excluded': plan.get('excluded') or [],
               'baseline_histories': {m.metric_id: [(s.get('measurement_date') or s['label'], r['features']['values'].get(m.metric_id))
                                                    for s, r in history] for m in hrv_metrics}}
        html = _version_banner(hrv_report.render_report(ctx), version, 'P01', 'hrv', comparisons, ctx['baseline_histories'],
                               {m.metric_id: m.higher_is for m in hrv_metrics})
        evidence_doc = {'schema_version': 'atlas.report-evidence/1', 'report_id': report_id, 'pipeline_id': 'P01',
                        'module_id': 'hrv', 'role': 'descriptive' if mode == 'single' else 'comparison',
                        'athlete_id': athlete['id'], 'team_id': team['id'], 'engine_version': hrv.ENGINE_VERSION,
                        'params': params, 'quality': q, 'features': test['features'], 'source': test['source'],
                        'version': version,
                        'provenance': prov, 'baselines': [s.as_dict() for s in snapshots], 'evidence': ev}
        folder = report_dir(report_id)
        tmp = REPORTS / f'.{report_id}.part'
        tmp.mkdir()
        (tmp / 'report.html').write_text(html, encoding='utf-8')
        (tmp / 'evidence.json').write_text(json.dumps(evidence_doc, indent=1, default=str), encoding='utf-8')
        tmp.replace(folder)
        inputs = {'test_shelf_id': test_shelf['id'], 'baseline_shelf_ids': [s['id'] for s, _ in history],
                  'file_sha256': [f['sha256'] for f in test_files]}
        with LOCK, database() as db:
            for snap in snapshots:
                db.execute('INSERT OR IGNORE INTO atlas_baselines VALUES(?,?,?,?,?,?,?,?)',
                           (str(uuid4()), athlete['id'], 'P01', 'hrv', snap.metric_id, snap.version, json.dumps(snap.as_dict()), base.now()))
            db.execute('UPDATE atlas_reports SET active=0 WHERE subject_key=?', (subject_key,))
            db.execute(f'INSERT INTO atlas_reports({REPORT_COLS}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (report_id, job['id'], team['id'], athlete['id'], 'P01', 'hrv', title,
                        'descriptive' if mode == 'single' else 'comparison', subject_key, prev + 1, 1,
                        test_shelf.get('measurement_date'), base.now(), hrv.ENGINE_VERSION, q,
                        test_shelf.get('source_id'), json.dumps(inputs), 'pipeline'))
            _link_report(db, report_id, subject_key, mode, link)
            if version:
                db.execute('UPDATE atlas_reports SET version_id=? WHERE id=?', (version['id'], report_id))
        return report_id

    def _analyze_generic(db, ad, shelf_id, params):
        shelf = must(db, 'atlas_shelves', shelf_id, 'Shelf')
        files = shelf_files(db, shelf_id)
        prov = json.loads(shelf['provenance']) if shelf.get('provenance') else {}
        start = prov.get('exercise_start_s')
        if start is not None and params.get('start_s') == 0:                    # where the exercise is in this clip (start_align.py), and nobody chose a start
            params = {**params, 'start_s': start}
            if prov.get('exercise_read_s') and params.get('max_seconds'):       # and stops with it: what comes after is not measured
                usual = params['max_seconds'] == (getattr(ad, 'default_params', None) or {}).get('max_seconds')      # nobody chose a length: the whole set
                params['max_seconds'] = prov['exercise_read_s'] if usual else min(params['max_seconds'], prov['exercise_read_s'])
        if ad.module_id == 'gait':                                              # sprint or endurance: the condition of the clip, not of the panel (exercise_form.py)
            params = {**params, 'exercise': shelf['protocol']}
        res = ad.analyze(shelf_dir(shelf_id), [f['name'] for f in files], params)
        for sess in res['sessions']:
            sess['date'] = sess.get('date') or shelf.get('measurement_date')
        return shelf, files, res

    def _reference_sessions(db, ad, params, exclude=None):
        """Every ready reference shelf of this part (any team): footage the coach marked as reference form."""
        rows = [dict(r) for r in db.execute(
            'SELECT s.*, a.name AS athlete_name FROM atlas_shelves s JOIN athletes a ON a.id=s.athlete_id '
            "WHERE s.pipeline_id=? AND s.module_id=? AND s.role='reference' ORDER BY s.created_at", (ad.pipeline_id, ad.module_id))]
        out = []
        for r in rows:
            if r['id'] == exclude or shelf_status(db, r)[0] not in ('Ready', 'Report ready'):
                continue
            prov = json.loads(r['provenance']) if r.get('provenance') else {}
            item = {'shelf_id': r['id'], 'label': f'{r["athlete_name"]}: {r["label"]}', 'protocol': r['protocol'],
                    'synthetic': bool(prov.get('synthetic')), 'values': {}, 'detail': {}, 'method': None, 'error': None}
            try:
                # the reference clip's own defaults (not the test's start/length), same pose model as the test
                rp = ad.clean_params({'protocol': r['protocol'], 'pose_model': params.get('pose_model', gait.BEST)})
                _, _, res = _analyze_generic(db, ad, r['id'], rp)
                sess = res['sessions'][0]
                item.update(values=sess['values'], detail=sess.get('detail') or {}, method=res['source'].get('method'),
                            synthetic=item['synthetic'] or bool(res['source'].get('synthetic')), quality=sess['quality'])
            except (adapter_base.AdapterInputError, ValueError, OSError) as e:
                item['error'] = str(e)[:300]
            out.append(item)
        return out

    P01_CROSS = ('hrv.rmssd_ms', 'hr.resting_bpm', 'hrv.sdnn_ms')

    def _p01_cross(db, athlete_id):
        """Resting HRV and RHR of this athlete as P01 Physiological / HRV already reported them (owner 2026-12-05:
        take them from P01, do not enter them twice). Read from the P01 reports' evidence, never recalculated."""
        rows = {}
        for r in all_reports(db, athlete_id=athlete_id, pipeline_id='P01', include_references=False, include_children=True):
            if r['module_id'] != 'hrv':
                continue
            for e in report_evidence_rows(db, r):
                if e.get('metric_id') not in P01_CROSS or e.get('value') is None:
                    continue
                key = (e.get('session_id') or e.get('date') or r['report_id'], e['metric_id'])
                old = rows.get(key)
                if old is None or (old.get('z') is None and e.get('z') is not None):
                    rows[key] = {**e, 'report_title': r['title'], 'report_url': r['html_url'], 'synthetic': e.get('synthetic')}
        return sorted(rows.values(), key=lambda e: (e.get('date') or '', e['metric_id']))

    def publish_report(report_id, html, evidence_doc, extra_files=None):
        folder = report_dir(report_id)
        tmp = REPORTS / f'.{report_id}.part'
        tmp.mkdir()
        (tmp / 'report.html').write_text(html, encoding='utf-8')
        (tmp / 'evidence.json').write_text(json.dumps(evidence_doc, indent=1, default=str), encoding='utf-8')
        for name, text in (extra_files or {}).items():
            (tmp / name).write_text(text, encoding='utf-8')
        tmp.replace(folder)

    def _run_generic(ad, job, plan, params, link=None, version=None):
        """Shared runner for every adapter: sessions -> per-metric baseline -> comparison -> HTML + evidence."""
        mode = 'single' if job['mode'] == 'single' else 'comparison'
        if getattr(ad, 'one_test_per_protocol', False) and plan.get('protocol'):
            params = {**params, 'protocol': plan['protocol']}   # the key that was compared, not the panel default
        with database() as db:
            athlete = must(db, 'athletes', plan['athlete_id'], 'Athlete')
            team = must(db, 'teams', athlete['team_id'], 'Team')
            test_shelf, test_files, test = _analyze_generic(db, ad, plan['test_shelf_id'], params)
            history = []
            for sid in plan['baseline_shelf_ids']:
                if sid == test_shelf['id']:
                    continue
                s, _, r = _analyze_generic(db, ad, sid, params)
                history.append((s, r))
            references = _reference_sessions(db, ad, params, exclude=test_shelf['id']) if getattr(ad, 'reference_footage', False) else []
        _set_job(job['id'], stage='generating_report', status='generating_report')
        test_ids = {sess['session_id'] for sess in test['sessions']}
        hist_sessions = sorted(((s, sess) for s, r in history for sess in r['sessions']),
                               key=lambda x: (x[1].get('date') or '', x[0]['created_at']))
        # A baseline is an EARLIER session: one dated after the test is left out (research review 2026-12-11).
        kept, later, first_test = baseline.split_after_test(hist_sessions, test['sessions'])
        if later and mode == 'comparison':
            hist_sessions = kept
            plan = {**plan, 'excluded': (plan.get('excluded') or []) + [
                {'shelf_id': s['id'], 'label': f'{s["label"]} ({str(sess["date"])[:10]})',
                 'reason': f'dated after the test ({first_test}); a baseline must come before the test'} for s, sess in later]}
        mq = lambda sess, mid: (sess.get('metric_quality') or {}).get(mid, sess['quality'])
        comparisons, snapshots = [], []
        metrics = [dataclasses.replace(m, threshold_sd=params['threshold_sd']) for m in ad.metrics_for([test] + [r for _, r in history])]
        if version:
            metrics = versions.apply_all(metrics, version['settings'], ad.pipeline_id, ad.module_id)
        for cfg in metrics:
            snap = None
            if mode == 'comparison':
                snap = baseline.fit(cfg, [(f'{s["id"]}:{sess["session_id"]}', sess['values'].get(cfg.metric_id), mq(sess, cfg.metric_id))
                                          for s, sess in hist_sessions if sess['session_id'] not in test_ids])
            for sess in test['sessions']:
                value = sess['values'].get(cfg.metric_id)
                if value is None and (snap is None or snap.n == 0):
                    continue   # metric not part of this input form (for example device estimate vs CPET)
                if mode == 'single':
                    row = baseline.compare(cfg, value, mq(sess, cfg.metric_id), baseline.fit(cfg, []))
                    row['flag'] = 'descriptive' if value is not None else 'not_available'
                else:
                    row = baseline.compare(cfg, value, mq(sess, cfg.metric_id), snap)
                row.update(date=sess.get('date'), session_id=sess['session_id'], extra=ad.row_extra(sess, cfg))
                comparisons.append(row)
            if snap is not None and snap.n:
                snapshots.append(snap)
        quality = adapter_base.worst_quality([sess['quality'] for sess in test['sessions']])
        prov = json.loads(test_shelf['provenance']) if test_shelf.get('provenance') else {}
        synthetic = bool(prov.get('synthetic') or test['source'].get('synthetic'))
        report_id = str(uuid4())
        dates = sorted(d for d in (sess.get('date') for sess in test['sessions']) if d)
        mdate = dates[-1] if dates else test_shelf.get('measurement_date')
        meta = {'protocol': test_shelf['protocol'], 'measurement_date': mdate,
                'source_label': test_shelf.get('source_id'), 'synthetic': synthetic}
        ev = adapter_base.evidence_rows(ad, report_id, comparisons, meta)
        subject_key = link['subject_key'] if link else f'{athlete["id"]}|{ad.pipeline_id}/{ad.module_id}|{mode}|{test_shelf["id"]}'
        if version:
            subject_key += f'|v={version["id"]}'
        with database() as db:
            prev = db.execute('SELECT MAX(revision) FROM atlas_reports WHERE subject_key=?', (subject_key,)).fetchone()[0] or 0
        tag = f' · {ad.title_tag(params)}' if hasattr(ad, 'title_tag') else ''
        title = f'{ad.name}{tag} {"comparison" if mode == "comparison" else "single"}: {test_shelf["label"]}' + (' (synthetic)' if synthetic else '')
        if link:
            title = f'{link["title_prefix"]}: {test_shelf["label"]}' + (' (synthetic)' if synthetic else '')
        with_data = [m for m in metrics if any(sess['values'].get(m.metric_id) is not None for _, sess in hist_sessions)]
        hm = with_data[0].metric_id if with_data else None
        trends = []
        if mode == 'comparison':
            wanted = set(ad.trend_metrics(with_data))
            for cfg in with_data:
                if cfg.metric_id not in wanted:
                    continue
                rows = [c for c in comparisons if c['metric_id'] == cfg.metric_id]
                band = (rows[0]['baseline_low'], rows[0]['baseline_high']) if rows and rows[0].get('baseline_low') is not None else None
                trends.append({'metric_id': cfg.metric_id, 'label': cfg.label, 'unit': cfg.unit, 'band': band,
                               'history': [(sess.get('date') or s['label'], sess['values'].get(cfg.metric_id)) for s, sess in hist_sessions],
                               'tests': [(c.get('date'), c['value']) for c in rows],
                               'z': [c.get('z') for c in rows], 'flags': [c.get('flag') for c in rows],
                               'caption': ad.trend_caption(cfg, test) if hasattr(ad, 'trend_caption') else ''})
        ctx = {'report_id': report_id, 'title': title, 'team': team['name'], 'athlete': athlete['name'],
               'athlete_id': athlete['id'], 'revision': prev + 1, 'generated_at': base.now(), 'measurement_date': mdate,
               'shelf': {'label': test_shelf['label'], 'role': test_shelf['role'], 'files': test_files,
                         'protocol': test_shelf['protocol']},
               'provenance': prov, 'analysis': test, 'comparisons': comparisons, 'evidence': ev, 'mode': mode,
               'quality': quality, 'synthetic': synthetic, 'history_metric': hm, 'metrics': metrics, 'trends': trends,
               'excluded': plan.get('excluded') or [], 'history_sessions': [sess for _, sess in hist_sessions],
               'baseline_history': [(sess.get('date') or s['label'], sess['values'].get(hm)) for s, sess in hist_sessions] if hm else [],
               'reference_sessions': references}
        if getattr(ad, 'cross_reference', False):
            with database() as db:
                ctx['cross_refs'] = _p01_cross(db, athlete['id'])
        html = _version_banner(ad.render(ctx) if hasattr(ad, 'render') else adapter_base.render_generic(ad, ctx), version,
                               ad.pipeline_id, ad.module_id, comparisons,
                               {m.metric_id: [(sess.get('date') or s['label'], sess['values'].get(m.metric_id)) for s, sess in hist_sessions]
                                for m in metrics} if mode == 'comparison' else {},
                               {m.metric_id: m.higher_is for m in metrics})
        evidence_doc = {'schema_version': 'atlas.report-evidence/1', 'report_id': report_id, 'pipeline_id': ad.pipeline_id,
                        'module_id': ad.module_id, 'role': 'descriptive' if mode == 'single' else 'comparison',
                        'athlete_id': athlete['id'], 'team_id': team['id'], 'engine_version': ad.engine_version,
                        'params': params, 'quality': quality, 'synthetic': synthetic, 'source': test['source'],
                        'version': version,
                        'sessions': [{k: v for k, v in sess.items()} for sess in test['sessions']],
                        'provenance': prov, 'baselines': [x.as_dict() for x in snapshots], 'evidence': ev,
                        'reference_footage': [{k: r[k] for k in ('shelf_id', 'label', 'protocol', 'synthetic', 'values', 'error')}
                                              for r in references]}
        publish_report(report_id, html, evidence_doc)
        inputs = {'test_shelf_id': test_shelf['id'], 'baseline_shelf_ids': [s['id'] for s, _ in history],
                  'file_sha256': [f['sha256'] for f in test_files], 'synthetic': synthetic,
                  'reference_shelf_ids': [r['shelf_id'] for r in references if not r['error']]}
        with LOCK, database() as db:
            for snap in snapshots:
                db.execute('INSERT OR IGNORE INTO atlas_baselines VALUES(?,?,?,?,?,?,?,?)',
                           (str(uuid4()), athlete['id'], ad.pipeline_id, ad.module_id, snap.metric_id, snap.version,
                            json.dumps(snap.as_dict()), base.now()))
            db.execute('UPDATE atlas_reports SET active=0 WHERE subject_key=?', (subject_key,))
            db.execute(f'INSERT INTO atlas_reports({REPORT_COLS}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (report_id, job['id'], team['id'], athlete['id'], ad.pipeline_id, ad.module_id, title,
                        'descriptive' if mode == 'single' else 'comparison', subject_key, prev + 1, 1,
                        mdate, base.now(), ad.engine_version, quality,
                        'synthetic_fixture' if synthetic else test_shelf.get('source_id'), json.dumps(inputs), 'pipeline'))
            _link_report(db, report_id, subject_key, mode, link)
            if version:
                db.execute('UPDATE atlas_reports SET version_id=? WHERE id=?', (version['id'], report_id))
        return report_id

    def _link_report(db, report_id, subject_key, mode, link):
        """Folder structure: a comparison is the longitudinal report; every baseline file and the testing file
        get their own single report filed under it. A new longitudinal revision retires the old one's files."""
        if link:
            db.execute('UPDATE atlas_reports SET parent_id=?, group_role=? WHERE id=?',
                       (link['parent_id'], link['group_role'], report_id))
        elif mode == 'comparison':
            db.execute('UPDATE atlas_reports SET active=0 WHERE parent_id IN '
                       '(SELECT id FROM atlas_reports WHERE subject_key=? AND id<>?)', (subject_key, report_id))
            db.execute("UPDATE atlas_reports SET group_role='longitudinal' WHERE id=?", (report_id,))

    def _run_children(ad, job, plan, params, parent_id):
        """One single (descriptive) report per baseline file, oldest first, then one for the testing file."""
        with database() as db:
            shelves = [must(db, 'atlas_shelves', sid, 'Shelf') for sid in plan['baseline_shelf_ids'] if sid != plan['test_shelf_id']]
        shelves.sort(key=lambda s: (s.get('measurement_date') or '', s['created_at']))
        todo = [(s['id'], 'baseline', f'Baseline {i} of {len(shelves)}') for i, s in enumerate(shelves, 1)]
        todo.append((plan['test_shelf_id'], 'testing', 'Testing file'))
        single_job = {**dict(job), 'mode': 'single'}
        made, failed = [], []
        for sid, role, prefix in todo:
            sub = {'athlete_id': plan['athlete_id'], 'athlete_name': plan.get('athlete_name'),
                   'test_shelf_id': sid, 'baseline_shelf_ids': [], 'excluded': []}
            link = {'parent_id': parent_id, 'group_role': role, 'title_prefix': prefix,
                    'subject_key': f'{parent_id}|{role}|{sid}'}
            try:
                made.append(_run_generic(ad, single_job, sub, params, link) if ad else _run_hrv(single_job, sub, params, link))
            except Exception as exc:
                failed.append({'shelf_id': sid, 'error': f'{type(exc).__name__}: {str(exc)[:300]}'})
        return made, failed

    def _run_job(job_id):
        with database() as db:
            job = must(db, 'atlas_jobs', job_id, 'Job')
        spec = json.loads(job['params'])
        _set_job(job_id, status='running', stage='running', error=None)
        children = []
        for plan in spec['plans']:
            try:
                ad = adapters.get(job['pipeline_id'], job['module_id'])
                ver = spec.get('version')
                rid = _run_generic(ad, job, plan, spec['params'], version=ver) if ad else _run_hrv(job, plan, spec['params'], version=ver)
                child = {'athlete_id': plan['athlete_id'], 'athlete_name': plan.get('athlete_name'),
                         'status': 'completed', 'report_id': rid}
                if job['mode'] != 'single' and not ver:   # per-file reports have no comparison, so versions reuse Standard's
                    child['file_report_ids'], child['file_report_errors'] = _run_children(ad, job, plan, spec['params'], rid)
                children.append(child)
            except Exception as exc:
                children.append({'athlete_id': plan['athlete_id'], 'athlete_name': plan.get('athlete_name'),
                                 'status': 'failed', 'error': f'{type(exc).__name__}: {str(exc)[:500]}'})
        ok = [c for c in children if c['status'] == 'completed']
        result = {'children': children, 'blocked': spec.get('blocked', []), 'report_ids': [c['report_id'] for c in ok]}
        if ok:
            _set_job(job_id, status='completed', stage='completed', result=json.dumps(result),
                     error=None if len(ok) == len(children) else f'{len(children) - len(ok)} athlete(s) failed.')
            if not spec.get('version') and job['mode'] != 'single':   # after 'completed': a running job holds its shelves
                _sync_versions(job, spec, ok)
        else:
            _set_job(job_id, status='failed', stage='failed', result=json.dumps(result),
                     error='; '.join(c.get('error', '') for c in children)[:2000] or 'No input processed.')

    def _sync_versions(job, spec, ok):
        """A new Standard comparison is rebuilt in every saved version, so each conversation's Atlas keeps every team
        and athlete up to date without the coach pressing Apply again (owner 2026-12-12 23:20Z)."""
        with database() as db:
            vids = [r['id'] for r in db.execute("SELECT id FROM atlas_versions WHERE settings NOT IN ('{}', '')")]
        for vid in vids:
            for plan in spec['plans']:
                if not any(c['athlete_id'] == plan['athlete_id'] for c in ok) or not plan.get('test_shelf_id'):
                    continue
                try:
                    create_job(JobBody(mode='athlete', target_id=plan['athlete_id'], pipeline_id=job['pipeline_id'],
                                       module_id=job['module_id'], test_shelf_id=plan['test_shelf_id'],
                                       params=spec['params'], version_id=vid), Response())
                except Exception:   # never let a version break the Standard job; the coach can press Apply again
                    pass

    def job_out(row, full=False):
        out = {k: row[k] for k in ('id', 'mode', 'target_id', 'pipeline_id', 'module_id', 'test_shelf_id', 'status',
                                   'stage', 'error', 'team_id', 'athlete_id', 'created_at', 'updated_at')}
        result = json.loads(row['result']) if row['result'] else {}
        out['report_ids'] = result.get('report_ids', [])
        if full:
            out['result'] = result
            out['plan'] = json.loads(row['params'])
        return out

    @router.get('/jobs')
    def list_jobs(limit: int = Query(30, ge=1, le=200)):
        with database() as db:
            return {'jobs': [job_out(r) for r in db.execute('SELECT * FROM atlas_jobs ORDER BY created_at DESC LIMIT ?', (limit,))]}

    @router.get('/jobs/{job_id}')
    def get_job(job_id: str):
        with database() as db:
            return job_out(must(db, 'atlas_jobs', job_id, 'Job'), full=True)

    @router.post('/jobs/{job_id}/retry', status_code=202)
    def retry_job(job_id: str, response: Response):
        with database() as db:
            job = must(db, 'atlas_jobs', job_id, 'Job')
        if job['status'] not in ('failed', 'interrupted'):
            raise HTTPException(409, 'Only failed or interrupted jobs can be retried.')
        params = json.loads(job['params'])['params']
        return create_job(JobBody(mode=job['mode'], target_id=job['target_id'], pipeline_id=job['pipeline_id'],
                                  module_id=job['module_id'], test_shelf_id=job['test_shelf_id'], params=params), response)

    @router.get('/references')
    def references(pipeline_id: str, module_id: str):
        """Observations a reference module shows from its source pipeline, read from the source reports'
        evidence. Nothing is recalculated and nothing is stored twice."""
        mod = check_module(pipeline_id, module_id)
        if not mod.get('references'):
            raise HTTPException(422, 'This sub-pipeline is not a reference view.')
        sp, sm = mod['references'].split('/')
        with database() as db:
            reps = all_reports(db, pipeline_id=sp, include_references=False)
            reps = [r for r in reps if r['module_id'] == sm]
            names = {r['id']: dict(r) for r in db.execute('SELECT id,name,team_id FROM athletes')}
            out = []
            for r in reps:
                rows = report_evidence_rows(db, r)
                out.append({'report_id': r['report_id'], 'title': r['title'], 'athlete_id': r['athlete_id'],
                            'athlete_name': names.get(r['athlete_id'], {}).get('name'), 'role': r['role'],
                            'created_at': r['created_at'], 'measurement_date': r['measurement_date'],
                            'quality': r['quality'], 'source': r['source'], 'html_url': r['html_url'],
                            'observations': [{k: x.get(k) for k in ('evidence_id', 'metric_id', 'label', 'value', 'unit', 'flag', 'date', 'kind')}
                                             for x in rows if x.get('value') is not None]})
        return {'pipeline_id': pipeline_id, 'module_id': module_id, 'source': {'pipeline_id': sp, 'module_id': sm},
                'note': f'Shown from {sp} {sm}; not recalculated and counted once (under {sp}) in AI evidence.', 'reports': out}

    # ------------------------------------------------------------------ reports (one shared index)
    def _eeg_children(result, folder, parent_rid):
        """The per-file EEG reports (each baseline + the testing recording) of one longitudinal EEG run."""
        hidden = set(result.get('hidden_file_reports') or [])
        items = result.get('individual') or []
        bases = [x for x in items if x.get('classification') == 'baseline']
        out, nb = [], 0
        for x in items:
            if not x.get('entrypoint'):
                continue
            if x.get('classification') == 'baseline':
                nb += 1
                suffix, role, prefix = f'b{nb}', 'baseline', f'Baseline {nb} of {len(bases)}'
            else:
                suffix, role, prefix = 't', 'testing', 'Testing file'
            rid = f'{parent_rid}~{suffix}'
            if rid in hidden:
                continue
            out.append((rid, role, prefix, (folder + '/' if folder else '') + x['entrypoint']))
        return out

    def _eeg_reports(db, athlete_id=None, team_id=None, include_children=False):
        """Neuro-Buddy EEG analyses, mirrored into the Atlas index under P02 (read-only, never copied)."""
        names = {r['id']: dict(r) for r in db.execute('SELECT id,team_id,name FROM athletes')}
        out = []
        for j in db.execute("SELECT id,mode,athlete_id,team_id,created_at,result FROM jobs WHERE status='completed' ORDER BY created_at DESC"):
            result = json.loads(j['result']) if j['result'] else {}
            entries = []
            if j['mode'] == 'team':
                for m in result.get('members') or []:
                    if m.get('athlete_id') and (m.get('status') in (None, 'completed')):
                        entries.append((m['athlete_id'], f'athletes/{m["athlete_id"]}/athlete_report.html', 'comparison',
                                        f'athletes/{m["athlete_id"]}', f'eeg-{j["id"]}-{m["athlete_id"]}', result.get('task_type'),
                                        m.get('result') or {}))
            elif j['athlete_id']:
                path = result.get('entrypoint') or ('report.html' if j['mode'] == 'single' else 'athlete_report.html')
                task = result.get('task_type') or (result.get('comparison') or {}).get('task_type')
                entries.append((j['athlete_id'], path, 'descriptive' if j['mode'] == 'single' else 'comparison', '',
                                f'eeg-{j["id"]}', task, result))
            for aid, path, role, folder, rid, task, res in entries:
                a = names.get(aid)
                if not a or (athlete_id and aid != athlete_id) or (team_id and a['team_id'] != team_id):
                    continue
                if include_children and role == 'comparison':
                    hidden = set(result.get('hidden_file_reports') or [])
                    for cid, crole, prefix, cpath in _eeg_children({**res, 'hidden_file_reports': hidden}, folder, rid):
                        out.append({'report_id': cid, 'job_id': j['id'], 'team_id': a['team_id'], 'athlete_id': aid,
                                    'pipeline_id': 'P02', 'module_id': 'eeg', 'submodule': task or None,
                                    'title': f'{prefix}: EEG recording' + (f' ({task})' if task else ''),
                                    'role': 'descriptive', 'revision': 1, 'active': True, 'measurement_date': None,
                                    'created_at': j['created_at'], 'engine_version': 'neurobuddy ' + base.PIPELINE_VERSION,
                                    'quality': None, 'source': 'neurobuddy', 'kind': 'pipeline',
                                    'parent_id': rid, 'group_role': crole,
                                    'html_url': f'/api/v2/artifacts/{j["id"]}/{cpath}', 'evidence_url': f'/api/v3/reports/{cid}/evidence',
                                    '_folder': folder})
                out.append({'report_id': rid, 'job_id': j['id'], 'team_id': a['team_id'], 'athlete_id': aid,
                            'parent_id': None, 'group_role': 'longitudinal' if role == 'comparison' else None,
                            'pipeline_id': 'P02', 'module_id': 'eeg', 'submodule': task or None,
                            'title': f'EEG {"longitudinal comparison" if role == "comparison" else "single recording"}'
                                     + (f' ({task})' if task else ''),
                            'role': role, 'revision': 1, 'active': True, 'measurement_date': None,
                            'created_at': j['created_at'], 'engine_version': 'neurobuddy ' + base.PIPELINE_VERSION,
                            'quality': None, 'source': 'neurobuddy', 'kind': 'pipeline',
                            'html_url': f'/api/v2/artifacts/{j["id"]}/{path}', 'evidence_url': f'/api/v3/reports/{rid}/evidence',
                            '_folder': folder})
        return out

    def _report_out(row):
        r = dict(row)
        return {'report_id': r['id'], 'job_id': r['job_id'], 'team_id': r['team_id'], 'athlete_id': r['athlete_id'],
                'pipeline_id': r['pipeline_id'], 'module_id': r['module_id'], 'submodule': None, 'title': r['title'],
                'role': r['role'], 'revision': r['revision'], 'active': bool(r['active']),
                'measurement_date': r['measurement_date'], 'created_at': r['created_at'],
                'engine_version': r['engine_version'], 'quality': r['quality'], 'source': r['source'], 'kind': r['kind'],
                'parent_id': r.get('parent_id'), 'group_role': r.get('group_role'), 'version_id': r.get('version_id'),
                'html_url': f'/api/v3/reports/{r["id"]}/html', 'evidence_url': f'/api/v3/reports/{r["id"]}/evidence'}

    def all_reports(db, athlete_id=None, team_id=None, pipeline_id=None, include_history=False, include_references=True,
                    include_children=False, version_id=None):
        """Report index. Per-file reports (children of a longitudinal report) are only listed for the report
        folders; AI evidence and reference views use the main reports so nothing is counted twice."""
        def rows(version_clause, vargs, children=include_children, history=include_history):
            q, args = 'SELECT * FROM atlas_reports WHERE ' + version_clause, list(vargs)
            if not children:
                q += ' AND parent_id IS NULL'
            for col, val in (('athlete_id', athlete_id), ('team_id', team_id), ('pipeline_id', pipeline_id)):
                if val:
                    q += f' AND {col}=?'
                    args.append(val)
            if not history:
                q += ' AND active=1'
            return [dict(r) for r in db.execute(q + ' ORDER BY created_at DESC', args)]
        std = rows('version_id IS NULL', [])      # Standard Atlas: the AI analysis reads only these
        if version_id and version_id != versions.STANDARD_ID:
            # A version is the same Atlas with another statistics layer (owner 2026-12-12 23:20Z: every team and athlete
            # carries over): every Standard report is listed, and where the version has rebuilt a comparison its own
            # report takes that place; the baseline/testing file reports stay filed under it.
            mine = {r['subject_key']: r for r in rows('version_id=?', [version_id], children=False, history=False)}
            swap = {}
            out = []
            for r in std:
                v = mine.get(f'{r["subject_key"]}|v={version_id}') if not r.get('parent_id') else None
                if v:
                    swap[r['id']] = v['id']
                    out.append(v)
                elif not (r.get('parent_id') is None and r['active'] == 0 and f'{r["subject_key"]}|v={version_id}' in mine):
                    out.append(r)
            std = [{**r, 'parent_id': swap.get(r.get('parent_id'), r.get('parent_id'))} for r in out]
        items = [_report_out(r) for r in std]
        if pipeline_id in (None, 'P02'):
            items += _eeg_reports(db, athlete_id, team_id, include_children)
        if include_references:
            refs = []
            pool = items if pipeline_id is None else all_reports(db, athlete_id, team_id, None, include_history, False,
                                                                 version_id=version_id)
            for r in pool:
                if r.get('parent_id'):
                    continue
                for rp, rm in registry.referencing_modules(r['pipeline_id'], r['module_id']):
                    if pipeline_id in (None, rp):
                        refs.append({**r, 'pipeline_id': rp, 'module_id': rm, 'reference': True,
                                     'reference_of': {'pipeline_id': r['pipeline_id'], 'module_id': r['module_id']}})
            items += refs
        items.sort(key=lambda r: r['created_at'], reverse=True)
        return items

    @router.get('/reports')
    def list_reports(athlete_id: str | None = None, team_id: str | None = None, pipeline_id: str | None = None,
                     include_history: bool = False, include_files: bool = False, version_id: str | None = None):
        with database() as db:
            items = all_reports(db, athlete_id, team_id, pipeline_id, include_history, include_children=include_files,
                                version_id=version_id)
            teams = [dict(r) for r in db.execute('SELECT id,name FROM teams ORDER BY name COLLATE NOCASE')]
            athletes = [dict(r) for r in db.execute('SELECT id,team_id,name FROM athletes ORDER BY name COLLATE NOCASE')]
            pending = [job_out(r) for r in db.execute("SELECT * FROM atlas_jobs WHERE status IN ('queued','running','generating_report') ORDER BY created_at")]
        for i in items:
            i.pop('_folder', None)
        return {'reports': items, 'teams': teams, 'athletes': athletes, 'pending_jobs': pending,
                'pipelines': [{'id': p['id'], 'name': p['name'], 'modules': [{'id': m['id'], 'name': m['name']} for m in p['modules']]}
                              for p in registry.PIPELINES]}

    def _find_report(db, report_id):
        m = EEG_REPORT_ID.fullmatch(report_id or '')
        if m:
            hit = next((r for r in _eeg_reports(db, include_children=True) if r['report_id'] == report_id), None)
            if not hit:
                raise HTTPException(404, 'Report not found.')
            return hit
        report_dir(report_id)
        return _report_out(must(db, 'atlas_reports', report_id, 'Report'))

    @router.get('/reports/{report_id}')
    def get_report(report_id: str):
        with database() as db:
            r = _find_report(db, report_id)
        r.pop('_folder', None)
        return r

    @router.delete('/reports/{report_id}')
    def delete_report(report_id: str):
        """Delete one report from the report folders. A longitudinal report goes with all its revisions and the
        baseline/testing file reports filed under it. Uploaded files (shelves) are kept."""
        m = EEG_REPORT_ID.fullmatch(report_id or '')
        if m:
            job_id, member, child = m.groups()
            if child:   # one EEG file report inside a longitudinal EEG run: removed from the folder
                with LOCK, database() as db:
                    job = must(db, 'jobs', job_id, 'Report')
                    result = json.loads(job['result']) if job['result'] else {}
                    hidden = set(result.get('hidden_file_reports') or []) | {report_id}
                    result['hidden_file_reports'] = sorted(hidden)
                    db.execute('UPDATE jobs SET result=?, updated_at=? WHERE id=?',
                               (json.dumps(result, allow_nan=False), base.now(), job_id))
                return {'deleted': True, 'report_id': report_id, 'removed': [report_id]}
            out = base.delete_job(job_id, athlete_id=member)
            return {'deleted': True, 'report_id': report_id, 'removed': [report_id], 'eeg': out.get('removed')}
        report_dir(report_id)
        with LOCK, database() as db:
            r = must(db, 'atlas_reports', report_id, 'Report')
            if r.get('parent_id'):
                ids = [report_id]
            else:
                ids = [x['id'] for x in db.execute('SELECT id FROM atlas_reports WHERE subject_key=?', (r['subject_key'],))]
                marks = ','.join('?' * len(ids))
                ids += [x['id'] for x in db.execute(f'SELECT id FROM atlas_reports WHERE parent_id IN ({marks})', ids)]
            db.executemany('DELETE FROM atlas_reports WHERE id=?', [(i,) for i in ids])
            db.executemany('DELETE FROM atlas_ai_chats WHERE id=?', [(i,) for i in ids])
            db.executemany('DELETE FROM atlas_ai_protocols WHERE id=?', [(i,) for i in ids])
        for i in ids:
            shutil.rmtree(report_dir(i), ignore_errors=True)
        return {'deleted': True, 'report_id': report_id, 'removed': ids}

    # Tables the athlete's own Atlas (connectors) keeps per athlete: removed with the athlete, else the athlete row
    # cannot be deleted (foreign keys are on; owner 2026-12-09 could not delete teams whose athletes had instructions).
    from .connectors import gateway as wearable_store
    ATHLETE_TABLES = ('athlete_privacy', 'athlete_age', 'athlete_signups', 'athlete_faces', 'athlete_face_sessions', 'athlete_face_tries', 'athlete_pins', 'athlete_verify_choices', 'athlete_contacts', 'athlete_email_log', 'athlete_messages', 'athlete_instructions', 'athlete_inbox', 'connector_drop_links', 'connector_exports',
                      'connector_imports', 'connector_cache', 'connector_states', 'connector_invites', 'connector_accounts',
                      'weather_athlete_place', 'weather_sessions', 'weather_days', 'weighin_days', 'lift_sessions', *wearable_store.TABLES)

    def _purge_athletes(team_id, aids, drop_team):
        """Delete athletes (and their team when drop_team) with everything under them: uploaded files (Atlas and EEG),
        jobs, reports and AI reports, baselines, check-ins, the athlete's Atlas (folder link, files, messages,
        instructions) and app connections."""
        with LOCK, database() as db:
            am = ','.join('?' * len(aids)) or "''"
            shelves = [r['id'] for r in db.execute(f'SELECT id FROM atlas_shelves WHERE athlete_id IN ({am})', aids)]
            sm = ','.join('?' * len(shelves)) or "''"
            recs = [dict(r) for r in db.execute(f'SELECT * FROM recordings WHERE athlete_id IN ({am})', aids)]
            rm = ','.join('?' * len(recs)) or "''"
            rids = [r['id'] for r in recs]
            tid = team_id if drop_team else '__none__'
            busy = db.execute("SELECT COUNT(*) FROM atlas_jobs WHERE status IN ('queued','running','generating_report') "
                              f'AND (team_id=? OR athlete_id IN ({am}))', [tid, *aids]).fetchone()[0]
            busy += db.execute(f"SELECT COUNT(*) FROM atlas_imports WHERE status='importing' AND shelf_id IN ({sm})", shelves).fetchone()[0]
            v2_where = f'team_id=? OR athlete_id IN ({am}) OR target_id=? OR target_id IN ({am}) OR target_id IN ({rm})'
            v2_args = [tid, *aids, tid, *aids, *rids]
            busy += db.execute(f"SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running') AND ({v2_where})", v2_args).fetchone()[0]
            if busy:
                raise HTTPException(409, 'Wait until the analyses and imports running for these athletes finish, then delete.')
            reports = [r['id'] for r in db.execute(f'SELECT id FROM atlas_reports WHERE team_id=? OR athlete_id IN ({am})', [tid, *aids])]
            v2_jobs = [r['id'] for r in db.execute(f'SELECT id FROM jobs WHERE {v2_where}', v2_args)]
            have = {r['name'] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            inbox = [r['id'] for r in db.execute(f'SELECT id FROM athlete_inbox WHERE athlete_id IN ({am})', aids)] if 'athlete_inbox' in have else []
            _drop_shelves(db, shelves)
            db.execute(f'DELETE FROM atlas_reports WHERE team_id=? OR athlete_id IN ({am})', [tid, *aids])
            db.executemany('DELETE FROM atlas_ai_chats WHERE id=?', [(i,) for i in reports])
            db.executemany('DELETE FROM atlas_ai_protocols WHERE id=?', [(i,) for i in reports])
            db.execute(f'DELETE FROM atlas_baselines WHERE athlete_id IN ({am})', aids)
            db.execute(f'DELETE FROM atlas_checkin_requests WHERE athlete_id IN ({am})', aids)
            db.execute(f'DELETE FROM atlas_schedules WHERE athlete_id IN ({am})', aids)   # Scheduling Buddy
            health_ns.purge(db, aids)                                                     # Health Flo
            db.execute(f'DELETE FROM atlas_jobs WHERE team_id=? OR athlete_id IN ({am}) OR target_id=? OR target_id IN ({am})', [tid, *aids, tid, *aids])
            db.execute(f'DELETE FROM recording_files WHERE recording_id IN ({rm})', rids)
            db.execute(f'DELETE FROM recordings WHERE athlete_id IN ({am})', aids)
            db.execute(f'DELETE FROM jobs WHERE {v2_where}', v2_args)
            for t in ATHLETE_TABLES:
                if t not in have:
                    continue
                if t == 'connector_cache':
                    db.execute(f'DELETE FROM connector_backoff WHERE account_id IN (SELECT id FROM connector_accounts WHERE athlete_id IN ({am}))', aids)
                    db.execute(f'DELETE FROM connector_cache WHERE account_id IN (SELECT id FROM connector_accounts WHERE athlete_id IN ({am}))', aids)
                else:
                    db.execute(f'DELETE FROM {t} WHERE athlete_id IN ({am})', aids)
            db.execute(f'DELETE FROM athletes WHERE id IN ({am})', aids)
            if 'team_join_log' in have:
                db.execute(f'DELETE FROM team_join_log WHERE athlete_id IN ({am})', aids)
            if 'team_invites' in have:      # the address stays invited; it is no longer joined
                db.execute(f'UPDATE team_invites SET athlete_id=NULL, joined_at=NULL WHERE athlete_id IN ({am})', aids)
            if drop_team:
                for t in ('team_joins', 'team_join_log', 'team_plans', 'team_invites', 'weather_team_place'):
                    if t in have:
                        db.execute(f'DELETE FROM {t} WHERE team_id=?', (team_id,))
                db.execute('DELETE FROM teams WHERE id=?', (team_id,))
        for sid in shelves:
            shutil.rmtree(shelf_dir(sid), ignore_errors=True)
        for rid in reports:
            shutil.rmtree(report_dir(rid), ignore_errors=True)
        for rec in recs:
            shutil.rmtree(base.recording_path(rec), ignore_errors=True)
        for jid in v2_jobs:
            if UUID.fullmatch(jid):
                shutil.rmtree(base.REPORTS / jid, ignore_errors=True)
        for iid in inbox:
            shutil.rmtree(ROOT / '_athlete_inbox' / iid, ignore_errors=True)
        wearable_store.remove_files(ROOT, aids)
        return {'deleted': True, 'athletes': len(aids), 'reports': len(reports) + len(v2_jobs),
                'atlas_shelves': len(shelves), 'eeg_recordings': len(recs), 'athlete_files': len(inbox)}

    @router.delete('/teams/{team_id}')
    def delete_team(team_id: str):
        """Delete a team with everything under it (see _purge_athletes)."""
        with database() as db:
            must(db, 'teams', team_id, 'Team')
            aids = [r['id'] for r in db.execute('SELECT id FROM athletes WHERE team_id=?', (team_id,))]
        return {**_purge_athletes(team_id, aids, True), 'team_id': team_id}

    @router.delete('/athletes/{athlete_id}')
    def delete_athlete(athlete_id: str):
        """Delete one athlete with everything under them; the team stays."""
        with database() as db:
            a = must(db, 'athletes', athlete_id, 'Athlete')
        return {**_purge_athletes(a['team_id'], [athlete_id], False), 'athlete_id': athlete_id}

    @router.get('/reports/{report_id}/html')
    def report_html(report_id: str, download: bool = False):
        with database() as db:
            r = _find_report(db, report_id)
        if r['pipeline_id'] == 'P02' and r['source'] == 'neurobuddy':
            return RedirectResponse(r['html_url'], status_code=307)
        path = report_dir(report_id) / 'report.html'
        if not path.is_file():
            raise HTTPException(404, 'Report file is missing.')
        headers = {'Content-Security-Policy': REPORT_CSP, 'X-Content-Type-Options': 'nosniff'}
        if download:
            headers['Content-Disposition'] = f'attachment; filename="atlas-{report_id[:8]}.html"'
        return FileResponse(path, media_type='text/html; charset=utf-8', headers=headers)

    def _eeg_evidence(r):
        folder = (base.REPORTS / r['job_id'] / r['_folder']).resolve() if r['_folder'] else (base.REPORTS / r['job_id']).resolve()
        if not folder.is_relative_to(base.REPORTS.resolve()):
            return []
        table = folder / 'comparative_analysis.csv'
        rows = []
        if not table.is_file():
            return rows
        to_f = lambda v: float(v) if v not in (None, '', 'nan', 'NaN') else None
        with table.open(newline='', encoding='utf-8') as fh:
            for i, row in enumerate(csv.DictReader(fh), start=1):
                z, mean, test = to_f(row.get('z_score')), to_f(row.get('baseline_mean')), to_f(row.get('test_value'))
                flag = ('above_personal_range' if z is not None and z >= EEG_Z else 'below_personal_range' if z is not None and z <= -EEG_Z
                        else 'within_range_higher' if z and z > 0 else 'within_range_lower' if z and z < 0 else 'within_range' if z == 0 else 'not_available')
                rows.append({'evidence_id': f'{r["job_id"][:8]}-eeg{i:04d}', 'report_id': r['report_id'], 'pipeline_id': 'P02',
                             'module_id': 'eeg', 'metric_id': 'eeg.' + (row.get('metric') or ''), 'label': row.get('metric'),
                             'value': test, 'unit': row.get('unit') or '', 'baseline': mean, 'baseline_sd': to_f(row.get('baseline_sd')),
                             'baseline_n': to_f(row.get('baseline_n')), 'baseline_version': f'neurobuddy-{r["job_id"][:8]}',
                             'delta': (test - mean) if test is not None and mean is not None else None,
                             'delta_pct': None, 'z': z, 'flag': flag, 'threshold_sd': EEG_Z, 'quality': 'valid',
                             'kind': 'measured-derived', 'date': r['created_at'][:10], 'source': 'neurobuddy'})
        return rows

    def report_evidence_rows(db, r):
        if r['source'] == 'neurobuddy' and r['pipeline_id'] == 'P02':
            return _eeg_evidence(r) if r['role'] == 'comparison' else []
        path = report_dir(r['report_id']) / 'evidence.json'
        return json.loads(path.read_text(encoding='utf-8')).get('evidence', []) if path.is_file() else []

    def report_graphs_and_progression(db, r, rows, shelves, limit=None):
        """Owner 2026-12-08: the AI explains each pipeline's graphs and the progression across baseline and test files.
        Graph titles and captions come from the report HTML; the series from the stored baseline snapshot (no recalculation)."""
        try:
            if r['source'] == 'neurobuddy' and r['pipeline_id'] == 'P02':
                folder = (base.REPORTS / r['job_id'] / (r.get('_folder') or '')).resolve()
                if not folder.is_relative_to(base.REPORTS.resolve()):
                    return {'graphs': [], 'progression': []}
                page = folder / ('athlete_report.html' if r['role'] == 'comparison' else 'report.html')
                long_file = folder / 'baseline' / 'longitudinal.json'
                metrics = json.loads(long_file.read_text(encoding='utf-8')).get('metrics', []) if long_file.is_file() else []
                return {'graphs': evidence.graphs_from_html(page.read_text(encoding='utf-8', errors='replace')) if page.is_file() else [],
                        'progression': evidence.progression_from_eeg(metrics, rows, **({'limit': limit} if limit else {}))}
            folder = report_dir(r['report_id'])
            page = folder / 'report.html'
            doc_file = folder / 'evidence.json'
            doc = json.loads(doc_file.read_text(encoding='utf-8')) if doc_file.is_file() else {}
            row = db.execute('SELECT inputs FROM atlas_reports WHERE id=?', (r['report_id'],)).fetchone()
            inputs = json.loads(row[0]) if row and row[0] else {}
            test_label = (shelves.get(inputs.get('test_shelf_id')) or {}).get('label') if isinstance(inputs, dict) else None
            rows = [{**x, 'test_file': test_label} for x in rows]
            return {'graphs': evidence.graphs_from_html(page.read_text(encoding='utf-8', errors='replace')) if page.is_file() else [],
                    'progression': evidence.progression_from_snapshots(doc.get('baselines') or [], rows, shelves, **({'limit': limit} if limit else {}))}
        except (OSError, ValueError, HTTPException):
            return {'graphs': [], 'progression': []}

    @router.get('/reports/{report_id}/evidence')
    def report_evidence(report_id: str):
        with database() as db:
            r = _find_report(db, report_id)
            if r['source'] == 'neurobuddy':
                rows = report_evidence_rows(db, r)
                return {'schema_version': 'atlas.report-evidence/1', 'report_id': report_id, 'pipeline_id': 'P02',
                        'module_id': 'eeg', 'role': r['role'], 'evidence': rows,
                        'note': None if rows else 'Single EEG recordings have no baseline comparison; open the HTML report.'}
        path = report_dir(report_id) / 'evidence.json'
        if not path.is_file():
            raise HTTPException(404, 'Evidence file is missing.')
        return json.loads(path.read_text(encoding='utf-8'))

    # ------------------------------------------------------------------ AI analysis
    from backend import ai_analysis

    @router.get('/ai/status')
    def ai_status():
        return ai_analysis.status()

    # Leave an athlete out of AI (2026-12-24, privacy.py), and keep data out whose source forbids AI (Withings, Oura).
    def ai_stop(db, athlete_id):
        if privacy.ai_off(db, athlete_id):
            raise HTTPException(409, privacy.AI_OFF)

    def ai_stop_now(athlete_id):
        """The same check inside a background answer: the athlete may have switched AI off after it was queued."""
        with database() as db:
            if privacy.ai_off(db, athlete_id):
                raise ai_analysis.AIRequestFailed(privacy.AI_OFF, 409)

    def no_ai_source(db, report_id):
        # Sessions from a source whose terms forbid AI use (Oura) are filed with provenance ai_allowed=false;
        # every report built on such a shelf stays out of the AI analysis (owner 2026-12-08).
        row = db.execute('SELECT inputs FROM atlas_reports WHERE id=?', (report_id,)).fetchone()
        try:
            inp = json.loads(row[0]) if row and row[0] else {}
        except ValueError:
            return None
        ids = [inp.get('test_shelf_id')] + list(inp.get('baseline_shelf_ids') or [])
        ids = [i for i in ids if isinstance(i, str)]
        if not ids:
            return None
        q = ','.join('?' * len(ids))
        for (prov,) in db.execute(f'SELECT provenance FROM atlas_shelves WHERE id IN ({q})', ids):
            try:
                pv = json.loads(prov) if prov else {}
            except ValueError:
                continue
            if isinstance(pv, dict) and pv.get('ai_allowed') is False:
                return f"built on data from {pv.get('provider', 'a source')} whose terms forbid AI use"
        return None

    def _resolve_scope(db, body: AIBody):
        """Selected items -> {athlete_id: [reports]} plus exclusions. Athlete/team scope = latest per sub-pipeline."""
        from datetime import datetime, timedelta, timezone
        everything = all_reports(db, include_references=False)   # references are counted once, at their source
        cutoff = None
        if body.date_range_days:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=body.date_range_days)).isoformat()
        excluded, chosen = [], {}
        out_of_ai = privacy.left_out(db)

        def eligible(r):
            if r['pipeline_id'] == 'P10' and not body.include_ai_reports:
                excluded.append({'report_id': r['report_id'], 'reason': 'AI report (excluded from recursive AI input by default)'})
                return False
            if cutoff and r['created_at'] < cutoff:
                excluded.append({'report_id': r['report_id'], 'reason': 'outside date range'})
                return False
            if r['athlete_id'] in out_of_ai:
                excluded.append({'report_id': r['report_id'], 'reason': privacy.AI_OFF})
                return False
            blocked = no_ai_source(db, r['report_id'])
            if blocked:
                excluded.append({'report_id': r['report_id'], 'reason': blocked})
                return False
            return True

        def protocol_of(r):
            # Parts that keep one test per protocol (P04 exercises, P05 parts, P11 sports) have one current report
            # per protocol: the protocol is part of the key, so a squat report never hides a bench press one.
            if r.get('source') == 'neurobuddy' or r.get('reference'):
                return None
            row = db.execute('SELECT s.protocol FROM atlas_reports a JOIN atlas_shelves s '
                             "ON s.id = json_extract(a.inputs, '$.test_shelf_id') WHERE a.id=?", (r['report_id'],)).fetchone()
            return row[0] if row else None

        def latest_per_module(reports):
            best = {}
            for r in sorted(reports, key=lambda x: x['created_at'], reverse=True):
                k = (r['pipeline_id'], r['module_id'], r.get('submodule'), r['role'], protocol_of(r))
                if k in best:
                    excluded.append({'report_id': r['report_id'], 'reason': 'older report of the same sub-pipeline'})
                else:
                    best[k] = r
            return list(best.values())

        for item in body.items:
            if item.kind == 'report':
                r = next((x for x in everything if x['report_id'] == item.id), None)
                if r is None:
                    raise HTTPException(404, f'Report {item.id} not found.')
                if eligible(r):
                    chosen.setdefault(r['athlete_id'], {})[r['report_id']] = r
                continue
            if item.kind == 'athlete':
                pool = [x for x in everything if x['athlete_id'] == item.id]
            elif item.kind == 'team':
                must(db, 'teams', item.id, 'Team')
                pool = [x for x in everything if x['team_id'] == item.id]
            else:
                pid, mid = item.pipeline_id, item.module_id
                ref = (registry.module(pid, mid) or {}).get('references') if pid and mid else None
                if ref:
                    pid, mid = ref.split('/')
                pool = [x for x in everything if x['athlete_id'] == item.id and x['pipeline_id'] == pid
                        and (not mid or x['module_id'] == mid)]
            by_athlete = {}
            for r in pool:
                if eligible(r):
                    by_athlete.setdefault(r['athlete_id'], []).append(r)
            for aid, reps in by_athlete.items():
                for r in latest_per_module(reps):
                    chosen.setdefault(aid, {})[r['report_id']] = r
        return chosen, excluded

    def _packages(db, body: AIBody):
        chosen, excluded = _resolve_scope(db, body)
        packages = []
        scope = {'items': [i.model_dump() for i in body.items], 'date_range_days': body.date_range_days}
        for aid, reps in chosen.items():
            athlete = must(db, 'athletes', aid, 'Athlete')
            team = must(db, 'teams', athlete['team_id'], 'Team')
            reports = []
            shelves = {row['id']: dict(row) for row in db.execute(
                'SELECT id, label, measurement_date FROM atlas_shelves WHERE athlete_id=?', (aid,))}
            for r in reps.values():
                rows = report_evidence_rows(db, r)
                reports.append({**r, 'evidence': rows, **report_graphs_and_progression(db, r, rows, shelves)})
            mine = [e for e in excluded if any(e['report_id'] == x['report_id'] for x in all_reports(db, athlete_id=aid, include_references=False))]
            try:                                                   # Health Flo (owner 2026-12-15 21:06Z)
                hout = health_ns.portal(db, aid)
                hsec = health.ai_section(hout, health_ns.readings(db, aid, hout))
            except Exception as e:                                 # never let the health part stop the analysis
                log.warning('Health Flo section skipped for %s: %s', aid, e)
                hsec = None
            packages.append(evidence.build_athlete_package(athlete, team, reports, mine, scope=scope, health=hsec))
        return packages, excluded

    @router.post('/ai/preview')
    def ai_preview(body: AIBody):
        with database() as db:
            packages, excluded = _packages(db, body)
        if not packages:
            raise HTTPException(422, {'message': 'No eligible reports in this selection.', 'excluded': excluded})
        return {'packages': packages, 'excluded': excluded, 'ai': ai_analysis.status()}

    def _ai_one(run_id, package):
        try:
            ai_stop_now(package['athlete']['id'])
            payload = evidence.ai_request(package, ai_analysis.settings()['model'])
            # HPI coach report v2 (owner 2026-12-16): the server plans the findings first; Claude explains them in a JSON
            # schema next to the detailed Markdown chapters (both calls at once); validate() is the publish gate.
            plan = report_plan.build(package)
            coach_job = coach_workers.submit(_coach_part, plan) if ai_analysis.settings()['provider'] == 'anthropic' else None
            ai = ai_analysis.call_api(payload)
            coach, coach_meta = coach_job.result() if coach_job else (None, {'schema': report_plan.COACH_VERSION, 'attempts': 0,
                                                                            'error': 'needs the anthropic provider'})
            validation = report_plan.validate(plan, coach)
            warnings = evidence.unmatched_numbers(ai['analysis_markdown'], package)
            cite_warnings = research.citation_warnings(ai['analysis_markdown'])   # owner 2026-12-12: checked studies only
            report_id = str(uuid4())
            html = evidence.render_ai_report(report_id, package, ai, warnings, plan=plan, coach=coach, validation=validation,
                                             coach_meta=coach_meta)
            folder = report_dir(report_id)
            tmp = REPORTS / f'.{report_id}.part'
            tmp.mkdir()
            (tmp / 'report.html').write_text(html, encoding='utf-8')
            (tmp / 'analysis.md').write_text(ai['analysis_markdown'], encoding='utf-8')
            (tmp / 'evidence.json').write_text(json.dumps({'schema_version': 'atlas.report-evidence/1', 'report_id': report_id,
                                                           'pipeline_id': 'P10', 'module_id': 'ai_analysis', 'role': 'ai',
                                                           'package': package, 'ai': ai, 'numeric_warnings': warnings,
                                                           'citation_warnings': cite_warnings,
                                                           'plan': plan, 'coach_report': coach, 'coach_meta': coach_meta,
                                                           'validation': validation, 'render_version': evidence.RENDER_VERSION,
                                                           'evidence': []}, indent=1, default=str), encoding='utf-8')
            tmp.replace(folder)
            a, t = package['athlete'], package['team']
            with LOCK, database() as db:
                key = f'{a["id"]}|ai|{package["evidence_hash"]}'
                prev = db.execute('SELECT MAX(revision) FROM atlas_reports WHERE subject_key=?', (key,)).fetchone()[0] or 0
                db.execute('UPDATE atlas_reports SET active=0 WHERE subject_key=?', (key,))
                db.execute(f'INSERT INTO atlas_reports({REPORT_COLS}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (report_id, run_id, t['id'], a['id'], 'P10', 'ai_analysis', f'AI analysis: {a["name"]}', 'ai', key,
                            prev + 1, 1, None, base.now(), evidence.PROMPT_VERSION,
                            'needs_review' if validation['status'] != 'checked' else 'warnings' if warnings or cite_warnings else 'checked',
                            ai.get('model'), json.dumps({'reports': package['reports'], 'evidence_hash': package['evidence_hash']}), 'ai'))
            return {'athlete_id': a['id'], 'athlete_name': a['name'], 'status': 'completed', 'report_id': report_id,
                    'numeric_warnings': warnings, 'citation_warnings': cite_warnings, 'model': ai.get('model')}
        except Exception as exc:
            msg = str(exc) if isinstance(exc, (ai_analysis.AIRequestFailed, ai_analysis.AINotConfigured)) else f'{type(exc).__name__}: {exc}'
            return {'athlete_id': package['athlete']['id'], 'athlete_name': package['athlete']['name'],
                    'status': 'failed', 'error': msg[:500]}

    def _coach_part(plan):
        """Claude's structured coach part; one retry with the failed checks (spec v2 section 12). (data, meta)."""
        meta = {'schema': report_plan.COACH_VERSION, 'attempts': 0, 'model': None, 'first_problems': []}
        data, probs = None, None
        for attempt in (1, 2):
            meta['attempts'] = attempt
            try:
                system, messages = report_plan.coach_messages(plan, probs)
                res = ai_analysis.call_anthropic_json(system, messages, report_plan.COACH_SCHEMA, max_tokens=32000)
            except Exception as exc:   # the detailed report still publishes; the top shows the facts and a draft banner
                log.warning('coach report part failed: %s', exc)
                meta['error'] = str(exc)[:300]
                return data, meta
            data, meta['model'] = res['data'], res.get('model')
            v = report_plan.validate(plan, data)
            if v['status'] == 'checked':
                return data, meta
            probs = report_plan.problems(v)
            if attempt == 1:
                meta['first_problems'] = probs[:20]
        return data, meta

    def _run_ai(run_id, packages):
        with LOCK, database() as db:
            db.execute("UPDATE atlas_ai_runs SET status='running', updated_at=? WHERE id=?", (base.now(), run_id))
        futures = [ai_workers.submit(_ai_one, run_id, p) for p in packages]   # athletes independently, never pooled
        children = [f.result() for f in futures]
        ok = any(c['status'] == 'completed' for c in children)
        with LOCK, database() as db:
            db.execute('UPDATE atlas_ai_runs SET status=?, result=?, error=?, updated_at=? WHERE id=?',
                       ('completed' if ok else 'failed', json.dumps({'children': children}),
                        None if ok else '; '.join(c.get('error', '') for c in children)[:1000], base.now(), run_id))

    @router.post('/ai/jobs', status_code=202)
    def ai_job(body: AIBody):
        if not ai_analysis.is_configured():
            raise HTTPException(503, 'The AI backend is not configured. Set NEUROBUDDY_AI_API_URL (or NEUROBUDDY_AI_PROVIDER=anthropic '
                                     'with NEUROBUDDY_AI_API_KEY). You can still preview and download the evidence package.')
        with database() as db:
            packages, excluded = _packages(db, body)
        if not packages:
            raise HTTPException(422, {'message': 'No eligible reports in this selection.', 'excluded': excluded})
        run_id = str(uuid4())
        with LOCK, database() as db:
            db.execute('INSERT INTO atlas_ai_runs VALUES(?,?,?,?,?,?,?)',
                       (run_id, json.dumps(body.model_dump()), 'queued', None, None, base.now(), base.now()))
        threading.Thread(target=_run_ai, args=(run_id, packages), daemon=True, name='atlas-ai-run').start()
        return {'id': run_id, 'status': 'queued', 'athletes': len(packages)}

    @router.get('/ai/jobs/{run_id}')
    def ai_job_status(run_id: str):
        with database() as db:
            row = must(db, 'atlas_ai_runs', run_id, 'AI run')
        return {'id': row['id'], 'status': row['status'], 'error': row['error'],
                'result': json.loads(row['result']) if row['result'] else None, 'created_at': row['created_at']}

    # ------------------------------------------------------------------ automatic AI report after an import (owner 2026-12-09)
    # "make the reports be automatically sent into the AI analysis section, so an AI report is automatically generated".
    # The Input chat asks for it once the athlete's import has started its pipeline runs; the server waits until none of
    # the athlete's runs (Atlas and EEG) is still queued or running, then makes one AI report over all their reports,
    # exactly as the Generate button does. Waiting happens on the server, so closing the browser does not stop it.
    # The state is kept in memory: a server restart drops a waiting request (the coach can still press Generate).
    AUTO_AI: dict[str, dict] = {}
    AUTO_WAIT_S, AUTO_POLL_S = float(os.environ.get('ATLAS_AUTO_AI_WAIT_S', 3 * 3600)), float(os.environ.get('ATLAS_AUTO_AI_POLL_S', 5))

    def _athlete_busy(aid):
        with database() as db:
            a = db.execute("SELECT 1 FROM atlas_jobs WHERE status IN ('queued','running','generating_report') AND "
                           "(athlete_id=? OR target_id=?) LIMIT 1", (aid, aid)).fetchone()
            b = db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') AND (athlete_id=? OR target_id=?) LIMIT 1",
                           (aid, aid)).fetchone()
        return bool(a or b)

    def _filed_not_analysed(aid):
        with database() as db:
            return db.execute("SELECT 1 FROM connector_filings WHERE athlete_id=? AND state='filed' AND analysed=0 LIMIT 1", (aid,)).fetchone() is not None

    def _auto_ai(aid, state):
        try:
            waited = 0.0
            time.sleep(min(AUTO_POLL_S, 2))
            while _athlete_busy(aid) or _filed_not_analysed(aid):
                if waited > AUTO_WAIT_S:
                    state.update(status='failed', error='The pipeline runs did not finish in time; press Generate AI report.'); return
                time.sleep(AUTO_POLL_S); waited += AUTO_POLL_S
            try:                                   # Health Flo plain-English reading of every measure (owner 22:04Z)
                health_ns.auto_explain(aid)
            except Exception:
                pass
            body = AIBody(items=[{'kind': 'athlete', 'id': aid}], date_range_days=None)
            with database() as db:
                if privacy.ai_off(db, aid):
                    state.update(status='ai_off', error=privacy.AI_OFF); return
                packages, _ = _packages(db, body)
            if not packages:
                state.update(status='nothing', error='No finished pipeline report to explain yet.'); return
            run_id = str(uuid4())
            with LOCK, database() as db:
                db.execute('INSERT INTO atlas_ai_runs VALUES(?,?,?,?,?,?,?)',
                           (run_id, json.dumps(body.model_dump()), 'queued', None, None, base.now(), base.now()))
            state.update(status='running', run_id=run_id)
            _run_ai(run_id, packages)
            with database() as db:
                row = db.execute('SELECT status, result, error FROM atlas_ai_runs WHERE id=?', (run_id,)).fetchone()
            kid = ((json.loads(row['result']) if row['result'] else {}).get('children') or [{}])[0]
            state.update(status='completed' if kid.get('report_id') else 'failed', report_id=kid.get('report_id'),
                         error=None if kid.get('report_id') else (row['error'] or kid.get('error') or 'The AI report failed.'))
            if kid.get('report_id'):    # the coach chat briefing is ready when the coach opens the athlete's folder
                try:
                    _brief(kid['report_id'])
                except Exception:
                    pass
        except Exception as e:      # the coach sees the reason in the chat; the Generate button still works
            state.update(status='failed', error=str(e)[:500])

    @router.post('/ai/auto/{athlete_id}', status_code=202)
    def ai_auto(athlete_id: str):
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            off = privacy.ai_off(db, athlete_id)
        if not ai_analysis.is_configured():
            return {'status': 'not_configured'}
        if off:
            return {'status': 'ai_off', 'athlete_id': athlete_id, 'error': privacy.AI_OFF}
        with LOCK:
            cur = AUTO_AI.get(athlete_id)
            if cur and cur['status'] in ('queued', 'waiting', 'running'):
                return cur                        # one automatic report at a time per athlete; it covers the new runs too
            state = AUTO_AI[athlete_id] = {'status': 'waiting', 'athlete_id': athlete_id, 'run_id': None, 'report_id': None,
                                           'error': None, 'created_at': base.now()}
        threading.Thread(target=_auto_ai, args=(athlete_id, state), daemon=True, name='atlas-auto-ai').start()
        return state

    @router.get('/ai/auto/{athlete_id}')
    def ai_auto_status(athlete_id: str):
        return AUTO_AI.get(athlete_id) or {'status': 'none', 'athlete_id': athlete_id}

    # Owner 2026-12-14 19:44Z: "ALL athletes and teams are automatically analyzed and the AI reports are present with the
    # coach chat when a coach clicks on each individual athlete folder". Every athlete whose newest pipeline report is newer
    # than their newest AI report (or who has none) is queued; one server thread writes the reports one athlete at a time,
    # so Claude is never called for several athletes at once. A failed or empty try is not repeated until new reports arrive.
    def ai_needed(db) -> list[tuple[str, str]]:
        latest_ai, latest_pipe = {}, {}
        out_of_ai = privacy.left_out(db)
        for r in all_reports(db, include_references=False):
            aid = r.get('athlete_id')
            if not aid or r.get('reference') or aid in out_of_ai:
                continue
            d = latest_ai if r.get('pipeline_id') == 'P10' else latest_pipe
            if (r.get('created_at') or '') > d.get(aid, ''):
                d[aid] = r.get('created_at') or ''
        return sorted(((aid, t) for aid, t in latest_pipe.items() if latest_ai.get(aid, '') < t), key=lambda x: x[1])

    def _auto_all(queue):
        for aid in queue:
            state = AUTO_AI.get(aid)
            if not state or state['status'] != 'queued':
                continue
            state['status'] = 'waiting'
            _auto_ai(aid, state)

    def _auto_all_out():
        with database() as db:
            off = privacy.left_out(db)
        return {'configured': ai_analysis.is_configured(), 'ai_off': sorted(off),
                'athletes': {k: dict(v) for k, v in AUTO_AI.items() if k not in off}}

    @router.post('/ai/auto-all', status_code=202)
    def ai_auto_all():
        if not ai_analysis.is_configured():
            return _auto_all_out()
        with database() as db:
            need = ai_needed(db)
        queue = []
        with LOCK:
            for aid, newest in need:
                cur = AUTO_AI.get(aid)
                if cur and (cur['status'] in ('queued', 'waiting', 'running')
                            or (cur['status'] in ('failed', 'nothing') and (cur.get('created_at') or '') >= newest)):
                    continue
                AUTO_AI[aid] = {'status': 'queued', 'athlete_id': aid, 'run_id': None, 'report_id': None, 'error': None,
                                'created_at': base.now(), 'auto_all': True}
                queue.append(aid)
        if queue:
            threading.Thread(target=_auto_all, args=(queue,), daemon=True, name='atlas-auto-ai-all').start()
        _rewrite_outdated_chats()      # every stored briefing in the old layout is rewritten in the numbered format
        return _auto_all_out()

    @router.get('/ai/auto-all')
    def ai_auto_all_status():
        return _auto_all_out()

    # ------------------------------------------------------------------ coach chat beside the AI report (owner 2026-12-06 22:14Z)
    from . import coach_chat

    def _chat_context(report_id):
        with database() as db:
            rep = must(db, 'atlas_reports', report_id, 'AI report')
        if rep['pipeline_id'] != 'P10':
            raise HTTPException(422, 'The coach chat works on AI analysis reports only.')
        path = report_dir(report_id) / 'evidence.json'
        if not path.is_file():
            raise HTTPException(404, 'The AI report has no evidence file.')
        ev = json.loads(path.read_text(encoding='utf-8'))
        return ev['package'], (ev.get('ai') or {}).get('analysis_markdown', '')

    def _chat_row(db, report_id):
        row = db.execute('SELECT * FROM atlas_ai_chats WHERE id=?', (report_id,)).fetchone()
        return dict(row) if row else {'id': report_id, 'turns': '[]', 'status': 'idle', 'error': None, 'updated_at': None}

    def _chat_out(row):
        turns = json.loads(row['turns'])
        return {'report_id': row['id'], 'status': row['status'], 'error': row['error'], 'version': coach_chat.CHAT_VERSION,
                'categories': coach_chat.CATEGORIES, 'turns': [coach_chat.turn_out(t) for t in turns]}

    def _chat_turn(report_id, turns, package, report_md, mode=None):
        briefing = len(turns) == 1
        try:
            ai_stop_now(package['athlete']['id'])
            blocks = coach_chat.system_blocks(package, report_md)
            extra = ai_modes.instructions(mode)
            if extra:      # after the cached evidence, so switching modes keeps the cache
                blocks = blocks + [{'type': 'text', 'text': extra}]
            ans = ai_analysis.call_anthropic_json(blocks, coach_chat.api_messages(turns), coach_chat.SCHEMA)
            data = coach_chat.clean(ans['data'], briefing)
            warn = coach_chat.answer_warnings(data, package)
            turns = turns + [{'role': 'assistant', 'data': data, 'at': base.now(), 'model': ans['model'],
                              'numeric_warnings': warn, 'mode': mode['name'] if mode and mode.get('settings') else None}]
            status, error = 'idle', None
        except Exception as exc:
            msg = str(exc) if isinstance(exc, (ai_analysis.AIRequestFailed, ai_analysis.AINotConfigured)) else f'{type(exc).__name__}: {exc}'
            turns, status, error = turns[:-1], 'failed', msg[:500]   # drop the unanswered message so it can be sent again
        with LOCK, database() as db:
            db.execute('UPDATE atlas_ai_chats SET turns=?, status=?, error=?, updated_at=? WHERE id=?',
                       (json.dumps(turns), status, error, base.now(), report_id))

    def _brief(report_id, rewrite=False):
        """Start the numbered briefing for an AI report in the background. With rewrite, a briefing in the old layout
        is replaced (its conversation is kept in chat-archive-*.json beside the report). False when nothing started."""
        package, report_md = _chat_context(report_id)
        with database() as db:
            if privacy.ai_off(db, package['athlete']['id']):
                return False
        with LOCK, database() as db:
            row = _chat_row(db, report_id)
            old = json.loads(row['turns'])
            if row['status'] == 'thinking' or (old and not (rewrite and coach_chat.outdated(old))):
                return False
            if old:
                stamp = base.now().replace(':', '').replace('+', '_')
                (report_dir(report_id) / f'chat-archive-{stamp}.json').write_text(json.dumps(old), encoding='utf-8')
            turns = [{'role': 'user', 'text': coach_chat.START, 'at': base.now()}]
            db.execute('INSERT INTO atlas_ai_chats(id,turns,status,error,updated_at) VALUES(?,?,?,?,?) '
                       "ON CONFLICT(id) DO UPDATE SET turns=excluded.turns, status='thinking', error=NULL, updated_at=excluded.updated_at",
                       (report_id, json.dumps(turns), 'thinking', None, base.now()))
        ai_workers.submit(_chat_turn, report_id, turns, package, report_md, None)
        return True

    def _rewrite_outdated_chats():
        with database() as db:
            rows = db.execute('SELECT id, turns, status FROM atlas_ai_chats').fetchall()
        n = 0
        for r in rows:
            if r['status'] != 'thinking' and coach_chat.outdated(json.loads(r['turns'])):
                try:
                    n += bool(_brief(r['id'], rewrite=True))
                except Exception:      # a report without its evidence file stays as it is
                    pass
        return n

    @router.get('/ai/chat/{report_id}')
    def get_chat(report_id: str):
        report_dir(report_id)
        with database() as db:
            row = _chat_row(db, report_id)
        if ai_analysis.is_configured() and row['status'] != 'thinking' and coach_chat.outdated(json.loads(row['turns'])):
            try:
                _brief(report_id, rewrite=True)    # old layout: rewritten in the numbered format (owner 2026-12-14 23:39Z)
            except HTTPException:
                pass
            with database() as db:
                row = _chat_row(db, report_id)
        return _chat_out(row)

    @router.post('/ai/chat/{report_id}', status_code=202)
    def post_chat(report_id: str, body: ChatBody):
        if not ai_analysis.is_configured():
            raise HTTPException(503, 'The AI backend is not configured.')
        package, report_md = _chat_context(report_id)
        text = (body.message or '').strip()
        with database() as db:
            ai_stop(db, package['athlete']['id'])
            mode = _mode(db, body.mode_id)
        with LOCK, database() as db:
            row = _chat_row(db, report_id)
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still answering the last message.')
            turns = json.loads(row['turns'])
            if not turns:
                text = coach_chat.START          # the first call always starts the briefing
            elif not text:
                raise HTTPException(422, 'Type a message or pick an option.')
            turns.append({'role': 'user', 'text': text, 'at': base.now()})
            db.execute('INSERT INTO atlas_ai_chats(id,turns,status,error,updated_at) VALUES(?,?,?,?,?) '
                       "ON CONFLICT(id) DO UPDATE SET turns=excluded.turns, status='thinking', error=NULL, updated_at=excluded.updated_at",
                       (report_id, json.dumps(turns), 'thinking', None, base.now()))
            row = _chat_row(db, report_id)
        ai_workers.submit(_chat_turn, report_id, turns, package, report_md, mode)
        return _chat_out(row)

    @router.delete('/ai/chat/{report_id}')
    def reset_chat(report_id: str):
        report_dir(report_id)
        with LOCK, database() as db:
            if _chat_row(db, report_id)['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still answering. Wait for the answer, then start again.')
            db.execute('DELETE FROM atlas_ai_chats WHERE id=?', (report_id,))
        return {'deleted': True}

    # ------------------------------------------------------------------ ideal training protocol (owner 2026-12-07 02:39Z)
    from . import protocol as protocol_mod

    def _protocol_row(db, report_id):
        row = db.execute('SELECT * FROM atlas_ai_protocols WHERE id=?', (report_id,)).fetchone()
        return dict(row) if row else {'id': report_id, 'data': None, 'status': 'none', 'error': None, 'warnings': None,
                                      'model': None, 'updated_at': None}

    def _protocol_run(report_id, package, report_md):
        try:
            ai_stop_now(package['athlete']['id'])
            ans = ai_analysis.call_anthropic_json(coach_chat.system_blocks(package, report_md), protocol_mod.messages(),
                                                  protocol_mod.SCHEMA, max_tokens=64000)
            data = protocol_mod.clean(ans['data'])
            vals = (json.dumps(data), 'ready', None, json.dumps(protocol_mod.warnings(data, package)), ans['model'])
        except Exception as exc:
            msg = str(exc) if isinstance(exc, (ai_analysis.AIRequestFailed, ai_analysis.AINotConfigured)) else f'{type(exc).__name__}: {exc}'
            with database() as db:
                old = _protocol_row(db, report_id)
            vals = (old['data'], 'failed', msg[:500], old['warnings'], old['model'])   # keep the previous protocol
        with LOCK, database() as db:
            db.execute('UPDATE atlas_ai_protocols SET data=?, status=?, error=?, warnings=?, model=?, updated_at=? WHERE id=?',
                       (*vals, base.now(), report_id))

    @router.get('/ai/protocol/{report_id}')
    def get_protocol(report_id: str):
        report_dir(report_id)
        with database() as db:
            return protocol_mod.out(_protocol_row(db, report_id))

    @router.post('/ai/protocol/{report_id}', status_code=202)
    def create_protocol(report_id: str):
        """Write (or rewrite) the ideal training protocol for the athlete of this AI report."""
        if not ai_analysis.is_configured():
            raise HTTPException(503, 'The AI backend is not configured.')
        package, report_md = _chat_context(report_id)
        with LOCK, database() as db:
            ai_stop(db, package['athlete']['id'])
            row = _protocol_row(db, report_id)
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still writing the protocol.')
            db.execute('INSERT INTO atlas_ai_protocols(id,data,status,error,warnings,model,updated_at) VALUES(?,?,?,?,?,?,?) '
                       "ON CONFLICT(id) DO UPDATE SET status='thinking', error=NULL, updated_at=excluded.updated_at",
                       (report_id, None, 'thinking', None, None, None, base.now()))
            row = _protocol_row(db, report_id)
        ai_workers.submit(_protocol_run, report_id, package, report_md)
        return protocol_mod.out(row)

    # ------------------------------------------------------------------ Scheduling Buddy (owner 2026-12-15 06:13Z)
    # One editable schedule per athlete (team > athlete folders). Claude writes the first version from the athlete's
    # newest AI report; the coach edits it in the calendar or asks the side chat, whose answers are checked change lists.
    from . import schedule as schedule_mod

    def _newest_ai(db, athlete_id):
        row = db.execute("SELECT id, created_at, title FROM atlas_reports WHERE athlete_id=? AND pipeline_id='P10' "
                         'ORDER BY created_at DESC', (athlete_id,)).fetchall()
        for r in row:
            if (report_dir(r['id']) / 'evidence.json').is_file():
                return dict(r)
        return None

    def _sched_row(db, athlete_id):
        row = db.execute('SELECT * FROM atlas_schedules WHERE athlete_id=?', (athlete_id,)).fetchone()
        return dict(row) if row else {'athlete_id': athlete_id, 'title': '', 'events': '[]', 'status': 'none', 'error': None,
                                      'report_id': None, 'report_created_at': None, 'chat': '[]', 'history': '[]',
                                      'model': None, 'updated_at': None}

    def _sched_save(db, row):
        db.execute('INSERT INTO atlas_schedules(athlete_id,title,events,status,error,report_id,report_created_at,chat,history,model,updated_at) '
                   'VALUES(:athlete_id,:title,:events,:status,:error,:report_id,:report_created_at,:chat,:history,:model,:updated_at) '
                   'ON CONFLICT(athlete_id) DO UPDATE SET title=excluded.title, events=excluded.events, status=excluded.status, '
                   'error=excluded.error, report_id=excluded.report_id, report_created_at=excluded.report_created_at, '
                   'chat=excluded.chat, history=excluded.history, model=excluded.model, updated_at=excluded.updated_at',
                   {**row, 'updated_at': base.now()})

    def _push_history(row):
        hist = json.loads(row['history'] or '[]')
        hist.append({'title': row.get('title') or '', 'events': json.loads(row['events'] or '[]'), 'at': base.now()})
        return json.dumps(hist[-schedule_mod.MAX_HISTORY:])

    def _sched_out(db, athlete_id):
        return schedule_mod.out(_sched_row(db, athlete_id), _newest_ai(db, athlete_id))

    def _sched_context(athlete_id):
        ai_stop_now(athlete_id)
        with database() as db:
            ai = _newest_ai(db, athlete_id)
        if not ai:
            return None, '', None
        package, report_md = _chat_context(ai['id'])
        return package, report_md, ai

    def _sched_fail(athlete_id, exc):
        msg = str(exc) if isinstance(exc, (ai_analysis.AIRequestFailed, ai_analysis.AINotConfigured)) else f'{type(exc).__name__}: {exc}'
        with LOCK, database() as db:
            row = _sched_row(db, athlete_id)
            chat = json.loads(row['chat'])
            if chat and chat[-1]['role'] == 'user' and chat[-1].get('pending'):
                chat = chat[:-1]                 # the unanswered message can be sent again
            _sched_save(db, {**row, 'status': 'failed', 'error': msg[:500], 'chat': json.dumps(chat)})

    def _sched_generate(athlete_id, start, weeks):
        try:
            package, report_md, ai = _sched_context(athlete_id)
            ans = ai_analysis.call_anthropic_json(schedule_mod.system_blocks(package, report_md),
                                                  schedule_mod.generate_messages(start, weeks),
                                                  schedule_mod.GENERATE_SCHEMA, max_tokens=64000)
            plan = schedule_mod.from_generated(ans['data'], start, weeks)
            with LOCK, database() as db:
                row = _sched_row(db, athlete_id)
                hist = _push_history(row) if json.loads(row['events']) else row['history']
                chat = json.loads(row['chat']) + [{'role': 'assistant', 'reply': plan['reply'], 'options': plan['options'],
                                                   'changes': {'added': len(plan['events']), 'updated': 0, 'deleted': 0, 'skipped': 0, 'generated': True},
                                                   'at': base.now()}]
                _sched_save(db, {**row, 'title': plan['title'], 'events': json.dumps(plan['events']), 'status': 'ready', 'error': None,
                                 'report_id': ai['id'] if ai else None, 'report_created_at': ai['created_at'] if ai else None,
                                 'chat': json.dumps(chat), 'history': hist, 'model': ans['model']})
        except Exception as exc:
            _sched_fail(athlete_id, exc)

    def _sched_chat(athlete_id, message, today):
        try:
            package, report_md, ai = _sched_context(athlete_id)
            with database() as db:
                row = _sched_row(db, athlete_id)
            events = json.loads(row['events'])
            earlier = [t for t in json.loads(row['chat']) if not t.get('pending')]
            ans = ai_analysis.call_anthropic_json(schedule_mod.system_blocks(package, report_md),
                                                  schedule_mod.edit_messages(earlier, events, today, message),
                                                  schedule_mod.EDIT_SCHEMA, max_tokens=64000)
            data = ans['data']
            with LOCK, database() as db:
                row = _sched_row(db, athlete_id)
                current = json.loads(row['events'])           # the coach may have edited meanwhile: apply to the latest
                new, counts = schedule_mod.apply_changes(current, data.get('changes') or [])
                chat = [{k: v for k, v in t.items() if k != 'pending'} for t in json.loads(row['chat'])]
                chat.append({'role': 'assistant', 'reply': schedule_mod._text(data.get('reply'), 4000), 'changes': counts,
                             'options': schedule_mod.clean_options(data.get('options')), 'at': base.now()})
                changed = counts['added'] + counts['updated'] + counts['deleted']
                _sched_save(db, {**row, 'events': json.dumps(new), 'status': 'ready', 'error': None, 'chat': json.dumps(chat),
                                 'history': _push_history(row) if changed else row['history'], 'model': ans['model']})
        except Exception as exc:
            _sched_fail(athlete_id, exc)

    def _parse_day(v, default):
        try:
            return _dt.date.fromisoformat(v) if v else default
        except ValueError:
            raise HTTPException(422, 'Dates are YYYY-MM-DD.')

    @router.get('/schedules')
    def list_schedules():
        """Every athlete's schedule (for the team calendar and the folder tree)."""
        with database() as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM atlas_schedules')]
            newest = {r['athlete_id']: {'id': r['id'], 'created_at': r['created_at']} for r in db.execute(
                "SELECT athlete_id, id, MAX(created_at) AS created_at FROM atlas_reports WHERE pipeline_id='P10' GROUP BY athlete_id")}
        out = {}
        for r in rows:
            o = schedule_mod.out(r, newest.get(r['athlete_id']))
            out[r['athlete_id']] = {k: o[k] for k in ('status', 'title', 'events', 'summary', 'updated_at', 'newer_ai_report', 'report_id')}
        return {'version': schedule_mod.SCHEDULE_VERSION, 'categories': schedule_mod.CATEGORIES, 'schedules': out,
                'ai_reports': {k: v['id'] for k, v in newest.items()}}

    @router.get('/schedules/{athlete_id}')
    def get_schedule(athlete_id: str):
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            return _sched_out(db, athlete_id)

    @router.post('/schedules/{athlete_id}/generate', status_code=202)
    def generate_schedule(athlete_id: str, body: ScheduleGenerate):
        """Claude writes (or rewrites) the recommended schedule from the athlete's newest AI report."""
        if not ai_analysis.is_configured():
            raise HTTPException(503, 'The AI backend is not configured.')
        start = _parse_day(body.start, _dt.date.today())
        with LOCK, database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            ai_stop(db, athlete_id)
            row = _sched_row(db, athlete_id)
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still working on this schedule.')
            _sched_save(db, {**row, 'status': 'thinking', 'error': None})
            res = _sched_out(db, athlete_id)
        ai_workers.submit(_sched_generate, athlete_id, start, body.weeks)
        return res

    @router.put('/schedules/{athlete_id}')
    def save_schedule(athlete_id: str, body: ScheduleEvents):
        """The coach's own edits in the calendar (whole list). The previous version is kept for Undo."""
        events = schedule_mod.clean_events(body.events)
        with LOCK, database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            row = _sched_row(db, athlete_id)
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is changing this schedule right now. Wait for the answer, then edit.')
            _sched_save(db, {**row, 'title': body.title if body.title is not None else row['title'], 'events': json.dumps(events),
                             'status': 'ready' if row['status'] in ('none', 'failed') else row['status'], 'error': None,
                             'history': _push_history(row)})
            return _sched_out(db, athlete_id)

    @router.post('/schedules/{athlete_id}/undo')
    def undo_schedule(athlete_id: str):
        with LOCK, database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            row = _sched_row(db, athlete_id)
            hist = json.loads(row['history'])
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is changing this schedule right now.')
            if not hist:
                raise HTTPException(409, 'Nothing to undo.')
            prev = hist.pop()
            _sched_save(db, {**row, 'title': prev['title'], 'events': json.dumps(prev['events']), 'history': json.dumps(hist)})
            return _sched_out(db, athlete_id)

    @router.post('/schedules/{athlete_id}/chat', status_code=202)
    def schedule_chat(athlete_id: str, body: ScheduleChat):
        if not ai_analysis.is_configured():
            raise HTTPException(503, 'The AI backend is not configured.')
        text = body.message.strip()
        if not text:
            raise HTTPException(422, 'Type a message or pick a steering prompt.')
        with LOCK, database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            ai_stop(db, athlete_id)
            row = _sched_row(db, athlete_id)
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still answering the last message.')
            chat = json.loads(row['chat']) + [{'role': 'user', 'text': text, 'at': base.now(), 'pending': True}]
            _sched_save(db, {**row, 'status': 'thinking', 'error': None, 'chat': json.dumps(chat)})
            res = _sched_out(db, athlete_id)
        ai_workers.submit(_sched_chat, athlete_id, text, body.today or _dt.date.today().isoformat())
        return res

    @router.delete('/schedules/{athlete_id}/chat')
    def clear_schedule_chat(athlete_id: str):
        with LOCK, database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            row = _sched_row(db, athlete_id)
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still answering.')
            _sched_save(db, {**row, 'chat': '[]'})
            return _sched_out(db, athlete_id)

    @router.delete('/schedules/{athlete_id}')
    def delete_schedule(athlete_id: str):
        with LOCK, database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            if _sched_row(db, athlete_id)['status'] == 'thinking':
                raise HTTPException(409, 'Claude is working on this schedule.')
            db.execute('DELETE FROM atlas_schedules WHERE athlete_id=?', (athlete_id,))
        return {'deleted': True}


    # ------------------------------------------------------------------ P06 emailed check-in (owner 2026-12-05 23:31Z)
    # The coach sends a one-off link; the athlete answers without an account; the answers are filed as the baseline
    # or testing session the coach chose. Links are random (256 bit), expire, and work once.
    import datetime as _dt
    import secrets
    from . import mailer
    email_re = re.compile(r'^[^@\s<>,;"\']{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*\.[A-Za-z]{2,24}$')
    send_limit_per_hour, open_limit_per_athlete = 30, 10
    page_headers = {'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                    'Referrer-Policy': 'no-referrer', 'X-Robots-Tag': 'noindex, nofollow', 'Cache-Control': 'no-store',
                    'X-Content-Type-Options': 'nosniff'}

    def _utc():
        return _dt.datetime.now(_dt.timezone.utc)

    def _link(token, request=None):
        root = mailer.config()['base_url'] or (str(request.base_url).rstrip('/') if request is not None else '')
        return f'{root}/checkin/{token}'

    def _checkin_out(r, request=None):
        r = dict(r)
        status = 'expired' if r['status'] == 'sent' and r['expires_at'] < _utc().isoformat() else r['status']
        return {'id': r['id'], 'athlete_id': r['athlete_id'], 'pipeline_id': r['pipeline_id'], 'module_id': r['module_id'],
                'role': r['role'], 'protocol': r['protocol'], 'email': r['email'], 'created_at': r['created_at'],
                'expires_at': r['expires_at'], 'status': status, 'delivery': json.loads(r['delivery'] or '{}'),
                'answered_at': r['answered_at'], 'shelf_id': r['shelf_id'], 'note': r['note'], 'job_id': r.get('job_id'),
                'link': _link(r['token'], request) if status == 'sent' else None}

    def _deliver(row, request):
        with database() as db:
            name = (db.execute('SELECT name FROM athletes WHERE id=?', (row['athlete_id'],)).fetchone() or {'name': ''})['name']
        msg = mailer.compose(row['email'], _link(row['token'], request), row['role'], row['expires_at'][:16].replace('T', ' '), name)
        got = {**mailer.send(msg), 'at': base.now()}
        with LOCK, database() as db:
            db.execute('UPDATE atlas_checkin_requests SET delivery=? WHERE id=?', (json.dumps(got), row['id']))
        return got

    # ------------------------------------------------------------------ P07 food table (USDA FoodData Central)
    @router.get('/foods')
    def food_search(q: str = Query('', max_length=120), limit: int = Query(25, ge=1, le=50)):
        return {'foods': foods.search(q, limit), 'table': foods.status()}

    @router.get('/foods/status')
    def food_status():
        return foods.status()

    @router.get('/foods/{fdc_id}')
    def food_detail(fdc_id: str):
        f = foods.get(fdc_id)
        if f is None:
            raise HTTPException(404, 'Food not found in the table.')
        return f

    # ------------------------------------------------------------------ P08 places and today's weather
    @router.get('/places')
    def place_search(q: str = Query('', max_length=80), limit: int = Query(15, ge=1, le=30)):
        return {'places': places.search(q, limit), 'table': places.status()}

    @router.get('/places/status')
    def place_status():
        return places.status()

    @router.get('/weather/at')
    def weather_at(place_id: str = Query(..., max_length=20), date: str = Query(..., max_length=10),
                   time: str = Query('12:00', max_length=5)):
        """Weather for a past or upcoming session: local date and time at the place."""
        try:
            return environment.weather_at(place_id, date, time)
        except adapter_base.AdapterInputError as exc:
            raise HTTPException(502 if 'reached' in str(exc) else 400, str(exc))

    @router.get('/weather/stations/status')
    def weather_station_status():
        return stations.status()

    @router.get('/checkins/mail-status')
    def checkin_mail_status():
        return {**mailer.status(), 'questionnaire': checkin.questionnaire()}

    @router.post('/checkins', status_code=201)
    def send_checkin(body: CheckinBody, request: Request):
        email = body.email.strip()
        if not email_re.fullmatch(email):
            raise HTTPException(422, 'Type one valid email address, like name@example.com.')
        now = _utc()
        with LOCK, database() as db:
            must(db, 'athletes', body.athlete_id, 'Athlete')
            hour_ago = (now - _dt.timedelta(hours=1)).isoformat()
            if db.execute('SELECT COUNT(*) FROM atlas_checkin_requests WHERE created_at>?', (hour_ago,)).fetchone()[0] >= send_limit_per_hour:
                raise HTTPException(429, f'At most {send_limit_per_hour} check-ins can be sent per hour. Try again later.')
            n_open = db.execute("SELECT COUNT(*) FROM atlas_checkin_requests WHERE athlete_id=? AND status='sent' AND expires_at>?",
                                (body.athlete_id, now.isoformat())).fetchone()[0]
            if n_open >= open_limit_per_athlete:
                raise HTTPException(429, f'This athlete already has {n_open} unanswered check-ins. Cancel some first.')
            row = {'id': str(uuid4()), 'token': secrets.token_urlsafe(32), 'job_id': None, 'athlete_id': body.athlete_id, 'pipeline_id': 'P06',
                   'module_id': 'checkin', 'role': body.role, 'protocol': checkin.ADAPTER.default_params['protocol'],
                   'email': email, 'created_at': now.isoformat(), 'expires_at': (now + _dt.timedelta(days=body.days_valid)).isoformat(),
                   'status': 'sent', 'delivery': None, 'answered_at': None, 'shelf_id': None, 'note': None}
            db.execute(f'INSERT INTO atlas_checkin_requests({",".join(row)}) VALUES({",".join("?" * len(row))})', tuple(row.values()))
        row['delivery'] = json.dumps(_deliver(row, request))
        return {**_checkin_out(row, request), 'mail': mailer.status()}

    @router.get('/checkins')
    def list_checkins(request: Request, athlete_id: str | None = None, module_id: str = 'checkin'):
        q, args = 'SELECT * FROM atlas_checkin_requests WHERE module_id=?', [module_id]
        if athlete_id:
            q, args = q + ' AND athlete_id=?', args + [athlete_id]
        with database() as db:
            rows = [_checkin_out(r, request) for r in db.execute(q + ' ORDER BY created_at DESC LIMIT 500', args)]
        return {'checkins': rows, 'mail': mailer.status()}

    def _open_request(db, request_id):
        row = must(db, 'atlas_checkin_requests', request_id, 'Check-in')
        if _checkin_out(row)['status'] != 'sent':
            raise HTTPException(409, f'This check-in is {_checkin_out(row)["status"]}.')
        return row

    @router.post('/checkins/{request_id}/resend')
    def resend_checkin(request_id: str, request: Request):
        with database() as db:
            row = _open_request(db, request_id)
        _deliver(row, request)
        with database() as db:
            return _checkin_out(must(db, 'atlas_checkin_requests', request_id, 'Check-in'), request)

    @router.delete('/checkins/{request_id}')
    def cancel_checkin(request_id: str):
        with LOCK, database() as db:
            _open_request(db, request_id)
            db.execute("UPDATE atlas_checkin_requests SET status='cancelled', note='Cancelled by the coach.' WHERE id=?", (request_id,))
        return {'id': request_id, 'status': 'cancelled'}

    @router.get('/checkins/{request_id}/response')
    def checkin_response(request_id: str):
        with database() as db:
            row = must(db, 'atlas_checkin_requests', request_id, 'Check-in')
            if row['status'] != 'answered' or not row['shelf_id'] or not db.execute('SELECT 1 FROM atlas_shelves WHERE id=?', (row['shelf_id'],)).fetchone():
                raise HTTPException(404, 'No answers filed for this check-in (not answered yet, or the shelf was deleted).')
            files = shelf_files(db, row['shelf_id'])
        entry = json.loads((shelf_dir(row['shelf_id']) / files[0]['name']).read_text(encoding='utf-8'))
        return {'request': _checkin_out(row), 'entry': entry, 'scores': checkin.scores(entry['answers']),
                'questionnaire': checkin.questionnaire()}

    def _page(html, code=200):
        return HTMLResponse(html, status_code=code, headers=page_headers)

    def _token_row(token):
        if not re.fullmatch(r'[A-Za-z0-9_-]{20,64}', token or ''):
            return None
        with database() as db:
            row = db.execute('SELECT * FROM atlas_checkin_requests WHERE token=?', (token,)).fetchone()
            if row is None:
                return None
            row = dict(row)
            row['athlete_name'] = (db.execute('SELECT name FROM athletes WHERE id=?', (row['athlete_id'],)).fetchone() or {'name': ''})['name']
        return row

    def _closed_page(row):
        state = 'unknown' if row is None else _checkin_out(row)['status']
        return _page(checkin_page.closed(state), 404 if state == 'unknown' else 410)

    @app.get('/checkin/{token}', include_in_schema=False)
    def checkin_form(token: str):
        row = _token_row(token)
        if row is None or _checkin_out(row)['status'] != 'sent':
            return _closed_page(row)
        return _page(checkin_page.form(row['athlete_name'], row['expires_at']))

    @app.post('/checkin/{token}', include_in_schema=False)
    async def checkin_submit(token: str, request: Request):
        row = _token_row(token)
        if row is None or _checkin_out(row)['status'] != 'sent':
            return _closed_page(row)
        form = await request.form()
        answers = {k: form.get(k) for k in checkin.ALL_SCALED}
        texts = {q: str(form.get(q) or '')[:checkin.OPEN_MAX + 10] for q, _, _ in checkin.OPEN_QUESTIONS}
        try:
            answers, texts = checkin.clean_answers(answers, texts)
        except adapter_base.AdapterInputError as exc:
            kept = {k: form.get(k) for k in checkin.ALL_SCALED}
            return _page(checkin_page.form(row['athlete_name'], row['expires_at'], error=str(exc), kept={**kept, **texts}), 422)
        with LOCK, database() as db:   # claim the link first: a double submit files one session only
            claimed = db.execute("UPDATE atlas_checkin_requests SET status='filing' WHERE id=? AND status='sent'", (row['id'],)).rowcount
        if not claimed:
            return _closed_page(_token_row(token))
        now = _utc()
        day = now.date().isoformat()
        entry = {'atlas_entry': 'p06.checkin/1', 'form': checkin.FORM_VERSION, 'date': day, 'submitted_at': now.isoformat(),
                 'request_id': row['id'], 'answers': answers, 'open': texts, 'synthetic': False}
        sid = None
        try:
            with LOCK, database() as db:
                n = db.execute('SELECT COUNT(*) FROM atlas_shelves WHERE athlete_id=? AND module_id=? AND role=?',
                               (row['athlete_id'], 'checkin', row['role'])).fetchone()[0]
                sid = str(uuid4())
                db.execute('INSERT INTO atlas_shelves(id,athlete_id,pipeline_id,module_id,role,protocol,label,measurement_date,created_at) '
                           'VALUES(?,?,?,?,?,?,?,?,?)', (sid, row['athlete_id'], 'P06', 'checkin', row['role'], row['protocol'],
                                                        f'Check-in {day} ({row["role"]} {n + 1})', day, base.now()))
                shelf_dir(sid).mkdir(parents=True, exist_ok=True)
                shelf = must(db, 'atlas_shelves', sid, 'Shelf')
            _accept_files(shelf, [(f'checkin_{day.replace("-", "")}.json', json.dumps(entry, indent=1).encode())], 'checkin-email', None)
            note = job_id = None
            if row['role'] == 'testing':
                try:
                    job_id = create_job(JobBody(mode='athlete', target_id=row['athlete_id'], pipeline_id='P06', module_id='checkin'), Response())['id']
                    note = 'Compared with the baselines automatically.'
                except HTTPException as exc:
                    note = 'Filed; not compared yet: it needs at least 2 answered baseline check-ins.' if exc.status_code == 422 else f'Filed; comparison did not start ({exc.status_code}).'
            with LOCK, database() as db:
                db.execute("UPDATE atlas_checkin_requests SET status='answered', answered_at=?, shelf_id=?, note=?, job_id=? WHERE id=?",
                           (now.isoformat(), sid, note, job_id, row['id']))
        except Exception:
            with LOCK, database() as db:
                db.execute("UPDATE atlas_checkin_requests SET status='sent' WHERE id=?", (row['id'],))
                if sid:
                    db.execute('DELETE FROM atlas_files WHERE shelf_id=?', (sid,))
                    db.execute('DELETE FROM atlas_shelves WHERE id=?', (sid,))
            shutil.rmtree(shelf_dir(sid), ignore_errors=True) if sid else None
            return _page(checkin_page.closed('error'), 500)
        return _page(checkin_page.thanks())


    def _drop_connector_shelf(shelf_id):
        with LOCK, database() as db:
            _drop_shelves(db, [shelf_id])
        shutil.rmtree(shelf_dir(shelf_id), ignore_errors=True)

    # ---- filing without a browser (autofile.py): the same checks as the coach's own upload and Run
    def _part_shelves(aid, pid, mid):
        with database() as db:
            return [{**dict(r), 'status': shelf_status(db, dict(r))[0]} for r in db.execute(
                'SELECT * FROM atlas_shelves WHERE athlete_id=? AND pipeline_id=? AND module_id=? ORDER BY created_at', (aid, pid, mid))]

    def _upload_limit(pid, mid):
        return (getattr(adapters.get(pid, mid), 'max_upload_mb', None) or MAX_UPLOAD_BYTES // (1024 * 1024)) * 1024 * 1024

    def _file_shelf(aid, pid, mid, role, protocol, label, day, files, provenance=None, made=lambda sid: None):
        """One session with its files, or nothing at all. -> (shelf id, what is still missing or None)"""
        ad = adapters.get(pid, mid)
        limit = _upload_limit(pid, mid)
        shelf = add_shelf(ShelfBody(athlete_id=aid, pipeline_id=pid, module_id=mid, role=role, protocol=protocol, label=label, measurement_date=day))
        try:
            made(shelf['id'])
            payload = []
            for name, data in files:
                name = _safe_name(re.sub(r'[^A-Za-z0-9 _.()+-]+', '_', name)[-200:], shelf)
                if len(data) > limit:
                    raise HTTPException(413, f'{name} is larger than {limit // (1024 * 1024)} MB.')
                payload.append((name, data))
            got = _accept_files(shelf, payload, 'downloads', provenance or _entry_source(payload))
        except BaseException:
            _drop_connector_shelf(shelf['id'])
            raise
        return shelf['id'], (f'Still needs {"; ".join(got["shelf"]["missing"])}.' if got['shelf']['missing'] else None)

    def _add_recording(aid, role, files):
        """An EEG recording into the P02 library, through its own upload."""
        import asyncio
        opened = [open(path, 'rb') for _, path in files]
        try:
            ups = [UploadFile(file=fh, filename=re.sub(r'[/\\\x00]', '_', name).strip()) for fh, (name, _) in zip(opened, files)]
            with ThreadPoolExecutor(max_workers=1) as one:                      # its own thread: this may be called inside a running event loop
                return one.submit(asyncio.run, base.upload_recording(aid, role, ups)).result()['id']
        finally:
            for fh in opened:
                fh.close()

    def _refusal(exc):
        d = exc.detail
        return ' '.join(d.get('reasons') or [d.get('message') or '']) if isinstance(d, dict) else str(d)

    def _run_part(aid, pid, mid, shelf_id, mode):
        """Run one part with its default settings. -> None, or why it cannot run yet"""
        body = JobBody(mode=mode, target_id=shelf_id if mode == 'single' else aid, pipeline_id=pid, module_id=mid, test_shelf_id=None if mode == 'single' else shelf_id)
        try:
            create_job(body, Response())
        except HTTPException as exc:
            return _refusal(exc)

    def _run_eeg(aid, rid):
        try:
            base.create_job(base.JobRequest(mode='athlete', target_id=aid, test_recording_id=rid))
        except HTTPException as exc:
            return _refusal(exc)

    from types import SimpleNamespace
    from .connectors import routes as connector_routes
    connector_routes.install(app, router, SimpleNamespace(
        database=database, LOCK=LOCK, must=must, now=base.now, data_root=ROOT,
        shelf_dir=shelf_dir, report_dir=report_dir, accept_files=_accept_files, drop_shelf=_drop_connector_shelf,
        held=age_gate.held, adapter=adapters.get, busy=_athlete_busy, shelves=_part_shelves, file_shelf=_file_shelf, upload_limit=_upload_limit, drop_shelf_checked=delete_shelf,
        add_recording=_add_recording, drop_recording=lambda rid: base.delete_recording(rid), run_part=_run_part, run_eeg=_run_eeg,
        health=lambda: health_ns))                          # Health Flo part of the athlete form (installed below)

    # ------------------------------------------------------------------ 3D brain in the EEG workspace (owner 2026-12-13)
    from . import brain3d_routes

    def _latest_reports(db, athlete_id):
        """For the 3D brain: the athlete's latest P02 EEG report per Test Type (sleep, oddball, motor, unspecified) and
        latest P05 sleep study, a comparison before a single-file report, with their rows."""
        best = {}
        for r in all_reports(db, athlete_id=athlete_id, include_references=False):
            if (r['pipeline_id'], r['module_id']) not in (('P02', 'eeg'), ('P05', 'sleep_study')):
                continue
            k = (r['pipeline_id'], r['module_id'])
            if r['pipeline_id'] == 'P02' and r['module_id'] == 'eeg':
                k += (str(r.get('submodule') or 'unspecified').lower(),)   # one per EEG test (3D brains by test)
            cur = best.get(k)
            if cur is None or (cur['role'] != 'comparison' and r['role'] == 'comparison'):
                best[k] = r
        out = []
        for r in best.values():
            try:
                rows = report_evidence_rows(db, r)
            except (OSError, ValueError, HTTPException):
                rows = []
            out.append({**r, 'evidence': rows})
        return out

    def _eeg_source(report_id):
        """For the 3D brain timeline: one P02 comparison's folder, test, its reports and the athlete's stored files."""
        with database() as db:
            r = next((x for x in _eeg_reports(db) if x['report_id'] == report_id and x['role'] == 'comparison'), None)
            if r is None:
                raise HTTPException(404, 'EEG comparison not found.')
            row = db.execute('SELECT result FROM jobs WHERE id=?', (r['job_id'],)).fetchone()
            recs = [dict(x) for x in db.execute('SELECT * FROM recordings WHERE athlete_id=?', (r['athlete_id'],))]
        result = json.loads(row['result']) if row and row['result'] else {}
        if result.get('mode') == 'team':
            result = next((m.get('result') or {} for m in result.get('members') or [] if m.get('athlete_id') == r['athlete_id']), {})
        items = result.get('individual') or []
        tests = [i['result'] for i in items if i.get('classification') == 'testing' and isinstance(i.get('result'), dict)]
        bases = [i['result'] for i in items if i.get('classification') == 'baseline' and isinstance(i.get('result'), dict)]
        if not tests:
            raise HTTPException(409, 'This comparison has no testing recording report.')
        job_dir = (base.REPORTS / r['job_id'] / (r.get('_folder') or '')).resolve()
        if not job_dir.is_relative_to(base.REPORTS.resolve()):
            raise HTTPException(400, 'Unsafe report folder.')
        files = []
        for rec in recs:
            try:
                folder = base.recording_path(rec)
            except ValueError:
                continue
            if rec.get('source_name'):
                files.append(folder / rec['source_name'])
        return {'job_dir': job_dir, 'task': (r.get('submodule') or 'unspecified').lower(), 'test_report': tests[-1],
                'base_reports': bases, 'candidates': files}

    def _report_with_rows(report_id):
        """For the 3D brain inside the report window: one report (any revision or run) with its evidence rows."""
        with database() as db:
            r = _find_report(db, report_id)
            try:
                rows = report_evidence_rows(db, r)
            except (OSError, ValueError, HTTPException):
                rows = []
        return {**r, 'evidence': rows}

    def _body_reports(db, athlete_id):
        """For the 3D Body tab (owner 2026-12-14): every active report of the athlete (one per test file and module,
        references left out so nothing is drawn twice), with its evidence rows."""
        out = []
        for r in all_reports(db, athlete_id=athlete_id, include_references=False):
            try:
                rows = report_evidence_rows(db, r)
            except (OSError, ValueError, HTTPException):
                rows = []
            out.append({**r, 'evidence': rows})
        return out

    @router.get('/viz/athletes/{athlete_id}')
    def viz_athlete(athlete_id: str):
        """Athlete Visualization Buddy (owner 2026-12-15 20:00Z): every pipeline's sessions over time, the athlete's
        direction and a plain interpretation per measure and pipeline (backend/atlas/viz.py). Values are the stored
        evidence rows and baseline snapshots; nothing is recalculated."""
        with database() as db:
            a = must(db, 'athletes', athlete_id, 'Athlete')
            t = must(db, 'teams', a['team_id'], 'Team')
            shelves = {row['id']: dict(row) for row in db.execute(
                'SELECT id, label, measurement_date FROM atlas_shelves WHERE athlete_id=?', (athlete_id,))}
            reports = []
            for r in _body_reports(db, athlete_id):
                prog = (report_graphs_and_progression(db, r, r['evidence'], shelves, limit=100000)['progression']
                        if r.get('role') == 'comparison' else [])
                reports.append({**r, 'progression': prog})
        out = viz.build(reports)
        return {'athlete': {'id': a['id'], 'name': a['name']}, 'team': {'id': t['id'], 'name': t['name']}, **out,
                'note': ('Research and coaching use only, not a diagnosis. Every number comes from the athlete\'s own '
                         'pipeline reports and personal baselines. Flags are the pipelines\' own ±3 SD rule. "Flagged '
                         'together" means "may be related to", never a cause.')}

    # Health Flo (owner 2026-12-15): the health portal; numbers from the P01 biomarkers pipeline (backend/atlas/health.py)
    from . import health_routes
    health_ns = health_routes.install(router, SimpleNamespace(
        database=database, must=must, root=ROOT, shelf_files=shelf_files, shelf_dir=shelf_dir,
        analyze_generic=_analyze_generic, body_reports=_body_reports, ai_stop=ai_stop))

    brain3d_routes.install(router, SimpleNamespace(
        database=database, must=must, root=ROOT, latest_reports=_latest_reports, eeg_source=_eeg_source,
        report=_report_with_rows, body_reports=_body_reports, ai_stop=ai_stop,
        ai_reports=lambda db, aid: [r for r in _body_reports(db, aid) if not no_ai_source(db, r['report_id'])]))

    # ANAT-002 / ANAT-004 additions to the 3D Analysis Buddy (owner 2026-12-19): OFF unless ATLAS_ANAT004=1 (anat_routes.py)
    from . import anat_routes
    anat_routes.install(router, SimpleNamespace(database=database, must=must, body_reports=_body_reports, root=ROOT,
        submit_job=lambda sid, params: create_job(JobBody(mode='single', target_id=sid, pipeline_id='P07', module_id='ct_scan',
                                                          params=params), Response())))

    # Digital twin (owner 2026-12-21 21:11Z): OFF unless ATLAS_TWIN=1 (twin_routes.py). Read-only over P03/P11 recordings.
    from . import twin_routes
    twin_routes.install(router, SimpleNamespace(database=database, must=must, shelf_dir=shelf_dir, shelf_files=shelf_files))

    # ------------------------------------------------------------------ coach-made Atlas versions + Reports chatbot
    # (owner 2026-12-12 22:02Z): same app, same pipelines and data; only the statistics inside the pipelines differ.
    from . import reports_chat
    from .render import esc as _esc

    def _version(db, version_id):
        if not version_id or version_id == versions.STANDARD_ID:
            return None
        row = must(db, 'atlas_versions', version_id, 'Version')
        return {'id': row['id'], 'name': row['name'], 'settings': json.loads(row['settings'])}

    def _version_out(row):
        settings = json.loads(row['settings'])
        return {'id': row['id'], 'name': row['name'], 'description': row['description'] or '', 'settings': settings,
                'summary': versions.summary(settings), 'on': steering.active(settings),
                'created_at': row['created_at'], 'updated_at': row['updated_at']}

    def _version_banner(html, version, pipeline_id=None, module_id=None, rows=(), series=None, higher=None):
        if not version:
            return html
        lines = ''.join(f'<li>{_esc(x)}</li>' for x in versions.summary(version['settings']))
        banner = (f'<div class="card" style="border-color:#6c7bd9"><strong>Atlas version: {_esc(version["name"])}.</strong> '
                  'Same pipelines and data as the Standard Atlas; only these statistics differ:'
                  f'<ul>{lines}</ul></div>')
        # the coach's added graphs and numbers (plain steering, owner 2026-12-13), computed by the engine from this
        # report's own rows and sessions
        banner += steering.render(version['settings'], pipeline_id or '', module_id or '', [dict(r) for r in rows],
                                  series or {}, higher)
        i = html.find('<h1')
        return html[:i] + banner + html[i:] if i >= 0 else banner + html

    def _metric_index():
        out = []
        for ad in adapters.ADAPTERS.values():
            for m in getattr(ad, 'metrics', None) or []:
                out.append({'name': f'{ad.pipeline_id}/{ad.module_id}/{m.metric_id}', 'label': m.label, 'unit': m.unit,
                            'log_by_default': m.transform == 'log', 'percent_ok': m.pct_meaningful})
        for m in hrv.METRICS:
            out.append({'name': f'P01/hrv/{m.metric_id}', 'label': m.label, 'unit': m.unit,
                        'log_by_default': m.transform == 'log', 'percent_ok': m.pct_meaningful})
        return out

    def _known_metrics():
        return {m['name'] for m in _metric_index()}

    def _check_settings(db, settings):
        try:
            clean, problems = versions.validate(settings, None)
        except versions.VersionError as exc:
            raise HTTPException(422, {'message': str(exc), 'problems': [str(exc)]})
        known = _known_metrics()
        problems += [f'metrics: "{n}" is not a metric the Atlas computes.' for n in (clean.get('metrics') or {})
                     if n not in known and '/biomarkers/' not in n]
        if problems:
            raise HTTPException(422, {'message': 'The Atlas cannot run some of these settings.', 'problems': problems})
        return clean

    def _subject(db, athlete_id=None, team_id=None):
        """The stats chat reads one athlete or a whole team (owner 2026-12-12 23:20Z: every team with all its athletes
        carries over into every conversation). -> (label, [athlete rows])."""
        if team_id:
            team = must(db, 'teams', team_id, 'Team')
            aths = [dict(r) for r in db.execute('SELECT * FROM athletes WHERE team_id=? ORDER BY name COLLATE NOCASE', (team_id,))]
            return f'team {team["name"]} ({len(aths)} athletes)', aths
        if not athlete_id:
            raise HTTPException(422, 'Choose an athlete or a team.')
        a = must(db, 'athletes', athlete_id, 'Athlete')
        return a['name'], [dict(a)]

    def _version_rows(db, athlete_id, settings, for_ai=False):
        """Every comparison of the athlete's Standard reports, recomputed with a version's settings from the stored
        baseline snapshots (the engine itself, no AI). Standard settings ({}) give back the stored numbers."""
        out = []
        for r in all_reports(db, athlete_id=athlete_id, include_references=False):
            if r['role'] != 'comparison' or r['pipeline_id'] in ('P02', 'P10') or r.get('source') == 'neurobuddy':
                continue
            if for_ai and no_ai_source(db, r['report_id']):
                continue
            path = report_dir(r['report_id']) / 'evidence.json'
            if not path.is_file():
                continue
            ev = json.loads(path.read_text(encoding='utf-8'))
            snaps = {b['metric_id']: b for b in ev.get('baselines') or []}
            thr = (ev.get('params') or {}).get('threshold_sd', 3.0)
            ad = adapters.get(r['pipeline_id'], r['module_id'])
            cfgs = {m.metric_id: m for m in ((getattr(ad, 'metrics', None) or []) if ad else hrv.METRICS)}
            for row in ev.get('evidence') or []:
                mid = row['metric_id']
                snap = snaps.get(mid)
                cfg = cfgs.get(mid) or baseline.MetricConfig(mid, row.get('label') or mid, row.get('unit') or '',
                                                              transform=(snap or {}).get('transform'))
                cfg = dataclasses.replace(cfg, threshold_sd=thr)
                vcfg = versions.apply(cfg, settings, r['pipeline_id'], r['module_id'])
                item = {'pipeline_id': r['pipeline_id'], 'module_id': r['module_id'], 'metric': f'{r["pipeline_id"]}/{r["module_id"]}/{mid}',
                        'label': row.get('label'), 'unit': row.get('unit'), 'date': row.get('date'), 'value': row.get('value'),
                        'synthetic': bool(row.get('synthetic')), 'report': r['title'],
                        'standard': {k: row.get(k) for k in ('baseline', 'baseline_low', 'baseline_high', 'baseline_n', 'z', 'delta_pct', 'flag')}}
                if vcfg is None:
                    item['version'] = {'flag': 'hidden'}
                elif snap is None or not settings:
                    item['version'] = dict(item['standard'])
                else:
                    snap2 = baseline.fit(vcfg, list(zip(snap.get('input_ids') or [], snap.get('values') or [],
                                                        ['valid'] * len(snap.get('values') or []))))
                    c = baseline.compare(vcfg, row.get('value'), row.get('quality') or 'valid', snap2)
                    if row.get('flag') == 'descriptive' or cfg.descriptive:
                        c['flag'] = 'descriptive'
                    item['version'] = {'baseline': c['baseline'], 'baseline_low': c['baseline_low'],
                                       'baseline_high': c['baseline_high'], 'baseline_n': c['baseline_n'],
                                       'z': c['z'], 'delta_pct': c['delta_pct'], 'flag': c['flag'],
                                       'method': baseline.method_label(vcfg), 'note': c.get('method_note')}
                out.append(item)
        return out

    def _round_rows(rows):
        def r5(v):
            return float(f'{v:.5g}') if isinstance(v, float) else v
        return [{k: ({kk: r5(vv) for kk, vv in v.items()} if isinstance(v, dict) else r5(v)) for k, v in row.items()} for row in rows]

    FLAGGED = ('above_personal_range', 'below_personal_range')

    @router.get('/versions')
    def list_versions():
        with database() as db:
            rows = [_version_out(r) for r in db.execute('SELECT * FROM atlas_versions ORDER BY created_at')]
        std = {'id': versions.STANDARD_ID, 'name': versions.STANDARD_NAME, 'description': 'The Atlas as built: each test '
               "compared with the athlete's usual level from all earlier sessions (at least 2), balanced warnings.", 'settings': {},
               'summary': versions.summary({}), 'on': [], 'created_at': None, 'updated_at': None}
        return {'versions': [std] + rows, 'catalogue': versions.CATALOGUE, 'presets': versions.PRESETS,
                'cannot_do': versions.CANNOT, 'steering': steering.catalogue(_metric_index())}

    @router.post('/versions', status_code=201)
    def create_version(body: VersionBody):
        with LOCK, database() as db:
            settings = _check_settings(db, body.settings)
            name = body.name.strip()
            if not name:
                n = db.execute('SELECT COUNT(*) FROM atlas_versions').fetchone()[0] + 1
                while db.execute('SELECT 1 FROM atlas_versions WHERE name=?', (f'Conversation {n}',)).fetchone():
                    n += 1
                name = f'Conversation {n}'
            if db.execute('SELECT 1 FROM atlas_versions WHERE lower(name)=lower(?)', (name,)).fetchone() \
                    or name.lower() == versions.STANDARD_NAME.lower():
                raise HTTPException(409, 'A version with this name already exists.')
            vid = str(uuid4())
            db.execute('INSERT INTO atlas_versions VALUES(?,?,?,?,?,?)',
                       (vid, name, body.description.strip(), json.dumps(settings), base.now(), base.now()))
            return _version_out(must(db, 'atlas_versions', vid, 'Version'))

    @router.put('/versions/{version_id}')
    def update_version(version_id: str, body: VersionBody):
        with LOCK, database() as db:
            must(db, 'atlas_versions', version_id, 'Version')
            settings = _check_settings(db, body.settings)
            old = must(db, 'atlas_versions', version_id, 'Version')
            db.execute('UPDATE atlas_versions SET name=?, description=?, settings=?, updated_at=? WHERE id=?',
                       (body.name.strip() or old['name'], body.description.strip(), json.dumps(settings), base.now(), version_id))
            return _version_out(must(db, 'atlas_versions', version_id, 'Version'))

    @router.delete('/versions/{version_id}')
    def delete_version(version_id: str):
        """Removes the version, its reports and its chats. Uploads, teams, athletes and Standard reports stay."""
        with LOCK, database() as db:
            must(db, 'atlas_versions', version_id, 'Version')
            ids = [r['id'] for r in db.execute('SELECT id FROM atlas_reports WHERE version_id=?', (version_id,))]
            db.execute('DELETE FROM atlas_reports WHERE version_id=?', (version_id,))
            db.execute('DELETE FROM atlas_version_chats WHERE id=?', (version_id,))
            db.execute('DELETE FROM atlas_versions WHERE id=?', (version_id,))
        for i in ids:
            shutil.rmtree(report_dir(i), ignore_errors=True)
        return {'deleted': True, 'removed_reports': len(ids)}

    @router.post('/versions/preview')
    def preview_version(body: VersionPreviewBody):
        """What a version would flag for one athlete, before it is saved: Standard flag vs version flag per metric."""
        with database() as db:
            _, aths = _subject(db, body.athlete_id, body.team_id)
            settings = _check_settings(db, body.settings)
            rows = []
            for a in aths:
                rows += [{**r, 'athlete': a['name']} for r in _version_rows(db, a['id'], settings)]
        changed = [r for r in rows if r['standard']['flag'] != r['version']['flag']]
        return {'settings': settings, 'summary': versions.summary(settings),
                'flagged_standard': sum(r['standard']['flag'] in FLAGGED for r in rows),
                'flagged_version': sum(r['version']['flag'] in FLAGGED for r in rows),
                'compared': len(rows), 'changed': _round_rows(changed)}

    @router.post('/versions/{version_id}/steer')
    def steer_version(version_id: str, body: SteerBody):
        """Switches plain steering choices on or off for this version (the side panel's toggles). The version's reports
        are rebuilt by /run afterwards, as with Apply."""
        with LOCK, database() as db:
            row = must(db, 'atlas_versions', version_id, 'Version')
            raw, problems = steering.apply_steers(json.loads(row['settings']), [s.model_dump() for s in body.steers])
            if problems:
                raise HTTPException(422, {'message': 'The Atlas cannot do some of these.', 'problems': problems})
            settings = _check_settings(db, raw)
            db.execute('UPDATE atlas_versions SET settings=?, updated_at=? WHERE id=?', (json.dumps(settings), base.now(), version_id))
            return _version_out(must(db, 'atlas_versions', version_id, 'Version'))

    @router.post('/versions/{version_id}/run', status_code=202)
    def run_version(version_id: str, body: VersionRunBody):
        """Builds this version's reports for one athlete: every Standard comparison report is run again with the
        version's statistics (same uploads, same pipelines). Standard reports are not touched."""
        with database() as db:
            must(db, 'atlas_versions', version_id, 'Version')
            if body.athlete_id:
                must(db, 'athletes', body.athlete_id, 'Athlete')
            todo = []
            for r in all_reports(db, athlete_id=body.athlete_id, include_references=False):
                if r['role'] != 'comparison' or r['pipeline_id'] in ('P02', 'P10') or r.get('source') == 'neurobuddy':
                    continue
                row = db.execute('SELECT r.inputs, j.params FROM atlas_reports r LEFT JOIN atlas_jobs j ON j.id=r.job_id '
                                 'WHERE r.id=?', (r['report_id'],)).fetchone()
                inputs = json.loads(row['inputs']) if row and row['inputs'] else {}
                params = (json.loads(row['params']).get('params') if row and row['params'] else None) or {}
                todo.append((r, inputs.get('test_shelf_id'), params))
        jobs, failed = [], []
        for r, test_id, params in todo:
            jb = JobBody(mode='athlete', target_id=r['athlete_id'], pipeline_id=r['pipeline_id'], module_id=r['module_id'],
                         test_shelf_id=test_id, params=params, version_id=version_id)
            try:
                res = create_job(jb, Response())
                jobs.append({'job_id': res['id'], 'status': res['status'], 'pipeline_id': r['pipeline_id'],
                             'module_id': r['module_id'], 'title': r['title']})
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, str) else (exc.detail or {}).get('message', 'not eligible')
                reasons = '' if isinstance(exc.detail, str) else '; '.join((exc.detail or {}).get('reasons') or [])
                failed.append({'pipeline_id': r['pipeline_id'], 'module_id': r['module_id'], 'title': r['title'], 'athlete_id': r['athlete_id'],
                               'error': f'{detail} {reasons}'.strip()})
        return {'version_id': version_id, 'jobs': jobs, 'failed': failed}

    def _rchat_context(athlete_id, version_id, team_id=None):
        with database() as db:
            label, aths = _subject(db, athlete_id, team_id)
            if not team_id:
                ai_stop(db, athlete_id)
            out_of_ai = privacy.left_out(db)
            aths = [a for a in aths if a['id'] not in out_of_ai]
            if team_id:
                label = f'{label.rsplit(" (", 1)[0]} ({len(aths)} athletes)'
            version = _version(db, version_id)
            settings = version['settings'] if version else {}
            per = [(a, _round_rows(_version_rows(db, a['id'], settings, for_ai=True))) for a in aths]
            saved = [r['name'] for r in db.execute('SELECT name FROM atlas_versions ORDER BY created_at')]
        rows = [r for _, rs in per for r in rs]
        flagged = [r for r in rows if r['version'].get('flag') in FLAGGED or r['standard'].get('flag') in FLAGGED]
        lib = research.for_rows([{'metric_id': r['metric'].split('/', 2)[2]} for r in flagged + rows], limit=research.MAX_INTEGRATED)
        def by_pipe(rs):
            out = {}
            for r in rs:
                pid, mid, met = r['metric'].split('/', 2)
                out.setdefault(r['pipeline_id'], []).append({**{k: v for k, v in r.items() if k != 'pipeline_id'},
                                                             'aspect': steering.theme_of(pid, mid, met)})
            return dict(sorted(out.items()))
        seen = {p for _, rs in per for p in (r['pipeline_id'] for r in rs)}
        ctx = {'athlete': label,
               'version': {'name': version['name'] if version else versions.STANDARD_NAME,
                           'settings': settings, 'summary': versions.summary(settings)},
               'saved_versions': [versions.STANDARD_NAME] + saved,
               'comparisons_by_pipeline': by_pipe(rows) if not team_id else {},
               'pipelines_without_reports': [p['id'] for p in registry.PIPELINES if p['id'] not in seen and p['id'] != 'P10'],
               'catalogue': {'cannot_do': versions.CANNOT, 'metrics': _metric_index()},
               'steering': {**steering.catalogue(_metric_index()), 'available': steering.available(rows)},
               'research_library': lib}
        ctx['version']['on'] = [{**o, 'label': steering.STEERS[o['id']]['label']} for o in steering.active(settings)]
        if team_id:   # one block per athlete, never pooled: each is compared with their own baselines
            ctx['team_athletes'] = [{'athlete': a['name'], 'comparisons_by_pipeline': by_pipe(rs),
                                     'has_reports': bool(rs)} for a, rs in per]
            ctx['comparisons_by_pipeline'] = {p: [] for p in sorted(seen)}   # pipelines present (rows are per athlete)
        return ctx

    def _rchat_row(db, cid):
        row = db.execute('SELECT * FROM atlas_version_chats WHERE id=?', (cid,)).fetchone()
        return dict(row) if row else {'id': cid, 'turns': '[]', 'status': 'idle', 'error': None, 'updated_at': None}

    def _rchat_out(row):
        return {'chat_id': row['id'], 'status': row['status'], 'error': row['error'], 'version': reports_chat.CHAT_VERSION,
                'categories': reports_chat.CATEGORIES,
                'turns': [reports_chat.turn_out(t) for t in json.loads(row['turns'])]}

    def _rchat_sendable(turns):
        """The conversation without the questions and answers about an athlete who is left out of AI now (a version's chat
        can hold several athletes, and earlier answers go out again with every question)."""
        with database() as db:
            out_of_ai = privacy.left_out(db)
            teams = {}                    # team -> when an athlete of it was last left out: earlier team answers may hold them
            for r in db.execute('SELECT a.team_id, p.updated_at FROM athlete_privacy p JOIN athletes a ON a.id=p.athlete_id '
                                'WHERE p.ai_off=1'):
                teams[r['team_id']] = max(teams.get(r['team_id'], ''), r['updated_at'])
        keep, skip = [], False
        for i, t in enumerate(turns):
            if t['role'] == 'user':
                skip = i < len(turns) - 1 and (t.get('athlete_id') in out_of_ai or (t.get('at') or '') <= teams.get(t.get('team_id'), ''))
            if not skip:
                keep.append(t)
        return keep

    def _rchat_turn(cid, turns, context):
        try:
            if turns[-1].get('athlete_id'):
                ai_stop_now(turns[-1]['athlete_id'])
            ans = ai_analysis.call_anthropic_json(reports_chat.system_blocks(context),
                                                  reports_chat.api_messages(_rchat_sendable(turns)), reports_chat.SCHEMA)
            known = {m['name'] for m in context['catalogue']['metrics']} | {
                x['metric'] for rows in context['comparisons_by_pipeline'].values() for x in rows} | {
                x['metric'] for a in context.get('team_athletes') or [] for rows in a['comparisons_by_pipeline'].values() for x in rows}
            data = reports_chat.clean(ans['data'], context['version']['settings'], known)
            warn = reports_chat.answer_warnings(data, context)
            turns = turns + [{'role': 'assistant', 'data': data, 'at': base.now(), 'model': ans['model'],
                              'numeric_warnings': warn}]
            status, error = 'idle', None
        except Exception as exc:
            msg = str(exc) if isinstance(exc, (ai_analysis.AIRequestFailed, ai_analysis.AINotConfigured)) else f'{type(exc).__name__}: {exc}'
            turns, status, error = turns[:-1], 'failed', msg[:500]
        with LOCK, database() as db:
            db.execute('UPDATE atlas_version_chats SET turns=?, status=?, error=?, updated_at=? WHERE id=?',
                       (json.dumps(turns), status, error, base.now(), cid))

    # One conversation = one version (owner 2026-12-12 23:07Z): the chat's dropdown of conversations switches the site
    # to that version's statistics layer. The conversation reads one athlete's statistics at a time (focus athlete).
    @router.get('/versions/{version_id}/chat')
    def get_version_chat(version_id: str):
        with database() as db:
            must(db, 'atlas_versions', version_id, 'Version')
            return _rchat_out(_rchat_row(db, version_id))

    @router.post('/versions/{version_id}/chat', status_code=202)
    def post_version_chat(version_id: str, body: ChatBody, athlete_id: str | None = Query(default=None, min_length=36, max_length=36),
                          team_id: str | None = Query(default=None, min_length=36, max_length=36)):
        if not ai_analysis.is_configured():
            raise HTTPException(503, 'The AI backend is not configured.')
        context = _rchat_context(athlete_id, version_id, team_id)
        if not context['comparisons_by_pipeline']:
            raise HTTPException(422, ('No athlete in this team' if team_id else 'This athlete') + ' has comparison reports yet. '
                                'Run a pipeline with baselines and a test first.')
        text = (body.message or '').strip()
        with LOCK, database() as db:
            must(db, 'atlas_versions', version_id, 'Version')
            row = _rchat_row(db, version_id)
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still answering the last message.')
            turns = json.loads(row['turns'])
            if not turns:
                text = reports_chat.START
            elif not text:
                raise HTTPException(422, 'Type a message or pick an option.')
            turns.append({'role': 'user', 'text': text, 'at': base.now(), 'athlete_id': athlete_id, 'team_id': team_id,
                          'athlete': context['athlete']})
            db.execute('INSERT INTO atlas_version_chats(id,turns,status,error,updated_at) VALUES(?,?,?,?,?) '
                       "ON CONFLICT(id) DO UPDATE SET turns=excluded.turns, status='thinking', error=NULL, updated_at=excluded.updated_at",
                       (version_id, json.dumps(turns), 'thinking', None, base.now()))
            row = _rchat_row(db, version_id)
        ai_workers.submit(_rchat_turn, version_id, turns, context)
        return _rchat_out(row)

    # ------------------------------------------------------------------ side-chat modes (owner 2026-12-13 05:54Z)
    # AI Analysis modes (/ai-modes) and Input-tab layout modes (/ui-modes) share one pattern: each conversation is one
    # mode, Original (no settings) is always listed, settings are validated against the kind's catalogue, the chat
    # (Claude) only proposes catalogue ids and the coach presses Apply.
    MODE_KINDS = {
        'ai': {'path': '/ai-modes', 'table': 'atlas_ai_modes', 'chats': 'atlas_ai_mode_chats', 'kind': ai_modes.KIND,
               'version': ai_modes.CHAT_VERSION, 'prefix': 'AI mode', 'original': 'The AI Analysis chat as built.'},
        'ui': {'path': '/ui-modes', 'table': 'atlas_ui_modes', 'chats': 'atlas_ui_mode_chats', 'kind': ui_modes.KIND,
               'version': ui_modes.LAYOUT_CHAT_VERSION, 'prefix': 'Layout', 'original': 'The site as built.'},
    }

    def _mode(db, mode_id, kind='ai'):
        if not mode_id or mode_id == ai_modes.ORIGINAL_ID:
            return None
        row = must(db, MODE_KINDS[kind]['table'], mode_id, 'Mode')
        return {'id': row['id'], 'name': row['name'], 'settings': json.loads(row['settings'])}

    def _mode_routes(key):
        K = MODE_KINDS[key]
        kind, table, chats, path = K['kind'], K['table'], K['chats'], K['path']

        def out(row):
            settings = json.loads(row['settings'])
            o = {'id': row['id'], 'name': row['name'], 'description': row['description'] or '', 'settings': settings,
                 'summary': kind.summary(settings), 'on': kind.active(settings),
                 'created_at': row['created_at'], 'updated_at': row['updated_at']}
            if key == 'ui':
                o['css'] = ui_modes.css_values(settings)
            return o

        def check(settings):
            try:
                clean, problems = kind.validate(settings)
            except modes_common.ModeError as exc:
                raise HTTPException(422, {'message': str(exc), 'problems': [str(exc)]})
            if problems:
                raise HTTPException(422, {'message': 'A mode cannot do some of these.', 'problems': problems})
            return clean

        @router.get(path)
        def list_modes():
            with database() as db:
                rows = [out(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY created_at')]
            orig = {'id': modes_common.ORIGINAL_ID, 'name': modes_common.ORIGINAL_NAME, 'description': K['original'],
                    'settings': {}, 'summary': kind.summary({}), 'on': kind.active({}), 'created_at': None, 'updated_at': None}
            if key == 'ui':
                orig['css'] = {}
            return {'modes': [orig] + rows, 'catalogue': kind.catalogue_out()}

        @router.post(path, status_code=201)
        def create_mode(body: ModeBody):
            with LOCK, database() as db:
                settings = check(body.settings)
                name = body.name.strip()
                if not name:
                    n = db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] + 1
                    while db.execute(f'SELECT 1 FROM {table} WHERE name=?', (f'{K["prefix"]} {n}',)).fetchone():
                        n += 1
                    name = f'{K["prefix"]} {n}'
                if db.execute(f'SELECT 1 FROM {table} WHERE lower(name)=lower(?)', (name,)).fetchone() \
                        or name.lower() == modes_common.ORIGINAL_NAME.lower():
                    raise HTTPException(409, 'A mode with this name already exists.')
                mid = str(uuid4())
                db.execute(f'INSERT INTO {table} VALUES(?,?,?,?,?,?)',
                           (mid, name, body.description.strip(), json.dumps(settings), base.now(), base.now()))
                return out(must(db, table, mid, 'Mode'))

        @router.put(path + '/{mode_id}')
        def update_mode(mode_id: str, body: ModeBody):
            with LOCK, database() as db:
                old = must(db, table, mode_id, 'Mode')
                settings = check(body.settings)
                name = body.name.strip() or old['name']
                if db.execute(f'SELECT 1 FROM {table} WHERE lower(name)=lower(?) AND id<>?', (name, mode_id)).fetchone():
                    name = old['name']
                db.execute(f'UPDATE {table} SET name=?, description=?, settings=?, updated_at=? WHERE id=?',
                           (name, body.description.strip(), json.dumps(settings), base.now(), mode_id))
                return out(must(db, table, mode_id, 'Mode'))

        @router.post(path + '/{mode_id}/steer')
        def steer_mode(mode_id: str, body: ModeSteerBody):
            with LOCK, database() as db:
                row = must(db, table, mode_id, 'Mode')
                settings, problems = kind.apply_steers(json.loads(row['settings']), body.steers, body.wish)
                if problems:
                    raise HTTPException(422, {'message': 'A mode cannot do some of these.', 'problems': problems})
                db.execute(f'UPDATE {table} SET settings=?, updated_at=? WHERE id=?', (json.dumps(settings), base.now(), mode_id))
                return out(must(db, table, mode_id, 'Mode'))

        @router.delete(path + '/{mode_id}')
        def delete_mode(mode_id: str):
            with LOCK, database() as db:
                must(db, table, mode_id, 'Mode')
                db.execute(f'DELETE FROM {chats} WHERE id=?', (mode_id,))
                db.execute(f'DELETE FROM {table} WHERE id=?', (mode_id,))
            return {'deleted': True}

        if key == 'ui':
            # Areas (owner 2026-12-13 07:02Z): the coach drags a box over part of the Atlas; the page sends that
            # element's selector, label, page and outline; the chat then changes that area only.
            def save_areas(mode_id, change):
                with LOCK, database() as db:
                    row = must(db, table, mode_id, 'Mode')
                    settings = json.loads(row['settings'])
                    change(settings)
                    clean, problems = kind.validate(settings)
                    if problems:
                        raise HTTPException(422, {'message': 'This area cannot be used.', 'problems': problems})
                    db.execute(f'UPDATE {table} SET settings=?, updated_at=? WHERE id=?', (json.dumps(clean), base.now(), mode_id))
                    return out(must(db, table, mode_id, 'Mode'))

            @router.post(path + '/{mode_id}/areas', status_code=201)
            def add_area(mode_id: str, body: AreaBody):
                def change(st):
                    areas = st.get('areas') or []
                    if len(areas) >= ui_modes.MAX_AREAS:
                        raise HTTPException(422, f'At most {ui_modes.MAX_AREAS} areas in one layout.')
                    st['areas'] = areas + [{'selector': body.selector, 'label': body.label, 'page': body.page,
                                            'outline': body.outline}]
                    st['active_area'] = len(st['areas']) - 1
                return save_areas(mode_id, change)

            @router.post(path + '/{mode_id}/areas/{n}/select')
            def select_area(mode_id: str, n: int):
                def change(st):
                    if not 0 <= n < len(st.get('areas') or []):
                        raise HTTPException(404, 'No such area.')
                    st['active_area'] = n
                return save_areas(mode_id, change)

            @router.delete(path + '/{mode_id}/areas/{n}')
            def delete_area(mode_id: str, n: int):
                def change(st):
                    areas = st.get('areas') or []
                    if not 0 <= n < len(areas):
                        raise HTTPException(404, 'No such area.')
                    st['areas'] = areas[:n] + areas[n + 1:]
                    st.pop('active_area', None)
                    if not st['areas']:
                        st.pop('areas')
                return save_areas(mode_id, change)

        def chat_row(db, mid):
            row = db.execute(f'SELECT * FROM {chats} WHERE id=?', (mid,)).fetchone()
            return dict(row) if row else {'id': mid, 'turns': '[]', 'status': 'idle', 'error': None, 'updated_at': None}

        def chat_out(row):
            turns = []
            for t in json.loads(row['turns']):
                if t['role'] == 'user':
                    turns.append({'role': 'user', 'text': t['text'], 'at': t.get('at')})
                else:
                    d = t['data']
                    turns.append({'role': 'assistant', 'at': t.get('at'), 'reply_html': evidence.markdown_html(d['reply']),
                                  'proposal': d.get('proposal'), 'options': d['options'], 'coach_questions': d['coach_questions']})
            return {'chat_id': row['id'], 'status': row['status'], 'error': row['error'], 'version': K['version'],
                    'categories': kind.categories, 'turns': turns}

        def chat_turn(mid, turns, mode):
            try:
                ans = ai_analysis.call_anthropic_json(kind.system_blocks(kind.context(mode)),
                                                      modes_common.api_messages(turns), kind.schema)
                data = kind.clean(ans['data'], mode['settings'])
                turns = turns + [{'role': 'assistant', 'data': data, 'at': base.now(), 'model': ans['model']}]
                status, error = 'idle', None
            except Exception as exc:
                msg = str(exc) if isinstance(exc, (ai_analysis.AIRequestFailed, ai_analysis.AINotConfigured)) else f'{type(exc).__name__}: {exc}'
                turns, status, error = turns[:-1], 'failed', msg[:500]
            with LOCK, database() as db:
                db.execute(f'UPDATE {chats} SET turns=?, status=?, error=?, updated_at=? WHERE id=?',
                           (json.dumps(turns), status, error, base.now(), mid))

        @router.get(path + '/{mode_id}/chat')
        def get_mode_chat(mode_id: str):
            with database() as db:
                must(db, table, mode_id, 'Mode')
                return chat_out(chat_row(db, mode_id))

        @router.post(path + '/{mode_id}/chat', status_code=202)
        def post_mode_chat(mode_id: str, body: ChatBody):
            if not ai_analysis.is_configured():
                raise HTTPException(503, 'The AI backend is not configured.')
            text = (body.message or '').strip()
            with LOCK, database() as db:
                mode = _mode(db, mode_id, key)
                if mode is None:
                    raise HTTPException(422, 'Original cannot be changed: start a new conversation.')
                row = chat_row(db, mode_id)
                if row['status'] == 'thinking':
                    raise HTTPException(409, 'Claude is still answering the last message.')
                turns = json.loads(row['turns'])
                if not text and turns:
                    raise HTTPException(422, 'Type a message or pick an option.')
                turns.append({'role': 'user', 'text': text or modes_common.START, 'at': base.now()})
                db.execute(f'INSERT INTO {chats}(id,turns,status,error,updated_at) VALUES(?,?,?,?,?) '
                           "ON CONFLICT(id) DO UPDATE SET turns=excluded.turns, status='thinking', error=NULL, updated_at=excluded.updated_at",
                           (mode_id, json.dumps(turns), 'thinking', None, base.now()))
                row = chat_row(db, mode_id)
            ai_workers.submit(chat_turn, mode_id, turns, mode)
            return chat_out(row)

    _mode_routes('ai')
    _mode_routes('ui')

    # ------------------------------------------------------------------ Input-tab UI guide (owner 2026-12-13 05:54Z)
    GUIDE_ID = 'guide'

    def _guide_row(db):
        row = db.execute('SELECT * FROM atlas_ui_guide_chats WHERE id=?', (GUIDE_ID,)).fetchone()
        return dict(row) if row else {'id': GUIDE_ID, 'turns': '[]', 'status': 'idle', 'error': None, 'updated_at': None}

    def _guide_out(row):
        turns = []
        for t in json.loads(row['turns']):
            if t['role'] == 'user':
                turns.append({'role': 'user', 'text': t['text'], 'at': t.get('at')})
            else:
                d = t['data']
                turns.append({'role': 'assistant', 'at': t.get('at'), 'reply_html': evidence.markdown_html(d['reply']),
                              'steps': [{**s, 'label': ui_modes.PLACES[s['place']]['label']} for s in d['steps']],
                              'options': d['options'], 'coach_questions': d['coach_questions']})
        return {'status': row['status'], 'error': row['error'], 'version': ui_modes.GUIDE_VERSION,
                'categories': ui_modes.GUIDE_CATEGORIES, 'places': ui_modes.places_out(), 'turns': turns}

    def _guide_turn(turns):
        try:
            ans = ai_analysis.call_anthropic_json(ui_modes.guide_system_blocks(), modes_common.api_messages(turns),
                                                  ui_modes.GUIDE_SCHEMA)
            turns = turns + [{'role': 'assistant', 'data': ui_modes.guide_clean(ans['data']), 'at': base.now(), 'model': ans['model']}]
            status, error = 'idle', None
        except Exception as exc:
            msg = str(exc) if isinstance(exc, (ai_analysis.AIRequestFailed, ai_analysis.AINotConfigured)) else f'{type(exc).__name__}: {exc}'
            turns, status, error = turns[:-1], 'failed', msg[:500]
        with LOCK, database() as db:
            db.execute('UPDATE atlas_ui_guide_chats SET turns=?, status=?, error=?, updated_at=? WHERE id=?',
                       (json.dumps(turns), status, error, base.now(), GUIDE_ID))

    @router.get('/ui-guide/chat')
    def get_guide_chat():
        with database() as db:
            return _guide_out(_guide_row(db))

    @router.post('/ui-guide/chat', status_code=202)
    def post_guide_chat(body: ChatBody):
        if not ai_analysis.is_configured():
            raise HTTPException(503, 'The AI backend is not configured.')
        text = (body.message or '').strip()
        if not text:
            raise HTTPException(422, 'Type a question or pick an option.')
        with LOCK, database() as db:
            row = _guide_row(db)
            if row['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still answering the last message.')
            turns = json.loads(row['turns']) + [{'role': 'user', 'text': text, 'at': base.now()}]
            db.execute('INSERT INTO atlas_ui_guide_chats(id,turns,status,error,updated_at) VALUES(?,?,?,?,?) '
                       "ON CONFLICT(id) DO UPDATE SET turns=excluded.turns, status='thinking', error=NULL, updated_at=excluded.updated_at",
                       (GUIDE_ID, json.dumps(turns), 'thinking', None, base.now()))
            row = _guide_row(db)
        ai_workers.submit(_guide_turn, turns)
        return _guide_out(row)

    @router.delete('/ui-guide/chat')
    def clear_guide_chat():
        with LOCK, database() as db:
            if _guide_row(db)['status'] == 'thinking':
                raise HTTPException(409, 'Claude is still answering the last message.')
            db.execute('DELETE FROM atlas_ui_guide_chats WHERE id=?', (GUIDE_ID,))
        return {'cleared': True}

    # Security plan item 13: athlete and team names go to the AI as codes (ATLAS_AI_PSEUDONYMS=0 turns this off).
    def _ai_names():
        with database() as db:
            off = privacy.left_out(db)
            rows = db.execute('SELECT id, name FROM athletes').fetchall()
            teams = [r['name'] for r in db.execute('SELECT name FROM teams')]
        return [r['name'] or '' for r in rows if r['id'] in off], [r['name'] or '' for r in rows if r['id'] not in off] + teams
    privacy.configure(_ai_names)
    if privacy.names_are_coded():
        from . import pseudonyms
        from .connectors import vault as _vault

        def _names():
            with database() as db:
                return ([('athlete', r['id'], r['name']) for r in db.execute('SELECT id, name FROM athletes')] +
                        [('team', r['id'], r['name']) for r in db.execute('SELECT id, name FROM teams')])
        pseudonyms.configure(_names, lambda: _vault.derive('pseudonyms/1'))
    app.include_router(router)
    return router
