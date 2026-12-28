"""The six exercises the athletes film, and what a good reading of each one needs (owner 2026-12-27: "architecture to fully examine the form of all exercises:
Sprint, Endurance, Back squat, Bench, Overhead Press, and Barbell Row ... understand the body parts of interest ... take inventory on the movements").

For each exercise: its phases, the body parts that matter with the values that describe them (keys of body_motion.py), what a camera from the side can never show,
what the clip has to show, and how far the trunk can lean in it. A frame beyond that lean was read wrongly and is not used.
The report shows this table for every clip, also the parts that could not be read, with the reason.

These are descriptions for a coach. No value here is a target, a limit or a diagnosis: the studies named below do not give one angle that is right for everybody.
Sources, read as abstracts only (the full papers could not be opened from here), so they say which body parts matter, not more:
- Squat: Myer et al., Strength Cond J 2014;36(6):4-27 (head, chest, trunk, hips, knees, shins, feet, descent, depth, ascent).
- Bench and overhead press: Elliott et al., Med Sci Sports Exerc 1989 (pubmed 2779404) and the 2025 link-chain model (PMC12372072): the slow part of the lift
  depends on shoulder and elbow, elbows matter most near the end. The model was checked with bench presses, not with overhead presses.
- Row: Fenwick et al., J Strength Cond Res 2009 (pubmed 19197209): of three rows the bent-over one loaded the lower back most, in 7 men. How still the trunk stays
  is Atlas's own choice of what to show.
- Sprint: the 2025 study of 98 athletes at top speed (PMC11994691): how far the thigh comes to the front and goes behind, and the leg at touchdown.
- Endurance: Folland et al., Med Sci Sports Exerc 2017 (pubmed 28263283): hip movement up and down, knee and shin at landing, trunk lean.
"""
from __future__ import annotations

import re

ARM, TRUNK, THIGH, LEG, FOOT = 'Arm', 'Trunk', 'Thigh', 'Leg', 'Foot'         # the first word of the body parts in body_motion.measure
POINTS = {ARM: 'shoulder, elbow and wrist', TRUNK: 'shoulder and hip', THIGH: 'hip and knee', LEG: 'hip, knee and ankle', FOOT: 'ankle, heel and toes'}

HEAD = ('head and neck position', 'tried and left out: in drawn clips with a still neck the tracker showed 10 to 30 degrees of movement')
_ALL = 'The whole body in the picture for the whole set, from above the head (and above the bar at its highest) down to the shoes. Phone still, at hip height, straight from the side, '
_RUN = [
    ('Arms', 'swing against the legs, front to back', ARM, ('arm_swing_deg', 'arm_back_deg', 'arm_elbow_deg', 'arm_elbow_range_deg', 'arm_rate_cpm', 'arm_swing_cv_pct', 'arm_lr_diff_pct')),
    ('Trunk', 'leans forward a little and stays quiet', TRUNK, ('trunk_forward_deg',)),
    ('Hips and shoulders', 'go up and down with every step', TRUNK, ('hip_bounce_pct', 'shoulder_bounce_pct')),
    ('Thighs', 'come up in front, then push behind the body', THIGH, ('thigh_front_deg', 'thigh_back_deg', 'thigh_range_deg', 'step_rate_spm')),
    ('Knees and shins', 'fold under the body, reach out, then take the landing', LEG, ('knee_swing_deg', 'knee_range_deg')),
    ('Ankles and feet', 'land and push off', FOOT, ('ankle_range_deg',)),
]
_RUN_NOT = [('how much the trunk rocks with each stride', 'tried and left out: in drawn clips with a quiet trunk the tracker showed 4 to 14 degrees, because the shoulder point goes along with the arm'),
            ('how long and how hard the foot is on the ground', 'time on the ground needs 50 frames a second or more with the feet in the picture, force needs a force plate'),
            ('knees falling in, hips dropping, arms crossing the middle', 'a second clip from behind'), HEAD]

FORMS = {
    'sprint': {
        'title': 'Sprint', 'sport': 'running', 'max_lean': 75,
        'phases': ['start and speeding up, trunk leaning forward', 'top speed, trunk nearly upright', 'slowing down'],
        'parts': _RUN, 'not_seen': _RUN_NOT,
        'film': _ALL + 'far enough away that the feet stay in. At least 5 full strides at speed. 60 frames a second or more if the phone can.'},
    'endurance': {
        'title': 'Endurance run', 'sport': 'running', 'max_lean': 60,
        'phases': ['landing', 'push-off', 'both feet in the air', 'leg swinging forward'],
        'parts': [*_RUN, ('Change over the clip', 'the arm swing getting smaller or larger as the athlete tires', ARM, ('arm_change_pct',))], 'not_seen': _RUN_NOT,
        'film': _ALL + 'far enough away that the feet stay in. 15 to 20 s of steady running. A second clip near the end of the run shows how form changes.'},
    'back_squat': {
        'title': 'Back squat', 'sport': 'weightlifting', 'max_lean': 80,
        'phases': ['standing with the bar on the back', 'way down', 'lowest point', 'way up'],
        'parts': [
            ('Hips', 'go back and down, and come up together with the chest', THIGH, ('depth_pct', 'hip_bottom_deg', 'hip_range_deg')),
            ('Knees', 'bend and travel forward', LEG, ('knee_bottom_deg', 'knee_range_deg')),
            ('Trunk', 'leans forward and holds that lean', TRUNK, ('trunk_most_deg', 'trunk_range_deg', 'hips_first_deg')),
            ('Bar', 'rides on the upper back, so the shoulder stands for it', TRUNK, ('shoulder_drift_pct',)),
            ('Shins and ankles', 'the shins lean forward over the feet', FOOT, ('shin_most_deg', 'ankle_range_deg')),
            ('Rhythm', 'the same repetition every time', TRUNK, ('reps', 'rep_down_s', 'rep_turn_s', 'rep_up_s', 'rep_size_cv_pct'))],
        'not_seen': [('knees falling in, hips shifting to one side', 'a second clip from the front or behind'), ('a rounding back', 'the tracker has no points along the spine'),
                     HEAD, ('heels coming off the floor', 'the same trial read 5 to 10 % of the trunk length of heel lift where there was none')],
        'film': _ALL + 'with the plates not covering hips and knees: a little behind the plate is better than in front of it.'},
    'bench_press': {
        'title': 'Bench press', 'sport': 'weightlifting', 'max_lean': None,
        'phases': ['arms straight', 'way down', 'bar at the chest', 'way up, slowest in its first half', 'arms straight again'],
        'parts': [
            ('Elbows', 'bend on the way down, straighten at the top', ARM, ('arm_elbow_max_deg', 'elbow_top_deg', 'arm_elbow_range_deg', 'arm_lr_diff_pct')),
            ('Upper arms', 'open away from the trunk and close again', ARM, ('arm_upper_range_deg',)),
            ('Bar and wrists', 'travel down to the chest and back over the shoulders', ARM, ('arm_hand_travel_pct', 'arm_hand_drift_pct', 'hand_stack_pct')),
            ('Hips on the bench', 'stay down', TRUNK, ('hip_travel_pct',)),
            ('Rhythm', 'the same repetition every time, with or without a stop at the chest', ARM, ('reps', 'rep_down_s', 'rep_turn_s', 'rep_up_s', 'rep_size_cv_pct'))],
        'not_seen': [('how far the elbows flare out, how even the bar is', 'a second clip from behind the head or from the feet'), ('the shoulder blades', 'they are hidden by the bench'), ('feet slipping or lifting', 'look at the video: small foot movements are lost in the tracking')],
        'film': 'The bench straight from the side, so head, hips and feet are all in the picture. Phone still, at the height of the bench. The bar in the picture at its highest. '
                'Nobody and no rack post between phone and athlete.'},
    'overhead_press': {
        'title': 'Overhead press', 'sport': 'weightlifting', 'max_lean': 45,
        'phases': ['bar at the shoulders', 'push past the face', 'arms straight above the head', 'way down'],
        'parts': [
            ('Elbows', 'start bent in front of the bar and end straight', ARM, ('arm_elbow_max_deg', 'elbow_top_deg', 'arm_elbow_range_deg', 'arm_lr_diff_pct')),
            ('Shoulders and upper arms', 'lift the arm from in front of the chest to beside the head', ARM, ('arm_upper_range_deg',)),
            ('Bar and wrists', 'go straight up and end above the shoulders', ARM, ('arm_hand_travel_pct', 'arm_hand_drift_pct', 'hand_stack_pct')),
            ('Trunk', 'stays upright, leaning back as little as possible', TRUNK, ('trunk_back_deg', 'trunk_range_deg')),
            ('Knees and hips', 'stay straight: a bend is a push from the legs', LEG, ('knee_range_deg', 'hip_range_deg')),
            ('Rhythm', 'the same repetition every time', ARM, ('reps', 'rep_up_s', 'rep_turn_s', 'rep_down_s', 'rep_size_cv_pct'))],
        'not_seen': [('one arm finishing before the other, elbows flaring', 'a second clip from the front'), ('the arch of the lower back', 'the tracker has no points along the spine')],
        'film': _ALL + 'with room above the head for straight arms and the bar.'},
    'bent_over_row': {
        'title': 'Barbell row', 'sport': 'weightlifting', 'max_lean': 115,
        'phases': ['bent forward, arms hanging', 'pull to the body', 'bar at the body', 'way down'],
        'parts': [
            ('Trunk', 'holds its bend: standing up with the bar is a different movement', TRUNK, ('trunk_most_deg', 'trunk_range_deg')),
            ('Elbows', 'pull past the trunk', ARM, ('elbow_behind_deg', 'arm_elbow_max_deg', 'arm_elbow_range_deg', 'elbow_top_deg')),
            ('Upper arms', 'go from hanging to behind the body', ARM, ('arm_upper_range_deg',)),
            ('Bar and wrists', 'go up to the body and down again', ARM, ('arm_hand_travel_pct', 'arm_hand_drift_pct')),
            ('Hips and knees', 'stay where they are', LEG, ('hip_travel_pct', 'hip_range_deg', 'knee_range_deg')),
            ('Rhythm', 'the same repetition every time', ARM, ('reps', 'rep_up_s', 'rep_turn_s', 'rep_down_s', 'rep_size_cv_pct'))],
        'not_seen': [('a rounding back', 'the tracker has no points along the spine'), ('one arm pulling more than the other', 'a second clip from the front'), HEAD],
        'film': _ALL + 'with small plates or from a little in front, so the plate does not hide elbow and wrist: a big plate on the near side covers the whole arm.'},
}

def find(sport: str, name: str | None) -> str | None:
    """The exercise of a clip from the name of its condition ('lift_back_squat', 'sprint'). None: another lift, measured without this table."""
    low = re.sub(r'[^a-z0-9]+', '_', (name or '').lower())
    if sport == 'running':
        far = [int(x) for x in re.findall(r'(?:^|_)(\d+)_?m(?:_|$)', low)]
        return 'sprint' if re.search(r'sprint(?!_tri)|dash|hurdle', low) or far and max(far) <= 400 else 'endurance'
    if sport != 'weightlifting' or re.search(r'dumbbell|(^|_)db(_|$)|kettlebell|machine|smith|single|one_arm|one_leg', low):
        return None
    if re.search(r'squat', low):
        return None if re.search(r'front|goblet|split|overhead|jump|hack|pistol|clean|snatch|zercher|bulgarian|sissy', low) else 'back_squat'
    if re.search(r'bench', low):
        return None if re.search(r'incline|decline|row|dip|pull', low) else 'bench_press'
    if re.search(r'overhead_press|(^|_)ohp(_|$)|military_press|(strict|standing|shoulder)_press', low):
        return None if re.search(r'seated', low) else 'overhead_press'
    return 'bent_over_row' if re.search(r'(bent_over|barbell|pendlay)(_barbell)?_row', low) else None


GOES = {'back_squat': 'down', 'bench_press': 'down', 'overhead_press': 'up', 'bent_over_row': 'up'}      # the way the bar goes first in a repetition
TURNS = {'bent_over_row': 'up'}      # the way a repetition goes first, for a lift where picking up and putting down the bar look like the lowest point of one more


def keys(form: str) -> list[str]:
    return [k for _, _, _, ks in FORMS[form]['parts'] for k in ks]
