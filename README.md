# Human Performance Intelligence (Bio-Med Pipeline Atlas)

One app where a coach brings in everything measured about an athlete, compares each new test with that athlete's own
baselines, and gets plain-English explanations on top. The numbers are always computed in code. The AI (Claude) only
explains results that were already calculated, and a numbers check runs on what it writes.

The engineering specification is in `neurobuddy-coach/docs/spec/`. The exact state of every part (implemented and
tested, fixture-only, blocked or deferred) is in `neurobuddy-coach/docs/ATLAS_STATUS.md`. Rules for coding agents are
in `CLAUDE.md`.

## What the app has

The start page asks **Enter as coach** or **Enter as athlete**.

**Athletes** join their team with the team ID from their coach and open their own Atlas: one page with a shelf per
pipeline where they send files, connect their apps, fill in the athlete form (everything no app sends) and add their
Health Flo lab reports. Their Atlas can be locked with a camera face scan.

**Coaches** choose one of six buddies:

| Buddy | What it does |
|---|---|
| Team Input and Bio-Med Center | Teams, athletes and their data for every pipeline (Input), every report in team and athlete folders (Reports), and the Architecture diagrams |
| Advanced Analysis Buddy | The AI report for each athlete (a coach-first report with priority findings, actions now and later, and a references list), plus a coach chat per athlete. Every athlete is analysed automatically |
| 3D Analysis Buddy | The athlete's results on a 3D body (muscles and organs) and a 3D brain for the EEG, over time |
| Scheduling Buddy | A 4-week training calendar written from the newest AI report, which the coach can drag, edit or change by chat |
| Health Flo | Health portal: more than 50 blood and body markers grouped by body system, lab range and the athlete's own range side by side, results over time, and a plain-English reading of every result and every lab report |
| Athlete Visualization Buddy | One timeline of every pipeline for an athlete, the direction of each measure, and a plain-English reading on every cell |

## Pipelines

Each pipeline compares the newest test with the athlete's own baselines (at least 2 baselines; a change is flagged at
±3 SD) and writes an HTML report plus an evidence file.

| Pipeline | What it measures |
|---|---|
| P01 Physiological | HRV and resting heart rate, heart-rate recovery, VO2 max, lactate, blood biomarkers (also used by Health Flo), pulse waveform (PPG), breathing |
| P02 Neural & cognitive | EEG through the Neuro-Buddy engine (oddball, motor imagery, sleep, unspecified), with its own Dataset Library and OpenNeuro import |
| P03 Biomechanical | Training form from side-view video for running, lifting, cycling and swimming, and muscle activity (surface EMG) |
| P04 Endurance and performance | Strength, sprints, endurance |
| P05 Recovery and readiness | Morning check-ins (sleep, wellness, soreness, perceived recovery, heart rate and HRV), overnight sleep studies (PSG), recovery blood markers |
| P06 Psychological & behavioral | Emailed mood, motivation and stress check-in (BRUMS, DASS-21 stress, WHO-5) and skin conductance (EDA) |
| P07 Nutrition & metabolic | Body weight, body fat and daily food intake (nutrients from USDA FoodData Central), or imports from nutrition apps. Session fueling: carbohydrate, fluid and sodium per hour against the athlete's own earlier sessions |
| P08 Environment & context | Weather and heat at the session's place and time, flights and jet lag |
| P09 Injury prevention | Blood markers linked to injury risk, resting EEG, screening tests. Changes and associations only, no risk score |
| P11 Competition | Results per sport and event, with an optional movement video (same engine as P03) |

P10 is no longer a pipeline card. Its id is kept so older AI reports still open.

## Where data comes from

- Files the coach uploads, or that the athlete sends from their own Atlas.
- Exports from Apple Health, Garmin (.FIT), Polar, Fitbit, WHOOP, Oura and Cronometer.
- Connected apps: Polar, Withings, Concept2, Garmin, Intervals.icu, Wahoo, Dropbox and Google Health.
- Lab results through a lab report PDF, or a health record through SMART on FHIR (Epic and the SMART sandbox).
- Public datasets for testing (PhysioNet, OpenNeuro). Test files in `neurobuddy-coach/backend/atlas/fixtures/` are
  SYNTHETIC and say so, and so do the reports made from them.

## Run it

Needs Python 3.10 or newer (tested on 3.13) and internet for the first install. From the repository root:

```sh
bash start.command
```

This creates `neurobuddy-coach/.venv`, installs the requirements, starts the server and opens the app at
http://127.0.0.1:8765/. Keep the terminal open; Ctrl+C stops it. Windows: `neurobuddy-coach/start.bat`.

By hand:

```sh
cd neurobuddy-coach
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8765
```

Data is stored in `neurobuddy-coach/data/` (set `NEUROBUDDY_DATA_DIR` to move it). Back it up.

### Settings (environment variables)

| Variable | What it is for |
|---|---|
| `NEUROBUDDY_AI_PROVIDER`, `NEUROBUDDY_AI_MODEL`, `NEUROBUDDY_AI_API_KEY`, `NEUROBUDDY_AI_EFFORT` | The AI explanations (for example `anthropic` and a Claude model). Without a key the app works but writes no AI text |
| `ATLAS_PUBLIC_BASE_URL` | The public https address, used in athlete links, check-in emails and app connections |
| `ATLAS_SMTP_HOST`, `ATLAS_SMTP_PORT`, `ATLAS_SMTP_USER`, `ATLAS_SMTP_PASSWORD`, `ATLAS_MAIL_FROM` | Sending the P06 check-in and athlete emails |
| `ATLAS_CONNECTOR_KEY` | Key that protects connected-app tokens. Without it a key file is written next to the data, which is weaker |
| `ATLAS_<APP>_CLIENT_ID` / `_SECRET` | One developer app per provider (Polar, Withings, Concept2, Garmin, Epic and others). See `neurobuddy-coach/README.md` |
| `ATLAS_CONNECTORS_DEMO=1` | Every connected app answers with SYNTHETIC data, so connectors can be tried without accounts |
| `ATLAS_COACH_GATE=device`, `ATLAS_COACH_SETUP_CODE` | Coach-device lock: only browsers set up from a one-use device link can open the coach screens and API. Off by default |
| `ATLAS_MASTER_KEY` | Wraps the data key so the volume no longer holds a usable key. Use the same value forever (see the switch-on guide) |
| `ATLAS_BACKUP_KEY`, `ATLAS_BACKUP_S3_ENDPOINT`, `_BUCKET`, `_ACCESS_KEY_ID`, `_SECRET_ACCESS_KEY` | Nightly encrypted backups to an S3-compatible bucket. Keep a copy of the backup key outside Railway |

There is no login and no password (owner decision). Until `ATLAS_COACH_GATE=device` is set, treat any public URL as
open to anyone who has it. How to switch the protections on: `neurobuddy-coach/docs/SECURITY_SWITCH_ON.md`.

## Hosting

- The backend runs on Railway (project `bio-med-pipeline-atlas`), which downloads a given commit and builds it on
  start. `neurobuddy-coach/tools/preview-deploy/boot.py` is the boot script of the preview service.
- Vercel serves the static page from `neurobuddy-coach/` and forwards `/api` to the Railway preview
  (`neurobuddy-coach/vercel.json`). The full backend is too large to run on Vercel itself.

## Tests

```sh
cd neurobuddy-coach
.venv/bin/python -m pytest -q
```

Known-answer tests cover every calculation (`tests/atlas/`), plus the EEG engine, the APIs and the connectors (mocked).
At the last run: 846 passed, 7 skipped. One of the requirements installs a package called `tests` into the virtual
environment, which hides the repository's own `tests/` folder. If `tests/test_job_retry.py` fails to collect, delete
`.venv/lib/python3.*/site-packages/tests`.

To run every pipeline end to end against a running server with SYNTHETIC data, use
`neurobuddy-coach/tools/run-all/run_all.py` (see `neurobuddy-coach/tools/README-preview-and-run-all.md`).

## Repository layout

| Path | What is in it |
|---|---|
| `neurobuddy-coach/backend/app.py` | The FastAPI server and the P02 EEG routes (`/api/v2`) |
| `neurobuddy-coach/backend/atlas/` | Every pipeline (one adapter each), baselines, reports, AI, Health Flo, scheduling, connectors (`/api/v3`) |
| `neurobuddy-coach/neurobuddy_v2/` | The Neuro-Buddy EEG engine (P02) |
| `neurobuddy-coach/Index.html`, `neurobuddy-coach/v2/` | The page: one script per buddy (`atlas.js`, `health.js`, `viz.js`, `schedule.js`, `body3d.js`, `brain3d.js`) |
| `neurobuddy-coach/architecture/` | The Architecture diagrams and the scripts that make them |
| `neurobuddy-coach/docs/` | Specification, `ATLAS_STATUS.md` and design notes |
| `neurobuddy-coach/tests/` | The test suite |
| `neurobuddy-coach/tools/` | Preview boot, run-all scripts and other helpers |

## Dependency note

`neurobuddy-coach/requirements.txt` pins `opentelemetry-api>=1.44,<1.46`. Version 1.46.0 made `get_logger()`
keyword-only, and FastAPI's built-in telemetry still calls it positionally, so a fresh install answered every request
with HTTP 500. Lift the pin once FastAPI ships a fix.
