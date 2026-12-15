"""Architecture tab (owner 2026-12-13): serves Archify pages of the Atlas for the coach page's iframe. Empty for now:
the owner removed every earlier view on 2026-12-14 and will direct a new presentation.

The diagrams are standalone HTML files made with Archify (github.com/tt-a1i/archify, Apache-2.0) from this code and
kept in neurobuddy-coach/architecture/. They run inline scripts, which SITE_CSP blocks, so this route sends its own
strict policy: nothing may load from anywhere, nothing may be fetched, and only the Atlas page may frame them. The
page puts them in a sandboxed iframe without allow-same-origin, so they cannot read the Atlas page, its cookies or
its storage either. Not public: with the coach-device gate on, these need a coach device like the rest of the page.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse

FOLDER = Path(__file__).resolve().parents[2] / 'architecture'
# Owner 2026-12-14 01:01Z: all Archify views removed; a new presentation will be built step by step with the owner.
DIAGRAMS: dict[str, str] = {'overview': 'overview.html',   # owner 2026-12-14 07:50Z, step 1
                             'wheel': 'wheel.html',         # owner 2026-12-14 15:09Z: pipeline math wheel
                             'security': 'security.html'}   # owner 2026-12-14 15:31Z: security tree
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
       "font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'")


def install(app) -> None:
    @app.get('/architecture/{name}', include_in_schema=False)
    def architecture_diagram(name: str):
        file = DIAGRAMS.get(name)
        if not file or not (FOLDER / file).is_file():
            raise HTTPException(404, 'No such diagram.')
        return FileResponse(FOLDER / file, media_type='text/html; charset=utf-8',
                            headers={'Content-Security-Policy': CSP, 'Cache-Control': 'no-cache'})
