# Exercise videos paired with watch workouts

Owner 2026-12-26: "Heart rate data from garmin to be matched with videos from dropbox based on the titles of the activities, the
dates of the uploads, and the actual data patterns." Exercise videos and Garmin workouts only; blood work and EEG come later.

    Garmin -> Intervals.icu -> workout, title, notes, heart rate  \
                                                                    pair -> P03 movement part -> analysis -> digital twin (PR 32)
    phone  -> Dropbox folder -> video, its own filming time        /

## What the athlete writes
`Training - Trial 1 - Sprint` as the title of the workout, or on a line of its notes: Training or Competition, the trial number
of that day, then Sprint, Endurance or Lift. Lifts go on the lines below. One watch recording per trial. The video needs no name;
a video named with the same label can also be paired when its filming time was lost.

## Rules (`connectors/pairing_rules.py`, `atlas-video-pairing/3`)
Owner 2026-12-27: "dont make the video recordings based on the time, make them based on seconds". A watch can be hours off, so the time of
day is the last evidence and is switched off for a day as soon as an answer of the coach, or the gaps, show that the clocks disagree.
All videos of a day are looked at together. Strongest first:
| What is known | Result |
|---|---|
| The file name carries the same label as exactly one workout that day | matched |
| The seconds between the videos of a day are the seconds between its workouts, the lengths agree within 30 s, every video or every workout of the day is accounted for, and no other shift fits two of them (sets at even gaps never pass) | matched |
| Only two recordings: as above, the gap within 10 s, and the clock does not point to another workout | matched |
| One video the coach confirmed, and another with the same shift and alike length | matched |
| The same with lengths that differ more, a start typed to the minute, or workouts of the next day | suggested |
| Two answers with equally many agreeing gaps | not used |
| Filmed while exactly one workout was recorded (60 s of slack), and nothing shows that the clocks disagree | matched |
| Any of these, but label, sport or movement on the watch contradicts it | a person checks |
| As many videos as workouts are left that day: first to first, second to second | suggested |
| Only the day, one workout / several | suggested / a person chooses |
| Only the upload day | suggested at most, never matched by itself |
| Nothing that day | waits, and is tried again when a workout or video arrives |

- The gaps count only for recordings of alike length (within 120 s), one per trial: the start of a whole session says nothing about a clip.
  A clip that the clock puts in a short workout another video already has is asked about. Allowance 20 s, because phone and watch are not started equally far apart each time. Chosen before any real evening was tried; not validated.
- Workouts that began after the video arrived are left out, and so is a workout shorter than the clip.
- Watch data only stops an automatic match (standing still while a run was filmed). Heart rate is not used to pair: it lags.
- Step rhythm of the analysed video against the watch is shown as supporting information (limit 3 per minute, as in MOVEMENT_SESSIONS.md).
- A person's choice is never changed by a later check. No confidence percentage is given, because nothing here was tested on enough real videos.
- iPhone videos state their start. Other phones state one UTC time without saying whether it is the start or the end, so both are considered.

## Heart rate
`Intervals.samples()` asks for time, heart rate, speed and cadence of workouts that carry a label or fall on the day of a video
(10 per check, 5 tries). Not the route. Samples whose clock does not fit the workout are refused. Stored encrypted in the gateway like
every other signal, under the athlete's consent; a coach sees them only when the athlete shares "body and health".

## Start of the exercise (`connectors/start_align.py`, `atlas-start/2`)
Second X of the video, where the exercise begins, is second Y of the watch recording, where it begins. Heart rate is read in seconds from
there. The time of day is never used for this, also not as a fallback: without a start only the whole workout is shown.
- In the video: body tracking on this server (no AI provider) at 15 pictures a second, first 300 s, once per clip, one clip at a time.
  Running starts at the first of steady steps (130 to 240 a minute, 5 s or longer); lifting at the first of 3 or more similar repeated movements.
- On the watch: the first lasting running cadence, or speed.
- `aligned` when both starts are clear and each recording has one run. Where both have the stop, it must give the same gap within 5 s (a short run: a
  quarter of it); where one does not, that is said. The 6 s allowance is a guess for how late a watch shows pace, not a measurement.
- `assumed` for a lift: Garmin gives only heart rate, which rises late, so a start cannot be read from it. The rule agreed with the athlete is: press
  start on the watch as the first repetition begins. Second 0 of the watch is then the first repetition in the video. Shown as assumed, and used only
  when the recording is at most 60 s longer than the set. The same holds for a run without any cadence or speed.
- Otherwise `check`: shown as a suggestion, used only after a person says yes.
- "Show the video" writes the heart rate of the second shown under it (nearest sample within 2 s, nothing in between is filled in).
- Cycling and swimming: no start is looked for; a person can mark the moment.
- A person can mark one moment both recordings have. Pressing start on the watch in view of the camera is best: that is 0 on the watch.
  Their mark always wins, belongs to that workout only, and can be undone. Table `connector_starts`; `POST .../pairs/{pair}/start`.
- A workout that starts on a whole minute was probably typed by hand: its true start may be up to 60 s later, and the pairing allows for that.

## Where the video goes
A video from a connected app whose sport the watch recorded moves to P03 running, lifting, cycling or swimming, unless somebody moved
or imported it. Several clips of one day count as one occasion, so none becomes the test against the others. The coach
imports it and runs its analysis; that pose track is what the digital twin replays. The video is not copied or sent anywhere.
The clip is stored under the condition the label names (`sprint`, `endurance`, `lift_back_squat`), because clips are compared only within one
condition. The coach opens the pairs with "Match exercise videos" in the athlete's conversation, or from "From an app or file" on a pipeline page.
A first clip has nothing to compare with, so Import alone does not analyse it: press Select next to the clip on its P03 page, then Run.

## Into the pipelines by itself (`connectors/autofile.py`, owner 2026-12-27)
What an athlete sends is filed by the server, without the coach's Import, about two minutes after it arrives (`ATLAS_AUTO_FILE_WAIT_S`, so the
athlete can still move it to another shelf). `ATLAS_AUTO_FILE=0` switches it off. It covers every part, not only videos.
- Files keep the role (baseline or test) the folder gave them. New tests are analysed. An exercise video is also analysed on its own, so the
  digital twin can show a first clip, and from the start of the exercise when that was clearly seen.
- Nights and workouts of apps: once there are as many baselines as the coach asked for (3 when nobody asked) and one more, the newest is the
  test. After that every newer one is a test (at most 7 in one look). One session a day counts: the longest night, the fastest time over the
  distance. Of a history that was on file before, only the newest becomes a test. A round a coach changed is not filled up again by itself.
- A test that came before its baselines is compared when they arrive. A failed analysis is not repeated by itself; the reason is shown.
- A day an app corrects, or that the athlete types, replaces the one that went in by itself, never one a person filed. Weather that is only a
  model value waits up to four days for the station record.
- A person is still needed for: a video that is not surely matched, or matched to a lift without a name; parts with typed values; lifts read from
  a description; a refused file; anything a coach took out, or deleted on the page of a pipeline.
- The coach's window "What went in" lists all of it, takes an item out, or files it with the other role (table `connector_filings`,
  `GET/POST /api/v3/connectors/athletes/{id}/filings[/{item}]`). Reports already made are kept.
- There is no Import button (owner 2026-12-27). What still needs a person has its own button in "What went in": match a video, choose the
  lift (`POST .../filings/waiting/{ref}` with role and lift), file a video that has no workout (same route), type the values of a typed part,
  or start a comparison with fewer sessions than planned, never below two baselines (`POST .../filings/series`).
- The same file never goes in twice: files are compared by content (SHA-256). A file already in the part is taken as filed, not copied.
- No AI report is started by this.

## Following the body from the side

From the side the near leg hides the far one. Both sides are used while both are seen for 3 s or more. Otherwise only the side that is followed
longest is measured, and nothing is filled in for the other: no left/right symmetry and no pelvis rise and fall. Lifting and cycling then need
the shoulder, hip, knee and ankle of that side, not the foot; running also needs the heel and toe. A clip that still fails says how long the body
was followed and which points were seen least. Checked with SYNTHETIC body tracks only, not with a real gym or treadmill video.

## What only the athlete can answer

The top of the athlete's page lists open answers, one button each; nothing is ticked or carried over for them.

- An app connected before the wearable store existed: agree to today's text. Until then nothing of it is stored and no workout can be matched.
  After the yes the last 30 days are read again. Sharing alone does not replace this answer.
- Share, or do not share, training and body data. Matching works without it, but the coach sees no workout or heart rate until it is shared.

## Not checked
Dropbox app settings: access type "App folder" (it cannot be changed later; "Full Dropbox" would read the athlete's whole Dropbox), permissions
`files.metadata.read` and `files.content.read`, then Submit. A permission added later only counts after the athlete disconnects and connects again.

No real Garmin, Intervals.icu or Dropbox account and no real phone video was used. Garmin through Intervals.icu may be blocked by April 2027.
Strava workouts are left out (its terms). Which exercise a video shows is not recognised from the picture.

Consent: the workouts (titles, times, step rhythm) are shown to the coach only while the athlete shares their training data, and the heart rate
only while they share their body and health data. Pairing itself runs either way. A heart rate that was not ready, or not allowed yet, is asked for
again (at most 5 times). A correction by the coach also moves a clip that is not imported yet to the part of the right sport.

Lifts saved as "Cardio": watches without a strength app (the owner's Garmin, 2026-12-27) save lifts that way, and Intervals.icu can list them as
"Workout". A workout whose type names no sport counts as weight training when its label says Lift, or when its title or the sets in its notes name a
known lift ("Back Squat", "OHP", "Bench"). A plain "Cardio" session does not, and neither does a bare "Row", which can be the rowing machine: write
"Barbell Row" or add the label. A type that does name a sport, such as Run, is never overruled; the coach is asked. For P04 the title may name the
lift while the description holds only the sets ("100 kg x 5"); a person still checks them before they are filed.
- The start of the exercise was tried on a drawn SYNTHETIC runner with real body tracking, and on made-up body tracks and watch samples. Not on a real gym video or real Garmin samples.
