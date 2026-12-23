"""P07 Session fueling and hydration: carbohydrate, fluid and sodium during one training session (HPI-1213-14).

The daily part (nutrition.py, p07.intake/1) is unchanged. This part asks what the athlete took in around one session,
turns it into amounts per hour and compares them with the athlete's own earlier sessions of the same kind. An entry
holds either timed rows (minute from the start, negative = before) or the per-hour amounts the athlete already knows.

Rules that keep the numbers honest:
- A blank amount is unknown, never zero. When the entries without a value are more than 10 % of the grams logged during
  the session (or their grams are not known), that amount is not computed. Fluid is what was drunk: only drinks need it.
- Nothing logged is unknown too. "Nothing taken" has to be said on purpose, and only then counts as 0.
- Sweat loss = body mass before - after + fluid drunk - urine (McDermott et al., J Athl Train 2017;52:877-895). Without
  all four numbers there is no estimate.
- Held for qualified review (no reviewer is named yet): every value of a real athlete under 18 or of a session with a
  supplement, and the sweat-loss values of every real athlete. SYNTHETIC entries show them so the maths can be checked.
- No general per-hour range is printed: a sports dietitian has to approve the ranges and their wording first.

Entry JSON: {"atlas_entry": "p07.session_fuel/1", "date", "session_kind", "duration_min", "age", "entries":
[{"offset_min", "entry_type", "food_item", "carb_g", "sodium_mg", "fluid_ml", "grams", "source_type"}] or "per_hour":
{"carb_g", "fluid_ml", "sodium_mg"} or "nothing_taken": true, "pre_mass_kg", "post_mass_kg", "urine_ml", "synthetic"}.
"""
from __future__ import annotations

from . import render
from .adapter_base import AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .perf_common import date as _date, num as _num, truthy
from .recovery import _TypedAdapter
from .render import esc, num

MAX_ENTRIES = 60
MISSING_SHARE = 0.10          # same rule as the daily part
PRE_WINDOW_MIN, POST_WINDOW_MIN = 240, 60
ADULT_AGE = 18
SMALL_BASELINE = 10           # with fewer sessions a usual session is flagged by chance more than about 2 % of the time
SESSION_KINDS = {
    'endurance_ride': 'Endurance ride', 'endurance_run': 'Endurance run', 'swim': 'Swim', 'intervals': 'Interval session',
    'team_training': 'Team training', 'match': 'Match', 'strength': 'Strength session', 'other': 'Other session',
}
ENTRY_TYPES = {'drink': 'Drink', 'gel': 'Gel', 'chew': 'Chews', 'bar': 'Bar', 'meal': 'Meal or snack', 'other': 'Other',
               'supplement': 'Supplement'}
SOURCES = ('manual', 'coach_entry')   # app imports need a consented connector route, which does not exist yet
AMOUNTS = {   # key: (label, per-hour metric, highest amount in one entry, highest per hour)
    'carb_g': ('Carbohydrate', 'diet.session_carb_per_h', 500, 300),
    'fluid_ml': ('Fluid', 'diet.session_fluid_per_h', 5000, 4000),
    'sodium_mg': ('Sodium', 'diet.session_sodium_per_h', 10000, 5000),
}
METRICS = [
    MetricConfig('diet.session_carb_per_h', 'Carbohydrate during the session', 'g/h'),
    MetricConfig('diet.session_fluid_per_h', 'Fluid during the session', 'ml/h'),
    MetricConfig('diet.session_sodium_per_h', 'Sodium during the session', 'mg/h'),
    MetricConfig('diet.session_first_intake_min', 'First intake after the start', 'min', descriptive=True),
    MetricConfig('diet.session_longest_gap_min', 'Longest time without intake', 'min', descriptive=True),
    MetricConfig('diet.session_pre_carb_g', 'Carbohydrate in the 4 hours before', 'g', descriptive=True),
    MetricConfig('sweat.loss_l', 'Sweat loss (estimate)', 'L', descriptive=True),
    MetricConfig('sweat.rate_l_h', 'Sweat rate (estimate)', 'L/h', descriptive=True),
    MetricConfig('sweat.mass_change_pct', 'Body-mass change over the session', '%', descriptive=True, pct_meaningful=False),
]
SWEAT = ('sweat.loss_l', 'sweat.rate_l_h', 'sweat.mass_change_pct')
KIND_BY_METRIC.update({m.metric_id: 'self-reported-derived' for m in METRICS})
KIND_BY_METRIC.update({k: 'estimated' for k in SWEAT})


def total(entries: list[dict], key: str) -> float | None:
    """Sum of one amount, or None when entries without a value weigh too much (or their weight is not known)."""
    rows = [e for e in entries if e['entry_type'] == 'drink' or e[key] is not None] if key == 'fluid_ml' else entries
    missing = [e for e in rows if e[key] is None]
    if missing:
        grams = [e['grams'] for e in rows]
        if any(g is None for g in grams) or sum(e['grams'] for e in missing) > MISSING_SHARE * sum(grams):
            return None
    return float(sum(e[key] for e in rows if e[key] is not None))


def timing(entries: list[dict], duration: float) -> dict:
    """Windows, gaps and before / after. The gap counts the start and the end of the session."""
    during = [e for e in entries if 0 <= e['offset_min'] < duration]
    pre = [e for e in entries if -PRE_WINDOW_MIN <= e['offset_min'] < 0]
    marks = [0.0] + [e['offset_min'] for e in during] + [duration]
    edges = [(0, 60), (60, 120), (120, duration)] if duration > 120 else [(0, 60), (60, duration)] if duration > 60 else [(0, duration)]
    return {'first': during[0]['offset_min'] if during else None,
            'gap': max(b - a for a, b in zip(marks, marks[1:])) if during else None,
            'pre_carb': total(pre, 'carb_g') if pre else None,
            'windows': [{'from': a, 'to': b, 'carb_g': total([e for e in during if a <= e['offset_min'] < b], 'carb_g')}
                        for a, b in edges] if during else [],
            'post_logged': any(duration <= e['offset_min'] <= duration + POST_WINDOW_MIN for e in entries)}


class SessionFuelAdapter(_TypedAdapter):
    pipeline_id = 'P07'
    family = 'p07'
    module_id, name, part, noun = 'session_fuel', 'Session fueling and hydration', 'session_fuel', 'session'
    engine_version = 'atlas-session-fuel/1.0.0'
    metrics = METRICS
    entry_form = 'session_fuel'
    entry_options = {'session_kinds': [{'id': k, 'label': v} for k, v in SESSION_KINDS.items()],
                     'entry_types': [{'id': k, 'label': v} for k, v in ENTRY_TYPES.items()]}
    intake_note = ('Use "+ Enter baseline session" or "+ Enter testing session": the kind of session, its length, and what the '
                   'athlete ate and drank with the minute, or the amounts per hour if those are known.')
    settings = [{'id': 'protocol', 'label': 'Session kind (compatibility key)', 'type': 'text', 'default': 'session_endurance_ride',
                 'help': 'Rides are compared with rides, runs with runs.'}]
    default_params = {'protocol': 'session_endurance_ride'}
    limitations = [
        'The amounts are what was written down. Forgotten sips and guessed portions are the biggest error; package labels and '
        'a marked bottle help.',
        'With few baseline sessions the usual range is uncertain: a normal session is flagged by chance about 1 time in 4 with '
        '2 baselines, 1 in 13 with 4 and 1 in 50 with 10 (normally distributed values, 3 SD).',
        'Sessions of the same kind can still differ in length, intensity and heat, and all three change what an athlete takes in.',
        'No general per-hour range is shown. A qualified sports dietitian has to approve the ranges and their wording first.',
        'Sweat loss also counts the small mass lost by breathing and burning fuel, so it reads slightly high on long sessions.',
    ]
    method_html = ('<p class="note">Per hour = amount taken between the start and the end of the session / session hours. '
                   'Sweat loss = body mass before - after + fluid - urine (1 kg counted as 1 L); rate = loss / hours; body-mass '
                   'change = (after - before) / before x 100. An amount is not computed when entries without a value make up more '
                   'than 10 % of the grams. Each session is compared with this athlete\'s earlier sessions of the same kind.</p>')

    def clean(self, e: dict) -> dict:
        kind = str(e.get('session_kind') or '').strip().lower()
        if kind not in SESSION_KINDS:
            raise AdapterInputError(f'Kind of session must be one of {", ".join(SESSION_KINDS)}.')
        out = {'date': _date(e.get('date')), 'session_kind': kind,
               'duration_min': _num(e.get('duration_min'), 'Session length (min)', 5, 1440, required=True),
               'age': _num(e.get('age'), 'Age (years)', 5, 100, required=not truthy(e.get('synthetic'))),
               'pre_mass_kg': _num(e.get('pre_mass_kg'), 'Body weight before (kg)', 25, 250),
               'post_mass_kg': _num(e.get('post_mass_kg'), 'Body weight after (kg)', 25, 250),
               'urine_ml': _num(e.get('urine_ml'), 'Urine during the session (ml)', 0, 5000),
               'synthetic': truthy(e.get('synthetic')), 'nothing_taken': truthy(e.get('nothing_taken')),
               'entries': [], 'per_hour': None}
        a, b = out['pre_mass_kg'], out['post_mass_kg']
        if a and b and abs(b - a) / a > 0.10:
            raise AdapterInputError(f'Body weight before ({a:g} kg) and after ({b:g} kg) differ by more than 10 %: check them.')
        rows, per_hour = e.get('entries') or [], e.get('per_hour')
        if not isinstance(rows, list) or (per_hour is not None and not isinstance(per_hour, dict)):
            raise AdapterInputError('The entries must be a list and the per-hour amounts an object.')
        if len(rows) > MAX_ENTRIES:
            raise AdapterInputError(f'At most {MAX_ENTRIES} entries per session.')
        out['entries'] = sorted((self._row(r, i) for i, r in enumerate(rows, 1)), key=lambda r: r['offset_min'])
        if per_hour is not None:
            ph = {k: _num(per_hour.get(k), f'{lab} per hour', 0, hi) for k, (lab, _, _, hi) in AMOUNTS.items()}
            out['per_hour'] = ph if any(v is not None for v in ph.values()) else None
        during = [r for r in out['entries'] if 0 <= r['offset_min'] < out['duration_min']]
        if out['per_hour'] and during:
            raise AdapterInputError('Give timed entries or amounts per hour for the session, not both: they would be counted twice.')
        if out['nothing_taken'] and (during or out['per_hour']):
            raise AdapterInputError('"Nothing taken" is ticked, but there is intake during the session.')
        if not (out['entries'] or out['per_hour'] or out['nothing_taken']):
            raise AdapterInputError('Add what the athlete took in, or tick that nothing was taken.')
        return out

    @staticmethod
    def _row(r, i: int) -> dict:
        if not isinstance(r, dict):
            raise AdapterInputError(f'Entry {i} is not valid.')
        etype, source = str(r.get('entry_type') or '').strip().lower(), str(r.get('source_type') or 'manual').strip().lower()
        if etype not in ENTRY_TYPES:
            raise AdapterInputError(f'Entry {i}: type must be one of {", ".join(ENTRY_TYPES)}.')
        if source not in SOURCES:
            raise AdapterInputError(f'Entry {i} comes from {source[:30]}: only typed entries are accepted. App data needs a consented connector.')
        out = {'offset_min': _num(r.get('offset_min'), f'Minute of entry {i}', -1440, 2880, required=True), 'entry_type': etype,
               'source_type': source, 'food_item': str(r.get('food_item') or ENTRY_TYPES[etype])[:80],
               'grams': _num(r.get('grams'), f'Grams of entry {i}', 0, 5000)}
        for k, (lab, _, hi, _) in AMOUNTS.items():
            out[k] = _num(r.get(k), f'{lab} of entry {i}', 0, hi)
        return out

    def values_for(self, e: dict):
        v = {m.metric_id: None for m in METRICS}
        notes, hours = [], e['duration_min'] / 60
        during = [r for r in e['entries'] if 0 <= r['offset_min'] < e['duration_min']]
        t = e['_timing'] = timing(e['entries'], e['duration_min'])
        e['_review'] = review = []
        if not e['synthetic']:
            if e['age'] < ADULT_AGE:
                review.append('athlete under 18')
            if any(r['entry_type'] == 'supplement' for r in e['entries']):
                review.append('supplement logged')
        if review:
            notes.append(f'Held for qualified review ({", ".join(review)}): no value is shown or compared.')
            return v, notes, 'insufficient'
        unknown = []
        for k, (lab, mid, _, _) in AMOUNTS.items():
            if e['per_hour']:
                v[mid] = e['per_hour'][k]
            elif e['nothing_taken']:
                v[mid] = 0.0
            elif during:
                s = total(during, k)
                v[mid] = None if s is None else s / hours
            if v[mid] is None:
                unknown.append(lab.lower())
        if unknown and (during or e['per_hour']):
            notes.append(f'Not computed because an amount is missing: {", ".join(unknown)}. A blank is unknown, not zero.')
        elif unknown:
            notes.append('Nothing was logged during the session, so intake is unknown, not zero.')
        v['diet.session_first_intake_min'], v['diet.session_longest_gap_min'] = t['first'], t['gap']
        v['diet.session_pre_carb_g'] = t['pre_carb']
        if e['entries'] and not t['post_logged']:
            notes.append(f'No intake was logged in the {POST_WINDOW_MIN} minutes after the session.')
        self._sweat(e, v, notes, hours)
        return v, notes, 'valid'

    @staticmethod
    def _sweat(e, v, notes, hours):
        a, b, urine, fluid_h = e['pre_mass_kg'], e['post_mass_kg'], e['urine_ml'], v['diet.session_fluid_per_h']
        if a is None and b is None:
            return
        if None in (a, b, urine, fluid_h):
            notes.append('Sweat loss is not estimated: it needs body weight before and after, the fluid drunk and the urine (0 if none).')
            return
        if not e['synthetic']:
            notes.append('Sweat loss is held: a qualified sports dietitian has to review it before a real athlete\'s report shows it.')
            return
        loss = (a - b) + fluid_h * hours / 1000 - urine / 1000
        if loss < 0:
            notes.append('Sweat loss would be negative: check the body weights, the fluid and the urine.')
            return
        v['sweat.loss_l'], v['sweat.rate_l_h'], v['sweat.mass_change_pct'] = loss, loss / hours, 100 * (b - a) / a

    def qc_rows(self, a):
        e = a['sessions'][0]['detail']['entry']
        how = 'amounts per hour' if e['per_hour'] else 'nothing taken' if e['nothing_taken'] else f'{len(e["entries"])} timed entries'
        return super().qc_rows(a) + [('Kind of session', SESSION_KINDS[e['session_kind']]), ('Length', f'{e["duration_min"]:g} min'),
                                     ('Logged as', how), ('Qualified review', ', '.join(e['_review']) or 'no hold on the intake values')]

    def trend_metrics(self, metrics):
        return [mid for _, mid, _, _ in AMOUNTS.values()]

    def values_html(self, a):
        out = []
        n = len([h for h in a.get('_history_sessions') or [] if (h.get('values') or {}).get('diet.session_carb_per_h') is not None
                 or (h.get('values') or {}).get('diet.session_fluid_per_h') is not None])
        for sess in a['sessions']:
            e, v = sess['detail']['entry'], sess['values']
            out.append(f'<h3>{esc(SESSION_KINDS[e["session_kind"]])}, {esc(sess.get("date") or "undated")}</h3>')
            if e['_review']:
                out.append(f'<div class="card"><strong>Held for qualified review.</strong> Reason: {esc(", ".join(e["_review"]))}. '
                           'The entry is kept; its values are not shown or compared.</div>')
                continue
            out.append(render.table(['Value', 'Result'], [[esc(m.label), f'{num(v[m.metric_id])} {esc(m.unit)}' if v[m.metric_id] is not None
                                                           else 'unknown'] for m in METRICS if m.metric_id not in SWEAT or v[m.metric_id] is not None]))
            if n and n < SMALL_BASELINE:
                out.append(f'<p class="note">The usual range rests on {n} earlier session{"" if n == 1 else "s"}, so read a flag as a hint.</p>')
            if e['_timing']['windows']:
                out.append('<h3>Carbohydrate by part of the session</h3>' + render.table(['Minutes', 'Carbohydrate'], [
                    [f'{w["from"]:g} to {w["to"]:g}', f'{num(w["carb_g"])} g' if w['carb_g'] is not None else 'unknown'] for w in e['_timing']['windows']]))
            if e['entries']:
                cell = lambda x: num(x) if x is not None else 'unknown'
                out.append('<h3>What was logged</h3>' + render.table(['Minute', 'Entry', 'Carbohydrate (g)', 'Sodium (mg)', 'Fluid (ml)'], [
                    [f'{r["offset_min"]:g}', esc(r['food_item']), cell(r['carb_g']), cell(r['sodium_mg']),
                     cell(r['fluid_ml']) if r['entry_type'] == 'drink' or r['fluid_ml'] is not None else '-'] for r in e['entries']]))
        out.append('<div class="card"><strong>Not clinical advice.</strong> The report says how a session differs from this athlete\'s own '
                   'earlier sessions. It does not say how much anyone needs. Questions belong with a qualified sports dietitian.</div>')
        return ''.join(out)


ADAPTER = SessionFuelAdapter()
