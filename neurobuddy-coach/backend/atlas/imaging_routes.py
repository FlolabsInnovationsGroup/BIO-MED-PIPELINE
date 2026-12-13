"""Imaging tab API (/api/v3/imaging). See imaging.py (maps, scans, viewer) and segmenters.py (free research segmenters)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import re
import shutil
from uuid import uuid4

from fastapi import File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import anatomy, brain_timeline, baseline, imaging, registry, segmenters

UUID = re.compile(r'^[0-9a-fA-F-]{36}$')
MAX_SCAN_BYTES = 512 * 1024 * 1024
ROLES = ('baseline', 'testing', 'record')


class SyntheticBody(BaseModel):
    athlete_id: str = Field(min_length=36, max_length=36)
    kind: str = Field(pattern='^(brain_mri|thigh_ultrasound)$')
    role: str = Field(default='record', pattern='^(baseline|testing|record)$')
    scan_date: str | None = Field(default=None, max_length=10)


class ScanPatch(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=2000)
    role: str | None = Field(default=None, pattern='^(baseline|testing|record)$')
    scan_date: str | None = Field(default=None, max_length=10)
    scale_mm_per_px: float | None = Field(default=None, gt=0, lt=10)
    depth_cm: float | None = Field(default=None, gt=0, lt=40)     # image height in cm -> mm per pixel


class SegmentBody(BaseModel):
    tool: str = Field(min_length=3, max_length=40)
    index: int | None = Field(default=None, ge=0)                  # 2D tools: which frame


DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def install(router, ctx):
    """ctx: database, LOCK, must, now, root, latest_reports(db, athlete_id) -> [report with 'evidence']."""
    database, LOCK, must, now = ctx.database, ctx.LOCK, ctx.must, ctx.now
    ROOT = (ctx.root / 'imaging').resolve()
    ROOT.mkdir(parents=True, exist_ok=True)
    segmenters.MODEL_DIR = (ctx.root / 'models').resolve()
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='atlas-imaging')   # one model at a time: RAM
    with LOCK, database() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS imaging_scans (
          id TEXT PRIMARY KEY, athlete_id TEXT NOT NULL, team_id TEXT NOT NULL,   -- rows go with the athlete (purge)
          region TEXT NOT NULL, modality TEXT NOT NULL, pipeline_id TEXT, role TEXT NOT NULL DEFAULT 'record',
          scan_date TEXT, label TEXT NOT NULL, note TEXT, meta TEXT NOT NULL, scale_mm_per_px REAL,
          synthetic INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_imaging_scans_athlete ON imaging_scans(athlete_id);
        CREATE TABLE IF NOT EXISTS imaging_segmentations (
          id TEXT PRIMARY KEY, scan_id TEXT NOT NULL, athlete_id TEXT NOT NULL, tool TEXT NOT NULL, status TEXT NOT NULL,
          frame INTEGER, error TEXT, result TEXT, created_at TEXT NOT NULL, finished_at TEXT);
        ''')
        db.execute("UPDATE imaging_segmentations SET status='failed', error='The server restarted during the run.' "
                   "WHERE status IN ('queued','running')")

    def scan_dir(scan_id):
        p = (ROOT / scan_id).resolve()
        if not UUID.fullmatch(scan_id or '') or not p.is_relative_to(ROOT):
            raise HTTPException(404, 'Scan not found.')
        return p

    def scan_out(row):
        d = dict(row)
        d['meta'] = json.loads(d['meta'])
        d['region_name'] = imaging.SCAN_REGIONS.get(d['region'], d['region'])
        d['modality_name'] = imaging.MODALITIES.get(d['modality'], d['modality'])
        d['synthetic'] = bool(d['synthetic'])
        return d

    def seg_out(row):
        d = dict(row)
        d['result'] = json.loads(d['result']) if d.get('result') else None
        d['tool_name'] = segmenters.TOOLS.get(d['tool'], {}).get('name', d['tool'])
        return d

    def latest_segs(db, athlete_id):
        rows = [seg_out(r) for r in db.execute(
            "SELECT * FROM imaging_segmentations WHERE athlete_id=? AND status='completed' ORDER BY created_at", (athlete_id,))]
        last = {}
        for r in rows:
            last[(r['scan_id'], r['tool'])] = r                      # latest run of each tool on each scan
        return list(last.values())

    def purge(athlete_ids):
        """Called when athletes are deleted: their scans, outlines and files go too."""
        if not athlete_ids:
            return
        with LOCK, database() as db:
            q = ','.join('?' * len(athlete_ids))
            ids = [r['id'] for r in db.execute(f'SELECT id FROM imaging_scans WHERE athlete_id IN ({q})', athlete_ids)]
            db.execute(f'DELETE FROM imaging_segmentations WHERE athlete_id IN ({q})', athlete_ids)
            db.execute(f'DELETE FROM imaging_scans WHERE athlete_id IN ({q})', athlete_ids)
        for sid in ids:
            shutil.rmtree(scan_dir(sid), ignore_errors=True)

    # ------------------------------------------------------------------ comparison of segmentation measures

    def measures_for(db, athlete_id):
        """Per tool and body part: baseline scans (>= 2) vs the latest testing scan, with the Atlas baseline service."""
        scans = {r['id']: scan_out(r) for r in db.execute('SELECT * FROM imaging_scans WHERE athlete_id=?', (athlete_id,))}
        groups = {}
        for seg in latest_segs(db, athlete_id):
            s = scans.get(seg['scan_id'])
            if not s or not seg['result']:
                continue
            groups.setdefault((seg['tool'], s['region']), []).append((s, seg))
        out = []
        for (tool, region), items in groups.items():
            items.sort(key=lambda x: (x[0]['scan_date'] or x[0]['created_at'][:10], x[0]['created_at']))
            base = [x for x in items if x[0]['role'] == 'baseline']
            tests = [x for x in items if x[0]['role'] == 'testing']
            test = tests[-1] if tests else None
            rows = []
            labels = {}
            for s, seg in items:
                for m in seg['result']['measures']:
                    if not m.get('detail'):
                        labels.setdefault(m['metric_id'], (m['label'], m['unit']))
            for mid, (label, unit) in labels.items():
                cfg = baseline.MetricConfig(metric_id=mid, label=label, unit=unit)
                val = lambda x: next((m['value'] for m in x[1]['result']['measures'] if m['metric_id'] == mid), None)
                hist = [(s['id'], val((s, seg)), 'valid') for s, seg in base]
                snap = baseline.fit(cfg, hist)
                series = [{'scan_id': s['id'], 'date': s['scan_date'] or s['created_at'][:10], 'role': s['role'],
                           'label': s['label'], 'value': val((s, seg))} for s, seg in items]
                row = {**baseline.compare(cfg, val(test) if test else None, 'valid', snap), 'series': series,
                       'test_scan_id': test[0]['id'] if test else None, 'date': (test[0]['scan_date'] if test else None),
                       'synthetic': any(s['synthetic'] for s, _ in items), 'pipeline_id': 'IMG', 'module_id': tool}
                if not test:
                    row['flag'] = 'descriptive' if not base else row['flag']
                    last_s, last_seg = items[-1]
                    row['value'] = val((last_s, last_seg))
                    row['date'] = last_s['scan_date']
                rows.append(row)
            out.append({'tool': tool, 'tool_name': segmenters.TOOLS.get(tool, {}).get('name', tool), 'region': region,
                        'region_name': imaging.SCAN_REGIONS.get(region, region), 'baselines': len(base),
                        'test_scan_id': test[0]['id'] if test else None, 'rows': rows,
                        'state': ('compared' if test and len(base) >= baseline.MIN_BASELINE_SESSIONS else
                                  'needs baselines' if len(base) < baseline.MIN_BASELINE_SESSIONS else 'needs a testing scan')})
        return out

    # ------------------------------------------------------------------ routes

    @router.get('/imaging/options')
    def imaging_options():
        tools = []
        for tid, t in segmenters.TOOLS.items():
            ok, why = segmenters.installed(tid)
            tools.append({'id': tid, **t, 'installed': ok, 'reason': why})
        return {'regions': imaging.SCAN_REGIONS, 'modalities': imaging.MODALITIES, 'map_regions': imaging.REGIONS,
                'pipelines': [{'id': p, 'name': registry.pipeline(p)['name']} for p in imaging.SCAN_PIPELINES],
                'tools': tools, 'not_diagnostic': imaging.NOT_DIAGNOSTIC, 'research_only': segmenters.RESEARCH_ONLY}

    @router.get('/imaging/athletes/{athlete_id}/map')
    def imaging_map(athlete_id: str):
        with database() as db:
            a = must(db, 'athletes', athlete_id, 'Athlete')
            t = must(db, 'teams', a['team_id'], 'Team')
            reports = ctx.latest_reports(db, athlete_id)
            scans = [scan_out(r) for r in db.execute('SELECT * FROM imaging_scans WHERE athlete_id=? ORDER BY scan_date, created_at', (athlete_id,))]
            comps = measures_for(db, athlete_id)
        eeg = [r for r in reports if r.get('pipeline_id') == 'P02' and r.get('module_id') == 'eeg']
        keep = next((r for r in eeg if r.get('role') == 'comparison'), eeg[0] if eeg else None)
        # flat head map: one EEG report as before (tests are never mixed on it); the 3D brains show each test
        m = imaging.build_map(a, t, [r for r in reports if r not in eeg or r is keep])
        regions = {r['id']: r for r in m['regions']}
        for c in comps:                       # segmentation measures sit on the body part they were measured in
            reg = imaging.SCAN_TO_MAP.get(c['region'], 'other')
            for row in c['rows']:
                out = imaging._row_out(row, {'report_id': None, 'title': c['tool_name'], 'pipeline_id': 'IMG', 'module_id': c['tool']},
                                       (reg,), 'Imaging measures (research only)')
                regions[reg]['rows'].append(out)
        for reg in regions.values():
            reg['status'] = max((r['status'] for r in reg['rows']), key=imaging.STATUS_RANK.get, default='none')
            reg['counts'] = {s: sum(1 for r in reg['rows'] if r['status'] == s) for s in ('outside', 'within', 'descriptive')}
            reg['scans'] = [s['id'] for s in scans if imaging.SCAN_TO_MAP.get(s['region']) == reg['id']]
        m['scans'] = scans
        m['imaging_measures'] = comps
        m['anatomy'] = anatomy.brains(reports, comps)
        return m

    # ------------------------------------------------------------------ 3D anatomy (BodyParts3D, CC BY 4.0)

    @router.get('/imaging/anatomy')
    def anatomy_status(start: bool = True):
        return anatomy.ensure_started() if start else anatomy.status()

    @router.get('/imaging/anatomy/{scene}')
    def anatomy_scene(scene: str):
        if scene not in anatomy.SCENES:
            raise HTTPException(404, 'Unknown scene.')
        jp, _ = anatomy.scene_paths(scene)
        if not jp.is_file():
            raise HTTPException(409, anatomy.status().get('error') or 'The 3D anatomy is still being prepared.')
        return json.loads(jp.read_text(encoding='utf-8'))

    @router.get('/imaging/brain-timeline/{report_id}')
    def brain_timeline_route(report_id: str, start: bool = True):
        """Brain activity over the course of one EEG test's testing recording (window by window vs the baselines)."""
        if len(report_id) > 120:
            raise HTTPException(404, 'EEG comparison not found.')
        src = ctx.eeg_source(report_id)
        return brain_timeline.get(report_id, src['job_dir'], src['task'], src['test_report'], src['base_reports'],
                                  src['candidates'], start=start)

    @router.get('/imaging/anatomy/{scene}/mesh')
    def anatomy_mesh(scene: str):
        if scene not in anatomy.SCENES:
            raise HTTPException(404, 'Unknown scene.')
        _, bp = anatomy.scene_paths(scene)
        if not bp.is_file():
            raise HTTPException(409, 'The 3D anatomy is still being prepared.')
        return Response(bp.read_bytes(), media_type='application/octet-stream',
                        headers={'Content-Encoding': 'gzip', 'Cache-Control': 'public, max-age=86400'})

    @router.get('/imaging/scans')
    def list_scans(athlete_id: str = Query(min_length=36, max_length=36)):
        with database() as db:
            scans = [scan_out(r) for r in db.execute('SELECT * FROM imaging_scans WHERE athlete_id=? ORDER BY scan_date DESC, created_at DESC', (athlete_id,))]
            segs = [seg_out(r) for r in db.execute('SELECT * FROM imaging_segmentations WHERE athlete_id=? ORDER BY created_at DESC', (athlete_id,))]
        for s in scans:
            s['segmentations'] = [g for g in segs if g['scan_id'] == s['id']]
        return {'scans': scans}

    def _insert(db, athlete, loaded, *, region, modality, pipeline_id, role, scan_date, label, note, synthetic):
        sid = str(uuid4())
        meta = loaded['meta']
        imaging.save(scan_dir(sid), loaded)
        db.execute('INSERT INTO imaging_scans(id,athlete_id,team_id,region,modality,pipeline_id,role,scan_date,label,note,meta,'
                   'scale_mm_per_px,synthetic,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (sid, athlete['id'], athlete['team_id'], region, modality, pipeline_id, role, scan_date, label, note,
                    json.dumps(meta), None, 1 if synthetic else 0, now()))
        return scan_out(db.execute('SELECT * FROM imaging_scans WHERE id=?', (sid,)).fetchone())

    @router.post('/imaging/scans', status_code=201)
    async def upload_scan(athlete_id: str = Form(min_length=36, max_length=36), region: str = Form(...),
                          modality: str = Form(''), pipeline_id: str = Form(''), role: str = Form('record'),
                          scan_date: str = Form(''), label: str = Form('', max_length=120), note: str = Form('', max_length=2000),
                          files: list[UploadFile] = File(...)):
        if region not in imaging.SCAN_REGIONS:
            raise HTTPException(422, 'Choose the body part of the scan.')
        if role not in ROLES:
            raise HTTPException(422, 'Unknown role.')
        if pipeline_id and pipeline_id not in imaging.SCAN_PIPELINES:
            raise HTTPException(422, 'Unknown pipeline.')
        if scan_date and not DATE.fullmatch(scan_date):
            raise HTTPException(422, 'Scan date must be YYYY-MM-DD.')
        payload, total = [], 0
        for f in files:
            data = await f.read()
            total += len(data)
            if total > MAX_SCAN_BYTES:
                raise HTTPException(413, f'The upload is larger than {MAX_SCAN_BYTES // (1024 * 1024)} MB.')
            payload.append((f.filename or 'scan', data))
        try:
            loaded = imaging.load_upload(payload)
        except imaging.ScanError as exc:
            raise HTTPException(422, str(exc)) from exc
        meta = loaded['meta']
        mod = modality if modality in imaging.MODALITIES else (meta.get('dicom_modality') or '')
        if mod not in imaging.MODALITIES:
            raise HTTPException(422, 'Choose the kind of scan (MRI, CT, ultrasound, DEXA, X-ray).')
        with LOCK, database() as db:
            a = must(db, 'athletes', athlete_id, 'Athlete')
            name = label.strip() or f'{imaging.MODALITIES[mod]} {imaging.SCAN_REGIONS[region].lower()}'
            return _insert(db, a, loaded, region=region, modality=mod, pipeline_id=pipeline_id or None, role=role,
                           scan_date=scan_date or meta.get('acquired') or now()[:10], label=name, note=note or None, synthetic=False)

    @router.post('/imaging/scans/synthetic', status_code=201)
    def synthetic_scan(body: SyntheticBody):
        loaded = imaging.synthetic_scan(body.kind)
        region, mod, pid, name = {'brain_mri': ('brain', 'MRI', 'P02', 'SYNTHETIC brain MRI phantom'),
                                  'thigh_ultrasound': ('thigh_right', 'US', 'P04', 'SYNTHETIC thigh ultrasound phantom')}[body.kind]
        if body.scan_date and not DATE.fullmatch(body.scan_date):
            raise HTTPException(422, 'Scan date must be YYYY-MM-DD.')
        with LOCK, database() as db:
            a = must(db, 'athletes', body.athlete_id, 'Athlete')
            return _insert(db, a, loaded, region=region, modality=mod, pipeline_id=pid, role=body.role,
                           scan_date=body.scan_date or now()[:10], label=name, note='SYNTHETIC: not a real person.', synthetic=True)

    @router.get('/imaging/scans/{scan_id}')
    def get_scan(scan_id: str):
        with database() as db:
            s = scan_out(must(db, 'imaging_scans', scan_id, 'Scan'))
            s['segmentations'] = [seg_out(r) for r in db.execute('SELECT * FROM imaging_segmentations WHERE scan_id=? ORDER BY created_at DESC', (scan_id,))]
        tools = []
        for tid in segmenters.TOOLS:
            why = segmenters.fits(tid, s, s['meta'])
            if why and 'needs a' in why and s['modality'] not in segmenters.TOOLS[tid]['modalities']:
                continue                       # list only the tools for this kind of scan
            ok, missing = segmenters.installed(tid)
            tools.append({'id': tid, 'name': segmenters.TOOLS[tid]['name'], 'ready': ok and not why, 'reason': why or missing})
        s['tools'] = tools
        s['scale_mm_per_px_used'] = segmenters.scan_scale(s, s['meta'])
        return s

    @router.post('/imaging/scans/{scan_id}')
    def patch_scan(scan_id: str, body: ScanPatch):
        if body.scan_date and not DATE.fullmatch(body.scan_date):
            raise HTTPException(422, 'Scan date must be YYYY-MM-DD.')
        with LOCK, database() as db:
            s = scan_out(must(db, 'imaging_scans', scan_id, 'Scan'))
            scale = body.scale_mm_per_px
            if body.depth_cm:
                scale = body.depth_cm * 10.0 / s['meta']['shape'][1]      # image height in pixels
            for col, val in (('label', body.label), ('note', body.note), ('role', body.role), ('scan_date', body.scan_date),
                             ('scale_mm_per_px', scale)):
                if val is not None:
                    db.execute(f'UPDATE imaging_scans SET {col}=? WHERE id=?', (val, scan_id))
        return get_scan(scan_id)

    @router.delete('/imaging/scans/{scan_id}')
    def delete_scan(scan_id: str):
        with LOCK, database() as db:
            must(db, 'imaging_scans', scan_id, 'Scan')
            if db.execute("SELECT 1 FROM imaging_segmentations WHERE scan_id=? AND status IN ('queued','running')", (scan_id,)).fetchone():
                raise HTTPException(409, 'Wait until the outline being made for this scan finishes.')
            db.execute('DELETE FROM imaging_segmentations WHERE scan_id=?', (scan_id,))
            db.execute('DELETE FROM imaging_scans WHERE id=?', (scan_id,))
        shutil.rmtree(scan_dir(scan_id), ignore_errors=True)
        return {'deleted': True}

    @router.get('/imaging/scans/{scan_id}/slice')
    def scan_slice(scan_id: str, axis: str = 'axial', index: int | None = Query(default=None, ge=0),
                   wc: float | None = None, ww: float | None = None, seg: str | None = None, size: int = Query(default=768, ge=64, le=2048)):
        folder = scan_dir(scan_id)
        with database() as db:
            must(db, 'imaging_scans', scan_id, 'Scan')
            srow = db.execute('SELECT * FROM imaging_segmentations WHERE id=? AND scan_id=?', (seg, scan_id)).fetchone() if seg else None
        try:
            vol, meta = imaging.open_volume(folder)
            labels, lslice = None, None
            if srow and srow['status'] == 'completed' and (folder / f'seg_{srow["id"]}.npy').is_file():
                import numpy as np
                labels = np.load(folder / f'seg_{srow["id"]}.npy', mmap_mode='r', allow_pickle=False)
                if srow['tool'] != 'synthseg':       # 2D tools: one outlined frame
                    lslice = srow['frame'] or 0
            png, info = imaging.slice_png(vol, meta, axis, index, wc, ww, size, labels=labels, label_slice=lslice)
        except imaging.ScanError as exc:
            raise HTTPException(422, str(exc)) from exc
        headers = {'X-Slice-Index': str(info['index']), 'X-Slice-Count': str(info['count']), 'Cache-Control': 'no-store',
                   'X-Slice-Labels': json.dumps(info['labels'] or {}), 'X-Outlined': json.dumps(info['outlined'])}
        if info['center'] is not None:
            headers['X-Window'] = f'{info["center"]:.4g},{info["width"]:.4g}'
        return Response(png, media_type='image/png', headers=headers)

    # ------------------------------------------------------------------ segmentation runs

    def _run(seg_id, scan, tool, frame):
        folder = scan_dir(scan['id'])
        with LOCK, database() as db:
            db.execute("UPDATE imaging_segmentations SET status='running' WHERE id=?", (seg_id,))
        try:
            import numpy as np
            vol, meta = imaging.open_volume(folder)
            if tool == 'synthseg':
                res = segmenters.run_synthseg(vol, meta)
                np.save(folder / f'seg_{seg_id}.npy', res['labels'], allow_pickle=False)
                result = {'measures': res['measures'], 'names': res['names']}
            else:
                key = tool.split('_', 1)[1]
                img = np.asarray(vol[frame or 0])
                if meta.get('rgb') is False and img.dtype != np.uint8:
                    c, w = meta['auto_window']
                    img = np.clip((img.astype(np.float32) - (c - w / 2)) / w * 255.0, 0, 255)
                res = segmenters.run_deepacsa(key, img, segmenters.scan_scale(scan, meta))
                np.save(folder / f'seg_{seg_id}.npy', res['mask'][None].astype(np.uint8), allow_pickle=False)
                result = {'measures': res['measures'], 'names': {1: segmenters.DEEPACSA[key][0]},
                          'scale_mm_per_px': segmenters.scan_scale(scan, meta)}
            result.update(note=segmenters.RESEARCH_ONLY, tool=segmenters.TOOLS[tool]['name'],
                          reference=segmenters.TOOLS[tool]['reference'], licence=segmenters.TOOLS[tool]['licence'])
            with LOCK, database() as db:
                db.execute("UPDATE imaging_segmentations SET status='completed', result=?, finished_at=? WHERE id=?",
                           (json.dumps(result), now(), seg_id))
        except Exception as exc:   # report any model failure as a failed run, never as a result
            msg = str(exc) if isinstance(exc, (segmenters.SegmentError, imaging.ScanError)) else f'{type(exc).__name__}: {exc}'
            with LOCK, database() as db:
                db.execute("UPDATE imaging_segmentations SET status='failed', error=?, finished_at=? WHERE id=?",
                           (msg[:800], now(), seg_id))

    @router.post('/imaging/scans/{scan_id}/segment', status_code=202)
    def segment(scan_id: str, body: SegmentBody):
        if body.tool not in segmenters.TOOLS:
            raise HTTPException(422, 'Unknown tool.')
        with database() as db:
            s = scan_out(must(db, 'imaging_scans', scan_id, 'Scan'))
        why = segmenters.fits(body.tool, s, s['meta'])
        if why:
            raise HTTPException(422, why)
        ok, missing = segmenters.installed(body.tool)
        if not ok:
            raise HTTPException(503, missing)
        frame = min(body.index or 0, s['meta']['shape'][0] - 1) if not segmenters.TOOLS[body.tool].get('needs_3d') else None
        seg_id = str(uuid4())
        with LOCK, database() as db:
            if db.execute("SELECT 1 FROM imaging_segmentations WHERE scan_id=? AND status IN ('queued','running')", (scan_id,)).fetchone():
                raise HTTPException(409, 'An outline is already being made for this scan.')
            db.execute('INSERT INTO imaging_segmentations(id,scan_id,athlete_id,tool,status,frame,created_at) VALUES(?,?,?,?,?,?,?)',
                       (seg_id, scan_id, s['athlete_id'], body.tool, 'queued', frame, now()))
        worker.submit(_run, seg_id, s, body.tool, frame)
        return {'id': seg_id, 'status': 'queued'}

    @router.get('/imaging/segmentations/{seg_id}')
    def get_segmentation(seg_id: str):
        with database() as db:
            return seg_out(must(db, 'imaging_segmentations', seg_id, 'Outline'))

    @router.delete('/imaging/segmentations/{seg_id}')
    def delete_segmentation(seg_id: str):
        with LOCK, database() as db:
            g = must(db, 'imaging_segmentations', seg_id, 'Outline')
            if g['status'] in ('queued', 'running'):
                raise HTTPException(409, 'This outline is still being made.')
            db.execute('DELETE FROM imaging_segmentations WHERE id=?', (seg_id,))
        (scan_dir(g['scan_id']) / f'seg_{seg_id}.npy').unlink(missing_ok=True)
        return {'deleted': True}

    @router.get('/imaging/athletes/{athlete_id}/measures')
    def imaging_measures(athlete_id: str):
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            return {'groups': measures_for(db, athlete_id), 'note': segmenters.RESEARCH_ONLY}

    return purge
