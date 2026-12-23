"""Concept2 Logbook API (log.concept2.com/developers/documentation): free, self-serve app keys.

OAuth 2.0 authorization code, scopes user:read,results:read; access tokens expire and refresh tokens (valid a year)
rotate on each use. Results carry distance (m) and time in tenths of a second; the date is the end of the piece as the
monitor stored it. ATLAS_CONCEPT2_BASE can point at the development server (https://log-dev.concept2.com).
The Logbook API documents no revoke call: disconnecting deletes the Atlas's tokens, and the athlete can remove the
Atlas under Edit Profile > Applications in their Logbook.
"""
from __future__ import annotations

import os

from .base import ConnectorError, Item, Provider, TokenSet, utc_now
from .sports import p11_sport
from .timeutil import clock

SCOPE = 'user:read,results:read'


def _base() -> str:
    return os.environ.get('ATLAS_CONCEPT2_BASE', 'https://log.concept2.com').rstrip('/')


class Concept2(Provider):
    id, name = 'concept2', 'Concept2 Logbook'
    kinds = ('activity',)
    pipelines = {'activity': 'P11/event'}
    docs_url = 'https://log.concept2.com/developers/documentation'
    register_url = 'https://log.concept2.com/developers/keys'
    terms_note = 'Concept2 Logbook API: free app keys; rower, SkiErg and BikeErg results.'

    def authorize_url(self, redirect_uri, state, code_challenge):
        cid, _ = self.credentials()
        return self._q(f'{_base()}/oauth/authorize', {'client_id': cid, 'scope': SCOPE, 'response_type': 'code',
                                                      'redirect_uri': redirect_uri, 'state': state})

    def _token(self, data, what):
        cid, secret = self.credentials()
        with self.http() as c:
            r = self._check(c.post(f'{_base()}/oauth/access_token',
                                   data={'client_id': cid, 'client_secret': secret, 'scope': SCOPE, **data}), what)
        d = r.json()
        if not d.get('access_token'):
            raise ConnectorError('Concept2 did not return an access key.')
        return TokenSet(d['access_token'], d.get('refresh_token'), utc_now() + float(d.get('expires_in') or 3600), None, SCOPE)

    def exchange_code(self, code, redirect_uri, code_verifier):
        return self._token({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri}, 'the sign-in')

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('Concept2 access expired; connect again.')
        new = self._token({'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token}, 'renewing access')
        new.user_id = tokens.user_id
        return new

    def after_connect(self, tokens, member_id):
        with self.http() as c:
            r = self._check(c.get(f'{_base()}/api/users/me', headers={'Authorization': f'Bearer {tokens.access_token}',
                                                                     'Accept': 'application/json'}), 'the Logbook user')
        tokens.user_id = str(((r.json() or {}).get('data') or {}).get('id') or '')
        return tokens

    def list_items(self, tokens, kind, start, end, cached=None):
        if kind != 'activity':
            return []
        out, page = [], 1
        with self.http() as c:
            while page <= 8:      # at most 2,000 results per listing
                r = self._check(c.get(f'{_base()}/api/users/me/results',
                                      params={'from': start.isoformat(), 'to': f'{end.isoformat()} 23:59:59', 'number': 250, 'page': page},
                                      headers={'Authorization': f'Bearer {tokens.access_token}', 'Accept': 'application/json'}), 'results')
                d = r.json() or {}
                rows = d.get('data') or []
                out += [i for i in (self._result(x) for x in rows) if i]
                pag = ((d.get('meta') or {}).get('pagination') or {})
                if not rows or page >= int(pag.get('total_pages') or 1):
                    break
                page += 1
        return [i for i in out if start.isoformat() <= i.date <= end.isoformat()]

    def _result(self, x):
        sport = p11_sport(x.get('type'))
        tenths, dist = x.get('time'), x.get('distance')
        if not sport or not tenths:
            return None
        secs = float(tenths) / 10
        date = str(x.get('date') or '')[:10]
        hr = (x.get('heart_rate') or {}).get('average')
        kind = {'rower': 'Rower', 'skierg': 'SkiErg', 'bike': 'BikeErg'}.get(str(x.get('type')), str(x.get('type')).capitalize())
        summary = {'sport': sport, 'distance_m': float(dist) if dist else None, 'time_s': secs, 'avg_hr_bpm': hr,
                   'name': f'{kind} {x.get("workout_type") or ""}'.strip(), 'device': f'Concept2 {kind}',
                   'workout_type': x.get('workout_type'),
                   'start_local': str(x.get('date') or '')[11:16] or None,
                   'indoor': str(x.get('type')) not in ('water', 'snow', 'rollerski', 'paddle')}     # the machines are indoors
        return Item(str(x.get('id')), 'activity', date, f'{kind} {int(dist or 0)} m · {clock(secs)}', summary, raw=x,
                    synthetic=bool(x.get('synthetic')))
