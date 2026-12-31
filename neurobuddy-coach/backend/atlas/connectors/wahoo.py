"""Wahoo Cloud API (developers.wahooligan.com). Owner 2026-12-11. Registration is free and needs Wahoo's approval;
the Wahoo API Agreement (checked 2026-12-11) says nothing about AI, bars selling or licensing Wahoo data to third parties.

OAuth 2.0 authorization code, scopes user_read workouts_read offline_data (offline_data = refresh token, and webhooks
need it). Access tokens last about 2 hours; refresh tokens are single use. Disconnect = DELETE /v1/permissions.
Webhook (set in the Wahoo developer portal): {"event": "workout_summary", "webhook_token": ..., "user": {"id"},
"workout_summary": {...}}; the token is checked against ATLAS_WAHOO_WEBHOOK_TOKEN.

Wahoo publishes no workout_type_id list we can verify (only 0 = cycling is documented), so the sport, start, time,
distance and heart rate come from the workout's own FIT file (workout_summary.file.url) read with the Atlas FIT reader.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from .base import ConnectorError, Item, Provider, TokenSet, utc_now
from .timeutil import from_iso_local

API = 'https://api.wahooligan.com'
SCOPE = 'user_read workouts_read offline_data'


class Wahoo(Provider):
    id, name = 'wahoo', 'Wahoo'
    kinds = ('activity',)
    pipelines = {'activity': 'P11/event'}
    docs_url = 'https://developers.wahooligan.com/cloud'
    register_url = 'https://developers.wahooligan.com/'
    terms_note = 'Wahoo API Agreement: free today, app approved by Wahoo, Wahoo data never sold or licensed on.'

    def _auth(self, tokens):
        return {'Authorization': f'Bearer {tokens.access_token}', 'Accept': 'application/json'}

    def authorize_url(self, redirect_uri, state, code_challenge):
        cid, _ = self.credentials()
        return self._q(f'{API}/oauth/authorize', {'client_id': cid, 'redirect_uri': redirect_uri, 'scope': SCOPE,
                                                  'response_type': 'code', 'state': state})

    def _token(self, data, what):
        cid, secret = self.credentials()
        with self.http() as c:
            r = self._check(c.post(f'{API}/oauth/token', data={'client_id': cid, 'client_secret': secret, **data}), what)
        d = r.json() or {}
        if not d.get('access_token'):
            raise ConnectorError('Wahoo did not return an access key.')
        return TokenSet(d['access_token'], d.get('refresh_token'), utc_now() + float(d.get('expires_in') or 7200), None, SCOPE)

    def exchange_code(self, code, redirect_uri, code_verifier):
        return self._token({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri}, 'the sign-in')

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('Wahoo access expired; connect again.')
        new = self._token({'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token}, 'renewing access')
        new.user_id = tokens.user_id
        return new

    def after_connect(self, tokens, member_id):
        tokens.user_id = self.late_user_id(tokens)
        return tokens

    def late_user_id(self, tokens) -> str | None:
        """Who signed in. A Wahoo account without a profile answers 404 (seen on a real account 2026-12-31): the connection goes on
        without the number, every check asks again, and until then the webhook cannot name the athlete."""
        with self.http() as c:
            r = c.get(f'{API}/v1/user', headers=self._auth(tokens))
        if r.status_code == 404:
            return None
        return str((self._check(r, 'the Wahoo user').json() or {}).get('id') or '') or None

    def revoke(self, tokens):
        with self.http() as c:
            r = c.delete(f'{API}/v1/permissions', headers=self._auth(tokens))
        if r.status_code not in (200, 204, 401, 404):
            self._check(r, 'disconnecting')

    def list_items(self, tokens, kind, start, end, cached=None):
        if kind != 'activity':
            return []
        out, page = [], 1
        with self.http() as c:
            while page <= 10:        # newest first, 30 per page: stop once past the window
                r = self._check(c.get(f'{API}/v1/workouts', params={'page': page, 'per_page': 30}, headers=self._auth(tokens)),
                                'workouts')
                d = r.json() or {}
                rows = d.get('workouts') or []
                older = False
                for w in rows:
                    try:
                        day = from_iso_local(w['starts']).date()
                    except (KeyError, ValueError, TypeError):
                        continue
                    if day < start:
                        older = True
                    elif day <= end:
                        it = self._workout(c, w)
                        if it:
                            out.append(it)
                if older or not rows or page * int(d.get('per_page') or 30) >= int(d.get('total') or 0):
                    break
                page += 1
        return out

    def _workout(self, c, w: dict) -> Item | None:
        from .exports import ExportError, read_fit
        url = ((w.get('workout_summary') or {}).get('file') or {}).get('url')
        if not url:
            return None              # still processing on Wahoo's side: the next check picks it up
        r = c.get(url)
        if r.status_code != 200:
            return None
        try:
            found = read_fit(r.content, f'Wahoo {w.get("name") or "workout"}', ZoneInfo('UTC'), synthetic=bool(w.get('synthetic')))
        except ExportError:
            return None
        if not found:
            return None
        it = found[0]
        it.id = f'wahoo-{w.get("id")}'
        it.summary['device'] = 'Wahoo (FIT file)'
        it.summary['name'] = str(w.get('name') or it.summary.get('sport'))
        it.raw = {k: w.get(k) for k in ('id', 'starts', 'minutes', 'name', 'workout_type_id')}
        return it
