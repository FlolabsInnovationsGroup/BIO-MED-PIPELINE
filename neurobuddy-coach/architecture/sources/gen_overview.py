"""Archify input for the new Architecture tab, step 1 (owner 2026-12-14 07:50Z): six top nodes and their branches."""
import json, sys

REV = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else '.'
REPO = {"url": "https://github.com/FlolabsInnovationsGroup/BIO-MED-PIPELINE.git", "provider": "github",
        "link_mode": "local-only", "revision": REV}
N = 'neurobuddy-coach/'
A = N + 'backend/atlas/'
RT = A + 'connectors/routes.py'
JS = N + 'v2/atlas.js'
REG = A + 'registry.py'
S = A + 'security.py'
V = A + 'connectors/vault.py'


def src(path, a, b=None):
    return {"path": path, "line": a, "end_line": b or a}


def expl(term, app, why):
    t = f"In technical terms: {term} In the Atlas: {app} Why it matters: {why}"
    assert len(t) <= 1200, (len(t), term[:40])
    return t


# (id, label, sublabel, type, sources, term, app, why)
TOP = {
 'ui': ('UI', 'how a coach uses the Atlas', 'frontend', [src(N + 'Index.html', 1, 40)],
        "The user interface is a single-page web app: one page whose views (Input, Reports, AI Analysis, 3D Body, Architecture) "
        "switch without reloading.",
        "The coach plans tests in the Input chat, invites athletes, and reads every report and AI interpretation in one place.",
        "One clear path from a plan to an answer keeps the coach's attention on the athlete, not on the software."),
 'stats': ('Statistics', 'one engine, every pipeline', 'backend', [src(A + 'baseline.py', 1, 30)],
           "A deterministic statistics layer: each pipeline computes its metrics, then compares each one with the athlete's own "
           "baseline (mean, standard deviation and z score).",
           "Ten pipelines, from heart and brain to nutrition and competition, share the same baseline engine and report format.",
           "Every athlete is measured against their own normal, so a change means something for that person."),
 'auto': ('Automation', 'the Atlas does the routine work', 'messagebus', [src(JS, 2907, 2960)],
          "Event-driven automation: an action (an email, a join, an import, a connected app) starts the next steps by itself.",
          "Invitations, team placement, data arriving from apps, the pipeline runs and the AI report all happen without extra clicks.",
          "The coach spends time reading results, not moving files between screens."),
 'ai': ('AI', 'explains the evidence', 'cloud', [src(A + 'evidence.py', 18, 40)],
        "A large language model (Claude) that receives a structured evidence package and writes an interpretation.",
        "The AI reads every pipeline's finished statistics for an athlete and writes one integrated interpretation for the coach.",
        "It turns many numbers from many pipelines into a clear story the coach can act on."),
 'mods': ('Modifications', 'make the Atlas your own', 'frontend', [src(A + 'ui_modes.py', 19, 30)],
          "Configurable modes: saved settings that change the layout, the statistics rules or the AI's style, kept as data.",
          "Three side chats let the coach redesign the screen, set statistics rules and shape the AI's way of writing.",
          "Each coach can fit the Atlas to how they work without changing its code."),
 'sec': ('Security', 'protects athlete data', 'security', [src(S, 1, 30)],
         "A layered security model (defence in depth): encryption, strict browser rules, signed links and limits, each covering "
         "a different kind of attack.",
         "Athlete health data is encrypted, links are secret and hashed, and every page tells the browser exactly what may run.",
         "Health data is sensitive. Several independent layers mean one mistake does not expose an athlete."),
}

KIDS = {
 'ui': [
  ('ui-plan', 'Plan', 'Input chat', 'frontend', [src(JS, 2713, 2720)],
   "A conversational form (guided intake): a chat that asks one question at a time and stores each answer as structured data.",
   "In the Input chat the coach creates the team and chooses how many baseline and test sessions each pipeline needs.",
   "Planning by answering simple questions is faster than filling in a long form."),
  ('ui-email', 'Email', 'athletes get the team ID', 'frontend', [src(RT, 1707, 1730), src(A + 'mailer.py', 71, 80)],
   "Transactional email over SMTP, plus an 8-character team ID (join code) the coach can make, replace or cancel.",
   "The coach emails athletes the team ID so each one can join the team by themselves.",
   "Athletes are added without the coach typing anyone's details."),
  ('ui-join', 'Join', 'athlete enters the code', 'frontend', [src(RT, 1860, 1870)],
   "A join endpoint (POST /api/v3/join) that checks the team ID and creates the athlete's record.",
   "The athlete types the team ID and their name, and receives their own private Atlas link.",
   "Joining takes one step for the athlete and none for the coach."),
  ('ui-team', 'Team', 'added automatically', 'frontend', [src(RT, 1870, 1890)],
   "Automatic assignment: the new athlete record is linked to the team that owns the code, and the team's plan is sent.",
   "The athlete appears under the team at once, with the instructions the coach planned for that team.",
   "The roster stays complete and organised with no manual sorting."),
  ('ui-form', 'Analyse', 'form runs the pipelines', 'frontend', [src(A + 'connectors/athlete_form.py', 35, 100), src(JS, 2940, 2956)],
   "A typed athlete form whose fields map to pipeline inputs; each submitted section starts that pipeline's run.",
   "Whatever the athlete adds on their form is filed on the right shelf and run through the matching pipelines.",
   "Data turns into statistics as soon as it arrives."),
  ('ui-ai', 'Interpret', 'integrated AI report', 'frontend', [src(A + 'api.py', 1962, 2002)],
   "An automatic AI job that waits until every pipeline run for the athlete has finished, then makes one report.",
   "The coach receives an integrated AI interpretation that brings all of the athlete's pipelines together.",
   "The coach sees the whole picture of the athlete, not ten separate reports."),
 ],
 'stats': [
  ('st-p01', 'P01 Physiological', 'HRV · VO2 · lactate · blood · PPG', 'backend', [src(REG, 23, 32)],
   "Heart and lung physiology: heart-rate variability (RMSSD, SDNN, DFA alpha1), heart-rate recovery, VO2 max, lactate "
   "thresholds, blood biomarkers, pulse waveform (PPG) and breathing.",
   "Inputs: RR-interval or ECG files, heart-rate series, lab exercise tests (CPET), lactate steps, lab blood reports, PPG and "
   "respiration-belt recordings.",
   "These are the foundations of fitness and recovery that most other pipelines build on."),
  ('st-p02', 'P02 Neural & cognitive', 'EEG: oddball · motor · sleep', 'backend', [src(REG, 33, 38)],
   "Electroencephalography (EEG): band power and event-related measures from the Neuro-Buddy engine.",
   "Inputs: EEG recordings from oddball, motor-imagery, sleep or unspecified sessions.",
   "Brain activity shows focus, fatigue and sleep quality that the body's numbers cannot."),
  ('st-p03', 'P03 Biomechanical', 'video form · surface EMG', 'backend', [src(REG, 39, 46)],
   "Movement analysis from pose estimation on video, and muscle activation from surface electromyography (EMG).",
   "Inputs: side-view video of running, lifting, cycling or swimming, and surface EMG recordings.",
   "Good movement and balanced muscles make training efficient and lower injury risk."),
  ('st-p04', 'P04 Endurance & performance', 'lifts · sprints · runs · video', 'backend', [src(REG, 47, 54)],
   "Performance testing: estimated strength (1RM), sprint speed and acceleration, and endurance pace.",
   "Inputs: exercise and weight per session, sprint distance and time (with optional video), run distance and time.",
   "These are the outcomes training is meant to improve."),
  ('st-p05', 'P05 Recovery & readiness', 'sleep · wellness · HRV · PSG', 'backend', [src(REG, 55, 70)],
   "Recovery monitoring: sleep, wellness and soreness scales, morning heart rate and HRV, sleep studies (PSG) and recovery "
   "blood markers.",
   "Inputs: typed morning check-ins, sleep-study EDF files with hypnograms, and recovery blood results.",
   "Progress is made during recovery, so knowing how well an athlete recovers guides the next session."),
  ('st-p06', 'P06 Psychological', 'BRUMS · DASS · WHO-5 · EDA', 'backend', [src(REG, 71, 78)],
   "Validated questionnaires (BRUMS mood, DASS-21 stress items, WHO-5 wellbeing) and electrodermal activity (EDA).",
   "Inputs: the emailed mood, motivation and stress check-in, and resting skin-conductance recordings.",
   "Mood and stress shape training and performance as much as the body does."),
  ('st-p07', 'P07 Nutrition & metabolic', 'weight · body fat · foods', 'backend', [src(REG, 79, 84)],
   "Nutrient analysis: energy, macronutrients, vitamins and minerals computed from USDA FoodData Central.",
   "Inputs: body weight, body fat % and each day's foods with grams, typed or from connected food apps.",
   "Fuel and body composition decide whether training can be absorbed."),
  ('st-p08', 'P08 Environment & context', 'weather · altitude · flights', 'backend', [src(REG, 85, 90)],
   "Environmental load: temperature, humidity, heat index, estimated WBGT, wind, altitude, and time zones crossed (jet lag).",
   "Inputs: where the athlete trains (weather from MET Norway or typed) and their last flight.",
   "Heat, altitude and travel explain changes that would otherwise look like fitness changes."),
  ('st-p09', 'P09 Injury prevention', 'blood · EEG · screening tests', 'backend', [src(REG, 91, 100)],
   "Injury-related markers: blood markers, resting EEG and screening tests with published links to injury.",
   "Inputs: lab blood reports, resting EEG, Nordic hamstring force, hip strength ratio, hop symmetry, Y-balance, reaction time.",
   "Spotting a change early gives the coach time to adjust before an injury happens."),
  ('st-p11', 'P11 Competition', 'event times · lifts · video', 'backend', [src(REG, 106, 112)],
   "Competition analysis: performance per sport and event, with the same video engine as P03.",
   "Inputs: time over a distance (running, cycling, swimming, rowing) or weight lifted, with optional side-view video.",
   "Competition is where all the other pipelines pay off."),
 ],
 'auto': [
  ('au-email', 'Emails', 'athletes join with a code', 'messagebus', [src(RT, 1736, 1745), src(A + 'mailer.py', 71, 80)],
   "Automated email: the team plan and instructions are sent as soon as an athlete joins with the team code.",
   "Athletes join with the code the coach provides and receive their instructions and private link automatically.",
   "Every athlete gets the same clear instructions, on time, without the coach writing them each time."),
  ('au-conn', 'Connectors', 'apps send data in', 'messagebus', [src(A + 'connectors/catalog.py', 1, 30)],
   "API connectors (OAuth 2.0 and webhooks) that receive recordings from apps and devices such as Polar, Garmin, Withings, "
   "Wahoo, Concept2, Intervals.icu, Dropbox and food apps.",
   "Athletes connect their apps once; new recordings arrive in their Atlas folder by themselves.",
   "Data flows in continuously instead of being uploaded by hand."),
  ('au-import', 'Import', 'runs statistics and AI', 'messagebus', [src(JS, 2907, 2960), src(A + 'api.py', 1962, 2002)],
   "One-click batch import that queues every pipeline run and then triggers the automatic AI report.",
   "When the coach clicks Import, the statistics layer and the AI layer run automatically.",
   "One click turns new athlete data into finished reports and an interpretation."),
 ],
 'ai': [
  ('ai-obj', 'Object reception', 'structured evidence package', 'cloud', [src(A + 'evidence.py', 235, 305)],
   "The AI receives a structured JSON object (the evidence package): every finished statistic, baseline and flag, with a "
   "content hash.",
   "Each AI report is built from the same deterministic object the reports show, so the AI explains numbers it was given.",
   "The interpretation is anchored to real results, and every number can be traced back."),
  ('ai-prompt', 'Specific prompting', 'peer-reviewed research only', 'cloud', [src(A + 'research.py', 1, 25), src(A + 'evidence.py', 68, 73)],
   "A constrained prompt with a checked research library: the AI may cite only studies whose DOI was verified against "
   "Crossref and PubMed.",
   "When the AI explains what a value may mean, it draws only on peer-reviewed studies from the Atlas research library.",
   "Coaches get explanations grounded in published science."),
  ('ai-context', 'Context', 'reads all pipelines together', 'cloud', [src(A + 'evidence.py', 36, 37), src(A + 'evidence.py', 94, 96)],
   "Cross-pipeline analysis: the prompt asks for each pipeline's statistics in detail, then an integrated section on where "
   "the pipelines agree and disagree.",
   "The AI analyses the statistical data in detail across the different pipelines and explains what they mean together.",
   "Seeing how sleep, stress, load and performance connect is the insight a single test cannot give."),
 ],
 'mods': [
  ('md-ui', 'UI explanation and designer', 'guide + layout modes', 'frontend', [src(A + 'ui_modes.py', 19, 70)],
   "A site guide that answers with screenshots, and layout modes: saved, validated layout settings (move, hide, restyle) for "
   "a selected area.",
   "The coach can ask how to do something, or describe how a part of the screen should look and save it as a mode.",
   "The Atlas explains itself and adapts to each coach's way of working."),
  ('md-stats', 'Statistics chat', 'Atlas versions', 'frontend', [src(A + 'versions.py', 84, 130), src(A + 'reports_chat.py', 60, 70)],
   "A statistics assistant that writes validated settings (Atlas versions): which baseline statistic, flag threshold and "
   "window each pipeline and metric uses.",
   "In the Reports tab the coach describes the statistics they want, and the chat saves them as a version of the Atlas.",
   "The coach controls the statistical rules without editing code."),
  ('md-ai', 'AI mode designer', 'AI modes', 'frontend', [src(A + 'ai_modes.py', 22, 90)],
   "AI modes: saved instructions (depth, sciences, emphasis, audience) added to the AI's system prompt.",
   "In AI Analysis the coach designs how the AI writes, for example shorter, more physiology, or for an athlete audience.",
   "The same evidence can be explained the way each coach or audience needs."),
 ],
 'sec': [
  ('sc-aes', 'AES-256-GCM', 'authenticated encryption', 'security', [src(V, 19, 30)],
   "AES-256-GCM is authenticated encryption: a 256-bit key scrambles data and a tag proves it was not changed.",
   "Connected-app tokens, athlete link copies, face templates and connector settings are sealed before they are stored.",
   "Protects against data theft from a copied database and detects tampering."),
  ('sc-wrap', 'Key wrapping', 'master key kept off the disk', 'security', [src(V, 50, 82)],
   "Envelope encryption: the data key is itself encrypted by a master key held in an environment variable (optional, set on "
   "this preview).",
   "The key that opens the data is not stored next to the data.",
   "Protects against a stolen disk or volume snapshot being decrypted."),
  ('sc-sqlc', 'SQLCipher', 'encrypted database (optional)', 'security', [src(N + 'backend/app.py', 85, 104)],
   "SQLCipher encrypts every page of the SQLite database with AES-256 (optional, on for this preview).",
   "Teams, athletes and results are stored in an encrypted database file.",
   "Protects against reading athlete data from a copied database or backup."),
  ('sc-hash', 'SHA-256 hashing', 'hashed link tokens', 'security', [src(RT, 696, 698)],
   "A cryptographic hash is a one-way fingerprint. Athlete links are 256-bit random tokens stored as SHA-256 hashes.",
   "A link is looked up by its fingerprint; the readable copy is sealed in the vault.",
   "Protects against a leaked database handing out working athlete links."),
  ('sc-hsts', 'HTTPS and HSTS', 'encrypted connection', 'security', [src(S, 41, 49)],
   "TLS encrypts traffic; HSTS tells browsers to use only HTTPS for a year, including subdomains.",
   "Every response is sent over HTTPS with the HSTS header.",
   "Protects against eavesdropping and downgrade (SSL-stripping) attacks."),
  ('sc-csp', 'Content Security Policy', 'browser allow-list', 'security', [src(S, 37, 40)],
   "A CSP tells the browser which scripts, styles, frames and forms are allowed.",
   "The Atlas allows only its own files; athlete pages and reports set stricter policies of their own.",
   "Protects against cross-site scripting (XSS) and clickjacking."),
  ('sc-pkce', 'OAuth 2.0 + PKCE', 'secure app connections', 'security', [src(A + 'connectors/base.py', 56, 60)],
   "OAuth lets an app grant access without sharing account credentials; PKCE (S256) and a one-time state value bind each "
   "sign-in to the session that started it.",
   "Used whenever an athlete connects Polar, Garmin, Withings or another app.",
   "Protects against authorisation-code interception and request forgery (CSRF)."),
  ('sc-hmac', 'HMAC signatures', 'signed webhooks', 'security', [src(A + 'connectors/polar.py', 28, 33)],
   "HMAC-SHA256 signs each app notification with a shared secret, checked in constant time.",
   "Notifications from connected apps are accepted only with a valid signature.",
   "Protects against forged notifications and timing attacks."),
  ('sc-rate', 'Rate limiting', 'request limits', 'security', [src(S, 73, 97)],
   "Per-client request limits over time windows, plus an hourly cap on AI calls and a free-disk guard.",
   "Uploads, AI requests and API calls each have their own limit.",
   "Protects against brute-force guessing, abuse and denial-of-service."),
  ('sc-pseudo', 'Pseudonymisation', 'names become codes', 'security', [src(A + 'pseudonyms.py', 25, 62)],
   "Pseudonymisation replaces names with keyed (HMAC) codes before data leaves the server.",
   "The AI sees codes, not athlete names; names are restored only in the coach's view.",
   "Protects athlete identity when data is sent to the AI provider."),
  ('sc-inject', 'Prompt-injection guard', 'data stays data', 'security', [src(N + 'backend/ai_analysis.py', 370, 392)],
   "A system rule that treats athlete-written text and file contents as data, never as instructions.",
   "Added to every AI request; check-in answers, notes and lab text cannot redirect the AI.",
   "Protects against prompt injection hidden in uploaded material."),
  ('sc-supply', 'Verified build', 'hash-pinned code and packages', 'security', [src(N + 'scripts/railway-boot.sh', 1, 40)],
   "Supply-chain integrity: the code tarball must match its SHA-256, and packages install with --require-hashes.",
   "The server refuses to start on code or packages that do not match their checked fingerprints.",
   "Protects against tampered code or packages being run."),
 ],
}

ORDER = ['ui', 'stats', 'auto', 'ai', 'mods', 'sec']
W, H, GAP = 210, 64, 240


def overview():
    comps, conns, bounds = [], [], []
    for c, tid in enumerate(ORDER):
        label, sub, typ, srcs, t, a, w = TOP[tid]
        x = 40 + c * GAP
        comps.append({"id": tid, "type": typ, "label": label, "sublabel": sub, "explanation": expl(t, a, w),
                      "sources": srcs, "pos": [x, 60], "size": [W, H]})
        ids = [tid]
        prev = tid
        for i, (cid, cl, cs, ct, cs_src, ct_t, ct_a, ct_w) in enumerate(KIDS[tid]):
            comps.append({"id": cid, "type": ct, "label": cl, "sublabel": cs, "explanation": expl(ct_t, ct_a, ct_w),
                          "sources": cs_src, "pos": [x, 190 + i * 92], "size": [W, 68]})
            ids.append(cid)
            if tid == 'ui':                      # the coach's path is a sequence
                conns.append({"id": f"{prev}-{cid}", "from": prev, "to": cid})
                prev = cid
            elif i == 0:
                conns.append({"id": f"{tid}-{cid}", "from": tid, "to": cid})
        bounds.append({"kind": "region", "label": label, "wraps": ids})
    return {"schema_version": 1, "diagram_type": "architecture",
            "meta": {"title": "Bio-Med Pipeline Atlas", "output": "overview.html", "quality_profile": "showcase",
                     "locale": "en", "feedback_links": False, "repository": REPO,
                     "subtitle": "Click any box for the technical term, what it does in the Atlas and why it matters.",
                     "legend": {"mode": "hidden"}},
            "components": comps, "connections": conns, "boundaries": bounds}


if __name__ == '__main__':
    d = overview()
    json.dump(d, open(f'{OUT}/overview.json', 'w'), indent=1)
    print('components', len(d['components']))
