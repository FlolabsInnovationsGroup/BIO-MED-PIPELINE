"""Connector item -> Atlas entry file, so an imported session is filed exactly like a typed one.

sleep    -> P05 / sleep  ("p05.sleep/1": bedtime, wake time, hours asleep, latency, awakenings, quality)
activity -> P11 / event  ("p11.event/1": sport, event name, distance, time and, when the source gives them, heart rate, power
            and training load)
weight   -> P07 / intake prefill only: a P07 day also needs the foods eaten, so the window fills the P07 form's body
            weight and body fat instead of filing a session.
"""
from __future__ import annotations

import re

from ..recovery import SLEEP_SETTINGS  # the P05 sleep form's own list (home, away, altitude)
from .base import Item, workout_values

TARGET = {'sleep': ('P05', 'sleep'), 'activity': ('P11', 'event')}


def slug(text: str, n: int = 40) -> str:
    return re.sub(r'[^a-z0-9]+', '_', str(text).lower()).strip('_')[:n]


def source_block(provider_id: str, provider_name: str, item: Item, fetched_at: str) -> dict:
    return {'provider': provider_id, 'provider_name': provider_name, 'item_id': item.id,
            'device': item.summary.get('device'), 'fetched_at': fetched_at}


def sleep_entry(item: Item, setting: str) -> tuple[dict, str, str]:
    """-> (entry, protocol, label)."""
    s = item.summary
    if setting not in SLEEP_SETTINGS:
        raise ValueError(f'Where slept must be one of {", ".join(SLEEP_SETTINGS)}.')
    entry = {'date': item.date, 'bedtime': s['bed_local'], 'wake_time': s['wake_local'], 'sleep_h': s.get('sleep_h'),
             'latency_min': s.get('latency_min'), 'awakenings': s.get('awakenings'), 'quality': s.get('quality'),
             'setting': setting}
    h = s.get('sleep_h')
    return entry, f'night_{setting}', f'Night to {item.date}' + (f' · {h:.1f} h asleep' if h else '')


def event_entry(item: Item, event: str) -> tuple[dict, str, str]:
    s = item.summary
    ev = str(event or '').strip()[:60]
    if not ev:
        raise ValueError('Name the event (the same name for the baselines and the testing session, for example "5 km tempo").')
    entry = {'date': item.date, 'sport': s['sport'], 'event': ev, 'distance_m': s.get('distance_m'),
             'time_s': round(float(s['time_s']), 1), 'setting': '', **workout_values(s)}
    return entry, f'{s["sport"]}_{slug(ev)}', f'{ev} {item.date}'


def suggested_event(item: Item) -> str:
    """A default event name from the distance, so like pieces line up (5.00 km -> "5 km run")."""
    s = item.summary
    d = s.get('distance_m')
    noun = {'running': 'run', 'cycling': 'ride', 'swimming': 'swim', 'rowing': 'row'}.get(s.get('sport'), 'session')
    if not d:
        return ''
    km = d / 1000
    if d < 3000:
        return f'{int(round(d))} m {noun}'
    return f'{int(round(km))} km {noun}' if abs(km - round(km)) < .05 else f'{km:.1f} km {noun}'


def build(kind: str, item: Item, opts: dict, src: dict, family: str) -> tuple[dict, str, str]:
    if kind == 'sleep':
        entry, protocol, label = sleep_entry(item, opts.get('setting') or 'home')
    elif kind == 'activity':
        entry, protocol, label = event_entry(item, opts.get('event') or '')
    else:
        raise ValueError(f'{kind} sessions are not filed directly.')
    label += f' ({src["provider_name"]})'
    if item.synthetic:
        label = 'SYNTHETIC ' + label
    return ({'atlas_entry': f'{family}/1', **entry, 'source': src, 'synthetic': item.synthetic}, protocol[:40], label[:120])
