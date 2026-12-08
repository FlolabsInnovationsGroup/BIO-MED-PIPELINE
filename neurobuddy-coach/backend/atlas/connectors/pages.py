"""Pages for the sign-in window and the athlete's connect link: plain HTML, no script, no tracking."""
from __future__ import annotations

from html import escape

from ..checkin_page import _shell

WHAT = {'sleep': 'nightly sleep (bedtime, wake time, hours asleep, awakenings)',
        'activity': 'timed workouts (sport, distance, time, average heart rate)',
        'weight': 'weigh-ins (body weight and body fat %)'}


def consent_text(provider) -> list[str]:
    kinds = '; '.join(WHAT[k] for k in provider.kinds)
    return [f'The Atlas reads {kinds} from your {provider.name} account.',
            'Your coach chooses which sessions to file and compares them only with your own earlier sessions. Nothing is '
            'shared with other athletes or teams.',
            'The Atlas never sees your password. It keeps an access key, stored encrypted, until you or your coach '
            'disconnect. Disconnecting deletes the key' + (' and tells ' + provider.name if provider.id in ('polar', 'garmin') else '') + '.',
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


def result(ok: bool, provider_name: str, message: str) -> str:
    title = f'{provider_name} connected' if ok else f'{provider_name} not connected'
    return _shell(title, f"""
<h1>{escape(title)}</h1>
<div class="card{'' if ok else ' err'}"><p>{escape(message)}</p>
<p class="small">You can close this window{' and go back to the Atlas' if ok else ''}.</p></div>""")
