"""Site-wide protections (security plan 2026-12-13, items 1, 6 and 7).

- Security headers on every response (item 6). A route that sets its own Content-Security-Policy (the athlete pages,
  the athlete form, the reports) keeps it; everything else gets SITE_CSP.
- Rate limits per client address on the AI and upload routes, an hourly cap on AI calls for the whole site, and a
  free-disk check before any upload (item 7). In memory: the app runs as one process.
- Optional coach-device gate (item 1), OFF unless ATLAS_COACH_GATE=device. No login and no password: a coach's browser
  is set up once from a device link and then keeps an HttpOnly cookie. Without that cookie the coach API answers 401.
  Athlete pages (/drop, /connect, and /checkin: a closed notice), joining with a team ID, provider webhooks and sign-in callbacks, the
  health check and the page's own files (public on GitHub anyway) stay open.

Environment
  ATLAS_COACH_GATE            off (default) | device
  ATLAS_COACH_SETUP_CODE      the first device link: open {base}/coach/device/<code> once on the coach's computer
  ATLAS_RATE_AI_PER_10MIN     AI calls per client address per 10 minutes (default 40)
  ATLAS_AI_HOURLY_MAX         AI calls per hour for the whole site (default 300)
  ATLAS_RATE_UPLOADS_PER_10MIN uploads per client address per 10 minutes (default 120)
  ATLAS_RATE_API_PER_MIN      other API calls per client address per minute (default 1200)
  ATLAS_MIN_FREE_DISK_PCT     refuse uploads when the data disk has less free space than this (default 8)
"""
from __future__ import annotations

import collections
import hashlib
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

SITE_CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; media-src 'self' blob:; "
            "worker-src 'self' blob:; frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'self'")
BASE_HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Strict-Transport-Security': 'max-age=31536000; includeSubDomains',
    'Cross-Origin-Opener-Policy': 'same-origin',
    'Cross-Origin-Resource-Policy': 'same-origin',
    'Permissions-Policy': 'camera=(self), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()',
    'X-Robots-Tag': 'noindex, nofollow',
}

COOKIE = 'atlas_coach'
COOKIE_DAYS = 400
GATE_HEADER = 'X-Atlas-Gate'

_AI_PATH = re.compile(r'^/api/v[23]/(ai|ai-analysis|ai-modes|ui-modes|ui-guide|versions|stats)(/|$)|/chat$|/steer$|/protocol/')
_PUBLIC_API = re.compile(r'^/api/v2/health$|^/api/v3/join$|^/api/v3/connectors/[\w-]+/(callback|webhook)$|'
                         r'^/api/v3/connectors/fhir/jwks\.json$|'
                         # these carry their own proof (secret address, phone key); a provider or a phone has no coach cookie
                         r'^/api/v3/connectors/garmin/push/[\w-]+$|^/api/v3/connectors/withings/notify$|'
                         r'^/api/v3/connectors/phone(/(pair|batches))?$')
_PUBLIC_PAGE = re.compile(r'^/(drop|checkin|connect)/|^/coach/device/|^/v2/|^/(favicon\.(svg|ico)|index\.html|Index\.html)?$')


def _int(name, default):
    try:
        return max(0, int(os.environ.get(name, '') or default))
    except ValueError:
        return default


def client_ip(request: Request) -> str:
    """Railway's edge sets X-Real-IP; the first X-Forwarded-For entry can be typed by the client, so it is not used."""
    return (request.headers.get('x-real-ip') or (request.client.host if request.client else '') or '?').strip()


class Limiter:
    """Sliding window counts in memory, per key."""

    def __init__(self):
        self.hits: dict[str, collections.deque] = {}
        self.lock = threading.Lock()

    def allow(self, key: str, limit: int, window_s: float) -> tuple[bool, int]:
        if limit <= 0:
            return True, 0
        now = time.monotonic()
        with self.lock:
            q = self.hits.setdefault(key, collections.deque())
            while q and q[0] <= now - window_s:
                q.popleft()
            if len(q) >= limit:
                return False, int(q[0] + window_s - now) + 1
            q.append(now)
            if len(self.hits) > 50000:          # forget idle keys so memory stays small
                for k in [k for k, v in self.hits.items() if not v][:25000]:
                    self.hits.pop(k, None)
            return True, 0



class LinkBody(BaseModel):
    label: str = Field(default='Coach device', min_length=1, max_length=60)


def gate_mode() -> str:
    return 'device' if os.environ.get('ATLAS_COACH_GATE', '').strip().lower() == 'device' else 'off'


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def is_upload(request: Request) -> bool:
    return request.method == 'POST' and 'multipart/form-data' in (request.headers.get('content-type') or '')


def install(app, base) -> None:
    database, LOCK = base.database, base.LOCK
    STORAGE = Path(base.STORAGE)
    LIMITER = Limiter()
    app.state.atlas_limiter = LIMITER
    with LOCK, database() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS coach_devices(
          id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, label TEXT NOT NULL,
          created_at TEXT NOT NULL, last_seen_at TEXT, revoked_at TEXT);
        CREATE TABLE IF NOT EXISTS coach_device_links(
          code_hash TEXT PRIMARY KEY, label TEXT NOT NULL, created_at TEXT NOT NULL, expires_at REAL NOT NULL,
          used_at TEXT);
        ''')

    def device_ok(request: Request) -> bool:
        tok = request.cookies.get(COOKIE) or ''
        if len(tok) < 32:
            return False
        h = _hash(tok)
        with LOCK, database() as db:
            row = db.execute('SELECT id, last_seen_at FROM coach_devices WHERE token_hash=? AND revoked_at IS NULL',
                             (h,)).fetchone()
            if row and (row['last_seen_at'] or '')[:13] != base.now()[:13]:   # touch at most once an hour
                db.execute('UPDATE coach_devices SET last_seen_at=? WHERE id=?', (base.now(), row['id']))
        return bool(row)

    def refuse(status, message, retry=None, gate=False):
        h = {'Retry-After': str(retry)} if retry else {}
        if gate:
            h[GATE_HEADER] = 'coach-device'
        return JSONResponse({'detail': message}, status_code=status, headers=h)

    @app.middleware('http')
    async def protect(request: Request, call_next):
        path = request.url.path
        ip = client_ip(request)
        is_api = path.startswith('/api/')
        # Item 1: the optional coach-device gate.
        if gate_mode() == 'device' and not _PUBLIC_API.search(path) and not _PUBLIC_PAGE.search(path):
            if not device_ok(request):
                if is_api:
                    resp = refuse(401, 'This browser is not set up as a coach device. Open a device link from the '
                                       'owner to set it up.', gate=True)
                else:
                    resp = HTMLResponse(NOT_SET_UP, status_code=401, headers={GATE_HEADER: 'coach-device'})
                return _headers(resp, request)
        # Item 7: rate limits and the free-disk check.
        if is_api and request.method == 'POST' and _AI_PATH.search(path):
            ok, wait = LIMITER.allow('ai:' + ip, _int('ATLAS_RATE_AI_PER_10MIN', 40), 600)
            if ok:
                ok, wait = LIMITER.allow('ai:site', _int('ATLAS_AI_HOURLY_MAX', 300), 3600)
            if not ok:
                return _headers(refuse(429, 'Too many AI requests. Try again in a few minutes.', wait), request)
        if is_upload(request):
            ok, wait = LIMITER.allow('up:' + ip, _int('ATLAS_RATE_UPLOADS_PER_10MIN', 120), 600)
            if not ok:
                return _headers(refuse(429, 'Too many uploads. Try again in a few minutes.', wait), request)
            try:
                du = shutil.disk_usage(STORAGE)
                if du.free * 100 < du.total * _int('ATLAS_MIN_FREE_DISK_PCT', 8):
                    return _headers(refuse(507, 'The Atlas disk is nearly full, so uploads are paused. Tell the owner.'), request)
            except OSError:
                pass
        elif is_api:
            ok, wait = LIMITER.allow('api:' + ip, _int('ATLAS_RATE_API_PER_MIN', 1200), 60)
            if not ok:
                return _headers(refuse(429, 'Too many requests. Slow down for a minute.', wait), request)
        return _headers(await call_next(request), request)

    def _headers(resp, request):
        for k, v in BASE_HEADERS.items():
            resp.headers.setdefault(k, v)
        resp.headers.setdefault('Content-Security-Policy', SITE_CSP)
        return resp

    # ---------------------------------------------------------------- coach devices (item 1, used only when on)
    @app.get('/coach/device/{code}', include_in_schema=False)
    def enrol_device(code: str, request: Request):
        setup = os.environ.get('ATLAS_COACH_SETUP_CODE', '').strip()
        label = None
        if setup and len(setup) >= 16 and secrets.compare_digest(code, setup):
            label = 'Set up with the setup code'
        else:
            ch = _hash(code)
            with LOCK, database() as db:
                row = db.execute('SELECT * FROM coach_device_links WHERE code_hash=?', (ch,)).fetchone()
                if row and not row['used_at'] and row['expires_at'] > time.time():
                    db.execute('UPDATE coach_device_links SET used_at=? WHERE code_hash=?', (base.now(), ch))
                    label = row['label']
        if not label:
            return HTMLResponse(LINK_USED, status_code=410)
        tok = secrets.token_urlsafe(32)
        with LOCK, database() as db:
            db.execute('INSERT INTO coach_devices(id, token_hash, label, created_at) VALUES(?,?,?,?)',
                       (secrets.token_hex(8), _hash(tok), label[:60], base.now()))
        resp = RedirectResponse('/', status_code=303)
        secure = request.url.scheme == 'https' or request.headers.get('x-forwarded-proto', '').startswith('https')
        resp.set_cookie(COOKIE, tok, max_age=COOKIE_DAYS * 86400, path='/', httponly=True, secure=secure, samesite='lax')
        return resp

    @app.get('/api/v3/coach-devices', include_in_schema=False)
    def list_devices():
        with LOCK, database() as db:
            rows = db.execute('SELECT id,label,created_at,last_seen_at,revoked_at FROM coach_devices '
                              'ORDER BY created_at DESC').fetchall()
        return {'gate': gate_mode(), 'devices': [dict(r) for r in rows]}

    @app.post('/api/v3/coach-devices/links', status_code=201, include_in_schema=False)
    def new_link(body: LinkBody, request: Request):
        code = secrets.token_urlsafe(32)
        with LOCK, database() as db:
            db.execute('INSERT INTO coach_device_links VALUES(?,?,?,?,NULL)',
                       (_hash(code), body.label.strip(), base.now(), time.time() + 24 * 3600))
        b = str(request.base_url).rstrip('/')
        if b.startswith('http://') and request.headers.get('x-forwarded-proto', '').startswith('https'):
            b = 'https://' + b[7:]
        return {'link': f'{b}/coach/device/{code}', 'expires_in_hours': 24, 'one_use': True}

    @app.get('/api/v3/security/status', include_in_schema=False)
    def security_status():
        """What protection is switched on (no secrets): for the owner and the preview check."""
        from . import privacy
        from .connectors import vault
        return {'coach_gate': gate_mode(), 'database_encrypted': base.db_encrypted(),
                'data_key': vault.source() or 'not loaded', 'data_key_off_volume': vault.key_off_volume(),
                'ai_pseudonyms': os.environ.get('ATLAS_AI_PSEUDONYMS', '1').strip() != '0',
                'athlete_form': privacy.athlete_form(), 'headers': 'on', 'rate_limits': 'on'}

    @app.delete('/api/v3/coach-devices/{device_id}', include_in_schema=False)
    def revoke_device(device_id: str):
        with LOCK, database() as db:
            n = db.execute('UPDATE coach_devices SET revoked_at=? WHERE id=? AND revoked_at IS NULL',
                           (base.now(), device_id)).rowcount
        if not n:
            raise HTTPException(404, 'Device not found')
        return {'revoked': True}


_PAGE = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Atlas</title><body style="font-family:system-ui,sans-serif;max-width:34rem;margin:4rem auto;padding:0 1rem;'
         'line-height:1.5"><h1 style="font-size:1.3rem">{h}</h1><p>{p}</p></body>')
NOT_SET_UP = _PAGE.format(h='This browser is not set up for the Atlas',
                          p='Coach devices are set up once from a device link. Ask the owner for one. '
                            'Athletes: use the link your coach sent you.')
LINK_USED = _PAGE.format(h='This device link no longer works',
                         p='Device links work once and for 24 hours. Ask the owner for a new one.')
