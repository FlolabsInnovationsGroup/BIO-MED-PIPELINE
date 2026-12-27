"""Health Flo API (owner 2026-12-15): /api/v3/health/... The numbers come from the P01 biomarkers pipeline (backend/atlas/
health.py explains how). Also kept here: the athlete's health profile (medical history, typed once and updated) and
health documents (ECG or DXA results as the doctor wrote them: stored and listed, never read or interpreted).
"""
from __future__ import annotations

import hashlib
import json
import re
import os
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from uuid import UUID as _UUID, uuid4

from fastapi import File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import adapters, health, privacy

PROFILE_FIELDS = {   # field -> (label, max characters)
    'birth_year': ('Year of birth', 4), 'sex': ('Sex', 12), 'height_cm': ('Height (cm)', 6),
    'medications': ('Medicines taken regularly', 1500), 'supplements': ('Supplements', 1500),
    'allergies': ('Allergies', 800), 'conditions': ('Past or current illnesses, operations or injuries', 2000),
    'family_heart': ('Family member with heart disease before 50 or sudden death before 50', 12),
    'family_history': ('Other family history', 1500), 'vaccinations': ('Vaccinations', 800),
    'cycle_regular': ('Menstrual cycle regular (if it applies)', 20), 'cycle_missed_3m': ('Missed periods in the last 3 months', 20),
    'cycle_length_days': ('Usual cycle length (days)', 4), 'last_period': ('First day of the last period', 10),
    'notes': ('Anything else the doctor or coach should know', 2000),
}
DOC_KINDS = {'ecg': '12-lead ECG result', 'dxa': 'Bone density (DXA) result', 'letter': 'Doctor\'s letter', 'other': 'Other document'}
DOC_SUFFIXES = ('.pdf', '.png', '.jpg', '.jpeg', '.txt')
MAX_DOC_BYTES = 15 * 1024 * 1024
AUTO_WORKERS = max(1, int(os.environ.get('ATLAS_HEALTH_EXPLAIN_WORKERS', '3')))


class ProfileIn(BaseModel):
    data: dict = Field(default_factory=dict)


class ExplainIn(BaseModel):
    metric_id: str = Field(min_length=3, max_length=160)


def clean_profile(data: dict) -> dict:
    out = {}
    for k, (label, n) in PROFILE_FIELDS.items():
        v = data.get(k)
        if v is None or v == '':
            continue
        v = re.sub(r'[\x00-\x08\x0b-\x1f]', '', str(v)).strip()[:n]
        if k == 'birth_year' and not (re.fullmatch(r'\d{4}', v) and 1900 <= int(v) <= date.today().year - 10):
            raise HTTPException(422, 'Year of birth must be a 4-digit year.')
        if k in ('height_cm', 'cycle_length_days') and not re.fullmatch(r'\d{1,3}(\.\d)?', v):
            raise HTTPException(422, f'{label} must be a number.')
        if k == 'last_period' and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', v):
            raise HTTPException(422, 'The last period date must be YYYY-MM-DD.')
        if k == 'sex' and v not in ('male', 'female', 'not given'):
            raise HTTPException(422, 'Sex must be male, female or not given.')
        if k == 'family_heart' and v not in ('yes', 'no', 'not sure'):
            raise HTTPException(422, 'Family heart history must be yes, no or not sure.')
        out[k] = v
    return out


def install(router, ns):
    """ns: database, must, root, shelf_files, shelf_dir, analyze_generic, body_reports."""
    DOCS = ns.root / 'health_docs'

    def now():
        return datetime.now(timezone.utc).isoformat(timespec='seconds')

    def tables(db):
        db.executescript('''
        CREATE TABLE IF NOT EXISTS atlas_health_profiles (athlete_id TEXT PRIMARY KEY, data TEXT NOT NULL, source TEXT,
          updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS atlas_health_explain (athlete_id TEXT NOT NULL, metric_id TEXT NOT NULL,
          input_hash TEXT NOT NULL, text TEXT NOT NULL, model TEXT, warnings TEXT, created_at TEXT NOT NULL,
          PRIMARY KEY (athlete_id, metric_id, input_hash));
        CREATE TABLE IF NOT EXISTS atlas_health_report_explain (athlete_id TEXT NOT NULL, day TEXT NOT NULL,
          system TEXT NOT NULL, input_hash TEXT NOT NULL, text TEXT NOT NULL, model TEXT, warnings TEXT,
          created_at TEXT NOT NULL, PRIMARY KEY (athlete_id, day, system));
        CREATE TABLE IF NOT EXISTS atlas_health_docs (id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL, kind TEXT NOT NULL,
          label TEXT NOT NULL, doc_date TEXT, name TEXT NOT NULL, sha256 TEXT NOT NULL, size_bytes INTEGER NOT NULL,
          note TEXT, source TEXT NOT NULL, created_at TEXT NOT NULL);
        ''')

    with ns.database() as db:
        tables(db)

    def shelves_of(db, athlete_id):
        ad = adapters.get('P01', 'biomarkers')
        out = []
        rows = db.execute("SELECT * FROM atlas_shelves WHERE athlete_id=? AND pipeline_id='P01' AND module_id='biomarkers' "
                          "AND role IN ('baseline','testing') ORDER BY measurement_date, created_at", (athlete_id,)).fetchall()
        for s in rows:
            s = dict(s)
            if not ns.shelf_files(db, s['id']):
                continue
            item = {'id': s['id'], 'label': s['label'], 'role': s['role'], 'date': s.get('measurement_date')}
            try:
                _, _, res = ns.analyze_generic(db, ad, s['id'], dict(ad.default_params))
                item.update(rows=res['detail']['rows'], meta=res['source'].get('meta') or {}, form=res['source'].get('form', ''))
                for r in item['rows']:
                    r['date'] = r.get('date') or s.get('measurement_date')
            except Exception as exc:    # one unreadable report must not hide the others; it is listed with the reason
                item.update(rows=[], meta={}, error=str(getattr(exc, 'detail', exc))[:300])
            out.append(item)
        return out

    def comparisons_of(db, athlete_id):
        best = {}
        for r in ns.body_reports(db, athlete_id):
            if r.get('pipeline_id') != 'P01' or r.get('module_id') != 'biomarkers' or r.get('role') != 'comparison':
                continue
            for row in r.get('evidence') or []:
                k = row.get('metric_id')
                d = (str(row.get('date') or r.get('measurement_date') or ''), str(r.get('created_at') or ''))
                if k and (k not in best or d >= best[k][0]):
                    best[k] = (d, row)
        return {k: v[1] for k, v in best.items()}

    def profile_of(db, athlete_id):
        row = db.execute('SELECT data, source, updated_at FROM atlas_health_profiles WHERE athlete_id=?', (athlete_id,)).fetchone()
        if not row:
            return {}
        return {'data': json.loads(row['data']), 'source': row['source'], 'updated_at': row['updated_at'],
                'labels': {k: v[0] for k, v in PROFILE_FIELDS.items()}}

    def docs_of(db, athlete_id):
        return [dict(r) for r in db.execute('SELECT id, kind, label, doc_date, name, size_bytes, note, source, created_at '
                                            'FROM atlas_health_docs WHERE athlete_id=? ORDER BY doc_date DESC, created_at DESC',
                                            (athlete_id,))]

    def portal(db, athlete_id):
        return health.build(shelves_of(db, athlete_id), comparisons_of(db, athlete_id), profile_of(db, athlete_id),
                            docs_of(db, athlete_id))

    @router.get('/health/athletes/{athlete_id}')
    def health_athlete(athlete_id: str):
        """Health Flo: every health measure of one athlete over time, the lab range, the athlete's own usual range (P01
        comparison), guideline bands, what is due, the health profile and documents. Not a diagnosis."""
        with ns.database() as db:
            a = ns.must(db, 'athletes', athlete_id, 'Athlete')
            t = ns.must(db, 'teams', a['team_id'], 'Team')
            out = portal(db, athlete_id)
            sex = _sex(out)
            for r in db.execute('SELECT metric_id, input_hash, text FROM atlas_health_explain WHERE athlete_id=?', (athlete_id,)):
                m = out['markers'].get(r['metric_id'])
                if m and r['input_hash'] == health.explain_hash(health.explain_input(m, sex)):
                    m['ai_explanation'] = checked(r['text'], health.explain_input(m, sex))
            reports = report_readings(db, athlete_id, out)
        from .. import ai_analysis
        todo = [('m', mid) for mid, m in out['markers'].items() if not m.get('ai_explanation')]
        todo += [('r', d, sy) for d, sy in health.report_items(out) if f'{d}|{sy}' not in reports]
        state = auto(athlete_id, todo) if todo else (AUTO.get(athlete_id) or {'status': 'none'})
        out['report_explanations'] = reports
        out['report_cells'] = len(health.report_items(out))
        return {'athlete': {'id': a['id'], 'name': a['name']}, 'team': {'id': t['id'], 'name': t['name']}, **out,
                'profile_fields': {k: v[0] for k, v in PROFILE_FIELDS.items()}, 'doc_kinds': DOC_KINDS,
                'ai_configured': ai_analysis.is_configured(), 'ai_auto': state}

    def _sex(out):
        return ((out.get('profile') or {}).get('data') or {}).get('sex', '')

    def checked(text, data):
        """The reading with the numbers check applied as the check is NOW (a stored reading keeps no stale warning)."""
        text = re.sub(r'\n\n_Check: these numbers are not in the results.*?\._\s*$', '', text or '', flags=re.S).rstrip()
        warnings = health.explain_numbers_ok(text, data)
        if warnings:
            text += ('\n\n_Check: these numbers are not in the results and may be the AI\'s own: ' + ', '.join(warnings[:6]) + '._')
        return text

    def explain_one(athlete_id, metric_id, out=None):
        """The AI's plain-English explanation of one result (owner 21:06Z: "the AI part is just a plain english explanation
        of what the blood test or metric could mean"). Cached until the result changes."""
        from .. import ai_analysis
        with ns.database() as db:
            ns.must(db, 'athletes', athlete_id, 'Athlete')
            ns.ai_stop(db, athlete_id)
            out = out or portal(db, athlete_id)
            m = out['markers'].get(metric_id)
            if m is None:
                raise HTTPException(404, 'No such health result for this athlete.')
            data = health.explain_input(m, _sex(out))
            h = health.explain_hash(data)
            row = db.execute('SELECT text, model, warnings FROM atlas_health_explain WHERE athlete_id=? AND metric_id=? AND input_hash=?',
                             (athlete_id, metric_id, h)).fetchone()
        if row:
            return {'metric_id': metric_id, 'explanation': checked(row['text'], data), 'model': row['model'],
                    'warnings': json.loads(row['warnings'] or '[]'), 'cached': True}
        system, messages = health.explain_messages(data)
        try:
            ans = ai_analysis.call_anthropic_json(system, messages, health.EXPLAIN_SCHEMA, max_tokens=4000)
        except ai_analysis.AINotConfigured as exc:
            raise HTTPException(503, 'The AI is not connected on this server, so only the written explanation is shown.') from exc
        except ai_analysis.AIRequestFailed as exc:
            raise HTTPException(getattr(exc, 'status_code', 502), str(exc)) from exc
        text = str(ans['data'].get('explanation') or '').replace('\u2014', ', ').strip()[:3000]
        warnings = health.explain_numbers_ok(text, data)
        text = checked(text, data)
        with ns.database() as db:          # an older reading of this measure (results changed) is replaced
            db.execute('DELETE FROM atlas_health_explain WHERE athlete_id=? AND metric_id=? AND input_hash<>?', (athlete_id, metric_id, h))
            db.execute('INSERT OR REPLACE INTO atlas_health_explain VALUES(?,?,?,?,?,?,?)',
                       (athlete_id, metric_id, h, text, ans.get('model'), json.dumps(warnings), now()))
        return {'metric_id': metric_id, 'explanation': text, 'model': ans.get('model'), 'warnings': warnings, 'cached': False}

    def report_one(athlete_id, day, system, out):
        """The AI's plain-English reading of one lab report (one date) for one body system (owner 22:39Z)."""
        from .. import ai_analysis
        with ns.database() as db:
            ns.ai_stop(db, athlete_id)
        data = health.report_input(out, day, system)
        if data is None:
            raise HTTPException(404, 'No results for this body system on this date.')
        h = health.report_hash(data)
        system_prompt, messages = health.report_messages(data)
        try:
            ans = ai_analysis.call_anthropic_json(system_prompt, messages, health.EXPLAIN_SCHEMA, max_tokens=4000)
        except ai_analysis.AINotConfigured as exc:
            raise HTTPException(503, 'The AI is not connected on this server.') from exc
        except ai_analysis.AIRequestFailed as exc:
            raise HTTPException(getattr(exc, 'status_code', 502), str(exc)) from exc
        text = str(ans['data'].get('explanation') or '').replace('\u2014', ', ').strip()[:3000]
        warnings = health.explain_numbers_ok(text, data)
        with ns.database() as db:
            db.execute('INSERT OR REPLACE INTO atlas_health_report_explain VALUES(?,?,?,?,?,?,?,?)',
                       (athlete_id, day, system, h, text, ans.get('model'), json.dumps(warnings), now()))
        return checked(text, data)

    def report_readings(db, athlete_id, out):
        """{'date|system': text} for every grid cell whose stored reading matches the results as they are now."""
        rows = {(r['day'], r['system']): r for r in db.execute(
            'SELECT day, system, input_hash, text FROM atlas_health_report_explain WHERE athlete_id=?', (athlete_id,))}
        got = {}
        for day, system in health.report_items(out):
            r = rows.get((day, system))
            data = health.report_input(out, day, system) if r else None
            if r and data and r['input_hash'] == health.report_hash(data):
                got[f'{day}|{system}'] = checked(r['text'], data)
        return got

    @router.post('/health/athletes/{athlete_id}/explain')
    def health_explain(athlete_id: str, body: ExplainIn):
        return explain_one(athlete_id, body.metric_id)

    # Owner 2026-12-15 22:04Z: "the in plain words cells should be automatically done for every single metric that is
    # taken". One background writer per athlete fills in every measure that has no explanation for its current results
    # (AUTO_WORKERS calls at a time). Started when Health Flo opens the athlete and after the athlete's automatic AI
    # analysis; a result that changes gets a new explanation the next time. Failures are kept per measure and not
    # retried in the same pass (the next open tries again).
    AUTO: dict[str, dict] = {}
    AUTO_LOCK = threading.Lock()

    def missing_explanations(db, athlete_id, out=None):
        out = out or portal(db, athlete_id)
        sex = _sex(out)
        have = {(r['metric_id'], r['input_hash']) for r in db.execute(
            'SELECT metric_id, input_hash FROM atlas_health_explain WHERE athlete_id=?', (athlete_id,))}
        return [mid for mid, m in out['markers'].items()
                if (mid, health.explain_hash(health.explain_input(m, sex))) not in have]

    def all_missing(db, athlete_id, out):
        """Every measure and every lab report cell without a reading for its current results."""
        todo = [('m', mid) for mid in missing_explanations(db, athlete_id, out)]
        have = report_readings(db, athlete_id, out)
        return todo + [('r', d, sy) for d, sy in health.report_items(out) if f'{d}|{sy}' not in have]

    def auto_run(athlete_id, state):
        try:
            with ns.database() as db:
                out = portal(db, athlete_id)
                todo = all_missing(db, athlete_id, out)
            state.update(total=len(todo), done=0, failed=0)
            def one(item):
                try:
                    if item[0] == 'm':
                        explain_one(athlete_id, item[1], out)
                    else:
                        report_one(athlete_id, item[1], item[2], out)
                    with AUTO_LOCK:
                        state['done'] += 1
                except Exception as exc:          # noqa: BLE001 - kept for the page; the next open retries
                    with AUTO_LOCK:
                        state['failed'] += 1
                    state['error'] = str(getattr(exc, 'detail', exc))[:300]
            with ThreadPoolExecutor(AUTO_WORKERS) as pool:
                list(pool.map(one, todo))
            state['status'] = 'completed'
        except Exception as exc:                  # noqa: BLE001
            state.update(status='failed', error=str(exc)[:300])

    def auto(athlete_id, todo=None):
        """Start the background writer for this athlete unless it runs already or nothing is missing. Returns its state."""
        from .. import ai_analysis
        if not ai_analysis.is_configured():
            return {'status': 'not_configured'}
        with ns.database() as db:
            if privacy.ai_off(db, athlete_id):
                return {'status': 'ai_off', 'error': privacy.AI_OFF}
        with AUTO_LOCK:
            cur = AUTO.get(athlete_id)
            if cur and cur['status'] == 'running':
                return cur
            if todo is None:
                with ns.database() as db:
                    todo = all_missing(db, athlete_id, portal(db, athlete_id))
            if not todo:
                return cur or {'status': 'none'}
            state = AUTO[athlete_id] = {'status': 'running', 'total': len(todo), 'done': 0, 'failed': 0, 'error': None,
                                        'started_at': now()}
        threading.Thread(target=auto_run, args=(athlete_id, state), daemon=True, name='atlas-health-explain').start()
        return state

    ns.auto_explain = auto

    @router.get('/health/athletes/{athlete_id}/explain-status')
    def health_explain_status(athlete_id: str):
        auto = dict(AUTO.get(athlete_id) or {'status': 'none'})    # read first: 'completed' must never come without the last text
        with ns.database() as db:
            ns.must(db, 'athletes', athlete_id, 'Athlete')
            out = portal(db, athlete_id)
            sex = _sex(out)
            current = {mid: health.explain_hash(health.explain_input(m, sex)) for mid, m in out['markers'].items()}
            rows = {r['metric_id']: checked(r['text'], health.explain_input(out['markers'][r['metric_id']], sex)) for r in db.execute(
                'SELECT metric_id, input_hash, text FROM atlas_health_explain WHERE athlete_id=?', (athlete_id,))
                if current.get(r['metric_id']) == r['input_hash']}        # only readings of the results as they are now
            reports = report_readings(db, athlete_id, out)
        return {'auto': auto, 'explanations': rows, 'report_explanations': reports,
                'report_cells': len(health.report_items(out))}

    @router.get('/health/athletes/{athlete_id}/profile')
    def health_profile(athlete_id: str):
        with ns.database() as db:
            ns.must(db, 'athletes', athlete_id, 'Athlete')
            return {**profile_of(db, athlete_id), 'fields': {k: v[0] for k, v in PROFILE_FIELDS.items()}}

    def save_profile(db, athlete_id, data, source):
        clean = clean_profile(data)
        old = db.execute('SELECT data FROM atlas_health_profiles WHERE athlete_id=?', (athlete_id,)).fetchone()
        merged = {**(json.loads(old['data']) if old else {}), **clean}
        db.execute('INSERT OR REPLACE INTO atlas_health_profiles VALUES(?,?,?,?)', (athlete_id, json.dumps(merged), source, now()))
        return merged

    ns.save_profile = save_profile

    @router.put('/health/athletes/{athlete_id}/profile')
    def health_profile_put(athlete_id: str, body: ProfileIn):
        with ns.database() as db:
            ns.must(db, 'athletes', athlete_id, 'Athlete')
            db.execute('DELETE FROM atlas_health_profiles WHERE athlete_id=?', (athlete_id,))
            save_profile(db, athlete_id, body.data, 'coach')
            return profile_of(db, athlete_id)

    def store_doc(db, athlete_id, kind, label, doc_date, note, name, data, source):
        if kind not in DOC_KINDS:
            raise HTTPException(422, 'Unknown document kind.')
        name = re.sub(r'[^A-Za-z0-9._ -]+', '_', name or 'document')[:120]
        if not name.lower().endswith(DOC_SUFFIXES):
            raise HTTPException(422, 'Documents must be PDF, PNG, JPG or TXT.')
        if not data or len(data) > MAX_DOC_BYTES:
            raise HTTPException(413, 'The document is empty or larger than 15 MB.')
        if doc_date and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', doc_date):
            raise HTTPException(422, 'The date must be YYYY-MM-DD.')
        did = str(uuid4())
        folder = DOCS / did
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        db.execute('INSERT INTO atlas_health_docs VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (did, athlete_id, kind, (label or DOC_KINDS[kind])[:120], doc_date or None, name,
                    hashlib.sha256(data).hexdigest(), len(data), (note or '')[:1000], source, now()))
        return did

    ns.store_doc = store_doc

    @router.post('/health/athletes/{athlete_id}/documents', status_code=201)
    async def health_doc_upload(athlete_id: str, kind: str = Form(...), label: str = Form(''), doc_date: str = Form(''),
                                note: str = Form(''), upload: UploadFile = File(...)):
        data = await upload.read(MAX_DOC_BYTES + 1)
        with ns.database() as db:
            ns.must(db, 'athletes', athlete_id, 'Athlete')
            did = store_doc(db, athlete_id, kind, label, doc_date, note, upload.filename, data, 'coach')
        return {'id': did}

    def doc_row(db, doc_id):
        try:
            _UUID(doc_id)
        except ValueError as exc:
            raise HTTPException(404, 'Document not found.') from exc
        row = db.execute('SELECT * FROM atlas_health_docs WHERE id=?', (doc_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Document not found.')
        return dict(row)

    @router.get('/health/documents/{doc_id}/file')
    def health_doc_file(doc_id: str):
        with ns.database() as db:
            d = doc_row(db, doc_id)
        p = (DOCS / doc_id / d['name']).resolve()
        if not p.is_relative_to(DOCS.resolve()) or not p.is_file():
            raise HTTPException(404, 'Document file missing.')
        return FileResponse(p, filename=d['name'])

    @router.delete('/health/documents/{doc_id}', status_code=204)
    def health_doc_delete(doc_id: str):
        with ns.database() as db:
            doc_row(db, doc_id)
            db.execute('DELETE FROM atlas_health_docs WHERE id=?', (doc_id,))
        shutil.rmtree(DOCS / doc_id, ignore_errors=True)

    def purge(db, athlete_ids):
        """Called when athletes are deleted: their profile, explanations and documents go too."""
        if not athlete_ids:
            return
        am = ','.join('?' * len(athlete_ids))
        for r in db.execute(f'SELECT id FROM atlas_health_docs WHERE athlete_id IN ({am})', athlete_ids).fetchall():
            shutil.rmtree(DOCS / r['id'], ignore_errors=True)
        for t in ('atlas_health_docs', 'atlas_health_profiles', 'atlas_health_explain', 'atlas_health_report_explain'):
            db.execute(f'DELETE FROM {t} WHERE athlete_id IN ({am})', athlete_ids)

    def readings(db, athlete_id, out):
        """metric_id -> the stored plain-English reading that matches the results as they are now."""
        sex = _sex(out)
        got = {}
        for r in db.execute('SELECT metric_id, input_hash, text FROM atlas_health_explain WHERE athlete_id=?', (athlete_id,)):
            m = out['markers'].get(r['metric_id'])
            if m and r['input_hash'] == health.explain_hash(health.explain_input(m, sex)):
                got[r['metric_id']] = r['text']
        return got

    ns.readings = readings
    ns.purge = purge
    ns.portal = portal
    ns.profile_of = profile_of
    ns.profile_fields = PROFILE_FIELDS
    return ns
