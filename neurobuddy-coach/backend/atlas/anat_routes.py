"""ANAT-002 / ANAT-004 API for the 3D Analysis Buddy (owner 2026-12-19 21:37Z "add the code to the atlas"). Purely
additive: nothing is installed unless ATLAS_ANAT004=1, so with the switch off every route below answers 404 and the
existing 3D Body routes (brain3d_routes.py) are untouched. See anat.py for what each answer means."""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import adapters, anat, body_map, ct_scan, human_atlas, registry


class SignoffBody(BaseModel):
    reviewer: str = Field(min_length=2, max_length=120)
    role: str = Field(default='Radiologist', max_length=80)
    decision: str = Field(pattern='^(agree|corrections_needed|not_reviewable)$')
    note: str = Field(default='', max_length=2000)


SIGNOFF_TEXT = {'agree': 'Reviewed: the outlines and numbers agree with the scan.',
                'corrections_needed': 'Reviewed: corrections are needed; do not use these results.',
                'not_reviewable': 'Reviewed: the scan could not be judged.'}


def activate_ct(on: bool) -> None:
    """The CT import (P07 ct_scan) exists only while the switch is on: registry entry + adapter."""
    mods = registry.pipeline('P07')['modules']
    present = next((m for m in mods if m['id'] == 'ct_scan'), None)
    if on and not present:
        mods.append(registry._m('ct_scan', 'CT body scan (research only)', registry.IMPLEMENTED, engine='atlas.ct_scan'))
        adapters.register(ct_scan.ADAPTER)
    elif not on and present:
        mods.remove(present)
        adapters.ADAPTERS.pop(('P07', 'ct_scan'), None)


def install(router, ctx) -> bool:
    """ctx: database, must, body_reports(db, athlete_id) -> [report with 'evidence'], root (the Atlas data folder).
    Returns True when the routes were installed."""
    if not anat.enabled():
        activate_ct(False)
        return False
    activate_ct(True)
    database, must = ctx.database, ctx.must
    shelves_dir = ctx.root / 'shelves'
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS atlas_ct_signoff (
            id TEXT PRIMARY KEY, shelf_id TEXT NOT NULL, athlete_id TEXT NOT NULL, reviewer TEXT NOT NULL, role TEXT NOT NULL,
            decision TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL)""")

    def latest_scan(db, athlete_id):
        rows = db.execute("SELECT id, measurement_date, created_at, protocol, label FROM atlas_shelves WHERE athlete_id=? "
                          "AND pipeline_id='P07' AND module_id='ct_scan' ORDER BY COALESCE(measurement_date, created_at) DESC, "
                          "created_at DESC", (athlete_id,)).fetchall()
        for r in rows:
            f = shelves_dir / r['id'] / ct_scan.SHAPES_FILE
            if f.is_file():
                return dict(r), f
        return None, None

    def signoffs(db, shelf_id):
        return [dict(r) | {'text': SIGNOFF_TEXT[r['decision']]} for r in db.execute(
            'SELECT reviewer, role, decision, note, created_at FROM atlas_ct_signoff WHERE shelf_id=? ORDER BY created_at DESC',
            (shelf_id,))]

    @router.get('/body3d/anat/status')
    def anat_status():
        return {'enabled': True, 'states': anat.STATES, 'min_baselines': anat.MIN_BASELINES,
                'label_map_version': anat.label_map()['version'], 'sensor_catalogue': anat.sensors()['status']}

    @router.get('/body3d/athletes/{athlete_id}/scan')
    def anat_scan(athlete_id: str):
        """The athlete's own body from their newest CT scan (owner 2026-12-20: "the CT scans are used to make an athlete
        body and if not the original one is used"), or 'none' and the reference body."""
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            shelf, f = latest_scan(db, athlete_id)
            signed = signoffs(db, shelf['id']) if shelf else []
        if not shelf:
            return {'athlete_id': athlete_id, 'status': 'none', 'text': anat.NO_SCAN}
        doc = json.loads(gzip.decompress(f.read_bytes()))
        return {'athlete_id': athlete_id, 'status': 'scan', 'shelf_id': shelf['id'], 'label': shelf['label'],
                'date': shelf['measurement_date'], 'protocol': doc.get('protocol'), 'contrast': doc.get('contrast'),
                'synthetic': bool(doc.get('synthetic')), 'structures': doc['structures'], 'note': ct_scan.RESEARCH_NOTE,
                'signoff': signed, 'reviewed': bool(signed),
                'shapes_url': f'/api/v3/body3d/athletes/{athlete_id}/scan/shapes'}

    @router.get('/body3d/athletes/{athlete_id}/scan/shapes')
    def anat_scan_shapes(athlete_id: str):
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            shelf, f = latest_scan(db, athlete_id)
        if not shelf:
            raise HTTPException(404, 'No CT scan for this athlete.')
        return Response(f.read_bytes(), media_type='application/json', headers={'Content-Encoding': 'gzip'})

    @router.get('/body3d/ct/scans/{shelf_id}/signoff')
    def anat_signoff_list(shelf_id: str):
        with database() as db:
            must(db, 'atlas_shelves', shelf_id, 'Scan')
            return {'shelf_id': shelf_id, 'signoff': signoffs(db, shelf_id)}

    @router.post('/body3d/ct/scans/{shelf_id}/signoff', status_code=201)
    def anat_signoff(shelf_id: str, body: SignoffBody):
        """A radiologist's review, recorded with the typed name (the app has no logins, owner decision): a record of what
        the reviewer said, not a verified signature."""
        with database() as db:
            sh = must(db, 'atlas_shelves', shelf_id, 'Scan')
            if sh['pipeline_id'] != 'P07' or sh['module_id'] != 'ct_scan':
                raise HTTPException(422, 'Not a CT scan.')
            db.execute('INSERT INTO atlas_ct_signoff VALUES(?,?,?,?,?,?,?,?)', (
                str(uuid4()), shelf_id, sh['athlete_id'], body.reviewer.strip(), body.role.strip() or 'Radiologist',
                body.decision, body.note.strip(), datetime.now(timezone.utc).isoformat(timespec='seconds')))
            return {'shelf_id': shelf_id, 'signoff': signoffs(db, shelf_id)}

    @router.get('/body3d/athletes/{athlete_id}/evidence-states')
    def anat_evidence_states(athlete_id: str):
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            reports = ctx.body_reports(db, athlete_id)
        return {'athlete_id': athlete_id, 'states': anat.STATES,
                'metrics': anat.evidence_states(reports, body_map._metric_key)}

    @router.get('/body3d/sensors/{region}')
    def anat_sensor(region: str):
        if region not in human_atlas.regions():
            raise HTTPException(404, 'Unknown body region')
        return anat.sensor_site(region)

    @router.get('/body3d/ct-benchmark')
    def anat_ct_benchmark():
        return anat.latest_result(ctx.root)

    return True
