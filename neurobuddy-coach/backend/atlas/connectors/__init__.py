"""Connectors: let a coach pull an athlete's data from the apps the athlete already uses (Garmin, Polar, Withings,
Concept2) into the existing Atlas pipelines.

The athlete signs in on the provider's own page (OAuth 2.0 authorization code flow, PKCE where the provider supports
it). The Atlas never sees or stores a provider password; it keeps only the provider's revocable tokens, encrypted
(see vault.py). Imported sessions become ordinary shelves with a typed entry file, so the existing baseline,
comparison and report code runs unchanged.
"""
from .base import ConnectorError, Item, Provider, TokenSet  # noqa: F401
from .registry import PROVIDERS, get  # noqa: F401
