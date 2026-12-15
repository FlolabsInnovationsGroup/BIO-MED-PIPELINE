"""P07 days from nutrition apps (owner 2026-12-14: "a connector that can pull micro, macro, hydration and other data").

Food apps already add up each day themselves, so an app day arrives as day totals, not as foods with grams. This module
turns what the apps give into one P07 entry per day ({"atlas_entry": "p07.intake/1", ..., "app_totals": {...}}), the
same shape for every route:

  Google Health API (connectors/googlehealth.py)   nutrition-log + hydration-log + weight; this is where Fitbit food
                                                   logs and the apps that write to Health Connect or Apple Health
                                                   (MyFitnessPal, Cronometer, ...) end up for an athlete who uses the
                                                   Google Health app
  Intervals.icu wellness (connectors/intervals.py) kcalConsumed, carbohydrates, protein, fatTotal (macros only)
  Nutrition app CSV (read_csv)                     Cronometer "Daily Nutrition" / "Servings" exports and any CSV whose
                                                   columns name the nutrient and its unit, e.g. "Iron (mg)"
  Apple Health export (read_apple_health)          the Dietary* records, from whichever app wrote them

Rules that keep the numbers honest (the same ideas as the typed days in nutrition.py):
- A nutrient an app does not report is UNKNOWN, never zero. When logs without the nutrient carry more than 10 % of the
  day's energy, the nutrient is not given for that day.
- One app per day: when two apps logged the same day (e.g. MyFitnessPal and Fitbit both writing to Google Health),
  the app with the most energy that day is used and the other is named in a note, so nothing is counted twice.
- Only finished days: today's log is still growing, so it is not sent.
- A unit the Atlas cannot convert safely (vitamin A or E in IU, % of daily value) is left out, never guessed.
- App days are compared only with app days from the same route (each route is its own protocol), never with typed
  USDA days: different food databases give different values for the same food.
"""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import hashlib
import io
import json
import re
import zipfile
from xml.etree import ElementTree as ET

from . import foods

UNITS = {k: u for k, _, _, u in foods.NUTRIENTS}
UNITS.update({'fluid_ml': 'ml', 'total_water_ml': 'ml'})
NUTRIENT_KEYS = [k for k in foods.KEYS if k != 'water_g']
APP_KEYS = NUTRIENT_KEYS + ['fluid_ml', 'total_water_ml']
MISSING_SHARE = 0.10
MAX_VALUE = {'energy_kcal': 20000, 'fluid_ml': 20000, 'total_water_ml': 25000}   # per day; anything above is a logging error
# Values that mean different things in different apps (RAE vs older IU conversions, alpha-tocopherol vs all forms,
# folate vs dietary folate equivalents): shown, but not set against a reference intake.
LOOSE = {'vit_a_ug', 'vit_e_mg', 'folate_dfe_ug'}

ROUTES = {   # route id: (name, what it can give)
    'googlehealth': ('Google Health', 'macros, vitamins, minerals, caffeine, drinks logged, weight'),
    'intervals': ('Intervals.icu', 'energy, carbohydrate, protein and fat'),
    'cronometer': ('Cronometer export', 'macros, vitamins, minerals, caffeine, total water'),
    'nutrition_csv': ('Nutrition app CSV', 'the nutrients its columns name with a unit'),
    'applehealth': ('Apple Health export', 'what the food app wrote to Apple Health, incl. water logged'),
}


class NutritionFileError(ValueError):
    pass


# ------------------------------------------------------------------ units
_MASS_G = {'g': 0, 'mg': -3, 'µg': -6, 'ug': -6, 'mcg': -6, 'μg': -6}     # powers of ten


def convert(value, unit: str, key: str):
    """value in `unit` -> the Atlas unit of `key`, or None when it cannot be converted safely."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v or v < 0:
        return None
    u = (unit or '').strip().lower().replace('μ', 'µ')
    target = UNITS[key]
    if key == 'energy_kcal':
        f = {'kcal': 1.0, 'cal': 1.0, 'kj': 1 / 4.184}.get(u)   # Apple's "Cal" is the food calorie (kcal)
        return v * f if f else None
    if target == 'ml':
        f = {'ml': 1.0, 'l': 1000.0, 'g': 1.0, 'cl': 10.0, 'dl': 100.0}.get(u)   # water: 1 g = 1 ml
        return v * f if f else None
    if u == 'iu':
        return v / 40.0 if key == 'vit_d_ug' else None    # 1 µg vitamin D = 40 IU; A and E IU depend on the form
    if u not in _MASS_G:
        return None
    tu = {'g': 'g', 'mg': 'mg', 'µg': 'µg'}[target]
    k = _MASS_G[u] - _MASS_G[tu]
    return v * 10 ** k if k >= 0 else v / 10 ** -k


# ------------------------------------------------------------------ day building
def day_totals(logs: list[dict]) -> tuple[dict, list[str], list[str], str]:
    """logs: [{'app': name, 'values': {key: value in Atlas units}}] for ONE day -> (totals, unknown keys, notes, app used).

    One app per day (the one with the most energy); a nutrient is unknown when logs without it carry > 10 % of the
    day's energy (or of the logs, when no log has energy)."""
    notes = []
    all_logs = logs
    by_app: dict[str, list[dict]] = {}
    for x in logs:
        if any(k in x['values'] for k in NUTRIENT_KEYS):
            by_app.setdefault(x.get('app') or 'app', []).append(x)
    keep = ''
    if by_app:
        def kcal(a):
            return sum((x['values'].get('energy_kcal') or 0) for x in by_app[a])
        keep = max(sorted(by_app), key=kcal)
        if len(by_app) > 1:
            others = sorted(a for a in by_app if a != keep)
            notes.append(f'Food was logged in more than one app this day; {keep} was used (most energy) and '
                         f'{", ".join(others)} left out so nothing is counted twice.')
    food_logs = by_app.get(keep, [])
    energy = [x['values'].get('energy_kcal') or 0 for x in food_logs]
    tot_e = sum(energy)
    totals, unknown = {}, []
    for k in NUTRIENT_KEYS:
        have = [x['values'][k] for x in food_logs if x['values'].get(k) is not None]
        if not have:
            unknown.append(k)
            continue
        if tot_e > 0:
            miss = sum(e for x, e in zip(food_logs, energy) if x['values'].get(k) is None) / tot_e
        else:
            miss = sum(1 for x in food_logs if x['values'].get(k) is None) / len(food_logs)
        if miss > MISSING_SHARE:
            unknown.append(k)
            continue
        totals[k] = sum(have)
    for k in ('fluid_ml', 'total_water_ml'):      # drinks: the app with the most logged (a water app may differ from the food app)
        per_app: dict[str, float] = {}
        for x in all_logs:
            if x['values'].get(k) is not None:
                per_app[x.get('app') or 'app'] = per_app.get(x.get('app') or 'app', 0.0) + x['values'][k]
        if per_app:
            best = max(sorted(per_app), key=per_app.get)
            totals[k] = per_app[best]
            if len(per_app) > 1:
                notes.append(f'Water was logged in more than one app; {best} was used so nothing is counted twice.')
    for k, v in list(totals.items()):
        if v > MAX_VALUE.get(k, float('inf')):
            notes.append(f'{k} {v:.0f} per day is not plausible and was left out (logging error?).')
            totals.pop(k)
            unknown.append(k)
    return totals, unknown, notes, keep


def entry(date: str, route: str, totals: dict, unknown: list[str], *, apps: list[str], logs: int, notes: list[str],
          body_mass_kg=None, body_fat_pct=None, synthetic=False) -> dict:
    """One P07 app day (the atlas_form tag with protocol and label is added by the caller)."""
    return {'atlas_entry': 'p07.intake/1', 'date': date, 'body_mass_kg': round(body_mass_kg, 2) if body_mass_kg else None,
            'body_fat_pct': body_fat_pct, 'body_fat_method': 'bia_scale' if body_fat_pct is not None else '',
            'sex': '', 'age': None, 'training_kcal': None, 'day_type': 'not_given',
            'app': {'route': route, 'route_name': ROUTES[route][0], 'apps': sorted(set(apps)), 'logs': logs,
                    'notes': notes[:10]},
            'app_totals': {k: round(v, 4) for k, v in totals.items()},
            'app_unknown': sorted(set(unknown)), 'synthetic': bool(synthetic)}


def label(e: dict) -> str:
    t = e['app_totals']
    bits = [f'{t["energy_kcal"]:.0f} kcal' if t.get('energy_kcal') is not None else '',
            f'{t["fluid_ml"] / 1000:.1f} L drinks' if t.get('fluid_ml') is not None else '',
            f'{e["body_mass_kg"]:g} kg' if e.get('body_mass_kg') else '']
    return f'{e["app"]["route_name"]} day {e["date"]} · ' + ' · '.join(b for b in bits if b)


def protocol(route: str) -> str:
    return f'app_{route}'


def digest(e: dict) -> str:
    body = {k: e[k] for k in ('date', 'body_mass_kg', 'app_totals', 'app_unknown')}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:20]


def nearest_weight(weights: dict[str, float], date: str, days: int = 7):
    """The weigh-in on `date`, else the latest in the `days` before it (body mass moves slowly; per-kg values need one)."""
    d = dt.date.fromisoformat(date)
    for i in range(days + 1):
        w = weights.get((d - dt.timedelta(days=i)).isoformat())
        if w:
            return w
    return None


# ------------------------------------------------------------------ CSV exports (Cronometer and others)
_NAMES = {   # lower-case column name without the unit -> key
    'energy': 'energy_kcal', 'calories': 'energy_kcal', 'energy consumed': 'energy_kcal',
    'protein': 'protein_g', 'carbs': 'carb_g', 'carbohydrate': 'carb_g', 'carbohydrates': 'carb_g',
    'total carbohydrate': 'carb_g', 'total carbs': 'carb_g', 'fat': 'fat_g', 'total fat': 'fat_g',
    'saturated': 'sat_fat_g', 'saturated fat': 'sat_fat_g', 'fiber': 'fibre_g', 'fibre': 'fibre_g',
    'dietary fiber': 'fibre_g', 'sugars': 'sugars_g', 'sugar': 'sugars_g', 'total sugars': 'sugars_g',
    'caffeine': 'caffeine_mg', 'calcium': 'calcium_mg', 'iron': 'iron_mg', 'magnesium': 'magnesium_mg',
    'phosphorus': 'phosphorus_mg', 'potassium': 'potassium_mg', 'sodium': 'sodium_mg', 'zinc': 'zinc_mg',
    'copper': 'copper_mg', 'selenium': 'selenium_ug', 'vitamin a': 'vit_a_ug', 'vitamin c': 'vit_c_mg',
    'vitamin d': 'vit_d_ug', 'vitamin e': 'vit_e_mg', 'vitamin k': 'vit_k_ug',
    'b1 (thiamine)': 'thiamin_mg', 'thiamine': 'thiamin_mg', 'thiamin': 'thiamin_mg', 'vitamin b1': 'thiamin_mg',
    'b2 (riboflavin)': 'riboflavin_mg', 'riboflavin': 'riboflavin_mg', 'vitamin b2': 'riboflavin_mg',
    'b3 (niacin)': 'niacin_mg', 'niacin': 'niacin_mg', 'vitamin b3': 'niacin_mg',
    'b6 (pyridoxine)': 'vit_b6_mg', 'vitamin b6': 'vit_b6_mg', 'folate': 'folate_dfe_ug',
    'b12 (cobalamin)': 'vit_b12_ug', 'vitamin b12': 'vit_b12_ug',
    'water': 'total_water_ml',          # Cronometer's water counts water in food AND drinks
    'water logged': 'fluid_ml', 'drinks': 'fluid_ml', 'hydration': 'fluid_ml',
}
_DATE_COLS = ('day', 'date')
_UNIT_RE = re.compile(r'^(.*?)\s*\(([^()]*)\)\s*$')


def _split(col: str) -> tuple[str, str | None]:
    """'Iron (mg)' -> ('iron', 'mg'); 'B12 (Cobalamin) (µg)' -> ('b12 (cobalamin)', 'µg'); 'Calories' -> ('calories', None)."""
    c = col.strip().strip('﻿')
    m = _UNIT_RE.match(c)
    if m and m.group(2).strip().lower().replace('μ', 'µ') in {'g', 'mg', 'µg', 'ug', 'mcg', 'kcal', 'kj', 'iu', 'ml', 'l', 'cal', '%'}:
        return m.group(1).strip().lower(), m.group(2).strip()
    return c.lower(), None


def _date(s: str) -> str | None:
    s = (s or '').strip()[:10].replace('/', '-')
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError:
        return None


def csv_columns(header: list[str]) -> dict[str, tuple[str, str]]:
    """column -> (key, unit) for the columns the Atlas can read safely."""
    out = {}
    for col in header:
        name, unit = _split(col)
        key = _NAMES.get(name)
        if not key:
            continue
        if unit is None:
            if key != 'energy_kcal':
                continue                       # a nutrient column without a unit is never guessed
            unit = 'kcal'
        if unit == '%' or convert(1, unit, key) is None:
            continue
        if key in out.values() and key != 'energy_kcal':
            continue
        out[col] = (key, unit)
    return out


def looks_like_nutrition_csv(head: bytes) -> bool:
    try:
        first = head.decode('utf-8-sig', errors='replace').splitlines()[0]
    except IndexError:
        return False
    cols = next(csv.reader([first]), [])
    names = {c.strip().strip('﻿').lower() for c in cols}
    found = csv_columns(cols)
    keys = {k for k, _ in found.values()}
    return bool(names & set(_DATE_COLS)) and 'energy_kcal' in keys and len(keys) >= 3


def read_csv(name: str, data: bytes, today: dt.date | None = None) -> tuple[str, dict[str, dict], list[str]]:
    """A nutrition app's CSV export -> (route, {date: entry}, notes). Rows of the same date are one day's logs (Cronometer
    "Servings"), or the day itself (Cronometer "Daily Nutrition"). Today and later are left out (not finished)."""
    text = data.decode('utf-8-sig', errors='replace')
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise NutritionFileError('The CSV has no rows.')
    header = list(rows[0].keys())
    cols = csv_columns(header)
    if 'energy_kcal' not in {k for k, _ in cols.values()}:
        raise NutritionFileError('The CSV has no energy column (e.g. "Energy (kcal)").')
    dcol = next((c for c in header if c.strip().strip('﻿').lower() in _DATE_COLS), None)
    if dcol is None:
        raise NutritionFileError('The CSV has no "Day" or "Date" column.')
    names = {c.strip().lower() for c in header}
    route = 'cronometer' if ('food name' in names and 'group' in names) or 'completed' in names or \
        any(c.lower().startswith('b12 (cobalamin)') for c in header) else 'nutrition_csv'
    app = 'Cronometer' if route == 'cronometer' else (name.rsplit('/', 1)[-1] or 'CSV')
    today = today or dt.date.today()
    days: dict[str, list[dict]] = {}
    incomplete, bad_dates = set(), 0
    for r in rows:
        d = _date(r.get(dcol) or '')
        if not d:
            bad_dates += 1
            continue
        vals = {}
        for col, (k, u) in cols.items():
            raw = (r.get(col) or '').strip()       # a decimal comma or thousands separator is not guessed: the cell is skipped
            if raw == '':
                continue
            v = convert(raw, u, k)
            if v is not None:
                vals[k] = v
        if not vals:
            continue
        if str(r.get('Completed') or '').strip().lower() == 'false':
            incomplete.add(d)
        days.setdefault(d, []).append({'app': app, 'values': vals})
    notes = []
    if bad_dates:
        notes.append(f'{bad_dates} row(s) without a date in YYYY-MM-DD form were skipped.')
    out = {}
    for d in sorted(days):
        if dt.date.fromisoformat(d) >= today:
            notes.append(f'{d} left out: the day is not finished yet.')
            continue
        tot, unk, n, _ = day_totals(days[d])
        if d in incomplete:
            n.append('The app marks this day as not completed: the log may be missing food.')
        if not tot.get('energy_kcal'):
            continue
        out[d] = entry(d, route, tot, unk, apps=[app], logs=len(days[d]) if len(days[d]) > 1 else 0, notes=n,
                       synthetic='synthetic' in name.lower())
    if not out:
        raise NutritionFileError('No finished day with food in this CSV.')
    return route, out, notes


# ------------------------------------------------------------------ Apple Health export (Dietary* records)
HK = {
    'DietaryEnergyConsumed': 'energy_kcal', 'DietaryProtein': 'protein_g', 'DietaryCarbohydrates': 'carb_g',
    'DietaryFatTotal': 'fat_g', 'DietaryFatSaturated': 'sat_fat_g', 'DietaryFiber': 'fibre_g', 'DietarySugar': 'sugars_g',
    'DietaryCaffeine': 'caffeine_mg', 'DietaryCalcium': 'calcium_mg', 'DietaryIron': 'iron_mg',
    'DietaryMagnesium': 'magnesium_mg', 'DietaryPhosphorus': 'phosphorus_mg', 'DietaryPotassium': 'potassium_mg',
    'DietarySodium': 'sodium_mg', 'DietaryZinc': 'zinc_mg', 'DietaryCopper': 'copper_mg', 'DietarySelenium': 'selenium_ug',
    'DietaryVitaminA': 'vit_a_ug', 'DietaryVitaminC': 'vit_c_mg', 'DietaryVitaminD': 'vit_d_ug', 'DietaryVitaminE': 'vit_e_mg',
    'DietaryVitaminK': 'vit_k_ug', 'DietaryThiamin': 'thiamin_mg', 'DietaryRiboflavin': 'riboflavin_mg',
    'DietaryNiacin': 'niacin_mg', 'DietaryVitaminB6': 'vit_b6_mg', 'DietaryFolate': 'folate_dfe_ug',
    'DietaryVitaminB12': 'vit_b12_ug', 'DietaryWater': 'fluid_ml',
}
_HK_PREFIX = 'HKQuantityTypeIdentifier'


def _apple_xml(data):
    """bytes or a binary file object (a multi-GB export is streamed, never read whole)."""
    fh = io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data
    fh.seek(0)
    sig = fh.read(2)
    fh.seek(0)
    if sig == b'PK':
        zf = zipfile.ZipFile(fh)
        names = [n for n in zf.namelist() if n.lower().endswith('export.xml') and 'cda' not in n.lower()]
        if not names:
            raise NutritionFileError('This zip has no Apple Health export.xml.')
        return zf.open(names[0])
    return contextlib.nullcontext(fh)       # the caller's file stays open


def is_apple_health(head: bytes) -> bool:
    return b'HealthData' in head or b'HKQuantityTypeIdentifier' in head or b'apple_health_export' in head


def read_apple_health(data, today: dt.date | None = None, max_days: int = 28, synthetic: bool = False) -> tuple[dict[str, dict], list[str]]:
    """Apple Health export.zip / export.xml -> ({date: entry}, notes): Dietary* records summed per local day and app,
    weigh-ins (BodyMass) for the per-kg values. The newest `max_days` finished days."""
    today = today or dt.date.today()
    per: dict[str, dict[str, dict[str, float]]] = {}     # date -> app -> key -> sum
    weights: dict[str, float] = {}
    with _apple_xml(data) as fh:
        for _, el in ET.iterparse(fh, events=('end',)):
            if el.tag != 'Record':
                if el.tag == 'MetadataEntry' and el.get('key') == 'SYNTHETIC':
                    synthetic = True
                continue
            t = (el.get('type') or '').replace(_HK_PREFIX, '')
            if t == 'BodyMass':
                kg = convert_mass_kg(el.get('value'), el.get('unit'))
                d = (el.get('startDate') or '')[:10]
                if kg and _date(d):
                    weights[d] = kg
            elif t in HK:
                k = HK[t]
                d = _date((el.get('startDate') or '')[:10])
                v = convert(el.get('value'), el.get('unit') or '', k)
                if d and v is not None:
                    app = el.get('sourceName') or 'app'
                    slot = per.setdefault(d, {}).setdefault(app, {})
                    slot[k] = slot.get(k, 0.0) + v
            el.clear()
    if not per:
        raise NutritionFileError('This Apple Health export has no food or water records (Dietary...). Is a food app '
                                 'allowed to write nutrition to Apple Health?')
    notes = []
    days = sorted(d for d in per if dt.date.fromisoformat(d) < today)
    if len(days) > max_days:
        notes.append(f'Only the newest {max_days} days were taken ({len(days) - max_days} older days left out).')
        days = days[-max_days:]
    out = {}
    for d in days:
        # Each app's day is one "log": Apple keeps samples, not foods, so the 10 % rule works per app, not per food.
        logs = [{'app': app, 'values': vals} for app, vals in per[d].items()]
        tot, unk, n, used = day_totals(logs)
        if not tot.get('energy_kcal') and not tot.get('fluid_ml'):
            continue
        out[d] = entry(d, 'applehealth', tot, unk, apps=[used] if used else sorted(per[d]), logs=0,
                       notes=n, body_mass_kg=nearest_weight(weights, d), synthetic=synthetic)
    return out, notes


def convert_mass_kg(value, unit):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    f = {'kg': 1.0, 'lb': 0.45359237, 'g': 1e-3, 'st': 6.35029318}.get((unit or '').strip().lower())
    kg = v * f if f else None
    return kg if kg and 25 <= kg <= 250 else None
