"""3D brain API (/api/v3/brain3d) for the Neuro-Buddy EEG workspace's "3D Brain" tab (owner 2026-12-13).
See anatomy.py (BodyParts3D brain, lighting by electrode) and brain_timeline.py (activity over the recording)."""
from __future__ import annotations

import json

from fastapi import HTTPException
from fastapi.responses import Response

from . import anatomy, body_explain, body_map, body_story, brain_timeline, human_atlas, registry


def pipelines_of(reports: list[dict], hidden: set[str]) -> list[dict]:
    """Every pipeline with reports for this athlete, whether its readings are shown, and how many comparisons it has."""
    out: dict[str, dict] = {}
    for r in reports:
        pid = str(r.get('pipeline_id') or '')
        if not pid:
            continue
        p = out.setdefault(pid, {'id': pid, 'name': (registry.pipeline(pid) or {}).get('name') or pid,
                                 'on': pid.upper() not in hidden, 'comparisons': 0, 'reports': 0})
        p['reports'] += 1
        p['comparisons'] += r.get('role') == 'comparison'
    return sorted(out.values(), key=lambda p: p['id'])


def install(router, ctx):
    """ctx: database, must, root, latest_reports(db, athlete_id) -> [report with 'evidence'], eeg_source(report_id),
    report(report_id) -> one report with 'evidence'."""
    database, must = ctx.database, ctx.must
    anatomy.MODEL_DIR = (ctx.root / 'models').resolve()     # same folder as before: a cached brain scene is reused
    human_atlas.MODEL_DIR = anatomy.MODEL_DIR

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

    @router.get('/body3d/athletes/{athlete_id}')
    def body3d_athlete(athlete_id: str, off: str = ''):
        """3D Body tab (owner 2026-12-14): the athlete's results on one reference body, by region, layer and session.
        off: comma-separated pipeline ids whose readings are switched off on the body (owner 2026-12-14 03:53Z)."""
        with database() as db:
            a = must(db, 'athletes', athlete_id, 'Athlete')
            t = must(db, 'teams', a['team_id'], 'Team')
            reports = ctx.body_reports(db, athlete_id)
        hidden = {x.strip().upper() for x in off.split(',') if x.strip()}
        pipelines = pipelines_of(reports, hidden)
        reports = [r for r in reports if str(r.get('pipeline_id') or '').upper() not in hidden]
        eeg = [{'report_id': r['report_id'], 'test': r.get('submodule') or 'unspecified', 'title': r.get('title'),
                'date': str(r.get('measurement_date') or r.get('created_at') or '')[:10],
                'band': anatomy.DEFAULT_STAT.get(r.get('submodule') or 'unspecified', anatomy.DEFAULT_STAT['unspecified'])[0]
                .replace('_relative', '')}
               for r in reports if (r.get('pipeline_id'), r.get('module_id'), r.get('role')) == ('P02', 'eeg', 'comparison')]
        model = human_atlas.region_parts()
        B = body_map.build(reports)
        return {'athlete': {'id': a['id'], 'name': a['name']}, 'team': {'id': t['id'], 'name': t['name']},
                **B, 'story': body_story.story(B), 'eeg': eeg, 'pipelines': pipelines, 'region_parts': model['parts'],
                'model': human_atlas.status(), 'attribution': human_atlas.ATTRIBUTION,
                'not_diagnostic': ('Research and coaching use only. Statistics from the athlete\'s own pipeline reports, '
                                   "drawn on one reference adult body: not the athlete's own anatomy and not a diagnosis. "
                                   'Links mean "flagged together, may be related to", never a cause.')}

    def _site(athlete_id: str, region: str, date: str, off: str, for_ai: bool = False):
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            if for_ai:          # left out of AI, or built on data whose source forbids AI (Withings, Oura): never sent
                ctx.ai_stop(db, athlete_id)
            reports = (ctx.ai_reports if for_ai else ctx.body_reports)(db, athlete_id)
        hidden = sorted({x.strip().upper() for x in off.split(',') if x.strip()})
        reports = [r for r in reports if str(r.get('pipeline_id') or '').upper() not in hidden]
        facts = body_explain.site_facts(body_map.build(reports), region, date or None, hidden)
        if facts is None:
            raise HTTPException(404, 'Unknown body site.')
        return facts

    def _ai_ready() -> bool:
        from backend import ai_analysis
        cfg = ai_analysis.settings()
        return cfg['provider'] == 'anthropic' and bool(cfg['api_key'])

    @router.get('/body3d/athletes/{athlete_id}/site/{region}')
    def body3d_site(athlete_id: str, region: str, date: str = '', off: str = ''):
        """What is happening at one clicked site (owner 2026-12-14 04:30Z): the facts and a plain sentence, no AI."""
        facts = _site(athlete_id, region, date, off)
        return {'facts': facts, 'description': body_explain.describe(facts), 'ai_ready': _ai_ready(),
                'has_data': bool(facts['results'] or facts['related_blood_markers'])}

    @router.post('/body3d/athletes/{athlete_id}/site/{region}/explain')
    def body3d_site_explain(athlete_id: str, region: str, date: str = '', off: str = ''):
        """Claude explains the site's facts in plain English for this part of the body (cached by the facts' hash)."""
        from backend import ai_analysis
        facts = _site(athlete_id, region, date, off, for_ai=True)
        if not (facts['results'] or facts['related_blood_markers']):
            raise HTTPException(409, 'Nothing is recorded at this site, so there is nothing for the AI to explain.')
        if not _ai_ready():
            raise HTTPException(503, 'The AI explanation needs NEUROBUDDY_AI_PROVIDER=anthropic and NEUROBUDDY_AI_API_KEY.')
        cfg = ai_analysis.settings()
        try:
            return body_explain.explain(facts, (ctx.root / 'body3d_explain').resolve(),
                                        model=cfg['model'] or ai_analysis.ANTHROPIC_DEFAULT_MODEL)
        except ai_analysis.AINotConfigured as exc:
            raise HTTPException(503, str(exc)) from exc
        except ai_analysis.AIRequestFailed as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @router.post('/body3d/athletes/{athlete_id}/story/explain')
    def body3d_story_explain(athlete_id: str, off: str = ''):
        """Claude retells what is seen in each body part as time goes on (owner 2026-12-14 06:45Z), from body_story only."""
        from backend import ai_analysis
        with database() as db:
            must(db, 'athletes', athlete_id, 'Athlete')
            ctx.ai_stop(db, athlete_id)
            reports = ctx.ai_reports(db, athlete_id)
        hidden = sorted({x.strip().upper() for x in off.split(',') if x.strip()})
        reports = [r for r in reports if str(r.get('pipeline_id') or '').upper() not in hidden]
        B = body_map.build(reports)
        facts = body_explain.story_facts(B, body_story.story(B), hidden)
        if not any(s['events'] for s in facts['sessions']):
            raise HTTPException(409, 'No changes are recorded over time yet, so there is nothing for the AI to explain.')
        if not _ai_ready():
            raise HTTPException(503, 'The AI explanation needs NEUROBUDDY_AI_PROVIDER=anthropic and NEUROBUDDY_AI_API_KEY.')
        cfg = ai_analysis.settings()
        try:
            return body_explain.explain_story(facts, (ctx.root / 'body3d_explain').resolve(),
                                              model=cfg['model'] or ai_analysis.ANTHROPIC_DEFAULT_MODEL)
        except ai_analysis.AINotConfigured as exc:
            raise HTTPException(503, str(exc)) from exc
        except ai_analysis.AIRequestFailed as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @router.get('/body3d/model')
    def body3d_model_status(start: bool = True):
        """The Human Atlas body (the same model Biomedical Buddy vendors; MIT code, CC BY 4.0 BodyParts3D data)."""
        return human_atlas.ensure_started() if start else human_atlas.status()

    @router.get('/body3d/model/{name}')
    def body3d_model_file(name: str):
        if name not in human_atlas.FILES:
            raise HTTPException(404, 'Unknown model file.')
        p = human_atlas.path(name)
        if not p.is_file() or p.stat().st_size != human_atlas.FILES[name][2]:
            raise HTTPException(409, human_atlas.status().get('error') or 'The 3D body is still downloading.')
        cache = {'Cache-Control': 'public, max-age=604800, immutable'}
        if name.endswith('.gz'):
            return Response(p.read_bytes(), media_type='application/octet-stream',
                            headers={**cache, 'Content-Encoding': 'gzip'})
        return Response(p.read_bytes(), media_type='application/json', headers=cache)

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
