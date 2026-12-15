"""Google Health API (health.googleapis.com/v4): food, drinks and weigh-ins for P07 (owner 2026-12-14).

Why this route: Cronometer and MyFitnessPal have no open API (partners only, checked 2026-12-14), but both, and the
Fitbit app's own food log, write into Google Health when the athlete uses the Google Health app (Fitbit's successor;
apps reach it through Health Connect on Android or Apple Health on iPhone). One sign-in then covers whichever food app
the athlete already uses. The legacy Fitbit Web API is retired; this is its replacement.

OAuth 2.0 (Google), authorization code + PKCE, offline access (refresh token). Scopes, read only:
  googlehealth.nutrition.readonly                      nutrition-log (energy, carbohydrate, fat, nutrients[] in grams)
                                                       and hydration-log (millilitres)
  googlehealth.health_metrics_and_measurements.readonly weight (per-kg values) and the account's Health user id
Data points are listed per data type with an AIP-160 filter on the civil (local) start time, newest first, paged with
pageToken. Each data point names the app that wrote it (dataSource.application.packageName) and the platform.

Terms (Google Health API Developer and User Data Policy, read 2026-12-14): the scopes are restricted: until Google's
OAuth verification and a yearly CASA security assessment are done, the app works for at most 100 users (test users
added in the Google Cloud console). Data may only be used for the user-facing feature, never sold or used for ads; no
rule on AI was found (Limited Use applies). Not for products that qualify as a medical device.
"""
from __future__ import annotations

import datetime as dt
import os

from .. import nutrition_apps as na
from .base import ConnectorError, Provider, TokenSet, utc_now

AUTH = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN = 'https://oauth2.googleapis.com/token'
REVOKE = 'https://oauth2.googleapis.com/revoke'
SCOPES = ('https://www.googleapis.com/auth/googlehealth.nutrition.readonly',
          'https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly')
NUTRIENTS = {   # Google Health Nutrient enum (all in grams) -> Atlas key
    'PROTEIN': 'protein_g', 'CARBOHYDRATES': 'carb_g', 'SATURATED_FAT': 'sat_fat_g', 'DIETARY_FIBER': 'fibre_g',
    'SUGAR': 'sugars_g', 'CAFFEINE': 'caffeine_mg', 'CALCIUM': 'calcium_mg', 'IRON': 'iron_mg', 'MAGNESIUM': 'magnesium_mg',
    'PHOSPHORUS': 'phosphorus_mg', 'POTASSIUM': 'potassium_mg', 'SODIUM': 'sodium_mg', 'ZINC': 'zinc_mg',
    'COPPER': 'copper_mg', 'SELENIUM': 'selenium_ug', 'VITAMIN_A': 'vit_a_ug', 'VITAMIN_C': 'vit_c_mg',
    'VITAMIN_D': 'vit_d_ug', 'VITAMIN_E': 'vit_e_mg', 'VITAMIN_K': 'vit_k_ug', 'THIAMIN': 'thiamin_mg',
    'RIBOFLAVIN': 'riboflavin_mg', 'NIACIN': 'niacin_mg', 'VITAMIN_B6': 'vit_b6_mg', 'FOLATE': 'folate_dfe_ug',
    'VITAMIN_B12': 'vit_b12_ug',
}
APP_NAMES = {   # package / bundle id -> name shown to the coach (unknown ids are shown as they are)
    'com.myfitnesspal.android': 'MyFitnessPal', 'com.myfitnesspal.mfp': 'MyFitnessPal',
    'com.cronometer.android': 'Cronometer', 'com.cronometer.cronometer': 'Cronometer',
    'com.fitbit.FitbitMobile': 'Fitbit', 'com.google.fitbit': 'Fitbit', 'com.fitbit.fitbitmobile': 'Fitbit',
    'com.fitnow.loseit': 'Lose It!', 'com.sonelli.macrofactor': 'MacroFactor',
}
PLATFORMS = {'FITBIT': 'Fitbit', 'HEALTH_CONNECT': 'Health Connect', 'HEALTH_KIT': 'Apple Health',
             'GOOGLE_FIT': 'Google Fit', 'FITBIT_WEB_API': 'Fitbit'}


def _base() -> str:
    return os.environ.get('ATLAS_GOOGLEHEALTH_BASE', 'https://health.googleapis.com').rstrip('/')


def _civil_date(c) -> str | None:
    d = (c or {}).get('date') or {}
    try:
        return dt.date(int(d['year']), int(d['month']), int(d['day'])).isoformat()
    except (KeyError, TypeError, ValueError):
        return None


def _app(point: dict) -> str:
    src = point.get('dataSource') or {}
    pkg = str((src.get('application') or {}).get('packageName') or '')
    if pkg:
        return APP_NAMES.get(pkg, APP_NAMES.get(pkg.lower(), pkg))
    return PLATFORMS.get(str(src.get('platform') or ''), 'Google Health')


def _g(q) -> float | None:
    v = (q or {}).get('grams')
    return float(v) if isinstance(v, (int, float)) and v >= 0 else None


def log_values(n: dict) -> dict:
    """One nutrition-log -> {Atlas key: value in Atlas units} (a nutrient the log does not carry stays out = unknown)."""
    vals = {}
    kcal = (n.get('energy') or {}).get('kcal')
    if isinstance(kcal, (int, float)) and kcal >= 0:
        vals['energy_kcal'] = float(kcal)
    if _g(n.get('totalCarbohydrate')) is not None:
        vals['carb_g'] = _g(n['totalCarbohydrate'])
    if _g(n.get('totalFat')) is not None:
        vals['fat_g'] = _g(n['totalFat'])
    for x in n.get('nutrients') or []:
        k = NUTRIENTS.get(str(x.get('nutrient') or ''))
        g = _g(x.get('quantity'))
        if k and g is not None and not (k == 'carb_g' and 'carb_g' in vals):
            vals[k] = na.convert(g, 'g', k)
    return vals


class GoogleHealth(Provider):
    id, name = 'googlehealth', 'Google Health (Fitbit)'
    kinds = ('nutrition',)
    nutrition_source = True            # routes.sync_nutrition files one P07 day per finished day
    uses_pkce = True
    pipelines = {'nutrition': 'P07/intake'}
    docs_url = 'https://developers.google.com/health'
    register_url = 'https://console.cloud.google.com/apis/library/health.googleapis.com'
    terms_note = ('Google Health API: free; restricted scopes, so at most 100 test users until Google\'s OAuth verification '
                  'and a yearly CASA security assessment (about US$500-4,500, 2-6 weeks). Limited Use: data only for the '
                  'athlete-facing feature, never ads or sale. No AI clause found.')
    history_note = ('Food and drinks the athlete logs in Fitbit, or in MyFitnessPal, Cronometer and other apps that write to '
                    'Health Connect / Apple Health, once the Google Health app has them.')

    def authorize_url(self, redirect_uri, state, code_challenge):
        cid, _ = self.credentials()
        return self._q(AUTH, {'client_id': cid, 'redirect_uri': redirect_uri, 'response_type': 'code', 'scope': ' '.join(SCOPES),
                              'access_type': 'offline', 'prompt': 'consent', 'state': state,
                              'code_challenge': code_challenge, 'code_challenge_method': 'S256' if code_challenge else None})

    def _token(self, data, what) -> dict:
        cid, secret = self.credentials()
        with self.http() as c:
            r = c.post(TOKEN, data={'client_id': cid, 'client_secret': secret, **data}, headers={'Accept': 'application/json'})
        if r.status_code == 400 and 'invalid_grant' in r.text:
            raise ConnectorError('Google Health access ended (the athlete removed it or the test-user access expired); connect again.')
        self._check(r, what)
        d = r.json() or {}
        if not d.get('access_token'):
            raise ConnectorError(f'Google did not return an access key ({what}).')
        return d

    def exchange_code(self, code, redirect_uri, code_verifier):
        d = self._token({'code': code, 'redirect_uri': redirect_uri, 'grant_type': 'authorization_code',
                         'code_verifier': code_verifier}, 'the sign-in')
        granted = set(str(d.get('scope') or '').split())
        if SCOPES[0] not in granted:
            raise ConnectorError('Google Health was connected without the food and drink permission. Connect again and '
                                 'leave "See your Google Health nutrition data" ticked.')
        t = TokenSet(d['access_token'], d.get('refresh_token'), utc_now() + float(d.get('expires_in') or 3600), None,
                     ' '.join(sorted(granted)), {'weight': SCOPES[1] in granted})
        t.user_id = self.identity(t)
        return t

    def refresh(self, tokens):
        if not tokens.refresh_token:
            raise ConnectorError('Google Health access expired; connect again.')
        d = self._token({'refresh_token': tokens.refresh_token, 'grant_type': 'refresh_token'}, 'renewing access')
        return TokenSet(d['access_token'], d.get('refresh_token') or tokens.refresh_token,
                        utc_now() + float(d.get('expires_in') or 3600), tokens.user_id, d.get('scope') or tokens.scope, tokens.extra)

    def revoke(self, tokens):
        with self.http() as c:
            r = c.post(REVOKE, data={'token': tokens.refresh_token or tokens.access_token})
        if r.status_code not in (200, 400):        # 400: already revoked
            self._check(r, 'disconnecting')

    def _get(self, path, tokens, params, what) -> dict:
        with self.http() as c:
            r = c.get(f'{_base()}/v4/{path}', params=params, headers={'Authorization': f'Bearer {tokens.access_token}',
                                                                      'Accept': 'application/json'})
        return self._check(r, what).json() or {}

    def identity(self, tokens) -> str | None:
        try:
            return str(self._get('users/me/identity', tokens, {}, 'the account id').get('healthUserId') or '') or None
        except ConnectorError:
            return None

    def points(self, tokens, dtype: str, field: str, start: dt.date, end: dt.date, what: str, cap: int = 20) -> list[dict]:
        """All data points of `dtype` whose civil start is in [start, end] (end inclusive)."""
        flt = (f'{field} >= "{start.isoformat()}" AND {field} < "{(end + dt.timedelta(days=1)).isoformat()}"')
        out, token = [], None
        for _ in range(cap):
            params = {'filter': flt, 'pageSize': 1000}
            if token:
                params['pageToken'] = token
            d = self._get(f'users/me/dataTypes/{dtype}/dataPoints', tokens, params, what)
            out += d.get('dataPoints') or []
            token = d.get('nextPageToken')
            if not token:
                break
        return out

    def list_items(self, tokens, kind, start, end, cached=None):
        return []        # nothing to pick from a list: finished days go to P07 by themselves (routes.sync_nutrition)

    def nutrition_days(self, tokens, start: dt.date, end: dt.date) -> tuple[dict[str, dict], list[str]]:
        """-> ({date: P07 app-day entry}, notes) for the finished days start..end."""
        logs: dict[str, list[dict]] = {}
        synthetic = False
        for p in self.points(tokens, 'nutrition-log', 'nutrition_log.interval.civil_start_time', start, end, 'food logs'):
            n = p.get('nutritionLog') or {}
            d = _civil_date((n.get('interval') or {}).get('civilStartTime'))
            vals = log_values(n)
            synthetic = synthetic or bool(p.get('synthetic'))
            if d and vals and start.isoformat() <= d <= end.isoformat():
                logs.setdefault(d, []).append({'app': _app(p), 'values': vals})
        for p in self.points(tokens, 'hydration-log', 'hydration_log.interval.civil_start_time', start, end, 'drinks logged'):
            h = p.get('hydrationLog') or {}
            d = _civil_date((h.get('interval') or {}).get('civilStartTime'))
            ml = (h.get('amountConsumed') or {}).get('milliliters')
            if d and isinstance(ml, (int, float)) and ml >= 0 and start.isoformat() <= d <= end.isoformat():
                logs.setdefault(d, []).append({'app': _app(p), 'values': {'fluid_ml': float(ml)}})
        weights: dict[str, float] = {}
        notes = []
        if (tokens.extra or {}).get('weight', True):
            try:
                for p in self.points(tokens, 'weight', 'weight.sample_time.civil_time', start - dt.timedelta(days=7), end, 'weigh-ins', cap=5):
                    w = p.get('weight') or {}
                    d = _civil_date((w.get('sampleTime') or {}).get('civilTime'))
                    g = w.get('weightGrams')
                    if d and isinstance(g, (int, float)) and 25000 <= g <= 250000 and d not in weights:
                        weights[d] = g / 1000      # newest first: the day's last weigh-in
            except ConnectorError as exc:
                notes.append(f'Weigh-ins not read ({exc}); per-kg values need one.')
        out = {}
        for d, day in sorted(logs.items()):
            tot, unk, n, used = na.day_totals(day)
            if tot.get('energy_kcal') is None and tot.get('fluid_ml') is None:
                continue
            food_logs = sum(1 for x in day if x['app'] == used and 'energy_kcal' in x['values'])
            out[d] = na.entry(d, 'googlehealth', tot, unk, apps=[used] if used else sorted({x['app'] for x in day}),
                              logs=food_logs, notes=n, body_mass_kg=na.nearest_weight(weights, d), synthetic=synthetic)
        return out, notes
