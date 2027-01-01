"""HTTP routes for the connectors (/api/v3/connectors/..., /connect/<token>).

Coach side (the import window in the pipeline view):
  GET    /connectors                                   providers, whether each is set up, where its data lands
  GET    /connectors/parts/{pipeline}/{part}           the window's routes for one part (sign in, open + file, read)
  GET    /connectors/athletes/{aid}                    this athlete's connections
  POST   /connectors/athletes/{aid}/{pid}/start        -> authorize_url for the sign-in window (athlete present, consents)
  POST   /connectors/athletes/{aid}/{pid}/invite       -> a single-use link for the athlete (emailed when SMTP is set)
  GET    /connectors/athletes/{aid}/{pid}/items        sessions in the account (sleep | activity | weight)
  POST   /connectors/athletes/{aid}/{pid}/import       file chosen sessions as baseline or testing shelves
  DELETE /connectors/athletes/{aid}/{pid}              disconnect: tell the provider, delete tokens and cached data
Provider side:
  GET    /connectors/{pid}/callback                    OAuth redirect target (the sign-in window lands here)
  POST   /connectors/garmin/push/{key}                 Garmin push / ping notifications (key: GET /connectors/setup)
  POST   /connectors/polar/webhook                     Polar AccessLink webhook (signed) -> check that athlete's account
  HEAD/POST /connectors/withings/notify?k=             Withings notifications -> check that athlete's account
  POST   /connectors/concept2/webhook                  Concept2 Logbook webhook -> check that athlete's account
  POST   /connectors/wahoo/webhook                     Wahoo webhook (webhook_token in the body) -> check that athlete's account
  GET/POST /connectors/dropbox/webhook                Dropbox challenge + signed notification -> check that athlete's Atlas folder
  POST   /connectors/intervals/webhook                 Intervals.icu webhook (secret in the body) -> check that athlete's account
  GET    /connectors/setup                             what to paste into each provider's developer portal
Athlete side:
  GET    /connect/{token}, /connect/{token}/go         the emailed link: what is shared, then the provider sign-in
  GET    /drop/{token}/apps/{app}[/go], POST .../sync|disconnect   "Connect your apps" on the athlete's own Atlas
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
from html import escape
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from typing import Literal
from xml.etree import ElementTree as ET
from email.message import EmailMessage
from uuid import uuid4

import httpx
from fastapi import File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from pydantic import BaseModel, Field

from .. import age_gate, mailer, privacy, signup
from . import (athlete_folder, athlete_form, auto_weather, autofile, demo, drop_page, exports, face_lock, fhir, pin_lock,
               idun, lifts as lift_mod, mapping, mindmonitor, muse_live, muselsl, pages, pairing, sorter, vault, video_time)
from . import weighins as auto_weighins
from .. import environment, nutrition_apps
from ..adapter_base import AdapterInputError
from .base import ConnectorError, FileRefused, Item, NotAllowed, RateLimited, TokenSet, suspended
from . import gateway, labfiles, wearables
from .registry import PROVIDERS, get as get_provider
from ..security import client_ip

STATE_TTL_MIN = 15
CONSENT_VERSION = 'atlas-connector-consent/3'      # /3 (2026-12-25): encrypted originals are kept, and coaches see new wearable data only when shared
PAGE_HEADERS = {'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
                'Referrer-Policy': 'no-referrer', 'X-Robots-Tag': 'noindex, nofollow', 'Cache-Control': 'no-store',
                'X-Content-Type-Options': 'nosniff'}
# The drop page posts its form to itself and links its Web Share Target manifest; still no script.
DROP_HEADERS = {**PAGE_HEADERS, 'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
                "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"}
# Pages with the face scan (owner 2026-12-10): the scan script and its models come from this server only; the camera
# is allowed for this site only. TensorFlow.js compiles WebAssembly ('wasm-unsafe-eval'), never JavaScript eval.
FACE_HEADERS = {**PAGE_HEADERS, 'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' blob: data:; "
                "script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; media-src 'self' blob: mediastream:; worker-src 'self' blob:; "
                "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                'Permissions-Policy': 'camera=(self), microphone=()'}
# The Muse page (muse_live.py, off by default): one script from this server, no camera, and nothing else the face pages need.
MUSE_HEADERS = {**PAGE_HEADERS, 'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
                "form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
                'Permissions-Policy': 'bluetooth=(self), camera=(), microphone=(), geolocation=()'}
FACE_SESSION_H = 12                       # a face-scan session ends by itself after this many hours
FACE_TRIES = 10                           # failed scans per 15 minutes before the scan waits


class FaceBody(BaseModel):
    descriptors: list[list[float]] = Field(min_length=1, max_length=5)
    consent: bool = False


class StartBody(BaseModel):
    consent: bool = False             # the coach confirms the athlete is present and agreed to the listed terms


class InviteBody(BaseModel):
    email: str | None = Field(default=None, max_length=254)
    days: int = Field(default=7, ge=1, le=14)


class DropBody(BaseModel):
    email: str | None = Field(default=None, max_length=254)
    tz: str | None = Field(default='UTC', max_length=64)


class PlanItem(BaseModel):
    pipeline_id: str = Field(max_length=8)
    module_id: str = Field(max_length=40)
    baselines: int = Field(ge=2, le=30)                 # owner rule: at least 2 baselines
    conditions: str | None = Field(default='', max_length=300)


class PlanBody(BaseModel):
    items: list[PlanItem] = Field(min_length=1, max_length=40)
    note: str | None = Field(default='', max_length=1000)
    email: str | None = Field(default=None, max_length=254)
    message: bool = True          # also post the instructions as a message on the athlete's page (owner 2026-12-09: no email)
    tz: str | None = Field(default='UTC', max_length=64)


class TeamPlanBody(BaseModel):
    baselines: int = Field(ge=2, le=30)                 # owner rule: at least 2 baselines, 1 test per round
    tz: str | None = Field(default='UTC', max_length=64)


class JoinBody(BaseModel):
    code: str = Field(min_length=4, max_length=20)
    name: str = Field(min_length=1, max_length=80)
    email: str | None = Field(default=None, max_length=254)
    tz: str | None = Field(default='UTC', max_length=64)


class ContactBody(BaseModel):
    email: str | None = Field(default=None, max_length=254)


class EmailLogBody(BaseModel):
    athlete_ids: list[str] = Field(min_length=1, max_length=500)
    subject: str = Field(default='', max_length=300)
    kind: str = Field(default='custom', max_length=40)
    via: str = Field(default='app', max_length=20)


class TeamInviteBody(BaseModel):
    emails: list[str] = Field(min_length=1, max_length=500)
    subject: str = Field(default='', max_length=300)
    via: str = Field(default='app', max_length=20)


class MessageBody(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class InboxDone(BaseModel):
    role: str = Field(pattern='^(baseline|testing)$')
    batch: str | None = Field(default=None, max_length=40)     # one coach Import = one "Coach test" folder (owner 2026-12-12)
    shelf_id: str | None = Field(default=None, max_length=40)  # the session that a person typed for this file


class TrainingPlaceBody(BaseModel):
    place_id: str | None = Field(default=None, max_length=20)       # a GeoNames id from /places; null = clear it


class LiftBody(BaseModel):
    provider: str = Field(min_length=1, max_length=40)
    item_id: str = Field(min_length=1, max_length=200)
    digest: str = Field(min_length=1, max_length=64)
    unit: str | None = Field(default=None, pattern='^(kg|lb)$')      # what the weights typed without a unit are in
    use: bool = True


class ParentAgreementBody(BaseModel):
    received: bool                                   # False: a no, or the agreement was taken back
    refused_by: Literal['parent', 'company'] = 'parent'
    company_agreed: bool = False                     # case by case: the company decided yes for this athlete
    company_has_paper: bool = False
    talked_with: str = Field(default='', max_length=200)    # the direct conversation with the parent
    talked_by: str = Field(default='', max_length=200)
    talked_on: str = Field(default='', max_length=10)
    parent_name: str = Field(default='', max_length=200)    # who signed
    relation: str = Field(default='', max_length=20)
    signed_on: str = Field(default='', max_length=10)
    birth_month: str = Field(default='', max_length=7)      # only for a child under 13, from the paper
    states: list[str] | None = None                  # 'WA', 'IL': where the athlete lives or trains; [] = neither
    state_pages_signed: bool = False
    ai: bool = False
    face: bool = False


class PrivacyBody(BaseModel):
    ai_off: bool


class UsedBody(BaseModel):
    item_id: str = Field(min_length=1, max_length=200)
    shelf_id: str = Field(min_length=1, max_length=64)
    role: str = Field(pattern='^(baseline|testing)$')


class ImportBody(BaseModel):
    kind: str = Field(pattern='^(sleep|activity)$')
    role: str = Field(pattern='^(baseline|testing)$')
    item_ids: list[str] = Field(min_length=1, max_length=40)
    event: str | None = Field(default=None, max_length=60)
    setting: str | None = Field(default='home', max_length=20)
    days: int = Field(default=30, ge=1, le=90)


def install(app, router, ctx):
    """ctx: database, LOCK, must, now, data_root, shelf_dir, accept_files."""
    database, LOCK, must = ctx.database, ctx.LOCK, ctx.must
    vault.init(ctx.data_root)

    with LOCK, database() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS connector_accounts (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), provider TEXT NOT NULL,
          external_user_id TEXT, tokens TEXT, status TEXT NOT NULL, consent TEXT, connected_at TEXT NOT NULL,
          updated_at TEXT NOT NULL, last_error TEXT, UNIQUE(athlete_id, provider));
        CREATE INDEX IF NOT EXISTS ix_connector_accounts_ext ON connector_accounts(provider, external_user_id);
        CREATE TABLE IF NOT EXISTS connector_states (
          state TEXT PRIMARY KEY, athlete_id TEXT NOT NULL, provider TEXT NOT NULL, verifier TEXT, via TEXT NOT NULL,
          invite_token TEXT, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS connector_invites (
          token TEXT PRIMARY KEY, athlete_id TEXT NOT NULL, provider TEXT NOT NULL, email TEXT, created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL, status TEXT NOT NULL, delivery TEXT);
        CREATE TABLE IF NOT EXISTS connector_cache (
          id TEXT PRIMARY KEY, account_id TEXT NOT NULL, kind TEXT NOT NULL, record TEXT NOT NULL, received_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_connector_cache ON connector_cache(account_id, kind);
        CREATE TABLE IF NOT EXISTS connector_imports (
          id TEXT PRIMARY KEY, account_id TEXT NOT NULL, athlete_id TEXT NOT NULL, provider TEXT NOT NULL, item_id TEXT NOT NULL,
          kind TEXT NOT NULL, shelf_id TEXT NOT NULL, role TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_connector_imports ON connector_imports(account_id, item_id);
        CREATE TABLE IF NOT EXISTS connector_exports (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL, source TEXT NOT NULL, source_name TEXT NOT NULL, filename TEXT,
          items TEXT NOT NULL, notes TEXT, ai_allowed INTEGER NOT NULL, synthetic INTEGER NOT NULL,
          created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS connector_drop_links (
          token_hash TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), token TEXT NOT NULL, tz TEXT NOT NULL,
          email TEXT, created_at TEXT NOT NULL, revoked_at TEXT, last_used_at TEXT, delivery TEXT);
        CREATE INDEX IF NOT EXISTS ix_connector_drop_links ON connector_drop_links(athlete_id);
        CREATE TABLE IF NOT EXISTS athlete_inbox (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), pipeline_id TEXT, module_id TEXT,
          kind TEXT NOT NULL, filename TEXT NOT NULL, stored_name TEXT, size INTEGER, sha256 TEXT, export_id TEXT,
          received_at TEXT NOT NULL, expires_at TEXT NOT NULL, imported_at TEXT, imported_role TEXT, deleted_at TEXT);
        CREATE INDEX IF NOT EXISTS ix_athlete_inbox ON athlete_inbox(athlete_id, pipeline_id, module_id);
        CREATE TABLE IF NOT EXISTS athlete_instructions (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), plan TEXT NOT NULL, note TEXT,
          created_at TEXT NOT NULL, sent_at TEXT, delivery TEXT);
        CREATE INDEX IF NOT EXISTS ix_athlete_instructions ON athlete_instructions(athlete_id, created_at);
        CREATE TABLE IF NOT EXISTS athlete_messages (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), sender TEXT NOT NULL, body TEXT NOT NULL,
          created_at TEXT NOT NULL, read_at TEXT);
        CREATE INDEX IF NOT EXISTS ix_athlete_messages ON athlete_messages(athlete_id, created_at);
        CREATE TABLE IF NOT EXISTS team_joins (
          code TEXT PRIMARY KEY, team_id TEXT NOT NULL REFERENCES teams(id), created_at TEXT NOT NULL, revoked_at TEXT);
        CREATE INDEX IF NOT EXISTS ix_team_joins ON team_joins(team_id);
        CREATE TABLE IF NOT EXISTS team_join_log (
          id TEXT PRIMARY KEY, code TEXT NOT NULL, team_id TEXT NOT NULL, athlete_id TEXT NOT NULL, at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS athlete_contacts (
          athlete_id TEXT PRIMARY KEY REFERENCES athletes(id), email TEXT, source TEXT, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS athlete_email_log (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), team_id TEXT, subject TEXT, kind TEXT,
          via TEXT, at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_athlete_email_log ON athlete_email_log(athlete_id, at);
        CREATE TABLE IF NOT EXISTS team_invites (
          id TEXT PRIMARY KEY, team_id TEXT NOT NULL REFERENCES teams(id), email TEXT NOT NULL, first_at TEXT NOT NULL,
          last_at TEXT NOT NULL, times INTEGER NOT NULL DEFAULT 1, athlete_id TEXT, joined_at TEXT, UNIQUE(team_id, email));
        CREATE TABLE IF NOT EXISTS athlete_faces (
          athlete_id TEXT PRIMARY KEY REFERENCES athletes(id), template TEXT NOT NULL, scans INTEGER NOT NULL,
          consent_at TEXT NOT NULL, created_at TEXT NOT NULL, last_match_at TEXT);
        CREATE TABLE IF NOT EXISTS athlete_pins (
          athlete_id TEXT PRIMARY KEY REFERENCES athletes(id), pin TEXT NOT NULL, created_at TEXT NOT NULL, last_match_at TEXT);
        CREATE TABLE IF NOT EXISTS athlete_verify_choices (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), at TEXT NOT NULL, choice TEXT NOT NULL, consent TEXT);
        CREATE TABLE IF NOT EXISTS athlete_face_sessions (
          sid_hash TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL, ended_at TEXT, ended_how TEXT);
        CREATE TABLE IF NOT EXISTS athlete_face_tries (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL REFERENCES athletes(id), at TEXT NOT NULL, ok INTEGER NOT NULL, what TEXT);
        CREATE INDEX IF NOT EXISTS ix_athlete_face_tries ON athlete_face_tries(athlete_id, at);
        CREATE TABLE IF NOT EXISTS team_plans (
          team_id TEXT PRIMARY KEY REFERENCES teams(id), baselines INTEGER NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS connector_synced (
          account_id TEXT NOT NULL, kind TEXT NOT NULL, item_id TEXT NOT NULL, item_date TEXT, at TEXT NOT NULL,
          PRIMARY KEY(account_id, kind, item_id));
        CREATE TABLE IF NOT EXISTS connector_files (
          account_id TEXT NOT NULL, item_id TEXT NOT NULL, name TEXT NOT NULL, problem TEXT, at TEXT NOT NULL,
          PRIMARY KEY(account_id, item_id));
        CREATE TABLE IF NOT EXISTS connector_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS fhir_launch (
          state TEXT PRIMARY KEY, iss TEXT NOT NULL, system TEXT NOT NULL, vendor TEXT NOT NULL, token_endpoint TEXT NOT NULL,
          created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS fhir_sent (
          account_key TEXT NOT NULL, shelf TEXT NOT NULL, date TEXT NOT NULL, digest TEXT NOT NULL, iid TEXT, at TEXT NOT NULL,
          PRIMARY KEY(account_key, shelf, date));
        CREATE TABLE IF NOT EXISTS app_days_sent (
          account_key TEXT NOT NULL, date TEXT NOT NULL, digest TEXT NOT NULL, iid TEXT, at TEXT NOT NULL,
          PRIMARY KEY(account_key, date));
        CREATE TABLE IF NOT EXISTS connector_drop_log (
          id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, at TEXT NOT NULL, filename TEXT, ok INTEGER NOT NULL, detail TEXT);
        ''')
        icols = {r[1] for r in db.execute('PRAGMA table_info(athlete_inbox)')}
        for col in ('role', 'trial_id', 'trial_date', 'import_batch', 'source'):
            if col not in icols:
                db.execute(f'ALTER TABLE athlete_inbox ADD COLUMN {col} TEXT')
        acols = {r[1] for r in db.execute('PRAGMA table_info(connector_accounts)')}
        for col in ('last_sync_at', 'last_sync_note', 'notify'):
            if col not in acols:
                db.execute(f'ALTER TABLE connector_accounts ADD COLUMN {col} TEXT')
        cols = {r[1] for r in db.execute('PRAGMA table_info(connector_exports)')}
        if 'via' not in cols:
            db.execute("ALTER TABLE connector_exports ADD COLUMN via TEXT NOT NULL DEFAULT 'coach'")
    gw = gateway.Gateway(database=database, lock=LOCK, now=ctx.now, root=ctx.data_root, held=age_gate.held)
    # a restart can leave an unsealed upload behind; nothing waits here longer than a day
    for left in (ctx.data_root / '_export_tmp').glob('*'):
        if left.is_file() and time.time() - left.stat().st_mtime > 86400:
            left.unlink(missing_ok=True)

    # ------------------------------------------------------------------ helpers
    def utc():
        return dt.datetime.now(dt.timezone.utc)

    def provider(pid: str):
        if pid not in PROVIDERS:
            raise HTTPException(404, 'Unknown app.')
        p = get_provider(pid, demo.transport(pid) if demo.enabled() else None)
        if pid == 'fhir':
            p.keys = fhir.KeyStore(setting, set_setting)
        return p

    def ready(p) -> bool:
        return demo.enabled() or p.configured()

    def base_url(request: Request) -> str:
        if mailer.config()['base_url']:
            return mailer.config()['base_url']
        b = str(request.base_url).rstrip('/')
        # behind Railway's proxy the app sees http; the providers need the https address the athlete used
        if b.startswith('http://') and request.headers.get('x-forwarded-proto', '').split(',')[0].strip() == 'https':
            b = 'https://' + b[len('http://'):]
        return b

    def redirect_uri(request: Request, pid: str) -> str:
        return f'{base_url(request)}/api/v3/connectors/{pid}/callback'

    def page(html, code=200):
        return HTMLResponse(html, status_code=code, headers=PAGE_HEADERS)

    def account(db, aid, pid):
        row = db.execute('SELECT * FROM connector_accounts WHERE athlete_id=? AND provider=?', (aid, pid)).fetchone()
        return dict(row) if row else None

    def account_out(a):
        consent = json.loads(a['consent'] or '{}')
        return {'provider': a['provider'], 'status': a['status'], 'connected_at': a['connected_at'], 'updated_at': a['updated_at'],
                'last_error': a['last_error'], 'via': consent.get('via'), 'consented_at': consent.get('at'),
                'demo': consent.get('demo', False)}

    def tokens_of(p, a) -> TokenSet:
        if not a or a['status'] != 'connected' or not a['tokens']:
            raise HTTPException(409, f'{p.name} is not connected for this athlete.')
        t = TokenSet.from_dict(vault.open_(a['tokens'], a['id']))
        if t.expired():
            try:
                t = p.refresh(t)
            except ConnectorError as exc:
                with LOCK, database() as db:
                    db.execute("UPDATE connector_accounts SET status='expired', last_error=?, updated_at=? WHERE id=?",
                               (str(exc), ctx.now(), a['id']))
                raise HTTPException(409, str(exc)) from None
            with LOCK, database() as db:
                db.execute('UPDATE connector_accounts SET tokens=?, updated_at=? WHERE id=?',
                           (vault.seal(t.to_dict(), a['id']), ctx.now(), a['id']))
        return t

    def cached(db, account_id, kind):
        rows = db.execute('SELECT * FROM connector_cache WHERE account_id=? AND kind=?', (account_id, kind)).fetchall()
        return [vault.open_(r['record'], r['id']) for r in rows]

    def store_cache(db, account_id, kind, rec):
        key = f'{account_id}:{kind}:{rec.get("summaryId") or rec.get("activityId") or secrets.token_hex(8)}'
        db.execute('INSERT OR REPLACE INTO connector_cache VALUES(?,?,?,?,?)',
                   (key, account_id, kind, vault.seal(rec, key), ctx.now()))

    def age_stop(db, aid):
        why = age_gate.held(db, aid)
        if why:
            raise HTTPException(409, why + ' Nothing new can be added until then.')

    def new_state(db, aid, pid, via, invite_token=None):
        p = provider(pid)
        state = secrets.token_urlsafe(32)
        verifier, challenge = (None, None)
        if p.uses_pkce:
            from .base import pkce_pair
            verifier, challenge = pkce_pair()
        now = utc()
        db.execute('INSERT INTO connector_states VALUES(?,?,?,?,?,?,?,?,0)',
                   (state, aid, pid, verifier, via, invite_token, now.isoformat(),
                    (now + dt.timedelta(minutes=STATE_TTL_MIN)).isoformat()))
        return state, challenge

    def auth_url(request, pid, state, challenge):
        p = provider(pid)
        if demo.enabled():       # SYNTHETIC: no provider page, straight back to the callback
            return f'{redirect_uri(request, pid)}?code={demo.DEMO_CODE}&state={state}'
        return p.authorize_url(redirect_uri(request, pid), state, challenge)

    def file_items(aid, ath, src_id, src_name, account_key, found, body, ai_allowed=True, via='connector'):
        """File chosen Items as baseline / testing shelves: the same entry file a typed session makes."""
        with database() as db:
            age_stop(db, aid)
        pipeline_id, module_id = mapping.TARGET[body.kind]
        family = f'{pipeline_id.lower()}.{module_id}'
        created, errors = [], []
        for item_id in body.item_ids:
            item: Item | None = found.get(item_id)
            if item is None:
                errors.append({'item_id': item_id, 'error': f'Not found in {src_name} any more.'})
                continue
            try:
                src = mapping.source_block(src_id, src_name, item, ctx.now())
                entry, protocol, label = mapping.build(body.kind, item, {'event': body.event, 'setting': body.setting}, src, family)
                ai_ok = ai_allowed and not item.summary.get('no_ai')
                if not ai_ok:
                    label = (label[:110] + ' · no AI')[:120]
            except (ValueError, KeyError) as exc:
                errors.append({'item_id': item_id, 'error': str(exc)})
                continue
            sid = str(uuid4())
            with LOCK, database() as db:
                db.execute('INSERT INTO atlas_shelves(id,athlete_id,pipeline_id,module_id,role,protocol,label,measurement_date,created_at) '
                           'VALUES(?,?,?,?,?,?,?,?,?)', (sid, aid, pipeline_id, module_id, body.role, protocol, label, item.date, ctx.now()))
                ctx.shelf_dir(sid).mkdir(parents=True, exist_ok=True)
                shelf = must(db, 'atlas_shelves', sid, 'Shelf')
            name = f'{module_id}_entry_{item.date.replace("-", "")}.json'
            try:
                ctx.accept_files(shelf, [(name, json.dumps(entry, indent=1).encode())], f'connector:{src_id}',
                                 {'provider': src_id, 'item_id': item.id, 'device': item.summary.get('device'),
                                  'fetched_at': src['fetched_at'], 'synthetic': item.synthetic, 'via': via,
                                  'ai_allowed': ai_ok, **({'ai_note': exports.OURA_NOTE if 'oura' in f'{src_id} {src_name}'.lower() else f"{src_name}'s terms forbid using its data in AI: this session is kept out of the AI analysis."} if not ai_ok else {})})
            except HTTPException as exc:
                ctx.drop_shelf(sid)
                errors.append({'item_id': item_id, 'error': str(exc.detail)})
                continue
            with LOCK, database() as db:
                db.execute('INSERT INTO connector_imports VALUES(?,?,?,?,?,?,?,?,?)',
                           (str(uuid4()), account_key, aid, src_id, item.id, body.kind, sid, body.role, ctx.now()))
            created.append({'shelf_id': sid, 'label': label, 'protocol': protocol, 'pipeline_id': pipeline_id,
                            'module_id': module_id, 'date': item.date, 'item_id': item.id})
        if not created and errors:
            raise HTTPException(422, '; '.join(e['error'] for e in errors[:3]))
        weather.queue(aid, [found[c['item_id']] for c in created])       # P08
        return {'created': created, 'errors': errors, 'athlete': ath['id']}


    # ------------------------------------------------------------------ coach side
    STRAVA_OWN = ('The athlete connects Strava from their own Atlas (Connect your apps). Strava allows an app to show the data only to '
                  'the athlete it belongs to, so nothing from Strava appears here.')

    @router.get('/connectors')
    def list_providers():
        out = []
        for pid in PROVIDERS:
            p = provider(pid)
            out.append({**p.describe(), 'configured': ready(p), 'consent': pages.consent_text(p)})
        return {'providers': out, 'demo': demo.enabled(), 'key_source': vault.source(),
                'base_url_set': bool(mailer.config()['base_url']), 'mail': mailer.status()['mode']}

    @router.get('/connectors/parts/{pipeline_id}/{module_id}')
    def part_routes(pipeline_id: str, module_id: str):
        """The routes of the "From an app or file" window for one part (catalog.py)."""
        from . import catalog
        ap = athlete_folder.part(pipeline_id, module_id)
        return {**catalog.for_part(pipeline_id, module_id), 'athlete_mode': ap['mode'] if ap else None}

    @router.get('/connectors/athletes/{aid}')
    def athlete_accounts(aid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            rows = db.execute('SELECT * FROM connector_accounts WHERE athlete_id=?', (aid,)).fetchall()
        return {'accounts': [account_out(dict(r)) for r in rows]}

    @router.post('/connectors/athletes/{aid}/{pid}/start')
    def start(aid: str, pid: str, body: StartBody, request: Request):
        p = provider(pid)
        if pid == 'fhir':
            raise HTTPException(422, 'The athlete connects their health record from their own Atlas (Connect your apps), '
                                     'where they pick their health system and sign in to their patient portal.')
        if pid == 'googlehealth':
            raise HTTPException(422, 'The athlete connects Google Health from their own Atlas (Connect your apps); their food '
                                     'days then arrive on the P07 shelf by themselves.')
        if pid == 'strava':
            raise HTTPException(422, STRAVA_OWN)
        if getattr(p, 'paste_key', False):
            raise HTTPException(422, f'The athlete connects {p.name} from their own Atlas (Connect your apps), with their own key.')
        if not ready(p):
            raise HTTPException(422, f'{p.name} is not set up yet: FloLabs needs a {p.name} developer app '
                                     f'({", ".join(p.describe()["env"])}).')
        if not body.consent:
            raise HTTPException(422, 'Tick that the athlete has read what is shared and agrees.')
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            age_stop(db, aid)
            state, challenge = new_state(db, aid, pid, 'coach_window')
        return {'authorize_url': auth_url(request, pid, state, challenge), 'expires_in_s': STATE_TTL_MIN * 60}

    @router.post('/connectors/athletes/{aid}/{pid}/invite', status_code=201)
    def invite(aid: str, pid: str, body: InviteBody, request: Request):
        p = provider(pid)
        if pid == 'fhir':
            raise HTTPException(422, 'The athlete connects their health record from their own Atlas (Connect your apps), '
                                     'where they pick their health system and sign in to their patient portal.')
        if pid == 'googlehealth':
            raise HTTPException(422, 'The athlete connects Google Health from their own Atlas (Connect your apps).')
        if pid == 'strava':
            raise HTTPException(422, STRAVA_OWN)
        if getattr(p, 'paste_key', False):
            raise HTTPException(422, f'The athlete connects {p.name} from their own Atlas (Connect your apps), with their own key.')
        if not ready(p):
            raise HTTPException(422, f'{p.name} is not set up yet.')
        email = (body.email or '').strip() or None
        if email and ('@' not in email or any(c in email for c in ' <>,;"\'')):
            raise HTTPException(422, 'That email address does not look right.')
        token = secrets.token_urlsafe(32)
        now = utc()
        exp = (now + dt.timedelta(days=body.days)).isoformat()
        with LOCK, database() as db:
            ath = must(db, 'athletes', aid, 'Athlete')
            db.execute('INSERT INTO connector_invites VALUES(?,?,?,?,?,?,?,NULL)',
                       (token, aid, pid, email, now.isoformat(), exp, 'sent'))
        link = f'{base_url(request)}/connect/{token}'
        delivery = {'mode': 'none', 'sent': False}
        if email:
            msg = EmailMessage()
            msg['Subject'] = f'Connect your {p.name} account for your coach'
            msg['To'] = email
            first = (ath['name'] or '').split()[0] if (ath['name'] or '').strip() else ''
            msg.set_content(f'Hi{" " + first if first else ""},\n\nYour coach asks to connect your {p.name} account to the '
                            f'{privacy.APP_NAME}. The page explains what is shared before you sign in on {p.name}:\n\n{link}\n\n'
                            f'The link works once, until {exp[:16].replace("T", " ")} UTC.\n')
            delivery = mailer.send(msg)
            with LOCK, database() as db:
                db.execute('UPDATE connector_invites SET delivery=? WHERE token=?', (json.dumps(delivery), token))
        return {'link': link, 'expires_at': exp, 'delivery': delivery}

    @router.delete('/connectors/athletes/{aid}/{pid}')
    def disconnect(aid: str, pid: str):
        return disconnect_app(aid, pid)

    def disconnect_app(aid: str, pid: str):
        p = provider(pid)
        with database() as db:
            a = account(db, aid, pid)
        if not a:
            raise HTTPException(404, f'{p.name} is not connected for this athlete.')
        note = None
        notified = False
        if a['tokens']:
            try:
                t = TokenSet.from_dict(vault.open_(a['tokens'], a['id']))
                if pid == 'withings' and a.get('notify'):      # stop the notifications first (needs the key)
                    p.unsubscribe(t, vault.open_(a['notify'], f'notify:{a["id"]}')['callback'])
                p.revoke(t)
                notified = pid in pages.TOLD
            except (ConnectorError, Exception) as exc:   # never keep the tokens because the provider call failed
                note = f'{p.name} could not be told ({exc}); the Atlas deleted its key anyway.'
        if pid in ('withings', 'concept2'):
            note = f'The Atlas deleted its key. The athlete can also remove the Atlas in their {p.name} account settings.'
        with LOCK, database() as db:
            db.execute('DELETE FROM connector_cache WHERE account_id=?', (a['id'],))
            db.execute('DELETE FROM connector_backoff WHERE account_id=?', (a['id'],))
            db.execute('DELETE FROM connector_accounts WHERE id=?', (a['id'],))
        return {'disconnected': True, 'provider_notified': notified, 'note': note, 'shelves_kept': True}

    @router.get('/connectors/athletes/{aid}/{pid}/items')
    def items(aid: str, pid: str, kind: str = Query(pattern='^(sleep|activity|weight)$'), days: int = Query(30, ge=1, le=90)):
        p = provider(pid)
        if kind not in p.kinds:
            raise HTTPException(422, f'{p.name} does not provide {kind} data.')
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            a = account(db, aid, pid)
        t = tokens_of(p, a)
        end = utc().date()
        start = end - dt.timedelta(days=days)
        try:
            with database() as db:
                rec = cached(db, a['id'], kind) if p.push_only else None
            found = p.list_items(t, kind, start, end, rec)
        except ConnectorError as exc:
            with LOCK, database() as db:
                db.execute('UPDATE connector_accounts SET last_error=?, updated_at=? WHERE id=?', (str(exc), ctx.now(), a['id']))
            raise HTTPException(502, str(exc)) from None
        with database() as db:
            done = {r['item_id']: dict(r) for r in db.execute(
                'SELECT i.* FROM connector_imports i JOIN atlas_shelves s ON s.id=i.shelf_id WHERE i.account_id=?', (a['id'],))}
        out = []
        for i in sorted(found, key=lambda x: x.date, reverse=True):
            row = i.public()
            if i.synthetic:
                row['title'] = 'SYNTHETIC ' + row['title']
            if kind == 'activity':
                row['suggested_event'] = mapping.suggested_event(i)
            imp = done.get(i.id)
            row['imported'] = {'role': imp['role'], 'shelf_id': imp['shelf_id']} if imp else None
            out.append(row)
        return {'provider': pid, 'kind': kind, 'items': out, 'from': start.isoformat(), 'to': end.isoformat(),
                'target': p.pipelines.get(kind), 'history_note': p.history_note, 'push_only': p.push_only}

    @router.post('/connectors/athletes/{aid}/{pid}/import', status_code=201)
    def import_items(aid: str, pid: str, body: ImportBody):
        p = provider(pid)
        if body.kind not in p.kinds:
            raise HTTPException(422, f'{p.name} does not provide {body.kind} data.')
        if body.role == 'testing' and len(body.item_ids) != 1:
            raise HTTPException(422, 'File exactly one testing session per round (owner rule: 1 testing file per round).')
        if body.kind == 'activity' and not (body.event or '').strip():
            raise HTTPException(422, 'Name the event, the same name for the baselines and the testing session.')
        with database() as db:
            ath = must(db, 'athletes', aid, 'Athlete')
            a = account(db, aid, pid)
        t = tokens_of(p, a)
        end = utc().date()
        try:
            with database() as db:
                rec = cached(db, a['id'], body.kind) if p.push_only else None
            found = {i.id: i for i in p.list_items(t, body.kind, end - dt.timedelta(days=body.days), end, rec)}
        except ConnectorError as exc:
            raise HTTPException(502, str(exc)) from None
        return file_items(aid, ath, pid, p.name, a['id'], found, body, p.ai_allowed)

    # ------------------------------------------------------------------ whole-account exports (exports.py)
    EXPORT_TTL_H = 24
    KIND_PART = {'sleep': 'P05/sleep', 'activity': 'P11/event', 'weight': 'P07/intake', 'hrv': None}

    def export_row(db, aid, eid):
        r = db.execute('SELECT * FROM connector_exports WHERE id=? AND athlete_id=?', (eid, aid)).fetchone()
        if r is None or r['expires_at'] < utc().isoformat():
            raise HTTPException(404, 'This file is no longer here (a file you add is kept 24 hours, one the athlete sends 30 days). Add it again.')
        return dict(r)

    def export_items(r):
        return {i['id']: Item(**i) for i in vault.open_(r['items'], r['id'])}

    def ingest(aid, stream, name, tz, via='coach', ttl_h=EXPORT_TTL_H, max_bytes=None):
        """Read a whole-account export: its sessions wait (sealed) for a person to file them, and the gateway keeps the
        original file encrypted with every value read from it."""
        tmp_dir = ctx.data_root / '_export_tmp'
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / f'{uuid4()}.upload'
        name = (name or 'export')[:200]
        try:
            size = 0
            with open(tmp, 'wb') as fh:
                while chunk := stream.read(8 * 1024 * 1024):
                    size += len(chunk)
                    if max_bytes and size > max_bytes:
                        raise HTTPException(413, f'The file is larger than {max_bytes // 1024 ** 2} MB.')
                    fh.write(chunk)
            try:
                try:
                    res = exports.read(tmp, name, tz[:64])
                except exports.ExportError:
                    if not labfiles.is_lab(tmp, name):
                        raise
                    res = labfiles.listing(name)
            except exports.ExportError as exc:
                gw.quarantine(aid, 'activity_file', str(exc), name=name, sha=file_sha(tmp))
                more = ' A CSV or TXT table from another device can be added under WEARABLES, where you say what each column is.' if name.lower().endswith(('.csv', '.txt', '.tsv')) else ''
                raise HTTPException(422, str(exc) + more) from None
            except Exception as exc:  # noqa: BLE001 - malformed archives must not 500
                gw.quarantine(aid, 'activity_file', f'Could not be read ({type(exc).__name__}).', name=name, sha=file_sha(tmp))
                raise HTTPException(422, f'Could not read this file: {type(exc).__name__}.') from None
            with database() as db:
                held = age_gate.held(db, aid)
            if not held:
                store = tmp.with_suffix('.store')
                os.replace(tmp, store)
                # a season of FIT files takes minutes: the upload answers first
                background(keep_original, aid, store, name, res, via, name='atlas-connector-original')
        finally:
            tmp.unlink(missing_ok=True)
        eid = str(uuid4())
        items = [i.__dict__ | {'raw': None} for i in res['items']]
        now = utc()
        with LOCK, database() as db:
            db.execute('DELETE FROM connector_exports WHERE expires_at < ?', (now.isoformat(),))
            db.execute('INSERT INTO connector_exports(id, athlete_id, source, source_name, filename, items, notes, ai_allowed, '
                       'synthetic, created_at, expires_at, via) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       (eid, aid, res['source'], res['source_name'], name, vault.seal(items, eid), json.dumps(res['notes']),
                        int(res['ai_allowed']), int(res['synthetic']), now.isoformat(),
                        (now + dt.timedelta(hours=ttl_h)).isoformat(), via))
        if via == 'athlete':
            auto.kick(aid)
            weather.queue(aid, res['items'])           # P08 (a coach's own upload: only the sessions they file, below)
        counts = {}
        for i in res['items']:
            counts[i.kind] = counts.get(i.kind, 0) + 1
        dates = sorted(i.date for i in res['items'])
        return {'export_id': eid, 'source': res['source'], 'source_name': res['source_name'], 'filename': name, 'counts': counts,
                'from': dates[0] if dates else None, 'to': dates[-1] if dates else None, 'notes': res['notes'],
                'ai_allowed': res['ai_allowed'], 'synthetic': res['synthetic'], 'targets': KIND_PART,
                'expires_in_h': ttl_h, 'via': via, 'received_at': now.isoformat()}

    def file_sha(path):
        h = hashlib.sha256()
        with open(path, 'rb') as fh:
            while block := fh.read(4 * 1024 * 1024):
                h.update(block)
        return h.hexdigest()

    def keep_original(aid, path, name, res, via):
        """The gateway's part of an upload. Whatever goes wrong here never loses the sessions the import window lists."""
        run = gw.run_start(aid, 'file', None, f'file from the {via}')
        try:
            got = gw.take_file(aid, path, name, res, via)
            gw.run_end(run, 'partial' if got.get('quarantined') else 'ok', got)
            look_at_pairs(aid)
        except Exception as exc:  # noqa: BLE001
            gw.run_end(run, 'failed', error=f'{type(exc).__name__}: {exc}')
            print(f'[atlas connectors] keeping an original: {type(exc).__name__}: {exc}', flush=True)
        finally:
            path.unlink(missing_ok=True)

    @router.post('/connectors/athletes/{aid}/exports', status_code=201)
    def upload_export(aid: str, upload: UploadFile = File(...), tz: str = Form('UTC')):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
        return ingest(aid, upload.file, upload.filename, tz)

    @router.get('/connectors/athletes/{aid}/exports/{eid}/items')
    def export_list(aid: str, eid: str, kind: str = Query(pattern='^(sleep|activity|weight|hrv)$'), days: int = Query(90, ge=1, le=3650)):
        with database() as db:
            r = export_row(db, aid, eid)
            done = {x['item_id']: dict(x) for x in db.execute(
                'SELECT i.* FROM connector_imports i JOIN atlas_shelves s ON s.id=i.shelf_id WHERE i.athlete_id=? AND i.account_id LIKE ?',
                (aid, 'export:%'))}
        found = [i for i in export_items(r).values() if i.kind == kind]
        last = max((i.date for i in found), default=None)
        start = (dt.date.fromisoformat(last) - dt.timedelta(days=days)).isoformat() if last else None
        out = []
        for i in sorted(found, key=lambda x: x.date, reverse=True):
            if start and i.date <= start:
                continue
            row = i.public()
            if i.synthetic and not row['title'].startswith('SYNTHETIC'):
                row['title'] = 'SYNTHETIC ' + row['title']
            if kind == 'activity':
                row['suggested_event'] = mapping.suggested_event(i)
            imp = done.get(i.id)
            row['imported'] = {'role': imp['role'], 'shelf_id': imp['shelf_id']} if imp else None
            out.append(row)
        return {'export_id': eid, 'source_name': r['source_name'], 'kind': kind, 'items': out, 'from': start or '', 'to': last or '',
                'target': KIND_PART.get(kind), 'notes': json.loads(r['notes'] or '[]'), 'ai_allowed': bool(r['ai_allowed']),
                'filable': kind in mapping.TARGET,
                'why_not': None if kind in mapping.TARGET else
                ('Listed only: the Atlas computes HRV from a recording, not from app scores (owner rule).' if kind == 'hrv'
                 else 'A P07 day also needs the foods: a weigh-in fills the day form instead.')}

    @router.post('/connectors/athletes/{aid}/exports/{eid}/import', status_code=201)
    def export_import(aid: str, eid: str, body: ImportBody):
        if body.role == 'testing' and len(body.item_ids) != 1:
            raise HTTPException(422, 'File exactly one testing session per round (owner rule: 1 testing file per round).')
        if body.kind == 'activity' and not (body.event or '').strip():
            raise HTTPException(422, 'Name the event, the same name for the baselines and the testing session.')
        with database() as db:
            ath = must(db, 'athletes', aid, 'Athlete')
            r = export_row(db, aid, eid)
        return file_items(aid, ath, r['source'], r['source_name'], f'export:{r["source"]}', export_items(r), body,
                          True, via='export')          # no-AI is decided per session (Oura nights, also via Apple Health)

    @router.post('/connectors/athletes/{aid}/exports/{eid}/used', status_code=201)
    def export_used(aid: str, eid: str, body: UsedBody):
        """A weigh-in that filled a P07 day the coach saved (the chat): recorded like a filed session, so it is not
        offered again and the athlete's folder shows it as imported."""
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            r = export_row(db, aid, eid)
            item = export_items(r).get(body.item_id)
            if item is None or item.kind != 'weight':
                raise HTTPException(404, 'This weigh-in is not in the export.')
            sh = db.execute('SELECT * FROM atlas_shelves WHERE id=? AND athlete_id=?', (body.shelf_id, aid)).fetchone()
            if sh is None or (sh['pipeline_id'], sh['module_id']) != ('P07', 'intake'):
                raise HTTPException(422, 'A weigh-in fills a P07 day: give the P07 shelf it was saved on.')
            account = f'export:{r["source"]}'
            if not db.execute('SELECT 1 FROM connector_imports WHERE account_id=? AND item_id=? AND athlete_id=?',
                              (account, item.id, aid)).fetchone():
                db.execute('INSERT INTO connector_imports VALUES(?,?,?,?,?,?,?,?,?)',
                           (str(uuid4()), account, aid, r['source'], item.id, 'weight', body.shelf_id, body.role, ctx.now()))
            if not r['ai_allowed'] or item.summary.get('no_ai'):      # Withings, Oura: the day the weigh-in filled stays out of AI too
                try:
                    pv = json.loads(sh['provenance'] or '{}')
                except ValueError:
                    pv = {}
                pv = {**(pv if isinstance(pv, dict) else {}), 'ai_allowed': False, 'provider': r['source_name'],
                      'ai_note': f"Weigh-in from {r['source_name']}, whose terms forbid using its data in AI."}
                db.execute('UPDATE atlas_shelves SET provenance=? WHERE id=?', (json.dumps(pv), body.shelf_id))
        return {'ok': True, 'item_id': item.id, 'shelf_id': body.shelf_id}

    @router.delete('/connectors/athletes/{aid}/exports/{eid}')
    def export_drop(aid: str, eid: str):
        with LOCK, database() as db:
            db.execute('DELETE FROM connector_exports WHERE id=? AND athlete_id=?', (eid, aid))
        return {'deleted': True}

    # ------------------------------------------------------------------ athlete drop link (drop_page.py)
    # A personal, revocable link per athlete. No login (owner rule): the unguessable token is the only key, it lets
    # someone SEND files to the coach, never read anything back. Files are read by exports.py and deleted; the sessions
    # wait in the coach's Incoming tray (DROP_TTL_H) until filed.
    DROP_TTL_H = 30 * 24
    # Over a season the coach imports now and then (owner 2026-12-08): what the athlete sends waits up to a year,
    # and the raw copy goes 30 days after it is imported (the data then lives on the athlete's shelves).
    WAIT_TTL_H = 366 * 24
    IMPORTED_TTL_H = 30 * 24
    DROP_MAX_BYTES = 2 * 1024 ** 3        # per request (Apple export.zip of several years can pass 1 GB)
    DROP_MAX_FILES = 5                    # per request
    # files per link per 24 h: room for a full instructions plan (every shelf, up to 7 baselines + 1 test, PSG pairs);
    # 30 stopped a 14-part plan half way (walkthrough 2026-12-08)
    DROP_DAILY = int(os.environ.get('ATLAS_DROP_DAILY_FILES') or 200)
    DROP_EXT = tuple(drop_page.ACCEPT.split(','))
    FITS = {'sleep': 'P05 Sleep', 'activity': 'P11 Event', 'weight': 'P07 (fills the day form)', 'hrv': 'listed only'}

    def _hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def drop_link(db, aid):
        r = db.execute('SELECT * FROM connector_drop_links WHERE athlete_id=? AND revoked_at IS NULL ORDER BY created_at DESC',
                       (aid,)).fetchone()
        return dict(r) if r else None

    def drop_out(r, request):
        if not r:
            return {'link': None}
        token = vault.open_(r['token'], r['token_hash'])['t']
        return {'link': f'{base_url(request)}/drop/{token}', 'created_at': r['created_at'], 'last_used_at': r['last_used_at'],
                'email': r['email'], 'delivery': json.loads(r['delivery']) if r['delivery'] else None}

    def drop_limits():
        return {'max_mb': DROP_MAX_BYTES // 1024 ** 2, 'max_files': DROP_MAX_FILES, 'per_day': DROP_DAILY,
                'types': list(DROP_EXT), 'kept_days': DROP_TTL_H // 24}

    @router.get('/connectors/droplinks/{aid}')
    def drop_get(aid: str, request: Request):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            r = drop_link(db, aid)
        return {**drop_out(r, request), 'folder_id': folder_id(aid), 'mail': mailer.status(), 'limits': drop_limits()}

    @router.post('/connectors/droplinks/{aid}', status_code=201)
    def drop_new(aid: str, body: DropBody, request: Request):
        """A new link; the previous one stops working."""
        email = (body.email or '').strip() or None
        if email and ('@' not in email or any(c in email for c in ' <>,;"\'')):
            raise HTTPException(422, 'That email address does not look right.')
        token = secrets.token_urlsafe(32)
        h = _hash(token)
        now = ctx.now()
        with LOCK, database() as db:
            ath = must(db, 'athletes', aid, 'Athlete')
            db.execute('UPDATE connector_drop_links SET revoked_at=? WHERE athlete_id=? AND revoked_at IS NULL', (now, aid))
            db.execute('INSERT INTO connector_drop_links VALUES(?,?,?,?,?,?,NULL,NULL,NULL)',
                       (h, aid, vault.seal({'t': token}, h), (body.tz or 'UTC')[:64], email, now))
        link = f'{base_url(request)}/drop/{token}'
        delivery = {'mode': 'none', 'sent': False}
        if email:
            msg = EmailMessage()
            msg['Subject'] = 'Your link to send training data to your coach'
            msg['To'] = email
            first = (ath['name'] or '').split()[0] if (ath['name'] or '').strip() else ''
            msg.set_content(f'Hi{" " + first if first else ""},\n\nYour coach uses {privacy.APP_NAME}. This is your '
                            f'personal page to send files from Garmin, WHOOP, Oura, Apple Health, Polar Flow or Fitbit. It explains '
                            f'how to download each file and what happens to it:\n\n{link}\n\nKeep the link to yourself. It works '
                            f'until your coach replaces it, and it cannot show your data to anyone.\n')
            delivery = mailer.send(msg)
            with LOCK, database() as db:
                db.execute('UPDATE connector_drop_links SET delivery=? WHERE token_hash=?', (json.dumps(delivery), h))
        with database() as db:
            r = drop_link(db, aid)
        return {**drop_out(r, request), 'folder_id': folder_id(aid), 'delivery': delivery, 'mail': mailer.status(), 'limits': drop_limits()}

    @router.delete('/connectors/droplinks/{aid}')
    def drop_revoke(aid: str):
        with LOCK, database() as db:
            n = db.execute('UPDATE connector_drop_links SET revoked_at=? WHERE athlete_id=? AND revoked_at IS NULL',
                           (ctx.now(), aid)).rowcount
        return {'revoked': n}

    @router.get('/connectors/athletes/{aid}/incoming')
    def incoming(aid: str):
        """Files the athlete sent through the drop link, newest first, with what each holds."""
        now = utc().isoformat()
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            rows = [dict(r) for r in db.execute(
                "SELECT * FROM connector_exports WHERE athlete_id=? AND via='athlete' AND expires_at>=? ORDER BY created_at DESC",
                (aid, now))]
            done = {x['item_id'] for x in db.execute(
                'SELECT i.item_id FROM connector_imports i JOIN atlas_shelves s ON s.id=i.shelf_id WHERE i.athlete_id=? '
                'AND i.account_id LIKE ?', (aid, 'export:%'))}
        out, seen = [], set()     # the same export sent twice (e.g. on the P07 and P11 shelves): its nights wait once
        for r in rows:
            items = export_items(r).values()
            counts, filed, unfiled = {}, 0, {}
            for i in items:
                counts[i.kind] = counts.get(i.kind, 0) + 1
                filed += i.id in done
                if i.id not in done and i.id not in seen:
                    unfiled[i.kind] = unfiled.get(i.kind, 0) + 1
            seen.update(i.id for i in items)
            dates = sorted(i.date for i in items)
            out.append({'export_id': r['id'], 'source': r['source'], 'source_name': r['source_name'], 'filename': r['filename'],
                        'received_at': r['created_at'], 'expires_at': r['expires_at'], 'counts': counts, 'filed': filed, 'unfiled': unfiled,
                        'from': dates[0] if dates else None, 'to': dates[-1] if dates else None,
                        'fits': {k: FITS[k] for k in counts}, 'ai_allowed': bool(r['ai_allowed']),
                        'synthetic': bool(r['synthetic']), 'notes': json.loads(r['notes'] or '[]')})
        return {'incoming': out}

    def drop_row(token):
        if not token or len(token) > 100:
            return None
        with database() as db:
            r = db.execute('SELECT * FROM connector_drop_links WHERE token_hash=?', (_hash(token),)).fetchone()
            if r is None or r['revoked_at']:
                return None
            r = dict(r)
            r['athlete_name'] = (db.execute('SELECT name FROM athletes WHERE id=?', (r['athlete_id'],)).fetchone() or {'name': ''})['name']
        return r

    def drop_ai_note(aid):
        with database() as db:
            off = privacy.ai_off(db, aid)
        return privacy.ai_text(off) + ('' if off else ' Oura and Withings data is never sent to the AI.')

    def inbox_dir():
        d = ctx.data_root / '_athlete_inbox'
        d.mkdir(parents=True, exist_ok=True)
        return d

    def inbox_sweep(db):
        now = utc().isoformat()
        for x in db.execute('SELECT id FROM athlete_inbox WHERE expires_at < ? AND deleted_at IS NULL', (now,)).fetchall():
            shutil.rmtree(inbox_dir() / x['id'], ignore_errors=True)
            db.execute('UPDATE athlete_inbox SET deleted_at=? WHERE id=?', (now, x['id']))

    def import_batches(aid):
        """The athlete's coach Imports, oldest first: Coach test 1, 2, ... (owner 2026-12-12)."""
        with database() as db:
            return [x[0] for x in db.execute(
                "SELECT COALESCE(import_batch, substr(imported_at,1,16)) b, MIN(imported_at) m FROM athlete_inbox "
                "WHERE athlete_id=? AND imported_at IS NOT NULL AND kind='file' GROUP BY b ORDER BY m", (aid,))]

    def drop_form(r, token, face='', lift_error='', lift_done=''):
        since = (utc() - dt.timedelta(hours=DROP_TTL_H)).isoformat()
        with database() as db:
            sent = {f"{x['pipeline_id']}/{x['module_id']}": x['n'] for x in db.execute(
                'SELECT pipeline_id, module_id, COUNT(*) n FROM athlete_inbox WHERE athlete_id=? AND received_at>=? '
                'AND pipeline_id IS NOT NULL GROUP BY pipeline_id, module_id', (r['athlete_id'], since))}
            team = db.execute('SELECT t.name FROM athletes a JOIN teams t ON t.id=a.team_id WHERE a.id=?',
                              (r['athlete_id'],)).fetchone()
            rows = [dict(x) for x in db.execute("SELECT * FROM athlete_inbox WHERE athlete_id=? AND kind='file' AND deleted_at IS NULL "
                                                'AND received_at>=?', (r['athlete_id'], since))]
        trials = {}
        for t in trials_of(rows):
            trials.setdefault(f"{t['pipeline_id']}/{t['module_id']}", []).append(t)
        with database() as db:
            plan = latest_plan(db, r['athlete_id'])
            msgs = messages_of(db, r['athlete_id'])
            cstate = checkin_state(db, r['athlete_id'], plan)
            choices = privacy.state(db, r['athlete_id'])
            choices['signup'] = signup.enabled() and not age_gate.is_minor(db, r['athlete_id'])
            choices['parent_decides'] = choices['set_by'] == 'parent' and choices['ai_off'] and age_gate.is_minor(db, r['athlete_id'])
        return drop_page.form(r['athlete_name'], token, DROP_MAX_BYTES // 1024 ** 2, DROP_MAX_FILES, drop_ai_note(r['athlete_id']),
                              athlete_folder.shelves(), sent, team['name'] if team else '', trials, plan,
                              folder_id=folder_id(r['athlete_id']), messages=msgs, token_for_msg=token, checkin_state=cstate, face=face,
                              apps=apps_state(r['athlete_id']), tz=r.get('tz') or 'UTC', batches=import_batches(r['athlete_id']),
                              lifts=lift_card(r['athlete_id'], token, lift_error, lift_done), privacy_state=choices,
                              questions=None if token == 'coach-view' else open_questions(r['athlete_id']),
                              muse=muse_live.enabled() and token != 'coach-view', muse_waiting=muse_live.waiting())

    # ------------------------------------------------------------------ face scan lock (owner 2026-12-10). See face_lock.py.
    FACE_COOKIE = 'atlas_face'

    def face_template(db, aid):
        row = db.execute('SELECT * FROM athlete_faces WHERE athlete_id=?', (aid,)).fetchone()
        return dict(row) if row and (row['last_match_at'] or row['created_at']) >= face_cutoff() else None

    def verify_way(db, aid):
        """How this athlete opens their page: 'face', 'pin', or None when they have not chosen yet."""
        if face_template(db, aid):
            return 'face'
        return 'pin' if db.execute('SELECT 1 FROM athlete_pins WHERE athlete_id=?', (aid,)).fetchone() else None

    def verify_note(db, aid, choice, consent=None):
        """Proof of what the athlete chose and agreed to, kept with the athlete."""
        db.execute('INSERT INTO athlete_verify_choices VALUES(?,?,?,?,?)', (str(uuid4()), aid, ctx.now(), choice, json.dumps(consent) if consent else None))

    def face_cutoff():
        return (utc() - dt.timedelta(days=face_lock.keep_days())).isoformat()

    def face_expire():
        """Delete every face template that opened or closed nothing for 12 months (privacy policy, section 8), with its
        sessions and tries. Runs with the hourly check and before a template is read, so an old one is never used."""
        cut = face_cutoff()
        with LOCK, database() as db:
            old = [x[0] for x in db.execute('SELECT athlete_id FROM athlete_faces WHERE COALESCE(last_match_at, created_at) < ?', (cut,))]
            for aid in old:
                for t in ('athlete_faces', 'athlete_face_sessions', 'athlete_face_tries'):
                    db.execute(f'DELETE FROM {t} WHERE athlete_id=?', (aid,))
        for aid in old:
            security_event(aid, 'face_expired')
        return old

    def face_session(request, token, aid):
        sid = request.cookies.get(FACE_COOKIE) or ''
        if not sid or len(sid) > 100:
            return None
        with database() as db:
            row = db.execute('SELECT * FROM athlete_face_sessions WHERE sid_hash=? AND athlete_id=? AND ended_at IS NULL AND expires_at>?',
                             (_hash(sid), aid, ctx.now())).fetchone()
        return dict(row) if row else None

    def face_gate(request, r, token):
        """None when the athlete may use their Atlas: the lock is off, or they scanned their face or typed their PIN in this browser."""
        if not face_lock.enabled() or face_session(request, token, r['athlete_id']):
            return None
        return 'locked'

    def face_open_session(resp, request, token, aid):
        sid = secrets.token_urlsafe(32)
        now = utc()
        with LOCK, database() as db:
            db.execute('INSERT INTO athlete_face_sessions VALUES(?,?,?,?,NULL,NULL)',
                       (_hash(sid), aid, now.isoformat(), (now + dt.timedelta(hours=FACE_SESSION_H)).isoformat()))
        resp.set_cookie(FACE_COOKIE, sid, max_age=FACE_SESSION_H * 3600, path=f'/drop/{token}', httponly=True,
                        secure=request.url.scheme == 'https' or request.headers.get('x-forwarded-proto') == 'https', samesite='strict')
        return resp

    def face_try(aid, ok, what):
        with LOCK, database() as db:
            db.execute('INSERT INTO athlete_face_tries VALUES(?,?,?,?,?)', (str(uuid4()), aid, ctx.now(), int(ok), what))

    def face_wait(aid):
        since = (utc() - dt.timedelta(minutes=15)).isoformat()
        with database() as db:
            n = db.execute('SELECT COUNT(*) FROM athlete_face_tries WHERE athlete_id=? AND ok=0 AND at>?', (aid, since)).fetchone()[0]
        if n >= FACE_TRIES:
            raise HTTPException(429, 'Too many scans that did not match. Wait 15 minutes, or ask your coach to reset your face scan.')

    def face_descriptors(body):
        out = [face_lock.clean(d) for d in body.descriptors]
        if any(d is None for d in out):
            raise HTTPException(422, 'The face scan did not come through. Scan again.')
        return out

    def face_check(aid, body, what):
        face_wait(aid)
        ds = face_descriptors(body)
        with database() as db:
            row = face_template(db, aid)
        if row is None:
            raise HTTPException(409, 'No face scan is set up for this Atlas yet. Reload the page to set it up.')
        tpl = vault.open_(row['template'], f'face:{aid}')['scans']
        ok = face_lock.best(tpl, ds[0]) <= face_lock.threshold()
        face_try(aid, ok, what)
        if not ok:
            raise HTTPException(403, "That face doesn't match the face scan of this Atlas. Try again in good light, facing the camera.")
        with LOCK, database() as db:
            db.execute('UPDATE athlete_faces SET last_match_at=? WHERE athlete_id=?', (ctx.now(), aid))

    def security_event(aid, kind, detail=''):
        """Security plan item 4: record a face-scan change and email the athlete (when an address and SMTP are set)."""
        with LOCK, database() as db:
            db.execute('CREATE TABLE IF NOT EXISTS security_events(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, '
                       'athlete_id TEXT, kind TEXT NOT NULL, detail TEXT, emailed INTEGER NOT NULL DEFAULT 0)')
            cur = db.execute('INSERT INTO security_events(at, athlete_id, kind, detail) VALUES(?,?,?,?)', (ctx.now(), aid, kind, detail[:200]))
            eid = cur.lastrowid
            r = db.execute("SELECT d.email, a.name FROM connector_drop_links d JOIN athletes a ON a.id=d.athlete_id "
                           "WHERE d.athlete_id=? AND d.email IS NOT NULL AND d.email<>'' ORDER BY d.created_at DESC LIMIT 1", (aid,)).fetchone()
        if not r:
            return
        what = {'face_enrolled': ('face scan', 'set up just now'), 'face_reset': ('face scan', 'reset by your coach just now'),
                'face_expired': ('face scan', 'deleted by itself because it was not used for 12 months'),
                'pin_set': ('PIN', 'set just now'), 'pin_reset': ('PIN', 'reset by your coach just now')}.get(kind)
        if not what:                     # age and parent events are recorded, not emailed as a face-scan notice
            return

        def run():
            res = mailer.send(mailer.compose_security(r['email'], r['name'] or '', *what))
            if res.get('sent'):
                with LOCK, database() as db:
                    db.execute('UPDATE security_events SET emailed=1 WHERE id=?', (eid,))
        background(run, name='atlas-security-mail')

    def drop_or_410(token):
        r = drop_row(token)
        if r is None:
            raise HTTPException(410, 'This link no longer works. Ask your coach for a new one.')
        return r

    @app.post('/drop/{token}/face/enrol', include_in_schema=False)
    def face_enrol(token: str, body: FaceBody, request: Request):
        r = drop_or_410(token)
        aid = r['athlete_id']
        if not body.consent:
            raise HTTPException(422, 'Tick the box to agree before the face scan is kept.')
        with database() as db:
            if not age_gate.face_allowed(db, aid):
                raise HTTPException(403, 'A parent or legal guardian has not agreed to the face scan.')
        face_expire()
        face_wait(aid)
        ds = face_descriptors(body)
        if len(ds) < face_lock.ENROL_SCANS:
            raise HTTPException(422, f'The set-up needs {face_lock.ENROL_SCANS} scans.')
        if not face_lock.consistent(ds):
            face_try(aid, False, 'enrol')
            raise HTTPException(422, 'The scans do not look like the same face. Hold still, face the camera, and start again.')
        with LOCK, database() as db:
            if verify_way(db, aid):
                raise HTTPException(409, 'A face scan or PIN is already set up for this Atlas. Ask your coach to reset it to choose again.')
            db.execute('INSERT INTO athlete_faces VALUES(?,?,?,?,?,NULL)',
                       (aid, vault.seal({'scans': ds}, f'face:{aid}'), len(ds), ctx.now(), ctx.now()))
            verify_note(db, aid, 'face', {'version': drop_page.FACE_CONSENT_VERSION, 'text': drop_page.FACE_CONSENT, 'kept': drop_page.face_facts()})
        face_try(aid, True, 'enrol')
        security_event(aid, 'face_enrolled', client_ip(request))
        return face_open_session(JSONResponse({'ok': True}, status_code=201), request, token, aid)

    @app.post('/drop/{token}/face/unlock', include_in_schema=False)
    def face_unlock(token: str, body: FaceBody, request: Request):
        r = drop_or_410(token)
        face_check(r['athlete_id'], body, 'unlock')
        return face_open_session(JSONResponse({'ok': True}), request, token, r['athlete_id'])

    def face_end(request, token, aid, how):
        sid = request.cookies.get(FACE_COOKIE) or ''
        with LOCK, database() as db:
            db.execute('UPDATE athlete_face_sessions SET ended_at=?, ended_how=? WHERE sid_hash=? AND athlete_id=? AND ended_at IS NULL',
                       (ctx.now(), how, _hash(sid), aid))
        resp = JSONResponse({'ok': True})
        resp.delete_cookie(FACE_COOKIE, path=f'/drop/{token}')
        return resp

    @app.post('/drop/{token}/face/logout', include_in_schema=False)
    def face_logout(token: str, body: FaceBody, request: Request):
        """Owner 2026-12-10: logging out takes a second face scan."""
        r = drop_or_410(token)
        if not face_session(request, token, r['athlete_id']):
            raise HTTPException(401, 'You are already logged out.')
        face_check(r['athlete_id'], body, 'logout')
        return face_end(request, token, r['athlete_id'], 'scan')

    @app.post('/drop/{token}/face/forget', include_in_schema=False)
    def face_forget(token: str, request: Request):
        """The athlete withdraws consent: the template and every session go; the next visit asks to choose again, face scan or PIN."""
        r = drop_or_410(token)
        aid = r['athlete_id']
        if not face_session(request, token, aid):
            raise HTTPException(401, 'Open your Atlas with your face scan first.')
        resp = face_end(request, token, aid, 'deleted')
        with LOCK, database() as db:
            if db.execute('DELETE FROM athlete_faces WHERE athlete_id=?', (aid,)).rowcount:
                verify_note(db, aid, 'face_withdrawn')
            db.execute('UPDATE athlete_face_sessions SET ended_at=?, ended_how=? WHERE athlete_id=? AND ended_at IS NULL', (ctx.now(), 'deleted', aid))
        return resp

    # ---- the PIN, for athletes who do not want a face scan (owner 2026-12-25). See pin_lock.py. Same sessions, same page.
    def verify_page(r, token, error='', code=200):
        """Choose a face scan or a PIN, or open the page with the one that was chosen."""
        with database() as db:
            way, face_ok = verify_way(db, r['athlete_id']), age_gate.face_allowed(db, r['athlete_id'])
        html = (drop_page.face_page(r['athlete_name'], token) if way == 'face' else drop_page.pin_page(r['athlete_name'], token, error)
                if way == 'pin' else drop_page.choose_page(r['athlete_name'], token, face_ok, error))
        return HTMLResponse(html, status_code=code, headers=FACE_HEADERS)

    async def pin_form(token, request):
        if not face_lock.enabled():
            raise HTTPException(404, 'Not found.')
        return drop_or_410(token), await request.form(max_files=0, max_fields=4)

    def pin_opened(request, token, aid):
        return face_open_session(RedirectResponse(f'/drop/{token}', status_code=303), request, token, aid)

    def pin_save(r, token, form, request):
        aid = r['athlete_id']
        try:
            pin = pin_lock.clean(form.get('pin'), form.get('again'))
        except ValueError as exc:
            return verify_page(r, token, str(exc), 422)
        face_expire()
        sealed = vault.seal(pin_lock.make(pin), f'pin:{aid}')
        with LOCK, database() as db:
            taken = verify_way(db, aid)
            if not taken:
                db.execute('INSERT INTO athlete_pins VALUES(?,?,?,NULL)', (aid, sealed, ctx.now()))
                verify_note(db, aid, 'pin')
        if taken:
            return verify_page(r, token, '', 409)
        security_event(aid, 'pin_set', client_ip(request))
        return pin_opened(request, token, aid)

    def pin_check(r, token, form, request):
        aid, now, tid = r['athlete_id'], utc(), str(uuid4())
        with LOCK, database() as db:                 # the try is counted before the PIN is checked: parallel guesses count too
            row = db.execute('SELECT pin FROM athlete_pins WHERE athlete_id=?', (aid,)).fetchone()
            wrong = [db.execute("SELECT COUNT(*) FROM athlete_face_tries WHERE athlete_id=? AND what='pin' AND ok=0 AND at>?",
                                (aid, (now - ago).isoformat())).fetchone()[0] for ago in (dt.timedelta(minutes=15), dt.timedelta(hours=24))]
            wait = wrong[0] >= pin_lock.TRIES_SHORT or wrong[1] >= pin_lock.TRIES_DAY
            if row and not wait:
                db.execute('INSERT INTO athlete_face_tries VALUES(?,?,?,0,?)', (tid, aid, ctx.now(), 'pin'))
        if row is None:
            return verify_page(r, token, '', 409)
        if wait:
            return verify_page(r, token, 'Too many wrong PINs. ' + ('Wait until tomorrow' if wrong[1] >= pin_lock.TRIES_DAY else 'Wait 15 minutes')
                               + ', or ask your coach to reset it.', 429)
        if not pin_lock.matches(vault.open_(row['pin'], f'pin:{aid}'), form.get('pin')):
            return verify_page(r, token, 'That PIN is not right. Try again.', 403)
        with LOCK, database() as db:
            db.execute('UPDATE athlete_face_tries SET ok=1 WHERE id=?', (tid,))
            db.execute('UPDATE athlete_pins SET last_match_at=? WHERE athlete_id=?', (ctx.now(), aid))
        return pin_opened(request, token, aid)

    @app.post('/drop/{token}/pin/set', include_in_schema=False)
    async def pin_set(token: str, request: Request):
        r, form = await pin_form(token, request)
        return await run_in_threadpool(pin_save, r, token, form, request)

    @app.post('/drop/{token}/pin/open', include_in_schema=False)
    async def pin_open(token: str, request: Request):
        r, form = await pin_form(token, request)
        return await run_in_threadpool(pin_check, r, token, form, request)

    @app.post('/drop/{token}/pin/{what}', include_in_schema=False)
    def pin_leave(token: str, what: Literal['logout', 'change'], request: Request):
        """Log out, or delete the PIN and choose again. Only from an open page."""
        r = drop_or_410(token)
        aid = r['athlete_id']
        if not face_session(request, token, aid):
            return RedirectResponse(f'/drop/{token}', status_code=303)
        face_end(request, token, aid, 'pin' if what == 'logout' else 'deleted')
        if what == 'change':
            with LOCK, database() as db:
                db.execute('DELETE FROM athlete_pins WHERE athlete_id=?', (aid,))
                db.execute('UPDATE athlete_face_sessions SET ended_at=?, ended_how=? WHERE athlete_id=? AND ended_at IS NULL', (ctx.now(), 'deleted', aid))
        resp = RedirectResponse(f'/drop/{token}', status_code=303)
        resp.delete_cookie(FACE_COOKIE, path=f'/drop/{token}')
        return resp

    @router.get('/athletes/{aid}/face-scan')
    def face_state(aid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            row, way = face_template(db, aid), verify_way(db, aid)
            pin = db.execute('SELECT created_at, last_match_at FROM athlete_pins WHERE athlete_id=?', (aid,)).fetchone()
            live = db.execute('SELECT COUNT(*) FROM athlete_face_sessions WHERE athlete_id=? AND ended_at IS NULL AND expires_at>?',
                              (aid, ctx.now())).fetchone()[0]
        used = row or pin
        return {'lock_on': face_lock.enabled(), 'way': way, 'set_up': bool(row), 'consent_at': row['consent_at'] if row else None,
                'pin_at': pin['created_at'] if pin else None, 'last_match_at': used['last_match_at'] if used else None, 'open_sessions': live}

    @router.delete('/athletes/{aid}/face-scan')
    def face_reset(aid: str):
        """The coach resets an athlete's face scan or PIN (new phone, scans that no longer match, forgotten PIN): the next visit
        asks to choose again."""
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            n = db.execute('DELETE FROM athlete_faces WHERE athlete_id=?', (aid,)).rowcount
            p = db.execute('DELETE FROM athlete_pins WHERE athlete_id=?', (aid,)).rowcount
            db.execute('UPDATE athlete_face_sessions SET ended_at=?, ended_how=? WHERE athlete_id=? AND ended_at IS NULL', (ctx.now(), 'reset', aid))
            db.execute('DELETE FROM athlete_face_tries WHERE athlete_id=?', (aid,))
        if n or p:
            security_event(aid, 'face_reset' if n else 'pin_reset')
        return {'reset': bool(n or p)}

    # ---- age and a parent's written agreement (owner 2026-12-24 and 25, age_gate.py)
    AGE_PAGE = re.compile(r'^/(drop|checkin|connect)/([A-Za-z0-9_-]{20,100})(/.*)?$')
    AGE_FREE = ('/age', '/signup', '/signup/where', '/manifest.webmanifest', '/face/unlock', '/face/logout', '/face/forget', '/pin/open', '/pin/logout', '/pin/change')

    def page_athlete(kind, token):
        if kind == 'drop':
            r = drop_row(token)
        elif kind == 'connect':
            r = invite_row(token)
        else:
            with database() as db:
                r = db.execute('SELECT athlete_id FROM atlas_checkin_requests WHERE token=?', (token,)).fetchone()
        return r['athlete_id'] if r else None

    def age_view(aid, base, error='', code=None):
        with database() as db:
            name = (db.execute('SELECT name FROM athletes WHERE id=?', (aid,)).fetchone() or {'name': ''})['name']
            row, first = age_gate.row_of(db, aid), (name.split() or [''])[0]
            html = (signup.where_page(first, base, signup.status(db, aid), error) if age_gate.is_open(db, aid)
                    else age_gate.athlete_page(age_gate.status_of(row), first, base, error))
        return HTMLResponse(html, status_code=code or 200, headers=DROP_HEADERS)

    def age_closed(kind, token, rest, request):
        """The page to show instead, or None when this page may open."""
        aid = page_athlete(kind, token)
        if aid is None or rest in AGE_FREE:
            return None
        with database() as db:
            if age_gate.is_open(db, aid) and signup.is_open(db, aid):
                return None
            locked = kind == 'drop' and face_lock.enabled() and verify_way(db, aid) is not None
        if locked and not face_session(request, token, aid):
            return None                              # set up before the age question existed: the face scan or PIN comes first, as on every visit
        return age_view(aid, f'/{kind}/{token}', code=200 if request.method == 'GET' and not rest else 403)

    @app.middleware('http')
    async def age_first(request: Request, call_next):
        m = AGE_PAGE.match(request.url.path) if age_gate.enabled() or signup.enabled() else None
        if m:
            stop = await run_in_threadpool(age_closed, m[1], m[2], (m[3] or '').rstrip('/'), request)
            if stop is not None:
                return stop
        return await call_next(request)

    def age_athlete(kind, token, request, on=age_gate.enabled):
        aid = page_athlete(kind, token) if kind in ('drop', 'checkin', 'connect') and on() else None
        if aid is None:
            raise HTTPException(404, 'Not found.')
        if kind == 'drop' and face_lock.enabled():
            with database() as db:
                known = verify_way(db, aid) is not None
            if known and not face_session(request, token, aid):
                raise HTTPException(401, 'Open your Atlas with your face scan or PIN first.')
        return aid

    @app.post('/{kind}/{token}/age', include_in_schema=False)
    async def age_answer(kind: str, token: str, request: Request):
        aid = age_athlete(kind, token, request)
        form = await request.form(max_files=0, max_fields=4)
        try:
            birth = age_gate.clean_birth(form.get('month'), form.get('year'))
        except ValueError as exc:
            return age_view(aid, f'/{kind}/{token}', str(exc), 422)
        with LOCK, database() as db:
            state = age_gate.save_birth(db, aid, birth, ctx.now())
            if state in age_gate.HELD:               # a face scan set up earlier by someone under 18 goes now
                drop_face(db, aid)
        return RedirectResponse(f'/{kind}/{token}', status_code=303)

    # ---- agreement at sign-up, with a signed section for Washington and Illinois (owner 2026-12-25, signup.py)
    async def signup_form(kind, token, request):
        aid = age_athlete(kind, token, request, signup.enabled)
        with database() as db:
            if not age_gate.is_open(db, aid):
                raise HTTPException(403, 'Answer the age question on your page first.')
            if age_gate.is_minor(db, aid):
                raise HTTPException(409, 'Under 18 your parent or legal guardian agrees for you, on paper.')
            name = db.execute('SELECT name FROM athletes WHERE id=?', (aid,)).fetchone()['name']
        return aid, (name.split() or [''])[0], dict(await request.form(max_files=0, max_fields=20))

    def had_face(db, aid):
        return db.execute('SELECT 1 FROM athlete_faces WHERE athlete_id=?', (aid,)).fetchone() is not None

    def signup_html(html, code=200):
        return HTMLResponse(html, status_code=code, headers=DROP_HEADERS)

    @app.post('/{kind}/{token}/signup/where', include_in_schema=False)
    async def signup_where(kind: str, token: str, request: Request):
        aid, first, form = await signup_form(kind, token, request)
        try:
            signup.clean_places(form)
        except signup.Again as exc:
            return signup_html(signup.where_page(first, f'/{kind}/{token}', 'none', str(exc)), 422)
        only = {k: v for k, v in form.items() if k == 'live' or k.startswith('train_')}
        return signup_html(signup.agree_page(first, f'/{kind}/{token}', only))

    @app.post('/{kind}/{token}/signup', include_in_schema=False)
    async def signup_join(kind: str, token: str, request: Request):
        aid, first, form = await signup_form(kind, token, request)
        base = f'/{kind}/{token}'
        try:
            signup.clean_places(form)
        except signup.Again as exc:
            return signup_html(signup.where_page(first, base, 'none', str(exc)), 422)
        try:
            record = signup.clean(form)
        except signup.Again as exc:
            return signup_html(signup.agree_page(first, base, form, str(exc)), 422)
        illinois = any(x['state'] == 'IL' for x in record['signed'])
        with LOCK, database() as db:
            before = signup.current(db, aid)
            signed = before and any(x['state'] == 'IL' for x in before['record'].get('signed', []))
            signup.join(db, aid, record, ctx.now())
            if illinois and not signed and had_face(db, aid):              # a face scan made before the Illinois section was signed goes: choose again
                drop_face(db, aid)
        security_event(aid, 'signup_agreed', client_ip(request))
        return RedirectResponse(base, status_code=303)

    @app.get('/drop/{token}/signup', include_in_schema=False)
    def signup_again(token: str, request: Request):
        """Moved, or wants to read and sign again."""
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        with database() as db:
            if not signup.enabled() or not age_gate.is_open(db, r['athlete_id']) or age_gate.is_minor(db, r['athlete_id']):
                return RedirectResponse(f'/drop/{token}', status_code=303)
        return signup_html(signup.where_page('', f'/drop/{token}'))

    @app.get('/drop/{token}/signup/record', include_in_schema=False)
    def signup_mine(token: str, request: Request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        with database() as db:
            return signup_html(signup.record_page(r['athlete_name'], signup.rows(db, r['athlete_id']), f'/drop/{token}'))

    @app.post('/drop/{token}/signup/leave', include_in_schema=False)
    def signup_leave(token: str, request: Request):
        """The athlete takes the agreement back: the page closes, nothing new is added, nothing goes to the AI, the face scan goes."""
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        aid = r['athlete_id']
        with LOCK, database() as db:
            if signup.enabled() and not age_gate.is_minor(db, aid) and signup.status(db, aid) in ('joined', 'renew'):
                signup.leave(db, aid, ctx.now())
                if had_face(db, aid):                # a PIN stays, so the closed page keeps its lock
                    verify_note(db, aid, 'face_withdrawn')
                    drop_face(db, aid)
        security_event(aid, 'signup_taken_back')
        return RedirectResponse(f'/drop/{token}', status_code=303)

    @router.get('/athletes/{aid}/signup')
    def signup_state(aid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            now, minor, all_rows = signup.current(db, aid), age_gate.is_minor(db, aid), signup.rows(db, aid)
            out = {'check_on': signup.enabled(), 'status': 'paper' if minor else signup.status(db, aid), 'agreements': len(all_rows)}
        if now and now['event'] == 'joined':
            x = now['record']
            out |= {'at': now['at'], 'version': now['version'], 'places': [signup.PLACES[p] for p in x['places']], 'ai_at_signup': x['ai']['yes'],
                    'signed': [{'state': signup.SIGNED[s['state']][0], 'name': s['name'], 'version': s['version']} for s in x['signed']]}
        elif now:
            out['at'] = now['at']
        return out

    @router.get('/athletes/{aid}/signup/record', include_in_schema=False)
    def signup_record(aid: str):
        with database() as db:
            name = must(db, 'athletes', aid, 'Athlete')['name']
            return signup_html(signup.record_page(name, signup.rows(db, aid)))

    def drop_face(db, aid):
        for t in ('athlete_faces', 'athlete_face_sessions', 'athlete_face_tries'):
            db.execute(f'DELETE FROM {t} WHERE athlete_id=?', (aid,))

    @router.get('/athletes/{aid}/age')
    def age_state(aid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            r = age_gate.row_of(db, aid)
        out = {'check_on': age_gate.enabled(), 'status': age_gate.status_of(r)}
        if r:
            out |= {k: r[k] for k in ('answered_at', 'talked_with', 'talked_by', 'talked_on', 'parent_name', 'relation', 'signed_on',
                                      'refused_by', 'decided_at')}
            out |= {'states': json.loads(r['consent'] or '{}').get('states', []), 'face_ok': bool(r['face_ok']), 'under_13': bool(r['under_13']), 'birth_known': bool(r['birth_month']),
                    'age': age_gate.age_from(r['birth_month']) if r['birth_month'] else None}
        return out

    @router.put('/athletes/{aid}/age/agreement')
    def age_agreement(aid: str, body: ParentAgreementBody):
        """Records that the company talked with a parent, decided yes and has the signed paper with its choices; or a no."""
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            if not age_gate.is_minor(db, aid):
                raise HTTPException(409, 'No parent\'s agreement can be recorded: this athlete has not given an age under 18.')
            if body.received:
                if not (body.company_agreed and body.company_has_paper):
                    raise HTTPException(422, f'First {privacy.COMPANY} has to talk with the parent, decide yes and have the signed agreement.')
                try:
                    agreement = age_gate.clean_agreement(age_gate.row_of(db, aid), body.model_dump())
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
                age_gate.record(db, aid, agreement, body.ai, body.face, ctx.now())
            else:
                age_gate.refuse(db, aid, body.refused_by, ctx.now())
            if not (body.received and body.face):
                drop_face(db, aid)
        security_event(aid, 'parent_agreed' if body.received else f'{body.refused_by}_declined')
        return age_state(aid)

    @router.delete('/athletes/{aid}/age')
    def age_reset(aid: str):
        """Clears a wrong answer, with any agreement: the athlete is asked again the next time."""
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            n = db.execute('DELETE FROM athlete_age WHERE athlete_id=?', (aid,)).rowcount
        if n:
            security_event(aid, 'age_reset')
        return {'reset': bool(n)}

    # ---- privacy choices (2026-12-24): leave one athlete out of AI, set by the athlete or by the coach. See privacy.py.
    @app.post('/drop/{token}/privacy', include_in_schema=False)
    async def drop_privacy(token: str, request: Request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        want = str((await request.form(max_files=0, max_fields=4)).get('ai') or '')
        if want not in ('on', 'off'):
            raise HTTPException(422, 'Choose on or off.')
        with LOCK, database() as db:
            try:
                privacy.set_ai(db, r['athlete_id'], want == 'off', 'athlete', ctx.now())
            except privacy.AthleteDecides as exc:
                raise HTTPException(409, str(exc)) from exc
            signup.add(db, r['athlete_id'], f'ai_{want}', ctx.now(), {'text': signup.ai_box()})
        return RedirectResponse(f'/drop/{token}#privacy', status_code=303)

    @router.get('/athletes/{aid}/privacy')
    def privacy_get(aid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            return privacy.state(db, aid) | {'held': age_gate.held(db, aid) or (signup.AI_WAITS if signup.ai_waits(db, aid) else None)}

    @router.put('/athletes/{aid}/privacy')
    def privacy_put(aid: str, body: PrivacyBody):
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            if not body.ai_off and signup.ai_waits(db, aid):
                raise HTTPException(409, signup.AI_WAITS)
            try:
                return privacy.set_ai(db, aid, body.ai_off, 'coach', ctx.now())
            except privacy.AthleteDecides as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.get('/drop/{token}', include_in_schema=False)
    def drop_landing(token: str, request: Request):
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return verify_page(r, token)
        with database() as db:
            way = verify_way(db, r['athlete_id']) if face_lock.enabled() else ''
        return HTMLResponse(drop_form(r, token, face=way or ''), headers=FACE_HEADERS if face_lock.enabled() else DROP_HEADERS)

    @app.get('/drop/{token}/manifest.webmanifest', include_in_schema=False)
    def drop_manifest(token: str):
        r = drop_row(token)
        if r is None:
            raise HTTPException(404, 'Not found.')
        return JSONResponse(drop_page.manifest(token, r['athlete_name']), media_type='application/manifest+json',
                            headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow'})

    def keep_file(aid, part, stream, name, trial=None, source=None):
        """A file the part's own reader checks at import (video, lab PDF, EEG, RR export): kept as sent until imported (up to a year)."""
        iid = str(uuid4())
        folder = inbox_dir() / iid
        folder.mkdir()
        safe = ''.join(c if c.isalnum() or c in '._-' else '_' for c in name)[-120:] or 'file'
        h, size = hashlib.sha256(), 0
        try:
            with open(folder / safe, 'wb') as fh:
                while chunk := stream.read(8 * 1024 * 1024):
                    size += len(chunk)
                    if size > DROP_MAX_BYTES:
                        raise HTTPException(413, f'The file is larger than {DROP_MAX_BYTES // 1024 ** 2} MB.')
                    h.update(chunk)
                    fh.write(chunk)
            if not size:
                raise HTTPException(422, 'The file is empty.')
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        now = utc()
        with LOCK, database() as db:
            trial = trial or {}
            db.execute('INSERT INTO athlete_inbox(id, athlete_id, pipeline_id, module_id, kind, filename, stored_name, size, '
                       'sha256, export_id, received_at, expires_at, role, trial_id, trial_date, source) VALUES(?,?,?,?,?,?,?,?,?,NULL,?,?,?,?,?,?)',
                       (iid, aid, part['pipeline_id'], part['module_id'], 'file', name, safe, size, h.hexdigest(),
                        now.isoformat(), (now + dt.timedelta(hours=WAIT_TTL_H)).isoformat(),
                        trial.get('role'), trial.get('id') or iid, trial.get('date'), source))
        auto.kick(aid)
        return {'ok': True, 'filename': name, 'source_name': f"{part['pipeline_id']} {part['name']}", 'counts': {'file': 1}, 'iid': iid}

    # ---- the box for any file (owner 2026-12-10): sorter.py says what it is; it goes on the right shelf by itself
    def shelf_counts(aid, leave_out=None):
        with database() as db:
            days = db.execute("SELECT DISTINCT pipeline_id, module_id, trial_date FROM athlete_inbox WHERE athlete_id=? AND kind='file' AND deleted_at IS NULL "
                              "AND trial_date IS NOT NULL AND COALESCE(role, 'baseline')<>'testing' AND id IS NOT ?", (aid, leave_out)).fetchall()
            rows = db.execute("SELECT pipeline_id, module_id, role, COUNT(DISTINCT COALESCE(trial_id, id)) n, "
                              "SUM(CASE WHEN imported_at IS NULL THEN 1 ELSE 0 END) waiting FROM athlete_inbox "
                              "WHERE athlete_id=? AND kind='file' AND deleted_at IS NULL GROUP BY pipeline_id, module_id, role", (aid,)).fetchall()
            plan = latest_plan(db, aid)
        counts = {}
        for x in rows:
            c = counts.setdefault(f"{x['pipeline_id']}/{x['module_id']}", {})
            c[x['role'] or 'baseline'] = x['n'] if x['role'] != 'testing' else x['waiting']
        for x in days:
            counts.setdefault(f"{x['pipeline_id']}/{x['module_id']}", {}).setdefault('days', set()).add(x['trial_date'])
        asked = {f"{i['pipeline_id']}/{i['module_id']}": i for i in (plan or {}).get('items', [])}
        return counts, asked

    def fits(key, name):
        x = athlete_folder.part(*key.split('/'))
        return x if x and x['mode'] in ('file', 'mixed') and name.lower().endswith(tuple(x['accept'].split(','))) else None

    def auto_file(r, f, name, source=None, muse=None):       # source: the app that sent it (Dropbox), None when the athlete did; muse: kind of a muse_live EDF
        fh = f.file
        head = fh.read(65536)
        fh.seek(0, 2)
        size = fh.tell()
        tail = b''
        if size > 65536:
            fh.seek(max(65536, size - 4 * 1024 * 1024))
            tail = fh.read()
        fh.seek(0)

        def whole():
            fh.seek(0)
            data = fh.read(11 * 1024 * 1024)
            fh.seek(0)
            return data
        low = name.lower()
        if low.endswith('.csv') and nutrition_apps.looks_like_nutrition_csv(head):
            return nutrition_file(r, name, whole, source)        # Cronometer and other food-app CSVs -> P07 app days
        food = None
        if low.endswith(('.zip', '.xml')) and nutrition_apps.is_apple_health(head):
            food = nutrition_file(r, name, lambda: fh, source, apple=True)   # its food/water days, then the rest as before
            fh.seek(0)
        mm = muse
        laptop = muselsl.which(name, head)
        if source == idun.Idun.name:          # its CSV has a plain header (timestamp, ch1), so only the source says what it is
            fh.seek(0)
            try:
                edf, name, facts = idun.to_edf(name, fh, r['tz'])
            except mindmonitor.MindMonitorError as exc:
                return {'filename': name, 'error': str(exc)}
            mm = facts['kind']
            fh = io.BytesIO(edf)
            f = type('Converted', (), {'file': fh})()
            head, tail = edf[:65536], edf[-4 * 1024 * 1024:] if len(edf) > 65536 else b''
        elif laptop or name.lower().endswith(('.csv', '.zip')) and mindmonitor.is_mind_monitor(name, head if name.lower().endswith('.csv') else whole()):
            fh.seek(0)
            try:                    # Muse CSV (Mind Monitor on a phone, muselsl on a computer) -> EDF, then sorted like any EEG recording (P02, P09)
                edf, name, facts = muselsl.to_edf(name, fh.read(), r['tz']) if laptop else mindmonitor.to_edf(name, fh.read())
                mm = facts['kind']
            except (mindmonitor.MindMonitorError, zipfile.BadZipFile) as exc:
                return {'filename': name, 'error': str(exc)}
            fh = io.BytesIO(edf)
            f = type('Converted', (), {'file': fh})()
            head, tail = edf[:65536], edf[-4 * 1024 * 1024:] if len(edf) > 65536 else b''
        c = sorter.classify(name, head, tail, whole)
        fh.seek(0)
        if c['kind'] == 'export':
            if not name.lower().endswith(DROP_EXT):
                return {'filename': name, 'error': 'The Atlas could not read this file. Add it on its shelf above.'}
            try:
                res = one_file(r, None, f, name)
            except HTTPException:
                if food and food.get('ok'):     # the food days were already sent: never tell the athlete "nothing was sent"
                    return food
                raise
            res['shelves'] = [k for k in ('sleep', 'activity', 'weight') if res.get('counts', {}).get(k)]
            if food and food.get('ok'):
                res['nutrition'] = food['nutrition']
                res.setdefault('counts', {})['nutrition'] = food['nutrition']['days']
                res['shelves'] = res.get('shelves', []) + ['nutrition']
            return res
        parts = [k for k in (mm['parts'] if mm else c['parts']) if fits(k, name)]
        if not parts:
            return {'filename': name, 'error': 'The Atlas could not tell which part of your testing this file is for. '
                                               'Open the shelf it belongs to above and add it there with its +.'}
        aid = r['athlete_id']
        counts, asked = shelf_counts(aid)
        key = sorter.choose(parts, asked, counts)
        film = athlete_folder.is_video(name)
        if film:                                  # the day where the athlete was, not the UTC day (video_time.py)
            fh.seek(0)
            c['date'] = video_time.filmed_day(name, video_time.facts(fh), r['tz'])[0]
        date = c['date'] or (video_time.local_day(utc().isoformat(), None, r['tz']) if film else dt.date.today().isoformat())
        role = sorter.role_for(key, asked, counts, date if film else None)
        fh.seek(0)
        part = fits(key, name)
        if mm and source and not muse and not mm.get('device'):
            source = f'{source} (Muse)'
        res = keep_file(aid, part, fh, name, {'id': str(uuid4()), 'role': role, 'date': date}, source)
        also = []
        every = bool(mm) or bool(c.get('every'))  # a Muse recording (owner 2026-12-11) or a lab report (2026-12-14) goes on EVERY part it fits
        for k in (parts if every else []):
            if k == key:
                continue
            fh.seek(0)
            x = fits(k, name)
            keep_file(aid, x, fh, name, {'id': str(uuid4()), 'role': sorter.role_for(k, asked, counts), 'date': date}, source)
            also.append(f"{x['pipeline_id']} {x['name']}")
        if mm:
            c['what'] = f"{'an IDUN' if mm.get('device') else 'a Muse'} EEG recording, read as {mm['label']}. " + ' '.join(mm['why'])
        res['sorted'] = {'key': key, 'name': ' + '.join([f"{part['pipeline_id']} {part['name']}"] + also), 'role': role, 'date': date,
                         'date_from_file': bool(c['date']), 'what': c['what'], 'asked': key in asked,
                         'number': counts.get(key, {}).get(role, 0) + 1,
                         'need': (asked.get(key) or {}).get('baselines') or 2}
        res['moves'] = [] if every else [{'key': k, 'name': f"{x['pipeline_id']} {x['name']}"} for k in parts if k != key and (x := fits(k, name))]
        return res

    def nutrition_file(r, name, read, source=None, apple=False):
        """A food app's export -> one P07 app day per finished day (the newest NUTRITION_FILE_MAX_DAYS), sent once per
        version like the connected apps' days."""
        now = utc()
        try:
            if apple:
                days, notes = nutrition_apps.read_apple_health(read(), now.date(), NUTRITION_FILE_MAX_DAYS, 'synthetic' in name.lower())
                route = 'applehealth'
            else:
                route, days, notes = nutrition_apps.read_csv(name, read(), now.date())
                if len(days) > NUTRITION_FILE_MAX_DAYS:
                    notes.append(f'Only the newest {NUTRITION_FILE_MAX_DAYS} days were taken '
                                 f'({len(days) - NUTRITION_FILE_MAX_DAYS} older days left out).')
                    days = dict(sorted(days.items())[-NUTRITION_FILE_MAX_DAYS:])
        except (nutrition_apps.NutritionFileError, zipfile.BadZipFile, ET.ParseError, UnicodeDecodeError) as exc:
            return {'filename': name, 'error': f'{exc}'}
        src = source or nutrition_apps.ROUTES[route][0]
        sent, more = file_app_days(r['athlete_id'], f'{r["athlete_id"]}:file-{route}', src, days, now)
        shown = nutrition_apps.ROUTES[route][0]
        return {'ok': True, 'filename': name, 'source_name': f'P07 Nutrition ({shown})', 'counts': {'nutrition': sent},
                'nutrition': {'route': route, 'days': sent, 'found': len(days), 'first': min(days) if days else None,
                              'last': max(days) if days else None, 'notes': (notes + more)[:10]},
                'shelves': ['nutrition']}

    def one_file(r, part, f, name, trial=None):
        food = None
        if part is not None and (part['pipeline_id'], part['module_id']) == ('P07', 'intake'):
            fh = f.file
            head = fh.read(65536)
            fh.seek(0)
            if name.lower().endswith('.csv') and nutrition_apps.looks_like_nutrition_csv(head):
                return nutrition_file(r, name, lambda: fh.read(64 * 1024 * 1024), None)
            if name.lower().endswith(('.zip', '.xml')) and nutrition_apps.is_apple_health(head):
                food = nutrition_file(r, name, lambda: fh, None, apple=True)    # food days, then weigh-ins as before
                fh.seek(0)
        res = _one_file(r, part, f, name, trial)
        if food and food.get('ok') and res.get('ok'):
            res.setdefault('counts', {})['nutrition'] = food['nutrition']['days']
            res['nutrition'] = food['nutrition']
        return res

    def _one_file(r, part, f, name, trial=None):
        if part is None:
            if not name.lower().endswith(DROP_EXT):
                return {'filename': name, 'error': 'Only .zip, .fit, .fit.gz, .tcx, .gpx, .csv, .xml or .json files from a watch, ring or rowing app.'}
            got = ingest(r['athlete_id'], f.file, name, r['tz'], 'athlete', WAIT_TTL_H, DROP_MAX_BYTES)
        else:
            if not name.lower().endswith(tuple(part['accept'].split(','))):
                return {'filename': name, 'error': f"{part['name']} takes {part['accept'].replace(',', ', ')} files."}
            if part['mode'] == 'file' or (part['mode'] == 'mixed' and athlete_folder.is_video(name)):
                return keep_file(r['athlete_id'], part, f.file, name, trial)
            got = ingest(r['athlete_id'], f.file, name, r['tz'], 'athlete', WAIT_TTL_H, DROP_MAX_BYTES)
            now = utc()
            with LOCK, database() as db:
                db.execute('INSERT INTO athlete_inbox(id, athlete_id, pipeline_id, module_id, kind, filename, stored_name, size, '
                           'sha256, export_id, received_at, expires_at) VALUES(?,?,?,?,?,?,NULL,NULL,NULL,?,?,?)',
                           (str(uuid4()), r['athlete_id'], part['pipeline_id'], part['module_id'], 'export', name,
                            got['export_id'], now.isoformat(), (now + dt.timedelta(hours=WAIT_TTL_H)).isoformat()))
        return {'ok': True, 'filename': name, 'source_name': got['source_name'], 'counts': dict(got['counts'])}

    async def receive(token, request, part_key=None):
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return page(drop_page.face_needed(token), 401)
        part, auto = None, part_key == 'auto'
        if part_key and not auto:
            part = athlete_folder.part(*part_key)
            if part is None or part['mode'] not in ('file', 'export', 'mixed'):
                return page(drop_page.received(token, [{'filename': 'upload', 'error': 'This shelf does not take files.'}]), 404)
        try:
            length = int(request.headers.get('content-length') or -1)
        except ValueError:
            length = -1
        if length < 0:
            return page(drop_page.received(token, [{'filename': 'upload', 'error': 'The upload had no size. Try again from a browser.'}]), 411)
        if length > DROP_MAX_BYTES:
            return page(drop_page.received(token, [{'filename': 'upload', 'error':
                        f'Too large: up to {DROP_MAX_BYTES // 1024 ** 2} MB per send. Send fewer files at a time.'}]), 413)
        since = (utc() - dt.timedelta(hours=24)).isoformat()
        with LOCK, database() as db:
            used = db.execute('SELECT COUNT(*) FROM connector_drop_log WHERE token_hash=? AND at>=?', (r['token_hash'], since)).fetchone()[0]
            inbox_sweep(db)
        try:
            form = await request.form(max_files=DROP_MAX_FILES, max_fields=4)
        except Exception:  # noqa: BLE001 - starlette raises on too many files / malformed bodies
            return page(drop_page.received(token, [{'filename': 'upload', 'error':
                        f'Up to {DROP_MAX_FILES} files at a time, and only files.'}]), 400)
        files = [f for f in form.getlist('upload') if hasattr(f, 'filename') and f.filename]
        role, tdate = str(form.get('role') or ''), str(form.get('date') or '')
        trial = None
        if part is not None and part['mode'] in ('file', 'mixed') and (role or tdate):
            try:
                d = dt.date.fromisoformat(tdate)
            except ValueError:
                d = None
            if role not in ('baseline', 'testing') or d is None or not (dt.date(2000, 1, 1) <= d <= dt.date.today() + dt.timedelta(days=1)):
                await form.close()
                return page(drop_page.received(token, [{'filename': 'upload', 'error': 'Choose baseline or testing and the date of the trial (not in the future).'}]), 422)
            trial = {'id': str(uuid4()), 'role': role, 'date': d.isoformat()}
        if not files:
            await form.close()
            return page(drop_page.received(token, [{'filename': 'upload', 'error': 'No file was chosen.'}]), 400)
        results = []
        try:
            for f in files:
                name = (f.filename or 'file').replace('\\', '/').split('/')[-1][:200]
                if used >= DROP_DAILY:
                    results.append({'filename': name, 'error': f'This link takes {DROP_DAILY} files a day. Try again tomorrow.'})
                    continue
                used += 1
                try:
                    res = await run_in_threadpool(auto_file, r, f, name) if auto else await run_in_threadpool(one_file, r, part, f, name, trial)
                except HTTPException as exc:
                    res = {'filename': name, 'error': str(exc.detail)}
                results.append(res)
                with LOCK, database() as db:
                    db.execute('INSERT INTO connector_drop_log VALUES(?,?,?,?,?,?)',
                               (str(uuid4()), r['token_hash'], utc().isoformat(), name, int(bool(res.get('ok'))),
                                res.get('source_name') or res.get('error')))
                    if res.get('ok'):
                        db.execute('UPDATE connector_drop_links SET last_used_at=? WHERE token_hash=?', (ctx.now(), r['token_hash']))
        finally:
            await form.close()
        if any(x.get('ok') and athlete_folder.is_video(x['filename']) for x in results):
            await run_in_threadpool(look_at_pairs, r['athlete_id'])
        code = 201 if any(x.get('ok') for x in results) else 422
        back = 'form' if str(form.get('back') or '') == 'form' else ''
        return HTMLResponse(drop_page.received(token, results, back), status_code=code, headers=PAGE_HEADERS)

    @app.post('/drop/{token}/auto', include_in_schema=False)
    async def drop_receive_auto(token: str, request: Request):
        return await receive(token, request, 'auto')

    @app.post('/drop/{token}/move/{iid}', include_in_schema=False)
    async def drop_move(token: str, iid: str, request: Request):
        """One tap on the result page: the sorted file goes to another shelf it also fits (not after the coach imported it)."""
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return page(drop_page.face_needed(token), 401)
        form = await request.form(max_files=0, max_fields=2)
        to = str(form.get('to') or '')
        aid = r['athlete_id']
        with database() as db:
            row = db.execute("SELECT * FROM athlete_inbox WHERE id=? AND athlete_id=? AND kind='file' AND deleted_at IS NULL", (iid, aid)).fetchone()
        part = None
        if row and '/' in to:
            fp = inbox_dir() / iid / (row['stored_name'] or '')
            data = fp.read_bytes()[:11 * 1024 * 1024] if fp.is_file() else b''
            c = sorter.classify(row['filename'], data[:65536], data[-4 * 1024 * 1024:], lambda: data)
            part = fits(to, row['filename']) if to in c['parts'] else None   # only shelves this kind of file fits
        if row is None or part is None or row['imported_at']:
            return page(drop_page.received(token, [{'filename': row['filename'] if row else 'file', 'error':
                        'This file cannot be moved there (your coach may have imported it already).'}]), 409)
        counts, asked = shelf_counts(aid)
        role = sorter.role_for(to, asked, counts, row['trial_date'] if athlete_folder.is_video(row['filename']) else None)
        with LOCK, database() as db:
            moved = db.execute('UPDATE athlete_inbox SET pipeline_id=?, module_id=?, role=? WHERE id=? AND imported_at IS NULL', (part['pipeline_id'], part['module_id'], role, iid)).rowcount
        if not moved:                                                          # it went in a moment ago
            return page(drop_page.received(token, [{'filename': row['filename'], 'error': 'This file is in your pipelines already. Ask your coach to move it.'}]), 409)
        return RedirectResponse(f"/drop/{token}#{part['pipeline_id']}-{part['module_id']}", status_code=303)

    @app.post('/drop/{token}', include_in_schema=False)
    async def drop_receive(token: str, request: Request):
        return await receive(token, request)

    # ---- Muse headband straight into the Atlas (owner 2026-12-31), muse_live.py. 404 unless ATLAS_MUSE_DIRECT=1.
    def muse_file(row, edf, name, kind):
        res = auto_file(row, _Upload(io.BytesIO(edf)), name, 'Muse headband', muse=kind)
        if res.get('ok'):
            with LOCK, database() as db:
                db.execute('INSERT INTO connector_drop_log VALUES(?,?,?,?,?,?)',
                           (str(uuid4()), row['token_hash'], utc().isoformat(), name, 1, res.get('source_name')))
        return res
    muse_recordings = muse_live.Recordings(ctx.data_root, muse_file)
    app.state.atlas_muse = muse_recordings                      # swept by the poller; tests call it

    def muse_row(token, request):
        if not muse_live.enabled():
            raise HTTPException(404, 'Not found.')
        r = drop_or_410(token)
        if face_gate(request, r, token):
            raise HTTPException(401, 'Your Atlas is locked again. What was already sent is added to it within about an hour.')
        return r

    async def muse_json(request):
        raw = b''
        try:
            async for part in request.stream():
                raw += part
                if len(raw) > muse_live.PIECE_BYTES:
                    raise HTTPException(413, 'This piece of the recording is too large.')
        except ClientDisconnect:                     # the tab was closed in the middle of a piece
            raise HTTPException(400, 'The piece did not arrive whole.') from None
        try:
            return json.loads(raw)
        except ValueError:
            raise HTTPException(422, 'This piece of the recording is not readable.') from None

    def muse_do(fn, *args):
        try:
            return fn(*args)
        except KeyError:
            raise HTTPException(404, 'This recording is not known.') from None
        except muse_live.MuseLiveError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get('/drop/{token}/muse', include_in_schema=False)
    def muse_page(token: str, request: Request):
        if not muse_live.enabled():
            raise HTTPException(404, 'Not found.')
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return verify_page(r, token)
        return HTMLResponse(drop_page.muse(r['athlete_name'], token), headers=MUSE_HEADERS)

    @app.post('/drop/{token}/muse/start', include_in_schema=False)
    def muse_start(token: str, request: Request):
        return {'id': muse_do(muse_recordings.start, muse_row(token, request))}

    @app.post('/drop/{token}/muse/{rid}/finish', include_in_schema=False)
    async def muse_finish(token: str, rid: str, request: Request):
        r = await run_in_threadpool(muse_row, token, request)
        doc = await muse_json(request)
        reason = doc.get('reason') if isinstance(doc, dict) else None
        return await run_in_threadpool(muse_do, muse_recordings.finish, r['athlete_id'], rid, reason if reason in muse_live.REASONS else 'stop')

    @app.post('/drop/{token}/muse/{rid}/{n}', include_in_schema=False)
    async def muse_piece(token: str, rid: str, n: int, request: Request):
        r = await run_in_threadpool(muse_row, token, request)
        return {'ended': await run_in_threadpool(muse_do, muse_recordings.add, r['athlete_id'], rid, n, await muse_json(request))}

    @app.post('/drop/{token}/{pipeline_id}/{module_id}', include_in_schema=False)
    async def drop_receive_part(token: str, pipeline_id: str, module_id: str, request: Request):
        return await receive(token, request, (pipeline_id, module_id))

    # ------------------------------------------------------------------ the coach's view of the athlete's Atlas
    # Owner 2026-12-09: the connector shows the athlete's Atlas as the athlete sees it (shelves, trials, messages), read
    # only, inside the coach's app; the Import button sits on the coach's window around it.
    VIEW_HEADERS = {**PAGE_HEADERS, 'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
                    "form-action 'none'; base-uri 'none'; frame-ancestors 'self'"}

    @router.get('/connectors/athletes/{aid}/atlas-view', include_in_schema=False)
    def atlas_view(aid: str):
        with database() as db:
            ath = must(db, 'athletes', aid, 'Athlete')
            r = drop_link(db, aid)
        row = {'athlete_id': aid, 'athlete_name': ath['name']}
        html = drop_form(row, 'coach-view')
        html = drop_page.coach_view(html)
        return HTMLResponse(html, headers=VIEW_HEADERS)

    @router.get('/connectors/teams/{tid}/atlas-view', include_in_schema=False)
    def team_atlas_view(tid: str):
        with database() as db:
            team = must(db, 'teams', tid, 'Team')
            aths = [dict(a) for a in db.execute('SELECT id, name FROM athletes WHERE team_id=? ORDER BY created_at', (tid,))]
        out = []
        for a in aths:
            with database() as db:
                rows = [dict(x) for x in db.execute("SELECT * FROM athlete_inbox WHERE athlete_id=? AND kind='file' AND deleted_at IS NULL", (a['id'],))]
            trials = trials_of(rows)
            exps = incoming(a['id'])['incoming']
            n_new = sum(1 for t in trials if not t['imported_at']) + sum(1 for e in exps if e['unfiled'])
            pipes = []
            for sh in athlete_folder.shelves():
                parts = []
                for x in sh['parts']:
                    ts = [t for t in trials if t['pipeline_id'] == sh['id'] and t['module_id'] == x['module_id']]
                    es = [e for e in exps if x.get('kind') and x['kind'] in e['counts']] if x['mode'] in ('export', 'mixed') else []
                    parts.append({'name': x['name'], 'trials': ts, 'exports': es})
                pipes.append({'id': sh['id'], 'name': sh['name'], 'parts': parts})
            out.append({'name': a['name'], 'pipelines': pipes, 'new': n_new})
        return HTMLResponse(drop_page.team_view(team['name'], out), headers=VIEW_HEADERS)

    # ------------------------------------------------------------------ P06 wellness check-in from the athlete's page
    # Owner 2026-12-09: the survey is linked in the athlete's Atlas, no email. One check-in a day; baselines until the
    # instructed number is reached (since the last test), then the test. Answers are filed in P06 by the check-in form
    # itself (atlas_checkin_requests, /checkin/<token>), and an answered test runs P06 straight away.
    def checkin_state(db, aid, plan=None):
        item = next((i for i in (plan or {}).get('items', []) if i['pipeline_id'] == 'P06' and i['module_id'] == 'checkin'), None)
        need = (item or {}).get('baselines') or ((plan or {}).get('items') or [{}])[0].get('baselines') or 2
        roles = [x['role'] for x in db.execute("SELECT role FROM atlas_shelves WHERE athlete_id=? AND module_id='checkin' ORDER BY created_at", (aid,))]
        last_test = max((k for k, x in enumerate(roles) if x == 'testing'), default=-1)
        done = sum(1 for x in roles[last_test + 1:] if x == 'baseline')
        today = utc().date().isoformat()
        filled = db.execute("SELECT 1 FROM atlas_checkin_requests WHERE athlete_id=? AND module_id='checkin' AND status IN ('answered','filing') "
                            'AND substr(answered_at,1,10)=?', (aid, today)).fetchone() is not None
        return {'need': need, 'done': done, 'next': 'baseline' if done < need else 'testing', 'today': filled}

    @app.get('/drop/{token}/checkin', include_in_schema=False)
    def drop_checkin(token: str, request: Request):
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return page(drop_page.face_needed(token), 401)
        aid, now = r['athlete_id'], utc()
        with LOCK, database() as db:
            st_ = checkin_state(db, aid, latest_plan(db, aid))
            if st_['today']:
                return RedirectResponse(f'/drop/{token}#P06-checkin', status_code=303)
            open_ = db.execute("SELECT token FROM atlas_checkin_requests WHERE athlete_id=? AND module_id='checkin' AND status='sent' "
                               "AND role=? AND expires_at>? AND delivery LIKE '%\"mode\": \"page\"%' ORDER BY created_at DESC",
                               (aid, st_['next'], now.isoformat())).fetchone()
            if open_:
                tok = open_['token']
            else:
                tok = secrets.token_urlsafe(32)
                db.execute('INSERT INTO atlas_checkin_requests(id,token,job_id,athlete_id,pipeline_id,module_id,role,protocol,email,'
                           'created_at,expires_at,status,delivery,answered_at,shelf_id,note) VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)',
                           (str(uuid4()), tok, aid, 'P06', 'checkin', st_['next'], 'atlas_checkin_v1', '', now.isoformat(),
                            (now + dt.timedelta(days=1)).isoformat(), 'sent', json.dumps({'mode': 'page', 'sent': True, 'at': ctx.now()})))
            db.execute('UPDATE connector_drop_links SET last_used_at=? WHERE token_hash=?', (ctx.now(), r['token_hash']))
        return RedirectResponse(f'/checkin/{tok}', status_code=303)

    # ------------------------------------------------------------------ the athlete's form (owner 2026-12-11), athlete_form.py
    # One page for everything no app sends. Each Send lands in athlete_inbox on the part's shelf as one trial (a typed
    # section as the coach form's entry JSON, plus its video), baseline until the planned number, then the test.
    def form_state(aid):
        with database() as db:
            plan = latest_plan(db, aid)
        secs = athlete_form.sections(plan)
        counts, asked = shelf_counts(aid)
        nexts = {s['key']: {'role': sorter.role_for(s['key'], {s['key']: {'baselines': s['baselines']}}, counts),
                            'number': counts.get(s['key'], {}).get('baseline', 0) + 1} for s in secs}
        fed = app_fed(aid)
        for s in secs:
            s['fed'] = fed.get(s['key'], [])
            if s['key'] == auto_weather.KEY:
                with database() as db:
                    pl = weather.place(db, aid)
                s['auto'] = (f'The weather of your outdoor workouts fills in by itself (training city: {pl["label"]}) when they come from '
                             'a connected app or an app export. Use this only for a flight, for jet lag, or when you trained in another city.'
                             if pl else '')
        return secs, nexts

    def app_fed(aid):
        """Owner 2026-12-13: what the athlete's connected apps already sent, per part, for the marker on the form:
        [{'name', 'n', 'unit', 'newest'}]. Sessions (nights, weigh-ins, workouts) by kind; files (Dropbox, Muse through
        Dropbox, Health record lab results) by the part they were filed on."""
        out = {}
        with database() as db:
            rows = db.execute("SELECT account_id, kind, COUNT(*) n, MAX(item_date) newest FROM connector_synced WHERE account_id LIKE ? "
                              "AND kind IN ('sleep','weight','activity') GROUP BY account_id, kind", (f'{aid}:%',)).fetchall()
            files = db.execute("SELECT pipeline_id, module_id, source, COUNT(DISTINCT COALESCE(trial_id, id)) n, MAX(trial_date) newest "
                               "FROM athlete_inbox WHERE athlete_id=? AND source IS NOT NULL AND deleted_at IS NULL "
                               "GROUP BY pipeline_id, module_id, source", (aid,)).fetchall()
        unit = {'sleep': ('night', 'nights'), 'weight': ('weigh-in', 'weigh-ins'), 'activity': ('session', 'sessions')}
        for r in rows:
            pid = r['account_id'].split(':', 1)[1]
            try:
                name = provider(pid).name
            except HTTPException:
                name = pid
            for sh in athlete_folder.shelves():
                for x in sh['parts']:
                    if x.get('kind') == r['kind']:
                        out.setdefault(f"{x['pipeline_id']}/{x['module_id']}", []).append(
                            {'name': name, 'n': r['n'], 'unit': unit[r['kind']][r['n'] != 1], 'newest': r['newest']})
        for r in files:
            if r['source'].endswith(auto_weighins.SUFFIX):
                continue                      # counted above, with the app's weigh-ins
            out.setdefault(f"{r['pipeline_id']}/{r['module_id']}", []).append(
                {'name': r['source'], 'n': r['n'], 'unit': 'file' if r['n'] == 1 else 'files', 'newest': r['newest']})
        return out

    @app.get('/drop/{token}/form', include_in_schema=False)
    def drop_athlete_form(token: str, request: Request):
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return RedirectResponse(f'/drop/{token}', status_code=303)      # the face scan, then "Open my form"
        aid = r['athlete_id']
        secs, nexts = form_state(aid)
        with database() as db:
            rows = [dict(x) for x in db.execute("SELECT * FROM athlete_inbox WHERE athlete_id=? AND kind='file' AND deleted_at IS NULL", (aid,))]
        trials = {}
        for t in trials_of(rows):
            trials.setdefault(f"{t['pipeline_id']}/{t['module_id']}", []).append(t)
        return HTMLResponse(athlete_form.page(r['athlete_name'], token, secs, nexts, trials, import_batches(aid),
                                              health=health_card(aid, token, trials)), headers=DROP_HEADERS)

    def health_card(aid, token, trials=None, error='', which=''):
        """Health Flo on the athlete's form (owner 2026-12-15): lab report, typed measures, medical history, documents."""
        from .. import health_routes
        if getattr(ctx, 'health', None) is None:
            return ''
        with database() as db:
            prof = ctx.health().profile_of(db, aid)
        fields = {k: v for k, v in health_routes.PROFILE_FIELDS.items()}
        sent = drop_page.folders((trials or {}).get('P01/biomarkers', []), import_batches(aid)) if trials is not None else ''
        return athlete_form.health_html(token, fields, health_routes.DOC_KINDS, prof, app_fed(aid).get('P01/biomarkers', []),
                                        error, which, sent)

    @app.post('/drop/{token}/health/{what}/send', include_in_schema=False)
    async def drop_health_send(token: str, what: str, request: Request):
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return page(drop_page.face_needed(token), 401)
        if what not in athlete_form.HEALTH_WHATS or getattr(ctx, 'health', None) is None:
            return page(drop_page.received(token, [{'filename': what, 'error': 'This part is not on your form.'}]), 404)
        aid = r['athlete_id']
        try:
            length = int(request.headers.get('content-length') or -1)
        except ValueError:
            length = -1
        if not 0 <= length <= DROP_MAX_BYTES:
            return page(drop_page.received(token, [{'filename': 'Health Flo', 'error': f'Up to {DROP_MAX_BYTES // 1024 ** 2} MB per send.'}]), 413)
        since = (utc() - dt.timedelta(hours=24)).isoformat()
        with database() as db:
            used = db.execute('SELECT COUNT(*) FROM connector_drop_log WHERE token_hash=? AND at>=?', (r['token_hash'], since)).fetchone()[0]
        if used >= DROP_DAILY:
            return page(drop_page.received(token, [{'filename': 'Health Flo', 'error': f'This link takes {DROP_DAILY} sends a day. Try again tomorrow.'}]), 429)
        try:
            form = await request.form(max_files=2, max_fields=40)
        except Exception:  # noqa: BLE001
            return page(drop_page.received(token, [{'filename': 'Health Flo', 'error': 'Send one file at a time.'}]), 400)
        part, H = athlete_form.health_part(), ctx.health()
        def again(msg, code):
            return HTMLResponse(drop_page._page('My form', '<h1>My form</h1>' + health_card(aid, token, None, msg, what)
                                                + f'<p><a href="/drop/{escape(token)}/form">Back to my form</a></p>')
                                .replace('</style>', athlete_form.STYLE + '</style>', 1), status_code=code, headers=DROP_HEADERS)
        try:
            files = [f for f in form.getlist('upload') if hasattr(f, 'filename') and f.filename]
            today = dt.date.today()
            if what in ('labs', 'measures'):
                role = str(form.get('role') or '')
                if role not in ('baseline', 'testing'):
                    raise athlete_form.FormError('Say whether this is a baseline or a test.')
                if what == 'labs':
                    if len(files) != 1 or not files[0].filename.lower().endswith(('.pdf', '.csv')):
                        raise athlete_form.FormError('Add the lab report as one PDF or CSV file.')
                    date = athlete_form._day(form, today)
                    trial = {'id': str(uuid4()), 'role': role, 'date': date}
                    name = files[0].filename.replace('\\', '/').split('/')[-1][:200]
                    await run_in_threadpool(keep_file, aid, part, files[0].file, name, trial)
                    label, msg = name, f'Lab report {name}, dated {date}, as {"a test" if role == "testing" else "a baseline"}.'
                else:
                    fname, data, date, label = athlete_form.measures_csv(form, today)
                    trial = {'id': str(uuid4()), 'role': role, 'date': date}
                    await run_in_threadpool(keep_file, aid, part, io.BytesIO(data), fname, trial)
                    msg = f'{label}, dated {date}, as {"a test" if role == "testing" else "a baseline"}.'
                msg += ' It shows in your Atlas until it goes into the biomarkers pipeline.'
            elif what == 'history':
                data = {k: str(form.get(k) or '').strip() for k in H.profile_fields}
                with LOCK, database() as db:
                    H.save_profile(db, aid, data, 'athlete')
                label, msg = 'medical history', 'Your medical history is saved. Your coach sees it in Health Flo.'
            else:
                if len(files) != 1:
                    raise athlete_form.FormError('Add one file.')
                f = files[0]
                blob = await f.read(DROP_MAX_BYTES + 1)
                with LOCK, database() as db:
                    H.store_doc(db, aid, str(form.get('kind') or ''), '', str(form.get('doc_date') or ''), '',
                                f.filename.replace('\\', '/').split('/')[-1], blob, 'athlete')
                label, msg = f.filename[:120], f'{f.filename} is stored with your health documents.'
        except athlete_form.FormError as exc:
            return again(str(exc), 422)
        except HTTPException as exc:
            return again(str(exc.detail), exc.status_code)
        finally:
            await form.close()
        with LOCK, database() as db:
            db.execute('INSERT INTO connector_drop_log VALUES(?,?,?,?,?,?)',
                       (str(uuid4()), r['token_hash'], utc().isoformat(), f'health:{what}', 1, label[:200]))
            db.execute('UPDATE connector_drop_links SET last_used_at=? WHERE token_hash=?', (ctx.now(), r['token_hash']))
        return HTMLResponse(drop_page._page('Saved', f'<h1>Saved</h1><div class="card"><ul class="got"><li class="ok"><b>Health Flo</b>: '
                                            f'{escape(msg)}</li></ul><p><a href="/drop/{escape(token)}/form#f-health">Back to my form</a> · '
                                            f'<a href="/drop/{escape(token)}">My folder</a></p></div>'), status_code=201, headers=DROP_HEADERS)

    @app.post('/drop/{token}/form/{pipeline_id}/{module_id}', include_in_schema=False)
    async def drop_athlete_form_send(token: str, pipeline_id: str, module_id: str, request: Request):
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return page(drop_page.face_needed(token), 401)
        aid, key = r['athlete_id'], f'{pipeline_id}/{module_id}'
        secs, nexts = form_state(aid)
        s = next((x for x in secs if x['key'] == key and x['mode'] != 'checkin'), None)
        if s is None:
            return page(drop_page.received(token, [{'filename': key, 'error': 'This part is not on your form.'}]), 404)
        try:
            length = int(request.headers.get('content-length') or -1)
        except ValueError:
            length = -1
        if not 0 <= length <= DROP_MAX_BYTES:
            return page(drop_page.received(token, [{'filename': s['name'], 'error': f'Up to {DROP_MAX_BYTES // 1024 ** 2} MB per send.'}]), 413)
        since = (utc() - dt.timedelta(hours=24)).isoformat()
        with database() as db:
            used = db.execute('SELECT COUNT(*) FROM connector_drop_log WHERE token_hash=? AND at>=?', (r['token_hash'], since)).fetchone()[0]
        if used >= DROP_DAILY:
            return page(drop_page.received(token, [{'filename': s['name'], 'error': f'This link takes {DROP_DAILY} sends a day. Try again tomorrow.'}]), 429)
        try:
            form = await request.form(max_files=DROP_MAX_FILES, max_fields=80)
        except Exception:  # noqa: BLE001 - starlette raises on too many files / malformed bodies
            return page(drop_page.received(token, [{'filename': s['name'], 'error': f'Up to {DROP_MAX_FILES} files at a time.'}]), 400)
        nxt = nexts[key]
        out = HTMLResponse
        try:
            files = [f for f in form.getlist('upload') if hasattr(f, 'filename') and f.filename]
            spec = {x[0]: x for x in athlete_form.fields(key)}
            want = [x for x in spec.values() if x[2] == 'file']
            accept = tuple(want[0][3][0].split(',')) if want else ()
            for f in files:
                if not f.filename.lower().endswith(accept):
                    raise athlete_form.FormError(f'{f.filename}: this part takes {", ".join(accept)} files.')
            if want and want[0][3][1] and not files:
                raise athlete_form.FormError('Add the file.' if not s['typed'] else 'Add the video.')
            today = dt.date.today()
            doc = None
            if s['typed']:
                picks = athlete_form.unresolved(key, form)
                if picks:
                    return out(athlete_form.one_section(token, s, nxt, form, picks), headers=DROP_HEADERS)
                entry, protocol, label = await run_in_threadpool(athlete_form.build, key, form, today, environment.weather_at)
                if key == auto_weather.KEY:
                    entry = await run_in_threadpool(weather.complete, aid, entry, inbox_dir())
                doc = athlete_form.entry_file(key, {**entry, 'submitted_at': ctx.now()}, protocol, label)
                date = entry['date']
            else:
                date = athlete_form._day(form, today)
                label = ', '.join(f.filename for f in files)
            role = str(form.get('role') or nxt['role'])          # the athlete says baseline or test (owner 2026-12-12)
            if role not in ('baseline', 'testing'):
                raise athlete_form.FormError('Say whether this is a baseline or a test.')
            trial = {'id': str(uuid4()), 'role': role, 'date': date}
            if doc:
                await run_in_threadpool(keep_file, aid, s, io.BytesIO(doc[1]), doc[0], trial)
                if key == auto_weather.KEY:
                    await run_in_threadpool(weather.typed_day, aid, date)
            for f in files:
                name = f.filename.replace('\\', '/').split('/')[-1][:200]
                await run_in_threadpool(keep_file, aid, s, f.file, name, trial)
        except athlete_form.FormError as exc:
            return out(athlete_form.one_section(token, s, nxt, form, {}, str(exc)), status_code=422, headers=DROP_HEADERS)
        except HTTPException as exc:
            return out(athlete_form.one_section(token, s, nxt, form, {}, str(exc.detail)), status_code=exc.status_code, headers=DROP_HEADERS)
        finally:
            await form.close()
        with LOCK, database() as db:
            db.execute('INSERT INTO connector_drop_log VALUES(?,?,?,?,?,?)',
                       (str(uuid4()), r['token_hash'], utc().isoformat(), f'form:{key}', 1, label[:200]))
            db.execute('UPDATE connector_drop_links SET last_used_at=? WHERE token_hash=?', (ctx.now(), r['token_hash']))
        return out(athlete_form.saved(token, s, nxt, date, label, role), status_code=201, headers=DROP_HEADERS)

    # ------------------------------------------------------------------ direct messages coach <-> athlete
    # Owner 2026-12-09: the athlete receives the instructions on their own page, not by email. No login (owner rule):
    # the athlete's side is their folder link; the coach's side is the app.
    def add_message(db, aid, sender, body):
        mid = str(uuid4())
        db.execute('INSERT INTO athlete_messages VALUES(?,?,?,?,?,NULL)', (mid, aid, sender, body.strip()[:4000], ctx.now()))
        return mid

    def messages_of(db, aid):
        return [dict(x) for x in db.execute('SELECT * FROM athlete_messages WHERE athlete_id=? ORDER BY created_at', (aid,))]

    @router.get('/connectors/athletes/{aid}/messages')
    def messages_get(aid: str, mark_read: bool = False):
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            out = messages_of(db, aid)
            unread = sum(1 for m in out if m['sender'] == 'athlete' and not m['read_at'])
            if mark_read and unread:
                db.execute("UPDATE athlete_messages SET read_at=? WHERE athlete_id=? AND sender='athlete' AND read_at IS NULL", (ctx.now(), aid))
        return {'messages': out, 'unread': unread}

    @router.post('/connectors/athletes/{aid}/messages', status_code=201)
    def messages_post(aid: str, body: MessageBody, request: Request):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            has_link = drop_link(db, aid) is not None
        if not has_link:
            drop_new(aid, DropBody(email=None, tz='UTC'), request)
        with LOCK, database() as db:
            mid = add_message(db, aid, 'coach', body.body)
        with database() as db:
            return {'id': mid, 'link': drop_out(drop_link(db, aid), request)['link'], 'folder_id': folder_id(aid)}

    @app.post('/drop/{token}/message', include_in_schema=False)
    async def drop_message(token: str, request: Request):
        r = drop_row(token)
        if r is None:
            return page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return page(drop_page.face_needed(token), 401)
        form = await request.form()
        text = str(form.get('body') or '').strip()
        if text:
            with LOCK, database() as db:
                add_message(db, r['athlete_id'], 'athlete', text)
                db.execute('UPDATE connector_drop_links SET last_used_at=? WHERE token_hash=?', (ctx.now(), r['token_hash']))
        return RedirectResponse(f'/drop/{token}#messages', status_code=303)

    # ------------------------------------------------------------------ the coach's instructions to the athlete
    def latest_plan(db, aid):
        r = db.execute('SELECT * FROM athlete_instructions WHERE athlete_id=? ORDER BY created_at DESC LIMIT 1', (aid,)).fetchone()
        if r is None:
            return None
        r = dict(r)
        r['items'] = json.loads(r.pop('plan'))
        r['delivery'] = json.loads(r['delivery']) if r['delivery'] else None
        return r

    def folder_id(aid):
        # Each athlete's own folder (owner 2026-12-08: "every unique athlete receives their own copy", "an ID ... where the
        # connector can access it"). The ID is the athlete's record id: unique, stable across new links, and what the coach's
        # connector routes (/connectors/athletes/{id}/inbox, /new) read. It is not a key: only the coach's app can read with it.
        return aid

    def plan_text(name, items, note, link, fid=None):
        lines = [f'Hi{" " + name.split()[0] if (name or "").strip() else ""},', '',
                 'Your coach asks you to send the following through your athlete folder. For each one: the baseline trials '
                 '(your normal state, at least 2) and 1 testing trial, each with its date.', '']
        for it in items:
            lines.append(f"- {it['pipeline_id']} {it['name']}: {athlete_folder.ask_text(it)}"
                         + (f". Conditions: {it['conditions']}" if it.get('conditions') else ''))
        if note:
            lines += ['', note]
        if link:
            lines += ['', f'Your form (what to type or upload, part by part): {link}/form', f'Your folder: {link}']
            if fid:
                lines += [f'Your folder ID: {fid} (your coach\'s connector reads your folder by this ID)']
            lines += ['', 'Keep the link to yourself. It cannot show your data to anyone.']
        else:
            lines += ['', 'Add each one on its shelf below with + and its date. Your coach imports them from here.']
        return '\n'.join(lines)

    @router.get('/connectors/athletes/{aid}/instructions')
    def plan_get(aid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            return {'instructions': latest_plan(db, aid)}

    @router.post('/connectors/athletes/{aid}/instructions', status_code=201)
    def plan_send(aid: str, body: PlanBody, request: Request):
        """Save the coach's instructions (what to send, how many baselines, conditions) and send them with the folder link."""
        items = []
        for it in body.items:
            part = athlete_folder.part(it.pipeline_id, it.module_id)
            if part is None or part['mode'] not in ('file', 'export', 'mixed', 'checkin', 'typed'):
                raise HTTPException(422, f'{it.pipeline_id} {it.module_id} is not something the athlete sends.')
            items.append({'pipeline_id': it.pipeline_id, 'module_id': it.module_id, 'name': part['name'], 'mode': part['mode'],
                          'baselines': it.baselines, 'tests': 1, 'conditions': (it.conditions or '').strip()})
        email = (body.email or '').strip() or None
        if email and ('@' not in email or any(c in email for c in ' <>,;"\'')):
            raise HTTPException(422, 'That email address does not look right.')
        with database() as db:
            ath = must(db, 'athletes', aid, 'Athlete')
            link_row = drop_link(db, aid)
        if link_row is None:
            drop_new(aid, DropBody(email=None, tz=body.tz), request)
            with database() as db:
                link_row = drop_link(db, aid)
        link = drop_out(link_row, request)['link']
        fid = folder_id(aid)
        text = plan_text(ath['name'], items, (body.note or '').strip(), link, fid)
        delivery = {'mode': 'none', 'sent': False}
        if email:
            msg = EmailMessage()
            msg['Subject'] = 'What your coach asks you to send'
            msg['To'] = email
            msg.set_content(text)
            delivery = mailer.send(msg)
        pid = str(uuid4())
        with LOCK, database() as db:
            if body.message:          # the athlete is already on their page: the message has no link to itself
                add_message(db, aid, 'coach', plan_text(ath['name'], items, (body.note or '').strip(), None))
            db.execute('INSERT INTO athlete_instructions VALUES(?,?,?,?,?,?,?)',
                       (pid, aid, json.dumps(items), (body.note or '').strip(), ctx.now(), ctx.now(), json.dumps({**delivery, 'email': email})))
        return {'id': pid, 'items': items, 'link': link, 'folder_id': fid,
                'connector': f'/api/v3/connectors/athletes/{fid}/inbox', 'text': text, 'delivery': delivery, 'mail': mailer.status()}

    # ------------------------------------------------------------------ team join ID and the team's instructions
    # Owner 2026-12-09: the coach makes a team in the Input chat and gives its athletes the team ID; an athlete enters it
    # under "Enter as athlete > Join a team" and is added to the team with their own Atlas. The coach's answer to the team
    # question (how many baselines) is kept on the server, so athletes who join later get the same instructions at once.
    # No login (owner decision): the ID only lets someone add themselves to that team; it shows nobody's data. The coach
    # can replace it (the old one stops working) or switch it off.
    JOIN_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'      # no 0/O, 1/I: easy to read out and type
    JOIN_DAILY = int(os.environ.get('ATLAS_JOIN_DAILY') or 200)   # joins per team ID per 24 h

    def norm_code(code):
        return ''.join(c for c in (code or '').upper() if c in JOIN_ALPHABET)

    def show_code(code):
        return f'{code[:4]}-{code[4:]}'

    def join_row(db, tid):
        r = db.execute('SELECT * FROM team_joins WHERE team_id=? AND revoked_at IS NULL ORDER BY created_at DESC', (tid,)).fetchone()
        return dict(r) if r else None

    def new_code(db, tid):
        db.execute('UPDATE team_joins SET revoked_at=? WHERE team_id=? AND revoked_at IS NULL', (ctx.now(), tid))
        while True:
            code = ''.join(secrets.choice(JOIN_ALPHABET) for _ in range(8))
            if not db.execute('SELECT 1 FROM team_joins WHERE code=?', (code,)).fetchone():
                break
        db.execute('INSERT INTO team_joins VALUES(?,?,?,NULL)', (code, tid, ctx.now()))
        return code

    def join_out(db, tid, row):
        joined = db.execute('SELECT COUNT(*) FROM team_join_log WHERE team_id=?', (tid,)).fetchone()[0]
        return {'code': show_code(row['code']) if row else None, 'created_at': row['created_at'] if row else None,
                'active': bool(row), 'joined': joined}

    @router.get('/teams/{tid}/join-code')
    def join_get(tid: str):
        """The team's join ID; made the first time it is asked for."""
        with LOCK, database() as db:
            must(db, 'teams', tid, 'Team')
            row = join_row(db, tid)
            if row is None and not db.execute('SELECT 1 FROM team_joins WHERE team_id=?', (tid,)).fetchone():
                new_code(db, tid)              # first time; a switched-off ID stays off until the coach makes a new one
                row = join_row(db, tid)
            return join_out(db, tid, row)

    @router.post('/teams/{tid}/join-code', status_code=201)
    def join_renew(tid: str):
        with LOCK, database() as db:
            must(db, 'teams', tid, 'Team')
            new_code(db, tid)
            return join_out(db, tid, join_row(db, tid))

    @router.delete('/teams/{tid}/join-code')
    def join_off(tid: str):
        with LOCK, database() as db:
            must(db, 'teams', tid, 'Team')
            db.execute('UPDATE team_joins SET revoked_at=? WHERE team_id=? AND revoked_at IS NULL', (ctx.now(), tid))
            return join_out(db, tid, None)

    def team_items(n):
        return [PlanItem(pipeline_id=sh['id'], module_id=x['module_id'], baselines=n, conditions=x.get('condition') or '')
                for sh in athlete_folder.shelves() for x in sh['parts'] if x['mode'] in ('file', 'export', 'mixed', 'checkin', 'typed')]

    def send_team_plan(aid, n, tz, request):
        return plan_send(aid, PlanBody(items=team_items(n), note='', email=None, message=True, tz=tz or 'UTC'), request)

    @router.get('/teams/{tid}/plan')
    def team_plan_get(tid: str):
        with database() as db:
            must(db, 'teams', tid, 'Team')
            r = db.execute('SELECT * FROM team_plans WHERE team_id=?', (tid,)).fetchone()
        return {'plan': {'baselines': r['baselines'], 'created_at': r['created_at']} if r else None}

    @router.post('/teams/{tid}/plan', status_code=201)
    def team_plan_send(tid: str, body: TeamPlanBody, request: Request):
        """Keep the team's answer and send the instructions to every athlete of the team now (and to every athlete who
        joins later)."""
        with LOCK, database() as db:
            must(db, 'teams', tid, 'Team')
            db.execute('INSERT INTO team_plans VALUES(?,?,?) ON CONFLICT(team_id) DO UPDATE SET baselines=excluded.baselines, '
                       'created_at=excluded.created_at', (tid, body.baselines, ctx.now()))
            aths = [dict(a) for a in db.execute('SELECT id, name FROM athletes WHERE team_id=? ORDER BY created_at', (tid,))]
        sent = []
        for a in aths:
            out = send_team_plan(a['id'], body.baselines, body.tz, request)
            sent.append({'athlete_id': a['id'], 'name': a['name'], 'link': out['link']})
        return {'plan': {'baselines': body.baselines}, 'parts': len(team_items(body.baselines)), 'sent': sent}

    # ------------------------------------------------------------------ team email (owner 2026-12-09: "an emailing system
    # ... he can send it to the athletes kind of like a CRM"). The addresses live here; the email itself is written and
    # sent from the coach's own mailbox (Gmail, Outlook or their email app), so this server never holds the coach's email
    # password. The log only records that the coach opened an email to these athletes, with its subject.
    def clean_email(v):
        v = (v or '').strip()
        if not v:
            return None
        if len(v) > 254 or v.count('@') != 1 or any(c in v for c in ' <>,;"\'()[]\\') or '.' not in v.split('@')[1]:
            raise HTTPException(422, 'That email address does not look right.')
        return v

    @router.get('/teams/{tid}/contacts')
    def team_contacts(tid: str):
        with database() as db:
            team = must(db, 'teams', tid, 'Team')
            rows = [dict(r) for r in db.execute(
                'SELECT a.id, a.name, c.email, c.source, '
                '(SELECT MAX(at) FROM athlete_email_log l WHERE l.athlete_id=a.id) AS last_emailed_at, '
                '(SELECT subject FROM athlete_email_log l WHERE l.athlete_id=a.id ORDER BY at DESC LIMIT 1) AS last_subject, '
                '(SELECT COUNT(*) FROM team_join_log j WHERE j.athlete_id=a.id) AS joined, '
                '(SELECT COUNT(*) FROM athlete_instructions i WHERE i.athlete_id=a.id) AS instructed '
                'FROM athletes a LEFT JOIN athlete_contacts c ON c.athlete_id=a.id WHERE a.team_id=? ORDER BY a.created_at', (tid,))]
        return {'team': {'id': team['id'], 'name': team['name']},
                'athletes': [{'athlete_id': r['id'], 'name': r['name'], 'email': r['email'], 'email_from': r['source'],
                              'joined_with_team_id': bool(r['joined']), 'instructions_sent': bool(r['instructed']),
                              'last_emailed_at': r['last_emailed_at'], 'last_subject': r['last_subject']} for r in rows]}

    @router.put('/athletes/{aid}/contact')
    def set_contact(aid: str, body: ContactBody):
        email = clean_email(body.email)
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            if email:
                db.execute('INSERT INTO athlete_contacts VALUES(?,?,?,?) ON CONFLICT(athlete_id) DO UPDATE SET '
                           'email=excluded.email, source=excluded.source, updated_at=excluded.updated_at', (aid, email, 'coach', ctx.now()))
            else:
                db.execute('DELETE FROM athlete_contacts WHERE athlete_id=?', (aid,))
        return {'athlete_id': aid, 'email': email}

    @router.post('/teams/{tid}/emails', status_code=201)
    def email_log(tid: str, body: EmailLogBody):
        with LOCK, database() as db:
            must(db, 'teams', tid, 'Team')
            ids = [r['id'] for r in db.execute(f'SELECT id FROM athletes WHERE team_id=? AND id IN ({",".join("?" * len(body.athlete_ids))})',
                                               [tid, *body.athlete_ids])]
            for aid in ids:
                db.execute('INSERT INTO athlete_email_log VALUES(?,?,?,?,?,?,?)',
                           (str(uuid4()), aid, tid, body.subject.strip()[:300], body.kind[:40], body.via[:20], ctx.now()))
        return {'logged': len(ids)}

    # Invites by address (owner 2026-12-09): right after the team is made nobody has joined yet, so the coach pastes the
    # athletes' addresses. Each address is kept with the team; when an athlete joins with that address it shows as joined.
    def invites_out(db, tid):
        rows = db.execute('SELECT i.*, a.name AS athlete_name FROM team_invites i LEFT JOIN athletes a ON a.id=i.athlete_id '
                          'WHERE i.team_id=? ORDER BY i.first_at, i.email', (tid,))
        return [{'id': r['id'], 'email': r['email'], 'first_invited_at': r['first_at'], 'last_invited_at': r['last_at'],
                 'times': r['times'], 'joined': bool(r['athlete_id']), 'athlete_id': r['athlete_id'],
                 'athlete_name': r['athlete_name'], 'joined_at': r['joined_at']} for r in rows]

    @router.get('/teams/{tid}/invites')
    def invites_get(tid: str):
        with database() as db:
            must(db, 'teams', tid, 'Team')
            return {'invites': invites_out(db, tid)}

    @router.post('/teams/{tid}/invites', status_code=201)
    def invites_add(tid: str, body: TeamInviteBody):
        """The coach opened the invite email to these addresses in their own mailbox. Bad addresses are returned, not kept."""
        good, bad = [], []
        for e in body.emails:
            try:
                v = clean_email(e)
            except HTTPException:
                v = None
            (good if v else bad).append(v.lower() if v else (e or '').strip()[:254])
        good = list(dict.fromkeys(good))
        with LOCK, database() as db:
            must(db, 'teams', tid, 'Team')
            now = ctx.now()
            for e in good:
                db.execute('INSERT INTO team_invites(id, team_id, email, first_at, last_at) VALUES(?,?,?,?,?) '
                           'ON CONFLICT(team_id, email) DO UPDATE SET last_at=excluded.last_at, times=times+1', (str(uuid4()), tid, e, now, now))
                # an athlete of this team already has this address: link it
                db.execute('UPDATE team_invites SET athlete_id=(SELECT c.athlete_id FROM athlete_contacts c JOIN athletes a ON a.id=c.athlete_id '
                           'WHERE a.team_id=? AND lower(c.email)=? LIMIT 1), joined_at=COALESCE(joined_at, ?) '
                           'WHERE team_id=? AND email=? AND athlete_id IS NULL AND EXISTS(SELECT 1 FROM athlete_contacts c JOIN athletes a '
                           'ON a.id=c.athlete_id WHERE a.team_id=? AND lower(c.email)=?)', (tid, e, now, tid, e, tid, e))
            return {'added': good, 'rejected': [b for b in bad if b], 'invites': invites_out(db, tid)}

    @router.delete('/teams/{tid}/invites/{iid}')
    def invites_del(tid: str, iid: str):
        with LOCK, database() as db:
            must(db, 'teams', tid, 'Team')
            n = db.execute('DELETE FROM team_invites WHERE id=? AND team_id=?', (iid, tid)).rowcount
            if not n:
                raise HTTPException(404, 'Invite not found.')
            return {'invites': invites_out(db, tid)}

    @router.post('/join', status_code=201)
    def join_team(body: JoinBody, request: Request):
        """An athlete adds themselves to a team with the team ID. Never merged with an existing athlete by name."""
        code, name = norm_code(body.code), body.name.strip()
        email = clean_email(body.email)
        if len(code) != 8 or not name:
            raise HTTPException(422, 'Type the team ID your coach gave you (8 letters and numbers) and your name.')
        since = (utc() - dt.timedelta(hours=24)).isoformat()
        aid = str(uuid4())
        with LOCK, database() as db:
            row = db.execute('SELECT * FROM team_joins WHERE code=? AND revoked_at IS NULL', (code,)).fetchone()
            if row is None:
                raise HTTPException(404, 'This team ID does not work. Check it with your coach; they may have made a new one.')
            if db.execute('SELECT COUNT(*) FROM team_join_log WHERE code=? AND at>?', (code, since)).fetchone()[0] >= JOIN_DAILY:
                raise HTTPException(429, 'Too many athletes joined with this team ID today. Try again tomorrow or ask your coach.')
            team = must(db, 'teams', row['team_id'], 'Team')
            db.execute('INSERT INTO athletes VALUES(?,?,?,?)', (aid, team['id'], name, ctx.now()))
            db.execute('INSERT INTO team_join_log VALUES(?,?,?,?,?)', (str(uuid4()), code, team['id'], aid, ctx.now()))
            if email:
                db.execute('INSERT INTO athlete_contacts VALUES(?,?,?,?)', (aid, email, 'athlete', ctx.now()))
                db.execute('UPDATE team_invites SET athlete_id=?, joined_at=? WHERE team_id=? AND email=? AND athlete_id IS NULL',
                           (aid, ctx.now(), team['id'], email.lower()))
            plan = db.execute('SELECT baselines FROM team_plans WHERE team_id=?', (team['id'],)).fetchone()
        if plan:
            out = send_team_plan(aid, plan['baselines'], body.tz, request)
            link = out['link']
        else:
            drop_new(aid, DropBody(email=None, tz=body.tz), request)
            with database() as db:
                link = drop_out(drop_link(db, aid), request)['link']
        return {'athlete_id': aid, 'name': name, 'team': team['name'], 'link': link, 'instructions': bool(plan)}

    # ------------------------------------------------------------------ coach: the athlete's folder
    @router.get('/connectors/folder')
    def folder_shelves():
        return {'shelves': athlete_folder.shelves()}

    def inbox_out(x):
        return {k: x[k] for k in ('id', 'pipeline_id', 'module_id', 'kind', 'filename', 'size', 'sha256', 'export_id',
                                  'received_at', 'expires_at', 'imported_at', 'imported_role', 'role', 'trial_id', 'trial_date', 'import_batch', 'source')}

    def trials_of(rows):
        """Files grouped into the athlete's trials (one send = one trial), oldest first, numbered per role."""
        out = {}
        for x in sorted(rows, key=lambda x: x['received_at']):
            t = out.setdefault(x['trial_id'] or x['id'], {'trial_id': x['trial_id'] or x['id'], 'pipeline_id': x['pipeline_id'],
                                                         'module_id': x['module_id'], 'role': x['role'], 'date': x['trial_date'],
                                                         'received_at': x['received_at'], 'files': [], 'imported_at': x['imported_at'],
                                                         'imported_role': x['imported_role'], 'source': x.get('source'),
                                                         'batch': (x.get('import_batch') or (x['imported_at'] or '')[:16]) or None})
            t['files'].append(inbox_out(x))
        n = {}
        for t in out.values():
            k = (t['pipeline_id'], t['module_id'], t['role'])
            n[k] = n.get(k, 0) + 1
            t['number'] = n[k]
        return list(out.values())

    def with_conditions(aid, trials):
        named = pairs.conditions(aid)
        for t in trials:                               # what the paired workout says was done; stored with the clip
            t['condition'] = next((named[f['id']] for f in t['files'] if f['id'] in named), None) if t['pipeline_id'] == 'P03' else None
        return trials

    @router.get('/connectors/athletes/{aid}/inbox')
    def inbox(aid: str, pipeline_id: str | None = None, module_id: str | None = None):
        """What the athlete put in their folder: files waiting per part, and the exports whose sessions fit it."""
        now = utc().isoformat()
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            inbox_sweep(db)
            q = 'SELECT * FROM athlete_inbox WHERE athlete_id=? AND deleted_at IS NULL AND expires_at>=?'
            args = [aid, now]
            if pipeline_id:
                q += ' AND pipeline_id=? AND module_id=?'
                args += [pipeline_id, module_id or '']
            rows = [dict(x) for x in db.execute(q + ' ORDER BY received_at DESC', args)]
        files = [inbox_out(x) for x in rows if x['kind'] == 'file']
        counts = {}
        for t in trials_of([x for x in rows if x['kind'] == 'file']):
            if not t['imported_at']:
                k = f"{t['pipeline_id']}/{t['module_id']}"
                counts[k] = counts.get(k, 0) + 1
        part = athlete_folder.part(pipeline_id, module_id) if pipeline_id else None
        sessions = []
        if part and part.get('kind') or not pipeline_id:
            for e in incoming(aid)['incoming']:
                kinds = [part['kind']] if part else list(e['counts'])
                n = sum(e['counts'].get(k, 0) for k in kinds if k != 'hrv')
                if n:
                    sessions.append({**e, 'fits_here': n})
        trials = with_conditions(aid, trials_of([x for x in rows if x['kind'] == 'file']))
        return {'files': files, 'trials': trials, 'exports': sessions, 'waiting': counts,
                'waiting_total': sum(counts.values()) + sum(1 for e in sessions if not e['filed'])}

    def inbox_row(db, aid, iid):
        x = db.execute('SELECT * FROM athlete_inbox WHERE id=? AND athlete_id=? AND deleted_at IS NULL', (iid, aid)).fetchone()
        if x is None or x['kind'] != 'file':
            raise HTTPException(404, 'This file is no longer in the athlete\'s folder.')
        return dict(x)

    @router.get('/connectors/athletes/{aid}/inbox/{iid}/file')
    def inbox_file(aid: str, iid: str):
        with database() as db:
            x = inbox_row(db, aid, iid)
        path = inbox_dir() / x['id'] / x['stored_name']
        if not path.is_file():
            raise HTTPException(404, 'The file is missing.')
        film = athlete_folder.is_video(x['filename'])                 # named as a video, so the browser can play it for the coach
        return FileResponse(path, filename=x['filename'], media_type='application/octet-stream' if not film else 'video/webm' if x['filename'].lower().endswith('.webm') else 'video/mp4',
                            headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @router.post('/connectors/athletes/{aid}/inbox/{iid}/imported')
    def inbox_imported(aid: str, iid: str, body: InboxDone):
        with LOCK, database() as db:
            x = inbox_row(db, aid, iid)
            if x['imported_at']:
                return {'imported': True, 'already': True, 'imported_at': x['imported_at'], 'role': x['imported_role']}
            mark_imported(db, aid, x['trial_id'] or iid, body.role, body.batch)
        if body.shelf_id:
            auto.typed(aid, x['trial_id'] or iid, body.role, body.shelf_id)
        return {'imported': True, 'already': False}

    @router.delete('/connectors/athletes/{aid}/inbox/{iid}/imported')
    def inbox_not_imported(aid: str, iid: str):
        """The upload that was announced with the route above failed, or its session was deleted: the files wait in the folder again."""
        with database() as db:
            x = inbox_row(db, aid, iid)
        auto.back(aid, x['trial_id'] or iid)
        return {'imported': False}

    def mark_imported(db, aid, trial, role, batch=None):
        now, keep = ctx.now(), (utc() + dt.timedelta(hours=IMPORTED_TTL_H)).isoformat()
        return db.execute('UPDATE athlete_inbox SET imported_at=?, imported_role=?, import_batch=?, expires_at=MIN(expires_at, ?) '
                   'WHERE athlete_id=? AND (id=? OR trial_id=?) AND imported_at IS NULL AND deleted_at IS NULL', (now, role, batch or now[:16], keep, aid, trial, trial)).rowcount > 0

    def new_files(db, aid):
        """What the athlete sent that the coach has not imported yet, per part, and when the coach last imported."""
        now = utc().isoformat()
        rows = [dict(x) for x in db.execute('SELECT * FROM athlete_inbox WHERE athlete_id=? AND deleted_at IS NULL AND expires_at>=?',
                                            (aid, now))]
        last = max((x['imported_at'] for x in rows if x['imported_at']), default=None)
        parts = {}
        for t in trials_of([x for x in rows if x['kind'] == 'file']):
            if t['imported_at']:
                continue
            k = (t['pipeline_id'], t['module_id'])
            pr = parts.setdefault(k, {'pipeline_id': k[0], 'module_id': k[1], 'name': (athlete_folder.part(*k) or {}).get('name', k[1]),
                                      'baseline': [], 'testing': [], 'exports': []})
            pr['testing' if t['role'] == 'testing' else 'baseline'].append(t['date'] or t['received_at'][:10])
        return {'last_import_at': last, 'parts': sorted(parts.values(), key=lambda p: (p['pipeline_id'], p['module_id']))}

    @router.get('/connectors/athletes/{aid}/new')
    def athlete_new(aid: str):
        """Trials the athlete added since the coach's last import (never the ones already imported), plus app exports
        with sessions not filed yet."""
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            inbox_sweep(db)
            out = new_files(db, aid)
        # weigh-ins fill P07 days in the chat (recorded through /used); HRV is never taken from an app, so it never waits
        exports = [e for e in incoming(aid)['incoming'] if any(n for k, n in e['unfiled'].items() if k in ('sleep', 'activity', 'weight'))]
        out['exports'] = [{k: e[k] for k in ('export_id', 'source_name', 'received_at', 'counts', 'filed', 'from', 'to')} for e in exports]
        # an export's nights/sessions go to the parts that read that kind (sleep -> P05, activity -> P11, weight -> P07)
        for e in exports:
            for sh in athlete_folder.shelves():
                for x in sh['parts']:
                    if x.get('kind') in ('sleep', 'activity', 'weight') and e['unfiled'].get(x['kind']):
                        k = (x['pipeline_id'], x['module_id'])
                        pr = next((p for p in out['parts'] if (p['pipeline_id'], p['module_id']) == k), None)
                        if pr is None:
                            pr = {'pipeline_id': k[0], 'module_id': k[1], 'name': x['name'], 'baseline': [], 'testing': [], 'exports': []}
                            out['parts'].append(pr)
                        pr['exports'].append({'source_name': e['source_name'], 'n': e['unfiled'][x['kind']], 'kind': x['kind']})
        out['parts'].sort(key=lambda p: (p['pipeline_id'], p['module_id']))
        trials = sum(len(p['baseline']) + len(p['testing']) for p in out['parts'])
        out['total'] = trials + len(exports)
        return out

    @router.get('/connectors/new')
    def all_new():
        """Per athlete: how many trials wait to be imported (for the team menu)."""
        now = utc().isoformat()
        with database() as db:
            rows = db.execute('SELECT athlete_id, COUNT(DISTINCT COALESCE(trial_id, id)) n FROM athlete_inbox WHERE kind=\'file\' '
                              'AND imported_at IS NULL AND deleted_at IS NULL AND expires_at>=? GROUP BY athlete_id', (now,)).fetchall()
            with_exports = [x['athlete_id'] for x in db.execute(
                "SELECT DISTINCT athlete_id FROM connector_exports WHERE via='athlete' AND expires_at>=?", (now,))]
            per_pipe = db.execute('SELECT athlete_id, pipeline_id, COUNT(DISTINCT COALESCE(trial_id, id)) n FROM athlete_inbox '
                                  "WHERE kind='file' AND imported_at IS NULL AND deleted_at IS NULL AND expires_at>=? "
                                  'GROUP BY athlete_id, pipeline_id', (now,)).fetchall()
        out = {x['athlete_id']: x['n'] for x in rows}
        pipes = {}   # per athlete and pipeline, so the Input conversation list can show where the new files go
        for x in per_pipe:
            if x['pipeline_id']:
                pipes.setdefault(x['athlete_id'], {})[x['pipeline_id']] = x['n']
        for aid in with_exports:      # app exports and connected accounts with sessions not filed yet (same count as /new)
            n = sum(1 for e in incoming(aid)['incoming'] if any(v for k, v in e['unfiled'].items() if k in ('sleep', 'activity', 'weight')))
            if n:
                out[aid] = out.get(aid, 0) + n
        return {'athletes': out, 'pipelines': pipes}

    @router.delete('/connectors/athletes/{aid}/inbox/{iid}')
    def inbox_delete(aid: str, iid: str):
        with LOCK, database() as db:
            inbox_row(db, aid, iid)
            shutil.rmtree(inbox_dir() / iid, ignore_errors=True)
            db.execute('UPDATE athlete_inbox SET deleted_at=? WHERE id=?', (ctx.now(), iid))
        return {'deleted': True}

    # ------------------------------------------------------------------ automatic sync (owner 2026-12-10)
    # Once an athlete connects an app, what they record there (a run, a night, a weigh-in) comes into their Atlas by
    # itself: the provider's webhook (Polar, Withings notify, Concept2) says something new is there and the Atlas fetches
    # it with the athlete's own key; an hourly check catches anything a webhook missed. New sessions collect in ONE
    # rolling "connected account" export per athlete and app (connector_exports id live-<athlete>-<app>), so the coach's
    # Connector / Import and the "N new" counts treat them like an export the athlete sent. Nothing in a webhook body is
    # trusted: it only names whose account to check.
    SYNC_BACKFILL_DAYS = 30           # first check after connecting: the last 30 days (Polar: only sessions after connecting)
    SYNC_OVERLAP_DAYS = 3             # later checks look back 3 days (late syncs from the watch, edited sessions)
    SYNC_KEEP = 400                   # sessions kept in one live export
    POLL_MIN = float(os.environ.get('ATLAS_CONNECTOR_POLL_MIN') or 60)      # 0 = no hourly check
    KICK_S = float(os.environ.get('ATLAS_CONNECTOR_KICK_S') or 15)          # webhook bursts collapse into one check
    INLINE = os.environ.get('ATLAS_CONNECTOR_SYNC_INLINE', '') == '1'       # tests: no background threads
    ATHLETE_APPS = ('intervals', 'polar', 'withings', 'concept2', 'wahoo', 'dropbox', 'googlehealth', 'garmin', 'fhir', 'strava', 'idun')  # garmin, idun: only when set up
    NUTRITION_BACKFILL_DAYS = max(1, int(os.environ.get('ATLAS_NUTRITION_BACKFILL_DAYS') or 14))   # first check: 2 weeks of days
    NUTRITION_OVERLAP_DAYS = 3
    NUTRITION_FILE_MAX_DAYS = max(1, int(os.environ.get('ATLAS_NUTRITION_FILE_MAX_DAYS') or 28))  # newest days of one export
    FHIR_BACKFILL_DAYS = int(os.environ.get('ATLAS_FHIR_BACKFILL_DAYS') or 365)    # first reading: lab results of the last year
    FHIR_OVERLAP_DAYS = 30            # later readings look back 30 days (results reach the record days after the draw)
    sync_guard = threading.Lock()
    sync_locks: dict[str, threading.Lock] = {}
    pending: set[str] = set()

    def background(fn, *args, delay=0.0, name='atlas-connector'):
        if INLINE:
            return fn(*args)

        def run():
            if delay:
                time.sleep(delay)
            try:
                fn(*args)
            except Exception as exc:  # noqa: BLE001 - a background check must never take the server down
                print(f'[atlas connectors] {name}: {type(exc).__name__}: {exc}', flush=True)
        threading.Thread(target=run, daemon=True, name=name).start()

    def setting(key):
        with database() as db:
            row = db.execute('SELECT value FROM connector_settings WHERE key=?', (key,)).fetchone()
        return vault.open_(row['value'], f'setting:{key}')['v'] if row else None

    def set_setting(key, value):
        with LOCK, database() as db:
            db.execute('INSERT OR REPLACE INTO connector_settings VALUES(?,?,?)',
                       (key, vault.seal({'v': value}, f'setting:{key}'), ctx.now()))

    def notify_key():
        """A random key in the Withings callback URL, so only Withings (which got the URL from the Atlas) can kick a check."""
        k = setting('notify_key')
        if not k:
            k = secrets.token_urlsafe(24)
            set_setting('notify_key', k)
        return k

    def garmin_key():
        """A random key in the Garmin push address: Garmin signs nothing and its client id is public."""
        k = setting('garmin_push_key')
        if not k:
            k = secrets.token_urlsafe(24)
            set_setting('garmin_push_key', k)
        return k

    def strava_key():
        key = setting('strava_verify_token')
        if not key:
            key = secrets.token_urlsafe(24)
            set_setting('strava_verify_token', key)
        return key

    def concept2_key():
        k = os.environ.get('ATLAS_CONCEPT2_WEBHOOK_KEY', '').strip() or setting('concept2_webhook_key')
        if not k:
            k = secrets.token_urlsafe(24)
            set_setting('concept2_webhook_key', k)
        return k

    def live_id(aid, pid):
        return f'live-{aid}-{pid}'

    def merge_live(aid, p, fresh):
        eid = live_id(aid, p.id)
        now = utc()
        with LOCK, database() as db:
            r = db.execute('SELECT * FROM connector_exports WHERE id=?', (eid,)).fetchone()
            items = {i['id']: i for i in vault.open_(r['items'], eid)} if r else {}
            for i in fresh:
                items[i.id] = i.__dict__ | {'raw': None}
            oldest = (now - dt.timedelta(hours=WAIT_TTL_H)).date().isoformat()     # a waiting session goes after 366 days, like a file
            keep = sorted((x for x in items.values() if x['date'] >= oldest), key=lambda x: x['date'], reverse=True)[:SYNC_KEEP]
            synthetic = int(bool(keep) and all(x.get('synthetic') for x in keep))
            exp = (now + dt.timedelta(hours=WAIT_TTL_H)).isoformat()
            notes = json.dumps([f'Sent automatically from the athlete\'s connected {p.name} account.'])
            if r:
                db.execute('UPDATE connector_exports SET items=?, synthetic=?, created_at=?, expires_at=?, notes=? WHERE id=?',
                           (vault.seal(keep, eid), synthetic, now.isoformat(), exp, notes, eid))
            else:
                db.execute('INSERT INTO connector_exports(id, athlete_id, source, source_name, filename, items, notes, ai_allowed, '
                           'synthetic, created_at, expires_at, via) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                           (eid, aid, p.id, f'{p.name} (connected account)', 'connected account', vault.seal(keep, eid), notes,
                            int(p.ai_allowed), synthetic, now.isoformat(), exp, 'athlete'))
        auto.kick(aid)

    def live_items(aid, pid) -> list[dict]:
        eid = live_id(aid, pid)
        with database() as db:
            r = db.execute('SELECT items FROM connector_exports WHERE id=?', (eid,)).fetchone()
        return vault.open_(r['items'], eid) if r else []

    def live_changed(aid, p, item) -> bool:
        old = next((x for x in live_items(aid, p.id) if x['id'] == item.id), None)
        return old is not None and old['summary'] != item.summary

    HUB = 'intervals'                 # Intervals.icu passes on workouts from watches that may also be connected directly

    def from_other_app(aid, p, item) -> bool:
        """The same workout already came through the other route: same date and sport, started within 2 minutes."""
        def minute(s):
            h, _, m = str(s.get('start_local') or '').partition(':')
            return int(h) * 60 + int(m[:2]) if h.isdigit() and m[:2].isdigit() else None
        at = minute(item.summary) if item.kind == 'activity' else None
        if at is None:
            return False
        others = [x for x in ATHLETE_APPS if x != HUB] if p.id == HUB else [HUB]
        for pid in others:
            for x in live_items(aid, pid):
                if x['kind'] == 'activity' and x['date'] == item.date and x['summary'].get('sport') == item.summary.get('sport'):
                    other = minute(x['summary'])
                    if other is not None and abs(other - at) <= 2:
                        return True
        return False

    def sync_account(acc_id, why='poll', min_gap_s=0.0, whole=False) -> dict:
        """whole: read the full first-check window again; waits for a check that is running, which would move the cursor back."""
        with sync_guard:
            lock = sync_locks.setdefault(acc_id, threading.Lock())
        if not (lock.acquire(timeout=300) if whole else lock.acquire(blocking=False)):
            return {'skipped': 'a check is already running'}
        try:
            if whole:
                with LOCK, database() as db:
                    db.execute('UPDATE connector_accounts SET last_sync_at=NULL WHERE id=?', (acc_id,))
            with database() as db:
                a = db.execute('SELECT athlete_id, provider FROM connector_accounts WHERE id=?', (acc_id,)).fetchone()
            wait = gw.waiting(acc_id)
            if wait and (wait['rate_limited'] or why == 'hourly check'):       # a person may try again before the pause ends, unless the provider asked for it
                return {'skipped': f'waiting until {wait["next_try_at"][:16]} UTC after an error', 'new': 0}
            if a and suspended(a['provider']):
                return {'skipped': 'this connector is switched off for now', 'new': 0}
            run = gw.run_start(a['athlete_id'], a['provider'], acc_id, why) if a else None
            try:
                res = _sync(acc_id, why, min_gap_s)
            except BaseException as exc:
                if run:
                    gw.run_end(run, 'failed', error=type(exc).__name__)
                raise
            errors = res.get('errors') or ([res['error']] if res.get('error') else [])
            failed = bool(res.get('error')) or res.get('failed', False)
            if run:
                gw.run_end(run, 'skipped' if 'skipped' in res else 'failed' if failed else 'partial' if errors else 'ok',
                           {**(res.get('counts') or {}), **({'gateway': res['gateway']} if res.get('gateway') else {})}, res.get('skipped') or '; '.join(errors[:3]))
            if failed or res.get('retry_after') is not None:
                gw.failed(acc_id, res.get('retry_after'))
            elif 'skipped' not in res:
                gw.worked(acc_id)
            return res
        finally:
            lock.release()

    def _sync(acc_id, why, min_gap_s):
        with database() as db:
            row = db.execute('SELECT * FROM connector_accounts WHERE id=?', (acc_id,)).fetchone()
        if row is None or row['status'] != 'connected':
            return {'skipped': 'not connected'}
        a = dict(row)
        with database() as db:
            if age_gate.held(db, a['athlete_id']):
                return {'skipped': 'no agreement for this athlete', 'new': 0}
        p = provider(a['provider'])
        now = utc()
        if min_gap_s and a['last_sync_at'] and (now - dt.datetime.fromisoformat(a['last_sync_at'])).total_seconds() < min_gap_s:
            return {'skipped': 'checked a moment ago', 'new': 0}
        try:
            t = tokens_of(p, a)
        except HTTPException as exc:
            return {'error': str(exc.detail), 'new': 0}
        if getattr(p, 'file_source', False):
            return sync_files(a, p, t, why, now)
        if getattr(p, 'lab_source', False):
            return sync_labs(a, p, t, why, now)
        if getattr(p, 'nutrition_source', False):
            return sync_nutrition(a, p, t, why, now)
        if getattr(p, 'activity_source', False):
            return sync_strava(a, p, t, why, now)

        def stored(kind):
            with database() as db:
                return cached(db, a['id'], kind)
        # last_sync_at is the cursor: it moves only after something was read
        got = p.fetch_incremental(t, a['last_sync_at'], now.date(), SYNC_BACKFILL_DAYS, SYNC_OVERLAP_DAYS, stored)
        found, errors = got.items, got.errors
        start = (now.date() - dt.timedelta(days=SYNC_BACKFILL_DAYS) if not a['last_sync_at'] else
                 dt.datetime.fromisoformat(a['last_sync_at']).date() - dt.timedelta(days=SYNC_OVERLAP_DAYS))
        kept = {}
        try:
            kept = gw.take_items(a['athlete_id'], p, a['id'], found)
        except Exception as exc:  # noqa: BLE001 - the shelves go on even if the gateway cannot store
            errors.append(f'Originals were not kept this time ({type(exc).__name__}).')
        key = f'{a["athlete_id"]}:{p.id}'
        with database() as db:
            seen = {(x['kind'], x['item_id']) for x in db.execute('SELECT kind, item_id FROM connector_synced WHERE account_id=?', (key,))}
            filed = {x['item_id'] for x in db.execute('SELECT item_id FROM connector_imports WHERE athlete_id=? AND provider=?',
                                                       (a['athlete_id'], p.id))}
        new = [i for i in found if (i.kind, i.id) not in seen]
        fresh = [i for i in new if i.id not in filed]          # the coach already filed it from the sign-in window
        aid = a['athlete_id']
        n_weigh, handled = weighins.file(aid, p, [i for i in found if i.kind == 'weight' and i.id not in filed])
        waiting = [i for i in fresh if i.id not in handled and not from_other_app(aid, p, i)]
        if p.push_only:                           # Garmin sends a night again once it has scored it
            waiting += [i for i in found if (i.kind, i.id) in seen and i.id not in filed and i.id not in handled and live_changed(aid, p, i)]
        if waiting:
            merge_live(aid, p, waiting)
        if fresh:
            weather.queue(a['athlete_id'], fresh)          # P08: the weather of each workout
        counts = {}
        for i in fresh:
            counts[i.kind] = counts.get(i.kind, 0) + 1
        if n_weigh and not counts.get('weight'):
            counts['weight'] = n_weigh            # a corrected reading
        warn = p.warning(t)
        if warn:
            errors.append(warn)
            found = found or [warn]               # not a failed check: the account works, one switch is off
        if hasattr(p, 'nutrition_days'):           # Intervals.icu: the day's macros also become P07 app days
            start_n, end_n = nutrition_window(a, now)
            try:
                days, _ = p.nutrition_days(t, start_n, end_n)
                found = found or list(days)
                n_sent, _ = file_app_days(a['athlete_id'], f'{a["athlete_id"]}:{p.id}', p.name, days, now)
                if n_sent:
                    counts['nutrition'] = n_sent
            except ConnectorError as exc:
                errors.append(str(exc))
        if hasattr(p, 'lift_sessions'):            # weight and reps typed in the description: they wait for a check (P04)
            try:
                n_lifts = lift_box.take(a['athlete_id'], p, p.lift_sessions(t, start, now.date()))
                if n_lifts:
                    counts['lifts_to_check'] = n_lifts
                if pairing.guesses() and not privacy.athlete_form():          # an athlete who was asked was promised this check
                    lift_box.file_clear(a['athlete_id'])
            except ConnectorError as exc:
                errors.append(str(exc))
            except Exception as exc:  # noqa: BLE001 - one odd description must not stop the sync
                errors.append(f'{p.name} lifts: {type(exc).__name__}')
        wait = got.retry_after
        if hasattr(p, 'workouts'):                 # titles, notes and samples, for the videos of these workouts (pairing.py)
            try:
                pairs.take_workouts(aid, p, a['id'], p.workouts(t, min(start, now.date() - dt.timedelta(days=pairing.LOOKBACK_DAYS)), now.date()))
                pairs.refresh(aid)                 # first: which days have a video
                n_samples, problems, pause = pairs.fetch_samples(aid, p, t)
                errors += problems
                wait = pause if pause is not None else wait
                if n_samples:
                    counts['heart_rate'] = n_samples
                    pairs.refresh(aid)             # what the watch recorded can stop an automatic match
            except ConnectorError as exc:
                errors.append(str(exc))
                if isinstance(exc, RateLimited):
                    wait = exc.retry_after or 0
            except Exception as exc:  # noqa: BLE001 - one odd workout must not stop the sync
                errors.append(f'{p.name} titles: {type(exc).__name__}')
        note = json.dumps({'why': why, 'at': now.isoformat(), 'new': counts, 'errors': errors[:3]})
        with LOCK, database() as db:
            for i in new:
                db.execute('INSERT OR IGNORE INTO connector_synced VALUES(?,?,?,?,?)', (key, i.kind, i.id, i.date, now.isoformat()))
            if errors and not found:      # nothing read: keep the window open for the next check
                db.execute('UPDATE connector_accounts SET last_error=?, last_sync_note=?, updated_at=? WHERE id=?',
                           ('; '.join(errors[:3]), note, ctx.now(), acc_id))
            else:
                db.execute('UPDATE connector_accounts SET last_sync_at=?, last_error=?, last_sync_note=?, updated_at=? WHERE id=?',
                           (now.isoformat(), '; '.join(errors[:3]) or None, note, ctx.now(), acc_id))
        auto.kick(aid)
        return {'new': len(fresh) + counts.get('nutrition', 0), 'counts': counts, 'errors': errors, 'gateway': kept,
                'failed': bool(errors) and not found, 'retry_after': wait}

    def sync_strava(a, p, t, why, now):
        """Strava: only the athlete's own list, replaced at every check, never older than 7 days (strava.py says why)."""
        from . import strava
        strava_expire()
        errors, rows, wait = [], [], None
        on = strava.workflows()['athlete_list']['enabled']
        if on:
            try:
                rows = p.activities(t)
            except ConnectorError as exc:
                errors.append(str(exc))
                wait = getattr(exc, 'retry_after', None) or (0 if isinstance(exc, RateLimited) else None)
        note = json.dumps({'why': why, 'at': now.isoformat(), 'new': {}, 'errors': errors})
        with LOCK, database() as db:
            if not errors:
                db.execute('DELETE FROM connector_cache WHERE account_id=?', (a['id'],))
                for r in rows:
                    key = f'{a["id"]}:strava:{r["id"]}'
                    db.execute('INSERT OR REPLACE INTO connector_cache VALUES(?,?,?,?,?)', (key, a['id'], 'strava', vault.seal(r, key), ctx.now()))
            db.execute('UPDATE connector_accounts SET last_sync_at=COALESCE(?, last_sync_at), last_error=?, last_sync_note=?, updated_at=? WHERE id=?',
                       (None if errors else now.isoformat(), '; '.join(errors) or None, note, ctx.now(), a['id']))
        return {'new': 0, 'counts': {'listed_for_athlete': len(rows)} if on else {}, 'errors': errors, 'failed': bool(errors), 'retry_after': wait}

    def strava_expire():
        from .strava import KEEP_DAYS
        with LOCK, database() as db:
            db.execute("DELETE FROM connector_cache WHERE kind='strava' AND received_at<?", ((utc() - dt.timedelta(days=KEEP_DAYS)).isoformat(),))

    def strava_list(aid) -> list[dict]:
        strava_expire()
        with database() as db:
            a = account(db, aid, 'strava')
            rows = cached(db, a['id'], 'strava') if a and a['status'] == 'connected' else []
        return sorted(rows, key=lambda r: str(r.get('start_date_local')), reverse=True)

    class _Upload:          # what auto_file expects from an upload: .file
        def __init__(self, fh):
            self.file = fh

    def file_arrived(aid, app, name) -> bool:
        """Did this file app's file reach the athlete's Atlas (also when it was imported or removed since)?"""
        stem = name.rsplit('.', 1)[0]                     # a Muse CSV is kept as EDF
        with database() as db:
            rows = db.execute('SELECT filename FROM athlete_inbox WHERE athlete_id=? AND (source=? OR source LIKE ?)', (aid, app, f'{app} (%')).fetchall()
            rows += db.execute('SELECT filename FROM connector_exports WHERE athlete_id=?', (aid,)).fetchall()
        return any((r['filename'] or '').rsplit('.', 1)[0] == stem for r in rows)

    def file_ended(key, fid, name, problem):
        with LOCK, database() as db:
            db.execute('INSERT OR REPLACE INTO connector_files VALUES(?,?,?,?,?)', (key, fid, name, problem, ctx.now()))

    def file_unseen(key, fids):
        """Not fetched: it must not count as sent. A file that ended well or was refused for itself keeps its row."""
        with LOCK, database() as db:
            db.executemany("DELETE FROM connector_synced WHERE account_id=? AND kind='file' AND item_id=? AND NOT EXISTS "
                           '(SELECT 1 FROM connector_files f WHERE f.account_id=connector_synced.account_id AND f.item_id=connector_synced.item_id)',
                           [(key, x) for x in fids])

    def sync_files(a, p, t, why, now):
        """A file app (Dropbox): each new file in the athlete's Atlas folder goes through the any-file sorter, like a file
        the athlete drops on their page. Sent once per version (file id + content hash). connector_files keeps how each one
        ended, so a file the Atlas could not use stays listed as a problem for as long as it is in the folder."""
        key = f'{a["athlete_id"]}:{p.id}'
        errors, kept, sent, wait = [], [], 0, None
        with database() as db:
            link = db.execute('SELECT * FROM connector_drop_links WHERE athlete_id=? AND revoked_at IS NULL ORDER BY created_at DESC',
                              (a['athlete_id'],)).fetchone()
            seen = {x['item_id'] for x in db.execute("SELECT item_id FROM connector_synced WHERE account_id=? AND kind='file'", (key,))}
            ended = {x['item_id']: x['problem'] for x in db.execute('SELECT item_id, problem FROM connector_files WHERE account_id=?', (key,))}
        try:
            files = p.list_files(t) if link else []
            if not link:
                errors.append(f'The athlete has no Atlas link: files wait in {p.name} until the coach makes one.')
        except ConnectorError as exc:
            files, errors, wait = [], [str(exc)], getattr(exc, 'retry_after', None) or (0 if isinstance(exc, RateLimited) else None)
        ids = [f'{f.get("id")}:{f.get("content_hash") or f.get("rev") or ""}' for f in files]
        for f, fid in zip(files, ids):              # rows of an older version, which kept no outcome: the ones that arrived are done
            if fid in seen and fid not in ended and file_arrived(a['athlete_id'], p.name, str(f.get('name') or 'file')[:200]):
                file_ended(key, fid, str(f.get('name') or 'file')[:200], None)
                ended[fid] = None
        for f, fid in zip(files, ids):
            name = str(f.get('name') or 'file')[:200]
            if fid in ended:
                if ended[fid]:
                    kept.append(f'{name}: {ended[fid]}')
                continue
            # new, or marked as seen by an older version, which did that with failed downloads too: fetched (again)
            res = {}
            try:
                with tempfile.TemporaryFile() as fh:
                    p.download(t, str(f.get('id')), fh)
                    fh.seek(0)
                    res = auto_file(dict(link), _Upload(fh), name, p.name)
            except (FileRefused, HTTPException) as exc:
                res = {'error': str(getattr(exc, 'detail', exc))}
            except NotAllowed as exc:
                errors.append(str(exc))
                file_unseen(key, ids)
                break
            except (ConnectorError, httpx.HTTPError) as exc:         # the download failed, not the file: it stays new and is fetched at the next check
                errors.append(f'{name}: {exc if isinstance(exc, ConnectorError) else "no answer in time."} It is tried again.')
                file_unseen(key, [fid])
                if isinstance(exc, RateLimited):
                    wait = exc.retry_after or 0
                    break
                continue
            if res.get('ok'):
                sent += 1
            elif res.get('error'):
                errors.append(f'{name}: {res["error"]}')
            with LOCK, database() as db:          # sent once: a file the Atlas cannot sort is not fetched again either
                db.execute('INSERT OR IGNORE INTO connector_synced VALUES(?,?,?,?,?)',
                           (key, 'file', fid, str(f.get('client_modified') or now.isoformat())[:10], now.isoformat()))
            file_ended(key, fid, name, res.get('error'))
        note = json.dumps({'why': why, 'at': now.isoformat(), 'new': {'file': sent} if sent else {}, 'errors': errors[:3]})
        with LOCK, database() as db:
            db.execute('UPDATE connector_accounts SET last_sync_at=?, last_error=?, last_sync_note=?, updated_at=? WHERE id=?',
                       (now.isoformat(), '; '.join((errors + kept)[:3]) or None, note, ctx.now(), a['id']))
        look_at_pairs(a['athlete_id'])
        return {'new': sent, 'counts': {'file': sent} if sent else {}, 'errors': errors, 'retry_after': wait}

    BLOOD_SHELVES = ('P01/biomarkers', 'P05/recovery_blood', 'P09/injury_blood')

    def sync_labs(a, p, t, why, now):
        """Health record (SMART on FHIR): each collection date with one of the Atlas's markers becomes a trial on the blood
        shelves (P01 lab CSV, P05 / P09 entry JSON), like a file the athlete adds. The shelves the coach's plan asks for get
        it; with no blood shelf in the plan, every shelf with at least one of its markers. A date is sent once per version:
        a result that reaches the record later replaces a version the coach has not imported yet."""
        aid = a['athlete_id']
        key = f'{aid}:{p.id}'
        x = t.extra or {}
        since = (now.date() - dt.timedelta(days=FHIR_BACKFILL_DAYS) if not a['last_sync_at'] else
                 dt.datetime.fromisoformat(a['last_sync_at']).date() - dt.timedelta(days=FHIR_OVERLAP_DAYS))
        errors, notes, sent = [], [], 0
        try:
            groups = fhir.by_date(p.observations(t, since))
            gender = str(p.patient(t).get('gender') or '').lower()
        except ConnectorError as exc:
            groups, gender = {}, ''
            errors.append(str(exc))
        sex = gender if gender in ('male', 'female') else 'not given'
        synthetic = x.get('vendor') in ('smart', 'epic-sandbox') or demo.enabled()
        system = x.get('system') or 'Health record'
        counts, asked = shelf_counts(aid)
        planned = [s for s in BLOOD_SHELVES if s in asked]
        plan_new: dict[str, list] = {}
        with database() as db:
            prior = {(r['shelf'], r['date']): dict(r) for r in db.execute('SELECT * FROM fhir_sent WHERE account_key=?', (key,))}
        for date in sorted(groups):
            rows = groups[date]
            dg = fhir.digest(rows)
            for shelf in (planned or BLOOD_SHELVES):
                if shelf == 'P01/biomarkers':
                    made = fhir.p01_csv(date, rows, sex, system, synthetic)
                    doc = (f'health_record_labs_{date.replace("-", "")}.csv', made[0]) if made else None
                else:
                    made = fhir.blood_entry(shelf, date, rows, sex, system, synthetic)
                    doc = None
                    if made:
                        pid_, mid_ = shelf.split('/')
                        body = {'atlas_entry': f'{pid_.lower()}.{mid_}/1', **made[0],
                                athlete_form.FORM_TAG: {'protocol': 'morning_fasted', 'label': f'Health record labs {date}', 'via': 'fhir'}}
                        doc = (f'{mid_}_entry_{date.replace("-", "")}.json', json.dumps(body, indent=1).encode())
                if not made:
                    continue
                notes += made[1]
                old = prior.get((shelf, date))
                if old and old['digest'] == dg:
                    continue
                role = None
                if old and old['iid']:
                    auto.release(aid, old['iid'])
                    with LOCK, database() as db:
                        r = db.execute('SELECT imported_at, role FROM athlete_inbox WHERE id=?', (old['iid'],)).fetchone()
                        if r and r['imported_at']:
                            notes.append(f'{shelf} {date}: newer results reached the record after the coach imported this date; '
                                         'the imported version stays (add the newer values by hand if needed).')
                            db.execute('UPDATE fhir_sent SET digest=?, at=? WHERE account_key=? AND shelf=? AND date=?',
                                       (dg, now.isoformat(), key, shelf, date))
                            continue
                        if r:
                            role = r['role']
                            db.execute('UPDATE athlete_inbox SET deleted_at=? WHERE id=?', (now.isoformat(), old['iid']))
                plan_new.setdefault(shelf, []).append((date, dg, doc, role))
        for shelf, items in plan_new.items():
            part = athlete_folder.part(*shelf.split('/'))
            need = (asked.get(shelf) or {}).get('baselines') or 2
            have = counts.get(shelf, {}).get('baseline', 0)
            n_new, k = sum(1 for i in items if i[3] is None), 0
            for date, dg, doc, role in items:
                if role is None:   # oldest first are baselines; the newest is the test once enough baselines are on file
                    role = 'testing' if k == n_new - 1 and have + k >= need else 'baseline'
                    k += 1
                res = keep_file(aid, part, io.BytesIO(doc[1]), doc[0], {'id': str(uuid4()), 'role': role, 'date': date}, p.name)
                sent += 1
                with LOCK, database() as db:
                    db.execute('INSERT OR REPLACE INTO fhir_sent VALUES(?,?,?,?,?,?)', (key, shelf, date, dg, res.get('iid'), now.isoformat()))
                    db.execute('INSERT OR IGNORE INTO connector_synced VALUES(?,?,?,?,?)', (key, 'lab', f'{shelf}|{date}|{dg}', date, now.isoformat()))
        note = json.dumps({'why': why, 'at': now.isoformat(), 'new': {'lab': sent} if sent else {}, 'errors': errors[:3],
                           'notes': sorted(set(notes))[:20], 'dates': len(groups)})
        with LOCK, database() as db:
            if errors and not groups:
                db.execute('UPDATE connector_accounts SET last_error=?, last_sync_note=?, updated_at=? WHERE id=?',
                           ('; '.join(errors[:3]), note, ctx.now(), a['id']))
            else:
                db.execute('UPDATE connector_accounts SET last_sync_at=?, last_error=?, last_sync_note=?, updated_at=? WHERE id=?',
                           (now.isoformat(), '; '.join(errors[:3]) or None, note, ctx.now(), a['id']))
        return {'new': sent, 'counts': {'lab': sent} if sent else {}, 'errors': errors, 'notes': sorted(set(notes))}

    def nutrition_window(a, now):
        """Finished days only (today's log is still growing): the first check takes the last NUTRITION_BACKFILL_DAYS days,
        later checks go back NUTRITION_OVERLAP_DAYS days so a day edited after midnight is sent again."""
        end = now.date() - dt.timedelta(days=1)
        if not a['last_sync_at']:
            return end - dt.timedelta(days=NUTRITION_BACKFILL_DAYS - 1), end
        return min(end, dt.datetime.fromisoformat(a['last_sync_at']).date() - dt.timedelta(days=NUTRITION_OVERLAP_DAYS)), end

    def file_app_days(aid, key, source_name, days: dict, now) -> tuple[int, list[str]]:
        """Food-app days (nutrition_apps.entry) -> trials on the P07 intake shelf, like a day the athlete types. A date
        is sent once per version: a day changed in the app replaces the version the coach has not imported yet. Oldest
        new days are baselines; the newest is the test once enough baselines are on file (owner rule: >= 2)."""
        part = athlete_folder.part('P07', 'intake')
        notes, todo = [], []
        with database() as db:
            prior = {r['date']: dict(r) for r in db.execute('SELECT * FROM app_days_sent WHERE account_key=?', (key,))}
        for date in sorted(days):
            e = days[date]
            dg = nutrition_apps.digest(e)
            old = prior.get(date)
            if old and old['digest'] == dg:
                continue
            role = None
            if old and old['iid']:
                auto.release(aid, old['iid'])
                with LOCK, database() as db:
                    r = db.execute('SELECT imported_at, role FROM athlete_inbox WHERE id=?', (old['iid'],)).fetchone()
                    if r and r['imported_at']:
                        notes.append(f'{date}: the day changed in the app after the coach imported it; the imported version stays.')
                        db.execute('UPDATE app_days_sent SET digest=?, at=? WHERE account_key=? AND date=?', (dg, now.isoformat(), key, date))
                        continue
                    if r:
                        role = r['role']
                        db.execute('UPDATE athlete_inbox SET deleted_at=? WHERE id=?', (now.isoformat(), old['iid']))
            todo.append((date, dg, e, role))
        counts, asked = shelf_counts(aid)
        need = (asked.get('P07/intake') or {}).get('baselines') or 2
        have = counts.get('P07/intake', {}).get('baseline', 0)
        n_new, k, sent = sum(1 for x in todo if x[3] is None), 0, 0
        for date, dg, e, role in todo:
            if role is None:
                role = 'testing' if k == n_new - 1 and have + k >= need else 'baseline'
                k += 1
            route = e['app']['route']
            body = {**e, athlete_form.FORM_TAG: {'protocol': nutrition_apps.protocol(route), 'label': nutrition_apps.label(e),
                                                 'via': route}}
            res = keep_file(aid, part, io.BytesIO(json.dumps(body, indent=1).encode()), f'intake_entry_{date.replace("-", "")}.json',
                            {'id': str(uuid4()), 'role': role, 'date': date}, source_name)
            sent += 1
            with LOCK, database() as db:
                db.execute('INSERT OR REPLACE INTO app_days_sent VALUES(?,?,?,?,?)', (key, date, dg, res.get('iid'), now.isoformat()))
                db.execute('INSERT OR IGNORE INTO connector_synced VALUES(?,?,?,?,?)', (key, 'nutrition', f'{date}|{dg}', date, now.isoformat()))
        return sent, notes

    def sync_nutrition(a, p, t, why, now):
        """A food app hub (Google Health): each finished day with food or drinks becomes a P07 app day."""
        start, end = nutrition_window(a, now)
        errors, notes, sent, days = [], [], 0, {}
        try:
            days, notes = p.nutrition_days(t, start, end)
        except ConnectorError as exc:
            errors.append(str(exc))
        if days:
            sent, more = file_app_days(a['athlete_id'], f'{a["athlete_id"]}:{p.id}', p.name, days, now)
            notes += more
        note = json.dumps({'why': why, 'at': now.isoformat(), 'new': {'nutrition': sent} if sent else {}, 'errors': errors[:3],
                           'notes': notes[:20], 'days': len(days)})
        with LOCK, database() as db:
            if errors and not days:
                db.execute('UPDATE connector_accounts SET last_error=?, last_sync_note=?, updated_at=? WHERE id=?',
                           ('; '.join(errors[:3]), note, ctx.now(), a['id']))
            else:
                db.execute('UPDATE connector_accounts SET last_sync_at=?, last_error=?, last_sync_note=?, updated_at=? WHERE id=?',
                           (now.isoformat(), '; '.join(errors[:3]) or None, note, ctx.now(), a['id']))
        return {'new': sent, 'counts': {'nutrition': sent} if sent else {}, 'errors': errors, 'notes': notes}

    def kick(acc_id, why='webhook'):
        """A webhook said there is something new: check this account once, a few seconds later (bursts collapse)."""
        with sync_guard:
            if acc_id in pending:
                return
            pending.add(acc_id)

        def run():
            with sync_guard:
                pending.discard(acc_id)
            sync_account(acc_id, why)
        background(run, delay=0 if INLINE else KICK_S, name='atlas-connector-webhook')

    # ---- videos and their workouts (owner 2026-12-26), pairing.py
    def video_role(aid, key, day, iid):
        counts, asked = shelf_counts(aid, leave_out=iid)
        return sorter.role_for(key, asked, counts, day)

    def drop_tz(aid):
        with database() as db:
            row = db.execute('SELECT tz FROM connector_drop_links WHERE athlete_id=? AND revoked_at IS NULL ORDER BY created_at DESC', (aid,)).fetchone()
        return row['tz'] if row else None

    def video_cadence(sha):
        """Steps per minute the running analysis measured in this video, from its own report."""
        with database() as db:
            rows = [r['id'] for r in db.execute(
                "SELECT r.id FROM atlas_reports r JOIN atlas_files f ON f.shelf_id=json_extract(r.inputs, '$.test_shelf_id') "
                "WHERE f.sha256=? AND r.pipeline_id='P03' AND r.module_id='gait' ORDER BY r.created_at DESC LIMIT 3", (sha,))]
        for rid in rows:
            try:
                doc = json.loads((ctx.report_dir(rid) / 'evidence.json').read_text(encoding='utf-8'))
                got = [s['values'].get('gait.cadence_spm.pose2d') for s in doc['sessions']]
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            if len(got) == 1 and got[0]:
                return float(got[0])
        return None

    pairs = pairing.Pairing(ctx, gw, inbox_dir=inbox_dir, role_for=video_role, tz_of=drop_tz, video_cadence=video_cadence,
                            background=lambda fn, *a: background(fn, *a, name='atlas-start-of-exercise'))

    def fetch_missing(aid):
        """A video of a day whose workout has no samples here yet: check that connected app now."""
        with database() as db:
            acc = [dict(x) for x in db.execute("SELECT id, provider FROM connector_accounts WHERE athlete_id=? AND status='connected'", (aid,))]
        for x in acc:
            if pairs.missing_samples(aid, x['provider']):
                kick(x['id'], 'heart rate for a video')

    # ---- everything goes into the pipelines by itself (owner 2026-12-27), autofile.py
    def folder_trials(aid):
        with database() as db:
            rows = [dict(x) for x in db.execute("SELECT * FROM athlete_inbox WHERE athlete_id=? AND kind='file' AND deleted_at IS NULL AND expires_at>=?", (aid, utc().isoformat()))]
        return with_conditions(aid, trials_of(rows))

    def folder_exports(aid):
        with database() as db:
            return [dict(r) for r in db.execute("SELECT * FROM connector_exports WHERE athlete_id=? AND via='athlete' AND expires_at>=? ORDER BY created_at DESC", (aid, utc().isoformat()))]

    def file_one(aid, r, item, kind, role, event):
        with database() as db:
            ath = must(db, 'athletes', aid, 'Athlete')
        body = ImportBody(kind=kind, role=role, item_ids=[item.id], event=event)
        return file_items(aid, ath, r['source'], r['source_name'], f'export:{r["source"]}', {item.id: item}, body, True, via='export')['created'][0]['shelf_id']

    def mark(aid, trial, role, batch):
        with LOCK, database() as db:
            return mark_imported(db, aid, trial, role, batch)

    def unmark(aid, trial):
        with LOCK, database() as db:
            db.execute('UPDATE athlete_inbox SET imported_at=NULL, imported_role=NULL, import_batch=NULL, expires_at=? WHERE athlete_id=? AND (id=? OR trial_id=?) AND deleted_at IS NULL',
                       ((utc() + dt.timedelta(hours=WAIT_TTL_H)).isoformat(), aid, trial, trial))

    auto = autofile.AutoFile(ctx, gw, pairs, inbox_dir=inbox_dir, trials=folder_trials, exports=folder_exports, export_items=export_items, file_items=file_one,
                             plan=lambda aid: {k: v.get('baselines') for k, v in shelf_counts(aid)[1].items()}, mark=mark, unmark=unmark,
                             background=lambda fn, *a, delay=0.0: background(fn, *a, delay=delay, name='atlas-auto-file'))

    def video_was_read(pair_id):
        with database() as db:
            r = db.execute('SELECT athlete_id FROM connector_pairs WHERE id=?', (pair_id,)).fetchone()
        if r:
            auto.kick(r['athlete_id'], delay=1)
    pairs.when_read = video_was_read

    def look_at_pairs(aid):
        """After new files or recordings. A problem here never loses a file."""
        try:
            pairs.refresh(aid)
            fetch_missing(aid)
            auto.kick(aid)                                  # a workout can name what a waiting video shows
        except Exception as exc:  # noqa: BLE001
            print(f'[atlas connectors] pairing videos: {type(exc).__name__}: {exc}', flush=True)

    def person_decided(aid):
        fetch_missing(aid)
        auto.kick(aid, delay=1)

    pairing.install(router, ctx, pairs, fetch_missing, person_decided)
    autofile.install(router, ctx, auto)

    NOT_ASKED = 'first full check'

    def read_unasked():
        """Where athletes are not asked (privacy.athlete_form), apps connected on a version before the wearable store are read once from
        the start, because nothing of them was kept. Nothing is recorded as the athlete's yes."""
        if privacy.athlete_form():
            return
        with database() as db:
            rows = [dict(r) for r in db.execute("SELECT id, athlete_id, provider FROM connector_accounts WHERE status='connected'")]
            rows = [r for r in rows if r['provider'] in ATHLETE_APPS and not gw.held(db, r['athlete_id']) and not gw.asked(db, r['athlete_id'], r['provider'])
                    and set(wearables.domains_of(provider(r['provider']))) - set(stopped(db, r['athlete_id']))
                    and not db.execute("SELECT 1 FROM connector_sync_runs WHERE account_id=? AND mode=? AND status IN ('ok', 'partial')", (r['id'], NOT_ASKED)).fetchone()]
        for r in rows:
            if gw.waiting(r['id']):
                continue
            try:
                sync_account(r['id'], NOT_ASKED, 0.0, True)
            except Exception as exc:  # noqa: BLE001 - one account never stops the checks of the others
                gw.failed(r['id'], None)
                print(f'[atlas connectors] {NOT_ASKED}: {type(exc).__name__}', flush=True)
    app.state.atlas_read_unasked = read_unasked                 # run by the poller; tests call it

    def poller():
        time.sleep(90)
        while True:
            try:
                read_unasked()                              # first, so that a waiting video finds its workout
                cutoff = (utc() - dt.timedelta(minutes=POLL_MIN)).isoformat()
                with database() as db:
                    rows = db.execute("SELECT id, last_sync_at FROM connector_accounts WHERE status='connected'").fetchall()
                for x in rows:
                    if not x['last_sync_at'] or x['last_sync_at'] < cutoff:
                        sync_account(x['id'], 'hourly check')
                weather.fill_due()
                strava_expire()
                muse_recordings.sweep()                     # Muse recordings whose tab was closed
                sessions.sweep()                            # videos whose time is over
                auto.sweep()
            except Exception as exc:  # noqa: BLE001
                print(f'[atlas connectors] hourly check: {type(exc).__name__}: {exc}', flush=True)
            time.sleep(max(60.0, min(300.0, POLL_MIN * 60 / 4)))

    # ---- P08 weather by itself (owner 2026-12-23), auto_weather.py
    def weather_baselines(aid):
        return (shelf_counts(aid)[1].get(auto_weather.KEY) or {}).get('baselines') or 2

    weighins = auto_weighins.WeighIns(
        release=lambda aid, iid: auto.release(aid, iid), database=database, lock=LOCK, now=ctx.now, keep_file=keep_file, part=lambda: athlete_folder.part('P07', 'intake'),
        baselines=lambda aid: (shelf_counts(aid)[1].get(auto_weighins.KEY) or {}).get('baselines') or 2)

    weather = auto_weather.AutoWeather(
        release=lambda aid, iid: auto.release(aid, iid), database=database, lock=LOCK, now=ctx.now, utc=utc, seal=vault.seal, open_=vault.open_, keep_file=keep_file,
        part=lambda: athlete_folder.part('P08', 'conditions'), baselines=weather_baselines, background=background)

    # ---- P04 lifts typed in a workout's description (owner 2026-12-23), lifts.py: a person checks them first
    def lift_baselines(aid):
        return (shelf_counts(aid)[1].get(lift_mod.KEY) or {}).get('baselines') or 2

    lift_box = lift_mod.Lifts(release=lambda aid, iid: auto.release(aid, iid), database=database, lock=LOCK, now=ctx.now, seal=vault.seal, open_=vault.open_, keep_file=keep_file,
                              part=lambda: athlete_folder.part('P04', 'strength'), baselines=lift_baselines, inbox_dir=inbox_dir)

    def lift_card(aid, token, error='', done=''):
        with database() as db:
            linked = db.execute("SELECT 1 FROM connector_accounts WHERE athlete_id=? AND provider='intervals' AND status='connected'", (aid,)).fetchone()
        return lift_mod.card(token, lift_box.waiting(aid), bool(linked), error, done)

    def lift_answer(aid, body: LiftBody, by) -> dict:
        if not body.use:
            lift_box.leave(aid, body.provider, body.item_id, body.digest)
            return {'filed': [], 'skipped': []}
        return lift_box.confirm(aid, body.provider, body.item_id, body.digest, body.unit, by)

    @router.get('/connectors/athletes/{aid}/lifts')
    def lifts_waiting(aid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
        return {'waiting': lift_box.waiting(aid)}

    @router.post('/connectors/athletes/{aid}/lifts')
    def lifts_answer(aid: str, body: LiftBody):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
        try:
            return lift_answer(aid, body, 'coach')
        except lift_mod.LiftError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post('/drop/{token}/lifts', include_in_schema=False)
    async def drop_lifts(token: str, request: Request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        form = await request.form(max_files=0, max_fields=8)
        g = lambda k: str(form.get(k) or '')  # noqa: E731
        try:
            body = LiftBody(provider=g('provider'), item_id=g('item'), digest=g('digest'), unit=g('unit') or None, use=g('answer') == 'yes')
            res = await run_in_threadpool(lift_answer, r['athlete_id'], body, 'athlete')
        except ValueError as exc:                # LiftError, or a field that does not fit
            msg = str(exc) if isinstance(exc, lift_mod.LiftError) else 'That answer could not be read. Try again.'
            return HTMLResponse(drop_form(r, token, lift_error=msg), status_code=409, headers=DROP_HEADERS)
        done = ('Sent to your coach: ' + ', '.join(res['filed']) + '.' if res['filed'] else 'Nothing was added.' if body.use else 'Left out.')
        if res['skipped']:
            done += f' Already in your Atlas for that date, not added again: {", ".join(res["skipped"])}.'
        return HTMLResponse(drop_form(r, token, lift_done=done), headers=DROP_HEADERS)

    def team_athletes(db, tid):
        return [dict(r) for r in db.execute('SELECT id, name FROM athletes WHERE team_id=? ORDER BY created_at', (tid,))]

    @router.get('/teams/{tid}/training-place')
    def team_place_get(tid: str):
        """The team's training city and, per athlete, the city used and what the automatic weather has done."""
        with database() as db:
            must(db, 'teams', tid, 'Team')
            r = db.execute('SELECT place_id, label FROM weather_team_place WHERE team_id=?', (tid,)).fetchone()
            return {'place': dict(r) if r else None,
                    'athletes': [{'athlete_id': a['id'], 'name': a['name'], **weather.status(db, a['id'])} for a in team_athletes(db, tid)]}

    @router.put('/teams/{tid}/training-place')
    def team_place_set(tid: str, body: TrainingPlaceBody):
        with database() as db:
            must(db, 'teams', tid, 'Team')
            own = {r['athlete_id'] for r in db.execute('SELECT athlete_id FROM weather_athlete_place')}
            aids = [a['id'] for a in team_athletes(db, tid) if a['id'] not in own]
        try:
            weather.set_place('weather_team_place', 'team_id', tid, body.place_id, aids)
        except AdapterInputError as exc:
            raise HTTPException(422, str(exc)) from None
        return team_place_get(tid)

    @router.put('/athletes/{aid}/training-place')
    def athlete_place_set(aid: str, body: TrainingPlaceBody):
        """This athlete trains somewhere else than the team (null: back to the team's city)."""
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
        try:
            weather.set_place('weather_athlete_place', 'athlete_id', aid, body.place_id, [aid])
        except AdapterInputError as exc:
            raise HTTPException(422, str(exc)) from None
        with database() as db:
            return {'athlete_id': aid, **weather.status(db, aid)}

    def face_cleaner():
        """Its own thread, so the promise to delete unused face scans does not depend on the hourly app check being on."""
        time.sleep(60)
        while True:
            try:
                face_expire()
            except Exception as exc:  # noqa: BLE001 - tried again in 6 hours
                print(f'[atlas connectors] face scan expiry: {type(exc).__name__}: {exc}', flush=True)
            time.sleep(6 * 3600)

    if not INLINE:
        threading.Thread(target=face_cleaner, daemon=True, name='atlas-face-expiry').start()
    if POLL_MIN > 0 and not INLINE:
        threading.Thread(target=poller, daemon=True, name='atlas-connector-poll').start()

    def ensure_polar_webhook(base: str) -> dict:
        """Polar allows ONE webhook per client app. Create it for this Atlas's URL (and keep its signing key); never take
        over a webhook another Atlas (live vs preview) registered: then this one relies on the hourly check."""
        p = provider('polar')
        if not ready(p):
            return {'state': 'not set up'}
        url = f'{base}/api/v3/connectors/polar/webhook'
        hooks = p.webhooks()
        mine = [h for h in hooks if h.get('url') == url]
        if mine and setting('polar_webhook_secret'):
            return {'state': 'active', 'url': url}
        others = [h for h in hooks if h.get('url') != url]
        if others:
            return {'state': 'other', 'url': others[0].get('url'),
                    'note': 'The Polar app already sends its webhook to another address; this Atlas checks Polar every hour.'}
        for h in mine:
            if h.get('id'):
                p.delete_webhook(str(h['id']))
        d = p.create_webhook(url)
        if d.get('signature_secret_key'):
            set_setting('polar_webhook_secret', d['signature_secret_key'])
        return {'state': 'active', 'url': url}

    def after_connected(acc_id, pid, base):
        """Webhook / notification set-up for this app, then the first check (the last 30 days)."""
        p = provider(pid)
        note = None
        try:
            if pid == 'polar':
                note = ensure_polar_webhook(base)
            elif pid == 'withings':
                with database() as db:
                    a = dict(db.execute('SELECT * FROM connector_accounts WHERE id=?', (acc_id,)).fetchone())
                cb = f'{base}/api/v3/connectors/withings/notify?k={notify_key()}'
                problems = p.subscribe(tokens_of(p, a), cb)
                note = {'state': 'problem' if problems else 'active', 'problems': problems}
                with LOCK, database() as db:
                    db.execute('UPDATE connector_accounts SET notify=? WHERE id=?', (vault.seal({'callback': cb}, f'notify:{acc_id}'), acc_id))
        except (ConnectorError, HTTPException) as exc:
            note = {'state': 'problem', 'problems': [str(getattr(exc, 'detail', exc))]}
        if note:
            with LOCK, database() as db:
                db.execute('UPDATE connector_accounts SET last_sync_note=? WHERE id=?', (json.dumps({'webhook': note}), acc_id))
        sync_account(acc_id, 'connected')

    def account_by_ext(pid, ext):
        with database() as db:
            row = db.execute("SELECT id FROM connector_accounts WHERE provider=? AND external_user_id=? AND status='connected'",
                             (pid, str(ext))).fetchone()
        return row['id'] if row else None

    @router.post('/connectors/polar/webhook', include_in_schema=False)
    async def polar_webhook(request: Request):
        from .polar import signature_ok
        body = await request.body()
        event = request.headers.get('polar-webhook-event') or ''
        try:
            d = json.loads(body or b'{}')
        except ValueError:
            d = {}
        if (event or d.get('event')) == 'PING':
            return {'ok': True}
        secret = setting('polar_webhook_secret') or os.environ.get('ATLAS_POLAR_WEBHOOK_SECRET', '').strip()
        if not signature_ok(body, request.headers.get('polar-webhook-signature'), secret):
            raise HTTPException(401, 'Not signed by Polar.')
        acc = account_by_ext('polar', d.get('user_id'))
        if acc:
            kick(acc)
        return {'ok': True}

    @router.get('/connectors/strava/webhook', include_in_schema=False)
    def strava_webhook_check(request: Request):
        """Strava asks once, when the subscription is made, whether this address is ours."""
        q = request.query_params
        if q.get('hub.mode') != 'subscribe' or not secrets.compare_digest((q.get('hub.verify_token') or '').encode(), strava_key().encode()):
            raise HTTPException(403, 'Not the expected token.')
        return {'hub.challenge': (q.get('hub.challenge') or '')[:200]}

    @router.post('/connectors/strava/webhook', include_in_schema=False)
    async def strava_webhook(request: Request):
        """Strava does not sign its events, so nothing in one is believed: it only says whose account to look at again."""
        try:
            d = await request.json()
        except ValueError:
            raise HTTPException(400, 'Not JSON.') from None
        d = d if isinstance(d, dict) else {}
        want = os.environ.get('ATLAS_STRAVA_SUBSCRIPTION_ID', '').strip()
        if want and str(d.get('subscription_id')) != want:
            raise HTTPException(401, 'Not our subscription.')
        acc = account_by_ext('strava', d.get('owner_id'))
        if acc and d.get('object_type') == 'athlete':
            background(strava_gone, acc, name='atlas-strava-deauthorization')
        elif acc:
            kick(acc)
        return {'ok': True}

    def strava_gone(acc_id):
        """Ask Strava itself whether the athlete removed the Atlas. If so, the key and the list go at once (policy 7.4: within 30 days)."""
        p = provider('strava')
        with database() as db:
            a = db.execute('SELECT * FROM connector_accounts WHERE id=?', (acc_id,)).fetchone()
        if a is None or a['status'] != 'connected':
            return
        try:
            if p.grant_active(tokens_of(p, dict(a))):
                return
        except RateLimited:
            return
        except HTTPException:
            pass
        with LOCK, database() as db:
            db.execute('DELETE FROM connector_cache WHERE account_id=?', (acc_id,))
            db.execute("UPDATE connector_accounts SET status='revoked', tokens=NULL, updated_at=?, last_error='The athlete removed the Atlas in Strava.' WHERE id=?",
                       (ctx.now(), acc_id))

    @router.api_route('/connectors/withings/notify', methods=['GET', 'HEAD', 'POST'], include_in_schema=False)
    async def withings_notify(request: Request, k: str = ''):
        if request.method != 'POST':
            return JSONResponse({'ok': True})          # Withings checks the URL with a HEAD request before subscribing
        if not k or not secrets.compare_digest(k, notify_key()):
            raise HTTPException(401, 'Unknown sender.')
        form = await request.form(max_files=0, max_fields=12)
        acc = account_by_ext('withings', form.get('userid') or '')
        if acc:
            kick(acc)
        return JSONResponse({'ok': True})

    @router.post('/connectors/concept2/webhook', include_in_schema=False)
    async def concept2_webhook(request: Request, k: str = ''):
        # Security plan item 10: the key is always required (ATLAS_CONCEPT2_WEBHOOK_KEY, or one the Atlas makes itself
        # and shows in GET /connectors/setup inside the URL to paste into Concept2).
        want = concept2_key()
        if not k or not secrets.compare_digest(k, want):
            raise HTTPException(401, 'Unknown sender.')
        try:
            d = await request.json()
        except ValueError:
            raise HTTPException(400, 'Not JSON.') from None
        d = d.get('data', d) if isinstance(d, dict) else {}
        res = d.get('result') if isinstance(d.get('result'), dict) else {}
        acc = account_by_ext('concept2', res.get('user_id')) if res.get('user_id') is not None else None
        if acc and str(d.get('type', '')).startswith('result-'):
            kick(acc)
        return {'ok': True}

    @router.post('/connectors/intervals/webhook', include_in_schema=False)
    async def intervals_webhook(request: Request):
        """Intervals.icu: {"secret": <Manage App secret>, "events": [{"athlete_id", "type", ...}]}. Only names whose account to check."""
        want = os.environ.get('ATLAS_INTERVALS_WEBHOOK_SECRET', '').strip()
        try:
            d = await request.json()
        except ValueError:
            raise HTTPException(400, 'Not JSON.') from None
        got = str(d.get('secret') or '') if isinstance(d, dict) else ''
        if not want or not secrets.compare_digest(got, want):
            raise HTTPException(401, 'Not from Intervals.icu.')
        from .intervals import EVENTS
        for ev in d.get('events') or []:
            if isinstance(ev, dict) and ev.get('type') in EVENTS and ev.get('athlete_id') is not None:
                acc = account_by_ext('intervals', ev['athlete_id'])
                if acc:
                    kick(acc)
        return {'ok': True}

    @router.post('/connectors/wahoo/webhook', include_in_schema=False)
    async def wahoo_webhook(request: Request):
        """Wahoo: {"event": "workout_summary", "webhook_token": ..., "user": {"id"}, ...}. Only names whose account to check."""
        want = os.environ.get('ATLAS_WAHOO_WEBHOOK_TOKEN', '').strip()
        try:
            d = await request.json()
        except ValueError:
            raise HTTPException(400, 'Not JSON.') from None
        d = d if isinstance(d, dict) else {}
        if not want or not secrets.compare_digest(str(d.get('webhook_token') or ''), want):
            raise HTTPException(401, 'Not from Wahoo.')
        uid = (d.get('user') or {}).get('id') if isinstance(d.get('user'), dict) else None
        acc = account_by_ext('wahoo', uid) if uid is not None and d.get('event') == 'workout_summary' else None
        if acc:
            kick(acc)
        return {'ok': True}

    @router.get('/connectors/dropbox/webhook', include_in_schema=False)
    def dropbox_verify(challenge: str = ''):
        return PlainTextResponse(challenge[:200], headers={'X-Content-Type-Options': 'nosniff'})

    @router.post('/connectors/dropbox/webhook', include_in_schema=False)
    async def dropbox_webhook(request: Request):
        """Dropbox: signed body {"list_folder": {"accounts": [...]}}. Only names whose folder to check."""
        from .dropbox import signature_ok
        body = await request.body()
        if not signature_ok(body, request.headers.get('x-dropbox-signature'), provider('dropbox').credentials()[1]):
            raise HTTPException(401, 'Not signed by Dropbox.')
        try:
            d = json.loads(body or b'{}')
        except ValueError:
            d = {}
        for ext in ((d.get('list_folder') or {}).get('accounts') or [])[:500]:
            acc = account_by_ext('dropbox', ext)
            if acc:
                kick(acc)
        return {'ok': True}

    @router.post('/connectors/athletes/{aid}/{pid}/sync')
    def coach_sync(aid: str, pid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            a = account(db, aid, pid)
        if not a:
            raise HTTPException(404, 'This app is not connected for this athlete.')
        return sync_account(a['id'], 'coach', min_gap_s=30)

    @router.get('/connectors/setup')
    def connector_setup(request: Request):
        """What to paste into each provider's developer portal (owner hands), and what is set on this server."""
        base = base_url(request)
        out = {}
        for pid in ('polar', 'withings', 'concept2', 'intervals', 'wahoo', 'dropbox', 'googlehealth', 'garmin', 'fhir', 'strava', 'idun'):
            p = provider(pid)
            out[pid] = {'name': p.name, 'register_url': p.register_url, 'configured': p.configured(), 'env': p.describe()['env'],
                        'callback_url': redirect_uri(request, pid)}
        out['polar']['webhook_url'] = f'{base}/api/v3/connectors/polar/webhook (the Atlas registers it by itself)'
        out['withings']['notify_url'] = f'{base}/api/v3/connectors/withings/notify (the Atlas subscribes each athlete by itself)'
        out['concept2']['webhook_url'] = f'{base}/api/v3/connectors/concept2/webhook?k={concept2_key()}'
        out['garmin']['push_url'] = f'{base}/api/v3/connectors/garmin/push/{garmin_key()}'
        out['garmin']['note'] = ('Garmin developer portal, API Tools > Endpoints: this same address, delivery type "push", for Sleeps, '
                                 'Activities, Body Compositions, Deregistrations and User Permissions. Keep the address secret.')
        out['intervals']['webhook_url'] = (f'{base}/api/v3/connectors/intervals/webhook (paste on the Intervals.icu Manage App page; '
                                           'copy its webhook secret to ATLAS_INTERVALS_WEBHOOK_SECRET)')
        out['wahoo']['webhook_url'] = (f'{base}/api/v3/connectors/wahoo/webhook (paste in the Wahoo developer portal; '
                                       'put the same webhook token in ATLAS_WAHOO_WEBHOOK_TOKEN)')
        out['dropbox']['webhook_url'] = f'{base}/api/v3/connectors/dropbox/webhook (paste in the Dropbox app console; signed with the app secret)'
        out['dropbox']['note'] = 'Choose "Scoped access" and "App folder"; permissions files.metadata.read and files.content.read, then Submit. An athlete connected before a permission was added connects again.'
        out['strava']['webhook_url'] = f'{base}/api/v3/connectors/strava/webhook'
        out['strava']['note'] = (f'Subscribe once (Strava API, push_subscriptions) with this callback_url and verify_token {strava_key()}, then put the answer\'s id '
                                 'in ATLAS_STRAVA_SUBSCRIPTION_ID. ATLAS_STRAVA_WORKFLOWS=athlete_list switches on the athlete\'s own list.')
        out['idun'] = {'name': out['idun']['name'], 'register_url': out['idun']['register_url'], 'configured': out['idun']['configured'], 'env': ['ATLAS_IDUN'],
                       'note': 'No keys on the server: each athlete pastes their own IDUN API key. Set ATLAS_IDUN=1 only after a test with a real recording (docs/IDUN.md).'}
        out['fhir']['jwks_url'] = f'{base}/api/v3/connectors/fhir/jwks.json (fhir.epic.com: Non-Production and Production JWK Set URL)'
        out['fhir']['auth'] = fhir.SmartFhir.client('epic')['auth']
        out['fhir']['sandbox'] = fhir.sandbox_on()
        return {'base_url': base, 'base_url_set': bool(mailer.config()['base_url']), 'apps': out, 'hourly_check_min': POLL_MIN}

    # ------------------------------------------------------------------ provider side
    def finish(request, pid, code, state, error):
        p = provider(pid)
        with LOCK, database() as db:
            row = db.execute('SELECT * FROM connector_states WHERE state=?', (state or '',)).fetchone()
            if row is None or row['provider'] != pid or row['used'] or row['expires_at'] < utc().isoformat():
                return page(pages.result(False, p.name, 'This sign-in link is not valid any more. Start again from the Atlas.'), 400)
            db.execute('UPDATE connector_states SET used=1 WHERE state=?', (state,))
            row = dict(row)
        if error or not code:
            return page(pages.result(False, p.name, f'{p.name} did not grant access ({(error or "no code")[:60]}). Nothing was connected.',
                                     drop_back(row['invite_token'])), 400)
        with database() as db:
            existing = account(db, row['athlete_id'], pid)
        acc_id = existing['id'] if existing else str(uuid4())
        if pid == 'fhir':
            with database() as db:
                ln = db.execute('SELECT * FROM fhir_launch WHERE state=?', (state,)).fetchone()
            if ln is None:
                return page(pages.result(False, p.name, 'This sign-in is not linked to a health system. Start again from the Atlas.',
                                         drop_back(row['invite_token'])), 400)
            p.launch = dict(ln)
        try:
            tokens = p.exchange_code(code, redirect_uri(request, pid), row['verifier'])
            tokens = p.after_connect(tokens, acc_id)
        except ConnectorError as exc:
            return page(pages.result(False, p.name, str(exc), drop_back(row['invite_token'])), 502)
        with database() as db:
            off = privacy.ai_off(db, row['athlete_id'])
        days = FHIR_BACKFILL_DAYS if pid == 'fhir' else SYNC_BACKFILL_DAYS
        text = pages.athlete_text(p, days, off) if row['via'] == 'athlete_page' else pages.consent_text(p, off)
        consent = {'version': CONSENT_VERSION, 'via': row['via'], 'at': ctx.now(), 'text': text,
                   'demo': demo.enabled()}
        with LOCK, database() as db:
            if tokens.user_id:   # one provider account belongs to one athlete
                other = db.execute('SELECT athlete_id FROM connector_accounts WHERE provider=? AND external_user_id=? AND athlete_id<>?',
                                   (pid, tokens.user_id, row['athlete_id'])).fetchone()
                if other and not demo.enabled():
                    return page(pages.result(False, p.name, f'This {p.name} account is already connected to another athlete.'), 409)
            sealed = vault.seal(tokens.to_dict(), acc_id)
            if existing:
                db.execute("UPDATE connector_accounts SET external_user_id=?, tokens=?, status='connected', consent=?, updated_at=?, last_error=NULL WHERE id=?",
                           (tokens.user_id, sealed, json.dumps(consent), ctx.now(), acc_id))
            else:
                db.execute("INSERT INTO connector_accounts(id, athlete_id, provider, external_user_id, tokens, status, consent, "
                           "connected_at, updated_at, last_error) VALUES(?,?,?,?,?,'connected',?,?,?,NULL)",
                           (acc_id, row['athlete_id'], pid, tokens.user_id, sealed, json.dumps(consent), ctx.now(), ctx.now()))
            if row['invite_token']:
                db.execute("UPDATE connector_invites SET status='used' WHERE token=?", (row['invite_token'],))
            if pid == 'garmin' and demo.enabled():      # SYNTHETIC: what Garmin would push after the next syncs
                payload = demo.garmin_push(user_id=tokens.user_id)
                for key, kind in (('sleeps', 'sleep'), ('activities', 'activity'), ('bodyComps', 'weight')):
                    for rec in payload[key]:
                        store_cache(db, acc_id, kind, rec)
        domains = wearables.domains_of(p)
        if domains:
            gw.set_consent(row['athlete_id'], pid, domains, 'collect', True, row['via'], CONSENT_VERSION)
        background(after_connected, acc_id, pid, base_url(request), name='atlas-connector-first-check')
        back = drop_back(row['invite_token'])
        if back:      # connected from the athlete's own Atlas: back there (a page of this site, so the face-scan cookie goes along)
            return page(pages.back_to_atlas(p.name, back, {'fhir': 'lab results', 'idun': 'recordings'}.get(pid, 'sessions')))
        return page(pages.result(True, p.name, f'{p.name} is connected. New sessions now come into the Atlas by themselves.'))

    @router.get('/connectors/{pid}/callback', include_in_schema=False)
    def callback(pid: str, request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
        if getattr(provider(pid), 'paste_key', False):
            raise HTTPException(404, 'This app has no sign-in page.')        # a key never travels in an address
        return finish(request, pid, code, state, error)

    @router.post('/connectors/garmin/push/{key}', include_in_schema=False)
    async def garmin_push(key: str, request: Request):
        """Store what Garmin sent, answer at once (Garmin gives up after 30 s and pauses slow endpoints), then check the
        accounts it named so the data reaches the athlete's Atlas within seconds."""
        p = provider('garmin')
        cid, _ = p.credentials()
        sent_id = request.headers.get('garmin-client-id')
        if not cid or not secrets.compare_digest(key.encode(), garmin_key().encode()) or (sent_id and sent_id != cid):
            raise HTTPException(401, 'Not from Garmin.')
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, 'Not JSON.') from None
        body = body if isinstance(body, dict) else {}

        def records(name):
            v = body.get(name)
            return [r for r in v if isinstance(r, dict)] if isinstance(v, list) else []
        with database() as db:
            accounts = {r['external_user_id']: dict(r) for r in
                        db.execute("SELECT * FROM connector_accounts WHERE provider='garmin' AND status='connected'")}
        from .garmin import PUSH_KINDS, permission_list
        stored, touched, pings = 0, set(), []
        with LOCK, database() as db:
            for name, kind in PUSH_KINDS.items():
                for rec in records(name):
                    a = accounts.get(str(rec.get('userId')))
                    if not a:
                        continue
                    if rec.get('callbackURL'):          # PING: what was announced is fetched after answering
                        pings.append((a, kind, str(rec['callbackURL'])))
                        continue
                    store_cache(db, a['id'], kind, rec)
                    stored += 1
                    touched.add(a['id'])
            for rec in records('userPermissionsChange'):
                a, perms = accounts.get(str(rec.get('userId'))), permission_list(rec)
                row = db.execute('SELECT tokens FROM connector_accounts WHERE id=?', (a['id'],)).fetchone() if a and perms is not None else None
                if row and row['tokens']:
                    t = vault.open_(row['tokens'], a['id'])
                    t['extra'] = {**(t.get('extra') or {}), 'permissions': perms}
                    db.execute('UPDATE connector_accounts SET tokens=? WHERE id=?', (vault.seal(t, a['id']), a['id']))
                    touched.add(a['id'])
        for a, kind, url in pings:
            background(garmin_fetch, a, kind, url, name='atlas-garmin-ping')
        for rec in records('deregistrations'):
            a = accounts.get(str(rec.get('userId')))
            if a:
                background(garmin_gone, a, name='atlas-garmin-deregistration')
        for acc_id in touched:
            kick(acc_id)
        return {'stored': stored}

    def garmin_fetch(a, kind, url):
        p = provider('garmin')
        try:
            recs = p.fetch_callback(tokens_of(p, a), url)
        except (ConnectorError, HTTPException) as exc:
            print(f'[atlas connectors] garmin ping: {getattr(exc, "detail", exc)}', flush=True)
            return
        with LOCK, database() as db:
            for r in recs:
                store_cache(db, a['id'], kind, r)
        kick(a['id'])

    def garmin_gone(a):
        """The athlete removed the Atlas in Garmin Connect, unless this notice is about an earlier connection."""
        p = provider('garmin')
        with database() as db:
            now_ = db.execute('SELECT * FROM connector_accounts WHERE id=?', (a['id'],)).fetchone()
        if now_ is None or now_['status'] != 'connected':
            return
        try:
            if p.grant_active(tokens_of(p, dict(now_))):
                return
        except HTTPException:
            pass
        with LOCK, database() as db:
            db.execute('DELETE FROM connector_cache WHERE account_id=?', (a['id'],))
            db.execute("UPDATE connector_accounts SET status='revoked', tokens=NULL, updated_at=?, "
                       "last_error='The athlete removed the Atlas in Garmin Connect.' WHERE id=?", (ctx.now(), a['id']))

    # ------------------------------------------------------------------ athlete link
    def invite_row(token):
        if not token or len(token) > 100:
            return None
        with database() as db:
            r = db.execute('SELECT * FROM connector_invites WHERE token=?', (token,)).fetchone()
            if r is None:
                return None
            r = dict(r)
            r['athlete_name'] = (db.execute('SELECT name FROM athletes WHERE id=?', (r['athlete_id'],)).fetchone() or {'name': ''})['name']
        return r

    # ---- the athlete connects their own apps from their Atlas (owner 2026-12-10). Same face-scan gate as the page.
    def drop_back(invite_token):
        if not invite_token or not str(invite_token).startswith('drop:'):
            return None
        with database() as db:
            r = db.execute('SELECT * FROM connector_drop_links WHERE token_hash=? AND revoked_at IS NULL', (invite_token[5:],)).fetchone()
        return f'/drop/{vault.open_(r["token"], r["token_hash"])["t"]}#apps' if r else None

    def apps_state(aid):
        """The "Connect your apps" section of the athlete's page: each app, whether it is set up, connected, last check."""
        with database() as db:
            accs = {x['provider']: dict(x) for x in db.execute('SELECT * FROM connector_accounts WHERE athlete_id=?', (aid,))}
            sent = {x['account_id'].split(':', 1)[1]: dict(x) for x in db.execute(
                'SELECT account_id, COUNT(*) n, MAX(item_date) newest FROM connector_synced s WHERE account_id LIKE ? AND NOT EXISTS '
                '(SELECT 1 FROM connector_files f WHERE f.account_id=s.account_id AND f.item_id=s.item_id AND f.problem IS NOT NULL) GROUP BY account_id',
                (f'{aid}:%',))}
            off = privacy.ai_off(db, aid)
        out = []
        for pid in ATHLETE_APPS:
            p = provider(pid)
            if pid in ('garmin', 'idun') and not ready(p):
                continue          # Garmin needs Garmin's approval first, IDUN a test with a real recording: not offered until then
            a = accs.get(pid)
            out.append({'id': pid, 'name': p.name, 'title': p.athlete_title, 'connect_label': p.connect_label,
                        'steps': p.athlete_steps, 'kinds': list(p.kinds), 'ready': ready(p), 'status': a['status'] if a else None,
                        'connected_at': a['connected_at'] if a else None, 'last_sync_at': a.get('last_sync_at') if a else None,
                        'last_error': a['last_error'] if a else None, 'sent': (sent.get(pid) or {}).get('n', 0),
                        'newest': (sent.get(pid) or {}).get('newest'), 'demo': demo.enabled(),
                        'reads': pages.data_text(p), 'ai_allowed': p.ai_allowed,
                        'consent': pages.athlete_text(p, FHIR_BACKFILL_DAYS if pid == 'fhir' else SYNC_BACKFILL_DAYS, off),
                        'paste_key': getattr(p, 'paste_key', False)})
        return out

    def stopped(db, aid):
        return [d for d in wearables.DOMAINS if gw._latest(db, aid, '*', d, 'collect') is False]

    def unasked(aid, workouts=False):
        """Apps connected on a version before the wearable store: they stay connected, but nothing of them is stored until the
        athlete agrees to the text of today. The earlier yes did not cover keeping the original records, so it is not carried over.
        Not asked when the athlete stopped storing all of it. workouts: only the apps that bring workouts."""
        with database() as db:
            if gw.held(db, aid) or not privacy.athlete_form():
                return []
            pids = [x['provider'] for x in db.execute("SELECT provider FROM connector_accounts WHERE athlete_id=? AND status='connected' ORDER BY provider", (aid,))]
            return [(pid, provider(pid).name) for pid in pids if pid in ATHLETE_APPS and set(wearables.domains_of(provider(pid))) - set(stopped(db, aid))
                    and not gw.asked(db, aid, pid) and (not workouts or 'activity' in provider(pid).kinds)]

    gw.unasked = lambda aid: unasked(aid, workouts=True)

    def open_questions(aid) -> dict:
        """What only the athlete can answer before their watch data can be used: shown at the top of their page."""
        apps = unasked(aid)
        with database() as db:
            off = privacy.ai_off(db, aid)
            off_for = [wearables.WORDS[d].split(' (')[0] for d in stopped(db, aid)]
            on = [x['provider'] for x in db.execute("SELECT provider FROM connector_accounts WHERE athlete_id=? AND status='connected'", (aid,))]
        brings = {d for pid in on if pid in ATHLETE_APPS for d in wearables.domains_of(provider(pid))}
        return {'apps': [{'id': pid, 'name': name, 'text': pages.athlete_text(provider(pid), SYNC_BACKFILL_DAYS, off)} for pid, name in apps],
                'stopped': off_for, 'share': [(d, wearables.WORDS[d]) for d in gw.undecided(aid) if d in brings and privacy.athlete_form()]}

    @app.post('/drop/{token}/apps/{pid}/agree', include_in_schema=False)
    def drop_app_agree(token: str, pid: str, request: Request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        aid = r['athlete_id']
        with database() as db:
            age_stop(db, aid)
            a, off = account(db, aid, pid), privacy.ai_off(db, aid)
        if a and pid in dict(unasked(aid)):
            p = provider(pid)
            consent = json.loads(a['consent'] or '{}')
            now = {'version': CONSENT_VERSION, 'via': 'athlete_page', 'at': ctx.now(), 'text': pages.athlete_text(p, SYNC_BACKFILL_DAYS, off),
                   'demo': consent.get('demo', False), 'before': consent}          # the earlier agreement stays readable
            with LOCK, database() as db:
                db.execute('UPDATE connector_accounts SET consent=?, last_sync_at=NULL WHERE id=?', (json.dumps(now), a['id']))
            gw.set_consent(aid, pid, wearables.domains_of(p), 'collect', True, 'athlete_page', CONSENT_VERSION)
            background(sync_account, a['id'], 'athlete', 0.0, True, name='atlas-connector-agreed')
        return RedirectResponse(f'/drop/{token}', status_code=303)

    def drop_gate(token, request):
        r = drop_row(token)
        if r is None:
            return None, page(drop_page.gone(), 410)
        if face_gate(request, r, token):
            return None, page(drop_page.face_needed(token), 401)
        return r, None

    @app.get('/drop/{token}/apps/{pid}', include_in_schema=False)
    def drop_app(token: str, pid: str, request: Request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        if pid not in ATHLETE_APPS:
            return page(pages.result(False, 'App', 'The Atlas does not connect to this app.', f'/drop/{token}#apps'), 404)
        p = provider(pid)
        if not ready(p):
            return page(pages.result(False, p.name, f'Your coach\'s Atlas is not set up for {p.name} yet.', f'/drop/{token}#apps'), 409)
        with database() as db:
            off = privacy.ai_off(db, r['athlete_id'])
        if pid == 'fhir':
            q = (request.query_params.get('q') or '').strip()[:60]
            found, problem = [], None
            if q or fhir.sandbox_on():
                try:
                    found = health_systems(q)
                except ConnectorError as exc:
                    problem = str(exc)
            return page(pages.fhir_connect((r['athlete_name'] or '').split(' ')[0], f'/drop/{token}/apps/fhir', f'/drop/{token}#apps',
                                           q, found, problem, pages.athlete_text(p, FHIR_BACKFILL_DAYS, off)))
        if getattr(p, 'paste_key', False):
            return HTMLResponse(pages.key_connect(p, (r['athlete_name'] or '').split(' ')[0], f'/drop/{token}/apps/{pid}/key',
                                                  f'/drop/{token}#apps', SYNC_BACKFILL_DAYS, off), headers=DROP_HEADERS)
        return page(pages.athlete_connect(p, (r['athlete_name'] or '').split(' ')[0], f'/drop/{token}/apps/{pid}/go', f'/drop/{token}#apps',
                                          SYNC_BACKFILL_DAYS, off))

    @app.get('/drop/{token}/apps/{pid}/go', include_in_schema=False)
    def drop_app_go(token: str, pid: str, request: Request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        if pid not in ATHLETE_APPS or not ready(provider(pid)):
            return RedirectResponse(f'/drop/{token}#apps', status_code=303)
        if pid == 'fhir':
            return fhir_go(request, r, token)
        if getattr(provider(pid), 'paste_key', False):
            return RedirectResponse(f'/drop/{token}/apps/{pid}', status_code=303)
        with LOCK, database() as db:
            state, challenge = new_state(db, r['athlete_id'], pid, 'athlete_page', f'drop:{r["token_hash"]}')
        return RedirectResponse(auth_url(request, pid, state, challenge), status_code=303)

    @app.post('/drop/{token}/apps/{pid}/key', include_in_schema=False)
    async def drop_app_key(token: str, pid: str, request: Request):
        """An app without a sign-in page for other apps (IDUN): the athlete pastes a key. It is then checked and stored like the
        code of any other sign-in; it is never part of an address, a page or a message."""
        key = str((await request.form(max_files=0, max_fields=2)).get('key') or '')
        return await run_in_threadpool(app_key, token, pid, key, request)

    def app_key(token, pid, key, request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        p = provider(pid) if pid in ATHLETE_APPS else None
        if p is None or not ready(p) or not getattr(p, 'paste_key', False):
            return RedirectResponse(f'/drop/{token}#apps', status_code=303)
        with LOCK, database() as db:
            age_stop(db, r['athlete_id'])
            state, _ = new_state(db, r['athlete_id'], pid, 'athlete_page', f'drop:{r["token_hash"]}')
        return finish(request, pid, key, state, None)

    # ---- health record (SMART on FHIR): the athlete picks their health system from a known list, never a typed URL
    def epic_directory() -> list[dict]:
        """Epic's public list of patient-access FHIR R4 endpoints (one per health system), kept a week on the data volume."""
        path = ctx.data_root / 'fhir_epic_endpoints.json'
        try:
            if path.is_file() and time.time() - path.stat().st_mtime < 7 * 86400:
                return json.loads(path.read_text())
        except (OSError, ValueError):
            pass
        p = provider('fhir')
        try:
            with p.http() as c:
                r = c.get(fhir.EPIC_DIRECTORY, headers={'Accept': 'application/json'}, timeout=60)
            b = r.json() if r.status_code == 200 else {}
        except (httpx_error(), ValueError):
            b = {}
        rows = []
        for e in b.get('entry') or []:
            res = e.get('resource') or {}
            iss = str(res.get('address') or '').rstrip('/')
            if iss.startswith('https://') and res.get('name'):
                rows.append({'id': 'epic:' + hashlib.sha256(iss.encode()).hexdigest()[:16], 'name': str(res['name'])[:120],
                             'iss': iss, 'vendor': 'epic'})
        if rows:
            path.write_text(json.dumps(rows))
            return rows
        if path.is_file():
            return json.loads(path.read_text())
        raise ConnectorError('The list of health systems could not be loaded. Try again in a few minutes.')

    def httpx_error():
        import httpx
        return httpx.HTTPError

    def health_systems(q: str) -> list[dict]:
        out = [{'id': k, **v} for k, v in fhir.SANDBOXES.items() if fhir.sandbox_on()
               and (k == 'smart-sandbox' or fhir.SmartFhir.client('epic-sandbox')['id'])]
        if demo.enabled():
            out = [{'id': 'demo', 'name': 'SYNTHETIC Demo Health (test patient)', 'iss': demo.FHIR_ISS, 'vendor': 'smart'}] + out
        if q and fhir.SmartFhir.client('epic')['id']:
            words = q.lower().split()
            out += [s for s in epic_directory() if all(w in s['name'].lower() for w in words)][:25]
        elif q:
            out = [s for s in out if all(w in s['name'].lower() for w in q.lower().split())]
        return out

    def system_by_id(sid: str) -> dict | None:
        if sid == 'demo' and demo.enabled():
            return {'id': 'demo', 'name': 'SYNTHETIC Demo Health (test patient)', 'iss': demo.FHIR_ISS, 'vendor': 'smart'}
        if sid in fhir.SANDBOXES and fhir.sandbox_on():
            return {'id': sid, **fhir.SANDBOXES[sid]}
        if sid.startswith('epic:') and fhir.SmartFhir.client('epic')['id']:
            return next((s for s in epic_directory() if s['id'] == sid), None)
        return None

    def fhir_go(request, r, token):
        back = f'/drop/{token}/apps/fhir'
        s = system_by_id(str(request.query_params.get('sys') or '')[:40])
        p = provider('fhir')
        if s is None:
            return page(pages.result(False, p.name, 'Choose your health system from the list.', back), 400)
        try:
            conf = p.discover(s['iss'], s['vendor'])
        except ConnectorError as exc:
            return page(pages.result(False, p.name, str(exc), back), 502)
        with LOCK, database() as db:
            state, challenge = new_state(db, r['athlete_id'], 'fhir', 'athlete_page', f'drop:{r["token_hash"]}')
            db.execute('INSERT INTO fhir_launch VALUES(?,?,?,?,?,?)',
                       (state, s['iss'], s['name'], s['vendor'], conf['token_endpoint'], ctx.now()))
        if demo.enabled() and s['id'] == 'demo':
            return RedirectResponse(f'{redirect_uri(request, "fhir")}?code={demo.DEMO_CODE}&state={state}', status_code=303)
        try:
            url = p.authorize_for(conf, s['iss'], s['vendor'], redirect_uri(request, 'fhir'), state, challenge)
        except ConnectorError as exc:
            return page(pages.result(False, p.name, str(exc), back), 409)
        return RedirectResponse(url, status_code=303)

    @router.get('/connectors/fhir/jwks.json', include_in_schema=False)
    def fhir_jwks():
        """The Atlas's public signing key, for health systems that authenticate the Atlas with private_key_jwt."""
        return JSONResponse(provider('fhir').keys.jwks(), headers={'Cache-Control': 'public, max-age=3600'})

    @app.post('/drop/{token}/apps/{pid}/sync', include_in_schema=False)
    def drop_app_sync(token: str, pid: str, request: Request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        with database() as db:
            a = account(db, r['athlete_id'], pid) if pid in ATHLETE_APPS else None
        if a:
            sync_account(a['id'], 'athlete', min_gap_s=60)
        return RedirectResponse(f'/drop/{token}#apps', status_code=303)

    @app.post('/drop/{token}/apps/{pid}/disconnect', include_in_schema=False)
    def drop_app_disconnect(token: str, pid: str, request: Request):
        r, stop = drop_gate(token, request)
        if stop:
            return stop
        if pid in ATHLETE_APPS:
            try:
                disconnect_app(r['athlete_id'], pid)
            except HTTPException:
                pass          # already disconnected
        return RedirectResponse(f'/drop/{token}#apps', status_code=303)

    @app.get('/connect/{token}', include_in_schema=False)
    def connect_landing(token: str, request: Request):
        r = invite_row(token)
        if r is None or r['status'] != 'sent' or r['expires_at'] < utc().isoformat():
            return page(pages.result(False, 'App', 'This link has expired or was already used. Ask your coach for a new one.'), 410)
        p = provider(r['provider'])
        first = (r['athlete_name'] or '').split()[0] if (r['athlete_name'] or '').strip() else ''
        with database() as db:
            off = privacy.ai_off(db, r['athlete_id'])
        return page(pages.landing(p, first, f'/connect/{token}/go', r['expires_at'][:16].replace('T', ' '), off))

    @app.get('/connect/{token}/go', include_in_schema=False)
    def connect_go(token: str, request: Request):
        r = invite_row(token)
        if r is None or r['status'] != 'sent' or r['expires_at'] < utc().isoformat():
            return page(pages.result(False, 'App', 'This link has expired or was already used. Ask your coach for a new one.'), 410)
        with LOCK, database() as db:
            state, challenge = new_state(db, r['athlete_id'], r['provider'], 'athlete_link', token)
        return RedirectResponse(auth_url(request, r['provider'], state, challenge), status_code=303)

    # ------------------------------------------------------------------ wearables: devices, status, unified data, phones (wearables.py)
    sessions = wearables.install(app, router, ctx, wearables.Hooks(
        gw=gw, provider=provider, account=account, tokens_of=tokens_of, drop_gate=drop_gate, age_stop=age_stop,
        strava_list=strava_list))
