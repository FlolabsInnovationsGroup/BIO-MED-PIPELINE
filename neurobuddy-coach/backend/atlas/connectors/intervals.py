"""Intervals.icu (intervals.icu) as a hub: one connector for the watches athletes already link there for free
(Garmin, COROS, Suunto, Wahoo, Polar, Zwift ...). Owner 2026-12-11.

OAuth 2.0 authorization code (register at intervals.icu/oauth/apply; the app stays "Pending" until Intervals.icu
approves it). Scopes ACTIVITY:READ,WELLNESS:READ. The token answer carries athlete.id (kept as the account's user id,
the webhook names it); there are no refresh tokens. Disconnect = DELETE /api/v1/disconnect-app, which also stops the
webhooks for that athlete. Webhook: POST {"secret": ..., "events": [{"athlete_id", "type", "timestamp", ...}]}; the
secret is the one shown on the app's Manage App page (ATLAS_INTERVALS_WEBHOOK_SECRET).

API terms (effective 2026-12-31, checked 2026-12-11): AI use allowed if disclosed (10.3-10.4, the consent text says
it); Strava-derived data is excluded from the API (Schedule 1), so Strava activities are skipped; Garmin data needs
attribution, so the device name stays on every session (11.2).

Activities -> P11 timed sessions (summary values, like Polar and Concept2; heart rate, power and Intervals.icu's own
training load when it has them: average_heartrate, max_heartrate, icu_average_watts, icu_weighted_avg_watts,
icu_training_load, names from the forum's data model and community clients, not yet seen on a real account). Wellness -> weigh-ins (P07 form prefill)
and a nightly list item with HRV, resting HR and hours asleep (shown to the coach only: Intervals.icu has no bedtime
or wake time, which the P05 sleep form needs, and the Atlas computes HRV from a recording).

Weight training activities -> P04 lifts (owner 2026-12-23): the weight and reps come from the description the athlete
types, or from the sets Intervals.icu keeps itself since 18 Dec 2026 (Hevy link, field `strength`), see lift_text.py and
lifts.py. The activity list is expected to carry `description` and `strength`; not yet seen on a real account.

Pairing videos with workouts (owner 2026-12-26, pairing.py): workouts() gives every workout with its title and notes, and
samples() its heart rate, speed and cadence over time from /activity/{id}/streams.json (named by Intervals.icu's developer in its
API forum thread; not yet read from a real account). The positions of the route are not asked for.

Indoors or outdoors (owner 2027-01-01, auto_weather.py): Intervals.icu marks every run or ride without GPS as indoor
(`trainer`). For a workout without GPS, file_setting() reads the sport profile in the watch's own file (treadmill, street
...) from /activity/{id}/file. Only that one word is kept, never the file; a workout with GPS is never downloaded.
"""
from __future__ import annotations

import datetime as dt
import os
from urllib.parse import quote

from .. import nutrition_apps as na
from .base import ConnectorError, Item, Provider, TokenSet
from .recordings import Series
from .sports import p11_sport
from .timeutil import clock, from_iso_local, hhmm

SCOPE = 'ACTIVITY:READ,WELLNESS:READ'
MAX_FILE = 30 * 1024 * 1024
LIFT_TYPE = 'WEIGHTTRAINING'
LIFT_MAYBE = ('WORKOUT', 'CARDIO', 'CROSSFIT', 'HIGHINTENSITYINTERVALTRAINING', 'OTHER')     # only when a lift can be read in it
# stream name -> (domain, standard metric, unit it is written in)
STREAMS = {'heartrate': ('biomedical', 'heart_rate', 'bpm'), 'velocity_smooth': ('performance', 'speed', 'm/s'),
           'cadence': ('performance', 'cadence', 'rpm')}
EVENTS = ('ACTIVITY_UPLOADED', 'ACTIVITY_UPDATED', 'ACTIVITY_ANALYZED', 'WELLNESS_UPDATED')


def _base() -> str:
    return os.environ.get('ATLAS_INTERVALS_BASE', 'https://intervals.icu').rstrip('/')


def _num(v, lo, hi):
    return float(v) if isinstance(v, (int, float)) and lo <= v <= hi else None


def _utc_iso(utc_text) -> str | None:
    """start_date is UTC; None when the list does not carry it, so no time zone is assumed."""
    try:
        return from_iso_local(utc_text).replace(tzinfo=dt.timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def _no_gps_file(x: dict) -> bool:
    """A FIT file whose signals are known and hold no position."""
    st = x.get('stream_types')
    return isinstance(st, list) and bool(st) and 'latlng' not in st and str(x.get('file_type') or '').lower() == 'fit'


def _offset_min(utc_text, local: dt.datetime) -> int | None:
    """Minutes from UTC at the workout: start_date (UTC) against start_date_local; None when start_date is missing."""
    try:
        off = round((local - from_iso_local(utc_text)).total_seconds() / 60)
    except (TypeError, ValueError):
        return None
    return off if -12 * 60 <= off <= 14 * 60 else None


class Intervals(Provider):
    id, name = 'intervals', 'Intervals.icu'
    athlete_title = 'Intervals.icu (Suunto, Zwift and many other apps)'
    # names only apps from intervals.icu/integrations that have no row of their own on the page (checked 2026-12-26)
    athlete_steps = ('Intervals.icu is a free site that collects workouts from many watches and apps, such as Suunto, '
                     'Zwift, Huawei Health, Amazfit and Hammerhead. First sign in there and link your apps under Settings '
                     '(once). Then connect Intervals.icu here, and the workouts those apps send there come into your Atlas too. '
                     'Link the watch or app itself: copies from another training site cannot come through, and Garmin ones may stop.')
    kinds = ('activity', 'weight', 'hrv')
    pipelines = {'activity': 'P11/event', 'weight': 'P07/intake'}
    docs_url = 'https://forum.intervals.icu/t/intervals-icu-api-integration-cookbook/80090'
    register_url = 'https://intervals.icu/oauth/apply'
    terms_note = ('Intervals.icu API terms (effective 31 Dec 2026): free today, AI use allowed when disclosed, Strava '
                  'activities are not available, Garmin sessions keep their device name. The app needs Intervals.icu approval.')
    history_note = ('Sessions from the watches and apps the athlete links to Intervals.icu (COROS, Suunto, Zwift ...). Not Strava, '
                    'and Intervals.icu says it may have to block Garmin data.')

    def nutrition_days(self, tokens, start: dt.date, end: dt.date) -> tuple[dict[str, dict], list[str]]:
        """Wellness nutrition (owner 2026-12-14) -> ({date: P07 app-day entry}, notes). Intervals.icu stores the day's
        kcalConsumed and, since Feb 2026, carbohydrates / protein / fatTotal in grams (written there by apps such as
        HealthFit or BreakAway, or typed). hydrationVolume is not read: its unit is not documented. Macros only."""
        with self.http() as c:
            rows = self._check(c.get(f'{_base()}/api/v1/athlete/0/wellness', params={'oldest': (start - dt.timedelta(days=7)).isoformat(),
                                                                                     'newest': end.isoformat()},
                                     headers=self._auth(tokens)), 'wellness').json() or []
        weights = {str(w.get('id') or '')[:10]: _num(w.get('weight'), 25, 250) for w in rows if _num(w.get('weight'), 25, 250)}
        out = {}
        for w in rows:
            d = str(w.get('id') or '')[:10]
            if len(d) < 10 or not start.isoformat() <= d <= end.isoformat():
                continue
            vals = {k: float(w[f]) for f, k in (('kcalConsumed', 'energy_kcal'), ('carbohydrates', 'carb_g'),
                                                 ('protein', 'protein_g'), ('fatTotal', 'fat_g'))
                    if isinstance(w.get(f), (int, float)) and w[f] >= 0}
            if not vals.get('energy_kcal'):
                continue
            tot, unk, notes, _ = na.day_totals([{'app': 'Intervals.icu', 'values': vals}])
            unk = [k for k in unk if k in ('energy_kcal', 'carb_g', 'protein_g', 'fat_g')]   # the rest is never sent: not a gap
            out[d] = na.entry(d, 'intervals', tot, unk, apps=['Intervals.icu'], logs=0, notes=notes,
                              body_mass_kg=na.nearest_weight(weights, d), synthetic=bool(w.get('synthetic')))
        return out, []

    def lift_sessions(self, tokens, start: dt.date, end: dt.date) -> list[dict]:
        """Weight training activities with a description or sets, for lifts.py. Strava-derived ones are excluded (terms)."""
        with self.http() as c:
            rows = self._check(c.get(f'{_base()}/api/v1/athlete/0/activities', params={'oldest': start.isoformat(), 'newest': end.isoformat()},
                                     headers=self._auth(tokens)), 'weight training').json() or []
        return [s for s in map(self._lifts, rows) if s and start.isoformat() <= s['date'] <= end.isoformat()]

    def workouts(self, tokens, start: dt.date, end: dt.date) -> list[dict]:
        """Every workout, weight training too, with its title and notes: [{item, title, notes, elapsed_s}]. Not the Strava ones (terms)."""
        with self.http() as c:
            rows = self._check(c.get(f'{_base()}/api/v1/athlete/0/activities', params={'oldest': start.isoformat(), 'newest': end.isoformat()},
                                     headers=self._auth(tokens)), 'workout titles').json() or []
        out = []
        for x in rows:
            item = self._activity(x, any_sport=True)
            if item and start.isoformat() <= item.date <= end.isoformat():
                out.append({'item': item, 'title': str(x.get('name') or ''), 'notes': x['description'][:6000] if isinstance(x.get('description'), str) else '',
                            'elapsed_s': _num(x.get('elapsed_time'), 1, 30 * 86400)})
        return out

    def samples(self, tokens, activity_id: str, domains, length_s: float) -> tuple[list, list[Series]]:
        """-> (what Intervals.icu sent, the signals in it). `time` is seconds after the start; a pause is a jump in it."""
        want = [k for k, (domain, _, _) in STREAMS.items() if domain in domains]
        with self.http() as c:
            r = c.get(f'{_base()}/api/v1/activity/{quote(activity_id, safe="")}/streams.json', params={'types': ','.join(['time', *want])}, headers=self._auth(tokens))
        if r.status_code == 404:
            return [], []
        raw = self._check(r, 'heart rate').json() or []
        got = {str(x.get('type')): x['data'] for x in raw if isinstance(x, dict) and isinstance(x.get('data'), list)} if isinstance(raw, list) else {}
        t = got.get('time') or []
        if not t:
            return raw, []
        # a clock that runs backwards, or past the end of the workout, would put the heart rate at the wrong moment
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in t) or t[0] < 0 or any(b <= a for a, b in zip(t, t[1:])) \
                or (length_s and t[-1] > length_s + 120):
            raise ConnectorError('the times of the samples do not fit the workout, so they were not used.')
        out = []
        for k in want:
            if len(got.get(k) or []) != len(t):
                continue
            rows = [(round(a * 1000), float(v)) for a, v in zip(t, got[k]) if isinstance(v, (int, float)) and not isinstance(v, bool)]
            if k == 'heartrate':
                rows = [x for x in rows if x[1] > 0]                      # 0 is how a lost strap is written, not a heart rate
            if rows:
                out.append(Series(STREAMS[k][1], k, STREAMS[k][2], [a for a, _ in rows], [v for _, v in rows], 'As Intervals.icu holds it, not the original file of the watch.'))
        return raw, out

    def file_setting(self, tokens, activity_id: str) -> str:
        """'indoor', 'outdoor' or '' from the watch's own file of one workout. The file itself is not kept."""
        from .exports import ExportError, fit_setting
        with self.http() as c, c.stream('GET', f'{_base()}/api/v1/activity/{quote(activity_id, safe="")}/file', headers=self._auth(tokens)) as r:
            if r.status_code == 404:
                return ''
            self._check(r, 'the file of a workout')
            if r.status_code != 200:
                raise ConnectorError(f'{self.name} answered {r.status_code} for the file of a workout.')
            data = bytearray()
            for part in r.iter_bytes():
                data += part
                if len(data) > MAX_FILE:
                    return ''
        try:
            return fit_setting(bytes(data))
        except ExportError:
            return ''

    @staticmethod
    def _lifts(x: dict) -> dict | None:
        kind = str(x.get('type') or '').replace('_', '').replace(' ', '').upper()
        if str(x.get('source') or '').upper() == 'STRAVA' or kind not in (LIFT_TYPE, *LIFT_MAYBE) or x.get('id') is None:
            return None
        text = x.get('description') if isinstance(x.get('description'), str) else ''
        strength = x.get('strength') if isinstance(x.get('strength'), dict) else None
        try:
            date = from_iso_local(x['start_date_local']).date().isoformat()
        except (KeyError, ValueError, TypeError):
            return None
        if not text.strip() and not strength:
            return None
        return {'id': str(x['id']), 'date': date, 'name': str(x.get('name') or '')[:80], 'text': text[:6000], 'strength': strength,
                'loose': kind != LIFT_TYPE, 'device': str(x.get('device_name') or '').strip() or None, 'synthetic': bool(x.get('synthetic'))}

    def _auth(self, tokens):
        return {'Authorization': f'Bearer {tokens.access_token}', 'Accept': 'application/json'}

    def authorize_url(self, redirect_uri, state, code_challenge):
        cid, _ = self.credentials()
        return self._q(f'{_base()}/oauth/authorize', {'client_id': cid, 'redirect_uri': redirect_uri, 'scope': SCOPE,
                                                      'response_type': 'code', 'state': state})

    def exchange_code(self, code, redirect_uri, code_verifier):
        cid, secret = self.credentials()
        with self.http() as c:      # the code is valid for 2 minutes
            r = self._check(c.post(f'{_base()}/api/oauth/token', headers={'Accept': 'application/json'},
                                   data={'client_id': cid, 'client_secret': secret, 'code': code,
                                         'redirect_uri': redirect_uri, 'grant_type': 'authorization_code'}), 'the sign-in')
        d = r.json() or {}
        ath = d.get('athlete') or {}
        if not d.get('access_token') or not ath.get('id'):
            raise ConnectorError('Intervals.icu did not return an access key.')
        return TokenSet(d['access_token'], None, None, str(ath['id']), d.get('scope') or SCOPE)

    def refresh(self, tokens):
        raise ConnectorError('Intervals.icu access ended; connect again.')

    def revoke(self, tokens):
        with self.http() as c:
            r = c.delete(f'{_base()}/api/v1/disconnect-app', headers=self._auth(tokens))
        if r.status_code not in (200, 204, 401, 404):
            self._check(r, 'disconnecting')

    def list_items(self, tokens, kind, start, end, cached=None):
        params = {'oldest': start.isoformat(), 'newest': end.isoformat()}
        with self.http() as c:
            if kind == 'activity':
                rows = self._check(c.get(f'{_base()}/api/v1/athlete/0/activities', params=params, headers=self._auth(tokens)),
                                   'activities').json() or []
                items = [self._activity(x) for x in rows]
            elif kind in ('weight', 'hrv'):
                rows = self._check(c.get(f'{_base()}/api/v1/athlete/0/wellness', params=params, headers=self._auth(tokens)),
                                   'wellness').json() or []
                items = [(self._weight if kind == 'weight' else self._night)(w) for w in rows]
            else:
                return []
        return [i for i in items if i and start.isoformat() <= i.date <= end.isoformat()]

    # ---- records
    def _activity(self, x: dict, any_sport=False) -> Item | None:
        if str(x.get('source') or '').upper() == 'STRAVA':
            return None           # API terms: Strava-derived data is excluded (the record is a stub)
        sport = p11_sport(x.get('type'))
        secs = x.get('moving_time') or x.get('elapsed_time')
        try:
            start = from_iso_local(x['start_date_local'])
        except (KeyError, ValueError, TypeError):
            return None
        if not (sport or any_sport) or not isinstance(secs, (int, float)) or secs <= 0:
            return None
        dist = _num(x.get('distance'), 1, 1_000_000)
        dev = str(x.get('device_name') or '').strip() or 'device not named'
        summary = {'sport': sport, 'distance_m': dist, 'time_s': float(secs),
                   'avg_hr_bpm': _num(x.get('average_heartrate'), 30, 230), 'max_hr_bpm': _num(x.get('max_heartrate'), 30, 250),
                   'avg_power_w': _num(x.get('icu_average_watts'), 1, 2500),
                   'weighted_power_w': _num(x.get('icu_weighted_avg_watts'), 1, 2500),
                   'icu_load': _num(x.get('icu_training_load'), 0.1, 2000),
                   'name': str(x.get('name') or x.get('type')),
                   'start_local': hhmm(start), 'device': f'{dev} via Intervals.icu', 'source_sport': str(x.get('type') or ''),
                   'start_utc': _utc_iso(x.get('start_date')), 'utc_offset_min': _offset_min(x.get('start_date'), start),
                   'indoor': x.get('trainer') is True,
                   # an unticked box is the athlete's own word, so the file is not asked
                   'check_file': x.get('trainer') is not False and _no_gps_file(x),
                   'source': str(x.get('source') or '')}
        km = f'{dist / 1000:.2f} km · ' if dist else ''
        return Item(str(x.get('id')), 'activity', start.date().isoformat(), f'{summary["name"]} {km}{clock(secs)}', summary,
                    raw=x, synthetic=bool(x.get('synthetic')))

    def _weight(self, w: dict) -> Item | None:
        kg, date = _num(w.get('weight'), 25, 250), str(w.get('id') or '')[:10]
        if kg is None or len(date) < 10:
            return None
        fat = _num(w.get('bodyFat'), 2, 60)       # Intervals.icu does not say how it was measured: "other method"
        s = {'body_mass_kg': round(kg, 2), 'body_fat_pct': fat, 'body_fat_method': 'other' if fat else None,
             'device': 'Intervals.icu wellness'}
        return Item(f'weight-{date}', 'weight', date, f'{kg:.1f} kg', s, raw=w, synthetic=bool(w.get('synthetic')))

    def _night(self, w: dict) -> Item | None:
        """HRV (as the watch reports it), resting HR and hours asleep for the morning of `id`. Listed only."""
        date = str(w.get('id') or '')[:10]
        hrv, rhr = _num(w.get('hrv'), 1, 300), _num(w.get('restingHR'), 25, 130)
        secs = _num(w.get('sleepSecs'), 600, 24 * 3600)
        if len(date) < 10 or (hrv is None and rhr is None and secs is None):
            return None
        s = {'hrv_ms': round(hrv, 1) if hrv is not None else None, 'hrv_metric': 'HRV as the watch reports it (Intervals.icu)',
             'resting_hr': round(rhr) if rhr is not None else None, 'sleeping_hr': _num(w.get('avgSleepingHR'), 25, 130),
             'sleep_h': round(secs / 3600, 2) if secs else None, 'device': 'Intervals.icu wellness'}
        parts = [f'HRV {hrv:.0f} ms' if hrv is not None else '', f'resting HR {rhr:.0f}' if rhr is not None else '',
                 f'{secs / 3600:.1f} h asleep' if secs else '']
        return Item(f'night-{date}', 'hrv', date, f'{date} ' + ' · '.join(p for p in parts if p), s, raw=w,
                    synthetic=bool(w.get('synthetic')))
