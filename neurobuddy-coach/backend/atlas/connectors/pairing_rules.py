"""Which workout does a video belong to? The rules, without a database (owner 2026-12-26).

What decides, strongest first:
1. The clock: the video was filmed while exactly one workout was being recorded.
2. The label: the video's file name carries the same label as exactly one workout of that day.
3. The day: one workout that day is a suggestion, never a match. The upload day is weaker still.
What the watch recorded during the clip (standing still, or moving) can only stop an automatic match, never make one.
Everything uncertain waits for a person. No score is given: nothing here was tested on enough real videos to have one.
"""
from __future__ import annotations

import datetime as dt

from . import activity_label

RULES_VERSION = 'atlas-video-pairing/2'
SLACK_S = 60                      # phone and watch clocks, and pressing two buttons, are not exactly together
COARSE_S = 60                     # a start corrected by hand is often known to the minute only: the real one lies up to this much later
MOVING_MS, STILL_MS = 1.0, 0.5    # m/s: slower than a walk, and standing
NEEDS_MOVING = ('running', 'cycling')
MATCHED, PENDING, AMBIGUOUS, UNMATCHED = 'matched', 'pending', 'ambiguous', 'unmatched'
SPORT_NAME = {'strength': 'weight training', 'other_timed': 'another sport'}


def _t(x) -> dt.datetime:
    return dt.datetime.fromisoformat(x)


def clip_starts(v: dict) -> list[dt.datetime]:
    """The moments the clip can have started: one, or two when the file's time may be its end."""
    at = _t(v['recorded_utc'])
    return [at] if v['stamp'] == 'start' or not v['duration_s'] else [at, at - dt.timedelta(seconds=v['duration_s'])]


def coarse(w: dict) -> bool:
    """The workout starts on a whole minute, as one typed by hand does."""
    return bool(w['start_utc']) and _t(w['start_utc']).second == 0


def slack_s(w: dict) -> float:
    return SLACK_S + (COARSE_S if coarse(w) else 0)


def window_ms(v: dict, w: dict) -> tuple[float, float] | None:
    """The part of the workout in which the clip lies, in ms after the workout's start (wider when the start is uncertain)."""
    if not v['recorded_utc'] or not w['start_utc']:
        return None
    off = [(s - _t(w['start_utc'])).total_seconds() * 1000 for s in clip_starts(v)]
    return min(off), max(off) + (v['duration_s'] or 0) * 1000


def inside(v, w) -> str:
    if not w['start_utc'] or not w['length_s']:
        return 'unknown'
    a, b, d = _t(w['start_utc']), _t(w['start_utc']) + dt.timedelta(seconds=w['length_s']), dt.timedelta(seconds=v['duration_s'] or 0)
    slack = dt.timedelta(seconds=SLACK_S)
    late = dt.timedelta(seconds=slack_s(w))
    hits = [a - slack <= s and s + d <= b + late for s in clip_starts(v)]
    return 'yes' if all(hits) else 'maybe' if any(hits) else 'no'


def overlap_s(v, w) -> float:
    """Seconds of the clip inside the workout by the clocks alone; below zero is the distance between them."""
    lo, hi = window_ms(v, w)
    return (min(hi, w['length_s'] * 1000) - max(lo, 0)) / 1000


def same_label(v, w) -> bool:
    return activity_label.complete(v['label']) and activity_label.complete(w['label']) and activity_label.key(v['label']) == activity_label.key(w['label'])


def other_label(v, w) -> bool:
    return activity_label.complete(v['label']) and activity_label.complete(w['label']) and not same_label(v, w)


def movement(speed: list[float], cadence: list[float]) -> str:
    """What the watch recorded during the clip: 'moving', 'still' or 'no_data'."""
    if (speed and max(speed) >= MOVING_MS) or (not speed and cadence and max(cadence) > 0):
        return 'moving'
    if len(speed) >= 3 and max(speed) < STILL_MS and not any(c > 0 for c in cadence):
        return 'still'
    return 'no_data'


def _doubts(v, w) -> list[str]:
    out = []
    if other_label(v, w):
        out.append(f'The video is named "{activity_label.text(v["label"])}" but the workout is labelled "{activity_label.text(w["label"])}".')
    if w['label'] and w['label']['status'] == 'several':
        out.append('This workout carries more than one label, so the trial is not clear.')
    if v['shows'] and w['sport'] and v['shows'] != w['sport']:
        out.append(f'The file name says {SPORT_NAME.get(v["shows"], v["shows"])}, the watch says {SPORT_NAME.get(w["sport"], w["sport"])}.')
    cat = (w['label'] or {}).get('category')
    if cat and w['sport'] and w['sport'] != 'other_timed' and (cat == 'lift') != (w['sport'] == 'strength'):
        out.append(f'The label says {activity_label.WORDS[cat]}, but the watch recorded {SPORT_NAME.get(w["sport"], w["sport"])}.')
    if w['sport'] in NEEDS_MOVING and w.get('movement') == 'still':
        out.append('The watch shows no movement while the video was filmed.')
    return out


def decide(v: dict, workouts: list[dict]) -> dict:
    """v: recorded_utc, stamp, duration_s, day, day_from ('video' | 'name' | 'upload'), uploaded_utc, label, shows, rejected (ids).
    workouts: id, start_utc, length_s, local_date, utc_offset_min, sport, label, movement (during this clip).
    -> {status, workout, by: 'clock' | 'label' | 'day' | 'upload_day' | None, options: [ids], reasons: [text]}"""
    def answer(status, by, options, reasons):
        return {'status': status, 'workout': options[0]['id'] if len(options) == 1 and status != UNMATCHED else None, 'by': by,
                'options': [w['id'] for w in options], 'reasons': reasons, 'rules': RULES_VERSION}
    left = []
    for w in workouts:
        if {w['id'], *w.get('members', ())} & set(v['rejected']):         # also when another source of it leads now
            continue
        if v['uploaded_utc'] and w['start_utc'] and _t(w['start_utc']) > _t(v['uploaded_utc']):
            continue                                                 # filmed before the workout began
        if v['duration_s'] and w['length_s'] and v['duration_s'] > w['length_s'] + 2 * SLACK_S:
            continue
        left.append(w)
    reasons = []
    if v['recorded_utc']:
        fit = {w['id']: inside(v, w) for w in left}
        sure, maybe = [w for w in left if fit[w['id']] == 'yes'], [w for w in left if fit[w['id']] == 'maybe']
        both = sorted(sure + maybe, key=lambda w: -overlap_s(v, w))         # the likeliest is offered first
        if len(sure) == 1 and not maybe:
            doubts = _doubts(v, sure[0])
            return answer(PENDING if doubts else MATCHED, 'clock', sure, ['Filmed while this workout was being recorded.', *doubts])
        if both:
            named = [w for w in sure if same_label(v, w)]
            if len(named) == 1 and not _doubts(v, named[0]):
                return answer(MATCHED, 'clock', named, ['Filmed while more than one workout was being recorded; the file name has the label of this one.'])
            if len(both) == 1:
                return answer(PENDING, 'clock', both, ['Filmed at the very start or end of this workout, so the time alone does not settle it.', *_doubts(v, both[0])])
            return answer(AMBIGUOUS, 'clock', both, ['More than one workout was being recorded when this was filmed.'])
        reasons.append('The time in the video file is outside every workout. An edited or forwarded copy often carries the time it was saved.')
    same_day = [w for w in left if v['day'] and w['local_date'] == _day_for(v, w)]
    by = 'upload_day' if v['day_from'] == 'upload' else 'day'
    if v['day_from'] == 'upload':
        reasons.append('The video does not say when it was filmed, so only the day it arrived is known.')
    elif v['day_from'] == 'name':
        reasons.append('The day comes from the file name.')
    if not same_day:
        return answer(UNMATCHED, None, [], [*reasons, 'No workout of that day is here yet. It is tried again whenever a workout arrives.'])
    named = [w for w in same_day if same_label(v, w)]
    if len(named) == 1:
        doubts = _doubts(v, named[0])
        sure = v['day_from'] == 'name' and not v['recorded_utc'] and not doubts
        return answer(MATCHED if sure else PENDING, 'label', named, [*reasons, 'The video and this workout have the same label on the same day.', *doubts])
    if len(same_day) == 1:
        return answer(PENDING, by, same_day, [*reasons, 'It is the only workout of that day.', *_doubts(v, same_day[0])])
    return answer(AMBIGUOUS, by, same_day, [*reasons, f'There are {len(same_day)} workouts that day.'])


def _day_for(v, w) -> str:
    """The video's day where this workout took place, when the video has a clock time; otherwise the day it states."""
    at = v['recorded_utc'] or (v['uploaded_utc'] if v['day_from'] == 'upload' else None)
    if at and w['utc_offset_min'] is not None:
        return (_t(at) + dt.timedelta(minutes=w['utc_offset_min'])).date().isoformat()
    return v['day']
