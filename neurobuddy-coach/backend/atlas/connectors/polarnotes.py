"""The notes an athlete types on a workout in Polar Flow -> P04 lifts (owner 2027-01-01: "on polar and any other tracking app, they
write down the weight and reps for their workouts").

The Polar connection in use (AccessLink v3, polar.py) gives no notes. Polar's AccessLink Dynamic API v4 does: GET
/training-sessions/list, field `note` (https://www.polar.com/polar-api-v4/, read 2027-01-01). Its sets (strengthTrainingResults)
hold a movement and heart rate but no weight and no reps, so they are not used.
v4 has its own sign-in at auth.polar.com with its own permission, so this is a second, separate connection: the v3 one stays as it is.
OAuth 2.0 authorization code, client id and secret as HTTP Basic, scope training_sessions:read; keys last 12 hours and are renewed.
No features are asked for, so one call may cover 90 days. startTime is the athlete's own clock. Sports come as numbers without a
name, so every note is looked at, and only those that hold a lift are kept. lifts.py does the rest: a person checks, then the text is erased.

OFF until ATLAS_POLAR_NOTES=1, because {base}/api/v3/connectors/polarnotes/callback has to be added to the client at
admin.polaraccesslink.com first. It uses the ATLAS_POLAR_CLIENT_ID and _SECRET. The sign-in worked on a real
account (2027-01-01); reading real notes is not confirmed yet.
"""
from __future__ import annotations

import datetime as dt
import os

from .base import ConnectorError, Provider, TokenSet, utc_now
from .timeutil import from_iso_local

AUTH = 'https://auth.polar.com/oauth/authorize'
TOKEN = 'https://auth.polar.com/oauth/token'
API = 'https://www.polaraccesslink.com/v4/data'
SCOPE = 'training_sessions:read'
LOOK_BACK = 30                       # days looked at in every check: notes are often typed or corrected later


class PolarNotes(Provider):
    id, name = 'polarnotes', 'Polar workout notes'
    athlete_title = 'Polar workout notes (weight and reps)'
    connect_label = 'Connect Polar notes'
    athlete_steps = ('In Polar Flow, type your lifts in the notes of a workout, with weight, unit and reps, for example: Squat 100 kg x 5, Bench 80 kg x 8. '
                     'Polar asks for this permission separately from the Polar connection above.')
    docs_url = 'https://www.polar.com/polar-api-v4/'
    register_url = 'https://admin.polaraccesslink.com/'
    terms_note = 'Polar AccessLink agreement: free today, explicit athlete consent.'
    history_note = 'The notes of the last 30 days.'
    waiting_for = 'The callback address added at admin.polaraccesslink.com, ATLAS_POLAR_NOTES=1, then a test with a real Polar Flow account.'

    def credentials(self):
        return os.environ.get('ATLAS_POLAR_CLIENT_ID', '').strip(), os.environ.get('ATLAS_POLAR_CLIENT_SECRET', '').strip()

    def configured(self):
        return os.environ.get('ATLAS_POLAR_NOTES', '').strip() == '1' and super().configured()

    def describe(self):
        return {**super().describe(), 'env': ['ATLAS_POLAR_NOTES', 'ATLAS_POLAR_CLIENT_ID', 'ATLAS_POLAR_CLIENT_SECRET']}

    def authorize_url(self, redirect_uri, state, code_challenge):
        return self._q(AUTH, {'client_id': self.credentials()[0], 'response_type': 'code', 'scope': SCOPE, 'redirect_uri': redirect_uri, 'state': state})

    def _token(self, data, what, old=None):
        with self.http() as c:
            d = self._check(c.post(TOKEN, auth=self.credentials(), headers={'Accept': 'application/json'}, data=data), what).json() or {}
        if not d.get('access_token'):
            raise ConnectorError('Polar did not return an access key.')
        return TokenSet(d['access_token'], d.get('refresh_token') or old, utc_now() + float(d.get('expires_in') or 43199), None, d.get('scope') or SCOPE)

    def exchange_code(self, code, redirect_uri, code_verifier):
        return self._token({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri}, 'the sign-in')

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('Polar access expired; connect again.')
        return self._token({'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token}, 'renewing access', tokens.refresh_token)

    def lift_sessions(self, tokens, start: dt.date, end: dt.date) -> list[dict]:
        start = min(start, end - dt.timedelta(days=LOOK_BACK))
        # a local date and time without a zone: Polar answered 400 to dates alone on a real account (2027-01-01)
        with self.http() as c:                                   # `to` is exclusive; a day more for athletes ahead of UTC
            r = c.get(f'{API}/training-sessions/list', params={'from': f'{start.isoformat()}T00:00:00', 'to': f'{(end + dt.timedelta(days=2)).isoformat()}T00:00:00'},
                      headers={'Authorization': f'Bearer {tokens.access_token}', 'Accept': 'application/json'})
        if r.status_code == 400:                                 # the reason goes to the server log, never the notes or the key
            print(f'[atlas connectors] polarnotes 400: {r.text[:200]!r}', flush=True)
        self._check(r, 'workout notes')
        d = r.json() if r.content else {}
        rows = d.get('trainingSessions') if isinstance(d, dict) else None
        return [s for s in map(self._note, rows if isinstance(rows, list) else []) if s]

    @staticmethod
    def _note(x) -> dict | None:
        note, sid = (x.get('note'), (x.get('identifier') or {}).get('id')) if isinstance(x, dict) else (None, None)
        if not isinstance(note, str) or not note.strip() or not sid:
            return None
        try:
            date = from_iso_local(x['startTime']).date().isoformat()
        except (KeyError, ValueError, TypeError):
            return None
        return {'id': str(sid), 'date': date, 'name': str(x.get('name') or ''), 'text': note[:6000], 'strength': None, 'loose': True,
                'device': (x.get('product') or {}).get('modelName'), 'synthetic': bool(x.get('synthetic')), 'check': True}
