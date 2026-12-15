"""SYNTHETIC nutrition-app exports for the P07 app-day tests (owner 2026-12-14). Made-up numbers, no real person.

- cronometer_dailysummary_SYNTHETIC.csv: one row per day, columns as Cronometer's "Daily Nutrition" export names them
  (nutrient + unit in brackets). Column list reconstructed from public descriptions, NOT from a real export.
- apple_health_export_SYNTHETIC.xml: Dietary* and BodyMass records the way Apple's export.xml writes them; two food
  apps on one day to test the one-app-per-day rule.
Run: python scripts/make_nutrition_app_fixtures.py (from neurobuddy-coach/).
"""
import csv
import random
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / 'backend' / 'atlas' / 'fixtures' / 'nutrition_apps'
HEAD = ['Date', 'Energy (kcal)', 'Alcohol (g)', 'Caffeine (mg)', 'Water (g)', 'B1 (Thiamine) (mg)', 'B2 (Riboflavin) (mg)',
        'B3 (Niacin) (mg)', 'B5 (Pantothenic Acid) (mg)', 'B6 (Pyridoxine) (mg)', 'B12 (Cobalamin) (µg)', 'Folate (µg)',
        'Vitamin A (IU)', 'Vitamin C (mg)', 'Vitamin D (IU)', 'Vitamin E (mg)', 'Vitamin K (µg)', 'Calcium (mg)',
        'Copper (mg)', 'Iron (mg)', 'Magnesium (mg)', 'Manganese (mg)', 'Phosphorus (mg)', 'Potassium (mg)',
        'Selenium (µg)', 'Sodium (mg)', 'Zinc (mg)', 'Carbs (g)', 'Fiber (g)', 'Starch (g)', 'Sugars (g)', 'Net Carbs (g)',
        'Fat (g)', 'Cholesterol (mg)', 'Monounsaturated (g)', 'Polyunsaturated (g)', 'Saturated (g)', 'Trans-Fats (g)',
        'Omega-3 (g)', 'Omega-6 (g)', 'Protein (g)', 'Completed']


def cronometer():
    r = random.Random('cronometer')
    rows = []
    for i in range(1, 9):                      # 2026-11-01 .. 2026-11-08
        kcal = 2600 + r.randint(-200, 200)
        row = {'Date': f'2026-11-{i:02d}', 'Energy (kcal)': kcal, 'Alcohol (g)': 0, 'Caffeine (mg)': 180, 'Water (g)': 3100 + 20 * i,
               'B1 (Thiamine) (mg)': 1.8, 'B2 (Riboflavin) (mg)': 2.1, 'B3 (Niacin) (mg)': 28, 'B5 (Pantothenic Acid) (mg)': 6,
               'B6 (Pyridoxine) (mg)': 2.4, 'B12 (Cobalamin) (µg)': 5.1, 'Folate (µg)': 520, 'Vitamin A (IU)': 9000,
               'Vitamin C (mg)': 140, 'Vitamin D (IU)': 400, 'Vitamin E (mg)': 12, 'Vitamin K (µg)': 160, 'Calcium (mg)': 1100,
               'Copper (mg)': 1.6, 'Iron (mg)': 16 + i * .1, 'Magnesium (mg)': 450, 'Manganese (mg)': 4, 'Phosphorus (mg)': 1650,
               'Potassium (mg)': 4100, 'Selenium (µg)': 120, 'Sodium (mg)': 2500, 'Zinc (mg)': 13, 'Carbs (g)': round(kcal * .5 / 4),
               'Fiber (g)': 35, 'Starch (g)': 150, 'Sugars (g)': 90, 'Net Carbs (g)': round(kcal * .5 / 4) - 35,
               'Fat (g)': round(kcal * .3 / 9), 'Cholesterol (mg)': 300, 'Monounsaturated (g)': 30, 'Polyunsaturated (g)': 18,
               'Saturated (g)': 25, 'Trans-Fats (g)': .5, 'Omega-3 (g)': 2.1, 'Omega-6 (g)': 14, 'Protein (g)': 150,
               'Completed': 'true' if i != 3 else 'false'}
        if i == 4:
            row['Selenium (µg)'] = ''          # not reported this day: unknown, never zero
        rows.append(row)
    with open(OUT / 'cronometer_dailysummary_SYNTHETIC.csv', 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, HEAD)
        w.writeheader()
        w.writerows(rows)


def rec(t, unit, value, day, hh, src='Cronometer'):
    return (f'<Record type="HKQuantityTypeIdentifier{t}" sourceName="{src}" sourceVersion="1" unit="{unit}" '
            f'creationDate="{day} {hh}:05:00 +0100" startDate="{day} {hh}:00:00 +0100" endDate="{day} {hh}:00:00 +0100" value="{value}"/>')


def apple():
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<!-- SYNTHETIC Apple Health export for the Atlas tests -->',
             '<HealthData locale="en_GB">', ' <ExportDate value="2026-11-10 08:00:00 +0100"/>',
             ' <Me HKCharacteristicTypeIdentifierBiologicalSex="HKBiologicalSexNotSet"/>']
    for i in range(1, 6):
        d = f'2026-11-{i:02d}'
        for hh, k in ((8, 0.3), (13, 0.4), (19, 0.3)):
            lines += [rec('DietaryEnergyConsumed', 'kcal', 2700 * k, d, hh), rec('DietaryProtein', 'g', 150 * k, d, hh),
                      rec('DietaryCarbohydrates', 'g', 340 * k, d, hh), rec('DietaryFatTotal', 'g', 90 * k, d, hh),
                      rec('DietaryIron', 'mg', 17 * k, d, hh), rec('DietaryVitaminD', 'mcg', 8 * k, d, hh),
                      rec('DietaryCalcium', 'mg', 1000 * k, d, hh)]
        lines += [rec('DietaryWater', 'mL', 750, d, h, 'WaterMinder') for h in (9, 12, 16)]
        lines.append(rec('BodyMass', 'kg', 71.0 - i * .1, d, 7, 'Withings'))
    # 2026-11-03: a second food app logged a snack: one app per day, so it is left out
    lines += [rec('DietaryEnergyConsumed', 'kcal', 300, '2026-11-03', 16, 'MyFitnessPal')]
    lines.append('</HealthData>')
    (OUT / 'apple_health_export_SYNTHETIC.xml').write_text('\n'.join(lines) + '\n', encoding='utf-8')


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    cronometer()
    apple()
