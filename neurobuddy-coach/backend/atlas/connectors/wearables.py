"""Routes for wearables, on the same /connectors prefix as the rest: the 72-device registry, the connector manifests, sync
status, the unified measurements, the originals, and the phone. The logic is in gateway.py, phone.py and device_registry.py.

Reading an athlete's values needs that athlete's own sharing choice, domain by domain (performance, biomedical, neuro).
Until they share a domain the answer names it under `not_shared` and holds no value from it. What is stored, in numbers,
and whether syncing works can be seen without it.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from html import escape
from typing import Callable, Literal
from urllib.parse import quote

from fastapi import File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from ..athlete_shell import page as _shell
from ..security import Limiter, client_ip
from . import canonical, device_registry, exports, labfiles, movement, recordings, tables
from .base import FAMILIES, OPERATIONS, STATUSES, ConnectorError, RateLimited, suspended
from .canonical import DOMAINS
from .phone import MAX_BATCH_BYTES, PHONE_CONNECTORS, Batch, PairBody, Phones
from .registry import CONNECTORS, LOCAL, PROVIDERS

Day = Query(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
DomainName = Literal['performance', 'biomedical', 'neuro']
WORDS = {'performance': 'Training (sessions, distance, power, speed, position)', 'biomedical': 'Body and health (heart rate, ECG, sleep, weight, breathing)',
         'neuro': 'Brain and mental state'}
KIND_DOMAINS = {'sleep': ('biomedical',), 'weight': ('biomedical',), 'hrv': ('biomedical',), 'activity': ('performance', 'biomedical')}


def domains_of(p) -> list[str]:
    """The domains a connector's sessions fall in: a workout also has a heart rate."""
    return sorted({d for k in p.kinds for d in KIND_DOMAINS.get(k, ())} | ({'biomedical', 'performance'} if getattr(p, 'streams', False) else set()))


@dataclass
class Hooks:
    gw: object
    provider: Callable
    account: Callable
    tokens_of: Callable
    drop_gate: Callable
    age_stop: Callable
    strava_list: Callable


class HistoryBody(BaseModel):
    start: dt.date
    end: dt.date


class OrderBody(BaseModel):
    domain: DomainName
    connector_id: str | None = Field(default=None, max_length=40)


STALE_H = 48                                  # a connection that is polled every hour and was not checked for this long


def install(app, router, ctx, h: Hooks) -> movement.Movement:
    gw, database, must = h.gw, ctx.database, ctx.must
    phones, tries = Phones(gw), Limiter()
    mv = movement.install(router, ctx, gw)

    def athlete(aid):
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')

    def connector(cid):
        if cid not in CONNECTORS:
            raise HTTPException(404, 'Unknown connector.')
        return CONNECTORS[cid]() if cid in LOCAL else h.provider(cid)

    # ------------------------------------------------------------------ registry
    @router.get('/connectors/registry')
    def connector_registry():
        """Every connector with what it can do, what it cannot, its stage and what it waits for."""
        rows = device_registry.devices()
        out = []
        for cid in CONNECTORS:
            m = connector(cid).manifest()
            mine = [d for d in rows if d['connector_id'] == cid and d['connector_coded']]
            m['device_rows'] = [d['row'] for d in mine]
            m['devices'] = [{k: d[k] for k in ('row', 'manufacturer', 'model', 'evidence')} for d in mine]
            m['metrics'] = sorted({x['code'] for d in mine for x in d['supported_metrics']})
            if cid == 'strava':
                from .strava import workflows
                m['workflows'] = workflows()
            out.append(m)
        return {'connectors': out, 'families': FAMILIES, 'operations': list(OPERATIONS), 'statuses': list(STATUSES),
                'mapping_version': canonical.MAPPING_VERSION, 'routes': {d: list(p) for d, p in canonical.ROUTES.items()}}

    @router.get('/connectors/devices')
    def device_list(priority: str | None = Query(default=None, max_length=20), status: str | None = Query(default=None, max_length=40),
                    connector_id: str | None = Query(default=None, max_length=40)):
        doc, rows = device_registry.load(), device_registry.devices()
        picked = [d for d in rows if (not priority or d['priority'].startswith(priority)) and (not status or d['implementation_status'] == status)
                  and (not connector_id or d['connector_id'] == connector_id)]
        return {'devices': [device_registry.summary(d) for d in picked], 'total': len(rows), 'note': doc['note'],
                'source': {'file': doc['source_file'], 'sha256': doc['source_sha256'], 'built_on': doc['built_on']},
                'by_status': {s: n for s in STATUSES if (n := sum(d['implementation_status'] == s for d in rows))}}

    @router.get('/connectors/devices/{device_id}')
    def device_manifest(device_id: str):
        d = device_registry.get(device_id)
        if d is None:
            raise HTTPException(404, 'Unknown device.')
        ops = connector(d['connector_id']).manifest() if d['connector_coded'] and d['connector_id'] in CONNECTORS else None
        return {**d, 'connector': ops}

    # ------------------------------------------------------------------ status
    def runs(db, where, args, limit=20):
        return [{**dict(r), 'counts': json.loads(r['counts'] or '{}')} for r in db.execute(
            f'SELECT connector_id, mode, started_at, finished_at, status, counts, error FROM connector_sync_runs WHERE {where} ORDER BY started_at DESC, rowid DESC LIMIT ?',
            (*args, limit))]

    def alerts(rows) -> list[dict]:
        """Connections a person should look at."""
        out, now = [], dt.datetime.now(dt.timezone.utc)
        for r in rows:
            say = lambda kind, text: out.append({'athlete_id': r['athlete_id'], 'connector_id': r['provider'], 'kind': kind, 'text': text})  # noqa: E731, B023
            push = getattr(PROVIDERS.get(r['provider']), 'push_only', False)
            if r['status'] == 'expired':
                say('sign_in_again', 'The athlete has to sign in again.')
            if (r['failures'] or 0) >= 3:
                say('repeated_failures', f'{r["failures"]} checks in a row failed.')
            if r['status'] == 'connected' and not push and r['last_sync_at'] and now - dt.datetime.fromisoformat(r['last_sync_at']) > dt.timedelta(hours=STALE_H):
                say('stale', f'Nothing was checked for more than {STALE_H} hours.')
        return out

    @router.get('/connectors/status')
    def sync_status():
        """All connections, without any health value: who is connected to what, and whether it works."""
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        with database() as db:
            rows = [dict(r) for r in db.execute(
                'SELECT c.athlete_id, c.provider, c.status, c.last_sync_at, c.last_error, b.failures, b.next_try_at FROM connector_accounts c '
                'LEFT JOIN connector_backoff b ON b.account_id=c.id ORDER BY c.provider, c.athlete_id')]
            failed = {r['connector_id']: r['n'] for r in db.execute(
                "SELECT connector_id, COUNT(*) n FROM connector_sync_runs WHERE status='failed' AND started_at>? GROUP BY connector_id",
                ((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat(),))}
            waiting = {r['connector_id']: r['n'] for r in db.execute('SELECT connector_id, COUNT(*) n FROM connector_quarantine GROUP BY connector_id')}
        for r in rows:
            r['next_try_at'] = r['next_try_at'] if r['next_try_at'] and r['next_try_at'] > now else None
            r['suspended'] = suspended(r['provider'])
        return {'connections': rows, 'failed_last_24h': failed, 'quarantined': waiting, 'monitor': gw.monitor(), 'alerts': alerts(rows)}

    @router.get('/connectors/athletes/{aid}/{pid}/health')
    def health(aid: str, pid: str):
        """A live test of this connection and its last checks."""
        athlete(aid)
        p = connector(pid)
        with database() as db:
            a = h.account(db, aid, pid)
            last = runs(db, 'athlete_id=? AND connector_id=?', (aid, pid))
        if pid in LOCAL:
            seen = [x['last_seen_at'] for x in phones.of_athlete(aid)] if getattr(p, 'phone', False) else []
            return {'connector_id': pid, 'connected': bool(seen) if getattr(p, 'phone', False) else None, 'test': {'ok': None, 'detail': (
                f'Last batch from the phone: {max((s for s in seen if s), default="none yet")}.' if seen else 'No phone is paired.' if getattr(p, 'phone', False) else
                'Files are added by hand; there is no connection to test.')}, 'runs': last}
        if not a:
            return {'connector_id': pid, 'connected': False, 'test': {'ok': None, 'detail': 'Not connected.'}, 'runs': last}
        if suspended(pid):
            test = {'ok': None, 'detail': 'This connector is switched off for now.'}
        else:
            try:
                test = p.test_connection(h.tokens_of(p, a))
            except HTTPException as exc:
                test = {'ok': False, 'detail': str(exc.detail)}
            except ConnectorError as exc:
                test = {'ok': False, 'detail': str(exc)}
            except Exception as exc:  # noqa: BLE001 - the network
                test = {'ok': False, 'detail': f'{p.name} could not be reached ({type(exc).__name__}).'}
        return {'connector_id': pid, 'connected': a['status'] == 'connected', 'status': a['status'], 'last_sync_at': a['last_sync_at'],
                'last_error': a['last_error'], 'waiting': gw.waiting(a['id']), 'test': test, 'runs': last}

    @router.post('/connectors/athletes/{aid}/{pid}/history')
    def history(aid: str, pid: str, body: HistoryBody):
        """Fetch an earlier period into the unified data. Nothing is filed on a shelf by this."""
        p = connector(pid)
        if not 0 <= (body.end - body.start).days <= 366:
            raise HTTPException(422, 'Choose a period of up to one year.')
        with database() as db:
            must(db, 'athletes', aid, 'Athlete')
            h.age_stop(db, aid)
            a = h.account(db, aid, pid) if pid not in LOCAL else None
        if suspended(pid):
            raise HTTPException(409, 'This connector is switched off for now.')
        if not p.kinds or pid in LOCAL or not set(p.kinds) & set(KIND_DOMAINS):
            raise HTTPException(422, p.operations()['historical_sync'].get('why') or f'{p.name} has no history to fetch this way.')
        t = h.tokens_of(p, a)
        wait = gw.waiting(a['id'])
        if wait and wait['rate_limited']:
            raise HTTPException(429, f'{p.name} asked for a pause until {wait["next_try_at"][:16]} UTC.')
        run = gw.run_start(aid, pid, a['id'], f'history {body.start} to {body.end}')
        try:
            got = p.fetch_historical(t, body.start, body.end)
            if got.retry_after is not None:
                gw.failed(a['id'], got.retry_after)
            kept = gw.take_items(aid, p, a['id'], got.items, via='history')
        except ConnectorError as exc:
            gw.run_end(run, 'failed', error=str(exc))
            raise HTTPException(429 if isinstance(exc, RateLimited) else 422, str(exc)) from None
        except Exception as exc:
            gw.run_end(run, 'failed', error=type(exc).__name__)
            raise
        gw.run_end(run, 'failed' if got.errors and not got.items else 'partial' if got.errors else 'ok', {'gateway': kept}, '; '.join(got.errors[:3]))
        return {'found': len(got.items), 'stored': kept, 'errors': got.errors, 'note': p.history_note}

    # ------------------------------------------------------------------ unified data (coach side: only what the athlete shares)
    def may_see(aid, domain=None) -> tuple[list[str], list[str]]:
        shared, asked = gw.shared(aid), [domain] if domain else list(DOMAINS)
        return [d for d in asked if d in shared], [d for d in asked if d not in shared]

    @router.get('/connectors/athletes/{aid}/wearables')
    def overview(aid: str):
        athlete(aid)
        return {**gw.overview(aid), 'shared': gw.shared(aid), 'phones': phones.of_athlete(aid)}

    @router.get('/connectors/athletes/{aid}/measurements')
    def measurements(aid: str, domain: DomainName | None = None, metric: str | None = Query(default=None, max_length=60), start: str | None = Day,
                     end: str | None = Day, limit: int = Query(1000, ge=1, le=5000), every_source: bool = False):
        athlete(aid)
        yes, no = may_see(aid, domain)
        return {'measurements': gw.measurements(aid, yes, metric, start, end, limit, every_source), 'shared': yes, 'not_shared': no}

    @router.get('/connectors/athletes/{aid}/signals')
    def signals(aid: str, start: str | None = Day, end: str | None = Day):
        athlete(aid)
        yes, no = may_see(aid)
        route = mv.route_shared(aid)
        with database() as db:
            rows = [dict(r) for r in db.execute(
                'SELECT g.id, g.connector_id, g.session_id, g.domain, g.metric, g.unit, g.source_metric, g.source_unit, g.nominal_hz, g.samples, g.gaps, g.note, '
                'g.synthetic, g.ai_allowed, s.start_utc, s.start_local, s.local_date, s.duration_s, s.label FROM connector_signals g JOIN connector_sessions s ON s.id=g.session_id '
                'WHERE g.athlete_id=? AND g.superseded_at IS NULL AND s.local_date>=? AND s.local_date<=? ORDER BY s.local_date DESC, s.start_utc DESC, g.metric',
                (aid, start or '0', end or '9'))]
        rows = [r for r in rows if r['domain'] in yes]
        shown = [r for r in rows if route or r['metric'] not in movement.POSITION]
        return {'signals': [{**r, 'gaps': json.loads(r['gaps'])} for r in shown], 'not_shared': no, 'route_not_shared': len(shown) < len(rows)}

    @router.get('/connectors/athletes/{aid}/signals/{gid}')
    def signal_csv(aid: str, gid: str, part: int | None = Query(default=None, ge=0)):
        """One signal as CSV, as recorded. An ECG comes in the layout the P01 and P05 recordings use. A recording with gaps
        is given one unbroken part at a time, because a reader that counts samples would close the gap without saying so."""
        got = gw.signal(aid, gid)
        if got is None:
            raise HTTPException(404, 'Signal not found.')
        r, data = got
        if r['domain'] not in gw.shared(aid):
            raise HTTPException(403, f'The athlete does not share their {r["domain"]} data.')
        if r['metric'] in movement.POSITION and not mv.route_shared(aid):
            raise HTTPException(403, 'The athlete does not share their routes.')
        t, v, gaps = data['t_ms'], data['values'], json.loads(r['gaps'])
        name = 'ecg_uv' if r['metric'] == 'ecg' else r['metric'].replace('.', '_')
        to = lambda x: canonical.convert(x, r['source_unit'], r['unit'])  # noqa: E731
        head = [f'# {"SYNTHETIC " if r["synthetic"] else ""}{r["connector_id"]} {r["metric"]}',
                f'# start_utc: {r["start_utc"]}' if r['start_utc'] else f'# start_local: {r["start_local"]} (the file names no time zone)', f'# unit: {r["unit"]}',
                f'# recorded as: {r["source_metric"]} in {r["source_unit"]}',
                *(['# synthetic: true'] if r['synthetic'] else []), *([f'# note: {r["note"]}'] if r['note'] else [])]
        if r['nominal_hz'] and r['metric'] != 'heart_rate':
            cuts = [0] + [i + 1 for i, (a, b) in enumerate(zip(t, t[1:])) if b - a > 1500 / r['nominal_hz']] + [len(v)]
            if gaps and part is None:
                raise HTTPException(409, f'This recording has {len(gaps)} gaps. Ask for one unbroken part: part=0 to {len(cuts) - 2}.')
            part = part or 0
            if part > len(cuts) - 2:
                raise HTTPException(404, 'This recording has no such part.')
            i, j = cuts[part], cuts[part + 1]
            head += [f'# fs_hz: {r["nominal_hz"]:g}', f'# part: {part + 1} of {len(cuts) - 1}, starts {t[i]:g} ms after the recording']
            body = [name] + [f'{to(x):g}' for x in v[i:j]]
        elif t:
            body = [f't_ms,{name}'] + [f'{a:g},{to(b):.10g}' for a, b in zip(t, v)]
        else:
            body = ['rr_ms' if r['metric'] == 'rr_interval' else name] + [f'{to(x):.10g}' for x in v]
        return Response('\n'.join(head + body) + '\n', media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="{name}_{(r["start_utc"] or r["start_local"] or "")[:10]}.csv"', 'Cache-Control': 'no-store'})

    ORIGINAL = ('id', 'connector_id', 'kind', 'name', 'media_type', 'sha256', 'size', 'received_at', 'via', 'mapping_version', 'ai_allowed', 'synthetic')

    @router.get('/connectors/athletes/{aid}/originals')
    def originals(aid: str, connector_id: str | None = Query(default=None, max_length=40), limit: int = Query(200, ge=1, le=1000)):
        """What was kept. An original shows here when every domain in it is shared."""
        athlete(aid)
        shared = set(gw.shared(aid))
        with database() as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM connector_originals WHERE athlete_id=?' + (' AND connector_id=?' if connector_id else '')
                                                + ' ORDER BY received_at DESC', (aid, *([connector_id] if connector_id else [])))]
        ok = [r for r in rows if set(json.loads(r['domains'])) <= shared]
        return {'originals': [{**{k: r[k] for k in ORIGINAL}, 'domains': json.loads(r['domains'])} for r in ok[:limit]], 'not_shared': len(rows) - len(ok)}

    def has_route(aid, oid) -> bool:
        with database() as db:
            return bool(db.execute(f'SELECT 1 FROM connector_signals WHERE athlete_id=? AND original_id=? AND metric IN ({",".join("?" * len(movement.POSITION))})',
                                   (aid, oid, *movement.POSITION)).fetchone())

    def one_original(aid, oid):
        r = gw.original(aid, oid)
        if r is None:
            raise HTTPException(404, 'Original not found.')
        if not set(json.loads(r['domains'])) <= set(gw.shared(aid)):
            raise HTTPException(403, 'The athlete does not share everything this original holds.')
        return r

    @router.get('/connectors/athletes/{aid}/originals/{oid}')
    def original_file(aid: str, oid: str):
        r = one_original(aid, oid)
        if has_route(aid, oid) and not mv.route_shared(aid):
            raise HTTPException(403, 'This file holds the exact route, which the athlete does not share.')
        name = re.sub(r'[^\w.\-]+', '_', r['name'] or oid)[:120] + ('.json' if r['media_type'] == 'application/json' else '')
        return Response(gw.read_original(r), media_type='application/octet-stream',
                        headers={'Content-Disposition': f"attachment; filename*=UTF-8''{quote(name)}", 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store'})

    @router.post('/connectors/athletes/{aid}/originals/{oid}/reprocess')
    def reprocess(aid: str, oid: str):
        """Read an original again with today's rules; the original stays as it is."""
        r = one_original(aid, oid)
        try:
            return gw.reprocess(aid, oid, connector(r['connector_id']))
        except (ValueError, KeyError) as exc:
            raise HTTPException(422, str(exc)) from None

    @router.put('/connectors/athletes/{aid}/source-order')
    def source_order(aid: str, body: OrderBody):
        """Which connector counts when two sources have the same session. Null: back to the full recording first."""
        athlete(aid)
        if body.connector_id and body.connector_id not in CONNECTORS:
            raise HTTPException(422, 'Unknown connector.')
        with ctx.LOCK, database() as db:
            db.execute('DELETE FROM connector_source_order WHERE athlete_id=? AND domain=?', (aid, body.domain))
            if body.connector_id:
                db.execute('INSERT INTO connector_source_order VALUES(?,?,?,?)', (aid, body.domain, body.connector_id, ctx.now()))
        return {'domain': body.domain, 'connector_id': body.connector_id}

    # ------------------------------------------------------------------ tables: a person says what each column is
    def table_bytes(upload):
        data = upload.file.read(tables.MAX_BYTES + 1)
        if len(data) > tables.MAX_BYTES:
            raise HTTPException(413, f'The file is larger than {tables.MAX_BYTES // 1024 ** 2} MB.')
        return data, (upload.filename or 'table.csv')[:200]

    @router.get('/connectors/table-layouts')
    def table_layouts():
        """The measurements a column can be, with their units, and the layouts people saved."""
        with database() as db:
            return {'metrics': tables.metric_choices(), 'time_formats': tables.FORMATS, 'layouts': tables.saved(db)}

    @router.post('/connectors/athletes/{aid}/tables/look')
    def table_look(aid: str, upload: UploadFile = File(...)):
        """The columns and first rows of a file. Nothing is stored. `reader`: this file has a reader of its own."""
        athlete(aid)
        data, name = table_bytes(upload)
        if labfiles.kind_of(name, data[:64]) or recordings.is_recording(name) or data[:2] == b'PK':
            return {'reader': 'export'}
        try:
            if name.lower().endswith('.csv') and exports._kind_of_csv(name, tables.text_of(data, name)):
                return {'reader': 'export'}
            got = tables.look(data, name)
        except exports.ExportError as exc:
            raise HTTPException(422, str(exc)) from None
        with database() as db:
            return {'reader': None, **got, 'saved': tables.saved(db, got['columns_key'])}

    @router.post('/connectors/athletes/{aid}/tables', status_code=201)
    def table_add(aid: str, upload: UploadFile = File(...), layout: str = Form(max_length=20_000), tz: str = Form('UTC', max_length=64),
                  start: str | None = Form(default=None, max_length=40)):
        athlete(aid)
        with database() as db:
            h.age_stop(db, aid)
        if suspended(tables.CONNECTOR):
            raise HTTPException(503, 'The table import is switched off for now.')
        data, name = table_bytes(upload)
        try:
            lay, began = tables.Layout.model_validate_json(layout), dt.datetime.fromisoformat(start) if start else None
        except ValidationError as exc:
            raise HTTPException(422, '; '.join(e['msg'].removeprefix('Value error, ') for e in exc.errors(include_input=False, include_url=False)[:4])) from None
        except ValueError:
            raise HTTPException(422, 'The start needs a date and a time.') from None
        run = gw.run_start(aid, tables.CONNECTOR, None, 'table from the coach')
        try:
            got = gw.take_table(aid, data, name, lay, tz, began, 'coach')
        except exports.ExportError as exc:
            gw.run_end(run, 'failed', error=str(exc))
            raise HTTPException(422, str(exc)) from None
        except Exception as exc:
            gw.run_end(run, 'failed', error=type(exc).__name__)
            raise
        gw.run_end(run, 'ok', {k: v for k, v in got.items() if isinstance(v, int)})
        return got

    # ------------------------------------------------------------------ the athlete's own page
    def athlete_page(r, token, code=None, done=''):
        aid, base = r['athlete_id'], f'/drop/{escape(token)}/wearables'
        o, shared = gw.overview(aid), gw.shared(aid)
        with database() as db:
            stopped = {d for d in DOMAINS if gw._latest(db, aid, '*', d, 'collect') is False}
            strava = h.account(db, aid, 'strava')

        def button(action, label, **fields):
            hidden = ''.join(f'<input type="hidden" name="{escape(k)}" value="{escape(str(v))}">' for k, v in fields.items())
            return f'<form method="post" action="{base}/{action}/set" style="display:inline">{hidden}<button type="submit">{escape(label)}</button></form> '
        names = {c: CONNECTORS[c].name for c in CONNECTORS}
        counts = ''.join(f'<li>{escape(names.get(c["connector_id"], c["connector_id"]))}, {escape(c["domain"])}: {c["measurements"]} values, {escape(c["first"])} to {escape(c["last"])}</li>'
                         for c in o['counts'])
        counts += ''.join(f'<li>{escape(names.get(c["connector_id"], c["connector_id"]))}, {escape(c["domain"])}: {c["n"]} signals, sample by sample</li>' for c in o['signals'])
        counts = counts or '<li>Nothing yet.</li>'
        share = ''.join(f'<p><b>{escape(WORDS[d])}</b><br><span class="small">{"Your coach can see it." if d in shared else "Your coach cannot see it."} '
                        f'{"New data is not stored." if d in stopped else "New data is stored."}</span><br>'
                        + button('share', 'Stop sharing' if d in shared else 'Share with my coach', domain=d, allow=int(d not in shared))
                        + button('collect', 'Store it again' if d in stopped else 'Stop storing it', domain=d, allow=int(d in stopped)) + '</p>' for d in DOMAINS)
        phone = ''.join(f'<li>{escape(x["label"])}, paired {escape(x["paired_at"][:10])} {button("unpair", "Remove", phone=x["id"])}</li>' for x in phones.of_athlete(aid))
        yes = lambda what, purpose: mv.allowed(aid, what, purpose)  # noqa: E731
        with database() as db:
            films = db.execute('SELECT COUNT(*) FROM connector_videos WHERE athlete_id=?', (aid,)).fetchone()[0]
        film = (f'<p><b>Videos of your training</b><br><span class="small">{"Your coach may add videos of your sessions." if yes(movement.VIDEO, "collect") else "No video of you is stored without your yes."} '
                f'Stored now: {films}. A video shows you, so this is asked apart from your other data. Videos are kept encrypted and deleted after {movement.keep_days()} days. The computer finds body points '
                'in the picture to estimate angles and step timing.</span><br>'
                + button('video_collect', 'Stop storing videos and delete them' if yes(movement.VIDEO, 'collect') else 'I agree that videos of me are stored', allow=int(not yes(movement.VIDEO, 'collect')))
                + button('video_share', 'Stop showing my videos' if yes(movement.VIDEO, 'share_coach') else 'Show my videos to my coach', allow=int(not yes(movement.VIDEO, 'share_coach'))) + '</p>'
                f'<p><b>Your route</b><br><span class="small">{"Your coach can see where you trained." if yes(movement.ROUTE, "share_coach") else "Your coach cannot see where you trained."} '
                'A route can show where you live. Distance, speed and climbs stay visible with your training data.</span><br>'
                + button('route_share', 'Stop sharing my route' if yes(movement.ROUTE, 'share_coach') else 'Share my route', allow=int(not yes(movement.ROUTE, 'share_coach'))) + '</p>')
        shown = (f'<p>Type this code in the app within 10 minutes: <b style="font-size:1.4em">{escape(code["code"])}</b></p>' if code else '')
        held = [c['connector_id'] for c in o['originals']] + [c['connector_id'] for c in o['counts']]
        wipe = ''.join(button('forget', f'Delete all {names.get(c, c)} data here', connector=c) for c in dict.fromkeys(held))
        rides = ''
        if strava and strava['status'] == 'connected':
            rows = ''.join(f'<li>{"SYNTHETIC " if x.get("synthetic") else ""}{escape(str(x.get("start_date_local") or "")[:10])} '
                           f'<a href="https://www.strava.com/activities/{int(x["id"])}" target="_blank" rel="noopener noreferrer">{escape(str(x.get("name") or "Activity"))}</a>, '
                           f'{escape(str(x.get("sport_type") or ""))}, {float(x.get("distance") or 0) / 1000:.2f} km, {int(x.get("moving_time") or 0) // 60} min. View on Strava</li>'
                           for x in h.strava_list(aid))
            rides = f'<section class="card"><h2>Strava, last 7 days</h2><p class="small">Only you see this list.</p><ul>{rows or "<li>Nothing listed.</li>"}</ul></section>'
        return HTMLResponse(_shell('My wearable data', f"""
<h1>My wearable data</h1>{f'<p><b>{escape(done)}</b></p>' if done else ''}
<section class="card"><h2>What is stored</h2><ul>{counts}</ul></section>
<section class="card"><h2>What your coach sees</h2><p class="small">Values from your watch, strap, phone and app files. Sessions your coach has already filed for a comparison are separate.</p>{share}</section>
<section class="card"><h2>Videos and routes</h2>{film}</section>
{rides}
<section class="card"><h2>Your phone</h2><p class="small">For the Atlas phone app (Apple Health or Android Health Connect, and Bluetooth sensors from Polar and Movesense). The app is not in any store yet. Making a code means you agree that the
phone sends your training and your body and health data here, where it is kept encrypted until you delete it.</p>{shown}<ul>{phone}</ul>{button('phone', 'I agree, make a code')}</section>
<section class="card"><h2>Delete</h2><p class="small">This deletes the originals, the values read from them and the videos of those sessions. It cannot be undone. Sessions already filed by your coach stay.</p>{wipe or '<p>Nothing to delete.</p>'}</section>
<p><a href="/drop/{escape(token)}#apps">Back to my Atlas</a></p>"""),
                            headers={'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                                     'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow'})

    @app.get('/drop/{token}/wearables', include_in_schema=False)
    def my_wearables(token: str, request: Request):
        r, stop = h.drop_gate(token, request)
        return stop or athlete_page(r, token)

    @app.post('/drop/{token}/wearables/{what}/set', include_in_schema=False)
    async def my_wearables_change(token: str, what: str, request: Request):
        r, stop = await run_in_threadpool(h.drop_gate, token, request)
        if stop:
            return stop
        form = await request.form(max_files=0, max_fields=5)
        g = lambda k: str(form.get(k) or '')  # noqa: E731
        return await run_in_threadpool(change, r, token, what, g)

    def change(r, token, what, g):
        aid = r['athlete_id']
        if what in ('share', 'collect') and g('domain') in DOMAINS:
            gw.set_consent(aid, '*', [g('domain')], 'share_coach' if what == 'share' else 'collect', g('allow') == '1', 'athlete_page')
        elif what in ('video_collect', 'video_share', 'route_share'):
            allow, thing = g('allow') == '1', movement.ROUTE if what == 'route_share' else movement.VIDEO
            if allow:
                with database() as db:
                    h.age_stop(db, aid)
            gw.set_consent(aid, thing, ['performance'], 'collect' if what == 'video_collect' else 'share_coach', allow, 'athlete_page')
            if what == 'video_collect' and not allow:
                return athlete_page(r, token, done=f'Deleted: {mv.forget_videos(aid)} videos.')
        elif what == 'phone':
            with database() as db:
                h.age_stop(db, aid)
            for cid in PHONE_CONNECTORS:
                gw.set_consent(aid, cid, ['biomedical', 'performance'], 'collect', True, 'athlete_page')
            return athlete_page(r, token, phones.new_code(aid))
        elif what == 'unpair':
            phones.unpair(aid, g('phone'))
        elif what == 'forget' and g('connector') in CONNECTORS:
            n = gw.forget(aid, g('connector'))
            return athlete_page(r, token, done=f'Deleted: {n["originals"]} originals and {n["measurements"]} values.')
        else:
            raise HTTPException(404, 'Unknown action.')
        return RedirectResponse(f'/drop/{token}' if g('back') == 'page' else f'/drop/{token}/wearables', status_code=303)

    # ------------------------------------------------------------------ the phone app
    @router.post('/connectors/phone/pair', status_code=201)
    def phone_pair(body: PairBody, request: Request):
        ok, wait = tries.allow(f'pair:{client_ip(request)}', 10, 600)
        if not ok:
            raise HTTPException(429, 'Too many tries. Wait a few minutes.', headers={'Retry-After': str(wait)})
        return phones.pair(body)

    @router.post('/connectors/phone/batches')
    async def phone_batch(request: Request):
        phone = await run_in_threadpool(phones.of_key, request.headers.get('authorization'))
        data = bytearray()
        async for block in request.stream():
            data += block
            if len(data) > MAX_BATCH_BYTES:
                raise HTTPException(413, 'This batch is too large. Send smaller ones.')
        try:
            batch = Batch.model_validate_json(bytes(data))
        except ValidationError as exc:
            errs = [{'where': '.'.join(str(x) for x in e['loc']), 'what': e['msg']} for e in exc.errors(include_input=False, include_url=False)[:10]]
            return JSONResponse({'detail': 'This batch does not have the expected form.', 'errors': errs}, status_code=422)
        return await run_in_threadpool(take, phone, batch)

    def take(phone, batch):
        with database() as db:
            h.age_stop(db, phone['athlete_id'])
        if suspended(batch.connector):
            raise HTTPException(503, 'This connector is switched off for now. Keep the data and try again later.', headers={'Retry-After': '3600'})
        run = gw.run_start(phone['athlete_id'], batch.connector, None, 'phone')
        try:
            got = phones.take(phone, batch)
        except HTTPException as exc:
            gw.run_end(run, 'failed', error=str(exc.detail))
            raise
        except Exception as exc:
            gw.run_end(run, 'failed', error=type(exc).__name__)
            raise
        gw.run_end(run, 'partial' if got.get('refused') else 'ok', {**{k: v for k, v in got.items() if isinstance(v, int)}, 'refused': len(got.get('refused') or [])})
        return got

    @router.delete('/connectors/phone')
    def phone_leave(request: Request):
        phone = phones.of_key(request.headers.get('authorization'))
        return {'unpaired': phones.unpair(phone['athlete_id'], phone['id'])}

    return mv
