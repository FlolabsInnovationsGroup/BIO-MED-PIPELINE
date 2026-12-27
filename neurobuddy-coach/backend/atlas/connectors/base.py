"""Shared provider contract for the Atlas connectors."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import os
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx


class ConnectorError(RuntimeError):
    """A provider call failed. The message is shown to the coach, so it never contains tokens."""


class NotAllowed(ConnectorError):
    """The provider's own settings forbid this for every file: asking for the next one would give the same answer."""


class FileRefused(ConnectorError):
    """This file can never be taken (too large). Every other failed download is tried again at the next check."""


class RateLimited(ConnectorError):
    """The provider asked for a pause. retry_after: seconds, when it said how long."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str | None = None
    expires_at: float | None = None          # unix seconds; None = the provider does not expire it
    user_id: str | None = None               # the provider's id for this athlete
    scope: str | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {'access_token': self.access_token, 'refresh_token': self.refresh_token, 'expires_at': self.expires_at,
                'user_id': self.user_id, 'scope': self.scope, 'extra': self.extra}

    @classmethod
    def from_dict(cls, d: dict) -> 'TokenSet':
        return cls(d['access_token'], d.get('refresh_token'), d.get('expires_at'), d.get('user_id'), d.get('scope'),
                   d.get('extra') or {})

    def expired(self, now: float | None = None, margin: float = 600) -> bool:
        return self.expires_at is not None and (now or dt.datetime.now(dt.timezone.utc).timestamp()) > self.expires_at - margin


@dataclass
class Item:
    """One session in the provider account, as listed in the import window."""
    id: str
    kind: str                                 # sleep | activity | weight
    date: str                                 # YYYY-MM-DD (local date: morning of, day of the session or weigh-in)
    title: str
    summary: dict                             # values shown in the list (hours asleep, distance, kg, ...)
    raw: dict = field(default_factory=dict)   # the provider's record, used to build the entry
    synthetic: bool = False

    def public(self) -> dict:
        return {'id': self.id, 'kind': self.kind, 'date': self.date, 'title': self.title, 'summary': self.summary,
                'synthetic': self.synthetic}


# Optional workout values an app or file may give: summary key -> plausible range. Outside the range = not given.
# "tss" is the Training Stress Score written in the file (it depends on the threshold set in the athlete's app);
# "icu_load" is Intervals.icu's own training load. The two are different calculations, so they are never mixed.
WORKOUT_VALUES = {'avg_hr_bpm': (30, 230), 'max_hr_bpm': (30, 250), 'avg_power_w': (1, 2500), 'weighted_power_w': (1, 2500),
                  'tss': (0.1, 2000), 'icu_load': (0.1, 2000)}


def workout_values(summary: dict) -> dict:
    """The optional values that are present and plausible. Older readers name the mean heart rate avg_hr."""
    out = {}
    for k, (lo, hi) in WORKOUT_VALUES.items():
        v = summary.get(k)
        if v is None and k == 'avg_hr_bpm':
            v = summary.get('avg_hr')
        if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi:
            out[k] = round(float(v), 1)
    return out


def pkce_pair() -> tuple[str, str]:
    """-> (code_verifier, S256 code_challenge), RFC 7636."""
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    return verifier, challenge


# ---------------------------------------------------------------- what every connector can say about itself
FAMILIES = {'A': 'Cloud API / OAuth', 'B': 'Mobile health platform', 'C': 'Bluetooth / live sensor gateway', 'D': 'File ingestion',
            'E': 'Cloud object ingestion', 'F': 'Partner / enterprise API'}
OPERATIONS = ('authorization', 'credential_refresh', 'connection_test', 'device_discovery', 'historical_sync', 'incremental_sync',
              'live_streaming', 'disconnect', 'health_check')
# The stages of a connector or a device (the person's list, 25 Dec 2026). Set by hand after the evidence exists, never computed.
STATUSES = ('Research-listed', 'Access pending', 'In development', 'Sandbox tested', 'Device tested', 'Production ready',
            'Degraded / suspended')


@dataclass
class Device:
    """A physical device as the source names it. `key` is the maker's identifier; a display name alone is never one."""
    name: str
    key: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    hardware: str | None = None
    product: str | None = None                # the FIT product name, for the 72-device registry
    row: int | None = None                    # the registry row, when a person named the device


@dataclass
class FetchResult:
    items: list[Item]
    errors: list[str]
    cursor: str | None                        # where the next incremental check starts; saved only after a success
    retry_after: float | None = None          # the provider asked to wait (0: without saying how long)


def error_kind(text: str | None) -> str:
    """Which of our own error messages this is: 'rate_limit', 'sign_in' (key or permission) or 'request'. See Provider._check."""
    t = (text or '').lower()
    if 'rate limit' in t:
        return 'rate_limit'
    if any(x in t for x in ('refused the access key', 'did not allow', 'connect again', 'sign in again')):
        return 'sign_in'
    return 'request'


def suspended(connector_id: str) -> bool:
    """ATLAS_CONNECTOR_SUSPEND=garmin,polar stops new data from those connectors without a deploy."""
    return connector_id in {x.strip() for x in os.environ.get('ATLAS_CONNECTOR_SUSPEND', '').split(',') if x.strip()}


def utc_now() -> float:
    return dt.datetime.now(dt.timezone.utc).timestamp()


class Provider:
    id = ''
    name = ''
    kinds: tuple[str, ...] = ()               # what the import window can list
    pipelines: dict[str, str] = {}            # kind -> 'P05/sleep' etc. (where the import lands)
    uses_pkce = False
    push_only = False                         # True: the provider pushes data; the window lists what has arrived
    docs_url = ''
    register_url = ''
    terms_note = ''
    ai_allowed = True                         # provider terms allow this data to reach an AI model
    history_note = ''
    athlete_title = ''                        # heading on the athlete's page when the name alone does not say enough
    connect_label = ''                        # words on the Connect button (default: Connect <name>)
    athlete_steps = ''                        # what the athlete does on the provider's site first
    families: tuple[str, ...] = ('A',)
    status = 'In development'                 # one of STATUSES
    waiting_for = 'A developer app at the provider (client keys), then a test with a real account.'
    unsupported: dict[str, str] = {}          # operation -> why it does not exist here
    limits: tuple[str, ...] = ()              # documented limitations
    raw_signals = ()                          # sample by sample signals the connector can keep today

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._transport = transport

    # ---- configuration
    @property
    def env_prefix(self) -> str:
        return f'ATLAS_{self.id.upper()}'

    def credentials(self) -> tuple[str, str]:
        return (os.environ.get(f'{self.env_prefix}_CLIENT_ID', '').strip(),
                os.environ.get(f'{self.env_prefix}_CLIENT_SECRET', '').strip())

    def configured(self) -> bool:
        cid, secret = self.credentials()
        return bool(cid and secret)

    def http(self) -> httpx.Client:
        return httpx.Client(transport=self._transport, timeout=30.0, follow_redirects=False,
                            headers={'User-Agent': 'BioMedPipelineAtlas/1 (connector)'})

    def describe(self) -> dict:
        return {'id': self.id, 'name': self.name, 'kinds': list(self.kinds), 'pipelines': self.pipelines,
                'configured': self.configured(), 'push_only': self.push_only, 'docs_url': self.docs_url,
                'register_url': self.register_url, 'terms_note': self.terms_note, 'ai_allowed': self.ai_allowed,
                'history_note': self.history_note, 'env': [f'{self.env_prefix}_CLIENT_ID', f'{self.env_prefix}_CLIENT_SECRET']}

    # ---- OAuth
    def authorize_url(self, redirect_uri: str, state: str, code_challenge: str | None) -> str:
        raise NotImplementedError

    def exchange_code(self, code: str, redirect_uri: str, code_verifier: str | None) -> TokenSet:
        raise NotImplementedError

    def refresh(self, tokens: TokenSet) -> TokenSet:
        return tokens                         # providers whose tokens do not expire keep them

    def after_connect(self, tokens: TokenSet, member_id: str) -> TokenSet:
        """Provider-specific step after the token exchange (Polar user registration, Garmin user id)."""
        return tokens

    def warning(self, tokens: TokenSet) -> str | None:
        """Something the athlete should fix although the connection works (a permission switched off)."""
        return None

    def revoke(self, tokens: TokenSet) -> None:
        """Best effort: tell the provider the athlete disconnected. Errors are reported, never hidden."""

    # ---- data
    def list_items(self, tokens: TokenSet, kind: str, start: dt.date, end: dt.date) -> list[Item]:
        raise NotImplementedError

    # ---- what the registry says about this connector (architecture section 4)
    def sign_in(self) -> str:
        return 'OAuth 2.0 on the provider\'s own page'

    def sync_pattern(self) -> str:
        return 'The provider sends new data' if self.push_only else 'Checked by the Atlas on a schedule, and by the provider\'s message where it sends one'

    # ---- one interface for every connector (operations that do not exist are declared, not faked)
    def operations(self) -> dict[str, dict]:
        out = {}
        for op in OPERATIONS:
            why = self.unsupported.get(op)
            if op == 'live_streaming' and why is None and not getattr(self, 'streams', False):
                why = f'{self.name} gives finished recordings, not a live signal.'
            if op == 'historical_sync' and why is None and self.push_only:
                why = self.history_note or f'{self.name} only sends new data.'
            out[op] = {'supported': why is None, **({'why': why} if why else {})}
        return out

    def manifest(self) -> dict:
        return {'id': self.id, 'name': self.name, 'families': {f: FAMILIES[f] for f in self.families},
                'status': 'Degraded / suspended' if suspended(self.id) else self.status, 'configured': self.configured(),
                'waiting_for': self.waiting_for, 'authentication': self.sign_in(), 'sync': self.sync_pattern(),
                'raw_signals': list(self.raw_signals), 'operations': self.operations(), 'kinds': list(self.kinds),
                'ai_allowed': self.ai_allowed, 'terms_note': self.terms_note, 'limits': list(self.limits), 'docs_url': self.docs_url}

    def fetch(self, tokens: TokenSet, start: dt.date, end: dt.date, stored=None) -> FetchResult:
        """Every kind between two dates. One kind that fails does not stop the others. `stored(kind)` gives what a
        push-only provider has sent so far."""
        items, errors, wait = [], [], None
        for kind in self.kinds:
            try:
                items += self.list_items(tokens, kind, start, end, stored(kind) if self.push_only and stored else None)
            except RateLimited as exc:
                errors.append(str(exc))
                wait = max(wait or 0, exc.retry_after or 0)
                break                                 # the next kind would be refused too
            except ConnectorError as exc:
                errors.append(str(exc))
            except Exception as exc:  # noqa: BLE001 - one odd record must not stop the other kinds
                errors.append(f'{self.name} {kind}: {type(exc).__name__}')
        return FetchResult(items, errors, end.isoformat() if items or not errors else None, wait)

    def fetch_historical(self, tokens: TokenSet, start: dt.date, end: dt.date, stored=None) -> FetchResult:
        why = self.operations()['historical_sync'].get('why')
        if why:
            raise ConnectorError(why)
        return self.fetch(tokens, start, end, stored)

    def fetch_incremental(self, tokens: TokenSet, cursor: str | None, today: dt.date, backfill_days: int, overlap_days: int,
                          stored=None) -> FetchResult:
        """From the saved cursor, minus an overlap for sessions that a watch synced late; without one, the backfill."""
        # A push-only app keeps everything it sent here: a watch or scale synced a week late must not fall out of the window.
        start = (today - dt.timedelta(days=backfill_days) if not cursor or self.push_only else
                 dt.date.fromisoformat(cursor[:10]) - dt.timedelta(days=overlap_days))
        return self.fetch(tokens, start, today, stored)

    def test_connection(self, tokens: TokenSet) -> dict:
        """Ask the provider for one day of the first kind: proves that the key works and the permission is there."""
        if hasattr(self, 'grant_active'):
            ok = self.grant_active(tokens)
            return {'ok': ok, 'detail': 'The key works.' if ok else f'{self.name} did not accept the key.'}
        if not self.kinds:
            return {'ok': None, 'detail': f'{self.name} has no test of its own.'}
        today = dt.datetime.now(dt.timezone.utc).date()
        try:
            self.list_items(tokens, self.kinds[0], today - dt.timedelta(days=1), today)
        except ConnectorError as exc:
            return {'ok': False, 'detail': str(exc)}
        except Exception as exc:  # noqa: BLE001 - some connectors have their own reading routine
            return {'ok': None, 'detail': f'{self.name} could not be tested this way ({type(exc).__name__}).'}
        return {'ok': True, 'detail': 'The key works.'}

    def device_of(self, item: Item) -> Device | None:
        """The device behind one session. Without an identifier from the maker, only the name is known."""
        name = item.summary.get('device')
        return Device(str(name), manufacturer=self.name) if name else None

    def discover_devices(self, items: list[Item]) -> list[Device]:
        out = {}
        for i in items:
            d = self.device_of(i)
            if d:
                out.setdefault((d.key, d.name), d)
        return list(out.values())

    # ---- helpers
    @staticmethod
    def _q(base: str, params: dict) -> str:
        return f'{base}?{urlencode({k: v for k, v in params.items() if v is not None})}'

    def _check(self, r: httpx.Response, what: str) -> httpx.Response:
        if r.status_code == 401:
            raise ConnectorError(f'{self.name} refused the access key ({what}). The athlete may have disconnected the Atlas; connect again.')
        if r.status_code == 403:
            raise ConnectorError(f'{self.name} did not allow {what}. Check the permissions the athlete granted.')
        if r.status_code == 429:
            wait = r.headers.get('retry-after', '')
            raise RateLimited(f'{self.name} rate limit reached while reading {what}. Try again in a few minutes.', float(wait) if wait.isdigit() else None)
        if r.status_code >= 400:
            raise ConnectorError(f'{self.name} answered {r.status_code} for {what}.')
        return r
