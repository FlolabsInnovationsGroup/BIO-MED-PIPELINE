"""US health records through SMART on FHIR patient access (owner 2026-12-12): the athlete signs in to their own health
system's patient portal (Epic MyChart first) and the Atlas reads their LAB results for the markers it uses.

Flow (SMART App Launch 2.x, standalone patient launch): the athlete picks their health system -> the Atlas reads the
server's /.well-known/smart-configuration -> authorize with PKCE S256 and aud=<FHIR base> -> code -> token (patient id in
the token answer). Client kinds:
  public          no secret; Epic does not give public clients a refresh token, so the Atlas reads once at connect time and
                  the athlete connects again for newer results.
  secret          confidential-symmetric (client_secret_basic), ATLAS_EPIC_CLIENT_SECRET.
  jwt             confidential-asymmetric (private_key_jwt, RS384): the Atlas makes its own RSA key, sealed with
                  ATLAS_CONNECTOR_KEY, and publishes the public half at /api/v3/connectors/fhir/jwks.json (paste that URL
                  as the app's JWK Set URL on fhir.epic.com). Confidential clients get refresh tokens, so the hourly check works.

Data: Observation?patient=<id>&category=laboratory, filtered here by LOINC (only the eight markers below), final /
amended / corrected results only. One collection date = one trial. Results become the same files the Atlas already reads:
P01 biomarkers lab CSV, P05 recovery_blood and P09 injury_blood entry JSON (as the athlete form writes them).

Epic open.epic Terms of Use (last updated 2025-10-31, read 2026-12-13): no clause on AI; the developer is solely
responsible for its product and for privacy breaches, indemnifies Epic, and sandboxes take synthetic data only.
Only doctor-ordered tests that reach the health record are here, and only US health systems.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import secrets
import time
from urllib.parse import urlencode, urlparse

import httpx

from .base import ConnectorError, Provider, TokenSet, utc_now

SCOPE = 'openid fhirUser launch/patient offline_access patient/Patient.read patient/Observation.read'

# LOINC -> (marker key used below, note). Checked 2026-12-13 against the LOINC displays in the HL7 Switzerland lab value set
# (fhir.ch top-2000 lab observations) and Labcorp test pages (AM cortisol 9813-7).
LOINC = {
    '2276-4': ('ferritin', ''),                   # Ferritin [Mass/volume] in Serum or Plasma
    '20567-4': ('ferritin', 'immunoassay'),       # Ferritin [Mass/volume] in Serum or Plasma by Immunoassay
    '718-7': ('haemoglobin', ''),                 # Hemoglobin [Mass/volume] in Blood
    '59260-0': ('haemoglobin', ''),               # Hemoglobin [Moles/volume] in Blood
    '2157-6': ('creatine_kinase', ''),            # Creatine kinase [Enzymatic activity/volume] in Serum or Plasma
    '62292-8': ('25_oh_vitamin_d', ''),           # 25-Hydroxyvitamin D2+D3 [Mass/volume] in Serum or Plasma
    '14635-7': ('25_oh_vitamin_d', ''),           # Calcidiol [Moles/volume] in Serum or Plasma
    '1988-5': ('c_reactive_protein', ''),         # C reactive protein [Mass/volume] in Serum or Plasma
    '30522-7': ('c_reactive_protein', 'high sensitivity'),   # ... by High sensitivity method
    '2143-6': ('cortisol', ''),                   # Cortisol [Mass/volume] in Serum or Plasma (time of draw decides)
    '9813-7': ('cortisol', 'a.m. specimen'),      # Cortisol [Mass/volume] in Serum or Plasma --AM peak specimen
    '2986-8': ('testosterone', ''),               # Testosterone [Mass/volume] in Serum or Plasma
    '14913-8': ('testosterone', ''),              # Testosterone [Moles/volume] in Serum or Plasma
    '3094-0': ('urea_nitrogen', ''),              # Urea nitrogen [Mass/volume] in Serum or Plasma
    '6299-2': ('urea_nitrogen', ''),              # Urea nitrogen [Mass/volume] in Blood
}
MARKERS = {'ferritin': 'Ferritin', 'haemoglobin': 'Haemoglobin', 'creatine_kinase': 'Creatine kinase',
           '25_oh_vitamin_d': '25-OH vitamin D', 'c_reactive_protein': 'CRP', 'cortisol': 'Cortisol (morning)',
           'testosterone': 'Testosterone (total)', 'urea_nitrogen': 'Urea nitrogen (BUN)'}
# Health Flo (owner 2026-12-15): every lab marker of the Health Flo list, by the LOINC codes in its catalogue (each code
# checked against the NLM LOINC service). Vital signs (blood pressure, SpO2, waist) are not laboratory Observations.
from .. import health_catalogue as _hc  # noqa: E402
for _k, _c in _hc.NEW.items():
    if _c.get('kind') == 'typed':
        continue
    MARKERS.setdefault(_k, _c['name'])
    for _code in _c['loinc']:
        LOINC.setdefault(_code, (_k, ''))
P01_KEYS = tuple(MARKERS)   # all 8 + Health Flo (owner 2026-12-14: every blood marker through one connector); cortisol, testosterone
# and BUN are kept as given in P01, like a P01 lab PDF (biomarkers.CATALOGUE p05_only)
# entry field per catalogue key, per shelf (recovery.BLOOD_MARKERS / injury.INJURY_MARKERS)
P05_FIELDS = {'creatine_kinase': 'ck', 'c_reactive_protein': 'crp', 'urea_nitrogen': 'urea', 'cortisol': 'cortisol',
              'testosterone': 'testosterone'}
P09_FIELDS = {'25_oh_vitamin_d': 'vitd', 'ferritin': 'ferritin', 'haemoglobin': 'hb', 'creatine_kinase': 'ck',
              'c_reactive_protein': 'crp', 'testosterone': 'testosterone'}
OK_STATUS = ('final', 'amended', 'corrected')
MAX_PAGES = 30

# UCUM / lab spellings -> the unit names the Atlas forms offer
UNIT = {'ng/ml': 'ng/mL', 'ug/l': 'ug/L', 'g/dl': 'g/dL', 'g/l': 'g/L', 'mmol/l': 'mmol/L', 'u/l': 'U/L', 'iu/l': 'IU/L',
        '[iu]/l': 'IU/L', 'ukat/l': 'ukat/L', 'nmol/l': 'nmol/L', 'mg/l': 'mg/L', 'mg/dl': 'mg/dL', 'ug/dl': 'ug/dL',
        'ng/dl': 'ng/dL', 'units/l': 'U/L'}

SANDBOXES = {
    'smart-sandbox': {'name': 'SMART Health IT sandbox (test patients only)', 'vendor': 'smart',
                      'iss': 'https://launch.smarthealthit.org/v/r4/sim/WzMsIiIsIiIsIkFVVE8iLDAsMCwwLCIiLCIiLCIiLCIiLCIiLCIiLCIiLDAsMSwiIl0/fhir'},   # launcher's patient standalone URL (patient picker)
    'epic-sandbox': {'name': 'Epic sandbox (test patients only)', 'vendor': 'epic-sandbox',
                     'iss': 'https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4'},
}
EPIC_DIRECTORY = 'https://open.epic.com/Endpoints/R4'


def unit_name(unit: str) -> str:
    u = (unit or '').strip().replace('µ', 'u').replace('μ', 'u').replace('mcg', 'ug').replace(' ', '')
    return UNIT.get(u.lower(), u)


OAUTH_ERRORS = ('invalid_request', 'invalid_client', 'invalid_grant', 'unauthorized_client', 'unsupported_grant_type', 'invalid_scope')


def oauth_error(r) -> str:
    """The standard error code (RFC 6749, 5.2) for the log. Anything else in the answer stays out of it."""
    try:
        e = r.json().get('error')
    except (ValueError, AttributeError):
        return 'no error code'
    return e if e in OAUTH_ERRORS else 'other error code'


def sandbox_on() -> bool:
    return os.environ.get('ATLAS_FHIR_SANDBOX', '').strip().lower() in ('1', 'true', 'yes')


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


# ------------------------------------------------------------------ the Atlas's own signing key (private_key_jwt)
class KeyStore:
    """get/set of a sealed setting (routes passes its own). The RSA key is made once and kept."""

    def __init__(self, get, put):
        self.get, self.put = get, put

    def private(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        pem = self.get('fhir_rsa_key')
        if not pem:
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
            self.put('fhir_rsa_key', pem)
        return serialization.load_pem_private_key(pem.encode(), password=None)

    def jwks(self) -> dict:
        pub = self.private().public_key().public_numbers()
        n = pub.n.to_bytes((pub.n.bit_length() + 7) // 8, 'big')
        e = pub.e.to_bytes((pub.e.bit_length() + 7) // 8, 'big')
        kid = hashlib.sha256(n).hexdigest()[:16]
        return {'keys': [{'kty': 'RSA', 'alg': 'RS384', 'use': 'sig', 'kid': kid, 'n': b64u(n), 'e': b64u(e)}]}

    def assertion(self, client_id: str, token_url: str) -> str:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        kid = self.jwks()['keys'][0]['kid']
        head = {'alg': 'RS384', 'typ': 'JWT', 'kid': kid}
        now = int(time.time())
        body = {'iss': client_id, 'sub': client_id, 'aud': token_url, 'jti': secrets.token_urlsafe(24),
                'iat': now, 'nbf': now, 'exp': now + 240}
        msg = f'{b64u(json.dumps(head, separators=(",", ":")).encode())}.{b64u(json.dumps(body, separators=(",", ":")).encode())}'
        sig = self.private().sign(msg.encode(), padding.PKCS1v15(), hashes.SHA384())
        return f'{msg}.{b64u(sig)}'


class SmartFhir(Provider):
    id, name = 'fhir', 'Health record (US)'
    kinds = ('lab',)
    lab_source = True                 # routes.sync_labs files each collection date on the blood shelves
    uses_pkce = True
    pipelines = {'lab': 'P01/biomarkers + P05/recovery_blood + P09/injury_blood'}
    docs_url = 'https://hl7.org/fhir/smart-app-launch/'
    register_url = 'https://fhir.epic.com/Developer/Apps'
    terms_note = ('open.epic Terms of Use (2025-10-31): free; no AI clause; the Atlas is solely responsible for its use of the '
                  'data and indemnifies Epic; Epic sandboxes take synthetic data only. US health systems only; doctor-ordered '
                  'tests that reach the health record only.')
    history_note = 'Lab results from the last 12 months the first time, then new results as the health system adds them.'

    keys: KeyStore | None = None      # set by routes
    launch: dict | None = None        # set by routes before the token exchange: {iss, system, vendor, token_endpoint}

    # ---- configuration
    @staticmethod
    def client(vendor: str) -> dict:
        """-> {'id', 'auth': public|secret|jwt, 'secret'} for a vendor ('epic', 'epic-sandbox', 'smart')."""
        if vendor == 'smart':        # the SMART Health IT launcher takes any client id (public, PKCE)
            return {'id': 'bio-med-pipeline-atlas', 'auth': 'public', 'secret': ''}
        pre = 'ATLAS_EPIC_NONPROD' if vendor == 'epic-sandbox' else 'ATLAS_EPIC'
        cid = os.environ.get(f'{pre}_CLIENT_ID', '').strip()
        secret = os.environ.get(f'{pre}_CLIENT_SECRET', '').strip()
        auth = os.environ.get('ATLAS_EPIC_AUTH', '').strip().lower()
        auth = auth if auth in ('public', 'secret', 'jwt') else ('secret' if secret else 'public')
        return {'id': cid, 'auth': auth, 'secret': secret}

    def configured(self) -> bool:
        return bool(self.client('epic')['id']) or sandbox_on()

    def describe(self) -> dict:
        d = super().describe()
        d['env'] = ['ATLAS_EPIC_CLIENT_ID', 'ATLAS_EPIC_AUTH (jwt recommended)', 'ATLAS_EPIC_CLIENT_SECRET (only with auth secret)',
                    'ATLAS_EPIC_NONPROD_CLIENT_ID (sandbox tests)', 'ATLAS_FHIR_SANDBOX (1 = show the test sandboxes)']
        return d

    # ---- discovery
    def discover(self, iss: str, vendor: str = '') -> dict:
        """The server's SMART configuration (authorize + token endpoints). Epic: send Epic-Client-ID, because a health
        system can give a client its own endpoints (fhir.epic.com OAuth 2.0 guide, "Additional Header Requirements")."""
        cid = self.client(vendor)['id'] if vendor.startswith('epic') else ''
        extra = {'Epic-Client-ID': cid} if cid else {}
        with self.http() as c:
            r = c.get(iss.rstrip('/') + '/.well-known/smart-configuration', headers={'Accept': 'application/json', **extra})
            if r.status_code == 200:
                try:
                    d = r.json()
                except ValueError:
                    d = {}
                if d.get('authorization_endpoint') and d.get('token_endpoint'):
                    return d
            r = c.get(iss.rstrip('/') + '/metadata', headers={'Accept': 'application/fhir+json', **extra})
        if r.status_code != 200:
            raise ConnectorError('The health system did not answer. Try again later.')
        try:          # FHIR CapabilityStatement, oauth-uris extension (older servers)
            sec = r.json()['rest'][0]['security']['extension']
            ext = next(e for e in sec if e['url'].endswith('oauth-uris'))['extension']
            return {u['url']: u['valueUri'] for u in ext}
        except (KeyError, IndexError, StopIteration, ValueError, TypeError):
            raise ConnectorError('This health system does not offer patient sign-in for apps (no SMART configuration).') from None

    def authorize_for(self, conf: dict, iss: str, vendor: str, redirect_uri: str, state: str, challenge: str) -> str:
        cl = self.client(vendor)
        if not cl['id']:
            raise ConnectorError('The Atlas is not registered with this health system yet.')
        return self._q(conf['authorization_endpoint'], {
            'response_type': 'code', 'client_id': cl['id'], 'redirect_uri': redirect_uri, 'scope': SCOPE, 'state': state,
            'aud': iss, 'code_challenge': challenge, 'code_challenge_method': 'S256'})

    # ---- tokens
    def _token(self, vendor: str, token_url: str, data: dict, what: str) -> dict:
        cl = self.client(vendor)
        data = {**data, 'client_id': cl['id']}
        auth = None
        if cl['auth'] == 'secret' and cl['secret']:
            auth = (cl['id'], cl['secret'])
            data.pop('client_id')
        elif cl['auth'] == 'jwt':
            if not self.keys:
                raise ConnectorError('The Atlas signing key is not available.')
            data.update({'client_assertion_type': 'urn:ietf:params:oauth:client-assertion-type:jwt-bearer',
                         'client_assertion': self.keys.assertion(cl['id'], token_url)})
        with self.http() as c:
            r = c.post(token_url, data=data, auth=auth, headers={'Accept': 'application/json'})
        if r.status_code in (400, 401):
            print(f'[atlas connectors] fhir {vendor}: {what} refused, {r.status_code} {oauth_error(r)}, client auth {cl["auth"]}', flush=True)
            raise ConnectorError(f'The health system refused {what}. Connect again.')
        self._check(r, what)
        d = r.json() or {}
        if not d.get('access_token'):
            raise ConnectorError('The health system did not return an access key.')
        return d

    def exchange_code(self, code, redirect_uri, code_verifier):
        L = self.launch or {}
        if not L.get('token_endpoint'):
            raise ConnectorError('This sign-in is not linked to a health system. Start again from the Atlas.')
        d = self._token(L['vendor'], L['token_endpoint'], {'grant_type': 'authorization_code', 'code': code,
                                                           'redirect_uri': redirect_uri, 'code_verifier': code_verifier}, 'the sign-in')
        if not d.get('patient'):
            raise ConnectorError('The health system did not say whose record this is (no patient in the answer).')
        exp = d.get('expires_in')
        return TokenSet(d['access_token'], d.get('refresh_token'), utc_now() + float(exp or 3600),
                        f'{L["iss"]}|{d["patient"]}', d.get('scope'),
                        {'iss': L['iss'], 'patient': d['patient'], 'vendor': L['vendor'], 'system': L.get('system') or '',
                         'token_endpoint': L['token_endpoint']})

    def refresh(self, tokens):
        x = tokens.extra or {}
        if not tokens.refresh_token:
            raise ConnectorError('The health record sign-in has ended (this health system gives the Atlas one reading per '
                                 'sign-in). Connect again to bring in newer results.')
        d = self._token(x['vendor'], x['token_endpoint'], {'grant_type': 'refresh_token', 'refresh_token': tokens.refresh_token},
                        'renewing access')
        return TokenSet(d['access_token'], d.get('refresh_token') or tokens.refresh_token, utc_now() + float(d.get('expires_in') or 3600),
                        tokens.user_id, d.get('scope') or tokens.scope, x)

    # ---- data
    def _get(self, c, tokens, url, what):
        r = c.get(url, headers={'Authorization': f'Bearer {tokens.access_token}', 'Accept': 'application/fhir+json'})
        return self._check(r, what).json() or {}

    def patient(self, tokens) -> dict:
        x = tokens.extra
        with self.http() as c:
            try:
                return self._get(c, tokens, f'{x["iss"].rstrip("/")}/Patient/{x["patient"]}', 'the patient record')
            except ConnectorError:
                return {}

    def observations(self, tokens, since: dt.date | None) -> list[dict]:
        """Laboratory Observations of this patient (all pages, same server only)."""
        x = tokens.extra
        base = x['iss'].rstrip('/')
        q = {'patient': x['patient'], 'category': 'laboratory', '_count': 200}
        if since:
            q['date'] = f'ge{since.isoformat()}'
        url, out, host = f'{base}/Observation?{urlencode(q)}', [], urlparse(base).netloc
        with self.http() as c:
            for _ in range(MAX_PAGES):
                b = self._get(c, tokens, url, 'lab results')
                out += [e['resource'] for e in b.get('entry') or [] if (e.get('resource') or {}).get('resourceType') == 'Observation']
                nxt = next((ln.get('url') for ln in b.get('link') or [] if ln.get('relation') == 'next'), None)
                if not nxt or urlparse(nxt).netloc != host:      # never send the token to another server
                    break
                url = nxt
        return out

    def list_items(self, tokens, kind, start, end, cached=None):
        return []                     # labs go through routes.sync_labs


# ------------------------------------------------------------------ Observations -> the Atlas's lab files
def read(obs: dict) -> dict | None:
    """One Observation -> {key, loinc, value, comparator, unit, low, high, date, time, id, assay} or None (not one of ours)."""
    if obs.get('status') not in OK_STATUS:
        return None
    code = next((c.get('code') for c in (obs.get('code') or {}).get('coding') or []
                 if str(c.get('system', '')).rstrip('/') in ('http://loinc.org', 'urn:oid:2.16.840.1.113883.6.1') and c.get('code') in LOINC), None)
    if not code:
        return None
    q = obs.get('valueQuantity') or {}
    if not isinstance(q.get('value'), (int, float)):
        return None
    when = str(obs.get('effectiveDateTime') or (obs.get('effectivePeriod') or {}).get('start') or obs.get('issued') or '')
    if len(when) < 10:
        return None
    rr = (obs.get('referenceRange') or [{}])[0]
    key, assay = LOINC[code]
    lo, hi = (rr.get('low') or {}).get('value'), (rr.get('high') or {}).get('value')
    return {'key': key, 'loinc': code, 'value': float(q['value']), 'comparator': q.get('comparator') or '',
            'unit': unit_name(q.get('code') or q.get('unit') or ''), 'low': lo if isinstance(lo, (int, float)) else None,
            'high': hi if isinstance(hi, (int, float)) else None, 'date': when[:10],
            'time': when[11:16] if len(when) >= 16 and 'T' in when else '', 'id': str(obs.get('id') or ''), 'assay': assay}


def by_date(observations: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for o in observations:
        r = read(o)
        if r:
            out.setdefault(r['date'], []).append(r)
    return out


def _pick(rows: list[dict], keys) -> tuple[dict, list[str]]:
    """One result per marker (the latest time of day wins for repeats on one date, except cortisol: the earliest)."""
    out, notes = {}, []
    for r in sorted(rows, key=lambda x: x['time']):
        if r['key'] not in keys:
            continue
        if r['key'] in out and r['key'] == 'cortisol':
            continue
        if r['key'] in out:
            notes.append(f'{MARKERS[r["key"]]}: more than one result on {r["date"]}; the later one is used.')
        out[r['key']] = r
    return out, notes


def morning_cortisol(r: dict) -> tuple[bool, str]:
    if r['loinc'] == '9813-7':
        return True, ''
    if r['time'] and '05:00' <= r['time'] < '10:00':
        return True, ''
    return False, (f'Cortisol drawn at {r["time"]}: left out, the Atlas compares morning cortisol only (05:00-10:00).'
                   if r['time'] else 'Cortisol without a draw time: left out, the Atlas compares morning cortisol only.')


def p01_csv(date: str, rows: list[dict], sex: str, system: str, synthetic: bool) -> tuple[bytes, list[str]] | None:
    got, notes = _pick(rows, P01_KEYS)
    if not got:
        return None
    from .. import biomarkers
    lines = []
    if synthetic:
        lines += ['# SYNTHETIC: a sandbox test patient, not a real person.', '# synthetic: true']
    lines += [f'# source: {system} (SMART on FHIR, read automatically)', f'# sex: {sex}',
              'date,marker,value,unit,method,reference_low,reference_high,lab,fasting']
    for key, r in got.items():
        if key == 'cortisol':
            ok, why = morning_cortisol(r)
            if not ok:
                notes.append(why)
                continue
        if biomarkers.standardise_key(key, r['unit']) is None:
            notes.append(f'{MARKERS[key]} {r["value"]:g} {r["unit"]}: unit not known to the Atlas, left out.')
            continue
        v = f'{r["comparator"]}{r["value"]:g}' if r['comparator'] in ('<', '>', '<=', '>=') else f'{r["value"]:g}'
        cells = [date, biomarkers.CATALOGUE[key]['name'], v.replace('<=', '<').replace('>=', '>'), r['unit'], r['assay'],
                 '' if r['low'] is None else f'{r["low"]:g}', '' if r['high'] is None else f'{r["high"]:g}',
                 system.replace(',', ' '), '']
        lines.append(','.join(cells))
    if len(lines) <= (5 if synthetic else 3):
        return None
    return ('\n'.join(lines) + '\n').encode(), notes


def blood_entry(shelf: str, date: str, rows: list[dict], sex: str, system: str, synthetic: bool) -> tuple[dict, list[str]] | None:
    """P05 recovery_blood / P09 injury_blood entry (the same JSON the coach's form and the athlete form write)."""
    from .. import adapters
    fields = P05_FIELDS if shelf == 'P05/recovery_blood' else P09_FIELDS
    pid, mid = shelf.split('/')
    offered = {f: [u.lower() for u in units] for f, _, _, _, units in adapters.get(pid, mid).MARKERS}
    got, notes = _pick(rows, fields)
    e = {'date': date, 'sex': sex if sex in ('male', 'female') else 'not given', 'sample_time': 'morning_fasted'}
    used = []
    for key, r in got.items():
        f = fields[key]
        if key == 'cortisol':
            ok, why = morning_cortisol(r)
            if not ok:
                notes.append(why)
                continue
        if r['comparator']:
            notes.append(f'{MARKERS[key]} {r["comparator"]}{r["value"]:g} {r["unit"]}: below or above the lab\'s limit, left out.')
            continue
        if r['unit'].lower() not in offered.get(f, []):
            notes.append(f'{MARKERS[key]} {r["value"]:g} {r["unit"]}: unit not offered here, left out.')
            continue
        e.update({f: r['value'], f'{f}_unit': r['unit'], f'{f}_assay': r['assay'][:40]})
        if r['low'] is not None:
            e[f'{f}_ref_low'] = r['low']
        if r['high'] is not None:
            e[f'{f}_ref_high'] = r['high']
        used.append(r['id'])
    if not used:
        return None
    e['fhir'] = {'system': system, 'observations': used, 'read_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}
    if synthetic:
        e['synthetic'] = True
        e['synthetic_note'] = 'SYNTHETIC: a sandbox test patient, not a real person.'
    return e, notes


def digest(rows: list[dict]) -> str:
    return hashlib.sha256(json.dumps(sorted((r['loinc'], r['id'], r['value'], r['unit'], r['comparator']) for r in rows)).encode()).hexdigest()[:16]
