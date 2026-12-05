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
| 09 | Report folders (owner request 2026-12-05): Team → Athlete → one folder per pipeline (for example "Physiological" for all P01 parts, "Neural & cognitive" for P02) → one subfolder per part → longitudinal report (baseline vs testing, z scores) with a folder below it holding one single report per baseline file (oldest first) and one for the testing file; built for every P01 part by the shared runner (`parent_id`, `group_role` columns) and mirrored for P02 EEG from the run's existing per-recording reports. File reports are listed with `GET /api/v3/reports?include_files=true` only, so AI evidence and reference views still count each comparison once. A new longitudinal revision retires the old folder | implemented/tested (`tests/atlas/test_report_folders.py`) |
| 09 | Delete buttons in Reports, with a confirmation: `DELETE /api/v3/reports/{id}` (a longitudinal report goes with its revisions and its file reports; a file report goes alone; uploaded files stay so it can be re-run; EEG uses the existing v2 job delete, an EEG file report is removed from the folder) and `DELETE /api/v3/teams/{id}` (team, athletes, uploaded files in every pipeline including EEG, jobs, reports, baselines; refused while a job or import runs) | implemented/tested |
| 14 | P02 EEG = existing Neuro-Buddy engine and workspace, untouched; its completed reports appear under P02 in Reports and AI Analysis (read-only mirror, no copying) | implemented/tested |
| 10, 11 | AI Analysis: drag report/athlete/team, latest per sub-pipeline, date range, exclusions shown, deterministic evidence package with P01–P11 + P10 sections, preview + download, per-athlete AI runs (never pooled), P10 HTML report, AI reports excluded from AI input by default, numbers in AI text checked against evidence | implemented/tested with a mocked AI provider. Uses the existing `NEUROBUDDY_AI_*` configuration |

## P01 Physiological, all elements (PR 2, stacked on PR 1)

| Spec section | Feature | Status |
|---|---|---|
| 08 | Shared adapter contract (`adapter_base.py`): settings schema, intake check, content validation with rollback, sessions, generic runner, 8-section report, evidence rows, synthetic labelling | implemented/tested |
| 13 | P01 VO2 max: CPET CSV with declared units (L/min, mL/min, mL/kg/min) and plausibility check, body mass, trailing time-based averaging window (10-60 s), peak VO2 absolute and relative, VO2max label only when the plateau criterion is met (else VO2peak), RER peak as secondary criterion, HR peak, peak workload, HRR60, speed column for the plateau rule when there is no workload column, HR artifact rejection | implemented/tested: synthetic fixtures with known answers, and run on real CPET tests (PhysioNet treadmill-exercise-cardioresp, research use only, see below) |
| 12, 13 | Lab tests and device estimates kept apart (different metric IDs, never one baseline); protocols never mixed | implemented/tested |
| 13 | VO2 routed to P04 "VO2 max (from P01)" as a reference view: same report ID in the P04 branch of Reports, `/api/v3/references`, AI evidence counts it once under P01 with a reference note in P04 | implemented/tested |
| 05 | P05 "HRV / RHR trends" is a reference view of P01 HRV the same way | implemented/tested |
| 18 | Public CPET source | connector built and run privately. PhysioNet treadmill-exercise-cardioresp 1.0.1 is licensed for scientific research only, no sharing: off by default, needs an explicit licence acknowledgement, and the reports carry a RESEARCH USE ONLY banner. Not imported on the public preview |
| 13 | HRV frequency domain: cubic spline to 4 Hz, linear detrend, Welch PSD (Hann, 256 s segments, 50 % overlap), LF 0.04-0.15 Hz, HF 0.15-0.40 Hz, LF/HF (log model). Only 120-600 s windows with valid quality; PSD chart in the report | implemented/tested (known-answer sine tests) |
| 13 | HRV from raw ECG (CSV with `ecg_mv`/`ecg_uv`/`ecg` and declared sampling rate 100-2000 Hz, >= 60 s): NeuroKit2 cleaning and R-peak detection, then the same RR pipeline | implemented/tested (synthetic ECG with known RR) |
| 13 | HRV report visuals: tachogram, quality and beat counts, feature table, PSD, baseline trend charts for RMSSD, resting HR, SDNN, HF | implemented/tested |
| 13 | Lactate: stage CSV (watts or km/h), 2.0 and 4.0 mmol/L (OBLA) by interpolation, baseline + 1.0 mmol/L, Dmax (cubic fit, >= 4 stages), peak lactate, HR at 4 mmol/L; curve chart with all thresholds marked; "never reached" notes | implemented/tested: synthetic fixtures with known answers, and run on real Trinity College Dublin GXT tests (Zenodo 10841412) cross-checked against the lab's published values |
| 13 | Cardiovascular response / HR recovery: rest, exercise, recovery phases; pre-exercise resting HR, exercise peak (10 s), HRR30/60/120, HR rise; full curve and recovery zoom with HRR markers; warm-up phase; HR artifact rejection (more than 25 bpm from the +-30 s median); end-exercise HR = mean of the last 10 s; 3 or more artifacts within 15 s of the end of exercise (strap dropout) means end-exercise HR and HRR are not computed | implemented/tested: synthetic fixtures, and run on real treadmill tests (research use only) |
| 13 | Biomarkers: marker, value, unit, lab method, reference range, lab; censored results (`<x`, `>x`) kept but not used as numbers (shown as `<x` in every table); **standardised units** for ferritin (ng/mL), haemoglobin (g/dL), CK (U/L), 25-OH vitamin D (nmol/L, ng/mL x 2.496) and CRP (mg/L) with the original value kept; one metric per marker + standard unit + method (methods never pooled); reference range = the lab's own, else a **cited standard adult range** by sex (Mayo Clinic Laboratories catalogue for ferritin, Hb, CK, CRP; NIH ODS/NASEM for vitamin D), labelled lab or standard; context only, separate from the personal-baseline flag; no diagnosis; undated public samples allowed only when marked `date_not_released` | implemented/tested: synthetic panels, real NHANES and MIMIC-IV demo results, owner request 2026-12-05 |
| 15 | Statistics in every P01 report: sample SD (ddof = 1, df stated), minimum 2 earlier sessions per metric, owner decision 2026-12-05 ("building" otherwise; no upper limit, every compatible earlier session is used; exactly 1 test per comparison; with 2 sessions df = 1 and the report warns the range is imprecise; baseline method atlas-baseline/2), zero variance gives no z, log models for skewed metrics (RMSSD, SDNN, LF, HF, LF/HF), configurable flag threshold (2, 2.5, 3, 3.5 SD), duplicate input files excluded as not independent, tests never in their own reference, trend chart only with >= 2 numeric baseline values | implemented/tested |
| 09, 10 | One Physiological folder tree: under each athlete, every part (HRV, cardiovascular response, VO2 max, lactate, biomarkers) has its own Baseline and Testing shelves, can be filled from any part's page, and "Process this part" / Select switches to it. Each part lists the data types it accepts (supported vs planned), with a header-only CSV template per supported type (`/api/v3/templates/...`); unedited templates and placeholder dates are refused with a named reason | implemented/tested |
| 18 | Planned P01 formats, shown but refused: ECG in EDF/EDF+, native metabolic-cart files, FIT activity files, lab report PDFs | planned |
| 18 | Provider HRV/RHR summaries (Garmin, WHOOP, Oura, Polar) | blocked: app connectors need provider approval and credentials |

## P01 public dataset connectors (link + dataset ID)

The import dialog's "Public dataset" panel and `/api/v3/datasets` resolve a landing-page link plus a dataset ID to a
fixed, allowlisted manifest (no guessed file names, no arbitrary URLs), verify checksums, list records and import one
record into an athlete's Baseline or Testing shelf. For datasets with repeated sessions of one person,
`POST /api/v3/datasets/{id}/series` (import dialog: "Repeated sessions of one person") imports every session into one
athlete: earlier sessions on Baseline shelves, oldest first, the latest on Testing (`max_baselines` keeps the most recent).
Open datasets checked 2026-12-05 with NO linkable repeats: Trinity lactate (anonymous tests), NHANES, nsr2db, Zenodo
6403278 / 24190482 / 5727800 (one test each), race-walker yearly summaries 15180067 (summary values only, no stage or
breath data, athlete IDs across years not documented). Repeated VO2 max and HR recovery tests exist only in the
research-only Malaga set (16 people with 3-5 tests, 100 with 2). No open repeated lactate step tests were found. Code: `backend/atlas/datasets.py`. Driver script:
`scripts/run_p01_public_datasets.py`. Captured manifests are tested offline in `tests/atlas/test_p01_datasets.py`.

| Part | Dataset ID | Link | Files and data types | Licence | Checksums | Ran on real data |
|---|---|---|---|---|---|---|
| HRV (repeats) | `zenodo-21490601` 1.0.0 | https://zenodo.org/records/21490601 | `Measurement_data.zip`: JSON per participant, Polar H10 RR (ms) per session, "Start of the meditation" marker; 14 adults (20-25 y, not athletes), 694 usable sessions (28-62 per person); last 240 s of the seated pre-meditation baseline; dates de-identified, order kept | CC BY 4.0 | md5 from the Zenodo record API | yes: S04 (61 baselines + 1 test), S09 (57 + 1), window 0-240 s |
| Biomarkers (repeats) | `physionet-mimic-iv-demo` 2.2 | https://physionet.org/content/mimic-iv-demo/2.2/ | `hosp/labevents.csv.gz` + `hosp/d_labitems.csv.gz`: ferritin, CRP (standard), CK, 25-OH vit D, Hb with the lab's ranges; 100 **hospital patients, not athletes**; dates shifted per patient, order real; first result of the day per marker | ODbL 1.0 | SHA256SUMS.txt | yes: patients 10015860 (22 + 1), 10014354 (33 + 1) |
| HRV | `physionet-nsr2db` 1.0.0 | https://physionet.org/content/nsr2db/1.0.0/ | WFDB `.hea` + `.ecg` beat annotations (128 Hz), 54 ~24 h records; one record per person, so single mode | ODC-By 1.0 | SHA256SUMS.txt | yes: nsr001, nsr002 (300 s window from 3600 s) |
| VO2 max | `physionet-treadmill-cpet` 1.0.1 | https://physionet.org/content/treadmill-exercise-cardioresp/1.0.1/ | `test_measure.csv` (time s, speed km/h, HR bpm, VO2 and VCO2 mL/min, RR, VE) + `subject-info.csv` (age, weight kg, height, sex); 992 tests, 857 participants, 116 with 2-5 repeated tests; no test dates | Contributor Review Health Data License 1.5.0: **research use only, no sharing** | SHA256SUMS.txt | yes, private sandbox only: participants 492 and 506, athlete mode |
| Cardiovascular response | same as VO2 max | same | same file, HR and phase (warm-up, exercise, recovery walk at 5 km/h) | same | same | yes, private sandbox only |
| Lactate | `zenodo-10841412` v2 | https://zenodo.org/records/10841412 | `data_v2.zip`: 835 `.xlsx` graded exercise tests (stage, power W or speed km/h, HR, VO2, blood lactate mmol/L) + `Data_Summary.xlsx`; anonymous single tests, so single mode | CC BY 4.0 | md5 from the Zenodo record API | yes: A537 (cycling), A45 and A1042 (running) |
| Biomarkers | `cdc-nhanes-2017-2018` | https://wwwn.cdc.gov/nchs/nhanes/continuousnhanes/default.aspx?BeginYear=2017 | SAS XPT: FERTIN_J ferritin ng/mL, HSCRP_J hs-CRP mg/L, CBC_J haemoglobin g/dL, VID_J 25(OH)D nmol/L, BIOPRO_J CK IU/L; no exam dates, no reference ranges | US public domain | none published; file must start with the XPT `HEADER` | yes: SEQN 93705, 93706 |
| Lactate + biomarkers (repeats, SYNTHETIC) | `atlas-synthetic-p01` 1 | shipped in `backend/atlas/fixtures/synthetic_p01/`, made by `python -m backend.atlas.synthetic` (fixed seeds) | Lactate: 3 synthetic athletes x 5 Trinity-style step tests (rest + 3-min stages, lactate 0.1 mmol/L, HR). Labs: 3 synthetic athletes x 5-7 morning fasted panels, some draws in other units, CRP `<0.6`. **Not real people**: `# synthetic: true`, SYNTHETIC DATA banner. Owner asked for it 2026-12-05 because no open data repeats these parts for one person | CC0 1.0 (generated) | SHA-256 recorded; a test checks the files match the generator | yes: SL01-SL03 (4 + 1), SB01-SB03 (4-6 + 1) |

Real-data cross-checks: Trinity A537 2 mmol/L 217.8 W (lab 222 W, graphical method), Dmax 230.1 W (lab Tlac 232 W,
segmented regression); A45 15.22 km/h (lab 15.2); A1042 20.22 km/h (lab 20.2). NHANES values match the raw XPT.
Real data found two bugs, both fixed and tested: PhysioNet answers file requests with a 302 to S3, which the connector
read as an empty body; and chest-strap HR dropouts (for example 160 to 124 bpm for 12 s at the end of exercise) gave
negative HR recovery.

## P03 Biomechanical: gait and running (stacked on P01, owner request 2026-12-05)

Goal: running footage of one athlete gives a personal movement baseline (at least 2 earlier sessions), and each new
session is compared with it. Engine `atlas-gait/1.0.0` (`backend/atlas/gait.py`), one adapter for the `gait` part.

| Spec section | Feature | Status |
|---|---|---|
| 13 | Side-view running video (MP4/MOV/AVI/M4V/WEBM, up to 200 MB): MediaPipe Pose Landmarker (Apache-2.0 model, downloaded on first use and pinned by SHA-256), VIDEO mode, frames scaled to 960 px wide, analysed part set by start (s) and length (4-60 s, default 20 s); landmarks cached next to the video. Model files checked against SHA-256 (full model hash cross-checked with the host's published MD5). Measured on the preview server: about 0.6 s of compute per video second (full model) | implemented/tested (no-runner video refused with a reason). Needs system libraries `libgl1 libegl1 libgles2 libglib2.0-0` (missing on python:3.13-slim: the production boot script must install them; without them uploads get a clear message to use a pose CSV) |
| 13 | Pose landmark CSV (template `gait_pose_landmarks_template.csv`): same 2D processing as video; pixel or normalised coordinates | implemented/tested |
| 13 | 2D metrics: cadence, stride time, contact time and duty factor (only at >= 50 frames/s), knee flexion at contact and peak in stance, hip extension relative to the trunk, trunk lean, foot angle at contact with Altman & Davis strike class, pelvis vertical oscillation in % of leg length (uncalibrated video: no cm), signed symmetry index for step time and knee flexion (only with both legs well tracked) | implemented/tested: hand-built pose with exact angles, synthetic runners with known settings |
| 13 | Gait events: Zeni et al. 2008 heel-forward candidate, then touchdown and toe-off from foot height (lowest foot point within 2 % of leg length of the ground level); 2nd-order zero-lag Butterworth 8 Hz (or 0.4 x fps) | implemented/tested. Known bias: contact time about 1-3 frames long (+20-50 ms at 60 fps) |
| 13 | Report: 8 sections, test vs baseline knee and hip curves over the gait cycle (baseline mean +-1 SD), stride table, quality notes (fps, far leg hidden, few strides), declared speed compared between sessions, no injury diagnosis | implemented/tested |
| 12 | Video 2D values (`.pose2d`) and lab 3D values (`.mocap3d`) have separate metric IDs and are never pooled; compare like speed, task and conditions (protocol per shelf) | implemented/tested |
| 18 | Running Injury Clinic kinematic dataset (figshare 24255795, CC BY 4.0, code MIT): runners with repeat visits; one run per visit closest to that runner's median speed (within 0.25 m/s); the 22.7 GB zip is read by byte ranges (size check, zip directory, one Deflate64 member with CRC-32 check), only the lab's descriptive variables are kept; signs follow the dataset's `gait_steps.m`. Peak pelvic drop is shown per leg as published but not compared (the pelvis frontal angle is one signal, so left and right peaks carry mirrored signs) | implemented/tested offline; run on the preview |
| 18 | `atlas-synthetic-p03`: 3 labelled SYNTHETIC runners x 5 sessions of 60 fps side-view pose tracks (cadence retraining, stable, left calf strain story). No open video of one runner filmed on several days exists | implemented/tested |
| 13 | Running-form reference (owner request 2026-12-05: compare coach videos with footage of model form). Every P03 report (single video or longitudinal) gets "Comparison with the running-form reference": (a) published values of 97 trained runners at 10-12 km/h (Folland et al. 2017, mean +- SD) for cadence, contact time, duty factor, peak knee flexion, trunk lean and foot angle, with what the research says and that it conflicts in places (Moore 2016 review, Heiderscheit et al. 2011, Souza 2016); vertical oscillation and hip extension get the direction of evidence only (no comparable number); (b) reference footage: shelves with role `reference` (any athlete, whole workspace) are analysed with their own default settings, and the session is compared with their mean +- SD (z, "outside" beyond 2 SD; SD floored at the repeat precision of video measures) plus knee/hip curves against the reference band. Reference shelves never count as personal baselines. Stated as a reference, not a target or diagnosis | implemented/tested |
| 18 | Reference footage: no openly licensed side-view clip of one runner in model form was found that tracks reliably (18 clips tested from Mixkit, Pexels and Wikimedia Commons: slow-motion stock clips stored at 24 fps, front or oblique views, treadmill rails hiding the legs, or race footage with several runners where tracking jumps between people). `atlas-synthetic-p03` therefore adds REF01-REF03: labelled SYNTHETIC reference runners built to the published typical values, one clip each, until the coach uploads real reference clips | implemented/tested |
| 13 | Overground footage: ground level and leg length are taken within +-0.6 s, so a runner passing a still camera works; contacts not confirmed by foot height fall back to the Zeni frame (no contact time for that stride). Implausible tracking (pelvis oscillation > 25 % of leg length or step-time asymmetry > 25 %) sets quality to limited with a note | implemented/tested |
| 18 | Planned, shown but refused: C3D/TRC motion capture, foot/pelvis IMU (Stryd, RunScribe, Garmin running dynamics), force plate / instrumented treadmill | planned |

## P04 Endurance and performance: strength, sprints, endurance (owner request 2026-12-05)

Goal: three sections, each with a personal baseline (at least 2 earlier sessions, no upper limit) and one testing
session per round. One adapter per part: `atlas-strength/1.0.0`, `atlas-sprint/1.0.0`, `atlas-endurance/1.0.0`
(`backend/atlas/strength.py`, `sprint.py`, `endurance.py`; shared intake `perf_common.py`). P03 stays the general
gait measurement; P04 is about performance.

| Spec section | Feature | Status |
|---|---|---|
| 13 | Inputs only (owner correction 2026-12-05 18:48Z): no CSV logs or templates in P04, no "+ Upload data" or shelf buttons on P04 parts. "+ Enter baseline session" / "+ Enter testing session" store the typed values as one JSON entry (`p04.<part>/1`) on a new shelf; baseline and testing are entered the same way; a failed check deletes the new shelf. A CSV dropped on a P04 shelf is refused unless it is a pose landmark file (used only by SYNTHETIC athletes in place of a video) | implemented/tested |
| 13 | Sprints and endurance REQUIRE the video of the athlete running: the form will not save without it and the adapter refuses an entry without one ("has no video"); a video that cannot be tracked still keeps the typed values, with a note | implemented/tested |
| 13 | Video and quality: the video is checked (format, frame rate, length) when the session is saved; pose tracking (P03 engine) runs when the part is processed, which for a testing session now starts on save. A low frame rate only removes contact time (endurance < 50 fps) or all video values (sprint < 60 fps); the typed distance/time stay comparable. Too-short or implausible tracking drops the video values with a note, never the typed values (checked with a 31 fps phone screen recording, privately) | implemented/tested |
| 12 | Saving a TESTING session in the entry form starts processing straight away (owner 2026-12-05): validate, then an athlete job for that part; the banner says when the report is ready, or why it was not processed (fewer than 2 baselines of the same exercise / event / session type) | implemented (checked in the browser) |
| 13 | Strength: exercise dropdown (19 lifts + "other") and the weight (kg), optional reps. "Weight lifted" is the main value compared with the baselines (pull-up, chin-up, dip: the added weight). Only with reps: e1RM Epley and Brzycki from the best set with <= 10 reps possible (reps + reps in reserve, Zourdos 2016 RPE scale; Mayhew 2008 on accuracy), Olympic lifts and body-mass lifts without body mass: no e1RM. Relative strength, volume load and total reps only when an imported entry carries body mass or several sets. The exercise is the compatibility key | implemented/tested (known answers) |
| 13 | Sprints: time, average speed; acceleration profile from >= 3 timed positions (Samozino et al. 2016 simple method: vmax, tau, F0, V0, Pmax, RFmax, DRF; air drag with height and body mass, else left out and stated; optional time offset); flying start, hand timing and < 30 m are handled with notes or limited quality. Sprint video (P03 engine) only at >= 60 frames/s: step frequency, contact and flight time, step length (vmax / step frequency, only for the maximal-velocity phase), trunk lean, knee at contact. Protocol = distance_start_timing | implemented/tested (model recovers known vmax/tau; F0 = vmax/tau without drag) |
| 13 | Endurance: speed and pace; running economy as oxygen cost (ml O2/kg/km) only when a gas analyser's steady-state VO2 is entered at a submaximal effort with RER < 1 (Barnes & Kilding 2015); otherwise a labelled heart-rate PROXY (metres per heartbeat, kind `proxy`; Vesterinen et al. 2014 context); Riegel 10 km equivalent for races/time trials of 1.5-42.2 km; optional running video: cadence, step length, contact time, duty factor, vertical oscillation, trunk lean, peak knee flexion, each with what Folland 2017 / Moore 2016 say about economy. Protocol = effort_run_surface | implemented/tested |
| 12 | Athlete run: one comparison per protocol (latest testing shelf of each exercise / event / session type, each against its own baselines); the report shows the compared key in the title and section 2 | implemented/tested |
| 18 | `atlas-synthetic-p04`: labelled SYNTHETIC athletes, 5 sessions each: ST01-ST03 (back squat, bench press, weighted pull-up; weight only, like the form), SP01-SP03 (30 m with 5/10/20 m gates from the Samozino model, 120 fps pose CSV), EN01-EN03 (road runs with HR; EN03 treadmill with gas analyser). No open dataset has repeated strength, sprint and run sessions of the same athletes | implemented/tested |
| 13 | Running economy for sprints: stated as not applicable (no steady state, largely anaerobic); force-orientation and step measures shown instead (Morin et al. 2011) | implemented/tested |
| 18 | Planned, shown but refused: velocity-based training devices, radar/laser speed traces, watch FIT/GPX files; P04 workload and agility parts | planned |

## P05 Recovery and readiness: sleep, wellness, soreness, perceived recovery, morning heart check (owner request 2026-12-05)

Typed inputs only (owner preference from P04): no files or CSV. One adapter per part in `backend/atlas/recovery.py`
(`atlas-sleep-typed/1.0.0`, `atlas-wellness/1.0.0`, `atlas-morning-heart/1.0.0`); entry JSON `p05.<part>/1`. At least 2
baselines (unlimited), 1 testing morning per round; saving a testing session starts the comparison.

| Spec section | Feature | Status |
|---|---|---|
| 13 | Sleep: bedtime, wake time, optional hours asleep, time to fall asleep, awakenings, 1-5 quality, where slept (protocol night_home / night_away / night_altitude). Time in bed, total sleep, efficiency, latency, awakenings, quality, midpoint. Population guidance shown as context only (Hirshkowitz 2015, Ohayon 2017, Walsh 2021); no diagnosis | implemented/tested (known answers) |
| 13 | Wellness: McLean et al. 2010 five items 1-5 (fatigue, sleep quality, soreness, stress, mood), total 5-25; items rated 2 or lower get a "talk with the athlete" note (Saw et al. 2016 on subjective measures) | implemented/tested |
| 13 | Muscle soreness (owner 2026-12-05 19:47Z): 0-10 perceived soreness scale, 0 not sore - 10 severely sore (Sikorski et al. 2013), overall required, legs and upper body optional; protocol pss_0_10; higher = more sore. Limits cite Nosaka 2002 (soreness is not muscle damage) | implemented/tested |
| 13 | Perceived recovery: Perceived Recovery Status scale 0-10 (Laurent et al. 2011; 0 very poorly recovered / extremely tired, 5 adequately, 10 very well recovered / highly energetic), protocol prs_0_10; 0-2 gets a "talk with the athlete" note. Module id `perceived_recovery` | implemented/tested |
| 13 | Every P05 stat gets a trend graph (baselines, test dot, personal range band) and the test z score in its caption; the z caption is generic (`render.trend_chart`) so other pipelines' trend graphs show it too | implemented/tested |
| 13 | Morning heart check: resting HR on waking, optional RMSSD from an app, ln RMSSD (Plews et al. 2013), position as compatibility key; raw RR/ECG stays in P01 HRV (linked as "HRV / RHR trends") | implemented/tested |
| 13 | Readiness: no composite score (none validated); each report explains this and every marker is shown against the athlete's own range. The "Recovery / readiness" overview part stays planned | planned (by design) |
| 18 | `atlas-synthetic-p05`: SYNTHETIC RC01 (short sleep before the test morning), RC02 (stable), RC03 (after a recovery week), 7 mornings x 5 parts (RC01 test also very sore + PRS 2; RC03 less sore + PRS 9) | implemented/tested |
| 18 | Lab hypnograms (Sleep-EDF, EDF reader drafted and paused) and wearable sleep exports | planned |

## Not in this release

| Item | Status |
|---|---|
| P05 lab hypnograms (Sleep-EDF), wearable sleep exports, readiness overview | planned (typed P05 parts are implemented) |
| P04 workload and agility; P06–P09, P11 adapters | listed in the atlas as planned (spec P2) |
| App connectors (Garmin, WHOOP, Oura, Strava, Polar, TrainingPeaks) | blocked: need provider approval and credentials |
| Organization membership, consent and authorization checks | deferred. Owner decision 2026-11-27: no login/password in the app |
| Optional AI team summary | deferred (teams are analyzed athlete by athlete) |
