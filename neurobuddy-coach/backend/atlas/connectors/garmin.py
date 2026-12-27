"""Garmin Connect Developer Program, Health API + Activity API (Startup tier: free, up to 1,000 users).

OAuth 2.0 with PKCE (developerportal.garmin.com OAuth2PKCE.pdf): authorize at connect.garmin.com/oauth2Confirm,
token at diauth.garmin.com/di-oauth2-service/oauth/token; access tokens last a day, refresh tokens about 90 days and a
new one comes with every refresh. The Startup tier is push only: Garmin sends each summary to the partner's endpoint
after the athlete syncs (PUSH; Enterprise can also send a callbackURL to fetch, PING). Garmin does not sign what it
sends and the client id is public (it is in the sign-in address), so the push address carries a secret key.
The athlete can switch single permissions off (HEALTH_EXPORT: sleep and weigh-ins, ACTIVITY_EXPORT: workouts).
 The Atlas stores what arrives (encrypted) and the import window lists it, so only
data synced after connecting appears (the Startup tier has no historical backfill). Disconnect calls
DELETE /wellness-api/rest/user/registration, which the Garmin docs require when the partner offers a disconnect.

Field names follow Garmin's Health API push payloads (sleeps, activities, bodyComps). Garmin's full specification
is only shown to approved developers: the token address, key-in-the-address and field names here were checked on
2026-12-23 against two open-source Garmin integrations (the-momentum/open-wearables, django-health/django-garmin), not
against Garmin's own document or a real account. bodyComps does not name the scale, and Garmin Connect can also hold
imported readings, so the device is given as Garmin Connect.
"""
from __future__ import annotations

import httpx

from .base import ConnectorError, Item, Provider, TokenSet, utc_now
from .sports import p11_sport
from .timeutil import clock, from_unix_offset, hhmm

AUTH = 'https://connect.garmin.com/oauth2Confirm'
TOKEN = 'https://diauth.garmin.com/di-oauth2-service/oauth/token'
API = 'https://apis.garmin.com/wellness-api/rest'
PERMISSIONS = {'HEALTH_EXPORT': 'sleep and weigh-ins', 'ACTIVITY_EXPORT': 'workouts'}
PUSH_KINDS = {'sleeps': 'sleep', 'activities': 'activity', 'bodyComps': 'weight'}


def permission_list(d) -> list[str] | None:
    """["HEALTH_EXPORT", ...] or {"permissions": [...]}; None when it is neither."""
    v = d.get('permissions') if isinstance(d, dict) else d
    return sorted(str(x) for x in v) if isinstance(v, list) else None


class Garmin(Provider):
    id, name = 'garmin', 'Garmin'
    kinds = ('sleep', 'activity', 'weight')
    pipelines = {'sleep': 'P05/sleep', 'activity': 'P11/event', 'weight': 'P07/intake'}
    uses_pkce = True
    push_only = True
    docs_url = 'https://developer.garmin.com/gc-developer-program/health-api'
    register_url = 'https://developer.garmin.com/gc-developer-program/'
    terms_note = ('Garmin Connect Developer Program: Startup tier free up to 1,000 users; no sharing the key or passing '
                  'data to unapproved third parties; the application asks which AI services see the data.')
    athlete_steps = ('On Garmin\'s page, leave the health and activity switches on. With a Garmin Index scale, your weight and '
                     'body fat come in too.')
    families = ('A', 'D')
    raw_signals = ('heart rate, power, speed and position from an original FIT file',)
    waiting_for = 'Garmin has to accept the developer application; then a test with a real Forerunner 965, fēnix 8 or vívoactive 5.'
    limits = ('The push names the watch model, not its serial number; the FIT file has the serial number.', 'No raw heart signal.')
    history_note = 'Garmin sends data after each sync from the moment the athlete connects; earlier days are not available on the Startup tier.'

    def authorize_url(self, redirect_uri, state, code_challenge):
        cid, _ = self.credentials()
        return self._q(AUTH, {'response_type': 'code', 'client_id': cid, 'code_challenge': code_challenge,
                              'code_challenge_method': 'S256', 'redirect_uri': redirect_uri, 'state': state})

    def _token(self, data: dict, what: str) -> TokenSet:
        cid, secret = self.credentials()
        with self.http() as c:
            r = self._check(c.post(TOKEN, data={**data, 'client_id': cid, 'client_secret': secret}), what)
        d = r.json()
        if not d.get('access_token'):
            raise ConnectorError('Garmin did not return an access key.')
        return TokenSet(d['access_token'], d.get('refresh_token'),
                        utc_now() + float(d.get('expires_in') or 86400), None, d.get('scope'),
                        {'refresh_expires_at': utc_now() + float(d['refresh_token_expires_in'])} if d.get('refresh_token_expires_in') else {})

    def exchange_code(self, code, redirect_uri, code_verifier):
        return self._token({'grant_type': 'authorization_code', 'code': code, 'code_verifier': code_verifier,
                            'redirect_uri': redirect_uri}, 'the sign-in')

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('Garmin access expired and cannot be renewed; connect again.')
        new = self._token({'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token}, 'renewing access')
        new.user_id = tokens.user_id
        new.extra = {**tokens.extra, **new.extra}       # the permissions stay known
        return new

    def _auth(self, tokens):
        return {'Authorization': f'Bearer {tokens.access_token}', 'Accept': 'application/json'}

    def after_connect(self, tokens, member_id):
        with self.http() as c:
            r = self._check(c.get(f'{API}/user/id', headers=self._auth(tokens)), 'the Garmin user id')
        uid = (r.json() or {}).get('userId')
        if not uid:
            raise ConnectorError('Garmin did not return a user id.')
        tokens.user_id = str(uid)
        try:
            with self.http() as c:
                r = self._check(c.get(f'{API}/user/permissions', headers=self._auth(tokens)), 'the permissions')
            tokens.extra['permissions'] = permission_list(r.json())
        except (ConnectorError, httpx.HTTPError, ValueError):
            pass                  # Garmin also reports them by push; the connection itself works without
        return tokens

    def warning(self, tokens) -> str | None:
        """What the athlete switched off on Garmin's page, in words for the athlete and the coach."""
        have = tokens.extra.get('permissions')
        if have is None:
            return None
        off = [what for key, what in PERMISSIONS.items() if key not in have]
        return (f'Garmin is not allowed to send {" or ".join(off)}. Switch it on in Garmin Connect (connected apps), or '
                'disconnect here and connect again.') if off else None

    def grant_active(self, tokens) -> bool:
        """Garmin keeps the same user id when an athlete reconnects, and the notice about the OLD connection can arrive
        after that. Only an answer for this user with the current key proves the connection still stands."""
        try:
            with self.http() as c:
                r = self._check(c.get(f'{API}/user/id', headers=self._auth(tokens)), 'the Garmin user id')
            return str((r.json() or {}).get('userId')) == tokens.user_id
        except (ConnectorError, httpx.HTTPError, ValueError, AttributeError):
            return False

    def revoke(self, tokens):
        with self.http() as c:
            r = c.delete(f'{API}/user/registration', headers=self._auth(tokens))
        if r.status_code not in (200, 204, 404):
            self._check(r, 'removing the registration')

    def fetch_callback(self, tokens, url: str) -> list[dict]:
        """PING mode: fetch the summaries Garmin announced. Only Garmin's own API host is ever called."""
        if not url.startswith(API + '/'):
            raise ConnectorError('Ignored a Garmin notification that pointed outside apis.garmin.com.')
        with self.http() as c:
            r = self._check(c.get(url, headers=self._auth(tokens)), 'the announced summaries')
        d = r.json()
        return d if isinstance(d, list) else []

    # Records arrive by push and are cached; the window lists the cache.
    def list_items(self, tokens, kind, start, end, cached=None):
        out = []
        for rec in cached or []:
            try:
                item = {'sleep': self._sleep, 'activity': self._activity, 'weight': self._weight}.get(kind, lambda r: None)(rec)
            except (KeyError, TypeError, ValueError):
                continue              # one odd record must not hide the others
            if item and start.isoformat() <= item.date <= end.isoformat():
                out.append(item)
        return out

    def _sleep(self, s):
        try:
            bed = from_unix_offset(s['startTimeInSeconds'], s.get('startTimeOffsetInSeconds'))
            wake = from_unix_offset(float(s['startTimeInSeconds']) + float(s['durationInSeconds']), s.get('startTimeOffsetInSeconds'))
        except (KeyError, TypeError, ValueError):
            return None
        asleep = sum(float(s.get(k) or 0) for k in ('deepSleepDurationInSeconds', 'lightSleepDurationInSeconds'))
        asleep += float(s.get('remSleepInSeconds', s.get('remSleepDurationInSeconds')) or 0)
        date = str(s.get('calendarDate') or wake.date().isoformat())
        summary = {'bed_local': hhmm(bed), 'wake_local': hhmm(wake), 'sleep_h': round(asleep / 3600, 2) if asleep else None,
                   'latency_min': None, 'awakenings': None, 'quality': None,
                   'awake_min': round(float(s['awakeDurationInSeconds']) / 60, 1) if s.get('awakeDurationInSeconds') is not None else None,
                   'device': 'Garmin', 'validation': s.get('validation')}
        h = summary['sleep_h']
        return Item(str(s.get('summaryId') or f'sleep-{date}'), 'sleep', date,
                    f'Night to {date}' + (f' · {h:.1f} h asleep' if h else ''), summary, raw=s, synthetic=bool(s.get('synthetic')))

    def _activity(self, a):
        sport = p11_sport(a.get('activityType'))
        secs = a.get('durationInSeconds')
        if not sport or not secs or a.get('manual'):
            return None
        start = from_unix_offset(a['startTimeInSeconds'], a.get('startTimeOffsetInSeconds'))
        dist = a.get('distanceInMeters')
        name = str(a.get('activityName') or a.get('activityType') or sport).replace('_', ' ')
        dev = str(a.get('deviceName') or 'Garmin')
        summary = {'sport': sport, 'distance_m': float(dist) if dist else None, 'time_s': float(secs),
                   'avg_hr_bpm': a.get('averageHeartRateInBeatsPerMinute'),
                   'max_hr_bpm': a.get('maxHeartRateInBeatsPerMinute'), 'name': name, 'start_local': hhmm(start),
                   'source_sport': str(a.get('activityType') or ''), 'utc_offset_min': round(float(a['startTimeOffsetInSeconds']) / 60) if a.get('startTimeOffsetInSeconds') is not None else None,
                   'device': dev if 'garmin' in dev.lower() else f'Garmin {dev}'}     # Garmin's brand rules: "Garmin [device model]"
        km = f'{float(dist) / 1000:.2f} km · ' if dist else ''
        return Item(str(a.get('summaryId') or a.get('activityId')), 'activity', start.date().isoformat(),
                    f'{name} {km}{clock(float(secs))}', summary, raw=a, synthetic=bool(a.get('synthetic')))

    def _weight(self, b):
        grams = b.get('weightInGrams')
        ts = b.get('measurementTimeInSeconds')
        if not grams or ts is None:
            return None
        t = from_unix_offset(ts, b.get('measurementTimeOffsetInSeconds'))
        kg = round(float(grams) / 1000, 2)
        fat = b.get('bodyFatInPercent')
        summary = {'body_mass_kg': kg, 'body_fat_pct': round(float(fat), 1) if fat else None, 'body_fat_method': 'bia_scale',
                   'time_local': hhmm(t), 'device': 'Garmin Connect weigh-in'}
        return Item(str(b.get('summaryId') or f'bc-{ts}'), 'weight', t.date().isoformat(),
                    f'{kg:.1f} kg' + (f' · {summary["body_fat_pct"]:.1f} % fat' if summary['body_fat_pct'] else ''),
                    summary, raw=b, synthetic=bool(b.get('synthetic')))
