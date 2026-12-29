"""Shared sport-form engine (owner 2026-12-11): one movement analysis for P03 (training) and P11 (competition).

P03 Biomechanical uses it for lifting, cycling and swimming form in TRAINING (running form stays the P03 gait engine,
gait.py). P11 Competition uses the same functions for its event videos. Nothing here is duplicated in either pipeline,
so a training video and a competition video of the same movement are measured the same way.

Pose tracking: MediaPipe Pose through the P03 gait engine (2D, one side camera, uncalibrated).
- running: the P03 gait values (cadence, contact time at 50+ fps, knee flexion, trunk lean, vertical oscillation);
- cycling: knee flexion at the bottom and top of the pedal stroke (5th / 95th percentile over the clip). Bike fits use
  about 25-35 deg measured STATICALLY (Bini, Hume & Croft, Sports Med 2011;41:463-476); a pedalling 2D value is a
  different measure, so it is compared with the athlete's own videos, never judged against that range;
- lifting: deepest knee and hip flexion and the largest trunk lean (98th percentile, robust to single-frame errors);
- swimming: stroke rate only (arm cycles per minute) from the wrist moving round the shoulder, above-water side view.
  Land-trained pose models lose the limbs under water (Einfalt et al. 2018; Giulietti et al. 2023,
  SwimmerNET, Sensors 23:2364, needed a swimming-specific model), so no swimming joint angles are reported. Stroke rate x distance per stroke = speed
  (Craig & Pendergast 1979).
- all: arms, trunk and legs, each measured from the frames in which it was seen (body_motion.py). They also stay when the values above cannot be
  measured, for example because the ankles are out of the picture.
"""
from __future__ import annotations

import numpy as np

from . import body_motion, gait, pose_looks
from .adapter_base import AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig

SPORTS = ('running', 'cycling', 'weightlifting', 'swimming')     # sports with a movement model
SWIM_PERIOD_S = (0.8, 3.0)      # 20-75 arm cycles per minute covers sprint to distance swimming in all four strokes
RUN_KEYS = ('cadence_spm', 'contact_time_ms', 'knee_flex_peak_deg', 'trunk_lean_deg', 'vertical_osc_pct_leg')
CYCLE_BDC = (25.0, 35.0)   # STATIC bike-fit range (Bini et al. 2011); dynamic video angles run some degrees higher

VIDEO_METRICS = {
    'running': [
        MetricConfig('vid.run_cadence_spm', 'Running cadence (video)', 'steps/min'),
        MetricConfig('vid.run_contact_time_ms', 'Ground contact time (video)', 'ms'),
        MetricConfig('vid.run_knee_flex_peak_deg', 'Peak knee flexion in contact (video)', 'deg'),
        MetricConfig('vid.run_trunk_lean_deg', 'Trunk forward lean, running (video)', 'deg', pct_meaningful=False),
        MetricConfig('vid.run_vertical_osc_pct_leg', 'Vertical oscillation (video)', '% leg length')],
    'cycling': [
        MetricConfig('vid.cyc_knee_bdc_deg', 'Knee flexion at the bottom of the pedal stroke (video)', 'deg', pct_meaningful=False),
        MetricConfig('vid.cyc_knee_tdc_deg', 'Knee flexion at the top of the pedal stroke (video)', 'deg', pct_meaningful=False)],
    'weightlifting': [
        MetricConfig('vid.lift_knee_max_deg', 'Deepest knee flexion (video)', 'deg', pct_meaningful=False),
        MetricConfig('vid.lift_hip_max_deg', 'Deepest hip flexion (video)', 'deg', pct_meaningful=False),
        MetricConfig('vid.lift_trunk_max_deg', 'Largest trunk lean (video)', 'deg', pct_meaningful=False)],
    'swimming': [MetricConfig('vid.swim_stroke_rate_cpm', 'Stroke rate (video)', 'cycles/min')],
}
KIND_BY_METRIC.update({m.metric_id: 'video-derived' for ms in VIDEO_METRICS.values() for m in ms})
for _s in SPORTS:
    VIDEO_METRICS[_s] += body_motion.metrics(_s)

# Swimming with the coach's typed distance and time (owner 2026-12-11): speed = distance / time, and distance per stroke
# cycle = speed / stroke frequency (Craig & Pendergast 1979: v = SR x SL). Video-derived stroke rate, speed and stroke
# length agree with sensor values within coach-set bounds (Musson & Kramer 2021, S Afr J Sports Med 33(1)).
SWIM_TYPED_METRICS = [
    MetricConfig('swim.speed_ms', 'Average swim speed (typed distance / time)', 'm/s'),
    MetricConfig('swim.dist_per_cycle_m', 'Distance per stroke cycle (speed / stroke rate)', 'm'),
]
KIND_BY_METRIC.update({'swim.speed_ms': 'measured-derived', 'swim.dist_per_cycle_m': 'measured-derived'})


def angles_from_track(track: dict, sport: str) -> tuple[dict, list[str]]:
    """Cycling and lifting angles from a pose track (P03 cleaning: gaps, resampling, low-pass)."""
    t, seg, _, vis = gait._clean(track, feet=False)
    side = 'left' if vis['left_knee'] + vis['left_hip'] >= vis['right_knee'] + vis['right_hip'] else 'right'
    far = 'right' if side == 'left' else 'left'
    if np.isnan(seg[f'{side}_knee']).all():                 # only the other side was followed
        side, far = far, side
    one = bool(np.isnan(seg[f'{far}_knee']).all())
    face = seg['nose'][:, 0] - (seg['left_ear'][:, 0] + seg['right_ear'][:, 0]) / 2
    if not np.isfinite(face).any():                         # nose or ears hidden: the toes point forward, and a knee only bends forward
        face = seg[f'{side}_foot_index'][:, 0] - seg[f'{side}_heel'][:, 0]
    if not np.isfinite(face).any():
        face = seg[f'{side}_knee'][:, 0] - (seg[f'{side}_hip'][:, 0] + seg[f'{side}_ankle'][:, 0]) / 2
    d = 1 if np.nanmedian(face) >= 0 else -1
    js = gait.joint_series(seg, d)
    knee = js[f'knee_{side}']
    knee = knee[np.isfinite(knee)]
    if len(knee) < 30:
        raise AdapterInputError('The joints were not tracked long enough (side view, whole body in frame).')
    notes = [f'Angles from the {side} side only: the other side was not followed without interruption. The trunk is taken from that shoulder and '
             'hip, so trunk and hip angles can differ by a few degrees from a clip in which both sides were followed.' if one else
             f'Angles from the {side} side (the side nearer the camera).']
    if sport == 'cycling':
        return {'vid.cyc_knee_bdc_deg': float(np.percentile(knee, 5)), 'vid.cyc_knee_tdc_deg': float(np.percentile(knee, 95))}, notes
    hip = js[f'hip_{side}']
    trunk = np.abs(js['trunk'])
    return {'vid.lift_knee_max_deg': float(np.percentile(knee, 98)), 'vid.lift_hip_max_deg': float(np.nanpercentile(hip, 98)),
            'vid.lift_trunk_max_deg': float(np.nanpercentile(trunk, 98))}, notes


# An arm that is seen seldom is enough when it comes back into view in many cycles ('cycles', counted from where it was seen, not from the length of the clip), these repeat clearly
# and it is seen again in the same part of the next cycle ('again', a part of the time it is seen). Set on two real films from the side under water (docs/VIDEO_PAIRING.md, Real footage); arms seen at uneven times reached 0.61
SWIM_SELDOM = {'coverage': 0.2, 'cycles': 8, 'r': 0.6, 'again': 0.65}


def swim_stroke(track: dict) -> tuple[dict, list[str], dict]:
    """Stroke rate from the wrist moving round the shoulder (horizontal wrist-shoulder offset), per side.
    Only frames where shoulder and wrist are both visible are used; gaps up to 0.6 s (the arm under water) are bridged,
    longer gaps are not. The period is the autocorrelation peak between 0.8 and 3.0 s; a shorter lag that is nearly as
    strong wins (so two cycles are never read as one). Refused when the arm is tracked in under 35 % of the frames
    (under water it is often seen in one part of the stroke only: 20 % is enough when it is the same part in many cycles, SWIM_SELDOM), fewer than 3 cycles are in the clip, or the rhythm is unclear (autocorrelation below 0.4)."""
    t = np.asarray(track['t'], float)
    fps = float(track['fps'])
    if len(t) < 2:
        raise AdapterInputError('The clip is too short.')
    tu = t[0] + np.arange(int(round((t[-1] - t[0]) * fps)) + 1) / fps
    best = None
    for side in ('left', 'right'):
        sh, wr = track['xy'].get(f'{side}_shoulder'), track['xy'].get(f'{side}_wrist')
        if sh is None or wr is None:
            continue
        ok = (np.isfinite(sh).all(axis=1) & np.isfinite(wr).all(axis=1)
              & (track['vis'][f'{side}_shoulder'] >= gait.VIS_OK) & (track['vis'][f'{side}_wrist'] >= gait.VIS_OK))
        coverage = float(ok.mean())
        if ok.sum() < 10:
            continue
        sig = np.interp(tu, t[ok], (wr[ok, 0] - sh[ok, 0]))
        okt = np.interp(tu, t, ok.astype(float)) > 0.5
        gap = max(1, int(round(0.6 * fps)))
        run, start = 0, 0
        for i, g in enumerate(~okt):
            if g:
                start = i if run == 0 else start
                run += 1
            if (not g or i == len(tu) - 1) and run:
                if run > gap:
                    sig[start:start + run] = np.nan
                run = 0
        sig = sig - np.nanmean(sig)
        lags = range(int(SWIM_PERIOD_S[0] * fps), int(SWIM_PERIOD_S[1] * fps) + 1)
        r, both = {}, {}
        for L in lags:
            a, b = sig[:-L], sig[L:]
            m = np.isfinite(a) & np.isfinite(b)
            both[L] = float(m.sum() / max(1, np.isfinite(b).sum()))
            if m.sum() >= max(20, int(fps)) and np.std(a[m]) > 0 and np.std(b[m]) > 0:
                r[L] = float(np.corrcoef(a[m], b[m])[0, 1])
        if coverage < 0.35:                    # seen seldom: only a time after which it is seen again in the same part of the stroke
            r = {L: v for L, v in r.items() if both[L] >= SWIM_SELDOM['again']}
        if not r:
            continue
        # local maxima only; the shortest strong one is the period. Seen seldom, the end of the allowed range is no peak
        edge = 2 if coverage < 0.35 else -2
        peaks = [L for L in r if r[L] >= r.get(L - 1, edge) and r[L] >= r.get(L + 1, edge)]
        if not peaks:
            continue
        top = max(r[L] for L in peaks)
        if top <= 0:                           # nothing repeats at all
            continue
        strong = [L for L in peaks if r[L] >= 0.85 * top]
        if coverage < 0.35:                    # a piece of a pull also looks like the piece just after it: the time after which most of it is seen again
            strong = [L for L in strong if both[L] >= 0.9 * max(both[q] for q in strong)]
        L = min(strong)
        frac = 0.0
        if L - 1 in r and L + 1 in r:          # parabolic interpolation between frames
            den = r[L - 1] - 2 * r[L] + r[L + 1]
            frac = 0.5 * (r[L - 1] - r[L + 1]) / den if den < 0 else 0.0
        cand = {'side': side, 'coverage': coverage, 'r': r[L], 'period_s': (L + max(-0.5, min(0.5, frac))) / fps,
                'cycles_in_clip': float((tu[-1] - tu[0]) * fps / L), 'cycles_seen': 1 + int((np.diff(t[ok]) > 0.2 * L / fps).sum()), 'seen': (t[ok], wr[ok, 0] - sh[ok, 0])}
        cand['well'] = coverage >= 0.35 and cand['cycles_in_clip'] >= 3 and cand['r'] >= 0.4
        if best is None or (cand['well'], cand['r']) > (best['well'], best['r']):      # an arm that is seen well comes before one that is seen seldom
            best = cand
    if best is None:
        raise AdapterInputError('The arm was not tracked (shoulder and wrist must be visible, side view), or nothing in its movement repeats.')
    many = min(best['cycles_seen'], best['cycles_in_clip']) >= SWIM_SELDOM['cycles'] and best['r'] >= SWIM_SELDOM['r']
    if best['coverage'] < (SWIM_SELDOM['coverage'] if many else 0.35):
        raise AdapterInputError(f'The arm is tracked in only {best["coverage"] * 100:.0f} % of the frames (35 % needed, or '
                                f'{SWIM_SELDOM["coverage"] * 100:.0f} % when {SWIM_SELDOM["cycles"]} or more arm cycles repeat clearly).')
    if best['cycles_in_clip'] < 3:
        raise AdapterInputError('Fewer than 3 arm cycles are in the clip; film at least 3 full strokes.')
    if best['r'] < 0.4:
        raise AdapterInputError(f'The stroke rhythm is unclear (autocorrelation {best["r"]:.2f}, 0.40 needed).')
    rate = 60.0 / best['period_s']
    best['cycle_cv_pct'] = body_motion.even_cycles(*best.pop('seen'), best['period_s'])
    notes = [f'Stroke rate from the {best["side"]} arm: {rate:.1f} cycles/min (one cycle = one full turn of that arm; '
             f'arm tracked in {best["coverage"] * 100:.0f} % of the frames, rhythm autocorrelation {best["r"]:.2f}).',
             'Swimming joint angles are not measured: pose models lose the arm and legs in the water too often.']
    return {'vid.swim_stroke_rate_cpm': rate}, notes, best


def swim_typed(distance_m, time_s, rate_cpm) -> tuple[dict, list[str]]:
    """Speed and distance per stroke cycle from the typed distance and time and the video stroke rate.
    Missing inputs give None for what needs them, never a guess."""
    vals = {'swim.speed_ms': None, 'swim.dist_per_cycle_m': None}
    if not distance_m or not time_s:
        return vals, []
    v = float(distance_m) / float(time_s)
    vals['swim.speed_ms'] = v
    notes = []
    if rate_cpm:
        vals['swim.dist_per_cycle_m'] = v / (float(rate_cpm) / 60.0)
        notes.append(f'Distance per stroke cycle = speed {v:.2f} m/s / stroke rate {rate_cpm:.1f} cycles/min x 60 = '
                     f'{vals["swim.dist_per_cycle_m"]:.2f} m (one cycle = one full turn of one arm, so about two strokes '
                     'in freestyle and backstroke). The speed is the average over the whole swim, push-offs and turns '
                     'included, so it reads a little high against a mid-pool measurement: compare only the same '
                     'distance in the same pool.')
    return vals, notes


def cycling_note(bdc: float) -> str:
    # The 25-35 deg range is for a STATIC measurement; pedalling angles from video differ by several degrees, so this
    # is information for a fitter, never a warning (review 2026-12-11).
    return (f'Knee flexion at the bottom of the stroke, measured while pedalling: {bdc:.0f} deg. Bike fits use '
            f'{CYCLE_BDC[0]:.0f}-{CYCLE_BDC[1]:.0f} deg measured STATICALLY (Bini et al. 2011); a pedalling 2D value is not '
            'the same measure, so only a bike fitter should act on it. Changes against your own earlier videos are compared.')


def movement(track: dict, sport: str, lift: str | None = None) -> tuple[dict, list[str], dict]:
    """The video values of one clip for one sport -> (values, notes, extra detail). Raises AdapterInputError when the
    movement cannot be measured (the caller decides whether that fails the shelf or only skips the video)."""
    if sport not in SPORTS:
        raise AdapterInputError(f'No movement model for {sport} yet.')
    body = body_motion.measure(track, sport, lift)
    if sport == 'swimming':
        vals, notes, info = swim_stroke(track)
        body['values'][body_motion.metric_id('swimming', 'arm_cycle_cv_pct')] = info['cycle_cv_pct']
        return vals | body['values'], notes, {'swim': {k: (round(x, 3) if isinstance(x, float) else x) for k, x in info.items()}, 'body': body}
    try:
        if sport == 'running':
            res = gait.read_run(track, lift)
            vals, notes = {}, [n for n in res['notes'] if n not in body['notes']]
            for k, val in res['values'].items():
                short = k.split('.')[1] if k.count('.') >= 2 else k
                if short in RUN_KEYS and val is not None:
                    vals[f'vid.run_{short}'] = val
        else:
            usable = body_motion.possible(track, sport, lift)
            vals, notes = angles_from_track(usable, sport)
            if gone := body_motion.disagree(vals, usable, lambda one: angles_from_track(one, sport)[0], dict.fromkeys(vals, 'deg')):
                notes.append(body_motion.not_given([m.label for m in VIDEO_METRICS[sport] if m.metric_id in gone]))
                vals = {k: None if k in gone else val for k, val in vals.items()}
            if body_motion.askew(usable):
                vals = dict.fromkeys(vals)
                if body_motion.NOT_SIDE not in body['notes']:
                    notes.append(body_motion.NOT_SIDE)
            if sport == 'cycling' and vals['vid.cyc_knee_bdc_deg'] is not None:
                notes.append(cycling_note(vals['vid.cyc_knee_bdc_deg']))
    except AdapterInputError as exc:
        if not body['any']:
            raise
        vals, notes = {}, [body_motion.partly(exc)]
    return vals | body['values'], notes + body['notes'] + pose_looks.notes(track.get('video')), {'body': body}
