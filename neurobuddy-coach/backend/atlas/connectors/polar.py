"""Polar AccessLink v3 (https://www.polar.com/accesslink-api/). Free, self-serve client registration.

OAuth 2.0 authorization code (no PKCE), scope accesslink.read_all. Tokens do not refresh; after the token exchange
the user must be registered with POST /v3/users before any data is readable, and DELETE /v3/users/{id} on
disconnect (AccessLink agreement s. 3.3: stop access and delete tokens on request). Exercises are kept for 30 days
and sleep for 28 days, so the window looks back at most that far.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac

from .base import ConnectorError, Device, Item, Provider, TokenSet, utc_now
from .sports import p11_sport
from .timeutil import clock as _clock, from_iso_local, hhmm, iso_duration_s

AUTH = 'https://flow.polar.com/oauth2/authorization'
TOKEN = 'https://polarremote.com/v2/oauth2/token'
API = 'https://www.polaraccesslink.com/v3'


# NIGHTLY_RECHARGE (overnight RMSSD + heart rate, listed only: the Atlas computes HRV from a recording) and
# PHYSICAL_INFORMATION (weight change -> P07 day form) were missing (research review 2026-12-11).
WEBHOOK_EVENTS = ['EXERCISE', 'SLEEP', 'NIGHTLY_RECHARGE', 'PHYSICAL_INFORMATION']


def signature_ok(body: bytes, header: str | None, secret: str | None) -> bool:
    """Polar-Webhook-Signature = hex HMAC-SHA256 of the raw body with the webhook's signature_secret_key."""
    if not header or not secret:
        return False
    want = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header.strip().lower())


class Polar(Provider):
    id, name = 'polar', 'Polar'
    kinds = ('sleep', 'activity', 'hrv', 'weight')
    pipelines = {'sleep': 'P05/sleep', 'activity': 'P11/event', 'weight': 'P07/intake'}
    docs_url = 'https://www.polar.com/accesslink-api/'
    register_url = 'https://admin.polaraccesslink.com/'
    terms_note = ('Polar AccessLink agreement: free today (Polar may add fees), explicit athlete consent, tokens deleted '
                  'when the athlete disconnects.')
    history_note = 'Polar keeps exercises for 30 days and sleep for 28 days in the API.'
    families = ('A', 'D')
    raw_signals = ('heart rate, power, speed and position from an original FIT file',)
    waiting_for = 'A Polar AccessLink client (admin.polaraccesslink.com), then a test with a real Polar Flow account and a Vantage V3.'
    unsupported = {'credential_refresh': 'Polar keys do not need renewing until they expire; then the athlete signs in again.'}
    limits = (history_note, 'Raw ECG and PPG do not come through AccessLink.', 'Nightly Recharge HRV is Polar\'s own value over about 4 hours.')

    def device_of(self, item):
        d = super().device_of(item)
        if d and item.raw.get('device_id'):       # Polar's identifier, on exercises and nights
            d.key, d.model = str(item.raw['device_id']), str(item.raw.get('device') or '') or None
        return d

    def authorize_url(self, redirect_uri, state, code_challenge):
        cid, _ = self.credentials()
        return self._q(AUTH, {'response_type': 'code', 'client_id': cid, 'redirect_uri': redirect_uri,
                              'scope': 'accesslink.read_all', 'state': state})

    def exchange_code(self, code, redirect_uri, code_verifier):
        cid, secret = self.credentials()
        with self.http() as c:
            r = self._check(c.post(TOKEN, auth=(cid, secret), headers={'Accept': 'application/json'},
                                   data={'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri}),
                            'the sign-in')
        d = r.json()
        if not d.get('access_token'):
            raise ConnectorError('Polar did not return an access key.')
        exp = d.get('expires_in')
        return TokenSet(d['access_token'], None, utc_now() + float(exp) if exp else None, str(d.get('x_user_id') or ''))

    def _auth(self, tokens):
        return {'Authorization': f'Bearer {tokens.access_token}', 'Accept': 'application/json'}

    def after_connect(self, tokens, member_id):
        with self.http() as c:
            r = c.post(f'{API}/users', headers=self._auth(tokens), json={'member-id': member_id})
        if r.status_code not in (200, 201, 409):          # 409: this athlete was registered before
            self._check(r, 'registering the athlete')
        return tokens

    def revoke(self, tokens):
        if not tokens.user_id:
            return
        with self.http() as c:
            r = c.delete(f'{API}/users/{tokens.user_id}', headers=self._auth(tokens))
        if r.status_code not in (200, 204, 404):
            self._check(r, 'removing the athlete')

    # ---- webhook (one per client app; AccessLink pings the URL and only creates the webhook if it answers 200)
    def _basic(self):
        cid, secret = self.credentials()
        return {'Accept': 'application/json'}, (cid, secret)

    def webhooks(self) -> list[dict]:
        headers, auth = self._basic()
        with self.http() as c:
            r = c.get(f'{API}/webhooks', headers=headers, auth=auth)
        if r.status_code in (204, 404):
            return []
        d = self._check(r, 'the webhook list').json() or {}
        d = d.get('data', d)
        return d if isinstance(d, list) else [d] if d else []

    def create_webhook(self, url: str) -> dict:
        """-> {'id', 'url', 'signature_secret_key'}. The secret is shown only here: the caller must keep it."""
        headers, auth = self._basic()
        with self.http() as c:
            r = self._check(c.post(f'{API}/webhooks', headers=headers, auth=auth, json={'events': WEBHOOK_EVENTS, 'url': url}),
                            'creating the webhook')
        d = r.json() or {}
        return d.get('data', d)

    def delete_webhook(self, wid: str) -> None:
        headers, auth = self._basic()
        with self.http() as c:
            r = c.delete(f'{API}/webhooks/{wid}', headers=headers, auth=auth)
        if r.status_code not in (200, 204, 404):
            self._check(r, 'removing the old webhook')

    def list_items(self, tokens, kind, start, end, cached=None):
        with self.http() as c:
            if kind == 'sleep':
                r = self._check(c.get(f'{API}/users/sleep', headers=self._auth(tokens)), 'sleep')
                rows = (r.json() or {}).get('nights') or []
                items = [self._sleep(n) for n in rows]
            elif kind == 'activity':
                r = self._check(c.get(f'{API}/exercises', headers=self._auth(tokens)), 'exercises')
                rows = r.json() if r.status_code != 204 else []
                items = [self._exercise(x) for x in (rows or [])]
            elif kind == 'hrv':
                r = self._check(c.get(f'{API}/users/nightly-recharge', headers=self._auth(tokens)), 'Nightly Recharge')
                items = [self._recharge(n) for n in ((r.json() or {}).get('recharges') or [] if r.status_code != 204 else [])]
            elif kind == 'weight':
                r = self._check(c.get(f'{API}/users/physical-info', headers=self._auth(tokens)), 'physical information')
                items = [self._weight(r.json() or {})] if r.status_code != 204 else []
            else:
                return []
        return [i for i in items if i and start.isoformat() <= i.date <= end.isoformat()]

    def _recharge(self, n: dict) -> Item | None:
        """Nightly Recharge: RMSSD (ms) and heart rate averaged over about 4 h from 30 min after falling asleep.
        Listed only (owner rule: HRV is computed from a recording); kept so the coach can see it beside P05."""
        date = str(n.get('date') or '')[:10]
        hrv, hr = n.get('heart_rate_variability_avg'), n.get('heart_rate_avg')
        hrv = float(hrv) if isinstance(hrv, (int, float)) and 1 <= hrv <= 300 else None
        hr = float(hr) if isinstance(hr, (int, float)) and 25 <= hr <= 130 else None
        if not date or (hrv is None and hr is None):
            return None
        parts = [f'RMSSD {hrv:.0f} ms' if hrv is not None else '', f'sleeping HR {hr:.0f}' if hr is not None else '']
        s = {'hrv_ms': round(hrv, 1) if hrv is not None else None, 'hrv_metric': 'RMSSD (Polar Nightly Recharge, ~4 h of sleep)',
             'resting_hr': None, 'sleeping_hr': round(hr) if hr is not None else None,
             'breathing_rate': n.get('breathing_rate_avg'), 'device': 'Polar Nightly Recharge'}
        return Item(f'recharge-{date}', 'hrv', date, f'{date} ' + ' · '.join(p for p in parts if p), s, raw=n,
                    synthetic=bool(n.get('synthetic')))

    def _weight(self, d: dict) -> Item | None:
        """Profile weight (kg). A new item only when Polar records a change (keyed by its modified time)."""
        kg = d.get('weight')
        when = str(d.get('modified') or d.get('created') or '')
        if not isinstance(kg, (int, float)) or not (25 <= kg <= 250) or len(when) < 10:
            return None
        s = {'body_mass_kg': round(float(kg), 2), 'body_fat_pct': None, 'body_fat_method': None,
             'device': f'Polar profile ({d.get("weight_source") or "source not stated"})'}
        return Item(f'weight-{when}', 'weight', when[:10], f'{float(kg):.1f} kg', s, raw=d, synthetic=bool(d.get('synthetic')))

    def _sleep(self, n: dict) -> Item | None:
        try:
            bed, wake = from_iso_local(n['sleep_start_time']), from_iso_local(n['sleep_end_time'])
        except (KeyError, ValueError, TypeError):
            return None
        asleep = sum(float(n.get(k) or 0) for k in ('light_sleep', 'deep_sleep', 'rem_sleep'))
        rating = n.get('sleep_rating')
        summary = {'bed_local': hhmm(bed), 'wake_local': hhmm(wake), 'sleep_h': round(asleep / 3600, 2) if asleep else None,
                   'latency_min': None, 'awakenings': None,
                   'quality': int(rating) if isinstance(rating, (int, float)) and 1 <= rating <= 5 else None,
                   'interruptions_min': round(float(n['total_interruption_duration']) / 60, 1)
                   if n.get('total_interruption_duration') is not None else None,
                   'device': str(n.get('device_id') or 'Polar')}
        date = wake.date().isoformat()
        h = summary['sleep_h']
        return Item(f'sleep-{n.get("date") or date}', 'sleep', date, f'Night to {date}' + (f' · {h:.1f} h asleep' if h else ''),
                    summary, raw=n, synthetic=bool(n.get('synthetic')))

    def _exercise(self, x: dict) -> Item | None:
        sport = p11_sport(x.get('detailed_sport_info')) or p11_sport(x.get('sport'))
        secs = iso_duration_s(x.get('duration'))
        try:
            start = from_iso_local(x['start_time'])
        except (KeyError, ValueError, TypeError):
            return None
        if not sport or not secs:
            return None
        dist = x.get('distance')
        hr = (x.get('heart_rate') or {}).get('average')
        name = str(x.get('detailed_sport_info') or x.get('sport') or sport).replace('_', ' ').lower()
        summary = {'sport': sport, 'distance_m': float(dist) if dist else None, 'time_s': secs,
                   'avg_hr_bpm': hr, 'name': name, 'start_local': hhmm(start), 'device': str(x.get('device') or 'Polar'),
                   'source_sport': str(x.get('detailed_sport_info') or x.get('sport') or ''), 'utc_offset_min': x.get('start_time_utc_offset')}
        km = f'{float(dist) / 1000:.2f} km · ' if dist else ''
        return Item(str(x.get('id')), 'activity', start.date().isoformat(), f'{name.capitalize()} {km}{_clock(secs)}',
                    summary, raw=x, synthetic=bool(x.get('synthetic')))

