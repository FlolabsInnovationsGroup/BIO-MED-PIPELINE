"""Which workout does a video belong to? The rules, without a database (owner 2026-12-26).

What decides, strongest first (owner 2026-12-27: "dont make the video recordings based on the time, make them based on seconds"):
1. The label: the video's file name carries the same label as exactly one workout of that day.
2. The gaps: the seconds between the videos of a day are the seconds between its workouts (same_gaps). A watch that is hours off keeps
   its gaps, so neither clock has to be right. Three or more videos laid that way show how far the clocks are apart, and that places the
   other videos of the day too (by_shift), as a suggestion. A video with no workout there stays without one.
3. The clock: the video was filmed while exactly one workout was being recorded, unless something above shows that the clocks disagree.
4. The order that day, when there are as many videos as workouts, and the day itself: suggestions, never a match. The upload day is weaker still.
What the watch recorded during the clip (standing still, or moving) can only stop an automatic match, never make one.
Everything uncertain waits for a person. No score is given: nothing here was tested on enough real videos to have one.
"""
from __future__ import annotations

import datetime as dt

from . import activity_label

RULES_VERSION = 'atlas-video-pairing/4'       # 4: two buttons up to 40 s apart, the clock difference of the day for the rest, workouts of another day
GAP_S = 20                        # the phone and the watch are not started equally far apart each time: this much to both sides of their usual difference
TRIAL_S = 120                     # one recording per trial: a workout this much longer than the clip is a whole session, whose start says nothing
ALIKE_S = 30                      # gaps can agree by chance, so the lengths must agree as well
TWO_S = 10                        # with only two recordings the gap must agree this closely
MOST_PAIRS = 400                  # more combinations than this in one day: the gaps say nothing, and trying them all takes too long
SLACK_S = 60                      # phone and watch clocks, and pressing two buttons, are not exactly together
COARSE_S = 60                     # a start corrected by hand is often known to the minute only: the real one lies up to this much later
MOVING_MS, STILL_MS = 1.0, 0.5    # m/s: slower than a walk, and standing
MOST_OFF_S = 5 * 60               # a clock difference known from another day of this athlete: what is further from it is not looked at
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


def _fits(v, w) -> bool:
    """Clip and workout can be one trial, by their lengths and by what both say about themselves."""
    return bool(v['recorded_utc'] and w['start_utc'] and v['duration_s'] and w['length_s'] and abs(w['length_s'] - v['duration_s']) <= TRIAL_S
                and not {w['id'], *w.get('members', ())} & set(v['rejected']) and not _doubts(v, w | {'movement': None}))


def same_gaps(videos: list[dict], workouts: list[dict], known: float | None = None) -> dict:
    """One shift of the clock that lays two or more videos of a day on workouts. -> {video: {workout, n, sure}}, empty when two answers are equally good.
    videos: as in decide, with id and confirmed (the workout a person chose, or None). A person's choice fixes the shift.
    sure: no other shift lays two videos on workouts (trials at even gaps fit one place further as well), the lengths agree, every video or
    every workout is accounted for, and the clocks do not point elsewhere (three or more recordings may overrule them).
    known: how far the watch was from the phone on another day (seconds): only shifts near it are tried."""
    def look(which, wide):
        diff = {}
        for v in videos:
            for w in workouts:
                own = v.get('confirmed')
                if _fits(v, w) and (own is None or own in {w['id'], *w.get('members', ())}):
                    s = clip_starts(v)
                    diff[v['id'], w['id']] = (_t(w['start_utc']) - s[min(which, len(s) - 1)]).total_seconds() + (COARSE_S / 2 if coarse(w) else 0)
        if known is not None:
            diff = {k: d for k, d in diff.items() if abs(d - known) <= MOST_OFF_S}
        if len(diff) > MOST_PAIRS:
            return {}
        fixed = {k for k in diff if next(v for v in videos if v['id'] == k[0]).get('confirmed')}
        found = set()
        for at in ([diff[k] for k in fixed] or [d + GAP_S * wide for d in diff.values()]):
            got, used = {}, set()
            for (v, w), d in sorted(diff.items(), key=lambda x: (x[0] not in fixed, abs(x[1] - at))):
                if abs(d - at) <= GAP_S + (COARSE_S / 2 if coarse(by_id[w]) else 0) and v not in got and w not in used:
                    got[v] = w
                    used.add(w)
            found.add(frozenset(got.items()))
        most = max(map(len, found), default=0)
        best = [f for f in found if len(f) == most]
        if most < (3 if wide else 2) or len(best) != 1:                      # two that agree only roughly are chance
            return {}
        top, length = best[0], {v['id']: v['duration_s'] for v in videos}
        rival = any(len(f - top) > 1 for f in found)
        every = most == len({v for v, _ in diff}) == len(videos) or most == len(trials)
        clock = any(inside(by_v[v], by_id[w]) != 'yes' and any(inside(by_v[v], x) == 'yes' for x in workouts if x['id'] != w) for v, w in top)
        apart = [diff[k] for k in top]
        fine = bool(fixed) or not wide and every and not rival and (most > 2 or not clock and max(apart) - min(apart) <= TWO_S)
        alike = {v: abs(length[v] - by_id[w]['length_s']) <= ALIKE_S and not coarse(by_id[w]) for v, w in top}
        return {v: {'workout': w, 'n': most, 'sure': fine and (alike[v] if fixed else all(alike.values()))} for v, w in top}
    by_id, by_v = {w['id']: w for w in workouts}, {v['id']: v for v in videos}
    longest = max((v['duration_s'] or 0 for v in videos), default=0)
    trials = [w for w in workouts if not w['length_s'] or w['length_s'] <= longest + TRIAL_S]
    def both(wide):                                                  # a file's time can be its start or its end: the same for all, and it may not matter
        first, second = look(0, wide), look(1, wide)
        return first if first == second or not second else second if not first else {}
    # from one recording to both sides; then with the usual difference between two of them, which lays more on workouts, by chance too, and is never sure
    narrow, wide = both(False), both(True)
    return wide if len(wide) > len(narrow) else narrow


def shift_of(gaps: dict, videos: list[dict], workouts: list[dict]) -> float | None:
    """How far the watch is from the phone, in seconds, by the videos that same_gaps laid on workouts. None with fewer than three."""
    at, by_v = {w['id']: w for w in workouts}, {v['id']: v for v in videos}
    got = sorted((_t(at[g['workout']]['start_utc']) - clip_starts(by_v[k])[0]).total_seconds() for k, g in gaps.items())
    return (got[len(got) // 2] + got[(len(got) - 1) // 2]) / 2 if len(got) >= 3 else None


def by_shift(gaps: dict, videos: list[dict], workouts: list[dict]) -> dict:
    """The other videos of the day, once three or more show how far the clocks are apart: the workout that began about when this video did by that clock.
    Only a pair that is the nearest for both, and only a suggestion. -> gaps with these added"""
    shift = shift_of(gaps, videos, workouts)
    if shift is None:
        return gaps
    used, off = {g['workout'] for g in gaps.values()}, {}
    for v in videos:
        for w in workouts:
            if v['id'] not in gaps and not v.get('confirmed') and w['id'] not in used and _fits(v, w):
                d = min(abs((_t(w['start_utc']) - s).total_seconds() - shift) for s in clip_starts(v))
                if d <= slack_s(w) + GAP_S:
                    off[v['id'], w['id']] = d
    out = dict(gaps)
    for (v, w), d in off.items():
        if all(d < x for k, x in off.items() if k != (v, w) and (k[0] == v or k[1] == w)):
            out[v] = {'workout': w, 'n': len(gaps), 'sure': False, 'later': True}
    return out


def arrange(videos: list[dict], near) -> dict:
    """Every video of an athlete at once. near(video): the workouts around its day. -> {video: answer of decide}, without those a person confirmed."""
    out, days, shifts = {}, {}, {}
    for v in videos:
        days.setdefault(v['day'], []).append(v)
    around = {v['id']: near(v) for v in videos}
    every_of = {d: list({w['id']: w for v in group for w in around[v['id']]}.values()) for d, group in days.items()}
    same_of = {d: [w for w in every_of[d] if any(v['day'] and w['local_date'] == _day_for(v, w) for v in group)] for d, group in days.items()}
    gaps_of = {d: same_gaps(group, same_of[d]) for d, group in days.items()}
    for d, gaps in gaps_of.items():
        if gaps and all(g['sure'] for g in gaps.values()) and (s := shift_of(gaps, days[d], every_of[d])) is not None:
            shifts[d] = s
    first = {d: _day(group, around, every_of[d], same_of[d], gaps_of[d]) for d, group in days.items()}
    for d, group in days.items():
        if gaps_of[d] or any(a['status'] == MATCHED for a in first[d].values()):
            out |= first[d]
            continue
        # a watch that is hours off can be on another day, but so can the same routine: that is only suggested, and never with a workout that has its video
        taken = {a['workout'] for k in days if k != d for a in first[k].values() if a['status'] == MATCHED} | {v['confirmed'] for v in videos if v.get('confirmed') and v['day'] != d}
        free = [w for w in every_of[d] if not taken & {w['id'], *w.get('members', ())}]
        nearest = min(shifts, key=lambda k: abs(dt.date.fromisoformat(k) - dt.date.fromisoformat(d)), default=None) if d else None
        gaps = {k: g | {'sure': False} for k, g in same_gaps(group, free, shifts.get(nearest)).items()}
        out |= _day(group, around, every_of[d], same_of[d], gaps) if gaps else first[d]
    return out


def _day(group, around, every, same_day, gaps) -> dict:
    """arrange for the videos of one day."""
    dates = {w['local_date'] for w in every if w['id'] in {g['workout'] for g in gaps.values()}}
    gaps = by_shift(gaps, group, [w for w in every if w['local_date'] in dates])
    at = {w['id']: w for w in every}
    own = {v['id']: next((w for w in every if v.get('confirmed') in {w['id'], *w.get('members', ())}), None) for v in group}
    off = any(own[v['id']] and v['recorded_utc'] and inside(v, own[v['id']]) == 'no' or gaps.get(v['id'], {}).get('sure') and inside(v, at[gaps[v['id']]['workout']]) == 'no' for v in group)
    got = {v['id']: decide(v, around[v['id']], gaps.get(v['id']), off) for v in group if not v.get('confirmed')}
    firm = {w['id'] for w in own.values() if w} | {a['workout'] for a in got.values() if a['status'] == MATCHED and a['by'] != 'clock'}
    for v in group:                                              # one recording per trial: a second clip of a short workout is asked about
        a = got.get(v['id'])
        if a and a['status'] == MATCHED and a['by'] == 'clock' and a['workout'] in firm and _fits(v, at[a['workout']]):
            got[v['id']] = a | {'status': PENDING, 'reasons': [*a['reasons'], 'Another video belongs to this workout already.']}
    taken = {w['id'] for w in own.values() if w} | {a['workout'] for a in got.values() if a['status'] == MATCHED}
    open_v = sorted((v for v in group if v['id'] in got and got[v['id']]['by'] in ('day', 'gaps') and got[v['id']]['status'] != MATCHED and v['recorded_utc']), key=lambda v: _t(v['recorded_utc']))
    open_w = sorted((w for w in same_day if w['id'] not in taken and w['start_utc']), key=lambda w: _t(w['start_utc']))
    if len(open_v) == len(open_w) > 1 and all(_fits(v, w) for v, w in zip(open_v, open_w)):
        for n, (v, w) in enumerate(zip(open_v, open_w), 1):
            a = got[v['id']]
            if a['by'] == 'gaps' and a['workout'] == w['id']:
                continue                                            # the gaps say the same
            got[v['id']] = a | {'status': PENDING, 'workout': w['id'], 'by': 'order', 'options': [w['id'], *(x for x in a['options'] if x != w['id'])],
                                'reasons': [f'Number {n} of the {len(open_v)} videos and of the {len(open_w)} workouts of that day that are left.']}
    return got


def guess(videos: list[dict], answers: dict, workouts: list[dict], was: dict) -> dict:
    """The likeliest workout of videos the rules leave open -> {video: workout}. was: {video: earlier guess}, kept while it is still possible.
    Only where the evidence points at one workout. A day with several equal workouts, a label that says something else, or only the day of
    the upload is no evidence: such a video stays without a workout. A short recording of one trial gets one video."""
    at, out = {w['id']: w for w in workouts}, {}
    firm = {a['workout'] for a in answers.values() if a['status'] == MATCHED} | {v['confirmed'] for v in videos if v.get('confirmed')}
    taken = {w['id'] for w in workouts if firm & {w['id'], *w.get('members', ())}}
    left = [v for v in videos if v['id'] in answers and answers[v['id']]['status'] in (PENDING, AMBIGUOUS) and answers[v['id']]['by'] != 'upload_day']
    single = lambda v: answers[v['id']]['status'] == PENDING  # noqa: E731
    for v in sorted(left, key=lambda v: (v['id'] not in was, not single(v), v['recorded_utc'] or v['day'] or '')):
        a = answers[v['id']]
        can = [x for x in a['options'][:1] if single(v)] or a['options']
        can = [x for x in can if x in at and not (x in taken and _fits(v, at[x])) and not _doubts(v, at[x] | {'movement': None})]
        if was.get(v['id']) in can:
            pick = was[v['id']]
        elif len(can) == 1 or can and a['by'] in ('clock', 'gaps'):          # these list the likeliest first
            pick = can[0]
        else:
            continue
        out[v['id']] = pick
        taken.add(pick)
    return out


def decide(v: dict, workouts: list[dict], gaps: dict | None = None, clocks_off: bool = False) -> dict:
    """v: recorded_utc, stamp, duration_s, day, day_from ('video' | 'name' | 'upload'), uploaded_utc, label, shows, rejected (ids).
    workouts: id, start_utc, length_s, local_date, utc_offset_min, sport, label, movement (during this clip).
    gaps: this video in same_gaps. clocks_off: another video of the day shows that the phone and the watch do not have the same time.
    -> {status, workout, by: 'label' | 'gaps' | 'clock' | 'order' | 'day' | 'upload_day' | None, options: [ids], reasons: [text]}"""
    def answer(status, by, options, reasons):
        return {'status': status, 'workout': options[0]['id'] if len(options) == 1 and status != UNMATCHED else None, 'by': by,
                'options': [w['id'] for w in options], 'reasons': reasons, 'rules': RULES_VERSION}
    left = []
    for w in workouts:
        if {w['id'], *w.get('members', ())} & set(v['rejected']):         # also when another source of it leads now
            continue
        if v['uploaded_utc'] and w['start_utc'] and _t(w['start_utc']) > _t(v['uploaded_utc']) and not gaps:
            continue                                                 # filmed before the workout began
        if v['duration_s'] and w['length_s'] and v['duration_s'] > w['length_s'] + 2 * SLACK_S:
            continue
        left.append(w)
    reasons = []
    named = [w for w in left if same_label(v, w) and v['day'] and w['local_date'] == _day_for(v, w)]
    if len(named) == 1 and v['day_from'] != 'upload' and not _doubts(v, named[0] | {'movement': None}):
        return answer(MATCHED, 'label', named, ['The video and this workout have the same label on the same day.'])
    by_gaps = [w for w in left if gaps and w['id'] == gaps['workout']]
    if by_gaps and (gaps['sure'] or clocks_off or inside(v, by_gaps[0]) != 'yes'):      # otherwise the clock says the same, and more firmly
        w = by_gaps[0]
        doubts = _doubts(v, w | {'movement': None})
        say = f'The seconds between {gaps["n"]} videos of that day are the same as between their workouts.'
        if gaps.get('later'):
            say = f'{gaps["n"]} other videos of that day show how far the clocks of the phone and the watch are apart. By that, this workout began when the video did.'
        if v['day'] and w['local_date'] != _day_for(v, w):
            say += ' The watch has another date than the phone.'
        other = [x for x in left if x is not w and v['recorded_utc'] and inside(v, x) == 'yes'] if inside(v, w) == 'no' else []
        if other and not gaps['sure']:
            return answer(AMBIGUOUS, 'gaps', [w, *other], [say, 'The time in the video file points to another workout.'])
        return answer(MATCHED if gaps['sure'] and not doubts else PENDING, 'gaps', [w], [say, *doubts])
    if v['recorded_utc'] and clocks_off:
        reasons.append('The phone and the watch do not have the same time, so the time in the video file is not used.')
    elif v['recorded_utc']:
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
        return answer(PENDING, 'label', named, [*reasons, 'The video and this workout have the same label on the same day.', *doubts])
    if len(same_day) == 1:
        return answer(PENDING, by, same_day, [*reasons, 'It is the only workout of that day.', *_doubts(v, same_day[0])])
    return answer(AMBIGUOUS, by, same_day, [*reasons, f'There are {len(same_day)} workouts that day.'])


def _day_for(v, w) -> str:
    """The video's day where this workout took place, when the video has a clock time; otherwise the day it states."""
    at = v['recorded_utc'] or (v['uploaded_utc'] if v['day_from'] == 'upload' else None)
    if at and w['utc_offset_min'] is not None:
        return (_t(at) + dt.timedelta(minutes=w['utc_offset_min'])).date().isoformat()
    return v['day']
