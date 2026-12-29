"""Digital twin API for the 3D Analysis Buddy (owner 2026-12-21 21:11Z). Purely additive: nothing is installed unless
ATLAS_TWIN=1, so with the switch off every route below answers 404 and the 3D Analysis Buddy is unchanged. What the
answers mean: twin.py."""
from __future__ import annotations

import logging

from fastapi import HTTPException
from fastapi.responses import FileResponse

from . import anat, gait, twin, twin_bench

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
            m = twin.motion(track, sport, twin.exercise_of(sport, r['protocol'], folder, names))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        bench = twin_bench.benchmarks(track, sport, m)
        bench['rows'] = twin_bench.with_reference(bench['rows'], reference_footage(r, sport, shelf_id))
        vids = sorted(n for n in names if n.lower().endswith(gait.VIDEO_SUFFIXES))
        from_video = bool(vids) and str(track.get('form', '')).startswith('video') and bool((m.get('coords') or {}).get('width'))
        video = {'available': bool(vids), 'name': vids[0] if vids else None,
                 'url': f'/api/v3/twin/shelves/{shelf_id}/video' if vids else None, 'overlay': from_video,
                 'note': ('' if from_video else
                          'The pose track came from a separate pose file, so the tracked pose is not drawn over this video.'
                          if vids else 'No video on this shelf (pose file only): the tracked pose is drawn instead.')}
        return {**m, 'shelf_id': shelf_id, 'role': r['role'], 'protocol': r['protocol'], 'label': r['label'],
                'date': r['measurement_date'], 'pipeline_id': r['pipeline_id'], 'benchmarks': bench, 'video': video}

    def reference_footage(shelf, sport, exclude):
        """Shelves the coach marked as reference footage for the same part and sport (any team), measured the same way."""
        with database() as db:
            rows = [dict(x) for x in db.execute(
                "SELECT s.*, a.name AS athlete_name FROM atlas_shelves s JOIN athletes a ON a.id=s.athlete_id "
                "WHERE s.pipeline_id=? AND s.module_id=? AND s.role='reference' AND s.id<>? ORDER BY s.created_at",
                (shelf['pipeline_id'], shelf['module_id'], exclude))]
            files = {x['id']: [f['name'] for f in ctx.shelf_files(db, x['id'])] for x in rows}
        out = []
        for x in rows:
            folder = ctx.shelf_dir(x['id'])
            if twin.sport_of(x['pipeline_id'], x['module_id'], folder, files[x['id']]) != sport:
                continue
            tr, _why = twin.find_track(folder, files[x['id']])
            if tr is None:
                continue
            try:
                rm = twin.motion(tr, sport)
            except ValueError:
                continue
            out.append({'label': f'{x["athlete_name"]}: {x["label"]}', 'values': twin_bench.benchmarks(tr, sport, rm)['values']})
        return out

    @router.get('/twin/shelves/{shelf_id}/video')
    def twin_video(shelf_id: str):
        with database() as db:
            must(db, 'atlas_shelves', shelf_id, 'Shelf')
            names = [f['name'] for f in ctx.shelf_files(db, shelf_id)]
        vids = sorted(n for n in names if n.lower().endswith(gait.VIDEO_SUFFIXES))
        if not vids:
            raise HTTPException(404, 'No video on this shelf.')
        path = (ctx.shelf_dir(shelf_id) / vids[0]).resolve()
        if not path.is_file() or not path.is_relative_to(ctx.shelf_dir(shelf_id)):
            raise HTTPException(404, 'No video on this shelf.')
        kind = {'.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm',
                '.avi': 'video/x-msvideo'}.get(path.suffix.lower(), 'application/octet-stream')
        return FileResponse(path, media_type=kind, headers={'Cache-Control': 'private, max-age=300'})

    log.info('Digital twin routes installed (ATLAS_TWIN=1).')
    return True
