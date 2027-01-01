"""Connector item -> Atlas entry file, so an imported session is filed exactly like a typed one.

sleep    -> P05 / sleep  ("p05.sleep/1": bedtime, wake time, hours asleep, latency, awakenings, quality)
activity -> P11 / event  ("p11.event/1": sport, event name, distance, time and, when the source gives them, heart rate, power
            and training load)
weight   -> P07 / intake prefill only: a P07 day also needs the foods eaten, so the window fills the P07 form's body
            weight and body fat instead of filing a session.
"""
from __future__ import annotations

import math
import os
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
    noun = NOUN.get(s.get('sport'), 'session')
    if not d:
        return ''
    km = d / 1000
    if d < 3000:
        return f'{int(round(d))} m {noun}'
    return f'{int(round(km))} km {noun}' if abs(km - round(km)) < .05 else f'{km:.1f} km {noun}'


# How close two distances must be to count as the same event: % of the distance the athlete's event began with. Change it here,
# or on the server with ATLAS_SAME_DISTANCE_PCT (0 = only the same name, as before). Why 5 %:
# - a GPS watch is often 1-2 % off on the same route, and more in a city or a forest, so the same run must still find itself;
# - over a 5 % longer distance a runner's pace changes by only about 0.3 % (Riegel 1981: pace ~ distance^0.06), and pace is
#   what P11 compares when the distances differ (competition.py);
# - from about 7 % on, events that are not the same would meet: 1500 m and the mile (7.3 %), 100 yards and 100 m (9 %).
SAME_DISTANCE_PCT = 5.0
NOUN = {'running': 'run', 'cycling': 'ride', 'swimming': 'swim', 'rowing': 'row'}


def same_distance_pct() -> float:
    try:
        x = float(os.environ.get('ATLAS_SAME_DISTANCE_PCT') or SAME_DISTANCE_PCT)
    except ValueError:
        return SAME_DISTANCE_PCT
    return min(25.0, max(0.0, x)) if math.isfinite(x) else SAME_DISTANCE_PCT


def event_of(protocol: str) -> tuple[str, str, float] | None:
    """The protocol of an event named by its distance -> (sport, event name, metres): running_21_1_km_run -> 21.1 km run.
    None for a name somebody typed ("5 km tempo"): only the coach knows what belongs to it."""
    m = re.fullmatch(r'([a-z_]+?)_(\d+)(?:_(\d))?_(km|m)_(run|ride|swim|row|session)', str(protocol or ''))
    if not m or NOUN.get(m[1], 'session') != m[5]:
        return None
    n = f'{m[2]}.{m[3]}' if m[3] else m[2]
    return m[1], f'{n} {m[4]} {m[5]}', float(n) * (1000 if m[4] == 'km' else 1)


def same_event(item: Item, known=()) -> str:
    """The event of a workout: the nearest of the athlete's own events (known: their protocols) whose distance is at most
    same_distance_pct() away, else a new one with its own distance. The event's first distance stays the yardstick, so a
    group cannot creep from 5 km to 6 km."""
    own = suggested_event(item)
    d, pct = item.summary.get('distance_m'), same_distance_pct()
    if not own or not pct:
        return own
    near = []
    for protocol in known:
        e = event_of(protocol)
        if e and e[0] == item.summary.get('sport') and (e[1] == own or abs(d - e[2]) <= e[2] * pct / 100 + 1e-6):
            near.append((abs(d - e[2]), e[2], e[1]))
    return min(near)[2] if near else own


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
