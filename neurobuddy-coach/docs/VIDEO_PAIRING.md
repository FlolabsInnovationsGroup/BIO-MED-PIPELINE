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

## Rules (`connectors/pairing_rules.py`, `atlas-video-pairing/4`)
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
| Gaps of at least three clips that agree only with twice that allowance (40 s to each side), also when the watch carries another date and the workouts sit on another day | suggested |
| The rest of a day whose clock difference is known from a match, or from the nearest day that has one | suggested |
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

- An activity that was deleted and sent again carries the name of its newest copy.
- A title "Row" or "Rows" of at most 3 minutes, on a day with other named lifts, is the barbell row. Any other "Row" stays rowing.
- A clip without a workout is filed under what it shows (running, lifting), read from the picture, and never under a sport because of its place in a list.

## Heart rate
`Intervals.samples()` asks for time, heart rate, speed and cadence of workouts that carry a label or fall on the day of a video
(10 per check, 5 tries). Not the route. Samples whose clock does not fit the workout are refused. Stored encrypted in the gateway like
every other signal, under the athlete's consent; a coach sees them only when the athlete shares "body and health".

## Start of the exercise (`connectors/start_align.py`, `atlas-start/9`)
Second X of the video, where the exercise begins, is second Y of the watch recording, where it begins. Heart rate is read in seconds from
there. The time of day is never used for this, also not as a fallback: without a start only the whole workout is shown.
- In the video: body tracking on this server (no AI provider) at 15 pictures a second, first 300 s, once per clip, one clip at a time.
  Running starts at the first of steady steps (130 to 240 a minute, 5 s or longer); lifting at the first of 3 or more similar repeated movements.
  When this quick look is not certain, the main tracker (RF-DETR, `gait.main_track`) reads the first 150 s once more, 8 pictures a second for a lift and 12 for a run. Its rough points
  (expected error up to 35 % of the trunk) count here, because this is a time and not an angle. It takes about 2 s per second of video, and only for clips without a clear start.
- Hands in front of the shoulders are often hidden, so a turning point that is seen from one side only counts too, but then the start is `unsure`. Taking the bar out of the rack and
  standing between two repetitions are not repetitions.
- Tried on a public clip of a squat: nothing found before, now 4 repetitions from 8.4 s. On 150 made-up bodies that only wander about, a clear start was wrongly found in 29 (before: 35),
  an unsure one in 32 (before: 8). An unsure start chooses the part that is measured, and never lines up the heart rate by itself.
- For a lift the movement of the bar (next section) can give the start and the end, once the lift is known.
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
What an athlete sends is filed by the server, without the coach's Import, about 15 seconds after it arrives (`ATLAS_AUTO_FILE_WAIT_S`, so that
files sent together arrive together; a video put on the page by hand waits 2 minutes, because only the athlete can move it to the right part). `ATLAS_AUTO_FILE=0` switches it off. It covers every part, not only videos.
- Files keep the role (baseline or test) the folder gave them. New tests are analysed. An exercise video is also analysed on its own, so the
  digital twin can show a first clip. A run is measured for at most 20 s, a set of a lift whole (at most 45 s), from where the exercise starts in the video to where it stops. A start that is not
  certain (another set, already running when the video begins) is good enough to choose that part; it is still never used by itself to line up the
  heart rate. Without any start, or without a workout, the first 20 s are read. A clip that went in by itself and was measured in another part is
  taken out, filed and measured again once, and so are the tests that were compared with it; the first reports are kept. The same happens once when the way videos are read changes (`body_motion.VERSION`). Of two copies of one
  file, the copy that went in first decides which part is measured.
- Nothing waits for an answer that can be guessed (owner 2026-12-27: "it all gets inputted immediately upon upload"). `ATLAS_AUTO_GUESS=0` lets
  these wait for a person instead.
  - A video the rules leave open goes in with its likeliest workout when the evidence points at one: status `guessed`, shown as "Best guess", with
    buttons to confirm it, choose another or keep none. Several equal workouts, labels that contradict each other, or only the upload day are no
    evidence: the clip goes in without a workout.
  - A clip without a workout, or of a lift nobody named, is stored as `gait_unnamed`, `lifting_unnamed` and so on, always as a baseline, and is
    compared with nothing. "What went in" offers the lifts to choose from.
  - A clip from an app becomes a test only when two baselines of the same movement are on file.
  - When a later workout, a new title or a person's answer says otherwise, a clip that went in by itself is taken out and filed again in the right
    place, and analysed again. What a person filed stays, and so does a clip
    whose original is gone from the folder (30 days after filing). The report of the first analysis is kept, so it can be a wrong one: delete it in Reports.
  - Lifts read from a description go in without a check only where the athlete is not asked anything (below), and only when every line was read
    and has a unit. Everywhere else the check stays, because the agreement at connecting promises it.
- Nights and workouts of apps: each one goes in when it arrives. The first ones are the baselines (as many as the coach asked for, 3 when nobody
  asked), the next is the first test. Of a longer history the newest is the test and the ones just before it the baselines. After that every newer one is a test (at most 7 in one look). One session a day counts: the longest night, the fastest time over the
  distance. Of a history that was on file before, only the newest becomes a test. A round a coach changed is not filled up again by itself.
- A test that came before its baselines is compared when they arrive. A failed analysis is not repeated by itself; the reason is shown.
- A day an app corrects, or that the athlete types, replaces the one that went in by itself, never one a person filed. Weather that is only a
  model value waits up to four days for the station record.
- A person is still needed for: parts with typed values; lifts read from a description, as above; a refused file; anything a coach took out, or deleted on the page of a pipeline.
- The coach's window "What went in" lists all of it, takes an item out, or files it with the other role (table `connector_filings`,
  `GET/POST /api/v3/connectors/athletes/{id}/filings[/{item}]`). Reports already made are kept.
- There is no Import button (owner 2026-12-27). What still needs a person has its own button in "What went in": match a video, choose the
  lift (`POST .../filings/waiting/{ref}` with role and lift), file a video that has no workout (same route), type the values of a typed part,
  or start a comparison with fewer sessions than planned, never below two baselines (`POST .../filings/series`). With guesses on, only the typed
  values are left of these.
- The same file never goes in twice: files are compared by content (SHA-256). A file already in the part is taken as filed, not copied.
- No AI report is started by this.

## Following the body from the side

From the side the near leg hides the far one. Both sides are used while both are seen for 3 s or more. Otherwise only the side that is followed
longest is measured, and nothing is filled in for the other: no left/right symmetry and no pelvis rise and fall. Lifting and cycling then need
the shoulder, hip, knee and ankle of that side, not the foot; running also needs the heel and toe. A clip that still fails says how long the body
was followed and which points were seen least. Checked with SYNTHETIC body tracks only, not with a real gym or treadmill video.

## Arms, trunk and legs (`body_motion.py`, `atlas-body-motion/3`, owner 2026-12-27)

Every body part is read by itself, from the frames in which its own points were seen. So a clip without feet, which failed as a whole before, still
gives arms, trunk and thighs, and the report says in how much of the clip each part was seen and what is not measured. Used by P03 (training) and P11
(competition).

| Exercise | Arms | Trunk and whole body | Lower body |
|---|---|---|---|
| Running | elbow bend and its range, upper arm swing, how far behind the trunk, swings per minute, evenness, left against right | forward lean, shoulder and hip up and down | thigh swing, knee range and deepest bend in the air, ankle range |
| Lifting, per repetition | deepest elbow bend, elbow and upper arm range, hand up and down, hand forward and back, left against right | repetitions, time down, at the turning point and up, evenness, trunk range | hip, knee and ankle range |
| Cycling | elbow bend, upper arm away from the trunk | trunk lean and rocking, shoulder and hip up and down | turns per minute, thigh, knee and ankle range |
| Swimming | how even the arm cycles are (above the water) | not measured | not measured |

Running and cycling need 5 whole strides or turns of a part, lifting 3 repetitions of alike size. The values are compared with the athlete's own earlier
clips and never flagged. They are angles as one camera sees them: a clip that was not filmed from the side says so. Checked with SYNTHETIC stick figures of
known angles, not with a real video or a motion-capture system.

## The form of the six exercises, also in poor footage (`exercise_form.py`, `pose_looks.py`, owner 2026-12-27)

Sprint, endurance run, back squat, bench press, overhead press and barbell row each have a table: phases, body parts, the values that describe them, what one
camera cannot show, and what the clip has to show. The report prints it for every clip, also the parts that could not be read, with the reason. Other lifts are
measured without this table. The sources (named in `exercise_form.py`) were read as abstracts only: they say which body parts matter, not which angle is right.

What happens to a clip before anything is measured:

1. About 4 pictures a second are searched for up to 4 people. The athlete is the one who is large, there for long and moves. Only the athlete's part of the picture is read;
   it goes along when the athlete moves past others. Frames in which the tracker was on somebody else are left out, but only when
   another person was seen at that place or the athlete somewhere else, never because the search lost sight of the athlete for a while. Sizes are judged by the trunk or the
   shoulder width, whichever is larger, because a trunk that points at the camera looks short. If two people could be the athlete, the report says so.
2. A dark picture is made brighter. That adds no information, so:
3. Every frame is read twice, as filmed and mirrored. A joint counts only where both looks agree (20 % of the trunk length) and one of them is sure.
4. Every value is also worked out from each look alone. Close = "looks agree", apart = "roughly", far apart = not given, also not in the curves and tables.
5. Under 12 grey levels between dark and light the clip is refused. In dark, grainy, blurred or washed-out clips of running only the rhythm and the trunk are given,
   because fast limbs come out a quarter to a half too small there. This holds for P03, P04 and P11.
6. Frames in which the trunk is further over than the exercise allows are left out, repetitions under 0.8 s and movements that differ more than 30 % are not counted.

7. When the shoulders are more than half a trunk length apart, the clip was filmed about 40 degrees or more off the side. Then only counts and times are given.
8. When no large movement is found, hips or shoulders that go up and down by a quarter of the trunk length at least 3 times alike count as repetitions (a row with the arm behind the plate).

First real result (2026-12-27, 7 clips of one athlete on the test version, version 39f5170): only the sprint gave values. The search lost the athlete, and frames without a
search hit were thrown away. Points 1, 7 and 8 are the correction. They were checked with SYNTHETIC bodies and drawn clips, and not yet on those 7 clips.

The start of the exercise is read again once with this (now `atlas-start/9`); a reading that fails keeps the older answer. It uses one look, because it is a time and not an angle.
Head position, heel lift and the rocking of the trunk in a run were tried and left out: drawn clips showed 10 to 30 degrees, 5 to 10 % and 4 to 14 degrees where there was next to no movement.

Limits: set with drawn SYNTHETIC clips (`synthetic_form_video.py`), not with people. Two looks that agree can share an error. A clip takes two to three times as long to read.

## Repetitions from the movement in the picture (`bar_motion.py`, `atlas-bar/2`)

Plates hide the hands, the bench hides the trunk, and a body tracker then guesses. The bar and the plates are the largest thing that moves up and down in the picture, so for
squat, bench press, overhead press, row and lifts from the floor the repetitions are also counted without any body tracker:

- Dense optical flow (OpenCV, Farneback), 10 pictures a second, long side 480 points, in cells of 16. The movement of the whole picture (a phone that shakes) is taken out first.
- Every repetition has to go the same way and back, over the same distance (25 % apart at most in a set of three, 35 % in a longer one), in about the same time (1.75 times at most), with a turn
  in the direction this lift begins with. Otherwise there is no answer, and there is none for a phone that is carried.
- Its count is used when there is one and the body tracker does not count more. When the body tracker counts more, the bar lost a part of the set (somebody walked past, or the last repetitions went less
  far): the number of the body tracker stays only when its two looks agree, otherwise no number and no times are given. The report says whether the body tracker counted the same ("bar") or not ("bar_only"). Angles still come from the body tracker alone and stay blank where it is not
  sure: each angle has to be alike in the repetitions the bar shows, and when the tracker lost a part of the set an angle counts only where both looks agree closely.
- **Since `atlas-bar/2`:** a flicker of a few pictures is smoothed away, and in a set of five or more one repetition in five may be different. When the first movement may be the weight being picked up, or the
  last one the weight being put away, the picture alone cannot tell. The number is then given only when the body tracker finds the same one. Otherwise the report says "between 9 and 10" and gives no number.
- A movement that is very small in the picture (`WEAK`) also needs the body tracker. A clear drawn clip with thin grey plates falls under this too: right by itself, and now without a number when nobody is tracked.
- As the start of the exercise it is certain only when the body was seen moving then too, or with more than three repetitions. When the body tracker is certain of another set, the start is `unsure`.
- "Down", "up" and "at the turning point" are between 10 % and 90 % of the way.
- Never used to say WHICH lift a clip shows, only for a clip that is known to be that lift.

Checked against repetitions counted by eye: four clips of one athlete and one public clip of a squat, all five right (3 to 7 repetitions each). The limits were set while looking at these clips, so
this is no independent test. Twelve drawn SYNTHETIC clips of 3 repetitions: nine right, three dark ones no answer, none wrong. Curves that only wander about: 5 to 12 in 100 look like
a set of three in 50 seconds, and about a third in 300 seconds.
Times were not checked against a stopwatch or a sensor.

## Real footage (owner 2026-12-28: "find videos off the internet that can be scanned by the scanner")

The clips are not in this repository. Tests here stay SYNTHETIC.

**Example clips, picked because they read well (no measure of accuracy).** One side view each. Counts by eye, step rates against a second method without a body tracker.

| Exercise | Source, seconds | Scanner | Check | Blank |
|---|---|---|---|---|
| Squat | zenodo.org/records/25223555, 21-33 | 3 | 3 | |
| Bench press | 25294041, 0-17 | 4 on one computer, 3 on another | 4 | elbow angle; the clip begins in the middle of the first repetition |
| Bench press, nearer to the side | 25480340, 0-14 | 3 | 3 | elbow bend is given but too large (166 degrees): the elbow points at the camera |
| Row | 25479873, 1-14 | 3 | 3 | |
| Overhead press | 25225835, 17.5-29.9 | 3 | 3 | |
| Sprint | 25223679 | 235 steps/min | 232 | everything from the feet |
| Endurance run | 25223677 | 148 steps/min | 147 | contact time, duty factor |
| Front crawl, under water | 19882319 (P002, 0-8.5; P003, 0-24) | 40.7 and 38.3 cycles/min | 40 and 38.6 | joint angles are never measured |

Credits: Ingemar Pohl, Sports Athletic, CC BY-SA 4.0 (copyright only, not the personality rights of the person shown). Swimming: Camilleri, Scicluna, Seychell, Aquilina, Montebello, Azzopardi, CC BY 4.0.
In the four lifts the camera moves slowly. The scanner does not notice that, so distances against the picture (hand and shoulder drift, hip travel) are not dependable there.

**Repetitions, sets with a known count:** MM-Fit (zenodo.org/records/7672767, CC BY 4.0; dumbbells and body weight, one room, filmed from the front, sets already cut out). Workouts w16, w18 and w19 were used
to improve the bar counter. w14, w17 and w20 were fixed as the test before anything of them was read, and were read once with the final code.

- Bar counter alone, all 25 sets of 7 to 11 repetitions: 20 right, 4 one too few, 1 no answer. It called 5 of the 24 doubtful: 3 of the right ones and 2 of the 4 wrong ones. So 19 were given as certain, and 17 of those are right.
- The whole reading, as in the app (bar counter and both trackers), on the first set of each lift, 8 sets: 8 right, and the body tracker counted the same in each. The 5 sets above that were missed or wrong are second or
  later sets and were not read this way.
- Nearly no angles in 6 of these 8, because they are filmed from the front.

**Runs and squats against motion capture:** zenodo.org/records/18377667. Only the arithmetic (`body_motion.measure`) was checked, with the body points of another tracker that come with the data at 30 pictures
a second, and not our own trackers. Even subjects, kept apart, 6 runs and 10 squat sets:

| Value | Typical error | Worst | Direction |
|---|---|---|---|
| Step rate | 0.4 steps/min | 0.8 | none |
| Elbow angle, run | 3 deg | 5 | none |
| Arm swing, run | 3 deg | 9 | none |
| Thigh range, run | 7 deg | 16 | too small |
| **Knee range, run** | **30 deg** | **36** | **too small** |
| Knee range, squat | 8 deg | 20 | too small |
| Hip range, squat | 9 deg | 26 | too small |
| Trunk range, squat | 3 deg | 9 | none |

So counts, step rate and trunk can be used, and the size of a knee or hip bend is a lower limit. How far this holds for our own trackers is not known.

**Swimming (`sport_form.swim_stroke`, `SWIM_SELDOM`).** Under water the arm is often in view for one part of the stroke only. 20 % of the frames are now enough instead of 35 %, when the arm comes back into view
in at least 8 cycles, these repeat clearly (0.6) and it is seen in the same part each time. Set on two films, so not independently checked. An arm that is seen well always comes first.
The size of the film matters. The same films at 1280 x 720 and 30 pictures a second are refused (arm in 28 % of the frames, no 8 clear cycles). P003 at 1920 x 1080 and 60 a second gives 38.1, the original (4K, 120) 38.0.
P002 is only just readable: 40.7 or 37.6 in the original, depending on where the cut begins, and refused in full HD. So film swimming in full HD with 60 pictures a second, for 20 s or longer.

## Two trackers (`pose_rfdetr.py`, `pose_looks.settle`, owner 2026-12-27: "implement the setup", one phone only)

The setting "Two trackers" is the default for every exercise video in P03, P04 and P11. MediaPipe full and lite can still be chosen.

- **RF-DETR Keypoint** (Roboflow, code and weights Apache-2.0) finds the people and reads 15 pictures a second. It gives 17 points and says how far off it expects to be.
- **MediaPipe heavy** reads every frame twice, as filmed and mirrored. It carries the movement between those pictures and is the only one with heels and toes.
- A joint counts when RF-DETR expects to be within 8 % of the trunk length, or within 20 % and MediaPipe has it at the same place. So a joint can count without MediaPipe; the
  report says how many did. A strict "both must agree" was tried: it threw away more, most of all in dark and blurred pictures, and was no more often right.
- Heels and toes count when both looks of MediaPipe agree on them and RF-DETR confirms the ankle.
- Between two pictures of RF-DETR a look of MediaPipe is used only while it stays within 20 % of the trunk of the way RF-DETR takes; one missed picture is bridged, two are not.
- "How sure" of a value now compares the two trackers instead of the two looks. Where MediaPipe is sure of a joint and has it elsewhere, that can make a value "not given".
- **Small in the picture:** RF-DETR brings every picture to 384 x 384, so an athlete who fills a quarter of an upright phone picture gets lost. When it sees somebody in less than 90 % of the
  searched pictures, it looks again in the part around everybody it did find (`nearer`), and that part is read. There it gives all its answers, and the row of answers that moves least over the
  whole clip is the athlete (`path`), so a coat on the wall is not taken for them. When the search knew the athlete among
  other people, answers elsewhere are not used; somebody who stands right behind the athlete can still be mixed up with them.
- **Counting only (`body_motion._count`):** when the two trackers together confirm too few joints for a lift, the number and the times of the repetitions may come from RF-DETR alone. Only when
  two ways of counting find the same number in one group, and never when the two trackers counted differently. Angles stay blank, and the report says so.
- **Hands below the picture:** at the bottom of a row the hands leave the picture. Then the elbow against the shoulder counts the repetitions, in the start and in the values.
- **Left and right legs mixed up:** the step rate comes from the bounce of hips and shoulders, and strides that last more than 20 % shorter or longer than that are not measured. When
  neither legs nor arms can be followed, step rate, bounce and lean are still given from hips and shoulders.
  When arms and legs clearly keep another pace than the bounce, for example because the phone moves, no step rate and no bounce is given.
- **A set that goes on after the part that was read** (at most 45 s) gets no number of repetitions, only times and angles.
- When the model file arrives on a server later, clips are read again with it. The first use after that takes long.
- When RF-DETR sees a person in less than half of the searched pictures, or its file is missing, MediaPipe reads alone as before, and the report says so.
  Drawn stick figures are such a case: RF-DETR does not take them for people.

Checked on 334 photos of one person each with hand-marked joints (COCO val2017), as they are, darkened and blurred. Wrong = further off than 20 % of the trunk. The limits were
chosen on 112 of them; these are the other 222:

| | joints that count | of these wrong |
|---|---|---|
| clear, before / now | 77 % / 89 % | 9.6 % / 3.3 % |
| dark, before / now | 67 % / 80 % | 11.8 % / 4.2 % |
| blurred, before / now | 60 % / 80 % | 14.0 % / 4.7 % |

"Before" is MediaPipe full, twice. RF-DETR learned from other photos of the same collection, so real gym videos will do worse. Nothing was compared with motion capture.

The model file (48 MB) is not in the repository and the server never fetches it: `tools/build_rfdetr_onnx.py` makes it, and it goes into the model folder (`models/` when the code
is packed for the preview). Only the file with the known SHA-256 is opened. ONNX Runtime stays below 1.29: later Linux builds send usage data to Microsoft by default.
Time on four processor cores: about 7 to 10 s per second of video, about 0.9 GB of memory. The start of the exercise (`start_align.py`) uses MediaPipe full first; movement sessions use only that.

## What only the athlete can answer

The top of the athlete's page lists open answers, one button each; nothing is ticked or carried over for them.

- An app connected before the wearable store existed: agree to today's text. Until then nothing of it is stored and no workout can be matched.
  After the yes the last 30 days are read again. Sharing alone does not replace this answer.
- Share, or do not share, training and body data. Matching works without it, but the coach sees no workout or heart rate until it is shared.

## A test server that asks the athlete nothing

`ATLAS_ATHLETE_FORM=0` (owner 2026-12-27: "get rid of the form on the athlete side for now"; default on). Only for a test server on which people use
their own data; `GET /api/v3/security/status` shows it as `athlete_form`. No age question, agreement or open answers. What an app sends is
stored and shown to the coach unless the athlete said no. An app that was connected before the wearable store is read once from the start. Nothing
is recorded as an agreement. Still in force: an answer under 18, an agreement that was taken back, every no, the text shown when an app is
connected, the face scan lock, the separate permissions for the route and for research video, and the AI, which stays off until the athlete says
yes to it. Set it back to 1 before anyone else is invited: everybody who has not answered is then asked.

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
