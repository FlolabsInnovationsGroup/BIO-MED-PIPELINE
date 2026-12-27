"""The 72-device registry (data/device_registry.json, built by tools/build_device_registry.py from the matrix)."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from .base import Device, suspended

PATH = Path(__file__).resolve().parents[1] / 'data' / 'device_registry.json'


@lru_cache(maxsize=1)
def load() -> dict:
    return json.loads(PATH.read_text(encoding='utf-8'))


def devices() -> list[dict]:
    """Every row, with the status as it is now (a connector switched off shows on all its devices)."""
    return [{**d, 'implementation_status': 'Degraded / suspended' if d['connector_coded'] and suspended(d['connector_id']) else d['implementation_status']}
            for d in load()['devices']]


def get(device_id: str) -> dict | None:
    return next((d for d in devices() if d['device_id'] == device_id), None)


SUMMARY = ('device_id', 'row', 'manufacturer', 'model', 'category', 'recommended_connection', 'priority', 'evidence', 'connector_id',
           'connector_coded', 'families', 'implementation_status', 'status_note')


def summary(d: dict) -> dict:
    return {**{k: d[k] for k in SUMMARY}, 'metrics': [m['code'] for m in d['supported_metrics']], 'domains': sorted({m['domain'] for m in d['supported_metrics']}),
            'open_questions': len(d['open_questions'])}


def match(d: Device) -> int | None:
    """The registry row of a real device, only when its product code or full model name says so, or a person did."""
    if d.row:
        return d.row
    for row in load()['devices']:
        m = row['match']
        if d.product and d.product in m.get('garmin_product', ()):
            return row['row']
        if m.get('hardware') and d.hardware and re.search(m['hardware'], d.hardware):
            return row['row']
        if m.get('name') and any(re.search(m['name'], x, re.I) for x in (d.model, d.name) if x):
            return row['row']
    return None
