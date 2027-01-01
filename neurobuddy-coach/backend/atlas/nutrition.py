"""P07 Nutrition and metabolic: body weight, body fat % and the day's food intake (owner request 2026-12-06 00:07Z).

Each baseline or testing session is one day: body weight, optionally body fat % with its measuring method, and the
foods eaten with their grams. Atlas looks every food up in USDA FoodData Central SR Legacy (foods.py, U.S. public
domain) and adds up energy, carbohydrate, protein, fat, fibre, vitamins and minerals. Typed inputs only, at least 2
baseline days (unlimited), 1 testing day per round; saving a testing day starts the comparison.

Rules that keep the numbers honest:
- A nutrient the food table does not report for a food is unknown, never zero. When foods without a value make up
  more than 10 % of the day's grams, that nutrient is not computed for the day (a lower bound would look like a drop).
- Body fat % from different methods (DXA, air displacement, skinfolds, bioimpedance) is not interchangeable (Ackland
  et al., Sports Med 2012;42:227-249), so each method is its own value and only compared with the same method.
- Sport-nutrition ranges (Thomas, Erdman & Burke, Med Sci Sports Exerc 2016;48:543-568, the ACSM / Academy of
  Nutrition and Dietetics / Dietitians of Canada position; Jager et al., J Int Soc Sports Nutr 2017;14:20, ISSN) and
  the Dietary Reference Intakes (NASEM; NIH Office of Dietary Supplements summary tables) are shown as context only.
  One day of eating is not a person's usual intake, so nothing here diagnoses a deficiency or an eating problem.

Entry JSON: {"atlas_entry": "p07.intake/1", "date", "body_mass_kg", "body_fat_pct", "body_fat_method", "sex",
"day_type", "foods": [{"fdc_id", "name", "grams"}], "synthetic"}. Two kinds of day come from connected apps instead of the
form: "app_totals" (a food app's day, nutrition_apps.py) and "weigh_in" (a connected app or scale, connectors/weighins.py: weight
and body fat only, no food values, compared only with earlier weigh-ins from the same source).
"""
from __future__ import annotations

from datetime import date as _day
from pathlib import Path

from . import foods, nutrition_apps, render
from .adapter_base import AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .perf_common import date as _date, num as _num, read_entry, split_files, truthy
from .recovery import _TypedAdapter
from .render import esc, num

FAMILY = 'p07'
MAX_FOODS = 80
MISSING_SHARE = 0.10
BF_METHODS = {   # id: label
    'dxa': 'DXA scan', 'adp': 'Air displacement (Bod Pod)', 'skinfold': 'Skinfold equation',
    'bia_lab': 'Bioimpedance, multi-frequency (lab)', 'bia_scale': 'Bioimpedance scale (home)', 'other': 'Other method',
}
DAY_TYPES = ('training', 'rest', 'competition')
APP_DAY_TYPES = DAY_TYPES + ('not_given',)     # an app does not say what kind of day it was
MACROS = [('energy_kcal', 'Energy', 'kcal'), ('carb_g', 'Carbohydrate', 'g'), ('protein_g', 'Protein', 'g'),
          ('fat_g', 'Fat', 'g')]
OTHER = [k for k in foods.KEYS if k not in {m for m, *_ in MACROS} and k != 'water_g']
LABEL = {k: (lab, unit) for k, _, lab, unit in foods.NUTRIENTS}

METRICS = (
    [MetricConfig('body.mass_kg', 'Body weight', 'kg', min_change=0.5)]   # normal day-to-day change ~0.5 kg (Cheuvront 2004)
    + [MetricConfig(f'body.fat_pct_{m}', f'Body fat % ({lab})', '%') for m, lab in BF_METHODS.items()]
    # Grams and grams per kg carry the same change (body mass moves ~1 % a day), so only the per-kg value is flagged:
    # sport-nutrition guidance is per kg (Thomas et al. 2016). Review 2026-12-13.
    + [MetricConfig('diet.energy_kcal', 'Energy intake (shown; per kg is flagged)', 'kcal', descriptive=True),
       MetricConfig('diet.energy_kcal_per_kg', 'Energy intake per kg body weight', 'kcal/kg'),
       MetricConfig('diet.ea_kcal_per_kg_ffm', 'Energy availability (intake minus training energy, per kg fat-free mass)',
                    'kcal/kg FFM'),
       MetricConfig('diet.carb_g', 'Carbohydrate (shown; per kg is flagged)', 'g', descriptive=True),
       MetricConfig('diet.carb_g_per_kg', 'Carbohydrate per kg body weight', 'g/kg'),
       MetricConfig('diet.protein_g', 'Protein (shown; per kg is flagged)', 'g', descriptive=True),
       MetricConfig('diet.protein_g_per_kg', 'Protein per kg body weight', 'g/kg'),
       MetricConfig('diet.fat_g', 'Fat', 'g'), MetricConfig('diet.fat_pct_energy', 'Fat, share of energy', '%'),
       MetricConfig('diet.caffeine_mg_per_kg', 'Caffeine per kg body weight (foods entered; shown, not flagged)', 'mg/kg',
                    descriptive=True)]
    + [MetricConfig(f'diet.{k}', LABEL[k][0], LABEL[k][1]) for k in OTHER]
    # Hydration (owner 2026-12-14), app days only: what the athlete logged as drinks/water, and the app's total water
    # (food + drinks, Cronometer). Typed USDA days do not ask for drinks separately, so they have neither.
    + [MetricConfig('diet.fluid_ml', 'Drinks and water logged', 'ml'),
       MetricConfig('diet.total_water_ml', 'Total water, food and drinks (as the app counts it)', 'ml')]
)
KIND_BY_METRIC.update({m.metric_id: 'self-reported' for m in METRICS})
KIND_BY_METRIC.update({'body.mass_kg': 'measured'})
KIND_BY_METRIC.update({f'body.fat_pct_{m}': 'measured' for m in BF_METHODS})

# Dietary Reference Intakes, adults 19-30 y (NASEM; NIH ODS summary tables). RDA unless marked AI. Context only.
DRI = {   # key: (male, female, kind)
    'fibre_g': (38, 25, 'AI'), 'calcium_mg': (1000, 1000, 'RDA'), 'iron_mg': (8, 18, 'RDA'),
    'magnesium_mg': (400, 310, 'RDA'), 'phosphorus_mg': (700, 700, 'RDA'), 'potassium_mg': (3400, 2600, 'AI'),
    'zinc_mg': (11, 8, 'RDA'), 'copper_mg': (0.9, 0.9, 'RDA'), 'selenium_ug': (55, 55, 'RDA'),
    'vit_a_ug': (900, 700, 'RDA'), 'vit_c_mg': (90, 75, 'RDA'), 'vit_d_ug': (15, 15, 'RDA'), 'vit_e_mg': (15, 15, 'RDA'),
    'vit_k_ug': (120, 90, 'AI'), 'thiamin_mg': (1.2, 1.1, 'RDA'), 'riboflavin_mg': (1.3, 1.1, 'RDA'),
    'niacin_mg': (16, 14, 'RDA'), 'vit_b6_mg': (1.3, 1.3, 'RDA'), 'folate_dfe_ug': (400, 400, 'RDA'),
    'vit_b12_ug': (2.4, 2.4, 'RDA'),
}
# Age bands that differ from 19-30 (NIH ODS fact sheets, Table 1, checked 2026-12-11): key -> [(min age, max age,
# male, female)]. Vitamin D 20 ug from 71 y (NASEM 2011).
DRI_AGE = {
    'calcium_mg': [(14, 18, 1300, 1300), (51, 70, 1000, 1200), (71, 200, 1200, 1200)],
    'iron_mg': [(14, 18, 11, 15), (51, 200, 8, 8)],
    'magnesium_mg': [(14, 18, 410, 360), (31, 200, 420, 320)],
    'vit_d_ug': [(71, 200, 20, 20)],
}


def dri_for(k: str, sex: str, age) -> float:
    m_, f_, _ = DRI[k]
    for lo, hi, am, af in DRI_AGE.get(k, []):
        if age is not None and lo <= age <= hi:
            m_, f_ = am, af
    return m_ if sex == 'male' else f_


EA_LOW = 30   # kcal/kg FFM/day
WEIGHT_MEAN_DAYS = 7
MIN_DAYS_PCT = 3   # % of a reference intake only from an average of 3+ days (NASEM 2000: one day is not usual intake)

DRI_NOTE = {'sodium_mg': 'Chronic-disease risk reduction intake 2,300 mg/day for the general population (NASEM 2019); '
                         'athletes who sweat heavily lose more sodium, so this is not a target for them.',
            'niacin_mg': 'The table gives preformed niacin only; niacin made from tryptophan in protein is not counted.',
            'vit_d_ug': 'Food is a minor source of vitamin D; sun exposure is not counted here.',
            'fluid_ml': 'No single daily target: needs depend on sweat losses, heat and body size. For context, the adequate '
                        'intake of TOTAL water (food + drinks) is 3.7 L/day for men and 2.7 L/day for women (NASEM 2005), '
                        'about 80 % of it from drinks; EFSA (2010) gives 2.5 and 2.0 L.',
            'total_water_ml': 'Adequate intake of total water (food + drinks): 3.7 L/day men, 2.7 L/day women (NASEM 2005); '
                              'EFSA (2010) 2.5 and 2.0 L. Athletes who sweat a lot need more.',
            'caffeine_mg': 'Up to about 400 mg/day is not associated with adverse effects in healthy adults (EFSA 2015).'}
SPORT = {   # metric: (low, high, text) from Thomas, Erdman & Burke 2016 and Jager et al. 2017
    'diet.caffeine_mg_per_kg': (3, 6, 'Performance studies mostly use 3-6 mg/kg about 60 min before exercise (ISSN position '
                                'stand, Guest et al. 2021); counts caffeine in the foods entered only, not tablets or gels.'),
    'diet.carb_g_per_kg': (3, 12, 'Daily carbohydrate 3-5 g/kg for light, 5-7 moderate, 6-10 high, 8-12 very high training '
                                  'load (Thomas, Erdman & Burke 2016).'),
    'diet.protein_g_per_kg': (1.2, 2.0, 'Daily protein about 1.2-2.0 g/kg for athletes (Thomas et al. 2016); 1.4-2.0 g/kg '
                                        '(ISSN, Jager et al. 2017).'),
    'diet.fat_pct_energy': (20, 35, 'Fat usually 20-35 % of energy; below 20 % is not recommended (Thomas et al. 2016).'),
    'diet.ea_kcal_per_kg_ffm': (30, 45, 'About 45 kcal/kg FFM supports energy balance; under 30 is the usual low-energy-'
                                        'availability line (REDs consensus, Mountjoy et al. 2023).'),
}


MULTI_DAY_WINDOW = 7
MULTI_DAY_KEYS = ['diet.energy_kcal', 'diet.energy_kcal_per_kg', 'diet.carb_g_per_kg', 'diet.protein_g_per_kg',
                  'diet.fat_pct_energy', 'diet.ea_kcal_per_kg_ffm']


def multi_day_means(sess, hist, keys, window=MULTI_DAY_WINDOW):
    """For each key: mean, n, min, max over the days on file in the `window` days ending on this session's date (one value
    per date; MIN_DAYS_PCT+ days needed). A few days describe usual intake far better than one (NASEM 2000)."""
    from datetime import date as _d
    d_end = str(sess.get('date') or '')[:10]
    if len(d_end) != 10:
        return {}
    end = _d.fromisoformat(d_end)
    out = {}
    for k in keys:
        by_day = {}
        for h in list(hist) + [sess]:
            d, x = str(h.get('date') or '')[:10], (h.get('values') or {}).get(k)
            if len(d) == 10 and x is not None and 0 <= (end - _d.fromisoformat(d)).days < window:
                by_day[d] = float(x)
        if len(by_day) >= MIN_DAYS_PCT:
            vals = list(by_day.values())
            out[k] = {'mean': sum(vals) / len(vals), 'n': len(vals), 'min': min(vals), 'max': max(vals)}
    return out


def multi_day_html(sess, hist):
    keys = MULTI_DAY_KEYS + [f'diet.{k}' for k in OTHER]
    res = multi_day_means(sess, hist, keys)
    if not res:
        return ('<p class="note">Multi-day averages: need ' + str(MIN_DAYS_PCT) + '+ days entered within the last '
                + str(MULTI_DAY_WINDOW) + ' days.</p>')
    unit = {m.metric_id: (m.label, m.unit) for m in METRICS}
    rows = [[esc(unit[k][0]), f'{num(r["mean"])} {esc(unit[k][1])}', str(r['n']), f'{num(r["min"])} to {num(r["max"])}']
            for k, r in res.items()]
    return ('<h3>Multi-day averages (last ' + str(MULTI_DAY_WINDOW) + ' days)</h3>'
            + render.table(['Nutrient', 'Mean per day', 'Days', 'Lowest to highest day'], rows)
            + '<p class="note">Usual intake is better described by several days than by one (NASEM, Dietary Reference Intakes: '
              'Applications in Dietary Assessment, 2000). Shown for context, not flagged.</p>')


def weight_means(days: list[tuple[str, float]], window: int = WEIGHT_MEAN_DAYS) -> list[tuple[str, float]]:
    """(date, kg) sorted -> (date, mean of the weigh-ins in the window days ending that date). Day-to-day weight moves
    about 0.5 kg with water and food, so the trailing mean shows the real trend (Cheuvront et al. 2004)."""
    from datetime import date as _d
    out = []
    pts = [(_d.fromisoformat(d), kg) for d, kg in days]
    for d, _ in pts:
        w = [kg for d2, kg in pts if 0 <= (d - d2).days < window]
        out.append((d.isoformat(), sum(w) / len(w)))
    return out


def weight_trend_html(sess, hist) -> str:
    days = {}
    for h in list(hist) + [sess]:
        kg, d = (h.get('values') or {}).get('body.mass_kg'), str(h.get('date') or '')[:10]
        if kg is not None and len(d) == 10:
            days[d] = kg
    if len(days) < 3:
        return ''
    pts = sorted(days.items())
    means = weight_means(pts)
    from datetime import date as _d
    d0 = _d.fromisoformat(pts[0][0])
    day = lambda d: (_d.fromisoformat(d) - d0).days
    svg = render.line_svg([(day(d), kg) for d, kg in pts], title='Body weight and 7-day mean', x_label=f'Days since {pts[0][0]}',
                          y_label='Body weight (kg)', dots=True, overlays=[[(day(d), m) for d, m in means]])
    return (svg + f'<p class="note">Dots: weigh-ins on file. Dashed: mean of the weigh-ins in the last {WEIGHT_MEAN_DAYS} '
            f'days ({num(means[-1][1])} kg on {esc(means[-1][0])}). Day-to-day weight moves about 0.5 kg with water and '
            'food; the mean shows the trend.</p>')


def fat_trend_html(sess, hist, method) -> str:
    key, days = f'body.fat_pct_{method}', {}
    for h in list(hist) + [sess]:
        fat, d = (h.get('values') or {}).get(key), str(h.get('date') or '')[:10]
        if fat is not None and len(d) == 10:
            days[d] = fat
    if len(days) < 3:
        return ''
    pts = sorted(days.items())
    means = weight_means(pts)
    d0 = _day.fromisoformat(pts[0][0])
    at = lambda d: (_day.fromisoformat(d) - d0).days
    svg = render.line_svg([(at(d), x) for d, x in pts], title='Body fat and 7-day mean', x_label=f'Days since {pts[0][0]}',
                          y_label='Body fat (%)', dots=True, overlays=[[(at(d), m) for d, m in means]])
    return (svg + f'<p class="note">Dots: readings on file ({esc(BF_METHODS[method])}). Dashed: mean of the readings in the last '
            f'{WEIGHT_MEAN_DAYS} days ({num(means[-1][1])} % on {esc(means[-1][0])}). A scale estimates body fat from an electrical '
            'current, which also changes with water in the body, so single days jump around.</p>')


class NutritionAdapter(_TypedAdapter):
    pipeline_id = 'P07'
    module_id, name, part, noun = 'intake', 'Body composition and daily food intake', 'intake', 'day'
    engine_version = 'atlas-nutrition/1.0.0'
    metrics = METRICS
    entry_form = 'intake'
    entry_options = {'bf_methods': [{'id': k, 'label': v} for k, v in BF_METHODS.items()], 'day_types': list(DAY_TYPES)}
    intake_note = ('Use "+ Enter baseline day" or "+ Enter testing day": body weight, optionally body fat % with its '
                   'method, and every food eaten that day with its grams. Atlas computes the nutrients.')
    settings = [{'id': 'protocol', 'label': 'Day kind (compatibility key)', 'type': 'text', 'default': 'day_training',
                 'help': 'Training days are compared with training days, rest days with rest days.'}]
    default_params = {'protocol': 'day_training'}
    limitations = [
        'One day of eating is a snapshot, not usual intake: day-to-day variation is large, especially for vitamins and '
        'minerals, so a single day below a reference intake does not mean a deficiency (NASEM, DRI: Applications in '
        'Dietary Assessment, 2000). Enter several typical days as baselines.',
        'The values depend on what the coach entered: forgotten snacks, drinks, oils and sauces, and guessed portions, '
        'are the biggest error. Weigh food where possible and use the same way of recording every day.',
        'Food values come from USDA FoodData Central SR Legacy (2018): generic foods, mostly as sold in the USA. '
        'Branded, fortified or local products can differ; supplements are not included.',
        'Body fat % differs between methods by several percentage points, so each method is compared only with itself '
        '(Ackland et al. 2012). Weigh at the same time of day, after voiding, before eating, in the same clothing.',
        'Reference ranges are context, not targets or a diagnosis. Concerns about low energy availability, disordered '
        'eating or deficiencies belong with a sports dietitian or doctor.',
    ]
    method_html = ('<p class="note">Each food\'s nutrients per 100 g (USDA FoodData Central SR Legacy, April 2018, public '
                   'domain) are multiplied by the grams eaten and summed for the day. Per-kg values divide by that day\'s '
                   'body weight. Fat share of energy = fat g x 9 / energy kcal x 100. A nutrient missing from the table for '
                   'foods that make up more than 10 % of the day\'s grams is not computed. Body fat % is kept per method. '
                   'Each day is compared with this athlete\'s earlier days of the same kind (training, rest, competition).</p>')

    def describe_inputs(self, names):
        ok = [n for n in names if n.lower().endswith('.json')]
        return {'ready': bool(ok), 'missing': [] if ok else ['the day (typed in the form)']}

    def clean(self, e):
        out = {'date': _date(e.get('date')),
               'body_mass_kg': _num(e.get('body_mass_kg'), 'Body weight (kg)', 25, 250,
                                    required=not isinstance(e.get('app_totals'), dict)),
               'body_fat_pct': _num(e.get('body_fat_pct'), 'Body fat %', 2, 60),
               'body_fat_method': str(e.get('body_fat_method') or '').strip().lower() or None,
               'sex': str(e.get('sex') or '').strip().lower() or None,
               'age': _num(e.get('age'), 'Age (years, for reference intakes)', 10, 100),
               'training_kcal': _num(e.get('training_kcal'), 'Training energy expenditure (kcal)', 0, 8000),
               'day_type': str(e.get('day_type') or 'training').strip().lower()}
        if out['body_fat_pct'] is not None and out['body_fat_method'] not in BF_METHODS:
            raise AdapterInputError('Say how body fat % was measured (DXA, Bod Pod, skinfolds, bioimpedance or other): '
                                    'methods are not comparable.')
        if isinstance(e.get('weigh_in'), dict):
            if out['body_fat_pct'] is None:
                out['body_fat_method'] = None
            w = e['weigh_in']
            t = str(w.get('time_local') or '')[:5]
            out['weigh_in'] = {'route_name': str(w.get('route_name') or 'Connected scale')[:60], 'device': str(w.get('device') or '')[:80],
                               'time_local': t or None}
            out['day_type'], out['foods'] = 'not_given', []
            return out
        if isinstance(e.get('app_totals'), dict):
            return self._clean_app(e, out)
        if out['sex'] not in (None, 'male', 'female'):
            raise AdapterInputError('Sex (for the reference intakes) must be male or female, or left empty.')
        if out['day_type'] not in DAY_TYPES:
            raise AdapterInputError(f'Kind of day must be one of {", ".join(DAY_TYPES)}.')
        items = e.get('foods') or []
        if not isinstance(items, list) or not items:
            raise AdapterInputError('Add at least one food with its grams.')
        if len(items) > MAX_FOODS:
            raise AdapterInputError(f'At most {MAX_FOODS} foods per day.')
        clean_items = []
        for i, it in enumerate(items, 1):
            if not isinstance(it, dict):
                raise AdapterInputError(f'Food {i} is not valid.')
            g = _num(it.get('grams'), f'Grams of food {i}', 0.1, 5000, required=True)
            fid = str(it.get('fdc_id') or '').strip()
            if not fid.isdigit():
                raise AdapterInputError(f'Food {i} ({str(it.get("name") or "")[:40]}) was not picked from the food list.')
            clean_items.append({'fdc_id': fid, 'grams': g, 'name': str(it.get('name') or '')[:200]})
        out['foods'] = clean_items
        return out

    def _clean_app(self, e, out):
        """A day sent by a nutrition app (nutrition_apps.py): the app's day totals, no food list."""
        if out['day_type'] not in APP_DAY_TYPES:
            raise AdapterInputError(f'Kind of day must be one of {", ".join(APP_DAY_TYPES)}.')
        if out['body_fat_pct'] is not None and out['body_fat_method'] not in BF_METHODS:
            out['body_fat_pct'] = None
        totals = {}
        for k, v in (e.get('app_totals') or {}).items():
            if k not in nutrition_apps.APP_KEYS:
                continue
            totals[k] = _num(v, f'{LABEL.get(k, (k,))[0]} from the app', 0, nutrition_apps.MAX_VALUE.get(k, 100000))
        if totals.get('energy_kcal') is None and totals.get('fluid_ml') is None:
            raise AdapterInputError('The app day has neither energy nor drinks.')
        a = e.get('app') or {}
        out['app'] = {'route': str(a.get('route') or 'nutrition_csv')[:40], 'route_name': str(a.get('route_name') or 'Nutrition app')[:60],
                      'apps': [str(x)[:60] for x in (a.get('apps') or [])][:5], 'logs': int(a.get('logs') or 0),
                      'notes': [str(x)[:300] for x in (a.get('notes') or [])][:10]}
        out['app_totals'] = {k: v for k, v in totals.items() if v is not None}
        out['app_unknown'] = [str(k) for k in (e.get('app_unknown') or []) if k in nutrition_apps.APP_KEYS]
        out['foods'] = []
        return out

    def _values_app(self, e):
        t = e['app_totals']
        v = {m.metric_id: None for m in METRICS}
        notes = list(e['app']['notes'])
        bm = e['body_mass_kg']
        v['body.mass_kg'] = bm
        if e['body_fat_pct'] is not None:
            v[f'body.fat_pct_{e["body_fat_method"]}'] = e['body_fat_pct']
        kcal, carb, prot, fat = (t.get(k) for k in ('energy_kcal', 'carb_g', 'protein_g', 'fat_g'))
        v['diet.energy_kcal'], v['diet.carb_g'], v['diet.protein_g'], v['diet.fat_g'] = kcal, carb, prot, fat
        if bm:
            for key, val in (('diet.energy_kcal_per_kg', kcal), ('diet.carb_g_per_kg', carb), ('diet.protein_g_per_kg', prot)):
                v[key] = val / bm if val is not None else None
        else:
            notes.append('No weigh-in on this day or the 7 days before it in the app, so the per-kg values (the flagged '
                         'ones for energy, carbohydrate and protein) are not computed. A weigh-in in the app fixes this.')
        if fat is not None and kcal:
            v['diet.fat_pct_energy'] = fat * 9 / kcal * 100
        for k in OTHER:
            v[f'diet.{k}'] = t.get(k)
        if v.get('diet.caffeine_mg') is not None and bm:
            v['diet.caffeine_mg_per_kg'] = v['diet.caffeine_mg'] / bm
        v['diet.fluid_ml'], v['diet.total_water_ml'] = t.get('fluid_ml'), t.get('total_water_ml')
        missing = [LABEL[k][0] for k in e['app_unknown'] if k in LABEL and t.get(k) is None]
        if missing and kcal is not None:
            notes.append(f'{e["app"]["route_name"]} did not give (or not for enough of the day\'s food): ' + ', '.join(missing) + '.')
        if kcal is not None and e['app']['logs'] and e['app']['logs'] < 3 and e['app']['route'] in ('googlehealth', 'cronometer', 'nutrition_csv'):
            notes.append(f'Only {e["app"]["logs"]} item(s) logged this day: the log may be incomplete.')
        return v, notes, 'valid'

    @staticmethod
    def _values_weigh_in(e):
        v = {m.metric_id: None for m in METRICS}
        v['body.mass_kg'] = e['body_mass_kg']
        if e['body_fat_pct'] is not None:
            v[f'body.fat_pct_{e["body_fat_method"]}'] = e['body_fat_pct']
        return v, [], 'valid'

    def values_for(self, e):
        if e.get('weigh_in'):
            return self._values_weigh_in(e)
        if e.get('app_totals') is not None:
            return self._values_app(e)
        try:
            t = foods.totals(e['foods'])
        except KeyError as exc:
            st = foods.status()
            raise AdapterInputError(f'Food {exc.args[0]} is not in the food table on this server (table: {st["table"]}, '
                                    f'{st["foods"]} foods; full table download: {st["download"]}). Try again in a minute.') from None
        e['_totals'] = t
        v = {m.metric_id: None for m in METRICS}
        notes = []
        bm = e['body_mass_kg']
        v['body.mass_kg'] = bm
        if e['body_fat_pct'] is not None:
            v[f'body.fat_pct_{e["body_fat_method"]}'] = e['body_fat_pct']
        grams = t['grams'] or 1.0
        skipped = []

        def ok(key):
            share = t['missing_g'][key] / grams
            if share > MISSING_SHARE:
                skipped.append(LABEL[key][0])
                return None
            return t['total'][key]
        kcal, carb, prot, fat = ok('energy_kcal'), ok('carb_g'), ok('protein_g'), ok('fat_g')
        v['diet.energy_kcal'] = kcal
        v['diet.carb_g'], v['diet.protein_g'], v['diet.fat_g'] = carb, prot, fat
        if kcal is not None:
            v['diet.energy_kcal_per_kg'] = kcal / bm
        # Energy availability (Loucks; IOC REDs consensus, Mountjoy et al. 2023): (intake - exercise energy expenditure)
        # / fat-free mass. Needs the day's training kcal and a body fat % (FFM = mass x (1 - fat %)).
        if kcal is not None and e.get('training_kcal') is not None and e['body_fat_pct'] is not None:
            ffm = bm * (1 - e['body_fat_pct'] / 100)
            v['diet.ea_kcal_per_kg_ffm'] = (kcal - e['training_kcal']) / ffm
            if v['diet.ea_kcal_per_kg_ffm'] < EA_LOW:
                notes.append(f'Energy availability {v["diet.ea_kcal_per_kg_ffm"]:.0f} kcal/kg FFM is under {EA_LOW} (often '
                             'used as the low-energy-availability line, REDs consensus 2023): one day is not a diagnosis; '
                             'repeat days matter, and training kcal from a watch are an estimate.')
        if carb is not None:
            v['diet.carb_g_per_kg'] = carb / bm
        if prot is not None:
            v['diet.protein_g_per_kg'] = prot / bm
        if fat is not None and kcal:
            v['diet.fat_pct_energy'] = fat * 9 / kcal * 100
        for k in OTHER:
            v[f'diet.{k}'] = ok(k)
        if v.get('diet.caffeine_mg') is not None:
            v['diet.caffeine_mg_per_kg'] = v['diet.caffeine_mg'] / bm
        if skipped:
            notes.append('Not computed for this day because foods without a value in the table make up more than 10 % of the '
                         'grams: ' + ', '.join(skipped) + '.')
        partly = [LABEL[k][0] for k in foods.KEYS if 0 < t['missing_g'][k] / grams <= MISSING_SHARE and k != 'water_g']
        if partly:
            notes.append('Slight underestimate (a few grams of food had no value in the table): ' + ', '.join(partly) + '.')
        return v, notes, 'valid'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        entry, other = split_files(folder, names)
        if other or not entry:
            raise AdapterInputError('A nutrition shelf holds one day typed in the form.')
        doc, fmeta = read_entry(folder / entry, self.part, family=FAMILY)
        e = self.clean(doc)
        vals, notes, quality = self.values_for(e)
        if e.get('weigh_in'):
            w = e['weigh_in']
            sess = {'session_id': f'{entry}#{e["date"] or 1}', 'date': e['date'], 'quality': quality, 'values': vals,
                    'detail': {'entry': e, 'foods': [], 'missing_g': {}, 'grams': 0}}
            return {'engine_version': self.engine_version, 'params': params, 'sessions': [sess],
                    'source': {'form': fmeta['form'], 'file': entry, 'synthetic': fmeta['synthetic'] or truthy(doc.get('synthetic')),
                               'food_table': 'not used (a weigh-in without foods)', 'scale': w['device'] or w['route_name']},
                    'detail': {'quality': quality}, 'notes': notes}
        if e.get('app_totals') is not None:
            app = e['app']
            sess = {'session_id': f'{entry}#{e["date"] or 1}', 'date': e['date'], 'quality': quality, 'values': vals,
                    'detail': {'entry': e, 'foods': [], 'missing_g': {}, 'grams': 0}}
            src = app['route_name'] + (f' ({", ".join(app["apps"])})' if app['apps'] else '')
            return {'engine_version': self.engine_version, 'params': params, 'sessions': [sess],
                    'source': {'form': fmeta['form'], 'file': entry, 'synthetic': fmeta['synthetic'] or truthy(doc.get('synthetic')),
                               'food_table': f'day totals from {src}: the app\'s own food database, not USDA'},
                    'detail': {'quality': quality}, 'notes': notes}
        t = e.pop('_totals')
        st = foods.status()
        sess = {'session_id': f'{entry}#{e["date"] or 1}', 'date': e['date'], 'quality': quality, 'values': vals,
                'detail': {'entry': e, 'foods': t['foods'], 'missing_g': t['missing_g'], 'grams': t['grams']}}
        return {'engine_version': self.engine_version, 'params': params, 'sessions': [sess],
                'source': {'form': fmeta['form'], 'file': entry, 'synthetic': fmeta['synthetic'] or truthy(doc.get('synthetic')),
                           'food_table': f'USDA FoodData Central SR Legacy {foods.SOURCE["version"]} ({st["table"]} table)'},
                'detail': {'quality': quality}, 'notes': notes}

    def qc_rows(self, a):
        s = a['sessions'][0]['detail']
        e = s['entry']
        bf = (f'{e["body_fat_pct"]:g} % ({BF_METHODS[e["body_fat_method"]]})' if e['body_fat_pct'] is not None else 'not entered')
        if e.get('weigh_in'):
            w = e['weigh_in']
            return super().qc_rows(a) + [('Sent by', w['route_name']), ('Scale', w['device'] or 'not named'),
                                         ('Time of the weigh-in', w['time_local'] or 'not given'),
                                         ('Body weight', f'{e["body_mass_kg"]:g} kg'), ('Body fat', bf),
                                         ('Compared with', f'earlier weigh-ins from {w["route_name"]} only')]
        if e.get('app_totals') is not None:
            return super().qc_rows(a) + [('Food values', a['source']['food_table']),
                                         ('Kind of day', 'not given by the app' if e['day_type'] == 'not_given' else e['day_type']),
                                         ('Items logged', str(e['app']['logs'] or 'not given')),
                                         ('Body weight', f'{e["body_mass_kg"]:g} kg (from the app)' if e['body_mass_kg'] else 'no weigh-in within 7 days'),
                                         ('Compared with', f'earlier days from {e["app"]["route_name"]} only')]
        return super().qc_rows(a) + [('Food table', a['source']['food_table']), ('Kind of day', e['day_type']),
                                     ('Foods / total grams', f'{len(e["foods"])} / {s["grams"]:.0f} g'),
                                     ('Body weight', f'{e["body_mass_kg"]:g} kg'), ('Body fat', bf),
                                     ('Sex for reference intakes', e['sex'] or 'not given (both shown)'),
                                     ('Age for reference intakes', f'{e["age"]:g} y' if e.get('age') else 'not given (19-30 values)')]

    @staticmethod
    def _weigh_in_html(sess, hist) -> str:
        e, v = sess['detail']['entry'], sess['values']
        w, method = e['weigh_in'], e['body_fat_method']
        at = f' at {w["time_local"]}' if w['time_local'] else ''
        head = f'<h3>Weigh-in {esc(sess.get("date") or "undated")}{esc(at)}</h3><p class="note">Sent by {esc(w["route_name"])} by itself. '
        if e['body_fat_pct'] is None:
            return (head + 'Weight only: no body fat was sent and no food was entered for this day. When there is more than one reading on '
                    'a day, the earliest one is used.</p>'
                    + render.table(['Value', 'Result', 'How it was measured'],
                                   [['Body weight', f'{num(v["body.mass_kg"])} kg', esc(w['device'] or w['route_name'])]])
                    + weight_trend_html(sess, hist))
        return (head + 'Weight and body fat only: no food was entered for this '
                'day, so there are no nutrition values. When there is more than one reading on a day, the earliest one with body '
                'fat is used.</p>'
                + render.table(['Value', 'Result', 'How it was measured'],
                               [['Body weight', f'{num(v["body.mass_kg"])} kg', esc(w['device'] or w['route_name'])],
                                ['Body fat', f'{num(v[f"body.fat_pct_{method}"])} %', esc(BF_METHODS[method])]])
                + fat_trend_html(sess, hist, method) + weight_trend_html(sess, hist))

    def values_html(self, a):
        out = []
        hist = [h for h in a.get('_history_sessions') or [] if h.get('values')]
        for sess in a['sessions']:
            d, v = sess['detail'], sess['values']
            e = d['entry']
            if e.get('weigh_in'):
                out.append(self._weigh_in_html(sess, hist))
                continue
            app = e.get('app') if e.get('app_totals') is not None else None
            kind = 'kind of day not given by the app' if e['day_type'] == 'not_given' else f'{e["day_type"]} day'
            out.append(f'<h3>Day {esc(sess.get("date") or "undated")} ({esc(kind)})</h3>')
            if app:
                who = f' ({", ".join(app["apps"])})' if app['apps'] else ''
                out.append(f'<p class="note">Day totals sent by {esc(app["route_name"])}{esc(who)}: the app added up its own '
                           'food database values; the Atlas did not look the foods up. Compared only with earlier days from the '
                           'same route.</p>')
            rows = []
            for mid in ('body.mass_kg', *[f'body.fat_pct_{m}' for m in BF_METHODS], 'diet.energy_kcal', 'diet.energy_kcal_per_kg',
                        'diet.ea_kcal_per_kg_ffm',
                        'diet.carb_g', 'diet.carb_g_per_kg', 'diet.protein_g', 'diet.protein_g_per_kg', 'diet.fat_g', 'diet.fat_pct_energy',
                        'diet.caffeine_mg_per_kg', 'diet.fluid_ml', 'diet.total_water_ml'):
                if v.get(mid) is None:
                    continue
                m = next(x for x in METRICS if x.metric_id == mid)
                ctx = SPORT.get(mid, (None, None, ''))[2] or DRI_NOTE.get(mid[5:], '')
                rows.append([esc(m.label), f'{num(v[mid])} {esc(m.unit)}', esc(ctx)])
            out.append(render.table(['Value', 'Result', 'Sport-nutrition context (not a target)'], rows))
            out.append(weight_trend_html(sess, hist))
            out.append(multi_day_html(sess, hist))
            out.append('<h3>Vitamins, minerals and other nutrients</h3>')
            mrows = []
            for k in OTHER:
                val = v.get(f'diet.{k}')
                lab, unit = LABEL[k]
                ref = ''
                if k in DRI and app and k in nutrition_apps.LOOSE:
                    ref = (f'{DRI[k][2]} {DRI[k][0]:g} (male) / {DRI[k][1]:g} (female) {unit}, not set against this value: '
                           'apps count this vitamin in different ways (forms, older IU conversions).')
                elif k in DRI:
                    m_, f_, kind = DRI[k]
                    sex, age = e['sex'], e.get('age')
                    if sex:
                        r = dri_for(k, sex, age)
                        days = [x for x in [v.get(f'diet.{k}')] + [(h.get('values') or {}).get(f'diet.{k}') for h in hist]
                                if x is not None]
                        if len(days) >= MIN_DAYS_PCT:
                            avg = sum(days) / len(days)
                            pct = f' · mean of {len(days)} days {num(avg)} {unit} = {avg / r * 100:.0f} % of it'
                        else:
                            pct = f' · % not shown: one day is not usual intake (needs {MIN_DAYS_PCT}+ days)'
                        ref = f'{kind} {r:g} {unit} ({sex}{", " + format(age, "g") + " y" if age else ", age not given: 19-30"})' + pct
                    else:
                        ref = f'{kind} {m_:g} (male) / {f_:g} (female) {unit}'
                ref = (ref + ' ' + DRI_NOTE.get(k, '')).strip()
                mrows.append([esc(lab), f'{num(val)} {esc(unit)}' if val is not None else 'not computed', esc(ref)])
            out.append(render.table(['Nutrient', 'This day', 'Dietary Reference Intake by sex and age (context only)'], mrows))
            if app:
                if app['notes']:
                    out.append('<h3>Notes from the app day</h3><ul>' + ''.join(f'<li>{esc(x)}</li>' for x in app['notes']) + '</ul>')
                continue
            out.append('<h3>Foods entered</h3>')
            out.append(render.table(['Food (USDA FoodData Central)', 'Grams', 'Energy', 'Carb', 'Protein', 'Fat'],
                                    [[f'{esc(f["name"])} <small>FDC {esc(f["fdc_id"])}</small>', f'{f["grams"]:g}',
                                      f'{num(f["n"].get("energy_kcal"))} kcal', f'{num(f["n"].get("carb_g"))} g',
                                      f'{num(f["n"].get("protein_g"))} g', f'{num(f["n"].get("fat_g"))} g'] for f in d['foods']]))
        if all(s['detail']['entry'].get('weigh_in') for s in a['sessions']):
            out.append('<div class="card"><strong>Not a diagnosis.</strong> Body fat % from a scale is an estimate: the trend over '
                       'weeks says more than one reading. Questions about weight, energy availability or eating habits belong with '
                       'a sports dietitian or doctor.</div>')
            return ''.join(out)
        out.append('<div class="card"><strong>Not a diagnosis.</strong> One day of eating is not usual intake; reference '
                   'intakes and sport ranges are shown for context. Each value is compared with this athlete\'s own earlier '
                   'days. Questions about energy availability, deficiencies or eating habits belong with a sports dietitian '
                   'or doctor.</div>')
        return ''.join(out)


ADAPTER = NutritionAdapter()
