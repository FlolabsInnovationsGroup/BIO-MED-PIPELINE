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

## P01 Physiological, all elements (PR 2, stacked on PR 1)

| Spec section | Feature | Status |
|---|---|---|
| 08 | Shared adapter contract (`adapter_base.py`): settings schema, intake check, content validation with rollback, sessions, generic runner, 8-section report, evidence rows, synthetic labelling | implemented/tested |
| 13 | P01 VO2 max: CPET CSV with declared units (L/min, mL/min, mL/kg/min) and plausibility check, body mass, trailing time-based averaging window (10-60 s), peak VO2 absolute and relative, VO2max label only when the plateau criterion is met (else VO2peak), RER peak as secondary criterion, HR peak, peak workload, HRR60 | **fixture-only**: tested with 5 labelled synthetic CPET fixtures and known answers. Real CPET exports in the same CSV layout work through Downloads |
| 12, 13 | Lab tests and device estimates kept apart (different metric IDs, never one baseline); protocols never mixed | implemented/tested |
| 13 | VO2 routed to P04 "VO2 max (from P01)" as a reference view: same report ID in the P04 branch of Reports, `/api/v3/references`, AI evidence counts it once under P01 with a reference note in P04 | implemented/tested |
| 05 | P05 "HRV / RHR trends" is a reference view of P01 HRV the same way | implemented/tested |
| 18 | Public CPET source | **blocked on owner decision**: candidate PhysioNet treadmill-exercise-cardioresp 1.0.1 is open access but licensed for scientific research only, no sharing |
| 13 | HRV frequency domain: cubic spline to 4 Hz, linear detrend, Welch PSD (Hann, 256 s segments, 50 % overlap), LF 0.04-0.15 Hz, HF 0.15-0.40 Hz, LF/HF (log model). Only 120-600 s windows with valid quality; PSD chart in the report | implemented/tested (known-answer sine tests) |
| 13 | HRV from raw ECG (CSV with `ecg_mv`/`ecg_uv`/`ecg` and declared sampling rate 100-2000 Hz, >= 60 s): NeuroKit2 cleaning and R-peak detection, then the same RR pipeline | implemented/tested (synthetic ECG with known RR) |
| 13 | HRV report visuals: tachogram, quality and beat counts, feature table, PSD, baseline trend charts for RMSSD, resting HR, SDNN, HF | implemented/tested |
| 13 | Lactate: stage CSV (watts or km/h), 2.0 and 4.0 mmol/L (OBLA) by interpolation, baseline + 1.0 mmol/L, Dmax (cubic fit, >= 4 stages), peak lactate, HR at 4 mmol/L; curve chart with all thresholds marked; "never reached" notes | **fixture-only**: 5 labelled synthetic fixtures (cycling, treadmill) with known answers |
| 13 | Cardiovascular response / HR recovery: rest, exercise, recovery phases; pre-exercise resting HR, exercise peak (10 s), HRR30/60/120, HR rise; full curve and recovery zoom with HRR markers | **fixture-only**: 4 labelled synthetic fixtures with known answers |
| 13 | Biomarkers: marker, value, unit, lab method, lab reference range, lab; censored results (`<x`, `>x`) kept but not used as numbers; one metric per marker + unit + method (no conversion or pooling); lab range shown as context, separate from the personal-baseline flag; no diagnosis | **fixture-only**: labelled synthetic panels |
| 15 | Statistics in every P01 report: sample SD (ddof = 1, df stated), minimum 3 sessions ("building" otherwise), zero variance gives no z, log models for skewed metrics (RMSSD, SDNN, LF, HF, LF/HF), configurable flag threshold (2, 2.5, 3, 3.5 SD), duplicate input files excluded as not independent, tests never in their own reference, trend chart only with >= 2 numeric baseline values | implemented/tested |
| 09, 10 | One Physiological folder tree: under each athlete, every part (HRV, cardiovascular response, VO2 max, lactate, biomarkers) has its own Baseline and Testing shelves, can be filled from any part's page, and "Process this part" / Select switches to it. Each part lists the data types it accepts (supported vs planned), with a header-only CSV template per supported type (`/api/v3/templates/...`); unedited templates and placeholder dates are refused with a named reason | implemented/tested |
| 18 | Planned P01 formats, shown but refused: ECG in EDF/EDF+, native metabolic-cart files, FIT activity files, lab report PDFs | planned |
| 18 | Provider HRV/RHR summaries (Garmin, WHOOP, Oura, Polar) | blocked: app connectors need provider approval and credentials |

## Not in this release

| Item | Status |
|---|---|
| P05 Sleep (Sleep-EDF) | next PR (spec P1) |
| P03, P04, P06–P09, P11 adapters | listed in the atlas as planned (spec P2) |
| App connectors (Garmin, WHOOP, Oura, Strava, Polar, TrainingPeaks) | blocked: need provider approval and credentials |
| Organization membership, consent and authorization checks | deferred. Owner decision 2026-11-27: no login/password in the app |
| Optional AI team summary | deferred (teams are analyzed athlete by athlete) |
