# Pipeline Atlas: implementation status

Specification: [`docs/spec/Athletic_Performance_Intelligence_NeuroBuddy_Implementation_Specification.pdf`](spec/Athletic_Performance_Intelligence_NeuroBuddy_Implementation_Specification.pdf) (v1.0, 04 December 2026).
Source baseline: branch `Bio-Med-Pipeline-Atlas` at `b3c70cb` (Neuro-Buddy `fb0a628` without the demo site). Baseline tests before this work: 147 passed, 6 skipped.

Each feature is labelled as the specification asks: **implemented/tested**, **fixture-only**, **blocked** or **deferred**.

## Release P0 (this change)

| Spec section | Feature | Status |
|---|---|---|
| 01, 03 | Three top-level tabs: Pipeline Atlas, Reports, AI Analysis; atlas grid of 11 pipelines with sub-pipelines, dataset/report counts and run status | implemented/tested (browser-driven) |
| 03 | Deep-linkable workspaces `#pipeline/P01/hrv`, breadcrumb, sub-pipeline selector, last pipeline/protocol/window remembered | implemented |
| 05 | Shared directory: the existing `teams`/`athletes` tables, UUID identity, same IDs in EEG and HRV, same-name athletes kept separate | implemented/tested |
| 04, 05 | Pipeline shelves (baseline/testing, protocol, provenance, SHA-256 per file, status: No data, Importing, Needs files, Ready, Processing, Report ready, Failed) | implemented/tested |
| 06 | PhysioNet nsr2db connector: allowlisted dataset/version, RECORDS/ANNOTATORS/SHA256SUMS manifest, record preview, checksum-verified atomic import, no arbitrary URL fetch | implemented/tested offline with a manifest fixture. **Live download not verified**: the build sandbox cannot reach physionet.org |
| 06 | Downloads intake for HRV (RR CSV/TXT, WFDB .hea + beat annotations) | implemented/tested |
| 08 | Drag objects `{kind,id,pipeline_id,module_id}` with MIME `application/x-api-workspace-object`; Select buttons as keyboard alternative; `/api/v3/jobs/validate` before Run; mismatches explained, never converted | implemented/tested |
| 08 | Job lifecycle (queued → running → generating_report → completed / failed / interrupted), idempotency key from inputs + parameters + engine, retry, team jobs per athlete with blocked list | implemented/tested |
| 12 | Shared baseline service: sample SD (ddof=1), min sessions, building state, zero variance handled, no leakage of the test session, versioned immutable snapshots, log model for RMSSD/SDNN | implemented/tested |
| 13 | P01 HRV: RR from MIT beat annotations (reader cross-checked against the `wfdb` library) or RR tables; NN filter (normal beats, 300–2000 ms, 20 % change); RMSSD, SDNN, pNN50, mean NN, mean HR; quality grading; descriptive single report and comparison report | implemented/tested with known-answer fixtures |
| 13 | Frequency-domain HRV | deferred (reported as not computed) |
| 09 | Reports tab: automatic registration, Team → Athlete → Pipeline → Sub-pipeline tree, filters, revisions (earlier versions kept), sandboxed preview, Open original, Download, Evidence JSON; 8 required HTML sections | implemented/tested |
| 14 | P02 EEG = existing Neuro-Buddy engine and workspace, untouched; its completed reports appear under P02 in Reports and AI Analysis (read-only mirror, no copying) | implemented/tested |
| 10, 11 | AI Analysis: drag report/athlete/team, latest per sub-pipeline, date range, exclusions shown, deterministic evidence package with P01–P11 + P10 sections, preview + download, per-athlete AI runs (never pooled), P10 HTML report, AI reports excluded from AI input by default, numbers in AI text checked against evidence | implemented/tested with a mocked AI provider. Uses the existing `NEUROBUDDY_AI_*` configuration |

## Not in this release

| Item | Status |
|---|---|
| P01 VO2 max (synthetic CPET fixture), P05 Sleep (Sleep-EDF) | next release (spec P1) |
| P03, P04, P06–P09, P11 adapters | listed in the atlas as planned (spec P2) |
| App connectors (Garmin, WHOOP, Oura, Strava, Polar, TrainingPeaks) | blocked: need provider approval and credentials |
| Organization membership, consent and authorization checks | deferred. Owner decision 2026-11-27: no login/password in the app |
| Optional AI team summary | deferred (teams are analyzed athlete by athlete) |
