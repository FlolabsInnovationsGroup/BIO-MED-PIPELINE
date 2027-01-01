"""The athlete's personal drop page (/drop/<token>): plain HTML form, no script, no tracking, no login (owner rule).

The athlete downloads a file from their own app (Garmin, WHOOP, Oura, Apple Health, Polar Flow, Google Takeout) and
drops it here. The export readers (exports.py) list what it holds in the coach's Incoming tray; the coach files it.
The page never shows the athlete any of their data back, only what was received.
"""
from __future__ import annotations

import datetime as dt
import re
from html import escape

from .. import privacy
from ..checkin_page import _shell
from . import athlete_folder, autofile, muse_live

ACCEPT = '.zip,.xml,.fit,.csv,.json,.tcx,.gpx,.gz'
SORT_ACCEPT = ('.zip,.xml,.fit,.csv,.json,.tcx,.gpx,.gz,.txt,.tsv,.pdf,.edf,.bdf,.fif,.set,.fdt,.vhdr,.eeg,.vmrk,'
               '.mp4,.mov,.m4v,.webm,.avi')
VIDEO_EXT = {'.mp4', '.mov', '.m4v', '.webm', '.avi'}
WORDS = {'sleep': ('night of sleep', 'nights of sleep'), 'activity': ('workout', 'workouts'), 'weight': ('weigh-in', 'weigh-ins'),
         'hrv': ('day of HRV / resting heart rate', 'days of HRV / resting heart rate'),
         'nutrition': ('new or changed food day', 'new or changed food days')}

# How to get each app's file. Checked against the providers' help pages on 2026-12-08 (see docs/ATLAS_STATUS.md).
HOW = [
    {'name': 'Garmin Connect', 'url': 'https://connect.garmin.com/modern/activities',
     'steps': 'One session: open the activity, the gear (or ... ) menu, Export Original. You get a .zip with the .fit file '
              'inside: drop the .zip as it is. Everything: Account settings, Data Management, Export Your Data (emailed).'},
    {'name': 'TrainingPeaks', 'url': 'https://app.trainingpeaks.com',
     'steps': 'Account settings, Export Data, Workout Files: pick the dates and drop the .zip here as it is. One session: open '
              'the workout, Files, and download the uploaded file (.fit or .fit.gz).'},
    {'name': 'Polar Flow', 'url': 'https://flow.polar.com/diary',
     'steps': 'Diary, open the session, Export (top right), FIT.'},
    {'name': 'WHOOP', 'url': 'https://app.whoop.com',
     'steps': 'In the app: menu (bottom right), Data Export, pick the dates, Export. WHOOP emails a link to the file.'},
    {'name': 'Oura', 'url': 'https://membership.ouraring.com',
     'steps': 'Membership Hub, Export data, Request your data. It can take days; Oura emails you when it is ready. '
              'Oura data is never sent to the AI analysis (Oura\'s terms).'},
    {'name': 'Apple Health', 'url': None,
     'steps': 'iPhone Health app: your picture (top right), Export All Health Data, then share export.zip to this page '
              'or save it to Files first. Garmin, WHOOP, Oura, Polar and most scales can sync into Apple Health.'},
    {'name': 'Fitbit (Google Takeout)', 'url': 'https://takeout.google.com',
     'steps': 'Deselect all, tick Fitbit only, export once as a .zip.'},
]

EXTRA_STYLE = """
.plus{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;border:2px dashed #1f6feb;border-radius:16px;
background:#f3f7ff;padding:28px 12px;cursor:pointer;text-align:center}
.plus b{display:flex;align-items:center;justify-content:center;width:72px;height:72px;border-radius:50%;background:#1f6feb;color:#fff;
font-size:44px;line-height:1;font-weight:400}
.plus input{position:absolute;width:1px;height:1px;opacity:0}
.plus:focus-within{outline:3px solid #9ec1ff}
.chosen{display:none;color:#136c2e;font-weight:600}.plus:has(input:valid) .chosen{display:block}
.plus:has(input:valid) .pick{display:none}
.apps details{border-top:1px solid #eef1f4;padding:10px 0}.apps summary{font-weight:600;cursor:pointer}
.apps a.open{display:inline-block;margin-top:6px;border:1px solid #1f6feb;color:#1f6feb;border-radius:8px;padding:6px 12px;text-decoration:none;font-weight:600}
ul.got{padding-left:18px}.ok{color:#136c2e}.no{color:#8a1c12}
.folder{background:#fff;border:1px solid #dde3ea;border-radius:14px;padding:16px;margin:12px 0}
.folder-head{display:flex;gap:12px;align-items:center}.folder-head h1{margin:0}.ficon{font-size:2.2rem}
.badge{display:inline-block;background:#e7f0ff;color:#1f4fb3;border:1px solid #b9cff7;border-radius:999px;padding:1px 10px;font-size:.8rem;font-weight:700}
.shelf{border:1px solid #dde3ea;border-radius:10px;margin:10px 0;background:#fafbfc}
.shelf>summary{padding:12px;font-weight:700;cursor:pointer}.pid{display:inline-block;min-width:38px;color:#1f6feb}
.item{border-top:1px solid #eef1f4;padding:10px 12px;background:#fff}.item-head{display:flex;justify-content:space-between;gap:8px}
.cfolder{border:1px solid #dde3ea;border-radius:8px;margin:6px 0;padding:4px 10px;background:#fff}.cfolder>summary{font-weight:700;cursor:pointer;padding:4px 0}
.cfolder.new{border-style:dashed}.folders .sub{margin:4px 0 4px 12px}.folders ul{margin:2px 0 6px 18px}
.sent{font-size:.78rem;font-weight:600;color:#136c2e;background:#e8f6ec;border-radius:999px;padding:1px 8px}
.viaapp{font-size:.78rem;font-weight:600;color:#1f4f8a;background:#e7effa;border-radius:999px;padding:1px 8px}
.from summary{font-size:.85rem;color:#1f6feb;cursor:pointer}.from ul{margin:6px 0}
.plats{display:block;font-size:.78rem;font-weight:400;color:#5b6577;margin:4px 0 0 0}.from-none{color:#5b6577;font-style:italic}
.anyfile{background:#eef4ff;border:2px dashed #7aa2f7;border-radius:14px;padding:14px 16px;margin:18px 0 8px}.anyfile h2{margin:0 0 6px;font-size:1.1rem}
.moved{display:inline;margin:0 4px 0 0}.moved button{font:inherit;font-size:.8rem;border:1px solid #7aa2f7;background:#fff;color:#1f4fd8;border-radius:999px;padding:3px 10px;cursor:pointer}
form.send{margin:8px 0 2px}form.send.small .plus{flex-direction:row;padding:8px 12px;justify-content:flex-start}
form.send.small .plus b{width:36px;height:36px;font-size:26px}
form.send button{display:none;margin-top:8px}form.send:has(input[type=file]:valid) button{display:inline-block}
form.trial button{display:none!important}form.trial:has(input[type=file]:valid):has(input[type=date]:valid) button{display:inline-block!important}
form.trial .date{display:none;margin-top:8px;font-size:.9rem}form.trial:has(input[type=file]:valid) .date{display:block}
.date input{font:inherit;border:1px solid #cfd7e0;border-radius:8px;padding:6px 8px;margin-left:6px}
.trials{border-left:3px solid #1f6feb;padding:4px 0 4px 10px;margin:10px 0}.trials.testing{border-color:#d97706}
.trials-head{font-weight:700;font-size:.92rem}
.btn.checkin{display:inline-block;background:#2f5bd3;color:#fff;border-radius:10px;padding:10px 14px;text-decoration:none;font-weight:600;margin:4px 0}
.msgs{background:#f4f7ff;border:1px solid #c9d6f5;border-radius:12px;padding:12px 14px;margin:12px 0}.msgs h2{margin:0 0 6px;font-size:1.05rem}
.msg{border-radius:10px;padding:8px 10px;margin:6px 0;max-width:92%}.msg p{margin:2px 0 0;white-space:normal}.msg.coach{background:#fff;border:1px solid #dde4f3}
.msg.me{background:#e3f6ec;border:1px solid #b8e3c9;margin-left:auto}.reply{display:grid;gap:6px;margin-top:8px}.reply textarea{width:100%;box-sizing:border-box;font:inherit;padding:8px;border-radius:8px;border:1px solid #c9d6f5}
.plan{background:#fff8e6;border:1px solid #f0d58a;border-radius:12px;padding:12px 14px;margin:12px 0}.plan h2{margin:0 0 4px;font-size:1.05rem}
.shelf.requested{border-color:#f0b429;background:#fffdf5}.req{font-size:.72rem;font-weight:700;color:#8a5a00;background:#fff1c2;border-radius:999px;padding:1px 8px}
.apps-connect{background:#f2fbf5;border:1px solid #bfe5cc;border-radius:14px;padding:12px 16px;margin:12px 0}.apps-connect h2{margin:0 0 4px;font-size:1.1rem}
.app{border-top:1px solid #d7efe0;padding:10px 0;display:grid;gap:4px}.app:first-of-type{border-top:0}.app-head{display:flex;justify-content:space-between;gap:8px;align-items:center}
.app a.appgo{display:inline-block;background:#1f6feb;color:#fff;border-radius:10px;padding:8px 14px;text-decoration:none;font-weight:600;justify-self:start}
.app form{display:inline;margin:0 6px 0 0}.app form button{font:inherit;font-size:.85rem;border:1px solid #9bb8e8;background:#fff;color:#1f4fd8;border-radius:999px;padding:4px 12px;cursor:pointer}
.app .on{font-size:.78rem;font-weight:700;color:#136c2e;background:#e8f6ec;border-radius:999px;padding:1px 8px}.app .off{font-size:.78rem;color:#5b6577}
.app .warn{color:#8a1c12;font-size:.85rem}.app blockquote{margin:2px 0;padding:4px 10px;border-left:3px solid #bfe5cc;background:#fff}.app p,.app ul{margin:2px 0}
#questions{background:#fff8e6;border-color:#f0b429}#questions .app form button{font-size:.95rem;font-weight:600;border-color:#1f6feb;background:#1f6feb;color:#fff;border-radius:10px;padding:9px 16px;margin-top:6px}
#questions .app form+form button{background:#fff;color:#1f4fd8;border-color:#9bb8e8}
.notice{background:#fff;border:1px solid #bfe5cc;border-radius:10px;padding:10px 12px;margin:8px 0}.notice p{margin:4px 0}
.item.requested{background:#fffdf5}.asked{background:#fff6dc;border-radius:8px;padding:6px 10px;font-size:.88rem;margin:6px 0}
"""


def _page(title, body, manifest=None):
    html = _shell(title, body).replace('</style>', EXTRA_STYLE + '</style>', 1)
    if manifest:
        html = html.replace('</head>', f'<link rel="manifest" href="{escape(manifest)}"></head>', 1)
    return html


def _first(name):
    return (name or '').split()[0] if (name or '').strip() else ''


def _plus(action: str, accept: str, label: str, small=False, extra: str = '') -> str:
    return (f'<form class="send{" small" if small else ""}" method="post" enctype="multipart/form-data" action="{escape(action)}">{extra}'
            f'<label class="plus"><b aria-hidden="true">+</b><span class="pick">{escape(label)}</span>'
            f'<span class="chosen">File chosen. Now tap Send.</span>'
            f'<input type="file" name="upload" multiple required accept="{escape(accept)}" aria-label="{escape(label)}"></label>'
            f'<button type="submit">Send</button></form>')


def _trial_form(action: str, accept: str, role: str, n: int) -> str:
    what = f'baseline trial {n + 1}' if role == 'baseline' else 'testing trial'
    return (f'<form class="send small trial" method="post" enctype="multipart/form-data" action="{escape(action)}">'
            f'<input type="hidden" name="role" value="{role}">'
            f'<label class="plus"><b aria-hidden="true">+</b><span class="pick">Add {what}</span>'
            f'<span class="chosen">File(s) chosen. Set the date, then tap Send.</span>'
            f'<input type="file" name="upload" multiple required accept="{escape(accept)}" aria-label="Add {what}"></label>'
            f'<label class="date">Date of this trial <input type="date" name="date" required max="{dt.date.today().isoformat()}"></label>'
            f'<button type="submit">Send {what}</button></form>')


AUTO_INTRO = 'It goes into the testing from here by itself, about two minutes later.'
AUTO_FILES = ("go into the testing by themselves about two minutes after you add them, so check the shelf right away. Some wait here for your "
              "coach's answer (up to a year). A file is deleted from this folder 30 days after it went in; the testing keeps its copy.</li>"
              '<li>Your data is compared only with your own earlier data. Your coach can take a file out of the testing again.')
MANUAL_FILES = ('wait in your folder until your coach imports them (up to a year), and are deleted from it 30 days after the import.</li>'
                '<li>Your coach chooses which ones to use and compares them only with your own earlier data.')


def folders(trials: list[dict], batches: list | None = None) -> str:
    """Owner 2026-12-12: what the athlete sent, in folders. Each coach Import is a "Coach test" folder with the baselines and
    tests it took in; what came after sits outside it ("Uploaded, not imported yet") until the next Import. Every report
    compares a test with all the baselines so far, the earlier Coach test folders included."""
    if not trials:
        return ''
    num = {b: i + 1 for i, b in enumerate(batches or [])}

    def lists(ts):
        out = []
        for role, title in (('baseline', 'Baselines'), ('testing', 'Tests')):
            mine = [t for t in ts if t['role'] == role]
            rows = ''.join(f'<li>{"Baseline" if role == "baseline" else "Test"} {t["number"]} · {escape(t["date"] or "no date")} · '
                           f'{escape(", ".join(f["filename"] for f in t["files"]))} <span class="sent">uploaded</span>'
                           + (f' <span class="viaapp">from {escape(t["source"])}</span>' if t.get('source') else '') + '</li>' for t in mine)
            out.append(f'<div class="sub"><span class="ficon-s" aria-hidden="true">&#128193;</span> <b>{title}</b> '
                       f'<span class="small">({len(mine)})</span>{f"<ul class=small>{rows}</ul>" if rows else ""}</div>')
        return ''.join(out)
    groups: dict = {}
    for t in trials:
        groups.setdefault(t.get('batch') if t.get('imported_at') else None, []).append(t)
    out = []
    for b in sorted((b for b in groups if b), key=lambda b: (num.get(b, 10 ** 6), b)):
        n = num.get(b)
        earlier = f' Compared with the baselines here and in Coach test{"s" if n > 2 else ""} 1{"-" + str(n - 1) if n > 2 else ""}.' if n and n > 1 else ''
        out.append(f'<details class="cfolder"><summary>&#128193; Coach test {n or ""} · imported {escape(b[:10])}</summary>'
                   f'<p class="small">Everything that went into this test.{earlier}</p>{lists(groups[b])}</details>')
    if None in groups:
        out.append(f'<details class="cfolder new" open><summary>&#128193; Uploaded, not imported yet</summary>'
                   f'<p class="small">These are not in the testing yet.</p>{lists(groups[None])}</details>')
    return '<div class="folders">' + ''.join(out) + '</div>'


def _trials(action: str, accept: str, trials: list[dict], batches: list | None = None) -> str:
    out = [folders(trials, batches)]
    for role, title, need in (('baseline', 'Add a baseline', 'at least 2'), ('testing', 'Add a test', 'as many as your coach asks')):
        mine = [t for t in trials if t['role'] == role]
        out.append(f'<div class="trials {role}"><div class="trials-head">{title} <span class="small">({need})</span></div>'
                   f'{_trial_form(action, accept, role, len(mine))}</div>')
    old = [t for t in trials if t['role'] not in ('baseline', 'testing')]
    if old:
        out.append('<ul class="small">' + ''.join(f'<li>{escape(", ".join(f["filename"] for f in t["files"]))} (no trial label)</li>' for t in old) + '</ul>')
    return ''.join(out)


def _messages(msgs, token) -> str:
    """The coach's messages (the instructions arrive here, no email) and the athlete's replies, newest at the bottom."""
    rows = ''.join(f'<div class="msg {"me" if m["sender"] == "athlete" else "coach"}"><span class="small">'
                   f'{"You" if m["sender"] == "athlete" else "Your coach"} · {escape(m["created_at"][:16].replace("T", " "))} UTC</span>'
                   f'<p>{escape(m["body"]).replace(chr(10), "<br>")}</p></div>' for m in msgs[-30:])
    return (f'<section class="msgs" id="messages"><h2>Messages</h2>{rows or "<p class=small>No messages from your coach yet.</p>"}'
            f'<form method="post" action="/drop/{escape(token)}/message" class="reply"><label class="small" for="msg-body">Write to your coach</label>'
            f'<textarea id="msg-body" name="body" rows="2" maxlength="4000" required></textarea><button type="submit">Send</button></form></section>')


def _plan_card(plan, asked) -> str:
    if not plan:
        return ''
    rows = ''.join(f'<li><b>{escape(i["pipeline_id"])} {escape(i["name"])}</b>: {escape(athlete_folder.ask_text(i))}'
                   f'{(". " + escape(i["conditions"])) if i.get("conditions") else ""}</li>' for i in asked.values())
    return (f'<div class="plan"><h2>What your coach asks you to send</h2><ul class="small">{rows}</ul>'
            f'{("<p class=small>" + escape(plan["note"]) + "</p>") if plan.get("note") else ""}'
            f'<p class="small">Sent {escape((plan.get("sent_at") or plan.get("created_at") or "")[:10])}. The shelves below are opened for you.</p></div>')


def _platforms(ps: list[dict], no_file: str = '') -> str:
    """Owner 2026-12-10: every part shows openly where its data comes from (devices, apps, labs)."""
    if not ps:
        return f'<p class="small from-none">{escape(no_file)}</p>' if no_file else ''
    rows = ''.join(
        f'<li><b>{escape(x["name"])}</b>{(": " + escape(x["how"])) if x.get("how") else ""}'
        + (f' <a class="open" href="{escape(x["url"])}" target="_blank" rel="noopener noreferrer">Open</a>' if x.get('url') else '')
        + '</li>' for x in ps)
    return f'<details class="from" open><summary>Where to get it ({len(ps)})</summary><ul class="small">{rows}</ul></details>'


def _shelf_platforms(sh: dict) -> str:
    names = []
    for x in sh['parts']:
        for p in x['platforms']:
            if p['name'] not in names:
                names.append(p['name'])
    return (f'<span class="plats">From: {escape(", ".join(names[:8]))}{" and more" if len(names) > 8 else ""}</span>'
            if names else '<span class="plats">Typed in with your coach, or a check-in on this page</span>')


APP_WHAT = {'sleep': 'nights (P05 Sleep)', 'activity': 'timed workouts (P11 Event)', 'weight': 'weigh-ins (P07 Nutrition)',
            'file': 'videos and files, sorted onto your shelves',
            'lab': 'blood test results from your doctor (P01 Biomarkers, P05 and P09 blood markers)'}


def _when(iso: str | None, tz: str) -> str:
    if not iso:
        return ''
    try:
        from zoneinfo import ZoneInfo
        t = dt.datetime.fromisoformat(iso).astimezone(ZoneInfo(tz or 'UTC'))
        return t.strftime('%d %b %H:%M') + (' UTC' if (tz or 'UTC') == 'UTC' else '')
    except Exception:  # noqa: BLE001 - an unknown time zone shows UTC
        return iso[:16].replace('T', ' ') + ' UTC'


def _notice(ai_off: bool) -> str:
    """What the athlete agrees to with any app below, in plain sight (not folded)."""
    return (f'<div class="notice"><b>Before you connect</b><p class="small">{escape(privacy.who_text())} If you connect an app, we read '
            'the data listed under it. It goes to the coaches who use the Atlas for your team, to follow your training and recovery and '
            f'compare your sessions with your own earlier ones. {escape(privacy.ai_text(ai_off))} {escape(privacy.keep_text())} Connecting is free, and you '
            f'can disconnect at any time.</p>{privacy.policy_html()}</div>')


def privacy_card(token: str, state: dict, face: str) -> str:
    """The athlete's own choices: AI on or off for them, the face scan, the policy (2026-12-24)."""
    off = state.get('ai_off')
    if off:
        by = {'athlete': 'You', 'parent': 'Your parent or legal guardian'}.get(state.get('set_by'), 'Your coach')
        text = (f'<b>AI is off for you.</b> {by} switched it off. Nothing about you is sent to the AI. AI reports written before '
                'that stay until your coach deletes them.')
        button, value = 'Use AI for my results again', 'on'
    else:
        text = f'<b>AI is on for you.</b> {escape(privacy.ai_text())}'
        text = text.replace(' You can leave yourself out of AI on your athlete page, under Your privacy choices.', '')
        button, value = 'Leave me out of AI', 'off'
    scan = {'face': '<p class="small"><b>Face scan:</b> it is used only to check that it is you. It is deleted by itself after 12 months '
                    'without use. To delete it now or use a PIN instead, press "Log out" at the top of this page, then "Delete my face scan '
                    'and log out".</p>',
            'pin': '<p class="small"><b>PIN:</b> you open this page with a PIN, so no face scan is kept. To choose again, press "Delete my PIN '
                   'and choose again" at the top of this page.</p>'}.get(face, '')
    switch = (f'<form method="post" action="/drop/{escape(token)}/privacy"><input type="hidden" name="ai" value="{value}">'
              f'<button type="submit">{button}</button></form>') if not state.get('parent_decides') else (
        '<p class="small">While you are under 18 this can only change with a newer agreement signed by them.</p>')
    return (f'<section class="card" id="privacy"><h2>Your privacy choices</h2>'
            f'<p class="small">{text}</p>{switch}{scan}{_agreement(token) if state.get("signup") else ""}{privacy.policy_html()}</section>')


def _agreement(token: str) -> str:
    base = f'/drop/{escape(token)}/signup'
    return (f'<p class="small"><b>Your agreement:</b> <a href="{base}/record">read what you agreed to</a>. Did you move, or do you train in another '
            f'state now? <a href="{base}">Agree again</a>.</p><details class="small"><summary>Take back my agreement</summary><p>Your page closes, nothing new '
            'is collected or shared, nothing goes to the AI, and a face scan is deleted. What your coach already has stays until your coach deletes it '
            f'or you ask {escape(privacy.CONTACT)} to delete it.</p><form method="post" action="{base}/leave"><button type="submit">Take back my agreement</button></form></details>')


def _questions(q: dict, token: str) -> str:
    """What only the athlete can answer, at the top of the page, so nobody has to look for it. One button for each answer."""
    if not q or not (q['apps'] or q['share']):
        return ''
    base, out = f'/drop/{escape(token)}', []
    kept_off = (f'<span class="small">You stopped storing this: {escape(", ".join(q["stopped"]))}. That stays off until you switch it on under '
                f'<a href="{base}/wearables">My wearable data</a>.</span>') if q.get('stopped') else ''
    for a in q['apps']:
        out.append(f'<div class="app"><b>Use my {escape(a["name"])} data</b><span class="small">You connected {escape(a["name"])} before the app was updated. It is still connected, '
                   'but nothing from it is stored for your videos until you agree to this:</span>'
                   f'<ul class="small">{"".join(f"<li>{escape(t)}</li>" for t in a["text"])}</ul>{kept_off}'
                   f'<div><form method="post" action="{base}/apps/{escape(a["id"])}/agree"><button type="submit">I agree, use my {escape(a["name"])} data</button></form></div></div>')
    for d, words in q['share']:
        yes, no = (f'<form method="post" action="{base}/wearables/share/set"><input type="hidden" name="domain" value="{d}"><input type="hidden" name="allow" value="{v}">'
                   f'<input type="hidden" name="back" value="page"><button type="submit">{t}</button></form>' for v, t in ((1, 'Share with my coach'), (0, 'Do not share')))
        out.append(f'<div class="app"><b>{escape(words)}</b><span class="small">Your coach cannot see this yet. You can change your answer at any time under '
                   f'<a href="{base}/wearables">My wearable data</a>.</span><div>{yes}{no}</div></div>')
    n = len(out)
    return (f'<section class="apps-connect" id="questions"><h2>{n} {"answer" if n == 1 else "answers"} needed from you</h2>'
            f'<p class="small">Nothing changes until you press a button.</p>{"".join(out)}</section>')


def _apps(apps: list[dict], token: str, tz: str, ai_off: bool = False) -> str:
    """Connect your apps (owner 2026-12-10): connect once, then new sessions come into the Atlas by themselves."""
    if not apps:
        return ''
    rows = []
    for a in sorted(apps, key=lambda a: not a['ready']):            # the ones that can be connected come first
        what = 'EEG recordings (P02 EEG)' if a['id'] == 'idun' else ', '.join(APP_WHAT[k] for k in a['kinds'] if k in APP_WHAT)
        base = f'/drop/{token}/apps/{a["id"]}'
        if a['status'] == 'connected':
            noun = 'file' if a['kinds'] == ['file'] else 'session'
            sent = (f'{a["sent"]} {noun}{"s" if a["sent"] != 1 else ""} sent to your Atlas'
                    + (f', newest {escape(a["newest"])}' if a.get('newest') else '') + '. ') if a['sent'] else 'Nothing new sent yet. '
            checked = f'Last check {escape(_when(a["last_sync_at"], tz))}.' if a.get('last_sync_at') else 'The first check is running.'
            body = (f'<span class="small">{sent}{checked}</span>'
                    + (f'<span class="warn">Last problem: {escape(a["last_error"])}</span>' if a.get('last_error') else '')
                    + f'<div><form method="post" action="{escape(base)}/sync"><button type="submit">Check now</button></form>'
                    f'<form method="post" action="{escape(base)}/disconnect"><button type="submit">Disconnect</button></form></div>')
            badge = '<span class="on">Connected: sends by itself</span>'
        elif not a['ready']:
            body = f'<span class="small">Not available yet: your coach\'s Atlas is being set up for {escape(a["name"])}.</span>'
            badge = '<span class="off">Coming soon</span>'
        else:
            again = a['status'] in ('expired', 'revoked')
            # one tap (owner 2026-12-11 "simply connect"): the button goes straight to the provider's sign-in; who runs the
            # app, what is read, why, the AI, how long and the policy are in plain sight above it, never folded away
            # (Intervals.icu API terms 5.2). Tapping Connect is the agreement; the consent text is recorded with the account.
            terms = ''.join(f'<li>{escape(t)}</li>' for t in a.get('consent') or [])
            steps = f'<span class="small">{escape(a["steps"])}</span>' if a.get('steps') else ''
            reads = f'<span class="small"><b>Reads</b> {escape(a["reads"])}.</span>' if a.get('reads') else ''
            reads += '' if a.get('ai_allowed', True) else f'<span class="small">{escape(a["name"])} data is never sent to the AI.</span>'
            body = (steps + reads + (f'<span class="warn">{escape(a.get("last_error") or "The connection stopped.")} Connect again to keep sending.</span>' if again else '')
                    + (f'<details class="from"><summary>All the details</summary><ul class="small">{terms}</ul></details>' if terms else '')
                    + f'<a class="appgo" href="{escape(base) if a["id"] == "fhir" or a.get("paste_key") else escape(base) + "/go"}">{escape(a.get("connect_label") or "Connect " + a["name"])}{" again" if again else ""}</a>'
                    + ('<span class="small">The next page asks for a key from your account, once.</span>' if a.get('paste_key') else
                       f'<span class="small">Tapping Connect means you agree to what is shared. You then sign in on {escape(a["name"])}\'s own page and come straight back.</span>'))
            badge = '<span class="off">Not connected</span>'
        rows.append(f'<div class="app" id="app-{escape(a["id"])}"><div class="app-head"><b>{escape(a.get("title") or a["name"])}{" (SYNTHETIC demo)" if a.get("demo") else ""}</b>{badge}</div>'
                    f'{f"<span class=small>Sends {escape(what)}.</span>" if what else ""}{body}</div>')
    return (f'<section class="apps-connect" id="apps"><h2>Connect your apps</h2><p class="small"><a href="/drop/{escape(token)}/wearables">My wearable data</a>: '
            f'what is stored, what your coach may see, and your phone.</p><p class="small">Connect once. After that, what you '
            f'record (a run, a night, a weigh-in) comes into your Atlas by itself when your device syncs. No file to send.</p>'
            f'{_notice(ai_off) if any(a["ready"] and a["status"] != "connected" for a in apps) else ""}'
            f'{"".join(rows)}</section>')


def form(athlete_name: str, token: str, max_mb: int, max_files: int, ai_note: str, shelves: list | None = None,
         sent: dict | None = None, team: str = '', trials: dict | None = None, plan: dict | None = None,
         folder_id: str = '', messages: list | None = None, token_for_msg: str = '', checkin_state: dict | None = None,
         face: str = '', apps: list | None = None, tz: str = 'UTC', batches: list | None = None, lifts: str = '',
         privacy_state: dict | None = None, questions: dict | None = None, muse: bool = False, muse_waiting: bool = False) -> str:
    sent, trials = sent or {}, trials or {}
    asked = {f"{i['pipeline_id']}/{i['module_id']}": i for i in (plan or {}).get('items', [])}
    asked_pipes = {k.split('/')[0] for k in asked}
    first = _first(athlete_name)
    parts_html = []
    for sh in shelves or []:
        rows = []
        n_sent = 0
        for x in sh['parts']:
            key = f"{x['pipeline_id']}/{x['module_id']}"
            got = sent.get(key, 0)
            n_sent += got
            action = f'/drop/{token}/{x["pipeline_id"]}/{x["module_id"]}'
            if x['mode'] == 'file':
                act = _trials(action, x['accept'], trials.get(key, []), batches)
            elif x['mode'] == 'mixed':
                vid = ','.join(a for a in x['accept'].split(',') if a in VIDEO_EXT)
                act = ('<p class="small">A watch export: the Atlas finds the sessions in it.</p>'
                       + _plus(action, ','.join(a for a in x['accept'].split(',') if a not in VIDEO_EXT), 'Add a watch export', small=True)
                       + '<p class="small">Or a video of the event, one trial at a time:</p>' + _trials(action, vid, trials.get(key, []), batches))
            elif x['mode'] == 'export':
                act = folders(trials.get(key, []), batches) + _plus(action, x['accept'], f'Add: {x["name"]}', small=True)
            elif x['mode'] == 'checkin':
                cs = checkin_state or {}
                so_far = f'<p class="small">Baseline check-ins done this round: {cs.get("done", 0)} of {cs.get("need", 2)}.</p>'
                if cs.get('today'):
                    act = so_far + '<p class="small">You filled in today\'s check-in. Thank you. The next one can be filled in tomorrow.</p>'
                else:
                    nxt = 'the testing check-in' if cs.get('next') == 'testing' else f'baseline check-in {cs.get("done", 0) + 1} of {cs.get("need", 2)}'
                    act = so_far + (f'<p class="small">Next: {escape(nxt)}. About 8 minutes; your answers go to your coach only.</p>'
                           f'<a class="btn checkin" href="/drop/{escape(token)}/checkin">Fill in today\'s check-in</a>')
            else:
                act = folders(trials.get(key, []), batches) + f'<a class="btn checkin" href="/drop/{escape(token)}/form#f-{escape(key.replace("/", "-"))}">Fill it in on my form</a>'
            ask = asked.get(key)
            if ask:
                mine = trials.get(key, [])
                nb = sum(1 for t in mine if t['role'] == 'baseline')
                nt = sum(1 for t in mine if t['role'] == 'testing')
                act = (f'<p class="asked"><b>Your coach asks:</b> {escape(athlete_folder.ask_text(ask))}'
                       f'{(". " + escape(ask["conditions"])) if ask.get("conditions") else ""}'
                       + (f'<br><span class="small">Sent so far: {nb} baseline, {nt} testing.</span>' if x['mode'] not in ('export', 'checkin') else '')
                       + '</p>' + act)
            rows.append(f'<div class="item{" requested" if ask else ""}" id="{escape(x["pipeline_id"])}-{escape(x["module_id"])}"><div class="item-head"><b>{escape(x["name"])}</b>'
                        f'{f"<span class=sent>{got} sent</span>" if got else ""}</div>'
                        f'<p class="small">{escape(x["what"])}</p>{_platforms(x["platforms"], x.get("no_file", ""))}{act}</div>')
        req = sh['id'] in asked_pipes
        parts_html.append(f'<details class="shelf{" requested" if req else ""}"{" open" if req else ""}><summary><span class="pid">{escape(sh["id"])}</span> {escape(sh["name"])}'
                          f'{" <span class=req>asked by your coach</span>" if req else ""}'
                          f'{f" <span class=sent>{n_sent} sent</span>" if n_sent else ""}{_shelf_platforms(sh)}</summary>{"".join(rows)}</details>')
    return _page('My athlete folder', f"""
{face_bar(token) if face == 'face' else pin_bar(token) if face == 'pin' else ''}<div class="folder"><div class="folder-head"><span class="ficon" aria-hidden="true">&#128193;</span><div><h1>{escape(athlete_name or 'My folder')}</h1>
<span class="badge">Athlete</span>{(' <span class="small">' + escape(team) + '</span>') if team else ''}
{('<p class="small fid">Folder ID: <code>' + escape(folder_id) + '</code></p>') if folder_id else ''}</div></div>
{_questions(questions or {}, token)}{_apps(apps or [], token, tz, bool((privacy_state or {}).get('ai_off')))}{_muse_link(token) if muse else MUSE_WAITING if muse_waiting else ''}{_messages(messages or [], token_for_msg)}
{_plan_card(plan, asked)}
<p><a class="btn checkin" href="/drop/{escape(token)}/form">Open my form</a> <span class="small">Everything to type or upload, part by part.</span></p>
{lifts}
<p class="intro">{('Hi ' + escape(first) + '. ') if first else ''}This is your folder for your coach. Each shelf is one part of your
testing. Open a shelf, see what it needs and where to get it, then tap + to add the file. {AUTO_INTRO if autofile.enabled() else 'Your coach imports it from here.'}</p>
{''.join(parts_html)}
<section class="anyfile" id="any-file"><h2>Add any file: the Atlas puts it on the right shelf</h2>
<p class="small">A lab report, a heart rate or RR file, a lactate or VO2 test, an EEG or sleep-lab recording, a video, or the whole
export from Garmin, Apple Health, WHOOP, Oura, Fitbit or Polar. The Atlas reads what it is, puts it on the right shelf as a baseline
or the test, and takes the date from the file when the file has one (otherwise today). If it guesses the shelf wrong, you can move
it with one tap.</p>
{_plus(f'/drop/{token}/auto', SORT_ACCEPT, 'Add any file')}
{_platforms([{'name': a['name'], 'url': a['url'], 'how': a['steps']} for a in HOW]).replace('<details class="from" open>', '<details class="from">').replace('Where to get it', 'How to get the whole export from your app')}
<p class="small">Up to {max_files} files at a time, {max_mb} MB each.</p></section></div>
<section class="card"><h2>What happens to your files</h2><ul class="small">
<li>Files from a watch or ring app are read for the nights, sessions and weigh-ins. The original file is kept, encrypted, until you delete it
under <a href="/drop/{token}/wearables">My wearable data</a>; your coach sees it only if you share it there. Other files (videos, lab PDFs,
recordings) {AUTO_FILES if autofile.enabled() else MANUAL_FILES}</li>
<li>{escape(ai_note)}</li>
<li>{escape(privacy.keep_text())}</li>
<li>Do not share this link: anyone who
has it can send files to your coach (they cannot see your data).</li></ul></section>
{privacy_card(token, privacy_state or {}, face)}""",
                 manifest=f'/drop/{token}/manifest.webmanifest')


def received(token: str, results: list[dict], back: str = '') -> str:
    rows = []
    for r in results:
        if r.get('ok') and r.get('sorted'):
            x = r['sorted']
            label = (f'baseline {x["number"]} of {x["need"]}' if x['role'] == 'baseline' else 'the test')
            moves = ''.join(f'<form class="moved" method="post" action="/drop/{escape(token)}/move/{escape(r["iid"])}">'
                            f'<input type="hidden" name="to" value="{escape(m["key"])}"><button type="submit">Move to {escape(m["name"])}</button></form>'
                            for m in r.get('moves', []))
            rows.append(f'<li class="ok"><b>Put on {escape(x["name"])}</b>: {escape(r["filename"])} ({escape(x["what"])}), as {escape(label)}, '
                        f'dated {escape(x["date"])}{" (from the file)" if x["date_from_file"] else " (today: the file has no date)"}.'
                        f'{"" if x["asked"] else " Your coach did not ask for this part yet."}'
                        + (f'<br><span class="small">Not the right shelf?</span> {moves}' if moves else '') + '</li>')
        elif r.get('ok'):
            what = ', '.join(f'{n} {WORDS[k][n != 1] if k in WORDS else k}' for k, n in r['counts'].items()) or 'nothing the Atlas can use'
            where = {'sleep': 'P05 Sleep', 'activity': 'P11 Event', 'weight': 'P07 Nutrition', 'nutrition': 'P07 Nutrition'}
            to = ', '.join(where[k] for k in r.get('shelves', []) if k in where)
            rows.append(f'<li class="ok"><b>Received</b>: {escape(r["filename"])} ({escape(r["source_name"])}: {escape(what)})'
                        f'{(" for " + escape(to)) if to else ""}</li>')
        else:
            rows.append(f'<li class="no"><b>Not received</b>: {escape(r["filename"])}. {escape(r["error"])}</li>')
    any_ok = any(r.get('ok') for r in results)
    title = 'Received' if any_ok else 'Not received'
    return _page(title, f"""
<h1>{title}</h1>
<div class="card{'' if any_ok else ' err'}"><ul class="got">{''.join(rows)}</ul>
<p class="small">{'Your coach will see it in the Atlas.' if any_ok else 'Nothing was sent to your coach.'}</p>
<p>{f'<a href="/drop/{escape(token)}/form">Back to my form</a> · ' if back == 'form' else ''}<a href="/drop/{escape(token)}">Back to my folder</a></p></div>""")


def gone() -> str:
    return _page('Link not active', '<h1>This link is not active</h1><div class="card err"><p>Your coach has replaced or '
                                    'switched off this link. Ask your coach for the new one.</p></div>')


def manifest(token: str, athlete_name: str) -> dict:
    """Lets an Android phone add the page to the home screen and share files to it (Web Share Target).
    Not tested on a phone yet."""
    return {
        'name': 'Send to my coach (Atlas)', 'short_name': 'Atlas drop',
        'start_url': f'/drop/{token}', 'scope': f'/drop/{token}', 'display': 'standalone',
        'background_color': '#f4f6f8', 'theme_color': '#1f6feb',
        'icons': [{'src': '/v2/assets/atlas-hand-logo.png', 'sizes': '512x512', 'type': 'image/png'}],
        'share_target': {'action': f'/drop/{token}', 'method': 'POST', 'enctype': 'multipart/form-data',
                         'params': {'files': [{'name': 'upload', 'accept': ACCEPT.split(',') + [
                             'application/zip', 'application/octet-stream', 'text/csv', 'application/json', 'text/xml']}]}},
    }


def coach_view(html: str) -> str:
    """The athlete's page as the coach sees it in the connector: the same shelves, trials and messages, nothing to send
    (no forms, no check-in button, no links to the athlete's private address)."""
    html = re.sub(r'<form\b.*?</form>', '', html, flags=re.S)
    html = re.sub(r'<a class="btn checkin"[^>]*>.*?</a>', '<span class="small">(the athlete fills it in on their page)</span>', html, flags=re.S)
    html = re.sub(r'<link rel="manifest"[^>]*>', '', html)
    html = re.sub(r'<a href="/drop/coach-view/[^"]*">(.*?)</a>', r'\1', html, flags=re.S)          # these pages open only with the athlete's own address
    html = re.sub(r'<a class="appgo"[^>]*>.*?</a>', '<span class="small">(the athlete connects it on their page)</span>', html, flags=re.S)
    html = html.replace('<details class="shelf', '<details open class="shelf')
    return html.replace('<body>', '<body><p class="small" style="text-align:center;margin:6px 0">Coach view of the athlete\'s Atlas (read only)</p>', 1)


def team_view(team: str, athletes: list) -> str:
    """The connector for a whole team (owner 2026-12-09): Team > each athlete > what they sent, pipeline by pipeline.
    athletes: [{'name', 'pipelines': [{'id', 'name', 'parts': [{'name', 'trials': [...], 'exports': [...]}]}], 'new'}]"""
    blocks = []
    for a in athletes:
        pipes, empty = [], []
        for p in a['pipelines']:
            rows = []
            for x in p['parts']:
                items = [f'<li><span class="role {escape(t["role"] or "baseline")}">{escape("Test" if t["role"] == "testing" else "Baseline")} '
                         f'{escape(t["date"] or "")}</span> {escape(", ".join(f["filename"] for f in t["files"]))}'
                         f'{" <span class=small>(imported)</span>" if t.get("imported_at") else " <b class=new>new</b>"}</li>' for t in x['trials']]
                items += [f'<li><span class="role export">App export</span> {escape(e["source_name"])}: '
                          f'{escape(", ".join(f"{v} {k}" for k, v in e["counts"].items()))}'
                          f'{" <b class=new>new</b>" if e.get("unfiled") else " <span class=small>(imported)</span>"}</li>' for e in x['exports']]
                if items:
                    rows.append(f'<div class="tv-part"><b>{escape(x["name"])}</b><ul>{"".join(items)}</ul></div>')
            if rows:
                pipes.append(f'<details open class="shelf"><summary><span class="pid">{escape(p["id"])}</span> {escape(p["name"])}</summary>{"".join(rows)}</details>')
            else:
                empty.append(f'{p["id"]} {p["name"]}')
        n_new = a.get('new') or 0
        badge = f' <span class="new">{n_new} new</span>' if n_new else ''
        rest = f'<p class="small">Nothing yet in: {escape(", ".join(empty))}.</p>' if empty and pipes else ''
        blocks.append(f'<section class="tv-athlete"><h2>&#128193; {escape(a["name"])} <span class="badge">Athlete</span>{badge}</h2>'
                      f'{"".join(pipes) or "<p class=small>Nothing sent yet.</p>"}{rest}</section>')
    style = ('<style>.tv-athlete{border:1px solid #dde4f3;border-radius:12px;padding:10px 14px;margin:12px 0;background:#fff}'
             '.tv-athlete h2{font-size:1.1rem;margin:4px 0 8px}.tv-part{margin:6px 0 6px 8px}.tv-part ul{margin:4px 0;padding-left:18px}'
             '.role{font-size:.8rem;border-radius:6px;padding:1px 6px;background:#e8eefc}.role.testing{background:#fde7c8}.role.export{background:#e3f6ec}'
             '.new{color:#1f7a3f;font-size:.8rem}</style>')
    body = (f'<p class="small" style="text-align:center">Coach view of the team\'s Atlas (read only)</p><h1>&#9649; {escape(team)}</h1>'
            + (''.join(blocks) or '<p>No athletes in this team yet.</p>'))
    return _page(f'{team}: athletes\' Atlas', body).replace('</head>', style + '</head>', 1)


# ---------------------------------------------------------------- face scan lock (owner 2026-12-10), see face_lock.py
FACE_STYLE = """
.face{max-width:520px;margin:0 auto;text-align:center}.face video{width:100%;max-width:420px;aspect-ratio:4/3;object-fit:cover;
border-radius:16px;background:#0b1220;transform:scaleX(-1);margin:10px 0}.face .status{min-height:1.4em;font-weight:600}
.face .status.err{color:#b42318}.face .status.ok{color:#067647}.face button{font:inherit;font-weight:700;border:0;border-radius:12px;
padding:12px 18px;background:#2f5bd3;color:#fff;cursor:pointer}.face button[disabled]{opacity:.5;cursor:default}
.face .consent{text-align:left;background:#f4f7ff;border:1px solid #c9d6f5;border-radius:12px;padding:10px 14px;margin:10px 0;font-size:.9rem}
.face .consent label{display:flex;gap:8px;align-items:flex-start;font-weight:600;margin-top:8px}
.facebar{display:flex;justify-content:space-between;align-items:center;gap:10px;background:#eef6f1;border:1px solid #b8e3c9;
border-radius:12px;padding:8px 12px;margin:0 0 12px;font-size:.9rem}.facebar button{font:inherit;font-weight:700;border:0;border-radius:10px;
padding:8px 12px;background:#2f5bd3;color:#fff;cursor:pointer}.facebar .link{background:none;color:#2f5bd3;text-decoration:underline;padding:0;font-weight:500}
.face.way{border:1px solid #c9d2e0;border-radius:14px;padding:14px 16px;margin:14px auto;text-align:left}.face.way h2{margin:0 0 6px}
.face.pin label{display:block;font-weight:600;margin:10px 0}.face.pin input{display:block;font:inherit;font-size:1.2rem;letter-spacing:.3em;
width:9em;padding:9px 11px;border:1px solid #b9c3cf;border-radius:9px;margin-top:4px;background:#fff}.facebar form{display:inline}
.facepanel{margin:0 0 12px}.facepanel[hidden]{display:none}
"""


def _face_widget(token: str, mode: str, button: str) -> str:
    return (f'<div class="face" id="face" data-mode="{escape(mode)}" data-base="/drop/{escape(token)}">'
            '<video id="face-video" playsinline muted autoplay aria-label="Camera preview of your face"></video>'
            f'<p class="status" id="face-status" role="status" aria-live="polite">The face scan loads when you press the button.</p>'
            f'<button type="button" id="face-go">{escape(button)}</button></div>'
            '<script type="module" src="/v2/face-lock.js"></script>')


FACE_CONSENT_VERSION = 'atlas-face-consent/2'
FACE_CONSENT = ('I agree that the app keeps and uses my face template for one purpose: checking that it is me when I open or close my page.')


def face_facts() -> list[str]:
    """What the athlete reads before they agree to the face scan."""
    return ['Your browser turns the camera picture into 128 numbers that describe your face (a face template). No photo or video is sent or kept.',
            'The template is used only to check that it is you when you open or close this page. It is not used to find or recognise you anywhere '
            'else, not shown to your coach, not sent to the AI and not used to train anything. It is kept encrypted.',
            'Your face template is biometric data. You can take your consent back at any time: open your page and delete the face scan, then use '
            'a PIN. Your coach can also reset it. It is deleted with your page, and by itself after 12 months without use.',
            'Limit: a good photo or video of you might pass the scan. Keep your link private.']


def _hi(athlete_name: str) -> str:
    first = _first(athlete_name)
    return f'Hi {escape(first)}. ' if first else ''


def _pin_error(error: str) -> str:
    return f'<p class="status err" role="alert">{escape(error)}</p>' if error else ''


def choose_page(athlete_name: str, token: str, face_ok: bool, error: str = '') -> str:
    """First visit: a PIN or a face scan, the athlete's own choice (owner 2026-12-25). face_ok False: under 18 and no yes from the parent."""
    who = escape(_first(athlete_name) or 'the athlete')
    pin = f"""<section class="face way pin" id="pin"><h2>Use a PIN</h2>{_pin_error(error)}
<form method="post" action="/drop/{escape(token)}/pin/set">
<label>Choose 6 digits<input type="password" name="pin" inputmode="numeric" pattern="[0-9]{{6}}" maxlength="6" autocomplete="new-password" required></label>
<label>Type them again<input type="password" name="again" inputmode="numeric" pattern="[0-9]{{6}}" maxlength="6" autocomplete="new-password" required></label>
<button type="submit">Use this PIN</button></form>
<p class="small">No camera and no face data. If you forget the PIN, your coach can reset it.</p></section>"""
    other = (f'<p class="small">{escape(privacy.who_text())} <a href="{privacy.POLICY_URL}" target="_blank" rel="noopener noreferrer">Privacy policy</a>. '
             f'Need another way to show that it is you? Ask your coach or write to {escape(privacy.CONTACT)}.</p>')
    if not face_ok:
        return _face_doc('Choose a PIN', f"""<h1>Choose a PIN to open your page</h1><p class="intro">{_hi(athlete_name)}Only {who} should do this.</p>{pin}{other}""")
    facts = ''.join(f'<li>{escape(x)}</li>' for x in face_facts())
    return _face_doc('Choose how you open your page', f"""<h1>Choose how you open your page</h1>
<p class="intro">{_hi(athlete_name)}Pick one way to show that it is you. Both open the same page with everything in it, and you can change it later.
You do not have to use the face scan. Only {who} should do this.</p>
{pin}
<section class="face way"><h2>Use a face scan</h2><div class="consent"><b>Before you agree</b><ul class="small">{facts}</ul>
<label><input type="checkbox" id="face-consent"> {escape(FACE_CONSENT)}</label></div>
{_face_widget(token, 'enrol', 'Start the face scan')}</section>{other}""")


def pin_page(athlete_name: str, token: str, error: str = '') -> str:
    return _face_doc('Open your page', f"""<h1>Type your PIN to open your page</h1><p class="intro">{_hi(athlete_name)}</p>
<section class="face way pin">{_pin_error(error)}<form method="post" action="/drop/{escape(token)}/pin/open">
<label>Your PIN<input type="password" name="pin" inputmode="numeric" pattern="[0-9]{{6}}" maxlength="6" autocomplete="current-password" required autofocus></label>
<button type="submit">Open</button></form><p class="small">Forgot it? Ask your coach to reset it. Then you choose again.</p></section>""")


MUSE_WAITING = ('<section class="card" id="muse"><h2>Muse headband</h2><p class="small">Not available yet: we are waiting for permission from Muse. '
                'Nothing connects or records until then.</p><p><button type="button" disabled style="opacity:.5;cursor:not-allowed">Connect Muse</button></p></section>')


def _muse_link(token: str) -> str:
    return (f'<section class="card" id="muse"><h2>Muse headband</h2><p class="small">Record your EEG here. It goes into your Atlas by itself.</p>'
            f'<p><a class="btn checkin" href="/drop/{escape(token)}/muse">Record with Muse</a></p></section>')


def muse(athlete_name: str, token: str) -> str:
    """Connect Muse, Record, Stop (owner 2026-12-31). The work is in v2/muse.js and muse_live.py."""
    base = escape(f'/drop/{token}')
    return _face_doc('Record with Muse', f"""<p><a href="{base}">Back to my Atlas</a></p><h1>Record with your Muse headband</h1>
<p class="intro">{_hi(athlete_name)}Switch the headband on, put it on, and close the Muse app. Then connect, record and stop.</p>
<div class="face" id="muse" data-base="{base}/muse"><p class="status" id="muse-status" role="status" aria-live="polite"></p>
<p id="muse-time" style="font-size:2.4rem;font-weight:700;margin:6px 0" hidden>0:00</p>
<button type="button" id="muse-connect" hidden>Connect Muse</button> <button type="button" id="muse-record" hidden>Record</button>
<button type="button" id="muse-stop" hidden>Stop</button><p class="small" id="muse-loss"></p></div>
<ul class="small"><li>Nothing is recorded before you press Record. The recording goes to your Atlas only, where your coach can see it.</li>
<li>Keep this page open while you record. If it closes, what had already been sent is added within about an hour.</li>
<li>At least {muse_live.MIN_S} seconds are needed. Works with Muse 2 and Muse S in Chrome or Edge, on a computer or an Android phone.</li></ul>
<noscript><p>This page needs JavaScript.</p></noscript><script type="module" src="/v2/muse.js"></script>""")


def face_page(athlete_name: str, token: str) -> str:
    """Every later visit of an athlete who chose the face scan."""
    return _face_doc('Open your Atlas', f"""<h1>Scan your face to open your Atlas</h1>
<p class="intro">{_hi(athlete_name)}Look at the camera in good light, without sunglasses or a mask.</p>
{_face_widget(token, 'unlock', 'Scan my face')}
<p class="small">The scan runs on this device: no picture is sent. Not working, or do you want a PIN instead? Ask your coach to reset your face scan.
Then you choose again.</p>""")


def _face_doc(title: str, body: str) -> str:
    return _page(title, body).replace('</style>', FACE_STYLE + '</style>', 1)


def face_bar(token: str) -> str:
    return f"""<style>{FACE_STYLE}</style><div class="facebar"><span>&#128274; Opened with your face scan.</span>
<span><button type="button" id="face-out">Log out (scan your face)</button></span></div>
<div class="facepanel" id="face-panel" hidden>{_face_widget(token, 'logout', 'Scan my face to log out')}
<p class="small" style="text-align:center"><button type="button" class="link" id="face-forget" form="none">Delete my face scan and log out</button><br>Then you can choose a PIN instead.</p></div>"""


def pin_bar(token: str) -> str:
    act = f'/drop/{escape(token)}/pin'
    return f"""<style>{FACE_STYLE}</style><div class="facebar"><span>&#128274; Opened with your PIN.</span>
<span><form method="post" action="{act}/change"><button type="submit" class="link">Delete my PIN and choose again</button></form>
<form method="post" action="{act}/logout"><button type="submit">Log out</button></form></span></div>"""


def face_needed(token: str) -> str:
    return _page('Open your page first', f'<h1>Open your page first</h1><p class="intro">Your page is locked. '
                 f'<a href="/drop/{escape(token)}">Open it with your face scan or PIN</a>, then send your file again.</p>')
