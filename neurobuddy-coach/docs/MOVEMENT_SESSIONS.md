# One session on one clock: watch, video, weather

Request of 2026-12-26, "Athlete Movement Data Integration". One training session with everything known about it on one time
line, for one athlete, in the existing Atlas. No second backend, no second set of routes, no second copy of a signal.

**What is proven:** the parts work together on SYNTHETIC data: a generated FIT file and a drawn runner. **What is not:** no real
watch file, person, or video has been through this. The numbers from video are not validated.

## Where things are

| Part | File |
|---|---|
| Sync, nearest sample, distance, slope, cadence comparison, pilot limits (plain functions) | `backend/atlas/connectors/movement_calc.py` |
| Videos, permissions, pose job, weather, time line, unified rows, routes | `backend/atlas/connectors/movement.py` |
| FIT/TCX/GPX reading, now with laps, pauses and the decimals of cadence | `backend/atlas/connectors/recordings.py` |
| Storage of originals, signals, consents (as before) | `backend/atlas/connectors/gateway.py` |
| Pose tracking and gait calculations (P03, unchanged) | `backend/atlas/gait.py` |
| Reading a piece of an encrypted file | `backend/atlas/connectors/vault.py` `read_range` |
| Coach screen: Connected apps, Wearables, "Open the training sessions" | `v2/atlas.js`, `v2/atlas.css` |
| Athlete's yes and no: their page, "Videos and routes" | `backend/atlas/connectors/wearables.py` |
| Synthetic pilot | `python -m backend.atlas.movement_pilot [folder] [--model lite, full or heavy]` |

```
FIT / TCX / GPX / lab file / phone -> gateway (consent, original kept, units) -> signals, laps, pauses ----+
video -> own consent -> encrypted original -> pose job (MediaPipe) -> angles, step timing --- sync --------+--> time line -> coach screen
hour + nearest town -> Meteostat / MET Norway / NASA POWER ------------------------------------------------+             -> unified rows (JSON, CSV)
```

## Routes (all under `/api/v3/connectors/athletes/{aid}`)

| Route | Gives |
|---|---|
| `GET /sessions` | sessions with sample by sample data |
| `GET /sessions/{sid}/timeline` | signals, laps, pauses, slope parts, route shape, weather, videos with their sync |
| `GET /sessions/{sid}/moment?t_ms=` | what each source says at one moment, and the video picture |
| `GET /sessions/{sid}/samples`, `/samples.csv` | unified rows; the JSON also has the sources |
| `POST /sessions/{sid}/videos` | add a video (`upload`, `view`, `note`) |
| `POST /sessions/{sid}/weather` | look up the weather of those hours |
| `GET` / `DELETE /videos/{vid}`, `GET /videos/{vid}/file` | video facts, delete, play (in pieces) |
| `POST /videos/{vid}/pose` | measure up to 60 s in the background |
| `POST /videos/{vid}/sync` | say which moment of the video is which moment of the session |

## Time

- The session's clock is the watch's: milliseconds after its start in UTC. The time zone stays as the file states it.
- `session_ms = a_ms + b * video_ms`. One marked moment gives `a_ms`. Two or more can show a drift, which is used only when it
  is larger than twice its own uncertainty. Over 1 % is refused: that is slow motion or a wrong moment.
- A lap press is known to 0.5 s at best, because these files hold whole seconds. Without a measured drift, 100 ppm is allowed
  for (an assumption). Uncertainty up to 1 s over the clip is `aligned`, more is `uncertain`, and every video value says so.
- The time inside a video file only gives a first guess, always `uncertain`.
- Every signal keeps its own sampling. A moment is answered with the nearest recorded sample within 0.75 of a step, else with
  "no sample". Nothing is interpolated between watch samples. Pose tracks fill holes up to 0.15 s and are smoothed (`gait.py`).
- A new sync marks the older one as replaced. It stays on record.
- A foot pod or strap from another file joins when it ran at the same time, marked `clock_not_checked`.

## Unified row (`atlas-samples/1`)

`athlete_id` (a code, not the id or name), `session_id`, `sample_id`, `timestamp_utc`, `stream_type` (device, calculated, video,
context), `metric_name`, `value`, `unit`, `source_id`, `recording_rate_hz` (empty when the source states none),
`processing_method`, `quality_flag` (ok, out_of_range, sync_uncertain, clock_not_checked). Missing samples have no row.

Kept apart under `sources`: originals with checksum, devices, videos, pose model with its SHA-256, versions, consents, syncs.
Rows are made when asked for, from what the gateway holds. The original file and the value in its own unit do not change.

## Permissions and privacy

| What | Needs |
|---|---|
| See a session | the athlete shares Performance; heart rate also needs Biomedical |
| Store a video | the athlete's own yes to videos |
| Coach sees a video or anything measured in it | a second yes |
| Coach sees the route, the position signals, or the original file that holds them | a yes for the route |

- Taking back the yes to storing deletes the videos at once. Videos go after `ATLAS_VIDEO_KEEP_DAYS` (90, a proposal).
- Videos and pose tracks are encrypted on disk. The time line gives the route as metres from its start, not as coordinates.
- Weather services get the position of the nearest listed town, never the athlete's.
- **Only videos named SYNTHETIC are taken** until `ATLAS_MOVEMENT_REAL_DATA=1`. The name is a guard against mistakes, not a
  security control. Keep it off until login, roles and separation between coaches are built and checked: today everyone who
  can open the coach side can ask for what an athlete shares.

## What the numbers are

- Device: as recorded, unit converted. FIT and TCX running cadence is of one leg; the comparison doubles it. A GPX file does not
  say which it is, so no comparison is made.
- Calculated: distance and speed from positions when the file has none; slope per 100 m, limit 2 %.
- Video: 2D angles and step timing from one camera, side view only. Contact time needs 50 pictures per second.
- Weather: hourly, observed, model or forecast, always named. Sunlight comes from NASA POWER and is modeled. NASA POWER could
  not be reached from the build machine, so its real answer has not been seen; an unknown unit gives no value.
- Numbers side by side do not say that one causes the other. Nothing here predicts injury or diagnoses.

## Synthetic pilot, 2026-12-26

Limits were set before the run (`movement_calc.CRITERIA`, proposals for the team to confirm). 480 s FIT file, 20 s drawn video at
60 pictures per second, first lap press as sync, second as the check.

| Check | Limit | MediaPipe full | MediaPipe lite |
|---|---|---|---|
| Watch samples read wrong | 0 | 0 of 2,880 | 0 of 2,880 |
| Pictures with a body found | at least 90 % | 100 % | 100 % |
| Sync uncertainty over the clip | at most 1 s | 0.50 s | 0.50 s |
| Second press against the prediction | within 1 s | 0.00 s | 0.00 s |
| Error against the true start | inside the uncertainty | 0.40 s | 0.40 s |
| Cadence, video minus watch | within 3 steps/min, at least 10 s | 0.0 over 19 s | -0.3 over 20 s |
| Same video twice | same numbers | same | same |

A first run with a 10 s clip failed the cadence check, because only 9 s overlapped. The limit stayed and the clip was made
longer: film at least 20 s.

Drawn against measured:

| Value | Drawn | full | lite |
|---|---|---|---|
| Cadence, steps/min | 166 | 166.0 | 165.7 |
| Stride time, s | 0.723 | 0.72 | 0.72 |
| Contact time, ms | 260 | 221 | 137 |
| Peak knee flexion in contact, deg | 41.1 | 32.0 | 46.4 |
| Trunk lean, deg | 5.9 | 3.0 | 3.9 |
| Foot angle at contact, deg | 14.6 | 6.7 | -10.3 |
| Step time, left against right, % | 0 | -23 | 12 |
| Knee flexion, left against right, % | 0 | -40 | 17 |

So step timing held up, and contact time, angles and left/right did not. A drawing is not a person: this neither proves nor
rules out how good they are on people. The screen shows them as rough estimates.

## Pilot with a person (not done)

1. A consenting adult, their yes to storing and showing videos on their page, and login in place.
2. A watch that writes FIT, 1 s recording, running. Fixed camera from the side, hip height, whole body, 60 pictures per second
   or more, no slow motion, at least 20 s.
3. Press the lap button in view of the camera at the start and again near the end.
4. Add the FIT file, then the video. Mark the first press. Check where the second one falls. Measure. Read the comparison.
5. Judge by the limits above. Do not change them afterwards.

Decide about MMPose after that: only if MediaPipe fails a limit on people.

## Status

| Component | Status |
|---|---|
| FIT, TCX, GPX with laps and pauses | IMPLEMENTED, synthetic tests |
| Sync, moments, unified rows | IMPLEMENTED, synthetic tests |
| Route, video permission, encryption, deletion | IMPLEMENTED, synthetic tests |
| Coach screen | IMPLEMENTED, tried in Chromium on a computer and a phone size |
| Pose: step timing | PROTOTYPE, held up on a drawn runner |
| Pose: angles, contact time, left/right | RESEARCH, clearly off on a drawn runner |
| Foot sensor signals on the time line | IMPLEMENTED; step events from raw foot sensor data: RESEARCH |
| Weather | PROTOTYPE, the services were not called in this work |
| MMPose | RESEARCH |
| Maker APIs (Garmin, Polar, COROS) | PENDING, their approval |
| Login, roles, real data | PENDING, on hold by the person's decision |
| Pilot with a person | PENDING, consent, file and video |
| Link to FloBrain and CAIPO | PENDING, neither has a route for athlete sessions in the code read on 2026-12-26 |
