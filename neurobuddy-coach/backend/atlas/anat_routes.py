"""ANAT-002 / ANAT-004 API for the 3D Analysis Buddy (owner 2026-12-19 21:37Z "add the code to the atlas"). Purely
additive: nothing is installed unless ATLAS_ANAT004=1, so with the switch off every route below answers 404 and the
existing 3D Body routes (brain3d_routes.py) are untouched. See anat.py for what each answer means."""
from __future__ import annotations

from fastapi import HTTPException

from . import anat, body_map, human_atlas


def install(router, ctx) -> bool:
    """ctx: database, must, body_reports(db, athlete_id) -> [report with 'evidence'], root (the Atlas data folder).
    Returns True when the routes were installed."""
    if not anat.enabled():
        return False
    database, must = ctx.database, ctx.must

    @router.get('/body3d/anat/status')
    def anat_status():
        return {'enabled': True, 'states': anat.STATES, 'min_baselines': anat.MIN_BASELINES,
                'label_map_version': anat.label_map()['version'], 'sensor_catalogue': anat.sensors()['status']}

    @router.get('/body3d/athletes/{athlete_id}/scan')
    def anat_scan(athlete_id: str):
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
        return {'athlete_id': athlete_id, 'status': 'none', 'text': anat.NO_SCAN}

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
