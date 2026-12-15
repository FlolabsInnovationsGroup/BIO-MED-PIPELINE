"""SYNTHETIC Health Flo lab reports (owner 2026-12-15): a full health panel as a US-style lab PDF, for tests and the demo
athlete. No real patient, no real laboratory; the printed ranges are illustrative, not a laboratory's.

The demo story (SYNTHETIC): three steady baseline draws, then a test draw after a hard block where ferritin and free T3
fall, CK, AST and hs-CRP rise, and everything else stays usual. It is there to show the pictures and the wording; it
says nothing about a real person.
"""
from __future__ import annotations

import random
from datetime import date

from .labpdf import write_text_pdf

# key -> (printed name, unit, printed range, male value, female value, day-to-day spread)
PANEL = {
    'haemoglobin': ('Hemoglobin', 'g/dL', '13.2-17.1', 15.1, 13.4, 0.3),
    'haematocrit': ('Hematocrit', '%', '38.5-50.0', 44.5, 40.0, 0.8),
    'red_cells': ('RBC', 'x10E6/uL', '4.20-5.80', 5.0, 4.5, 0.1),
    'mcv': ('MCV', 'fL', '80-100', 89.0, 89.0, 0.8),
    'mch': ('MCH', 'pg', '27.0-33.0', 30.2, 29.8, 0.3),
    'rdw': ('RDW', '%', '11.0-15.0', 12.8, 13.0, 0.2),
    'white_cells': ('WBC', 'x10E3/uL', '3.8-10.8', 6.1, 6.3, 0.5),
    'neutrophils': ('Neutrophils (Absolute)', 'x10E3/uL', '1.5-7.8', 3.4, 3.6, 0.4),
    'lymphocytes': ('Lymphocytes (Absolute)', 'x10E3/uL', '0.85-3.90', 2.0, 2.1, 0.2),
    'platelets': ('Platelet Count', 'x10E3/uL', '140-400', 245, 260, 15),
    'ferritin': ('Ferritin', 'ng/mL', '38-380', 82, 48, 5),
    'serum_iron': ('Iron, Total', 'mcg/dL', '50-180', 105, 95, 9),
    'tibc': ('Iron Binding Capacity', 'mcg/dL', '250-425', 320, 340, 10),
    'glucose_fasting': ('Glucose, Fasting', 'mg/dL', '65-99', 86, 84, 3),
    'hba1c': ('Hemoglobin A1c', '%', '<5.7', 5.1, 5.1, 0.07),
    'total_cholesterol': ('Cholesterol, Total', 'mg/dL', '<200', 168, 176, 6),
    'hdl': ('HDL Cholesterol', 'mg/dL', '>39', 58, 66, 3),
    'triglycerides': ('Triglycerides', 'mg/dL', '<150', 78, 72, 8),
    'ldl': ('LDL-Cholesterol', 'mg/dL', '<100', 94, 96, 5),
    'apob': ('Apolipoprotein B', 'mg/dL', '<90', 78, 80, 4),
    'lpa': ('Lipoprotein (a)', 'nmol/L', '<75', 41, 41, 1),
    'creatinine': ('Creatinine', 'mg/dL', '0.60-1.26', 1.12, 0.86, 0.04),
    'cystatin_c': ('Cystatin C', 'mg/L', '0.52-1.07', 0.82, 0.78, 0.03),
    'urea_nitrogen': ('Urea Nitrogen (BUN)', 'mg/dL', '7-25', 17, 15, 1.5),
    'urine_acr': ('Albumin/Creatinine Ratio, Random Urine', 'mg/g', '<30', 8, 9, 2),
    'alt': ('ALT', 'U/L', '9-46', 24, 18, 3),
    'ast': ('AST', 'U/L', '10-40', 27, 22, 3),
    'ggt': ('GGT', 'U/L', '3-70', 19, 15, 2),
    'alp': ('Alkaline Phosphatase', 'U/L', '36-130', 71, 64, 5),
    'bilirubin': ('Bilirubin, Total', 'mg/dL', '0.2-1.2', 0.7, 0.6, 0.08),
    'albumin': ('Albumin', 'g/dL', '3.6-5.1', 4.6, 4.5, 0.1),
    'sodium': ('Sodium', 'mmol/L', '135-146', 140, 140, 1),
    'potassium': ('Potassium', 'mmol/L', '3.5-5.3', 4.3, 4.2, 0.15),
    'chloride': ('Chloride', 'mmol/L', '98-110', 102, 102, 1),
    'bicarbonate': ('Carbon Dioxide, Total', 'mmol/L', '20-32', 26, 25, 1),
    'calcium': ('Calcium', 'mg/dL', '8.6-10.3', 9.6, 9.5, 0.15),
    'magnesium': ('Magnesium', 'mg/dL', '1.5-2.5', 2.1, 2.0, 0.07),
    'tsh': ('TSH', 'mIU/L', '0.40-4.50', 1.8, 2.0, 0.25),
    'free_t4': ('T4, Free', 'ng/dL', '0.8-1.8', 1.25, 1.2, 0.06),
    'free_t3': ('T3, Free', 'pg/mL', '2.3-4.2', 3.3, 3.1, 0.12),
    'c_reactive_protein': ('C-Reactive Protein, Cardiac (hs-CRP)', 'mg/L', '<1.0', 0.5, 0.6, 0.08),
    'creatine_kinase': ('CK, Total', 'U/L', '44-196', 180, 120, 22),
    '25_oh_vitamin_d': ('Vitamin D, 25-OH, Total', 'ng/mL', '30-100', 36, 34, 2),
    'b12': ('Vitamin B12', 'pg/mL', '200-1100', 520, 540, 30),
    'folate': ('Folate, Serum', 'ng/mL', '>5.4', 12.5, 13.0, 0.9),
    'testosterone': ('Testosterone, Total, MS', 'ng/dL', '250-1100', 610, 32, 40),
    'shbg': ('Sex Hormone Binding Globulin', 'nmol/L', '10-50', 34, 62, 3),
    'oestradiol': ('Estradiol', 'pg/mL', '<=39', 27, 95, 3),
    'lh': ('LH', 'mIU/mL', '1.5-9.3', 4.6, 6.0, 0.5),
    'fsh': ('FSH', 'mIU/mL', '1.6-8.0', 3.9, 5.5, 0.4),
}
# The SYNTHETIC test-day story: change in multiples of the spread above (ferritin and free T3 down; CK, AST, hs-CRP up).
TEST_SHIFT = {'ferritin': -6.5, 'free_t3': -5.0, 'creatine_kinase': 14.0, 'ast': 5.0, 'c_reactive_protein': 30.0,
              'serum_iron': -2.0}
DECIMALS = {'g/dL': 1, '%': 1, 'x10E6/uL': 2, 'fL': 0, 'pg': 1, 'x10E3/uL': 1, 'mg/L': 2, 'nmol/L': 0, 'mIU/L': 2,
            'ng/dL': 2, 'pg/mL': 1, 'mmol/L': 1}


def _fmt(key: str, unit: str, v: float) -> float:
    if key in ('creatinine', 'bilirubin', 'free_t4', 'tsh', 'c_reactive_protein', 'cystatin_c'):
        return round(v, 2)
    if key in ('hba1c', 'albumin', 'calcium', 'magnesium', 'potassium', 'free_t3', 'folate', 'haemoglobin', 'mch', 'rdw',
               'white_cells', 'neutrophils', 'lymphocytes', 'lh', 'fsh', 'haematocrit'):
        return round(v, 1)
    if key == 'red_cells':
        return round(v, 2)
    return float(round(v))


def draw_values(sex: str, seed: int, test: bool = False) -> dict:
    rnd = random.Random(seed)
    out = {}
    for k, (_, unit, _, m, f, sd) in PANEL.items():
        v = (m if sex == 'male' else f) + rnd.gauss(0, sd * 0.8)
        if test:
            v += TEST_SHIFT.get(k, 0.0) * sd
        out[k] = _fmt(k, unit, max(v, sd))
    return out


def health_pdf(when: date, sex: str, values: dict, patient: str = 'SYNTHETIC ATHLETE', collected: str = '07:35',
               age: int = 27) -> bytes:
    """A US-style SYNTHETIC lab report over as many pages as needed: name, result and flag, units, reference interval."""
    pages, L = [], []

    def t(x, y, s, size=9):
        L.append((x, y, size, s))

    def head(first: bool):
        t(40, 800, 'SYNTHETIC LAB REPORT - generated by Atlas for testing. Not a real patient or laboratory.', 8)
        t(40, 775, 'ATLAS SYNTHETIC LAB  (demo, Health Flo panel)', 13)
        if first:
            t(40, 752, f'Patient: {patient}'); t(330, 752, f'Sex: {"Male" if sex == "male" else "Female"}'); t(460, 752, f'Age: {age}')
            # month written as a word: 12/01/2026 could be 12 January or 1 December, and the reader never guesses
            t(40, 738, f'Date Collected: {when.strftime("%b %d, %Y")} {collected}'); t(330, 738, 'Fasting: Yes')
            t(40, 724, f'Date Reported: {when.strftime("%b %d, %Y")}')
        t(40, 690, 'Test'); t(260, 690, 'Result and Flag'); t(370, 690, 'Units'); t(450, 690, 'Reference Interval')

    head(True)
    y = 690
    for k, v in values.items():
        name, unit, rng = PANEL[k][0], PANEL[k][1], PANEL[k][2]
        y -= 16
        if y < 100:
            t(40, 80, 'Values are SYNTHETIC. Reference ranges in this demo report are illustrative.', 7)
            pages.append(L)
            L = []
            head(False)
            y = 674
        t(40, y, name[:44]); t(260, y, f'{v:g}'); t(370, y, unit); t(450, y, rng)
    t(40, 80, 'Values are SYNTHETIC. Reference ranges in this demo report are illustrative.', 7)
    pages.append(L)
    return write_text_pdf(pages)


def demo_reports(sex: str = 'male', base_dates=(date(2026, 9, 8), date(2026, 10, 6), date(2026, 11, 3)),
                 test_date: date = date(2026, 12, 1)) -> list[tuple[str, date, bytes]]:
    """[(role, date, pdf bytes)]: three baseline draws and one test draw (SYNTHETIC)."""
    out = [('baseline', d, health_pdf(d, sex, draw_values(sex, 100 + i))) for i, d in enumerate(base_dates)]
    out.append(('testing', test_date, health_pdf(test_date, sex, draw_values(sex, 200, test=True))))
    return out
