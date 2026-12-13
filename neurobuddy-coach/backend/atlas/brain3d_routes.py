"""3D brain API (/api/v3/brain3d) for the Neuro-Buddy EEG workspace's "3D Brain" tab (owner 2026-12-13).
See anatomy.py (BodyParts3D brain, lighting by electrode) and brain_timeline.py (activity over the recording)."""
from __future__ import annotations

import json

from fastapi import HTTPException
from fastapi.responses import Response

from . import anatomy, brain_timeline


def install(router, ctx):
    """ctx: database, must, root, latest_reports(db, athlete_id) -> [report with 'evidence'], eeg_source(report_id),
    report(report_id) -> one report with 'evidence'."""
    database, must = ctx.database, ctx.must
    anatomy.MODEL_DIR = (ctx.root / 'models').resolve()     # same folder as before: a cached brain scene is reused

    @router.get('/brain3d/athletes/{athlete_id}')
    def brain3d_athlete(athlete_id: str):
        with database() as db:
            a = must(db, 'athletes', athlete_id, 'Athlete')
            t = must(db, 'teams', a['team_id'], 'Team')
            reports = ctx.latest_reports(db, athlete_id)
        return {'athlete': {'id': a['id'], 'name': a['name']}, 'team': {'id': t['id'], 'name': t['name']},
                'anatomy': anatomy.brains(reports),
                'not_diagnostic': ('Research and coaching use only. Scalp EEG on a reference brain model: not the '
                                   "athlete's own anatomy and not a diagnosis.")}

    @router.get('/brain3d/reports/{report_id}')
    def brain3d_report(report_id: str):
        """The brain of one P02 EEG report, for the report window (owner: the 3D brain belongs in the Neuro-Buddy report)."""
        if len(report_id) > 120:
            raise HTTPException(404, 'Report not found.')
        r = ctx.report(report_id)
        if (r.get('pipeline_id'), r.get('module_id')) != ('P02', 'eeg'):
            raise HTTPException(422, 'The 3D brain is drawn from P02 EEG reports only.')
        return {**anatomy.eeg_brain(r), 'note': anatomy.BRAIN_NOTE}

    @router.get('/brain3d/anatomy')
    def anatomy_status(start: bool = True):
        return anatomy.ensure_started() if start else anatomy.status()

    @router.get('/brain3d/anatomy/{scene}')
    def anatomy_scene(scene: str):
        if scene not in anatomy.SCENES:
            raise HTTPException(404, 'Unknown scene.')
        jp, _ = anatomy.scene_paths(scene)
        if not jp.is_file():
            raise HTTPException(409, anatomy.status().get('error') or 'The 3D brain is still being prepared.')
        return json.loads(jp.read_text(encoding='utf-8'))

    @router.get('/brain3d/anatomy/{scene}/mesh')
    def anatomy_mesh(scene: str):
        if scene not in anatomy.SCENES:
            raise HTTPException(404, 'Unknown scene.')
        _, bp = anatomy.scene_paths(scene)
        if not bp.is_file():
            raise HTTPException(409, 'The 3D brain is still being prepared.')
        return Response(bp.read_bytes(), media_type='application/octet-stream',
                        headers={'Content-Encoding': 'gzip', 'Cache-Control': 'public, max-age=86400'})

    @router.get('/brain3d/timeline/{report_id}')
    def brain_timeline_route(report_id: str, start: bool = True):
        """Brain activity over the course of one EEG test's testing recording (window by window vs the baselines)."""
        if len(report_id) > 120:
            raise HTTPException(404, 'EEG comparison not found.')
        src = ctx.eeg_source(report_id)
        return brain_timeline.get(report_id, src['job_dir'], src['task'], src['test_report'], src['base_reports'],
                                  src['candidates'], start=start)
