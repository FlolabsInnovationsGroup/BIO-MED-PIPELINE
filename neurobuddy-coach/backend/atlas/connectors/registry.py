"""The connectors the Atlas offers, in the order the window shows them."""
from __future__ import annotations

from .concept2 import Concept2
from .coros import Coros
from .dropbox import Dropbox
from .fhir import SmartFhir
from .garmin import Garmin
from .googlehealth import GoogleHealth
from .intervals import Intervals
from .local import AccountExport, ActivityFile, AppleHealth, HealthConnect, LabFile, Movesense, PolarH10, PolarSense, TableFile
from .polar import Polar
from .polarnotes import PolarNotes
from .strava import Strava
from .wahoo import Wahoo
from .withings import Withings

PROVIDERS = {p.id: p for p in (Garmin, Polar, PolarNotes, Withings, Concept2, Intervals, Wahoo, Coros, Dropbox, GoogleHealth, SmartFhir, Strava)}
# files and the phone: the same interface, no sign-in at a provider
LOCAL = {p.id: p for p in (AppleHealth, HealthConnect, PolarH10, PolarSense, Movesense, ActivityFile, AccountExport, LabFile, TableFile)}
CONNECTORS = {**PROVIDERS, **LOCAL}


def get(provider_id: str, transport=None):
    cls = CONNECTORS.get(provider_id)
    return cls(transport) if cls else None
