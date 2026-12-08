"""The athlete's personal drop page (/drop/<token>): plain HTML form, no script, no tracking, no login (owner rule).

The athlete downloads a file from their own app (Garmin, WHOOP, Oura, Apple Health, Polar Flow, Google Takeout) and
drops it here. The export readers (exports.py) list what it holds in the coach's Incoming tray; the coach files it.
The page never shows the athlete any of their data back, only what was received.
"""
from __future__ import annotations

from html import escape

from ..checkin_page import _shell

ACCEPT = '.zip,.xml,.fit,.csv,.json'
WORDS = {'sleep': ('night of sleep', 'nights of sleep'), 'activity': ('workout', 'workouts'), 'weight': ('weigh-in', 'weigh-ins'),
         'hrv': ('day of HRV / resting heart rate', 'days of HRV / resting heart rate')}

# How to get each app's file. Checked against the providers' help pages on 2026-12-08 (see docs/ATLAS_STATUS.md).
HOW = [
    {'name': 'Garmin Connect', 'url': 'https://connect.garmin.com/modern/activities',
     'steps': 'One session: open the activity, the gear (or ... ) menu, Export Original. You get a .zip with the .fit file '
              'inside: drop the .zip as it is. Everything: Account settings, Data Management, Export Your Data (emailed).'},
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
"""


def _page(title, body, manifest=None):
    html = _shell(title, body).replace('</style>', EXTRA_STYLE + '</style>', 1)
    if manifest:
        html = html.replace('</head>', f'<link rel="manifest" href="{escape(manifest)}"></head>', 1)
    return html


def _first(name):
    return (name or '').split()[0] if (name or '').strip() else ''


def form(athlete_name: str, token: str, max_mb: int, max_files: int, ai_note: str) -> str:
    apps = ''.join(
        f'<details><summary>{escape(a["name"])}</summary><p class="small">{escape(a["steps"])}</p>'
        + (f'<a class="open" href="{escape(a["url"])}" target="_blank" rel="noopener noreferrer">Open {escape(a["name"])}</a>'
           if a['url'] else '') + '</details>' for a in HOW)
    first = _first(athlete_name)
    return _page('Send your data to your coach', f"""
<h1>{('Hi ' + escape(first) + ', send') if first else 'Send'} your training data to your coach</h1>
<p class="intro">This is your personal page{(' for ' + escape(athlete_name)) if athlete_name else ''}. Download a file from your
watch or ring app (steps below), then tap + and send it. You can come back and send more at any time.</p>
<form class="card" method="post" enctype="multipart/form-data" action="/drop/{escape(token)}">
<label class="plus"><b aria-hidden="true">+</b><span class="pick">Choose files (.zip, .fit, .csv, .xml, .json)</span>
<span class="chosen">File chosen. Now tap Send.</span>
<input type="file" name="upload" multiple required accept="{ACCEPT}" aria-label="Choose files to send"></label>
<p class="small">Up to {max_files} files at a time, {max_mb} MB each.</p>
<button type="submit">Send to my coach</button></form>
<section class="card apps"><h2>How to get the file from your app</h2>{apps}</section>
<section class="card"><h2>What happens to your file</h2><ul class="small">
<li>The Atlas reads the nights, sessions and weigh-ins in it, then deletes the file itself.</li>
<li>Your coach chooses which ones to use and compares them only with your own earlier data.</li>
<li>{escape(ai_note)}</li>
<li>This is health data. You can ask your coach to export or delete it at any time. Do not share this link: anyone who
has it can send files to your coach (they cannot see your data).</li></ul></section>""",
                 manifest=f'/drop/{token}/manifest.webmanifest')


def received(token: str, results: list[dict]) -> str:
    rows = []
    for r in results:
        if r.get('ok'):
            what = ', '.join(f'{n} {WORDS[k][n != 1] if k in WORDS else k}' for k, n in r['counts'].items()) or 'nothing the Atlas can use'
            rows.append(f'<li class="ok"><b>Received</b>: {escape(r["filename"])} ({escape(r["source_name"])}: {escape(what)})</li>')
        else:
            rows.append(f'<li class="no"><b>Not received</b>: {escape(r["filename"])}. {escape(r["error"])}</li>')
    any_ok = any(r.get('ok') for r in results)
    title = 'Received' if any_ok else 'Not received'
    return _page(title, f"""
<h1>{title}</h1>
<div class="card{'' if any_ok else ' err'}"><ul class="got">{''.join(rows)}</ul>
<p class="small">{'Your coach will see it in the Atlas.' if any_ok else 'Nothing was sent to your coach.'}</p>
<p><a href="/drop/{escape(token)}">Send another file</a></p></div>""")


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
