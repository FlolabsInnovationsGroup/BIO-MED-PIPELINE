"""Provider activity types -> the P11 sports (running, cycling, swimming, rowing, other_timed)."""
from __future__ import annotations


def p11_sport(label: str | None) -> str | None:
    """None = not a timed endurance session (strength, yoga, ...): not offered for import."""
    s = str(label or '').strip().upper().replace('-', '_').replace(' ', '_')
    if not s:
        return None
    if 'ROW' in s or s in ('WATER', 'DYNAMIC', 'SLIDES'):            # Concept2: rower, dynamic, slides, on-water
        return 'rowing'
    if 'RUN' in s or s in ('TREADMILL', 'TRAIL', 'TRACK'):
        return 'running'
    if 'CYCL' in s or 'BIK' in s or 'RIDE' in s or 'SPIN' in s:
        return 'cycling'
    if 'SWIM' in s:
        return 'swimming'
    if s in ('SKIERG', 'SKI_ERG', 'CROSS_COUNTRY_SKIING', 'XC_SKIING', 'SKATE_SKIING', 'ROLLERSKI', 'SNOW', 'PADDLE', 'WALKING', 'HIKING',
             'NORDICSKI', 'NORDIC_SKI', 'BACKCOUNTRYSKI', 'WALK', 'HIKE'):   # last five: Intervals.icu type names
        return 'other_timed'
    return None
