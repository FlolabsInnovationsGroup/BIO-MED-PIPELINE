"""Strava: a separate activity source, with every data workflow off until it is allowed.

Checked on 25 Dec 2026 against the API Agreement and API Policy in force since 1 June 2026
(https://www.strava.com/legal/api, https://www.strava.com/legal/api_policy):

  athlete's data shown only to that athlete          policy 2.3          -> no coach view
  no use in the operation of an AI application       policy 5.3          -> never in the AI evidence, no switch for it
  no analytics, no combining with other data         policy 5.4          -> not normalized, not in baselines, not on shelves
  no disclosure to third parties                     policy 5.10
  kept at most 7 days                                policy 6.2          -> the list expires by itself
  deleted activities gone within 48 hours            policy 6.3          -> webhook delete, and the 7 days
  standard tier: 10 connected athletes               policy 3.3

So what works is signing in, testing, disconnecting and, after ATLAS_STRAVA_WORKFLOWS=athlete_list is set, a list that only
the athlete sees on their own page. The other workflows need Strava's written permission AND a code change.
FIT, GPX and TCX files are a different route (recordings.py): the athlete's own original files, without Strava's API.
"""
from __future__ import annotations

import datetime as dt
import os

from .base import ConnectorError, Provider, RateLimited, TokenSet, utc_now

SITE = 'https://www.strava.com'
API = f'{SITE}/api/v3'
KEEP_DAYS = 7
WORKFLOWS = {
    'connect': {'allowed': True, 'rule': 'Sign-in with the athlete\'s consent, connection test, disconnect.'},
    'athlete_list': {'allowed': 'switch', 'rule': 'Shown only to the athlete, kept 7 days at most (policy 2.3, 6.2).'},
    'coach_view': {'allowed': False, 'rule': 'Data may be shown only to the athlete it belongs to (policy 2.3).'},
    'analysis': {'allowed': False, 'rule': 'No analytics and no combining with other data (policy 5.4).'},
    'store_originals': {'allowed': False, 'rule': 'Nothing may be kept longer than 7 days (policy 6.2).'},
    'ai': {'allowed': False, 'rule': 'No use in an AI application (policy 5.3).'}}
SHOWN = ('id', 'name', 'sport_type', 'start_date_local', 'distance', 'moving_time')      # the only fields that are kept


def workflows() -> dict:
    on = {x.strip() for x in os.environ.get('ATLAS_STRAVA_WORKFLOWS', '').split(',')}
    return {k: {'enabled': w['allowed'] is True or (w['allowed'] == 'switch' and k in on), 'needs_strava_permission': w['allowed'] is False, 'rule': w['rule']}
            for k, w in WORKFLOWS.items()}


class Strava(Provider):
    id, name = 'strava', 'Strava'
    kinds = ()                                # nothing for the import window, the shelves or the gateway
    activity_source = True
    ai_allowed = False
    docs_url = 'https://developers.strava.com/docs/'
    register_url = 'https://www.strava.com/settings/api'
    terms_note = ('Strava API Policy (1 June 2026): only the athlete may see their data, at most 7 days, no analysis, no AI. '
                  'For training analysis, add the original FIT, GPX or TCX file instead.')
    history_note = 'Only the last 7 days are listed.'
    waiting_for = ('A Strava API application, and Strava\'s written permission for anything beyond the athlete\'s own list.')
    limits = tuple(w['rule'] for k, w in WORKFLOWS.items() if k != 'connect')
    unsupported = {'historical_sync': 'Strava data may be kept 7 days at most, so there is no history to fetch.',
                   'device_discovery': 'Not read: the permitted list does not need the device.'}

    def authorize_url(self, redirect_uri, state, code_challenge):
        return self._q(f'{SITE}/oauth/authorize', {'client_id': self.credentials()[0], 'redirect_uri': redirect_uri, 'response_type': 'code',
                                                   'approval_prompt': 'auto', 'scope': 'activity:read', 'state': state})

    def _token(self, data: dict, what: str) -> TokenSet:
        cid, secret = self.credentials()
        with self.http() as c:
            d = self._check(c.post(f'{SITE}/oauth/token', data={**data, 'client_id': cid, 'client_secret': secret}), what).json()
        if not d.get('access_token'):
            raise ConnectorError('Strava did not return an access key.')
        uid = (d.get('athlete') or {}).get('id')
        return TokenSet(d['access_token'], d.get('refresh_token'), float(d.get('expires_at') or utc_now() + 21600), str(uid) if uid else None, d.get('scope'))

    def exchange_code(self, code, redirect_uri, code_verifier):
        return self._token({'grant_type': 'authorization_code', 'code': code}, 'the sign-in')

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('Strava access expired and cannot be renewed; connect again.')
        new = self._token({'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token}, 'renewing access')   # the old refresh key stops working
        new.user_id, new.scope, new.extra = tokens.user_id, new.scope or tokens.scope, tokens.extra
        return new

    def _get(self, tokens, path, params=None, what='activities'):
        with self.http() as c:
            return self._check(c.get(f'{API}{path}', params=params, headers={'Authorization': f'Bearer {tokens.access_token}'}), what)

    def grant_active(self, tokens) -> bool:
        try:
            return str((self._get(tokens, '/athlete', what='the athlete').json() or {}).get('id')) == tokens.user_id
        except RateLimited:
            raise
        except (ConnectorError, ValueError):
            return False

    def revoke(self, tokens):
        with self.http() as c:       # /oauth/deauthorize ends on 1 June 2027
            self._check(c.post(f'{SITE}/oauth/revoke', auth=self.credentials(), data={'token': tokens.refresh_token or tokens.access_token}), 'disconnecting')

    def activities(self, tokens) -> list[dict]:
        """The last 7 days, with only the fields the athlete's list shows."""
        if not workflows()['athlete_list']['enabled']:
            raise ConnectorError('Reading Strava activities is switched off.')
        after, out = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=KEEP_DAYS)).timestamp()), []
        for page in range(1, 11):
            rows = self._get(tokens, '/athlete/activities', {'after': after, 'page': page, 'per_page': 100}).json()
            out += [{k: r.get(k) for k in SHOWN} | {'synthetic': bool(r.get('synthetic'))} for r in rows if isinstance(r, dict)]
            if len(rows) < 100:
                break
        return out
