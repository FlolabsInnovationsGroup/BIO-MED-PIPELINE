# Architecture diagram sources

Generators for `architecture/overview.html`, `wheel.html` and `security.html` (Archify diagrams in the Architecture tab).

- `gen_overview.py <rev> [out_dir]` writes `overview.json`; `autoexplain.py <html...>` adds the click-to-explain snippet.
- `gen_wheel.py [out.html]` builds the pipeline wheel from `wheel_data.py`.
- `security/gen_tree.py <rev> <out.json> <explain.json>` reads the code at `REPO_DIR` (env) and builds `security.json`
  from `sec_data.py`; `security/inject_explain.py <src.html> <explain.json> <out.html>` adds the explanations.
