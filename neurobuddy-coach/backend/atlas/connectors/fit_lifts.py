"""The weight and reps inside a strength workout's FIT file -> a session for lifts.py (owner 2027-01-01: "on polar and any other
tracking app, they write down the weight and reps for their workouts").

Read from the FIT profile's `set` message (global number 225): set_type (active or rest), repetitions, weight in kg, and the
exercise as category + category_subtype (Garmin FIT SDK 21.225.0). Used for every FIT file that reaches the Atlas: COROS, Wahoo,
Dropbox and files added by hand. Whether COROS and Wahoo write this message into their strength files is NOT confirmed (no
official document found, no real file seen), so a workout without it is reported as such and nothing is made up.
- Rest is left out. Zero or missing reps, or no weight, is a set that was not recorded: shown as not read, never filed as 0.
- A category without a subtype ("squat") can be a leg press as well as a back squat, so it keeps a name of its own.
- A person always compares the result with their workout first (`check`), also where typed text is filed by itself.
"""
from __future__ import annotations

import datetime as dt
import io
from zoneinfo import ZoneInfo

from . import lift_text

NO_WEIGHTS = ('the file of this weight training workout holds no exercise with its weight, so nothing went into P04. '
              'Type the lifts in the description of an Intervals.icu activity instead, for example: Squat 100 kg x 5')

# names of the FIT profile for a lift P04 knows by a shorter name
SAME = {'weighted_back_squats': 'back squat', 'barbell_hip_thrust_with_bench': 'hip thrust'}


def _first(v):
    """category and category_subtype can hold several values; the first is the exercise that was done."""
    return next((x for x in v if x is not None), None) if isinstance(v, (list, tuple)) else v


def _name(category, subtype, titles: dict) -> str | None:
    from fitdecode.profile import FIELD_TYPES
    category, subtype = _first(category), _first(subtype)
    if category is None or category in ('unknown', 65534):
        return None
    if subtype is not None and subtype != 0xFFFF:
        table = FIELD_TYPES.get(f'{category}_exercise_name')
        known = table.enum.get(subtype) if table and isinstance(subtype, int) else None
        name = known or titles.get((category, subtype))
        if name:
            name = SAME.get(name, name)
            return str(name).replace('_', ' ')
    return f'{category} type not given'.replace('_', ' ') if isinstance(category, str) else None


def sessions(data: bytes, tz: ZoneInfo, *, device: str, item_id: str | None = None, name: str | None = None, synthetic=False) -> list[dict]:
    """-> [] when the file is no weight training, else one session for Lifts.take. `empty`: weight training without usable weights."""
    import fitdecode
    rows, titles, head, offset = [], {}, None, None
    with_sets = ('set', 'exercise_title', 'session', 'activity')
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.WARN) as fr:
            for f in fr:
                if not isinstance(f, fitdecode.FitDataMessage) or f.name not in with_sets:
                    continue
                g = lambda k: f.get_value(k, fallback=None)  # noqa: E731, B023
                if f.name == 'set':
                    rows.append({k: g(k) for k in ('set_type', 'repetitions', 'weight', 'category', 'category_subtype')})
                elif f.name == 'exercise_title':
                    titles[(_first(g('exercise_category')), _first(g('exercise_name')))] = g('wkt_step_name')
                elif f.name == 'session' and (head is None or g('sub_sport') == 'strength_training'):
                    head = {k: g(k) for k in ('sport', 'sub_sport', 'start_time')}
                elif f.name == 'activity':
                    ts, lt = g('timestamp'), g('local_timestamp')
                    if isinstance(ts, dt.datetime) and isinstance(lt, (dt.datetime, int)):
                        lt = lt if isinstance(lt, dt.datetime) else dt.datetime(1989, 12, 31) + dt.timedelta(seconds=lt)
                        offset = lt.replace(tzinfo=None) - ts.replace(tzinfo=None)
    except fitdecode.FitError:
        return []                                                # read_fit has reported the unreadable file
    if not head or not isinstance(head['start_time'], dt.datetime):
        return []
    start = head['start_time'].replace(tzinfo=dt.timezone.utc)
    local = (start + offset) if offset is not None else start.astimezone(tz)
    by_name: dict[str, list] = {}
    for r in rows:
        if r['set_type'] in ('rest', 0):
            continue
        ex = _name(r['category'], r['category_subtype'], titles)
        # a set without an exercise can never be compared: no weight, so that it is listed as not read
        by_name.setdefault(ex or 'Exercise without a name', []).append({'kg': r['weight'] if ex else None, 'reps': r['repetitions'] if r['repetitions'] is not None else 0})
    strength = {'exercises': [{'name': k, 'sets': v} for k, v in by_name.items()]}
    usable = lift_text.read_sets(strength) is not None
    lifting = head['sub_sport'] == 'strength_training' or (head['sport'] == 'training' and head['sub_sport'] in (None, 'generic'))
    if not usable and not lifting:
        return []
    return [{'id': item_id or f'fit-{start.isoformat()}', 'date': local.date().isoformat(), 'name': name or 'Weight training', 'text': '',
             'strength': strength, 'loose': False, 'device': device, 'synthetic': bool(synthetic), 'check': True, 'empty': not usable}]
