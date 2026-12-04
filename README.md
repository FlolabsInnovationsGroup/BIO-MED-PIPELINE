# Bio-Med Pipeline Atlas

**This is the Atlas development branch (`Bio-Med-Pipeline-Atlas`).** All future Atlas changes are made here. It started from Neuro-Buddy `main` at `fb0a628` (which includes the V2 math spec) with the marketing demo site removed. `main` and the hosted Neuro-Buddy deploys (Railway Coach, Vercel demo site) are not affected by this branch.

The Atlas is the Neuro-Buddy Coach application: a FastAPI/MNE Python backend with its original scientific EEG engine (pipeline v0.7.1) and a browser UI with three tabs (Dataset Library, Analysis, Advanced Analysis). No simulated analysis has been substituted. Node.js is not needed.

## Mac / Linux / VS Code
Prerequisites: Python 3.11 or 3.12 recommended (3.10+ works), and internet access for the first dependency install. From the repository root run:

```sh
bash start.command
```

The script creates `neurobuddy-coach/.venv`, installs the dependencies, starts the backend, waits until it is ready, and opens http://127.0.0.1:8765/#library in your browser. Keep the terminal open. Ctrl+C stops it. If port 8765 is already in use, stop the old server first. Inside VS Code you can use Simple Browser: Show with the same URL.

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
This is a local application, not a public hosted URL. Do not expose the unauthenticated backend to the public internet.

## Dependency note
`neurobuddy-coach/requirements.txt` pins `opentelemetry-api>=1.44,<1.46`. opentelemetry-api 1.46.0 made `get_logger()` keyword-only, and FastAPI 0.165's built-in telemetry still calls it positionally, so a fresh install answered every request with HTTP 500. Lift the pin once FastAPI ships a fix.
