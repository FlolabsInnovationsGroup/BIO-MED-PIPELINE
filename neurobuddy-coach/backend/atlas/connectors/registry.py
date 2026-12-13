"""The connectors the Atlas offers, in the order the window shows them."""
from __future__ import annotations

from .concept2 import Concept2
from .dropbox import Dropbox
from .fhir import SmartFhir
from .garmin import Garmin
from .intervals import Intervals
from .polar import Polar
from .wahoo import Wahoo
from .withings import Withings

PROVIDERS = {p.id: p for p in (Garmin, Polar, Withings, Concept2, Intervals, Wahoo, Dropbox, SmartFhir)}


def get(provider_id: str, transport=None):
    cls = PROVIDERS.get(provider_id)
    return cls(transport) if cls else None
