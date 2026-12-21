"""Digital twin API for the 3D Analysis Buddy (owner 2026-12-21 21:11Z). Purely additive: nothing is installed unless
ATLAS_TWIN=1, so with the switch off every route below answers 404 and the 3D Analysis Buddy is unchanged. What the
answers mean: twin.py."""
from __future__ import annotations

import logging

from fastapi import HTTPException

from . import anat, twin

log = logging.getLogger(__name__)


def install(router, ctx) -> bool:
    """ctx: database, must, shelf_dir(shelf_id) -> Path, shelf_files(db, shelf_id) -> [{name, ...}].
    Returns True when the routes were installed."""
    if not twin.enabled():
        return False
    database, must = ctx.database, ctx.must

    def recordings(db, athlete_id):
        rows = db.execute('SELECT * FROM atlas_shelves WHERE athlete_id=? ORDER BY measurement_date, created_at', (athlete_id,)).fetchall()
        out = []
        for r in rows:
            r = dict(r)
            if (r['pipeline_id'], r['module_id']) not in twin.MODULES:
                continue
            names = [f['name'] for f in ctx.shelf_files(db, r['id'])]
            folder = ctx.shelf_dir(r['id'])
            sport = twin.sport_of(r['pipeline_id'], r['module_id'], folder, names)
            if not sport:
                continue
            track, why = twin.find_track(folder, names)
            out.append({'shelf_id': r['id'], 'pipeline_id': r['pipeline_id'], 'module_id': r['module_id'], 'sport': sport,
                        'sport_label': twin.SPORT_LABEL[sport], 'role': r['role'], 'protocol': r['protocol'], 'label': r['label'],
                        'date': r['measurement_date'], 'ready': track is not None, 'why': why,
                        'source': (track or {}).get('form') if track else None,
                        'synthetic': str(((track or {}).get('meta') or {}).get('synthetic', '')).lower() == 'true'})
        return out

    @router.get('/twin/status')
    def twin_status():
        return {'enabled': True, 'engine_version': twin.ENGINE_VERSION, 'ct_scan_setting': anat.enabled()}

    @router.get('/twin/rig')
    def twin_rig():
        return twin.rig()

    @router.get('/twin/athletes/{athlete_id}')
    def twin_athlete(athlete_id: str):
        with database() as db:
            a = dict(must(db, 'athletes', athlete_id, 'Athlete'))
            recs = recordings(db, athlete_id)
            ct = []
            if anat.enabled():
                ct = [dict(r)['id'] for r in db.execute(
                    "SELECT id FROM atlas_shelves WHERE athlete_id=? AND pipeline_id='P07' AND module_id='ct_scan'", (athlete_id,)).fetchall()]
        return {'athlete': {'id': a['id'], 'name': a.get('name')}, 'recordings': recs,
                'settings': {
                    'regular': {'available': True, 'note': 'The 3D Analysis Buddy body (Human Atlas reference body).'},
                    'ct_scan': {'available': False, 'scans': len(ct),
                                'note': ('Moving the athlete\'s own CT bones is planned (phase 3 of the plan) and not built yet; '
                                         'the Regular Model is shown.') if ct else
                                        'No CT scan for this athlete: the Regular Model is shown.'}},
                'prediction': {'available': False,
                               'note': 'Not available yet. The twin replays what was measured (owner choice B: mirror now, '
                                       'predictive later, only after its own validation).'}}

    @router.get('/twin/shelves/{shelf_id}/motion')
    def twin_motion(shelf_id: str):
        with database() as db:
            r = dict(must(db, 'atlas_shelves', shelf_id, 'Shelf'))
            names = [f['name'] for f in ctx.shelf_files(db, shelf_id)]
        if (r['pipeline_id'], r['module_id']) not in twin.MODULES:
            raise HTTPException(404, 'This shelf has no movement to replay.')
        folder = ctx.shelf_dir(shelf_id)
        sport = twin.sport_of(r['pipeline_id'], r['module_id'], folder, names)
        if not sport:
            raise HTTPException(404, 'No movement model for this sport.')
        track, why = twin.find_track(folder, names)
        if track is None:
            raise HTTPException(409, why)
        try:
            m = twin.motion(track, sport)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {**m, 'shelf_id': shelf_id, 'role': r['role'], 'protocol': r['protocol'], 'label': r['label'],
                'date': r['measurement_date'], 'pipeline_id': r['pipeline_id']}

    log.info('Digital twin routes installed (ATLAS_TWIN=1).')
    return True
