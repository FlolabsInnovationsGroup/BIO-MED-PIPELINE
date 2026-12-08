"""The connectors the Atlas offers, in the order the window shows them."""
from __future__ import annotations

from .concept2 import Concept2
from .garmin import Garmin
from .polar import Polar
from .withings import Withings

PROVIDERS = {p.id: p for p in (Garmin, Polar, Withings, Concept2)}


def get(provider_id: str, transport=None):
    cls = PROVIDERS.get(provider_id)
    return cls(transport) if cls else None
