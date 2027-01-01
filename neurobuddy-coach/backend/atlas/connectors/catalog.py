"""Where each pipeline part can get its data from: the "From an app or file" window (owner 2026-12-08).

Every part gets one window with up to three routes. The Atlas never sees a password on any of them.

  signin   Sign in and allow (OAuth). The athlete signs in on the provider's page, the window lists the sessions and the
           coach files them. Built providers come from registry.PROVIDERS; this file adds the PLANNED ones with the
           reason they are not built (approval, the club's own key, terms).
  file     Open the app and bring the file. "Open <app>" opens the provider's real site in a new window (sites refuse
           to be framed), the coach or athlete signs in there, downloads the export and drops it in the window's + box.
           `fit` says how honest the match is:
             native    the Atlas reads this export as it comes (the part's own input list names it, or it is a plain
                       video / EDF / PDF the part already reads)
             template  export the values, then save them with the Atlas template's column names
  look     Open the app and read the values. For parts that are typed in the app (no file reader): the app opens in a
           new window next to the Atlas form.

Nothing here is fetched or parsed; it is a directory. Research and sources: the proposal doc, section "Platforms for
the pipelines without a connector" (2026-12-08).
"""
from __future__ import annotations

from .registry import PROVIDERS

# ---------------------------------------------------------------- shared entries
LABS = [
    {'name': 'US health record (Epic MyChart and other SMART on FHIR portals)', 'url': None,
     'export': 'nothing to export: the athlete connects their health record under "Connect your apps" in their Atlas, '
               'and results arrive on these shelves by themselves'},
    {'name': 'MyQuest (Quest Diagnostics)', 'url': 'https://myquest.questdiagnostics.com', 'export': 'the result report as PDF'},
    {'name': 'Labcorp Patient', 'url': 'https://patient.labcorp.com', 'export': 'the result report as PDF'},
    {'name': 'Synlab', 'url': 'https://www.synlab.com', 'export': 'the result report as PDF from your country\'s Synlab portal'},
    {'name': 'Unilabs', 'url': 'https://unilabs.com', 'export': 'the result report as PDF from your country\'s Unilabs portal'},
    {'name': 'Hospital or clinic patient portal', 'url': None, 'export': 'the lab report as PDF'},
]
LAB_NOTE = 'PDF with a text layer (not a scan or photo).'
VIDEO_APPS = [
    {'name': 'Phone or camera', 'url': None, 'export': 'the clip as MP4 or MOV'},
    {'name': 'Dartfish', 'url': 'https://www.dartfish.com', 'export': 'the clip as MP4'},
    {'name': 'Hudl', 'url': 'https://www.hudl.com', 'export': 'the clip as MP4'},
]
EEG_FILES = [
    {'name': 'Muse headband + Mind Monitor app', 'url': 'https://mind-monitor.com', 'export': 'the CSV recording (Settings > Recording Interval: Constant) into the Atlas folder in Dropbox, or the any-file box; the Atlas turns it into EDF'},
    {'name': 'Muse headband + a computer (muselsl)', 'url': 'https://github.com/alexandrebarachant/muse-lsl', 'export': 'the CSV of "muselsl record_direct", saved into the Atlas folder in Dropbox; the Atlas turns it into EDF'},
    {'name': 'IDUN Guardian earbuds', 'url': 'https://iduntechnologies.com', 'export': 'nothing by hand: the athlete connects IDUN once on their page (when FloLabs has switched it on) and finished recordings arrive by themselves'},
    {'name': 'EmotivPRO', 'url': 'https://www.emotiv.com/emotivpro', 'export': 'the recording as EDF'},
    {'name': 'OpenBCI GUI', 'url': 'https://openbci.com', 'export': 'the recording as BDF'},
    {'name': 'Lab EEG system', 'url': None, 'export': 'the recording as EDF or BDF'},
]
WATCH_LOOK = [
    {'name': 'Garmin Connect', 'url': 'https://connect.garmin.com'},
    {'name': 'Polar Flow', 'url': 'https://flow.polar.com'},
    {'name': 'Strava', 'url': 'https://www.strava.com'},
]
AMS_PLANNED = [
    {'name': 'Teamworks AMS (Smartabase)', 'url': 'https://www.teamworks.com',
     'why': "Needs the club's own API access, switched on by Teamworks for a club that uses it."},
    {'name': 'Kitman Labs', 'url': 'https://www.kitmanlabs.com', 'why': "Needs the club's own API access (Kitman customers only)."},
]
WEAR_PLANNED = [
    {'name': 'Oura', 'url': 'https://cloud.ouraring.com',
     'why': 'Oura terms forbid using API data in AI; would need a no-AI setting for this source first.'},
    {'name': 'WHOOP', 'url': 'https://app.whoop.com', 'why': 'Needs WHOOP developer approval (manual review).'},
    {'name': 'COROS', 'url': 'https://training.coros.com', 'why': 'Needs an approved COROS API application. Until then: link the watch to Intervals.icu and connect that.'},
    {'name': 'Suunto', 'url': 'https://www.suunto.com', 'why': 'Needs an approved Suunto API application. Until then: link the watch to Intervals.icu and connect that.'},
]


def _f(entries, fit, note=None, extra=None):
    return [{'route': 'file', 'fit': fit, **e, **({'note': note} if note else {}), **(extra or {})} for e in entries]


def _l(entries, what):
    return [{'route': 'look', 'what': what, **e} for e in entries]


def _p(entries):
    return [{'route': 'planned', **e} for e in entries]


# ---------------------------------------------------------------- per part: "<pipeline>/<part>"
CATALOG: dict[str, list[dict]] = {
    'P01/hrv': _f([{'name': 'Elite HRV', 'url': 'https://elitehrv.com', 'export': 'the RR-interval export'},
                   {'name': 'Kubios HRV', 'url': 'https://www.kubios.com', 'export': 'the RR-interval export'},
                   {'name': 'Polar Flow', 'url': 'https://flow.polar.com', 'export': 'the RR data of a session recorded with a chest strap'}],
                  'template', 'Save the RR intervals as CSV with an rr_ms column (one row per beat).'),
    'P01/cardio_response': _f([{'name': 'Polar Flow', 'url': 'https://flow.polar.com', 'export': 'the session as CSV'},
                               {'name': 'Garmin Connect', 'url': 'https://connect.garmin.com', 'export': 'the activity'}],
                              'template', 'Save heart rate per second as CSV with time_s, hr_bpm and phase (rest, exercise, recovery). FIT files are not read yet.'),
    'P01/vo2max': _f([{'name': 'COSMED Omnia', 'url': 'https://www.cosmed.com', 'export': 'the CPET test'},
                      {'name': 'CORTEX MetaSoft', 'url': 'https://cortex-medical.com', 'export': 'the CPET test'},
                      {'name': 'Vyntus CPX (Vyaire)', 'url': None, 'export': 'the CPET test'}],
                     'template', 'Save it as CSV with the template columns (time_s, phase, vo2_...). Native cart files are not read yet.'),
    'P01/lactate': _f([{'name': 'Lactate meter or lab sheet', 'url': None, 'export': 'the step results'}],
                      'template', 'One row per stage: stage, workload_w or speed_kmh, lactate_mmol_l.'),
    'P01/biomarkers': _f(LABS, 'native', LAB_NOTE),
    'P01/ppg': _f([{'name': 'Empatica E4', 'url': 'https://www.empatica.com', 'export': 'the session folder; upload BVP.csv'}], 'native')
               + _f([{'name': 'Shimmer ConsensysPRO', 'url': 'https://shimmersensing.com', 'export': 'the PPG channel as CSV'},
                     {'name': 'PLUX OpenSignals (BITalino, biosignalsplux)', 'url': 'https://www.pluxbiosignals.com', 'export': 'the PPG channel as text'}],
                    'template', 'Save the waveform as CSV with a "# fs_hz:" line and a ppg column.')
               + _p([{'name': 'Polar Sensor Logger', 'url': None, 'why': 'Its PPG text files (semicolon-separated, several channels) are not read yet.'}]),
    'P01/breathing': _f([{'name': 'Vernier Go Direct Respiration Belt (Graphical Analysis)', 'url': 'https://www.vernier.com', 'export': 'the run as CSV'},
                         {'name': 'PLUX OpenSignals (BITalino, biosignalsplux)', 'url': 'https://www.pluxbiosignals.com', 'export': 'the respiration channel as text'},
                         {'name': 'Hexoskin', 'url': 'https://www.hexoskin.com', 'export': 'the respiration channel as CSV'}],
                        'template', 'Save the belt signal as CSV with a "# fs_hz:" line and a resp column.'),
    'P03/emg': _f([{'name': 'Delsys EMGworks / Trigno Discover', 'url': 'https://delsys.com', 'export': 'the trial as CSV'},
                   {'name': 'Noraxon MR3', 'url': 'https://www.noraxon.com', 'export': 'the record as CSV'},
                   {'name': 'Shimmer ConsensysPRO', 'url': 'https://shimmersensing.com', 'export': 'the EMG channels as CSV'},
                   {'name': 'PLUX OpenSignals (BITalino, biosignalsplux)', 'url': 'https://www.pluxbiosignals.com', 'export': 'the EMG channels as text'}],
                  'template', 'Save the raw (not rectified) EMG as CSV with a "# fs_hz:" line and emg_left_mv / emg_right_mv columns.'),
    'P06/eda': _f([{'name': 'Empatica E4', 'url': 'https://www.empatica.com', 'export': 'the session folder; upload EDA.csv'}], 'native')
               + _f([{'name': 'Shimmer GSR+ (ConsensysPRO)', 'url': 'https://shimmersensing.com', 'export': 'the GSR channel as CSV in microsiemens'},
                     {'name': 'PLUX OpenSignals (BITalino, biosignalsplux)', 'url': 'https://www.pluxbiosignals.com', 'export': 'the EDA channel as text'}],
                    'template', 'Save it as CSV with a "# fs_hz:" line and an eda_us column (microsiemens).'),
    'P02/eeg': _f(EEG_FILES + [{'name': 'BrainVision or EEGLAB', 'url': None, 'export': '.vhdr with .eeg and .vmrk, or .set with .fdt'}], 'native')
               + _p([{'name': 'Muse', 'url': 'https://choosemuse.com', 'why': 'A direct connection from the headband needs a Muse licence. Recordings from Mind Monitor and muselsl are read.'},
                     {'name': 'Neurosity Crown', 'url': 'https://neurosity.co', 'why': 'Raw EEG only through its SDK; needs a small helper app.'}]),
    'P03/gait': _f(VIDEO_APPS, 'native', 'Side view, whole body in frame, camera still at hip height.')
                + _p([{'name': 'OpenCap', 'url': 'https://app.opencap.ai', 'why': 'Its kinematics files (.mot) are not read yet; its videos are stored by Stanford in the US.'},
                      {'name': 'Kinovea', 'url': 'https://www.kinovea.org', 'why': 'Its trajectory CSV is not the pose-landmark CSV this part reads yet.'},
                      {'name': 'Stryd / RunScribe', 'url': None, 'why': 'Foot-pod files need device samples and validation first.'}]),
    'P03/lifting': _f(VIDEO_APPS, 'native', 'Side view of the lift, whole body in frame, camera still at hip height.'),
    'P03/cycling': _f(VIDEO_APPS, 'native', 'Side view of the rider on the bike, whole body in frame, camera still.'),
    'P03/swimming': _f(VIDEO_APPS, 'native', 'Above-water side view, camera still, at least 3 full strokes (stroke rate only).'),
    'P04/strength': _l([{'name': 'TrainingPeaks', 'url': 'https://www.trainingpeaks.com'}], 'the exercise, weight and reps')
                    + _p([{'name': 'Hawkin Dynamics', 'url': 'https://www.hawkindynamics.com', 'why': "Needs the club's own API token and a jump-test part (planned)."}]),
    'P04/sprint': _f(VIDEO_APPS, 'native', 'Side-on, camera still, 60 frames/s or more; the time is typed in the form.'),
    'P04/endurance': _f(VIDEO_APPS, 'native', 'Side view; distance, time and heart rate are typed in the form.')
                     + _l(WATCH_LOOK, 'distance, time and mean heart rate'),
    'P05/sleep': _l([WEAR_PLANNED[0], WEAR_PLANNED[1]], 'bedtime, wake time and hours asleep') + _p(WEAR_PLANNED),
    'P05/wellness': _p(AMS_PLANNED), 'P05/soreness': _p(AMS_PLANNED), 'P05/perceived_recovery': _p(AMS_PLANNED),
    'P05/morning_hr': _f([{'name': 'Polar Flow', 'url': 'https://flow.polar.com', 'export': 'the RR export of the morning recording'},
                          {'name': 'Polar Sensor Logger (Android app)', 'url': None, 'export': 'the RR or ECG text file'},
                          {'name': 'Elite HRV', 'url': 'https://elitehrv.com', 'export': 'the RR export'},
                          {'name': 'Kubios HRV', 'url': 'https://www.kubios.com', 'export': 'the RR export'}], 'native'),
    'P05/sleep_study': _f([{'name': 'Sleep lab', 'url': None, 'export': 'the signal EDF and the scored hypnogram'}], 'native'),
    'P05/recovery_blood': _f(LABS, 'native', LAB_NOTE),
    'P06/checkin': _p([{'name': 'Google Forms', 'url': 'https://forms.google.com', 'why': 'Needs Google OAuth verification; the Atlas check-in already covers it.'},
                       {'name': 'TrainingPeaks', 'url': 'https://www.trainingpeaks.com', 'why': 'Needs TrainingPeaks developer approval (commercial apps only).'}]
                      + AMS_PLANNED),
    'P07/intake': _l([{'name': 'MyFitnessPal', 'url': 'https://www.myfitnesspal.com'}], 'the day\'s foods and grams')
                  + _p([{'name': 'Cronometer (CSV) and Apple Health (export.zip)', 'url': 'https://cronometer.com',
                         'why': 'Read on the athlete\'s side: the athlete drops Cronometer\'s Daily Nutrition CSV or the Apple Health '
                                'export.zip on their Atlas page and each finished day arrives on P07. This window does not read them.'},
                        {'name': 'Cronometer / MyFitnessPal (direct)', 'url': None,
                         'why': 'No public API (partners only, checked 2026-12-14). Their days arrive through Google Health or Apple Health instead.'},
                        {'name': 'Terra / Junction (paid hubs)', 'url': 'https://tryterra.co',
                         'why': 'Would pull Cronometer and MyFitnessPal directly, from about US$399-499 a month (Terra, Dec 2026). Owner choice.'}]),
    'P08/conditions': _l([{'name': 'FlightAware', 'url': 'https://www.flightaware.com'}], 'the flight\'s departure and arrival times')
                      + _p([{'name': 'Flight lookup (AeroDataBox)', 'url': None, 'why': 'Needs a paid key (commercial use is not allowed on the free plan).'}]),
    'P09/injury_blood': _f(LABS, 'native', LAB_NOTE),
    'P09/injury_eeg': _f(EEG_FILES, 'native', 'Resting EEG, eyes closed or open.'),
    'P09/injury_screen': _l([{'name': 'VALD Hub', 'url': 'https://valdperformance.com'}], 'Nordic hamstring and hip forces')
                         + _p([{'name': 'VALD (NordBord, ForceFrame)', 'url': 'https://valdperformance.com', 'why': "Needs the club's own VALD API key."}]),
    'P11/event': _f(VIDEO_APPS, 'native', 'Optional side-view video; the time is typed or comes from a signed-in app.')
                 + _l([WATCH_LOOK[2], {'name': 'Race results site', 'url': None}], 'the event, distance and time')
                 + _p([WEAR_PLANNED[2], WEAR_PLANNED[3],
                       {'name': 'TrainingPeaks', 'url': 'https://www.trainingpeaks.com', 'why': 'Automatic sync needs TrainingPeaks developer approval. Its Workout Files export (.zip) is read.'},
                       {'name': 'Strava', 'url': 'https://www.strava.com', 'why': 'Strava lets an app show its data only to that athlete, so it connects on the athlete\'s own page and nothing from it comes here. Add the original FIT, GPX or TCX file.'}]),
}


# Whole-account exports the athlete downloads for free (exports.py reads them). Offered where their sessions land.
EXPORT_KIND = {'P05/sleep': 'sleep', 'P11/event': 'activity', 'P07/intake': 'weight'}
EXPORTS = [
    {'name': 'Apple Health', 'url': None, 'how': 'iPhone Health app: your picture > Export All Health Data (export.zip). Garmin, WHOOP, Oura, Polar and most scales sync into it.'},
    {'name': 'Garmin Connect', 'url': 'https://connect.garmin.com', 'how': 'Account settings > Data Management > Export Your Data (a zip, emailed). Single activities: Export Original (.fit).'},
    {'name': 'Fitbit (Google Takeout)', 'url': 'https://takeout.google.com', 'how': 'Choose only Fitbit, export as .zip.'},
    {'name': 'WHOOP', 'url': 'https://app.whoop.com', 'how': 'In the app: menu (bottom right), Data Export, pick the dates. WHOOP emails a link to the CSV files.'},
    {'name': 'Oura', 'url': 'https://membership.ouraring.com', 'how': "Membership Hub, Export data, Request your data (can take days). Kept out of the AI analysis (Oura's terms)."},
    {'name': 'TrainingPeaks (Workout Files)', 'url': 'https://app.trainingpeaks.com', 'how': 'Account settings, Export Data, Workout Files (a .zip of .fit or .fit.gz files).'},
    {'name': 'Polar Flow (.fit)', 'url': 'https://flow.polar.com/diary', 'how': 'Diary, open the session, Export, FIT.'},
    {'name': 'Any watch (.fit file)', 'url': None, 'how': 'The original .fit file of a session from the watch app.'},
]


def for_part(pipeline_id: str, module_id: str) -> dict:
    """The window's routes for one part."""
    key = f'{pipeline_id}/{module_id}'
    signin = [{'route': 'signin', 'provider': p.id, 'name': p.name, 'kind': kind}
              for p in PROVIDERS.values() for kind, target in p.pipelines.items() if target == key]
    rest = CATALOG.get(key, [])
    return {'part': key, 'signin': signin, 'export': EXPORTS if key in EXPORT_KIND else [], 'export_kind': EXPORT_KIND.get(key),
            'file': [e for e in rest if e['route'] == 'file'],
            'look': [e for e in rest if e['route'] == 'look'],
            'planned': [e for e in rest if e['route'] == 'planned']}
