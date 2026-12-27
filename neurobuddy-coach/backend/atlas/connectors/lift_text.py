"""Lifts typed as text -> sets (owner 2026-12-23: "it should take the weight and reps from the description of the activity").

An athlete adds a weight training activity (in Intervals.icu) and types what they lifted in its description:
    Squat 100 kg x 5, Bench 80 kg x 8
    Deadlift 3x5 @ 140kg RPE 8
    Bench press
    Set 1: 80 kg x 8
This module only reads; lifts.py keeps the result until a person has compared it with the text.

How a set is read (nothing else is read, nothing is guessed):
- weight x reps:               100 kg x 5 · 100 kg 5 reps · 100x5 (no unit: only when the first number is 20 or more) · 5 x 100 kg
- sets x reps, then weight:    3x5 @ 100 kg · 3 sets of 5 at 100 kg · 3x5x100 kg · 100 kg 3x5
- weight x reps x sets:        100 kg x 5 x 3 (the usual way to write 3 sets of 5 with 100 kg)
- several sets, one weight:    100 kg x 5, 5, 3 · 100 kg x 5/5/3
- body mass exercises:         pull-ups 3x8 · pull-ups +10 kg x 5 (the ADDED weight, as P04 Strength stores it)
- effort of the set:           RPE 8 · @8 after the reps · RIR 2 (= RPE 8); below RPE 6 it is not kept (P04's scale is 6 to 10)
- warm-up sets are listed but left out.
A weight without a unit is never assumed to be kg or lb: `needs_unit` is set and the person says which.
A piece of text with numbers that does not fit (8-10 reps, 80 %, 3x30 s, 5 km, a plan for next week) goes to `unread`,
so it is shown as not read instead of being filed wrongly.
Exercise names: a known name (squat, bench, RDL ...) becomes the P04 exercise. Any other name is kept as typed
("other_incline_bench"): a variation is a different lift and must not be compared with the main one.
"""
from __future__ import annotations

import re

from ..strength import EX

LB_KG = 0.45359237                  # exact, international avoirdupois pound
MAX_SETS, MAX_KG, MAX_REPS = 50, 600, 100     # the limits of the P04 strength adapter
MIN_BARE = 20                       # "100x5" without a unit is weight x reps only from here (an empty bar is 20 kg)

ALIASES = {
    'back_squat': 'squat|back squat|bb squat|low bar squat|high bar squat|bs',
    'front_squat': 'front squat|fs',
    'deadlift': 'deadlift|dead lift|dl|conventional deadlift',
    'trap_bar_deadlift': 'trap bar deadlift|hex bar deadlift|trap bar dl|trap bar',
    'romanian_deadlift': 'romanian deadlift|rdl',
    'hip_thrust': 'hip thrust|hip thruster',
    'bench_press': 'bench|bench press|flat bench|flat bench press|bp',
    'overhead_press': 'overhead press|ohp|military press|strict press|shoulder press',
    'push_press': 'push press',
    'bent_over_row': 'bent over row|barbell row|bent row|bb row',
    'bulgarian_split_squat': 'bulgarian split squat|bulgarian|bss|bulgarians',
    'leg_press': 'leg press',
    'pull_up': 'pull up|pullup|weighted pull up',
    'chin_up': 'chin up|chinup|weighted chin up',
    'dip': 'dip|weighted dip|parallel bar dip',
    'power_clean': 'power clean', 'hang_clean': 'hang clean',
    'clean_and_jerk': 'clean and jerk|c and j|clean jerk', 'snatch': 'snatch',
}
KNOWN = {a: k for k, v in ALIASES.items() for a in v.split('|')}
KNOWN |= {k.replace('_', ' '): k for k in EX}

N = r'(\d{1,4}(?:\.\d{1,2})?)'
I = r'(\d{1,3})'
U = r'(kilograms?|kilos?|kgs?|pounds?|lbs?|#)(?![a-wyz])'
X = r'\s*[x×*]\s*'
SETS = r'\s*sets?\s*(?:of|x|×)?\s*'
REPS = r'(?:\s*(?:reps?|repetitions?|r)(?![a-z]))'
LIST = r'(\d{1,3}(?:\s*/\s*\d{1,3})+)'
AT = r'\s*(?:@|at|with|w/)\s*'

# In this order: the first that fits the start of the text wins. s = sets, r = reps, w = weight, u = unit, l = reps per set.
FORMS = [(re.compile(p), g) for p, g in [
    (rf'{I}{X}{I}{REPS}?{X}{N}\s*{U}', 'srwu'),                                   # 3x5x100 kg
    (rf'{N}\s*{U}\s*(?:for|x|×)?\s*{I}(?:{SETS}){I}{REPS}?', 'wusr'),             # 100 kg 3 sets of 5
    (rf'{N}\s*{U}(?:\s+for)?\s+{I}{X}{I}{REPS}?', 'wusr'),                        # 100 kg 3x5
    (rf'{N}\s*{U}{X}{I}{REPS}?(?:{X}|\s*(?:for|,)?\s*){I}(?:{SETS})', 'wurs'),    # 100 kg x 5 for 3 sets
    (rf'{N}\s*{U}\s*{I}{REPS}\s*,?\s*(?:x|for)?\s*{I}(?:{SETS})', 'wurs'),          # 100 kg 5 reps 3 sets
    (rf'{N}\s*{U}{X}{I}{REPS}?{X}{I}', 'wurs'),                                   # 100 kg x 5 x 3
    (rf'{N}\s*{U}(?:{X}|\s*(?:for|:|,)?\s*){LIST}{REPS}?', 'wul'),                # 100 kg x 5/5/3
    (rf'{N}\s*{U}(?:{X}|\s+for\s+){I}{REPS}?', 'wur'),                            # 100 kg x 5
    (rf'{N}\s*{U}\s*[,:–-]?\s*{I}{REPS}', 'wur'),                                      # 100 kg 5 reps
    (rf'{I}(?:{X}|{SETS}){I}{REPS}?(?:{AT}|\s+|\s*,\s*){N}\s*{U}', 'srwu'),       # 3x5 @ 100 kg, 3 sets of 5 100 kg
    (rf'{I}(?:{X}|{SETS}){I}{REPS}?{AT}{N}(?!\s*{U})', 'srw'),                    # 3x5 @ 100
    (rf'{LIST}{REPS}?{AT}{N}\s*{U}', 'lwu'),                                      # 5/5/3 @ 100 kg
    (rf'{I}{REPS}(?:{AT}|\s*(?:of|x)?\s*){N}\s*{U}', 'rwu'),                      # 5 reps at 100 kg
    (rf'{I}(?:{X}|\s*@\s*){N}\s*{U}', 'rwu'),                                     # 5 x 100 kg, 5 @ 100 kg
    (rf'{N}{X}{LIST}{REPS}?', 'wl'),                                              # 100x5/5/3
    (rf'{N}{X}{I}{X}{I}', 'wrs'),                                                 # 100x5x3
    (rf'{I}(?:{X}|{SETS}){I}{REPS}?', 'ab'),                                      # 100x5 or (body mass) 3x8
    (rf'{N}\s*{U}', 'wu'),                                                        # 100 kg
    (rf'{I}{REPS}', 'r'),                                                         # body mass: 8 reps
]]
RPE = re.compile(rf'\s*[,(@]?\s*(?:@\s*)?(?:(rpe|rir)\s*:?\s*@?\s*(\d{{1,2}}(?:\.5)?)|@\s*(\d(?:\.5)?|10)(?!\s*(?:\d|\.\d|{U})))\s*(?:rpe\b)?\)?')
STOP = re.compile(r'\s*(?:%|[-–]\s*\d|(?:km|mi|miles?|m|cm|min|mins|minutes?|s|sec|secs|seconds?|h|hr|bpm|w|watts?|kcal|cal)(?![a-z]))|^[\d.]')
PLAN = re.compile(r'\b(next|goal|target|plan|planned|tomorrow|aim|previous|last (?:time|week)|max is|should)\b')
WARM = re.compile(r'\bwarm(?:\s|-)?\s?ups?\b|\bwu\b|\bwarmup\b')
BW = re.compile(r'(?:\bbw\b|\bbody\s?-?(?:weight|mass)\b)\s*(?=\+|x|×|\*|\d|$)')
FILL = re.compile(r'\b(then|and|did|today|my|the|working|work|top|heavy|light|sets?|barbell|bb|also|finished with|started with|of|i|at|with|for|on)\b')
NOT_A_LIFT = re.compile(r'\b(?:weight|volume|tonnage|total|hr|heart rate|avg|average|kcal|calories|rest|duration|load|rpe|rir|1rm|e1rm|max)\b')
LABEL = re.compile(r'^\s*(?:(?:day|week|session|workout|set|exercise)\s*\d{1,2}\s*(?:[:.)\-]|(?=[a-z]))|[a-d]?\d{1,2}[.)]\s+|[a-d]\d\s*[:.)]?\s+|[-•*·>]+\s*)', re.I)


def exercise(name: str) -> str | None:
    """The typed name -> a P04 exercise id, or other_<name>; None when there is no name in it."""
    n = re.sub(r'\((?:barbell|bb)\)', ' ', str(name or '').lower()).replace('&', ' and ')
    n = re.sub(r"[^a-z0-9]+", ' ', re.sub(r"['’]", '', n)).strip()
    for cand in (n, ' '.join(FILL.sub(' ', n).split())):
        for c in (cand, re.sub(r's$', '', cand), re.sub(r'e?s\b', '', cand) if cand not in KNOWN else cand):
            if c in KNOWN:
                return KNOWN[c]
    n = ' '.join(w for w in FILL.sub(' ', n).split())
    if len(re.sub(r'[^a-z]', '', n)) < 2:
        return None
    return ('other_' + n.replace(' ', '_'))[:40].rstrip('_')


def label(ex: str) -> str:
    return EX[ex]['label'] if ex in EX else ex.removeprefix('other_').replace('_', ' ').capitalize()


def _decimal_commas(t: str) -> str:
    """82,5 kg -> 82.5 kg, but '100 kg x 5,5,5' stays a list of reps."""
    def f(m):
        after_x = re.search(r'[x×*/,]\s*$', t[:m.start()])
        return m.group(0) if after_x and float(m.group(1)) < MIN_BARE else f'{m.group(1)}.{m.group(2)}'
    return re.sub(rf'(?<![\d.])(\d{{1,3}}),(5|25|75|50|0)(?=\s*{U})', f, t)


def _set(t: str, body: bool, bw: bool = False):
    """One set expression at the start of t -> (sets [{w, u, reps}], length read), or None."""
    for rx, g in FORMS:
        m = rx.match(t)
        if not m or (g == 'r' and not body):
            continue
        v = dict(zip(g, m.groups()))
        if g == 'ab':
            a, b = int(v['a']), int(v['b'])
            if body and a <= 12:
                v = {'s': a, 'r': b, 'w': 0, 'u': 'kg'}
            elif a >= MIN_BARE and not re.match(rf'{I}{SETS}\d', t):
                v = {'w': a, 'r': b}
            else:
                return None                      # 3x5 without a weight
        elif g == 'r':
            v |= {'w': 0, 'u': 'kg'}
        elif g in ('wrs', 'wl') and float(v['w']) < MIN_BARE:
            return None
        if STOP.match(t[m.end():]):
            return None
        reps = [int(x) for x in re.findall(r'\d+', v['l'])] if v.get('l') else [int(v['r']) if v.get('r') else None] * int(v.get('s') or 1)
        w = float(v['w'])
        if g == 'rwu' and w < MIN_BARE <= reps[0]:
            return None                          # 100 x 5 kg: the unit is on the wrong number
        if not reps or len(reps) > MAX_SETS or any(r is not None and not 1 <= r <= MAX_REPS for r in reps):
            return None
        u = v.get('u')
        return [{'w': w, 'u': None if u is None else 'lb' if u[0] in 'lp#' else 'kg', 'reps': r} for r in reps], m.end()
    m = re.match(rf'{I}(?![\d.])', t) if bw and body else None        # bw x 8
    if m and not STOP.match(t[m.end():]) and 1 <= int(m.group(1)) <= MAX_REPS:
        return [{'w': 0.0, 'u': 'kg', 'reps': int(m.group(1))}], m.end()
    return None


def _rpe(t: str):
    m = RPE.match(t)
    if not m or (m.group(1) is None and m.group(3) is None):
        return None, 0
    x = float(m.group(2) or m.group(3))
    x = 10 - x if m.group(1) == 'rir' else x
    return (x if 6 <= x <= 10 else None), m.end()


def read(text: str, unit: str | None = None) -> dict:
    """-> {'lifts': [{'exercise', 'label', 'sets': [{'load_kg', 'reps', 'rpe', 'typed', 'warmup'}]}], 'unread': [text],
    'needs_unit': bool}. unit ('kg' | 'lb') = what the person said a weight without a unit is in."""
    lifts, unread, cur, needs = {}, [], None, False

    def add(ex, sets, rpe, warm):
        nonlocal needs
        for s in sets:
            u = s['u'] or unit
            needs = needs or u is None
            kg = None if u is None else round(s['w'] * (LB_KG if u == 'lb' else 1), 2)
            lifts.setdefault(ex, []).append({'load_kg': kg, 'reps': s['reps'], 'rpe': rpe, 'warmup': warm,
                                             'typed': f'{s["w"]:g}' + (f' {s["u"]}' if s['u'] else '')})

    for line in re.split(r'[\r\n;|]+', str(text or '')[:6000]):
        cur_line_named, last, warm_line = False, None, False
        for seg in re.split(r',(?!\d)|(?<=\d),(?=\s*\d)', _decimal_commas(line)):
            raw, t = seg.strip(), LABEL.sub('', seg.strip().lower())
            if not re.search(r'\d', t):
                if WARM.search(t):
                    warm_line = True
                    t = WARM.sub(' ', t)
                ex = exercise(t)
                if ex and not PLAN.search(t) and (ex in EX or (not cur_line_named and len(t.split()) <= 4)):
                    cur, cur_line_named, last = ex, True, None          # a heading: the sets follow
                elif ex and not cur_line_named:
                    cur = None                                          # a sentence ends the exercise above it
                continue
            if PLAN.search(t) or re.search(r'\bno\b|\bnot\b|\bfailed\b|\bmissed\b', t):
                unread.append(raw)
                cur = cur if cur_line_named else None
                continue
            if last and re.fullmatch(rf'\d{{1,3}}{REPS}?', t.strip()):       # "100 kg x 5, 5, 3"
                r = int(re.match(r'\d+', t).group(0))
                if 1 <= r <= MAX_REPS:
                    add(cur, [{**last[0], 'reps': r}], None, last[1])
                    continue
            # one piece can hold several exercises: "Squat 100 kg x 5 Bench 80 kg x 8"
            found, bad, pos = [], False, 0
            while re.search(r'\d', t[pos:]):
                m = re.search(r'\+\s*\d|\d', t[pos:])
                name, start = t[pos:pos + m.start()], pos + m.start()
                warm = warm_line or bool(WARM.search(name))
                name = WARM.sub(' ', name)
                bw = BW.search(name + (t[start] if start < len(t) else ''))
                name = re.sub(r'\bbw\b|\bbody\s?-?(?:weight|mass)\b', ' ', name)
                name = re.sub(r'\bpb\b|\bpr\b', ' ', name)
                ex = exercise(re.sub(r'[@:x×*(-]+\s*$', '', name.strip())) or (found[-1][0] if found else cur)
                if NOT_A_LIFT.search(name):
                    bad = True                      # "weight 80 kg", "total volume 5400 kg"
                    break
                kind = EX.get(ex, {}).get('kind')
                body = kind == 'bodymass'
                plus = re.match(r'\+\s*', t[start:])
                at = start + (plus.end() if plus else 0)
                if body:                        # dips 3x10 +20 kg: the added weight after the reps
                    t = t[:at] + re.sub(rf'^({I}{X}{I}{REPS}?)\s*\+\s*(?=\d)', r'\1 @ ', t[at:])
                got = _set(t[at:], body, bool(bw))
                if ex is None or not got or ((plus or bw) and not body):
                    bad = True
                    break
                sets, n = got
                if (bw and not plus and any(s['w'] for s in sets)) or any((s['w'] < .5 and not body) or s['w'] * (LB_KG if s['u'] == 'lb' else 1) > MAX_KG for s in sets):
                    bad = True
                    break
                rpe, k = _rpe(t[at + n:])
                pos = at + n + k
                tail = WARM.match(t[pos:].strip(' ()')) if not re.search(r'\d', t[pos:]) else None
                if STOP.match(t[pos:]):
                    bad = True
                    break
                found.append((ex, sets, rpe, warm or bool(tail)))
                if tail:
                    pos += re.search(WARM, t[pos:]).end()
            if bad:
                unread.append(raw)                 # the whole piece: half a line read is worse than none
                last = None
                continue
            for ex, sets, rpe, warm in found:
                add(ex, sets, rpe, warm)
                cur, cur_line_named, last = ex, True, (sets[-1], warm)
    out = [{'exercise': ex, 'label': label(ex), 'sets': s[:MAX_SETS]} for ex, s in lifts.items()]
    return {'lifts': out, 'unread': unread, 'needs_unit': needs}


def read_sets(strength) -> dict | None:
    """The sets Intervals.icu keeps itself since 18 Dec 2026 (the Hevy link and its strength API), when an activity has
    them: strength = {'exercises': [{'name', 'implements', 'sets': [{'kg', 'reps', ...}]}]}, kg per implement (two
    dumbbells: implements 2), so the load is kg x implements. The field was seen only in other developers' public code
    (2026-12-23), not on a real account: anything unexpected is left out, and a person checks the result like typed text."""
    rows = strength.get('exercises') if isinstance(strength, dict) else None
    lifts, unread = {}, []
    num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None   # noqa: E731
    for x in rows if isinstance(rows, list) else []:
        name = str(x.get('name') or '').strip() if isinstance(x, dict) else ''
        ex = exercise(name)
        if not ex:
            continue
        body, imp = EX.get(ex, {}).get('kind') == 'bodymass', int(num(x.get('implements')) or 1)
        for s in x.get('sets') if isinstance(x.get('sets'), list) else []:
            if not isinstance(s, dict):
                continue
            kg, reps = num(s.get('kg')), num(s.get('reps'))
            kg = 0.0 if kg is None and body and reps else kg
            if kg is None or not (0 if body else .5) <= kg * imp <= MAX_KG or (reps is not None and not (1 <= reps <= MAX_REPS and reps == int(reps))):
                unread.append(f'{name}: a set without a usable weight and reps')
                continue
            rpe = num(s.get('rpe'))
            warm = bool(s.get('warmup')) or str(s.get('type') or '').lower().replace('_', '').replace('-', '') == 'warmup'
            lifts.setdefault(ex, []).append({'load_kg': round(kg * imp, 2), 'reps': int(reps) if reps else None,
                                             'rpe': rpe if rpe is not None and 6 <= rpe <= 10 else None, 'warmup': warm,
                                             'typed': f'{imp} x {kg:g} kg' if imp > 1 else f'{kg:g} kg'})
    if not lifts:
        return None
    return {'lifts': [{'exercise': ex, 'label': label(ex), 'sets': s[:MAX_SETS]} for ex, s in lifts.items()],
            'unread': sorted(set(unread)), 'needs_unit': False}


def set_line(sets: list[dict]) -> str:
    """'3 x 5 x 100 kg' style line a person can compare with what was typed: one entry per run of equal sets."""
    runs = []
    for s in sets:
        k = (s['load_kg'], s['typed'], s['reps'], s['rpe'], s['warmup'])
        if runs and runs[-1][0] == k:
            runs[-1][1] += 1
        else:
            runs.append([k, 1])
    out = []
    for (kg, typed, reps, rpe, warm), n in runs:
        w = f'{typed} (kg or lb?)' if kg is None else f'{kg:g} kg' + (f' (typed {typed})' if typed.endswith('lb') or ' x ' in typed else '')
        out.append(f'{n} set{"s" if n > 1 else ""} of {f"{reps} rep" + ("s" if reps != 1 else "") if reps else "(no reps typed)"} with {w}'
                   + (f', RPE {rpe:g}' if rpe is not None else '') + (' (warm-up, left out)' if warm else ''))
    return '; '.join(out)


def named(title: str | None) -> str | None:
    """The known lift a title names ("Back Squat", "OHP"), or None. A bare "Row" can be the rowing machine, so it is not one."""
    ex = exercise(title or '')
    return ex if ex in ALIASES or ex in EX else None


def lift_of(title: str | None, notes: str | None, typed: str | None = None) -> str | None:
    """What was lifted, for a workout whose type does not say (Garmin's "Cardio"): the known lift that the label, the title or the sets
    in the notes name; 'several' for more than one; None when no known lift is there, so a plain cardio session never becomes one."""
    one = named(typed) or named(title)
    if one:
        return one
    got = {y['exercise'] for y in read(notes)['lifts'] if y['exercise'] in ALIASES or y['exercise'] in EX} if (notes or '').strip() else set()
    return None if not got else got.pop() if len(got) == 1 else 'several'
