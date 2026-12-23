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
            raise ConnectorError(f'{self.name} rate limit reached while reading {what}. Try again in a few minutes.')
        if r.status_code >= 400:
            raise ConnectorError(f'{self.name} answered {r.status_code} for {what}.')
        return r
