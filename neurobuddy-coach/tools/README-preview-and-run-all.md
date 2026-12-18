# Preview deploy and run-all tools

Tooling used while building the Atlas. Not imported by the app.

- `preview-deploy/boot.py`: boot script for the Railway preview service (`ATLAS_BOOT_PY`). It serves
  `/api/v2/health` and a token-protected `PUT /__hpi_upload` (header `X-Upload-Token` = env `ATLAS_UPLOAD_TOKEN`)
  until a code tarball whose sha256 equals `ATLAS_CODE_SHA256` arrives, then builds a venv and runs uvicorn.
  No secrets are stored here; both values come from environment variables.
- `run-all/run_all.py`: runs every pipeline end to end on SYNTHETIC athletes against a running Atlas and writes a
  JSON result table. Usage: `python run_all.py <base_url> <path to neurobuddy-coach> <out.json> [--ai] [--explain]`.
- `run-all/run_all_demo.py`: the same run, used to seed the preview's "Demo team (SYNTHETIC)" / "Demo athlete (SYNTHETIC)".

Every file these scripts upload is SYNTHETIC (the Atlas's own generators and fixtures).
