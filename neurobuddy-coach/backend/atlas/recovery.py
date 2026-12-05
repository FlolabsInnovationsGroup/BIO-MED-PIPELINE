"""P05 Recovery and readiness: sleep, wellness questionnaire, muscle soreness, perceived recovery and the morning heart
check, from typed inputs.

Owner decisions (2026-12-05): typed inputs only, no CSV; at least 2 baseline sessions (unlimited), 1 testing session
per round; saving a testing session starts the comparison. Every part compares a morning with the SAME athlete's
earlier mornings (personal baseline, z score, +-3 SD by default). Nothing here diagnoses a sleep, heart or mood
disorder, and Atlas does not fold the markers into one "readiness score": no composite score has been validated
for that (Saw et al. 2016), so each marker is shown against the athlete's own range.

Each part stores one entry per shelf: {"atlas_entry": "p05.<part>/1", "date", ...typed values..., "synthetic"}.
"""
from __future__ import annotations

import math
from pathlib import Path

from . import render
from .adapter_base import Adapter, AdapterInputError, KIND_BY_METRIC, worst_quality
from .baseline import MetricConfig
from .perf_common import date as _date, num as _num, read_entry, split_files, truthy
from .render import esc, num

FAMILY = 'p05'


def _hhmm(v, label) -> int:
    """'23:10' -> minutes after midnight."""
    s = str(v or '').strip()
    try:
        h, m = s.split(':')[:2]
        h, m = int(h), int(m)
    except ValueError:
        raise AdapterInputError(f'{label} must be a clock time like 23:10; got {s[:10]!r}.') from None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise AdapterInputError(f'{label} must be a clock time like 23:10; got {s[:10]!r}.')
    return h * 60 + m


class _TypedAdapter(Adapter):
    """Shared intake for the P05 typed parts (one entry per shelf, no files to upload)."""
    pipeline_id = 'P05'
    suffixes = ('.json',)
    one_test_per_protocol = True
    part = ''
    noun = 'session'

    def describe_inputs(self, names):
        ok = [n for n in names if n.lower().endswith('.json')]
        return {'ready': bool(ok), 'missing': [] if ok else [f'the {self.noun} (typed in the form)']}

    def title_tag(self, params):
        return str(params.get('protocol', '')).replace('_', ' ')

    def clean(self, e: dict) -> dict:
        raise NotImplementedError

    def values_for(self, e: dict) -> tuple[dict, list[str], str]:
        raise NotImplementedError

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        entry, other = split_files(folder, names)
        if other:
            raise AdapterInputError(f'{self.name} takes no video or other files. Remove it from this shelf.')
        if not entry:
            raise AdapterInputError(self.intake_note)
        doc, fmeta = read_entry(folder / entry, self.part, family=FAMILY)
        e = self.clean(doc)
        vals, notes, quality = self.values_for(e)
        sess = {'session_id': f'{entry}#{e["date"] or 1}', 'date': e['date'], 'quality': quality, 'values': vals,
                'detail': {'entry': e}}
        return {'engine_version': self.engine_version, 'params': params, 'sessions': [sess],
                'source': {'form': fmeta['form'], 'file': entry, 'synthetic': fmeta['synthetic'] or truthy(doc.get('synthetic'))},
                'detail': {'quality': worst_quality([quality])}, 'notes': notes}

    def qc_rows(self, a):
        s = a['source']
        return [('File', s['file']), ('Input form', s['form']), ('Synthetic', 'yes' if s.get('synthetic') else 'no')]

    def trend_metrics(self, metrics):
        # Owner (2026-12-05): a trend graph (baselines + test, personal range, z) for every stat.
        return [m.metric_id for m in metrics]

    def values_html(self, a):
        out = []
        for sess in a['sessions']:
            out.append(f'<h3>{esc(sess.get("date") or "Undated")}</h3>')
            out.append(render.table(['Value', 'Result', 'Context (not a diagnosis)'],
                                    [[esc(m.label), f'{num(sess["values"].get(m.metric_id))} {esc(m.unit)}',
                                      esc(self.CONTEXT.get(m.metric_id, ''))]
                                     for m in self.metrics if sess['values'].get(m.metric_id) is not None]))
        out.append('<div class="card"><strong>Readiness.</strong> ' + esc(READINESS_NOTE) + '</div>')
        return ''.join(out)

    CONTEXT: dict = {}


READINESS_NOTE = ('Atlas shows each marker against this athlete\'s own range instead of one readiness score: no composite '
                  'score is validated, and self-reported wellness responds to training load more consistently than single '
                  'objective markers (Saw, Main & Gastin, Br J Sports Med 2016). Read a flag together with training, travel '
                  'and illness, and talk to the athlete. This is monitoring, not a medical assessment.')


# ------------------------------------------------------------------ sleep
SLEEP_SETTINGS = ('home', 'away', 'altitude')
SLEEP_METRICS = [
    MetricConfig('sleep.total_sleep_h', 'Total sleep time', 'h'),
    MetricConfig('sleep.time_in_bed_h', 'Time in bed', 'h'),
    MetricConfig('sleep.efficiency_pct', 'Sleep efficiency (sleep / time in bed)', '%'),
    MetricConfig('sleep.latency_min', 'Time to fall asleep', 'min'),
    MetricConfig('sleep.awakenings', 'Awakenings', 'count'),
    MetricConfig('sleep.quality_1_5', 'Sleep quality rating (1 poor - 5 excellent)', 'points'),
    MetricConfig('sleep.midpoint_h', 'Sleep midpoint (hours after midnight)', 'h', pct_meaningful=False),
]
KIND_BY_METRIC.update({m.metric_id: 'self-reported' for m in SLEEP_METRICS})
KIND_BY_METRIC.update({'sleep.time_in_bed_h': 'measured-derived', 'sleep.efficiency_pct': 'measured-derived',
                       'sleep.midpoint_h': 'measured-derived'})


class SleepAdapter(_TypedAdapter):
    module_id, name, part, noun = 'sleep', 'Sleep', 'sleep', 'night of sleep'
    engine_version = 'atlas-sleep-typed/1.0.0'
    metrics = SLEEP_METRICS
    entry_form = 'sleep'
    entry_options = {'settings': list(SLEEP_SETTINGS)}
    intake_note = ('Use "+ Enter baseline session" or "+ Enter testing session": bedtime and wake time, and if you know '
                   'them the hours asleep, time to fall asleep, awakenings and a 1-5 quality rating.')
    settings = [{'id': 'protocol', 'label': 'Where the athlete slept (compatibility key)', 'type': 'text', 'default': 'night_home',
                 'help': 'Nights at home are compared with nights at home; travel and altitude nights with their own kind.'}]
    default_params = {'protocol': 'night_home'}
    CONTEXT = {
        'sleep.total_sleep_h': 'Adults: 7-9 h recommended (Hirshkowitz et al., Sleep Health 2015); athletes often need more '
                               '(Walsh et al., Br J Sports Med 2021).',
        'sleep.efficiency_pct': '85 % or more indicates good sleep quality (Ohayon et al., Sleep Health 2017).',
        'sleep.latency_min': '30 min or less indicates good sleep quality (Ohayon et al. 2017).',
        'sleep.awakenings': 'One or fewer awakenings of more than 5 min indicates good quality (Ohayon et al. 2017).',
        'sleep.midpoint_h': 'Regular timing matters as well as duration (Walsh et al. 2021).',
    }
    limitations = [
        'Values are what the athlete or coach entered (from memory or a wearable). Self-reports and consumer wearables '
        'misjudge sleep time and wake time compared with polysomnography; use the same source every night.',
        'Sleep efficiency needs the hours actually asleep; without them only time in bed is known.',
        'The published ranges are population guidance, shown for context. Atlas does not screen for or diagnose sleep '
        'disorders; persistent problems belong with a doctor.',
    ]
    method_html = ('<p class="note">Time in bed = wake time - bedtime (across midnight). Sleep efficiency = hours asleep / '
                   'time in bed x 100. Midpoint = bedtime + half the time in bed, as hours after midnight (negative = '
                   'before midnight). Each night is compared with this athlete\'s earlier nights of the same kind.</p>')

    def clean(self, e):
        bed = _hhmm(e.get('bedtime'), 'Bedtime')
        wake = _hhmm(e.get('wake_time'), 'Wake time')
        tib = (wake - bed) % 1440
        if not 60 <= tib <= 16 * 60:
            raise AdapterInputError(f'Bedtime {e.get("bedtime")} to wake time {e.get("wake_time")} is {tib / 60:.1f} h in bed; '
                                    'expected 1-16 h. Check the times (24-hour clock).')
        out = {'date': _date(e.get('date')), 'bed_min': bed, 'wake_min': wake, 'tib_min': tib,
               'bedtime': e.get('bedtime'), 'wake_time': e.get('wake_time'),
               'sleep_h': _num(e.get('sleep_h'), 'Hours asleep', 0.5, 16),
               'latency_min': _num(e.get('latency_min'), 'Time to fall asleep (min)', 0, 240),
               'awakenings': _num(e.get('awakenings'), 'Awakenings', 0, 50),
               'quality': _num(e.get('quality'), 'Sleep quality (1-5)', 1, 5),
               'setting': str(e.get('setting') or 'home').strip().lower()}
        if out['setting'] not in SLEEP_SETTINGS:
            raise AdapterInputError(f'Where slept must be one of {", ".join(SLEEP_SETTINGS)}.')
        if out['sleep_h'] is not None and out['sleep_h'] * 60 > tib + 1:
            raise AdapterInputError(f'Hours asleep ({out["sleep_h"]:g} h) is more than the time in bed ({tib / 60:.2f} h).')
        if out['awakenings'] is not None and out['awakenings'] != int(out['awakenings']):
            raise AdapterInputError('Awakenings must be a whole number.')
        return out

    def values_for(self, e):
        v = {m.metric_id: None for m in SLEEP_METRICS}
        notes = []
        v['sleep.time_in_bed_h'] = e['tib_min'] / 60
        mid = (e['bed_min'] + e['tib_min'] / 2) % 1440
        v['sleep.midpoint_h'] = (mid - 1440 if mid > 720 else mid) / 60
        if e['sleep_h'] is not None:
            v['sleep.total_sleep_h'] = e['sleep_h']
            v['sleep.efficiency_pct'] = e['sleep_h'] * 60 / e['tib_min'] * 100
        else:
            notes.append('Hours asleep not entered: total sleep time and sleep efficiency are not computed (time in bed is '
                         'not the same as sleep).')
        v['sleep.latency_min'] = e['latency_min']
        v['sleep.awakenings'] = e['awakenings']
        v['sleep.quality_1_5'] = e['quality']
        return v, notes, 'valid'

    def qc_rows(self, a):
        e = a['sessions'][0]['detail']['entry']
        return super().qc_rows(a) + [('Bedtime / wake time', f'{e["bedtime"]} / {e["wake_time"]}'), ('Where slept', e['setting'])]


# ------------------------------------------------------------------ wellness questionnaire
WELLNESS_ITEMS = [   # McLean et al. 2010: 1-5, higher = better
    ('fatigue', 'Fatigue', '1 always tired - 5 very fresh'),
    ('sleep_quality', 'Sleep quality', '1 insomnia - 5 very restful'),
    ('soreness', 'Muscle soreness', '1 very sore - 5 feeling great'),
    ('stress', 'Stress', '1 highly stressed - 5 very relaxed'),
    ('mood', 'Mood', '1 highly annoyed / irritable - 5 very positive'),
]
WELLNESS_METRICS = [MetricConfig('wellness.total', 'Wellness total (5-25, higher = better)', 'points')] + [
    MetricConfig(f'wellness.{k}', f'{label} ({anchors})', 'points') for k, label, anchors in WELLNESS_ITEMS]
KIND_BY_METRIC.update({m.metric_id: 'self-reported' for m in WELLNESS_METRICS})


class WellnessAdapter(_TypedAdapter):
    module_id, name, part, noun = 'wellness', 'Wellness', 'wellness', 'wellness questionnaire'
    engine_version = 'atlas-wellness/1.0.0'
    metrics = WELLNESS_METRICS
    entry_form = 'wellness'
    entry_options = {'items': [{'id': k, 'label': label, 'anchors': anchors} for k, label, anchors in WELLNESS_ITEMS]}
    intake_note = ('Use "+ Enter baseline session" or "+ Enter testing session": five 1-5 ratings (fatigue, sleep quality, '
                   'muscle soreness, stress, mood), answered the same way each morning.')
    settings = [{'id': 'protocol', 'label': 'Questionnaire (compatibility key)', 'type': 'text', 'default': 'mclean_5item',
                 'help': 'Only answers to the same questionnaire are compared.'}]
    default_params = {'protocol': 'mclean_5item'}
    CONTEXT = {'wellness.total': 'Sum of the five items (McLean et al., Int J Sports Physiol Perform 2010). A drop against '
                                 'the athlete\'s own range is the signal, not the number itself.'}
    limitations = [
        'Five single-item ratings: quick and responsive to training load (Saw et al. 2016), but each item is coarse and '
        'depends on honest, consistent answers. Ask at the same time of day, before training, in the same way.',
        'Not a mental-health screen. A low mood or stress score is a reason to talk with the athlete, not a diagnosis.',
    ]
    method_html = ('<p class="note">Five items rated 1-5 with the anchors of McLean et al. (Int J Sports Physiol Perform '
                   '2010;5:367-383), higher = better; total 5-25. Each morning is compared with this athlete\'s earlier '
                   'mornings. Subjective measures reflected acute and chronic training load more consistently than objective '
                   'measures in a systematic review (Saw, Main &amp; Gastin, Br J Sports Med 2016;50:281-291).</p>')

    def clean(self, e):
        out = {'date': _date(e.get('date'))}
        for k, label, _ in WELLNESS_ITEMS:
            x = _num(e.get(k), f'{label} (1-5)', 1, 5, required=True)
            if x != int(x):
                raise AdapterInputError(f'{label} must be a whole number from 1 to 5.')
            out[k] = int(x)
        return out

    def values_for(self, e):
        v = {f'wellness.{k}': float(e[k]) for k, _, _ in WELLNESS_ITEMS}
        v['wellness.total'] = float(sum(e[k] for k, _, _ in WELLNESS_ITEMS))
        low = [label.lower() for k, label, _ in WELLNESS_ITEMS if e[k] <= 2]
        notes = [f'Rated 2 or lower: {", ".join(low)}. Worth a conversation with the athlete.'] if low else []
        return v, notes, 'valid'


# ------------------------------------------------------------------ muscle soreness (0-10 perceived soreness scale)
SORENESS_ITEMS = [   # 0 = not sore at all, 10 = severely sore; higher = MORE sore
    ('overall', 'Overall muscle soreness', True),
    ('lower_body', 'Legs / lower body', False),
    ('upper_body', 'Upper body', False),
]
SORENESS_METRICS = [MetricConfig(f'soreness.{k}', f'{label} (0 not sore - 10 severely sore)', 'points')
                    for k, label, _ in SORENESS_ITEMS]
KIND_BY_METRIC.update({m.metric_id: 'self-reported' for m in SORENESS_METRICS})


def _whole(e, key, label, lo, hi, required=False):
    x = _num(e.get(key), f'{label} ({lo}-{hi})', lo, hi, required=required)
    if x is not None and x != int(x):
        raise AdapterInputError(f'{label} must be a whole number from {lo} to {hi}.')
    return None if x is None else int(x)


class SorenessAdapter(_TypedAdapter):
    module_id, name, part, noun = 'soreness', 'Muscle soreness', 'soreness', 'soreness rating'
    engine_version = 'atlas-soreness/1.0.0'
    metrics = SORENESS_METRICS
    entry_form = 'soreness'
    entry_options = {'items': [{'id': k, 'label': label, 'required': req} for k, label, req in SORENESS_ITEMS],
                     'scale': [0, 10], 'anchors': {'0': 'not sore at all', '10': 'severely sore'}}
    intake_note = ('Use "+ Enter baseline session" or "+ Enter testing session": overall muscle soreness from 0 (not sore '
                   'at all) to 10 (severely sore), and if useful legs and upper body separately.')
    settings = [{'id': 'protocol', 'label': 'Scale (compatibility key)', 'type': 'text', 'default': 'pss_0_10',
                 'help': 'Only ratings on the same scale are compared.'}]
    default_params = {'protocol': 'pss_0_10'}
    CONTEXT = {'soreness.overall': 'Higher = more sore. A rise against the athlete\'s own range is the signal; soreness '
                                   'peaks 24-72 h after unaccustomed or eccentric work (Cheung et al., Sports Med 2003).'}
    limitations = [
        'A single 0-10 rating per area: quick, but coarse and dependent on consistent, honest answers. Ask at the same '
        'time of day, before training, in the same words.',
        'Soreness does not measure the amount of muscle damage (Nosaka, Newton & Sacco, Scand J Med Sci Sports 2002), so a low '
        'rating does not prove full recovery.',
        'Pain that is sharp, one-sided, in a joint, or with swelling is an injury question for a clinician, not a '
        'soreness baseline.',
    ]
    method_html = ('<p class="note">Perceived soreness rated 0 (not sore at all) to 10 (severely sore), the 0-10 '
                   'perceived soreness scale used alongside the Perceived Recovery Status scale (Sikorski et al., J Strength '
                   'Cond Res 2013;27:2079-2085). Higher = more sore, the opposite direction to the wellness items. Each '
                   'morning is compared with this athlete\'s earlier mornings.</p>')

    def clean(self, e):
        out = {'date': _date(e.get('date'))}
        for k, label, req in SORENESS_ITEMS:
            out[k] = _whole(e, k, label, 0, 10, required=req)
        return out

    def values_for(self, e):
        v = {f'soreness.{k}': (None if e[k] is None else float(e[k])) for k, _, _ in SORENESS_ITEMS}
        return v, [], 'valid'


# ------------------------------------------------------------------ perceived recovery (PRS 0-10)
RECOVERY_METRICS = [MetricConfig('recovery.prs', 'Perceived recovery (PRS, 0 very poorly - 10 very well recovered)', 'points')]
KIND_BY_METRIC.update({'recovery.prs': 'self-reported'})
PRS_ANCHORS = {0: 'very poorly recovered / extremely tired', 5: 'adequately recovered',
               10: 'very well recovered / highly energetic'}


class RecoveryAdapter(_TypedAdapter):
    module_id, name, part, noun = 'perceived_recovery', 'Perceived recovery', 'perceived_recovery', 'recovery rating'
    engine_version = 'atlas-prs/1.0.0'
    metrics = RECOVERY_METRICS
    entry_form = 'perceived_recovery'
    entry_options = {'scale': [0, 10], 'anchors': {str(k): v for k, v in PRS_ANCHORS.items()}}
    intake_note = ('Use "+ Enter baseline session" or "+ Enter testing session": one 0-10 rating of how recovered the '
                   'athlete feels (Perceived Recovery Status scale), before training.')
    settings = [{'id': 'protocol', 'label': 'Scale (compatibility key)', 'type': 'text', 'default': 'prs_0_10',
                 'help': 'Only ratings on the same scale are compared.'}]
    default_params = {'protocol': 'prs_0_10'}
    CONTEXT = {'recovery.prs': 'Scale bands (Laurent et al. 2011): 0-2 performance expected to decline, 4-6 similar, '
                               '8-10 expected to improve. Shown for context; the athlete\'s own range is the comparison.'}
    limitations = [
        'One subjective rating. It tracked next-session performance in the development study (Laurent et al. 2011) but '
        'is still a feeling, best read next to sleep, soreness and training load.',
        'Ask before the warm-up, at the same time of day, with the scale and its words in front of the athlete.',
    ]
    method_html = ('<p class="note">Perceived Recovery Status scale, 0 (very poorly recovered / extremely tired), 5 '
                   '(adequately recovered), 10 (very well recovered / highly energetic) (Laurent et al., J Strength Cond '
                   'Res 2011;25:620-628). Higher = better recovered. Each rating is compared with this athlete\'s earlier '
                   'ratings.</p>')

    def clean(self, e):
        return {'date': _date(e.get('date')), 'prs': _whole(e, 'prs', 'Perceived recovery', 0, 10, required=True)}

    def values_for(self, e):
        notes = [f'Rated {e["prs"]}/10: in the 0-2 band of the scale ("very poorly recovered"). Worth a conversation '
                 'with the athlete before hard training.'] if e['prs'] <= 2 else []
        return {'recovery.prs': float(e['prs'])}, notes, 'valid'


# ------------------------------------------------------------------ morning heart check (resting HR, HRV from an app)
POSITIONS = ('supine', 'seated', 'standing')
HEART_METRICS = [
    MetricConfig('heart.resting_hr_bpm', 'Resting heart rate (morning)', 'bpm'),
    MetricConfig('heart.ln_rmssd', 'ln RMSSD (natural log of RMSSD in ms)', 'ln ms', pct_meaningful=False),
    MetricConfig('heart.rmssd_ms', 'RMSSD (heart-rate variability)', 'ms'),
]
KIND_BY_METRIC.update({m.metric_id: 'measured' for m in HEART_METRICS})
KIND_BY_METRIC.update({'heart.ln_rmssd': 'measured-derived'})


class MorningHeartAdapter(_TypedAdapter):
    module_id, name, part, noun = 'morning_hr', 'Morning heart rate and HRV', 'morning_hr', 'morning heart check'
    engine_version = 'atlas-morning-heart/1.0.0'
    metrics = HEART_METRICS
    entry_form = 'morning_hr'
    entry_options = {'positions': list(POSITIONS)}
    intake_note = ('Use "+ Enter baseline session" or "+ Enter testing session": resting heart rate measured on waking, and '
                   'RMSSD from the HRV app if there is one.')
    settings = [{'id': 'protocol', 'label': 'Position on waking (compatibility key)', 'type': 'text', 'default': 'supine_waking',
                 'help': 'Supine, seated and standing values differ, so only the same position is compared.'}]
    default_params = {'protocol': 'supine_waking'}
    CONTEXT = {
        'heart.ln_rmssd': 'The log of RMSSD is the recommended athlete-monitoring value (Plews et al., Sports Med 2013).',
        'heart.resting_hr_bpm': 'A morning value clearly above the athlete\'s usual can follow hard training, poor sleep, '
                                'illness, heat or alcohol (Buchheit, Front Physiol 2014).',
    }
    limitations = [
        'Values come from the athlete\'s device or app as typed. Different devices and apps compute RMSSD differently; '
        'keep the same device, position and time (on waking, after emptying the bladder) every morning.',
        'Single mornings are noisy. Plews et al. (2012, 2013) recommend a 7-day rolling mean of ln RMSSD; enter mornings '
        'regularly so the baseline holds many of them.',
        'For raw RR intervals or ECG files use P01 Physiological / HRV; its trend is linked here.',
        'Not a cardiac assessment. Symptoms such as chest pain, fainting or palpitations need a doctor, not a baseline.',
    ]
    method_html = ('<p class="note">ln RMSSD = natural logarithm of RMSSD (ms), which makes day-to-day changes more '
                   'symmetrical (Plews et al., Sports Med 2013;43:773-781). Resting heart rate and HRV are compared with '
                   'this athlete\'s earlier mornings in the same position (Buchheit, Front Physiol 2014;5:73).</p>')

    def clean(self, e):
        out = {'date': _date(e.get('date')),
               'resting_hr_bpm': _num(e.get('resting_hr_bpm'), 'Resting heart rate (bpm)', 25, 120, required=True),
               'rmssd_ms': _num(e.get('rmssd_ms'), 'RMSSD (ms)', 3, 300),
               'position': str(e.get('position') or 'supine').strip().lower(),
               'device': str(e.get('device') or '').strip()[:60]}
        if out['position'] not in POSITIONS:
            raise AdapterInputError(f'Position must be one of {", ".join(POSITIONS)}.')
        return out

    def values_for(self, e):
        v = {'heart.resting_hr_bpm': e['resting_hr_bpm'], 'heart.rmssd_ms': e['rmssd_ms'],
             'heart.ln_rmssd': math.log(e['rmssd_ms']) if e['rmssd_ms'] else None}
        notes = [] if e['rmssd_ms'] else ['No RMSSD entered: only resting heart rate is compared.']
        return v, notes, 'valid'

    def qc_rows(self, a):
        e = a['sessions'][0]['detail']['entry']
        return super().qc_rows(a) + [('Position', e['position']), ('Device / app', e['device'] or 'not entered')]


SLEEP = SleepAdapter()
WELLNESS = WellnessAdapter()
SORENESS = SorenessAdapter()
RECOVERY = RecoveryAdapter()
MORNING_HEART = MorningHeartAdapter()
ADAPTERS = (SLEEP, WELLNESS, SORENESS, RECOVERY, MORNING_HEART)
