# Neurobuddy EEG engine and app server (inside the Bio-Med Pipeline Atlas)

This folder holds the whole Atlas app: the FastAPI server (`backend/`), the page (`Index.html`, `v2/`) and the
Neurobuddy v0.7.1 EEG engine (`neurobuddy_v2/`), which is pipeline **P02 Neural & cognitive**. The Atlas pipelines live
in `backend/atlas/` (API `/api/v3`); see the repository root README and `docs/ATLAS_STATUS.md`. This README covers the
P02 EEG workspace and the server set-up.

## Run locally

Use `bash start.command` from the repository root (Windows: `start.bat` in this folder). It creates `.venv`, installs
`requirements.txt` and serves **http://127.0.0.1:8765/**. Do not open `Index.html` directly or through VS Code Live
Server: the page needs the FastAPI server. The app creates `data/coach.sqlite3`, `data/recordings/<uuid>/` and
`data/reports/<job-uuid>/` at first run. Set `NEUROBUDDY_DATA_DIR` to put the data elsewhere.

## P02 EEG workspace (Dataset Library, Analysis, Advanced Analysis)

1. **Dataset Library (central Repository)**: team and athlete folders, per-athlete EEG shelves, global `TEST TYPE` and `FILE TYPE` selectors, local Downloads import, read-only OpenNeuro context window, task-aware input slots, and drag targets for single EEG, athlete, or team processing.
2. **Analysis**: queued/running/completed jobs; direct links to the original generated pipeline HTML reports for GENERAL, ODDBALL, MOTOR, SLEEP, and longitudinal athlete comparisons; team-batch links to each completed athlete's report. The website no longer rebuilds a truncated results preview.
3. **Advanced Analysis**: draggable/selectable team and athlete result packages, local JSON preview/download, and AI analysis. Drag an Athlete or Team into the processing area to send every baseline statistic and the testing comparison, or drag one generated HTML report, then press **Process with AI**. The external AI analysis API lists the metrics outside and within ±3 SD of baseline side by side with their z-scores, and what the changes may be related to (recovery, fatigue, sleep, stress, attention). The API is a placeholder until FloLabs supplies it: set `NEUROBUDDY_AI_API_URL` (and optionally `NEUROBUDDY_AI_API_KEY`) to enable it. See `docs/AI_ANALYSIS_API.md` for the request/response contract and `tools/mock_ai_api.py` for a local stand-in.

## Coach workflow

1. Choose a **Test Type** (Oddball, Sleep, Motor-imagery, Unspecified) at the top. Choose **File Type** (Baseline or Testing).
2. `+ New Team`. Within its folder, `+ Add Athlete`. Every new athlete is initialized with **three empty Baseline shelves and one empty Testing shelf**, inheriting the currently selected Test Type.
3. Click **Open** or the gear on any shelf. The top selectors will reflect that shelf, and editing the selectors updates its test type and classification on the backend.
4. Add a primary EEG signal through its **+ Add EEG** button, or use **+ Import an EEG File** at the end of the athlete folder, then choose **Downloads**. The latter creates a new shelf on successful file selection; it does not replace one of the four initial empty shelves.
5. As soon as a `.set` is uploaded, a **`.fdt` companion slot** appears. Use it *only* when the `.set` references external `.fdt` sample data. For BrainVision `.vhdr`, `.eeg` and `.vmrk` companion slots appear. For Oddball and Motor-imagery, a task-event/annotation **object slot** appears; for Sleep, stage annotations can be added; for Unspecified there is no task-object slot. `object` is a UI role, **not a `.object` file format**.
6. Drag a populated EEG shelf to the processing window in Single EEG mode. Alternatively select **Test Athlete** and drag an athlete; the backend requires >=3 *uploaded*, task-compatible Baseline EEG shelves and >=1 uploaded Testing EEG. **Test Team** runs a separate comparison for each eligible athlete in the chosen task; ineligible athletes get explicit skipped reasons.
7. View the actual optimized-pipeline results in Analysis, and drag prepared scientific result packages in Advanced Analysis. Local reports are preserved.

### Accepted inputs and important limitations

- Primary EEG: `.set`, `.edf`, `.bdf`, `.vhdr`, `.fif`, `.fif.gz` (one primary per shelf).
- Required-if-referenced companions: `.fdt` for external EEGLAB data, `.eeg` and `.vmrk` for BrainVision.
- Events, scored stages and metadata sidecars: `.tsv`, `.csv`, `.json`, `.txt` as **auxiliary data**, not as standalone raw EEG signals.
- Oddball requires identifiable target/standard events for valid ERP/P300 results. Motor-imagery requires verified motor cues and appropriate EEG channels for ERD/ERS. Sleep analysis benefits from supplied scoring or optional YASA. Unspecified produces general EEG statistics. **A menu choice does not override evidence-based scientific routing.** If it disagrees with the detected task, the single-run result shows a warning.
- The browser **cannot force** the operating system to open the Downloads directory. The Downloads action opens a single native file picker immediately. If an upload fails, the import dialog shows the reason and offers Retry without reselecting the file. The coach can browse Downloads manually if the OS opens a different location.
- The OpenNeuro Connector browses a published snapshot and, from one **Download** on a supported EEG signal, resolves the BIDS bundle and imports it into the selected EEG shelf. Downloads still imports a local file. GraphQL variables use `ID!` for dataset and snapshot ids. Remote files are fetched only from `urls` returned for that dataset on `openneuro.org` or `s3.amazonaws.com/openneuro.org`. See `docs/openneuro-import-design.md` in the project handoff for the download decision, task rules, and what was verified live.
- The optimized artifact detector is explicitly experimental and produces review flags; it does not remove EEG data or establish diagnoses/athletic readiness.
- The prototype is local-only and does **not** include production authentication, encryption, cloud database or medical-device validation.

## Persistence and processing architecture

- `backend/app.py`: original FastAPI server, local SQLite connection, file storage, job records, artifact serving and legacy API compatibility.
- `backend/shelves.py`: additive schema migration, real central Repository endpoints, upload/validation logic, batched local athlete and team analysis, and read-only OpenNeuro GraphQL proxy.
- `neurobuddy_v2/`: optimized v0.7.1 scientific engine. **The one targeted comparative fix is forwarding the requested artifact/mains settings to both baseline and testing recordings**. Calculations are otherwise retained from the optimized pipeline.
- `v2/shelf-ui.js`: component-free dynamic shelf tree, task-aware file slots, Downloads/import dialog, OpenNeuro viewer, persistent actions and drag sources.
- `v2/app.js`: the three EEG views, processing drop target, scientific report views and Advanced Analysis package selection.
- `v2/styles.css`: the dark theme and shelf components. Atlas views use `v2/atlas.js` and `v2/atlas.css`.

A shelf uses a stable UUID in the existing `recordings` table (added `task_type`, `origin`, `dataset_ref` columns). Child `recording_files` records reference real data under `data/recordings/<shelf uuid>/`. Teams, athletes and jobs continue to use original tables. Existing databases are migrated additively, not reset. Run tasks use `ThreadPoolExecutor(max_workers=1)` to control peak memory; a single Team job processes eligible athletes sequentially, with results kept separate.

## New REST endpoints

| Action | Route |
|---|---|
| Library hierarchy | `GET /api/v2/shelf-library` |
| Create Team | `POST /api/v2/shelf-teams` |
| Delete Team | `DELETE /api/v2/shelf-teams/{team_id}` |
| Create Athlete + four shelves | `POST /api/v2/shelf-teams/{team_id}/athletes?task_type=oddball` |
| Delete Athlete | `DELETE /api/v2/shelf-athletes/{athlete_id}` |
| Add shelf | `POST /api/v2/shelf-athletes/{athlete_id}/shelves` |
| Change shelf type/class | `PATCH /api/v2/shelves/{shelf_id}` |
| Delete shelf | `DELETE /api/v2/shelves/{shelf_id}` |
| Upload individual signal/companion/events slot | `POST /api/v2/shelves/{shelf_id}/files` (multipart) |
| Delete a file | `DELETE /api/v2/shelves/{shelf_id}/files/{file_id}` |
| Run single/athlete/team analysis | `POST /api/v2/shelf-jobs` |
| Job result | `GET /api/v2/jobs/{job_id}` |
| Artifact download | `GET /api/v2/artifacts/{job_id}/{path}` |
| Advanced reports index (including team batch) | `GET /api/v2/shelf-advanced` |
| OpenNeuro snapshot | `GET /api/v2/openneuro/{dataset_id}` |
| OpenNeuro folder tree | `GET /api/v2/openneuro/{dataset_id}/tree?tag=1.0.0&tree=<id>` |
| Resolve one recording's bundle without downloading the signal (API only, the page does not call it) | `POST /api/v2/openneuro/resolve-recording` |
| Import that bundle into a shelf | `POST /api/v2/openneuro/import-recording` |
| Import progress | `GET /api/v2/import-jobs/{job_id}` |
| Cancel or retry an import | `POST /api/v2/import-jobs/{job_id}/cancel` and `POST /api/v2/import-jobs/{job_id}/retry` |

FastAPI's own API documentation is at `/docs`.

## Connected apps (Garmin, Polar, Withings, Concept2)

Try it without any account: start the server with `ATLAS_CONNECTORS_DEMO=1`. Every app then answers with SYNTHETIC
data and the sign-in page is skipped.

For real accounts FloLabs registers one developer app per provider and sets, on the server:

| Variable | Purpose |
|---|---|
| `ATLAS_PUBLIC_BASE_URL` | public https address of the Atlas (also used by P06 check-ins) |
| `ATLAS_CONNECTOR_KEY` | base64 of 32 random bytes (`python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"`). Without it a key file is written next to the data, which is weaker. Losing it means every athlete reconnects. |
| `ATLAS_POLAR_CLIENT_ID` / `_SECRET` | https://admin.polaraccesslink.com |
| `ATLAS_GARMIN_CLIENT_ID` / `_SECRET` | Garmin Connect Developer Program (approval) |
| `ATLAS_WITHINGS_CLIENT_ID` / `_SECRET` | https://developer.withings.com |
| `ATLAS_CONCEPT2_CLIENT_ID` / `_SECRET` | Concept2 Logbook API (`ATLAS_CONCEPT2_BASE` defaults to the live log) |
| `ATLAS_STRAVA_CLIENT_ID` / `_SECRET` | https://www.strava.com/settings/api |
| `ATLAS_STRAVA_WORKFLOWS` | empty: sign-in, test and disconnect only. `athlete_list`: the athlete sees their own last 7 days. Nothing opens coach view, analysis or AI |
| `ATLAS_CONNECTOR_SUSPEND` | comma list of connectors to switch off at once, e.g. `polar,strava` |

Redirect / callback URL to register with each provider: `{ATLAS_PUBLIC_BASE_URL}/api/v3/connectors/<app>/callback`
(`garmin`, `polar`, `withings`, `concept2`, `strava`). The Garmin push address holds a secret key: copy it from
`GET /api/v3/connectors/setup` (`apps.garmin.push_url`) into every endpoint of Garmin's API Tools, delivery type push.
Weigh-ins with body fat (Garmin, Withings, Intervals.icu) go onto the P07 shelf by themselves.

## App exports and the athlete's drop page

No approval needed: the athlete (or coach) downloads the file their app already offers (Apple Health export.zip,
Garmin Connect export or a single activity's .fit, Polar Flow .fit, Fitbit Google Takeout, WHOOP CSV, Oura CSV).
The coach drops it in "From an app or file" under P05 Sleep, P11 Event or P07, or makes the athlete's personal link
there (`/drop/<token>`). The link opens the athlete's folder: one shelf per pipeline, each data type with where to get
it and a + to add the file. The coach imports it with "Import athlete data" in the window or in the Guided intake chat. What they send waits in "Incoming from the athlete"
for 30 days; the coach ticks and files it. Readers are tested on SYNTHETIC files only (`connectors/synthetic_exports.py`).
Oura data is never sent to the AI analysis. Set `ATLAS_PUBLIC_BASE_URL` so the link uses the public address.

## Testing

```bash
python -m pytest -q
```

The suite covers the EEG engine's scientific regression tests, the shelf and job API, every Atlas pipeline (known-answer
tests in `tests/atlas/`) and the connectors (mocked). Three EEG tests are skipped without real-data fixtures.
`NEUROBUDDY_LIVE_OPENNEURO=1` also runs `tests/test_openneuro_live.py` against openneuro.org.

## Remaining development priorities

- End-to-end public OpenNeuro import is implemented for one selected EEG plus its resolved companions. Re-check live transfers when OpenNeuro changes snapshot layouts. The running app does not start analysis automatically after import.
- Dynamic completeness checks for embedded event markers, `.fdt` external pointers and BrainVision companions, rather than depending on later pipeline failure.
- Formal per-experiment quality/eligibility policies, including channels and events, before claiming a valid task-specific metric.
- Full integration of scientific provenance, clinical validation, authentication, user management and encrypted production data storage.
