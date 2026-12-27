"""The label an athlete types on a workout -> its parts (owner 2026-12-26: Training/Competition - Trial # - Endurance/Sprint/Lift).

    Training - Trial 1 - Sprint
    Competition - Trial 2 - Endurance
    Training - Trial 3 - Lift                       (the lifts themselves go on the lines below, lift_text.py)
    Training - Trial 1 - Running - Sprint           (also read: the sport, or the exercise, as an extra part)

It stands on a line of its own: the title of the workout, or a line of its notes. The same label can be the name of a video.
Capitals, spaces and the kind of dash do not matter. This module only reads: nothing is guessed, and a missing part is named.

status: 'complete'    all three parts are there
        'incomplete'  it looks like a label but a part is missing (`missing` says which)
        'several'     different labels on one workout: one recording holds more than one trial, or the title and notes disagree
"""
from __future__ import annotations

import re

PURPOSE = {'training': 'training', 'train': 'training', 'competition': 'competition', 'comp': 'competition'}
CATEGORY = {'sprint': 'sprint', 'sprints': 'sprint', 'sprinting': 'sprint', 'endurance': 'endurance', 'lift': 'lift', 'lifts': 'lift',
            'lifting': 'lift', 'strength': 'lift', 'weights': 'lift', 'weightlifting': 'lift'}
SPORTS = {'run': 'running', 'running': 'running', 'cycling': 'cycling', 'bike': 'cycling', 'ride': 'cycling',
          'swim': 'swimming', 'swimming': 'swimming', 'row': 'rowing', 'rowing': 'rowing'}
# words of a file name that say which sport the video shows
SHOWS = {**SPORTS, 'jog': 'running', 'jogging': 'running', 'cycle': 'cycling', 'biking': 'cycling',
         'squat': 'strength', 'squats': 'strength', 'bench': 'strength', 'deadlift': 'strength', 'deadlifts': 'strength', 'lift': 'strength',
         'lifts': 'strength', 'lifting': 'strength', 'snatch': 'strength', 'clean': 'strength'}
WORDS = {'training': 'Training', 'competition': 'Competition', 'sprint': 'Sprint', 'endurance': 'Endurance', 'lift': 'Lift'}
KEYS = ('purpose', 'trial', 'category')
_START = re.compile(r'^[\W_]*(training|train|competition|comp)\b', re.I)
_TRIAL = re.compile(r'\btrial\s*(?:no\.?|number|nr\.?|#)?\s*[-–—:]?\s*(\d{1,2})\b', re.I)
_SEP = re.compile(r'\s*[-–—|/,:;·]+\s*')


def _line(line: str) -> dict | None:
    line = ' '.join(line.replace('_', ' ').split())[:200]
    start, trial = _START.search(line), _TRIAL.search(line)
    if not start:
        return None
    rest = line[start.end():]
    if trial:
        rest = line[start.end():trial.start()] + ' - ' + line[trial.end():]
    category = sport = exercise = None
    for part in (p.strip(' .#()') for p in _SEP.split(rest)):
        words = part.lower().split()
        if not words:
            continue
        hit = next((CATEGORY[w] for w in words if w in CATEGORY), None)
        if hit and category is None:
            category = hit
            words = [w for w in words if w not in CATEGORY]
            part = ' '.join(words)
        named = next((SPORTS[w] for w in words if w in SPORTS), None)
        if named and sport is None:
            sport = named
        elif part and trial and category and not named and exercise is None:
            exercise = part[:60]
    if not trial and not category:
        return None                                    # "Training in the park" is a title, not a label
    out = {'purpose': PURPOSE[start[1].lower()], 'trial': int(trial[1]) if trial and int(trial[1]) else None, 'category': category,
           'sport': sport, 'exercise': exercise, 'line': line}
    out['missing'] = [k for k in KEYS if not out[k]]
    return out


def read(title: str | None, notes: str | None = None) -> dict | None:
    """The label of a workout from its title and notes, or None when there is none."""
    got = [x for x in map(_line, [title or '', *(notes or '').splitlines()[:60]]) if x]
    full = [x for x in got if not x['missing']]
    if not got:
        return None
    if not full:
        return {**got[0], 'status': 'incomplete'}
    different = list({key(x): x for x in full}.values())
    if len(different) > 1:
        return {**different[0], 'status': 'several', 'lines': [x['line'] for x in different][:10]}
    return {**full[0], 'status': 'complete'}


def from_file_name(name: str) -> dict | None:
    """The label written as the name of a video: "Training - Trial 1 - Sprint.mp4"."""
    stem = re.sub(r'\bsynthetic\b', ' ', re.sub(r'\.[a-z0-9]{2,5}$', '', name, flags=re.I).replace('_', ' '), flags=re.I)
    stem = re.sub(r'\(\d+\)\s*$', '', stem)                                                    # "name (1).mp4": a second copy
    stem = re.sub(r'\d{4}[-. ]?\d{2}[-. ]?\d{2}', ' ', stem)
    return read(stem.strip(' -'))


def shown_sport(name: str) -> str | None:
    """The sport a file name mentions, only when it mentions exactly one."""
    words = re.findall(r'[a-z]+', re.sub(r'\.[a-z0-9]{2,5}$', '', name, flags=re.I).lower())
    got = {SHOWS[w] for w in words if w in SHOWS}
    return got.pop() if len(got) == 1 else None


def key(label: dict) -> tuple:
    return tuple(label[k] for k in KEYS)


def complete(label: dict | None) -> bool:
    return bool(label) and label.get('status') == 'complete'


def text(label: dict | None) -> str | None:
    """The label the way the guide writes it, from the parts that are there."""
    if not label:
        return None
    parts = (WORDS.get(label['purpose']), f'Trial {label["trial"]}' if label['trial'] else None, WORDS.get(label['category']))
    return ' - '.join(p for p in parts if p)
