"""Pages for the sign-in window and the athlete's connect link: plain HTML, no script, no tracking."""
from __future__ import annotations

from html import escape

from ..checkin_page import _shell

WHAT = {'sleep': 'nightly sleep (bedtime, wake time, hours asleep, awakenings)',
        'activity': 'timed workouts (sport, distance, time and, when recorded, heart rate, power and training load)',
        'weight': 'weigh-ins (body weight and body fat %)',
        'hrv': 'overnight heart rate variability and sleeping heart rate (shown to your coach, not used in calculations)',
        'file': 'the files you save into its Atlas folder (videos, PDFs, recordings), and nothing else in your Dropbox',
        'nutrition': ('the food and drinks you log (energy, carbohydrate, protein, fat, vitamins, minerals, caffeine, water) as '
                      'day totals, which app logged them, and your weigh-ins. Nothing else in the account is read'),
        'lab': ('the results of these blood tests in your health record: ferritin, haemoglobin, creatine kinase (CK), '
                '25-OH vitamin D, CRP, morning cortisol, total testosterone and urea nitrogen (BUN), with their dates, units and '
                'the lab\'s ranges, plus the sex on your record (it picks the right reference range). Nothing else in your record '
                'is kept')}


def consent_text(provider) -> list[str]:
    kinds = '; '.join(WHAT[k] for k in provider.kinds)
    return [f'The Atlas reads {kinds} from your {provider.name} account.',
            'Your coach chooses which sessions to file and compares them only with your own earlier sessions. Nothing is '
            'shared with other athletes or teams.',
            'The Atlas never sees your password. It keeps an access key, stored encrypted, until you or your coach '
            'disconnect. Disconnecting deletes the key' + (' and tells ' + provider.name if provider.id in ('polar', 'garmin', 'intervals', 'wahoo', 'dropbox') else '') + '.',
            ('If your coach runs the Atlas AI analysis, your figures and your name are sent to Anthropic, a US AI provider.'
             if provider.ai_allowed else f'{provider.name} data is never sent to the AI analysis.'),
            'This is health data. You can ask your coach to export or delete it at any time.']


def landing(provider, athlete_first: str, go_url: str, expires: str) -> str:
    items = ''.join(f'<li>{escape(t)}</li>' for t in consent_text(provider))
    hi = f'Hi {escape(athlete_first)}, your' if athlete_first else 'Your'
    return _shell(f'Connect {provider.name}', f"""
<h1>Connect your {escape(provider.name)} account</h1>
<div class="card"><p class="intro">{hi} coach asks to connect your {escape(provider.name)} account to the Bio-Med Pipeline Atlas.</p>
<ul>{items}</ul>
<p><a href="{escape(go_url)}" style="display:inline-block;font-weight:600;background:#1f6feb;color:#fff;border-radius:10px;padding:12px 22px;text-decoration:none">I agree, continue to {escape(provider.name)}</a></p>
<p class="small">You sign in on {escape(provider.name)}'s own page. This link works once, until {escape(expires)} UTC.</p></div>""")


def result(ok: bool, provider_name: str, message: str, back: str | None = None) -> str:
    title = f'{provider_name} connected' if ok else f'{provider_name} not connected'
    tail = (f'<p><a href="{escape(back)}">Back to my Atlas</a></p>' if back else
            f'<p class="small">You can close this window{" and go back to the Atlas" if ok else ""}.</p>')
    return _shell(title, f"""
<h1>{escape(title)}</h1>
<div class="card{'' if ok else ' err'}"><p>{escape(message)}</p>
{tail}</div>""")


AUTO = {'sleep': 'each night of sleep', 'activity': 'each timed workout (a run, a ride, a row)', 'weight': 'each weigh-in',
        'hrv': "each night's heart rate variability", 'file': 'each video or file', 'lab': 'each new result of those tests',
        'nutrition': 'each finished day of food and drinks (the day after, once it is complete)'}


def athlete_text(provider, backfill_days: int) -> list[str]:
    """What the athlete agrees to when they connect an app from their own Atlas (automatic sending)."""
    kinds = '; '.join(WHAT[k] for k in provider.kinds)
    if hasattr(provider, 'nutrition_days') and 'nutrition' not in provider.kinds:
        kinds += "; the day's energy, carbohydrate, protein and fat, if you or an app log them there"
    if hasattr(provider, 'lift_sessions'):
        kinds += '; the description of your weight training activities, to read the weight and reps (you check them before they are used, then the text is deleted)'
    auto = ('each rower, SkiErg or BikeErg piece' if provider.id == 'concept2' else ', '.join(AUTO[k] for k in provider.kinds))
    if provider.id == 'fhir':
        return fhir_text(backfill_days)
    history = ('Polar only gives sessions recorded after you connect.' if provider.id == 'polar' else
               'The first time, the Atlas also takes what is already in the folder.' if provider.id == 'dropbox' else
               'The first time, the Atlas also takes your last 14 days.' if 'nutrition' in provider.kinds else
               f'The first time, the Atlas also takes your last {backfill_days} days.')
    if getattr(provider, 'push_only', False):
        history = f'{provider.name} only sends what you sync after connecting, not earlier days.'
    return [f'The Atlas reads {kinds} from your {provider.name} account.',
            f'From now on, {auto} you record goes into your Atlas by itself, usually within minutes of syncing your '
            f'device (at the latest within the hour). {history}',
            'Your coach chooses which sessions to use and compares them only with your own earlier sessions. Nothing is '
            'shared with other athletes or teams.',
            'The Atlas never sees your password. It keeps an access key, stored encrypted, until you or your coach '
            'disconnect. Disconnecting deletes the key and stops the sending' + (' and tells ' + provider.name if provider.id in ('polar', 'garmin', 'intervals', 'wahoo', 'dropbox') else '') + '.',
            ('If your coach runs the Atlas AI analysis, your figures and your name are sent to Anthropic, a US AI provider.'
             if provider.ai_allowed else f'{provider.name} data is never sent to the AI analysis.'),
            'This is health data. You can ask your coach to export or delete it at any time.']


def athlete_connect(provider, athlete_first: str, go_url: str, back_url: str, backfill_days: int) -> str:
    items = ''.join(f'<li>{escape(t)}</li>' for t in athlete_text(provider, backfill_days))
    hi = f'Hi {escape(athlete_first)}. ' if athlete_first else ''
    return _shell(f'Connect {provider.name}', f"""
<h1>Connect your {escape(provider.name)} account</h1>
<div class="card"><p class="intro">{hi}Connect {escape(provider.name)} once and what you record there comes into your Atlas by itself.</p>
<ul>{items}</ul>
<p><a href="{escape(go_url)}" style="display:inline-block;font-weight:600;background:#1f6feb;color:#fff;border-radius:10px;padding:12px 22px;text-decoration:none">I agree, continue to {escape(provider.name)}</a></p>
<p class="small">You sign in on {escape(provider.name)}'s own page, then come back here.</p>
<p><a href="{escape(back_url)}">Not now, back to my Atlas</a></p></div>""")


def back_to_atlas(provider_name: str, back: str, noun: str = 'sessions') -> str:
    """After the sign-in: a page of this site that sends the athlete back to their Atlas (a redirect straight from the
    provider would not carry the face-scan cookie, which only goes with same-site navigation)."""
    html = _shell(f'{provider_name} connected', f"""
<h1>{escape(provider_name)} is connected</h1>
<div class="card"><p>New {noun} now come into your Atlas by themselves. The Atlas is checking your last {noun} now.</p>
<p><a href="{escape(back)}" style="display:inline-block;font-weight:600;background:#1f6feb;color:#fff;border-radius:10px;padding:12px 22px;text-decoration:none">Back to my Atlas</a></p></div>""")
    return html.replace('</head>', f'<meta http-equiv="refresh" content="2;url={escape(back)}"></head>', 1)


def fhir_text(backfill_days: int) -> list[str]:
    """What the athlete agrees to when they connect their health record (SMART on FHIR)."""
    return [f'The Atlas reads {WHAT["lab"]}.',
            'Only tests a doctor ordered that reached your health system\'s record are there, and only US health systems '
            'that offer patient sign-in for apps (Epic MyChart first).',
            f'The first time, the Atlas takes the last {backfill_days} days. After that, new results come into your Atlas by '
            'themselves (checked every hour) for as long as your health system allows; some ask you to sign in again each time.',
            'Your coach chooses which results to use and compares them only with your own earlier results. Nothing is shared '
            'with other athletes or teams. The Atlas does not diagnose: values outside a range belong with your doctor.',
            'The Atlas never sees your password. It keeps an access key, stored encrypted, until you or your coach disconnect. '
            'Disconnecting deletes the key and stops the reading; you can also remove the app in your patient portal.',
            'If your coach runs the Atlas AI analysis, your figures and your name are sent to Anthropic, a US AI provider.',
            'This is health data. You can ask your coach to export or delete it at any time.']


def fhir_connect(first: str, url: str, back: str, q: str, systems: list[dict], problem: str | None, terms: list[str]) -> str:
    """Step 1: the athlete finds their health system (Epic\'s public list; test sandboxes when the Atlas is set to show them)."""
    items = ''.join(f'<li>{escape(t)}</li>' for t in terms)
    rows = ''.join(
        f'<li style="margin:8px 0"><a href="{escape(url)}/go?sys={escape(s["id"])}" style="display:inline-block;font-weight:600;'
        f'border:1px solid #1f6feb;color:#1f6feb;border-radius:8px;padding:8px 14px;text-decoration:none">{escape(s["name"])}</a></li>'
        for s in systems)
    hi = f'Hi {escape(first)}. ' if first else ''
    found = (f'<p>Tap your health system. Tapping it means you agree to what is shared, then you sign in on your patient '
             f'portal\'s own page and come straight back.</p><ul style="list-style:none;padding:0">{rows}</ul>' if systems else
             (f'<p class="small">No health system matches "{escape(q)}". Try another word from its name.</p>' if q else ''))
    return _shell('Connect your health record', f"""
<h1>Connect your health record</h1>
<div class="card"><p class="intro">{hi}Bring your blood test results from your doctor straight into your Atlas.</p>
<details><summary>What is shared</summary><ul>{items}</ul></details>
<form method="get" action="{escape(url)}" style="margin:12px 0"><label>Your health system or hospital
<input type="search" name="q" value="{escape(q)}" maxlength="60" placeholder="for example Cleveland Clinic" required></label>
<button type="submit">Find</button></form>
{f'<p class="err">{escape(problem)}</p>' if problem else ''}{found}
<p><a href="{escape(back)}">Not now, back to my Atlas</a></p></div>""")
