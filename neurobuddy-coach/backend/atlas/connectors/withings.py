"""Withings Public API (developer.withings.com): free, self-serve, up to 1,000 active users per app.

OAuth 2.0 authorization code; tokens last about 3 hours and refresh (always keep the newest refresh token: the old one
stops working 8 hours after a new one is issued). Weight and fat ratio come from Measure getmeas (types 1 and 6,
value * 10^unit); nightly sleep from Sleep v2 getsummary. Sleep HRV is a paid Withings plan and is not read.
Withings' revoke action needs a signed request; until that is added, disconnecting deletes the Atlas's tokens and the
athlete removes the Atlas under their Withings account's connected apps.
"""
from __future__ import annotations

import datetime as dt

from .base import ConnectorError, Item, Provider, TokenSet, utc_now
from .timeutil import from_unix_tz, hhmm

AUTH = 'https://account.withings.com/oauth2_user/authorize2'
TOKEN = 'https://wbsapi.withings.net/v2/oauth2'
MEASURE = 'https://wbsapi.withings.net/measure'
SLEEP = 'https://wbsapi.withings.net/v2/sleep'
NOTIFY = 'https://wbsapi.withings.net/notify'
NOTIFY_APPLI = {1: 'weigh-ins', 4: 'sleep'}        # Withings notify appli: 1 weight, 4 sleep (44 is ECG: was wrong)
SLEEP_FIELDS = 'total_sleep_time,total_timeinbed,sleep_latency,wakeupcount,sleep_efficiency'


class Withings(Provider):
    id, name = 'withings', 'Withings'
    kinds = ('weight', 'sleep')
    pipelines = {'weight': 'P07/intake', 'sleep': 'P05/sleep'}
    docs_url = 'https://developer.withings.com/'
    register_url = 'https://developer.withings.com/dashboard/'
    terms_note = ('Withings API terms (13 Oct 2026): s. 11.2 forbids putting Withings data into any AI, so it never reaches '
                  'the AI analysis; s. 5.5 caps a default app at 10 active users; accounts created after 12 Oct 2026 '
                  'need Withings+ for API access.')
    ai_allowed = False

    def authorize_url(self, redirect_uri, state, code_challenge):
        cid, _ = self.credentials()
        return self._q(AUTH, {'response_type': 'code', 'client_id': cid, 'scope': 'user.info,user.metrics,user.activity',
                              'redirect_uri': redirect_uri, 'state': state})

    def _token(self, data, what):
        cid, secret = self.credentials()
        with self.http() as c:
            r = self._check(c.post(TOKEN, data={'action': 'requesttoken', 'client_id': cid, 'client_secret': secret, **data}), what)
        d = r.json()
        if d.get('status') != 0 or not (d.get('body') or {}).get('access_token'):
            raise ConnectorError(f'Withings refused {what} (status {d.get("status")}).')
        b = d['body']
        return TokenSet(b['access_token'], b.get('refresh_token'), utc_now() + float(b.get('expires_in') or 10800),
                        str(b.get('userid') or ''), b.get('scope'))

    def exchange_code(self, code, redirect_uri, code_verifier):
        return self._token({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri}, 'the sign-in')

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('Withings access expired; connect again.')
        new = self._token({'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token}, 'renewing access')
        new.user_id = new.user_id or tokens.user_id
        return new

    def _post(self, url, tokens, data, what):
        with self.http() as c:
            r = self._check(c.post(url, headers={'Authorization': f'Bearer {tokens.access_token}'}, data=data), what)
        d = r.json()
        if d.get('status') == 401:
            raise ConnectorError('Withings refused the access key. Connect again.')
        if d.get('status') != 0:
            raise ConnectorError(f'Withings returned status {d.get("status")} for {what}.')
        return d.get('body') or {}

    def subscribe(self, tokens, callback_url: str) -> list[str]:
        """Ask Withings to POST to callback_url when new weigh-ins or nights arrive. Withings first sends a HEAD request
        to the URL (it must answer 2xx). -> problems (empty when every category is subscribed)."""
        problems = []
        for appli, what in NOTIFY_APPLI.items():
            try:
                self._post(NOTIFY, tokens, {'action': 'subscribe', 'callbackurl': callback_url, 'appli': appli,
                                            'comment': 'Bio-Med Pipeline Atlas'}, f'{what} notifications')
            except ConnectorError as exc:
                problems.append(str(exc))
        return problems

    def unsubscribe(self, tokens, callback_url: str) -> None:
        for appli, what in NOTIFY_APPLI.items():
            try:
                self._post(NOTIFY, tokens, {'action': 'revoke', 'callbackurl': callback_url, 'appli': appli}, f'{what} notifications')
            except ConnectorError:
                pass

    def list_items(self, tokens, kind, start, end, cached=None):
        if kind == 'weight':
            t0 = int(dt.datetime.combine(start, dt.time.min, dt.timezone.utc).timestamp())
            t1 = int(dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min, dt.timezone.utc).timestamp())
            body = self._post(MEASURE, tokens, {'action': 'getmeas', 'meastypes': '1,6', 'category': 1,
                                                'startdate': t0, 'enddate': t1}, 'weigh-ins')
            tz = body.get('timezone')
            items = [self._weight(g, tz) for g in body.get('measuregrps') or []]
        elif kind == 'sleep':
            body = self._post(SLEEP, tokens, {'action': 'getsummary', 'startdateymd': start.isoformat(),
                                              'enddateymd': end.isoformat(), 'data_fields': SLEEP_FIELDS}, 'sleep')
            items = [self._sleep(s) for s in body.get('series') or []]
        else:
            return []
        return [i for i in items if i and start.isoformat() <= i.date <= end.isoformat()]

    def _weight(self, g, tz):
        vals = {}
        for m in g.get('measures') or []:
            try:
                vals[int(m['type'])] = float(m['value']) * 10 ** int(m['unit'])
            except (KeyError, TypeError, ValueError):
                continue
        if 1 not in vals or g.get('date') is None:
            return None
        t = from_unix_tz(g['date'], tz)
        kg, fat = round(vals[1], 2), (round(vals[6], 1) if 6 in vals else None)
        summary = {'body_mass_kg': kg, 'body_fat_pct': fat, 'body_fat_method': 'bia_scale', 'time_local': hhmm(t),
                   'device': 'Withings scale'}
        return Item(str(g.get('grpid')), 'weight', t.date().isoformat(),
                    f'{kg:.1f} kg' + (f' · {fat:.1f} % fat' if fat else ''), summary, raw=g, synthetic=bool(g.get('synthetic')))

    def _sleep(self, s):
        try:
            bed, wake = from_unix_tz(s['startdate'], s.get('timezone')), from_unix_tz(s['enddate'], s.get('timezone'))
        except (KeyError, TypeError, ValueError):
            return None
        d = s.get('data') or {}
        tst = d.get('total_sleep_time')
        lat, wk = d.get('sleep_latency'), d.get('wakeupcount')
        summary = {'bed_local': hhmm(bed), 'wake_local': hhmm(wake),
                   'sleep_h': round(float(tst) / 3600, 2) if tst else None,
                   'latency_min': round(float(lat) / 60) if lat is not None else None,
                   'awakenings': int(wk) if wk is not None else None, 'quality': None, 'device': 'Withings'}
        date = str(s.get('date') or wake.date().isoformat())
        h = summary['sleep_h']
        return Item(str(s.get('id') or f'sleep-{date}'), 'sleep', date, f'Night to {date}' + (f' · {h:.1f} h asleep' if h else ''),
                    summary, raw=s, synthetic=bool(s.get('synthetic')))
