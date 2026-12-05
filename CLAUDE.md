# Bio-Med Pipeline Atlas: agent instructions

Read before changing code. The same rules apply to Claude Code and Cursor (`.cursor/rules/api-workspace.mdc`).

- Specification: `neurobuddy-coach/docs/spec/Athletic_Performance_Intelligence_NeuroBuddy_Implementation_Specification.pdf`.
  Status and backlog: `neurobuddy-coach/docs/ATLAS_STATUS.md`. Update that table with every feature, labelled
  implemented/tested, fixture-only, blocked or deferred.
- All Atlas work goes on branch `Bio-Med-Pipeline-Atlas` (feature branches PR into it). Do not touch `main`, the Railway Coach deploy or the Vercel demo site. There is no demo site on this branch.
- No login or password in the app (owner decision).
- Neuro-Buddy EEG is pipeline P02. Preserve `neurobuddy_v2/`, the `/api/v2` routes, baseline/testing shelves and drag behaviour. New Atlas code lives in `neurobuddy-coach/backend/atlas/` (API `/api/v3`) and `neurobuddy-coach/v2/atlas.js|css`.
- Teams and athletes are the shared `teams`/`athletes` tables. Never merge people by name.
- One adapter per sub-pipeline: inputs → features → baseline (`backend/atlas/baseline.py`) → compare → HTML report with the 8 required sections + evidence JSON. Register reports atomically.
- Never replace genuine processing with decorative graphs or invented values. Planned pipelines show their requirements, not placeholder results.
- AI explains deterministic evidence only; it never calculates. Keep the numeric check.
- Run the baseline tests before and after a change: `cd neurobuddy-coach && python -m pytest -q`. Add known-answer tests for every calculation.
