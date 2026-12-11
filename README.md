# Bio-Med Pipeline Atlas

The Athletic Performance Intelligence workspace (engineering specification of 04 December 2026, in
`neurobuddy-coach/docs/spec/`). Coaches add teams and athletes, bring in each athlete's data, and get one report per
pipeline plus an AI analysis that explains the deterministic results. The page has three tabs: **Input** (the guided
chat and the athlete's own Atlas link), **Reports** and **AI Analysis**.

| Pipeline | What it covers |
|---|---|
| P01 Physiological | HRV, VO2 max, lactate, heart-rate recovery, blood biomarkers |
| P02 Neural & cognitive | The Neuro-Buddy EEG engine (v0.7.1) with its Dataset Library, Analysis and Advanced Analysis views |
| P03 Biomechanical | Running gait from video, pose CSV or lab data |
| P04 Endurance and performance | Strength, sprints, endurance tests |
| P05 Recovery and readiness | Sleep (incl. PSG), wellness, soreness, blood markers from lab PDFs |
| P06 Psychological & behavioral | Emailed mood, motivation and stress check-ins |
| P07 Nutrition & metabolic | Body weight, body fat, daily food intake |
| P08 Environment & context | Weather at the session, heat, travel and jet lag |
| P09 Injury prevention | Screening, lab results, resting EEG |
| P11 Competition | Results and competition video |

Every pipeline compares the newest test with the athlete's own baselines. The exact status of each part
(implemented, fixture-only, blocked, deferred) is in `neurobuddy-coach/docs/ATLAS_STATUS.md`. Agent rules are in
`CLAUDE.md`. Teams and athletes are shared by every pipeline. The Atlas API is under `/api/v3`; the EEG engine keeps
its `/api/v2` routes. Node.js is not needed.

## Mac / Linux / VS Code
Prerequisites: Python 3.11 or 3.12 recommended (3.10+ works), and internet access for the first dependency install. From the repository root run:

```sh
bash start.command
```

The script creates `neurobuddy-coach/.venv`, installs the dependencies, starts the backend, waits until it is ready, and opens http://127.0.0.1:8765/#atlas (the Pipeline Atlas) in your browser. Keep the terminal open. Ctrl+C stops it. If port 8765 is already in use, stop the old server first. Inside VS Code you can use Simple Browser: Show with the same URL.

Data is kept in `neurobuddy-coach/data/` by default (set `NEUROBUDDY_DATA_DIR` to move it). Back up this directory. Optional sleep dependencies are described in `neurobuddy-coach/README.md`.

## Manual startup
```sh
cd neurobuddy-coach
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8765
```

Windows: `neurobuddy-coach/start.bat`, or the same steps with `py -m venv .venv` and `.venv\Scripts\python`.

## Tests
```sh
cd neurobuddy-coach
.venv/bin/python -m pytest -q
```

## Distribution
There is no login (owner decision). Run it locally, or on a hosted preview you control; treat any public URL as open to
anyone who has it.

## Dependency note
`neurobuddy-coach/requirements.txt` pins `opentelemetry-api>=1.44,<1.46`. opentelemetry-api 1.46.0 made `get_logger()` keyword-only, and FastAPI 0.165's built-in telemetry still calls it positionally, so a fresh install answered every request with HTTP 500. Lift the pin once FastAPI ships a fix.
