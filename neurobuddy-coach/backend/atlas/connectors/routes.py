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
  POST   /connectors/garmin/push                       Garmin push / ping notifications
Athlete side:
  GET    /connect/{token}, /connect/{token}/go         the emailed link: what is shared, then the provider sign-in
"""
from __future__ import annotations

import datetime as dt
import json
import secrets
from email.message import EmailMessage
from uuid import uuid4

from fastapi import HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from .. import mailer
from . import demo, mapping, pages, vault
from .base import ConnectorError, Item, TokenSet
from .registry import PROVIDERS, get as get_provider

STATE_TTL_MIN = 15
CONSENT_VERSION = 'atlas-connector-consent/1'
PAGE_HEADERS = {'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
                'Referrer-Policy': 'no-referrer', 'X-Robots-Tag': 'noindex, nofollow', 'Cache-Control': 'no-store',
                'X-Content-Type-Options': 'nosniff'}


class StartBody(BaseModel):
    consent: bool = False             # the coach confirms the athlete is present and agreed to the listed terms


class InviteBody(BaseModel):
    email: str | None = Field(default=None, max_length=254)
    days: int = Field(default=7, ge=1, le=14)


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
        ''')

    # ------------------------------------------------------------------ helpers
    def utc():
        return dt.datetime.now(dt.timezone.utc)

    def provider(pid: str):
        if pid not in PROVIDERS:
            raise HTTPException(404, 'Unknown app.')
        return get_provider(pid, demo.transport(pid) if demo.enabled() else None)

    def ready(p) -> bool:
        return demo.enabled() or p.configured()

    def base_url(request: Request) -> str:
        return mailer.config()['base_url'] or str(request.base_url).rstrip('/')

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

    # ------------------------------------------------------------------ coach side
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
        return catalog.for_part(pipeline_id, module_id)

    @router.get('/connectors/athletes/{aid}')
    def athlete_accounts(aid: str):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            rows = db.execute('SELECT * FROM connector_accounts WHERE athlete_id=?', (aid,)).fetchall()
        return {'accounts': [account_out(dict(r)) for r in rows]}

    @router.post('/connectors/athletes/{aid}/{pid}/start')
    def start(aid: str, pid: str, body: StartBody, request: Request):
        p = provider(pid)
        if not ready(p):
            raise HTTPException(422, f'{p.name} is not set up yet: FloLabs needs a {p.name} developer app '
                                     f'({", ".join(p.describe()["env"])}).')
        if not body.consent:
            raise HTTPException(422, 'Tick that the athlete has read what is shared and agrees.')
        with LOCK, database() as db:
            must(db, 'athletes', aid, 'Athlete')
            state, challenge = new_state(db, aid, pid, 'coach_window')
        return {'authorize_url': auth_url(request, pid, state, challenge), 'expires_in_s': STATE_TTL_MIN * 60}

    @router.post('/connectors/athletes/{aid}/{pid}/invite', status_code=201)
    def invite(aid: str, pid: str, body: InviteBody, request: Request):
        p = provider(pid)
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
                            f'Bio-Med Pipeline Atlas. The page explains what is shared before you sign in on {p.name}:\n\n{link}\n\n'
                            f'The link works once, until {exp[:16].replace("T", " ")} UTC.\n')
            delivery = mailer.send(msg)
            with LOCK, database() as db:
                db.execute('UPDATE connector_invites SET delivery=? WHERE token=?', (json.dumps(delivery), token))
        return {'link': link, 'expires_at': exp, 'delivery': delivery}

    @router.delete('/connectors/athletes/{aid}/{pid}')
    def disconnect(aid: str, pid: str):
        p = provider(pid)
        with database() as db:
            a = account(db, aid, pid)
        if not a:
            raise HTTPException(404, f'{p.name} is not connected for this athlete.')
        note = None
        notified = False
        if a['tokens']:
            try:
                p.revoke(TokenSet.from_dict(vault.open_(a['tokens'], a['id'])))
                notified = pid in ('polar', 'garmin')
            except (ConnectorError, Exception) as exc:   # never keep the tokens because the provider call failed
                note = f'{p.name} could not be told ({exc}); the Atlas deleted its key anyway.'
        if pid in ('withings', 'concept2'):
            note = f'The Atlas deleted its key. The athlete can also remove the Atlas in their {p.name} account settings.'
        with LOCK, database() as db:
            db.execute('DELETE FROM connector_cache WHERE account_id=?', (a['id'],))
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
        pipeline_id, module_id = mapping.TARGET[body.kind]
        family = f'{pipeline_id.lower()}.{module_id}'
        created, errors = [], []
        for item_id in body.item_ids:
            item: Item | None = found.get(item_id)
            if item is None:
                errors.append({'item_id': item_id, 'error': f'Not found in {p.name} any more.'})
                continue
            try:
                src = mapping.source_block(pid, p.name, item, ctx.now())
                entry, protocol, label = mapping.build(body.kind, item, {'event': body.event, 'setting': body.setting}, src, family)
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
                ctx.accept_files(shelf, [(name, json.dumps(entry, indent=1).encode())], f'connector:{pid}',
                                 {'provider': pid, 'item_id': item.id, 'device': item.summary.get('device'),
                                  'fetched_at': src['fetched_at'], 'synthetic': item.synthetic, 'via': 'connector'})
            except HTTPException as exc:
                ctx.drop_shelf(sid)
                errors.append({'item_id': item_id, 'error': str(exc.detail)})
                continue
            with LOCK, database() as db:
                db.execute('INSERT INTO connector_imports VALUES(?,?,?,?,?,?,?,?,?)',
                           (str(uuid4()), a['id'], aid, pid, item.id, body.kind, sid, body.role, ctx.now()))
            created.append({'shelf_id': sid, 'label': label, 'protocol': protocol, 'pipeline_id': pipeline_id,
                            'module_id': module_id, 'date': item.date, 'item_id': item.id})
        if not created and errors:
            raise HTTPException(422, '; '.join(e['error'] for e in errors[:3]))
        return {'created': created, 'errors': errors, 'athlete': ath['id']}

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
            return page(pages.result(False, p.name, f'{p.name} did not grant access ({(error or "no code")[:60]}). Nothing was connected.'), 400)
        with database() as db:
            existing = account(db, row['athlete_id'], pid)
        acc_id = existing['id'] if existing else str(uuid4())
        try:
            tokens = p.exchange_code(code, redirect_uri(request, pid), row['verifier'])
            tokens = p.after_connect(tokens, acc_id)
        except ConnectorError as exc:
            return page(pages.result(False, p.name, str(exc)), 502)
        consent = {'version': CONSENT_VERSION, 'via': row['via'], 'at': ctx.now(), 'text': pages.consent_text(p),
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
                db.execute("INSERT INTO connector_accounts VALUES(?,?,?,?,?,'connected',?,?,?,NULL)",
                           (acc_id, row['athlete_id'], pid, tokens.user_id, sealed, json.dumps(consent), ctx.now(), ctx.now()))
            if row['invite_token']:
                db.execute("UPDATE connector_invites SET status='used' WHERE token=?", (row['invite_token'],))
            if pid == 'garmin' and demo.enabled():      # SYNTHETIC: what Garmin would push after the next syncs
                payload = demo.garmin_push(user_id=tokens.user_id)
                for key, kind in (('sleeps', 'sleep'), ('activities', 'activity'), ('bodyComps', 'weight')):
                    for rec in payload[key]:
                        store_cache(db, acc_id, kind, rec)
        return page(pages.result(True, p.name, f'{p.name} is connected. Your coach can now choose which sessions to file.'))

    @router.get('/connectors/{pid}/callback', include_in_schema=False)
    def callback(pid: str, request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
        return finish(request, pid, code, state, error)

    @router.post('/connectors/garmin/push', include_in_schema=False)
    async def garmin_push(request: Request):
        p = provider('garmin')
        cid, _ = p.credentials()
        if not cid or request.headers.get('garmin-client-id') != cid:
            raise HTTPException(401, 'Not from Garmin.')
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, 'Not JSON.') from None
        stored = 0
        with database() as db:
            accounts = {r['external_user_id']: dict(r) for r in
                        db.execute("SELECT * FROM connector_accounts WHERE provider='garmin' AND status='connected'")}
        from .garmin import PUSH_KINDS
        for key, kind in PUSH_KINDS.items():
            for rec in body.get(key) or []:
                a = accounts.get(str(rec.get('userId')))
                if not a:
                    continue
                recs = [rec]
                if rec.get('callbackURL'):          # PING: fetch what was announced
                    try:
                        recs = p.fetch_callback(tokens_of(p, a), rec['callbackURL'])
                    except (ConnectorError, HTTPException):
                        continue
                with LOCK, database() as db:
                    for r in recs:
                        store_cache(db, a['id'], kind, r)
                        stored += 1
        for d in body.get('deregistrations') or []:
            a = accounts.get(str(d.get('userId')))
            if a:
                with LOCK, database() as db:
                    db.execute('DELETE FROM connector_cache WHERE account_id=?', (a['id'],))
                    db.execute("UPDATE connector_accounts SET status='revoked', tokens=NULL, updated_at=?, "
                               "last_error='The athlete removed the Atlas in Garmin Connect.' WHERE id=?", (ctx.now(), a['id']))
        return {'stored': stored}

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

    @app.get('/connect/{token}', include_in_schema=False)
    def connect_landing(token: str, request: Request):
        r = invite_row(token)
        if r is None or r['status'] != 'sent' or r['expires_at'] < utc().isoformat():
            return page(pages.result(False, 'App', 'This link has expired or was already used. Ask your coach for a new one.'), 410)
        p = provider(r['provider'])
        first = (r['athlete_name'] or '').split()[0] if (r['athlete_name'] or '').strip() else ''
        return page(pages.landing(p, first, f'/connect/{token}/go', r['expires_at'][:16].replace('T', ' ')))

    @app.get('/connect/{token}/go', include_in_schema=False)
    def connect_go(token: str, request: Request):
        r = invite_row(token)
        if r is None or r['status'] != 'sent' or r['expires_at'] < utc().isoformat():
            return page(pages.result(False, 'App', 'This link has expired or was already used. Ask your coach for a new one.'), 410)
        with LOCK, database() as db:
            state, challenge = new_state(db, r['athlete_id'], r['provider'], 'athlete_link', token)
        return RedirectResponse(auth_url(request, r['provider'], state, challenge), status_code=303)
