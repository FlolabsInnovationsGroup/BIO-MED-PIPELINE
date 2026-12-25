"""The connectors the Atlas offers, in the order the window shows them."""
from __future__ import annotations

from .concept2 import Concept2
from .dropbox import Dropbox
from .fhir import SmartFhir
from .garmin import Garmin
from .googlehealth import GoogleHealth
from .intervals import Intervals
from .local import AccountExport, ActivityFile, AppleHealth, Coros, PolarH10
from .polar import Polar
from .strava import Strava
from .wahoo import Wahoo
from .withings import Withings

PROVIDERS = {p.id: p for p in (Garmin, Polar, Withings, Concept2, Intervals, Wahoo, Dropbox, GoogleHealth, SmartFhir, Strava)}
# files and the phone: the same interface, no sign-in at a provider
LOCAL = {p.id: p for p in (AppleHealth, Coros, PolarH10, ActivityFile, AccountExport)}
CONNECTORS = {**PROVIDERS, **LOCAL}


def get(provider_id: str, transport=None):
    cls = CONNECTORS.get(provider_id)
    return cls(transport) if cls else None
