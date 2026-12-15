"""Health Flo marker list (owner 2026-12-15 21:06Z: "Build the full list"; every value is analysed by the P01
biomarkers pipeline). This file only holds data; biomarkers.py merges it into its CATALOGUE.

Per marker:
  name, aliases      how lab reports and the athlete form name it (matched as the whole, normalised name)
  unit, factors      the standard unit and fixed, published conversion factors (a pair (a, b) means a*value + b)
  loinc              LOINC codes (each checked 2026-12-15 against the NLM Clinical Tables LOINC service)
  system, tier       Health Flo grouping; tier core (guideline-backed, yearly), athlete (sports medicine, 2 to 4 times
                     a year), optional (weaker evidence: shown when a lab report has it, never asked for), body
  about              plain English: what it measures and what a high or low result MAY be related to (never a diagnosis)
  bands              guideline cut-points (first match wins: [op, threshold, label, level]; op None = everything else),
                     only where a named guideline sets them; band_source / band_note say which and when they apply
  due_days           how often Health Flo suggests re-testing (None = once in adulthood)

No standard population range is set here: Health Flo uses the lab's own printed range (labs print one with every
result). The 8 markers that already had a cited standard range keep it in biomarkers.py.

Sources (checked 2026-12-15):
  ADA      American Diabetes Association, Standards of Care in Diabetes 2026, section 2 (Diabetes Care 49 Suppl 1)
  ATP3     NCEP Adult Treatment Panel III, Circulation 2002;106:3143 (lipid classification)
  ACC26    2026 ACC/AHA dyslipidemia guideline (Lp(a) at least once in adulthood; 125 nmol/L or more = higher risk)
  KDIGO    KDIGO 2024 CKD guideline (GFR and albuminuria categories; cystatin C when muscle mass is unusual)
  BP25     2025 AHA/ACC high blood pressure guideline (same categories as 2017)
  AHACDC   Pearson et al. 2003, AHA/CDC statement on hs-CRP, Circulation 107:499
  NIHODS   NIH Office of Dietary Supplements, vitamin D fact sheet
  NGSP     NGSP master equation, NGSP % = 0.09148 x IFCC mmol/mol + 2.152 (ngsp.org)
  NKF      National Kidney Foundation, CKD-EPI 2021 creatinine and creatinine-cystatin C equations
  REDS     IOC consensus on REDs 2023 and the CAT2 tool, Br J Sports Med 57:1073 and 57:1109
  PEDLAR   Pedlar, Newell, Lewis 2019, Sports Med 49 Suppl 2:185 (blood biomarker profiling in sport)
"""
from __future__ import annotations

ADA = 'American Diabetes Association, Standards of Care in Diabetes 2026, section 2'
ATP3 = 'NCEP Adult Treatment Panel III (Circulation 2002;106:3143)'
ACC26 = '2026 ACC/AHA dyslipidemia guideline'
KDIGO = 'KDIGO 2024 chronic kidney disease guideline'
BP25 = '2025 AHA/ACC high blood pressure guideline'
AHACDC = 'AHA/CDC statement on hs-CRP (Pearson et al. 2003, Circulation 107:499)'
NIHODS = 'NIH Office of Dietary Supplements, vitamin D fact sheet'
LAB_ONLY = "No standard range is set by the Atlas: the lab's own printed range is used."

SYSTEMS = [
    ('blood_count', 'Blood count', 'Red cells carry oxygen; white cells fight infection; platelets stop bleeding.'),
    ('iron', 'Iron', 'Iron stores and the iron available to make red cells.'),
    ('sugar', 'Blood sugar', 'How the body handles sugar over days and months.'),
    ('lipids', 'Cholesterol and blood fats', 'The fats in the blood that relate to long-term heart and blood vessel health.'),
    ('kidney', 'Kidneys', 'How well the kidneys filter the blood.'),
    ('liver', 'Liver', 'Liver enzymes and proteins the liver makes.'),
    ('salts', 'Salts and minerals', 'Hydration, nerves, muscles and heart rhythm depend on these.'),
    ('thyroid', 'Thyroid', 'The thyroid sets the pace of the body\'s energy use.'),
    ('inflammation', 'Inflammation and muscle', 'Signs of inflammation and of muscle damage from training.'),
    ('vitamins', 'Vitamins', 'Vitamins for bone, red cells and energy.'),
    ('hormones', 'Hormones and energy availability', 'Hormones that drop when an athlete eats too little for the training.'),
    ('heart', 'Heart and circulation', 'Blood pressure and oxygen in the blood.'),
    ('body', 'Body', 'Body measurements linked to long-term health.'),
    ('other', 'Other markers', 'Markers with weaker or mixed evidence, shown when a lab report has them.'),
]

COUNT_9 = {'10^9/l': 1.0, '10^3/ul': 1.0, 'k/ul': 1.0, 'thou/ul': 1.0, 'thousand/ul': 1.0, '/nl': 1.0, '10^3/mm3': 1.0,
           'k/mm3': 1.0}
COUNT_12 = {'10^12/l': 1.0, '10^6/ul': 1.0, 'm/ul': 1.0, 'mil/ul': 1.0, 'million/ul': 1.0, '/pl': 1.0, '10^6/mm3': 1.0}
CHOL = {'mg/dl': 1.0, 'mmol/l': 38.67}          # cholesterol: 1 mmol/L = 38.67 mg/dL
ENZ = {'u/l': 1.0, 'iu/l': 1.0, 'ukat/l': 60.0}  # 1 ukat/L = 60 U/L


def _m(name, aliases, unit, factors, loinc, system, tier, about, due=365, **extra):
    return {'name': name, 'aliases': tuple(aliases), 'unit': unit, 'factors': factors, 'loinc': tuple(loinc),
            'system': system, 'tier': tier, 'about': about, 'due_days': due, 'source': extra.pop('source', LAB_ONLY),
            **extra}


NEW = {
    # ---------------------------------------------------------------- blood count (core)
    'haematocrit': _m('Haematocrit', ['haematocrit', 'hematocrit', 'hct', 'pcv', 'packed cell volume'], '%',
                      {'%': 1.0, 'l/l': 100.0}, ['4544-3'], 'blood_count', 'core',
                      'The share of the blood made up of red cells. Low may be related to anaemia or to the larger blood '
                      'volume that endurance training builds; high may be related to dehydration or altitude.'),
    'red_cells': _m('Red blood cells', ['red blood cells', 'red blood cell count', 'rbc', 'erythrocytes', 'red cell count',
                                        'rbc count'], '10^12/L', COUNT_12, ['789-8'], 'blood_count', 'core',
                    'How many red cells carry oxygen. Low may be related to anaemia or blood loss; high may be related '
                    'to dehydration or living at altitude.'),
    'mcv': _m('MCV (red cell size)', ['mcv', 'mean corpuscular volume', 'mean cell volume'], 'fL', {'fl': 1.0, 'um3': 1.0},
              ['787-2'], 'blood_count', 'core',
              'The average size of the red cells. Small cells may be related to low iron; large cells may be related to '
              'low vitamin B12 or folate, or to alcohol.'),
    'mch': _m('MCH (haemoglobin per red cell)', ['mch', 'mean corpuscular hemoglobin', 'mean corpuscular haemoglobin',
                                                 'mean cell haemoglobin', 'mean cell hemoglobin'], 'pg', {'pg': 1.0},
              ['785-6'], 'blood_count', 'core',
              'How much haemoglobin each red cell carries. Low may be related to low iron.'),
    'rdw': _m('RDW (red cell size spread)', ['rdw', 'rdw cv', 'red cell distribution width', 'red cell dist width'], '%',
              {'%': 1.0}, ['788-0'], 'blood_count', 'core',
              'How much red cell sizes differ. A rise can be an early sign of changing iron, B12 or folate status.'),
    'white_cells': _m('White blood cells', ['white blood cells', 'white blood cell count', 'wbc', 'leukocytes',
                                            'leucocytes', 'white cell count', 'wbc count'], '10^9/L', COUNT_9, ['6690-2'],
                      'blood_count', 'core',
                      'The infection-fighting cells. High may be related to infection, inflammation or a very recent '
                      'hard session; low may be related to a viral illness or heavy training blocks.'),
    'neutrophils': _m('Neutrophils', ['neutrophils', 'neutrophils absolute', 'absolute neutrophils', 'neutrophil count',
                                      'anc'], '10^9/L', COUNT_9, ['751-8'], 'blood_count', 'core',
                      'The white cells that respond first to bacterial infection. They rise for some hours after hard exercise.'),
    'lymphocytes': _m('Lymphocytes', ['lymphocytes', 'lymphocytes absolute', 'absolute lymphocytes', 'lymphocyte count'],
                      '10^9/L', COUNT_9, ['731-0'], 'blood_count', 'core',
                      'The white cells that respond to viruses. They can dip for a few hours after long, hard exercise.'),
    'platelets': _m('Platelets', ['platelets', 'platelet count', 'plt'], '10^9/L', COUNT_9, ['777-3'], 'blood_count', 'core',
                    'The cells that help blood clot. Results outside the lab range are worth showing to a doctor.'),
    # ---------------------------------------------------------------- iron (athlete)
    'serum_iron': _m('Iron', ['iron', 'serum iron', 'iron serum', 'iron total'], 'ug/dL', {'ug/dl': 1.0, 'umol/l': 5.585},
                     ['2498-4'], 'iron', 'athlete',
                     'Iron in the blood right now. It swings with meals, time of day and inflammation, so it is read '
                     'together with ferritin and transferrin saturation.', due=120),
    'tibc': _m('Iron binding capacity (TIBC)', ['tibc', 'total iron binding capacity', 'iron binding capacity'], 'ug/dL',
               {'ug/dl': 1.0, 'umol/l': 5.585}, ['2500-7'], 'iron', 'athlete',
               'How much iron the blood could carry. It tends to rise when iron stores run low.', due=120),
    'transferrin_saturation': _m('Transferrin saturation', ['transferrin saturation', 'iron saturation', 'tsat',
                                                            'iron sat', 'iron percent saturation'], '%', {'%': 1.0},
                                 ['2502-3'], 'iron', 'athlete',
                                 'The share of the iron carrier that is loaded with iron. Low may be related to iron '
                                 'deficiency; high may be related to iron overload and is worth showing to a doctor.', due=120),
    # ---------------------------------------------------------------- blood sugar (core)
    'glucose_fasting': _m('Glucose (fasting)', ['glucose fasting', 'fasting glucose', 'fasting plasma glucose', 'fpg',
                                                'glucose fasting plasma', 'fasting blood glucose'], 'mg/dL',
                          {'mg/dl': 1.0, 'mmol/l': 18.016}, ['1558-6'], 'sugar', 'core',
                          'Blood sugar after at least 8 hours without food. Higher values may be related to the body '
                          'handling sugar less well; one result is never a diagnosis.',
                          bands=[['<', 100, 'Below the prediabetes range', 'ok'],
                                 ['<', 126, 'In the prediabetes range (100 to 125 mg/dL)', 'watch'],
                                 [None, None, 'In the diabetes range (126 mg/dL or more): needs a repeat test to confirm', 'act']],
                          band_source=ADA, band_note='Applies to a fasting sample only.'),
    'glucose': _m('Glucose', ['glucose', 'glucose serum', 'glucose plasma', 'blood glucose', 'glucose random'], 'mg/dL',
                  {'mg/dl': 1.0, 'mmol/l': 18.016}, ['2345-7'], 'sugar', 'core',
                  'Blood sugar at the time of the draw. Without fasting it mostly reflects the last meal, so the fasting '
                  'cut-points do not apply.'),
    'hba1c': _m('HbA1c', ['hba1c', 'hemoglobin a1c', 'haemoglobin a1c', 'a1c', 'glycated hemoglobin',
                          'glycated haemoglobin', 'glycohemoglobin', 'hgb a1c', 'hb a1c'], '%',
                {'%': 1.0, 'mmol/mol': (0.09148, 2.152)}, ['4548-4', '17856-6'], 'sugar', 'core',
                'Average blood sugar over the last 2 to 3 months. Conditions that change red cell lifespan (anaemia, '
                'recent blood loss) can shift it.',
                bands=[['<', 5.7, 'Below the prediabetes range', 'ok'],
                       ['<', 6.5, 'In the prediabetes range (5.7 to 6.4%)', 'watch'],
                       [None, None, 'In the diabetes range (6.5% or more): needs a repeat test to confirm', 'act']],
                band_source=ADA, conversion_source='NGSP master equation (mmol/mol to %)'),
    'insulin': _m('Insulin (fasting)', ['insulin', 'insulin fasting', 'fasting insulin'], 'uIU/mL',
                  {'uiu/ml': 1.0, 'miu/l': 1.0, 'uu/ml': 1.0}, ['20448-7'], 'other', 'optional',
                  'Insulin after fasting. It varies a lot between labs and days; shown when a lab report has it.', due=None),
    # ---------------------------------------------------------------- lipids (core)
    'total_cholesterol': _m('Total cholesterol', ['total cholesterol', 'cholesterol', 'cholesterol total',
                                                  'cholesterol serum'], 'mg/dL', CHOL, ['2093-3'], 'lipids', 'core',
                            'All the cholesterol in the blood. Long-term heart risk depends more on LDL, ApoB and '
                            'Lp(a) than on this total.',
                            bands=[['<', 200, 'Desirable (under 200 mg/dL)', 'ok'], ['<', 240, 'Borderline high', 'watch'],
                                   [None, None, 'High (240 mg/dL or more)', 'act']], band_source=ATP3),
    'ldl': _m('LDL cholesterol', ['ldl', 'ldl cholesterol', 'ldl c', 'ldl calculated', 'ldl cholesterol calculated',
                                  'ldl cholesterol calc', 'ldl direct', 'ldl cholesterol direct', 'cholesterol ldl',
                                  'ldl chol calc nih', 'low density lipoprotein'], 'mg/dL', CHOL,
              ['13457-7', '18262-6'], 'lipids', 'core',
              'The cholesterol most linked to plaque in blood vessels over years. Higher may be related to diet, genes '
              'or thyroid function.',
              bands=[['<', 100, 'Optimal (under 100 mg/dL)', 'ok'], ['<', 130, 'Near optimal', 'ok'],
                     ['<', 160, 'Borderline high', 'watch'], ['<', 190, 'High', 'act'],
                     [None, None, 'Very high (190 mg/dL or more)', 'act']], band_source=ATP3,
              band_note='The 2026 ACC/AHA guideline sets personal LDL goals by overall risk; this is the general classification.'),
    'hdl': _m('HDL cholesterol', ['hdl', 'hdl cholesterol', 'hdl c', 'cholesterol hdl', 'high density lipoprotein'],
              'mg/dL', CHOL, ['2085-9'], 'lipids', 'core',
              'The cholesterol carried back to the liver. Low may be related to inactivity, smoking or genes; regular '
              'endurance exercise tends to raise it.',
              bands=[['<', 40, 'Low (under 40 mg/dL)', 'watch'], ['<', 60, 'Usual', 'ok'],
                     [None, None, 'High (60 mg/dL or more)', 'ok']], band_source=ATP3),
    'triglycerides': _m('Triglycerides', ['triglycerides', 'triglyceride', 'trig', 'tg', 'triglycerides serum'], 'mg/dL',
                        {'mg/dl': 1.0, 'mmol/l': 88.57}, ['2571-8'], 'lipids', 'core',
                        'Blood fats that rise after meals and alcohol. Best read on a fasting sample.',
                        bands=[['<', 150, 'Normal (under 150 mg/dL)', 'ok'], ['<', 200, 'Borderline high', 'watch'],
                               ['<', 500, 'High', 'act'], [None, None, 'Very high (500 mg/dL or more)', 'act']],
                        band_source=ATP3),
    'non_hdl': _m('Non-HDL cholesterol', ['non hdl', 'non hdl cholesterol', 'cholesterol non hdl', 'non hdl c'], 'mg/dL',
                  CHOL, ['43396-1'], 'lipids', 'core',
                  'Total cholesterol minus HDL: all the cholesterol in particles that can build plaque.'),
    'apob': _m('Apolipoprotein B', ['apolipoprotein b', 'apo b', 'apob', 'apolipoprotein b100'], 'mg/dL',
               {'mg/dl': 1.0, 'g/l': 100.0}, ['1884-6'], 'lipids', 'core',
               'Counts the particles that can build plaque. It can show risk that LDL alone misses.'),
    'lpa': _m('Lipoprotein(a)', ['lipoprotein a', 'lipoprotein(a)', 'lp a', 'lpa', 'lp(a)'], 'nmol/L', {'nmol/l': 1.0},
              ['43583-4'], 'lipids', 'core',
              'A cholesterol particle set mostly by genes. It is measured once: a high level may be related to higher '
              'long-term heart risk and is worth discussing with a doctor.', due=None,
              bands=[['<', 125, 'Below the higher-risk level', 'ok'],
                     ['<', 250, 'Higher long-term risk (125 nmol/L or more)', 'watch'],
                     [None, None, 'Much higher long-term risk (250 nmol/L or more: at least about twice)', 'act']],
              band_source=ACC26,
              band_note='Results in mg/dL cannot be converted to nmol/L (it depends on the particle size) and are shown as given.'),
    # ---------------------------------------------------------------- kidney (core)
    'creatinine': _m('Creatinine', ['creatinine', 'creatinine serum', 'serum creatinine', 'creat', 'creatinine blood'],
                     'mg/dL', {'mg/dl': 1.0, 'umol/l': 1 / 88.42}, ['2160-0'], 'kidney', 'core',
                     'A waste product of muscle that the kidneys clear. Muscular athletes make more of it, so it can '
                     'read higher without any kidney problem; heavy training and creatine supplements also raise it.'),
    'cystatin_c': _m('Cystatin C', ['cystatin c', 'cystatin'], 'mg/L', {'mg/l': 1.0}, ['33863-2'], 'kidney', 'core',
                     'A kidney filter marker that does not depend on muscle mass, useful in muscular athletes (KDIGO 2024).'),
    'egfr': _m('eGFR (kidney filtering)', ['egfr', 'estimated gfr', 'gfr estimated', 'egfr ckd epi', 'egfr creatinine',
                                           'egfr non afr american', 'egfr if nonafricn am', 'gfr'],
               'mL/min/1.73m2', {'ml/min/1.73m2': 1.0, 'ml/min/1.73m^2': 1.0, 'ml/min/{1.73_m2}': 1.0,
                                 'ml/min/1.73': 1.0, 'ml/min/1.73sqm': 1.0}, ['98979-8', '62238-1'], 'kidney', 'core',
               'An estimate of how much blood the kidneys filter each minute. In muscular athletes the creatinine-based '
               'estimate can come out lower than the real value; cystatin C helps tell the difference.',
               bands=[['<', 15, 'G5: kidney failure range', 'act'], ['<', 30, 'G4: severely decreased', 'act'],
                      ['<', 45, 'G3b: moderately to severely decreased', 'act'], ['<', 60, 'G3a: mildly to moderately decreased', 'watch'],
                      ['<', 90, 'G2: mildly decreased (common and often normal, especially in muscular athletes)', 'ok'],
                      [None, None, 'G1: normal or high', 'ok']], band_source=KDIGO,
               band_note='Kidney disease needs lasting changes over 3 months or other kidney markers; one eGFR is not a diagnosis.'),
    'urine_acr': _m('Urine albumin/creatinine ratio', ['albumin creatinine ratio', 'urine albumin creatinine ratio',
                                                       'albumin creatinine ratio urine', 'microalbumin creatinine ratio',
                                                       'uacr', 'acr', 'microalb creat ratio', 'albumin creatinine ratio random urine'],
                    'mg/g', {'mg/g': 1.0, 'mg/gcreat': 1.0, 'mg/mmol': 8.84, 'ug/mg': 1.0}, ['9318-7', '14959-1'],
                    'kidney', 'core',
                    'Protein leaking into urine, an early kidney sign. Hard exercise in the day before can raise it for a '
                    'short time, so a high result is repeated.',
                    bands=[['<', 30, 'A1: normal to mildly increased', 'ok'], ['<=', 300, 'A2: moderately increased', 'watch'],
                           [None, None, 'A3: severely increased', 'act']], band_source=KDIGO),
    # ---------------------------------------------------------------- liver (core)
    'alt': _m('ALT', ['alt', 'alanine aminotransferase', 'alt sgpt', 'sgpt', 'alanine transaminase', 'alat'], 'U/L', ENZ,
              ['1742-6'], 'liver', 'core',
              'A liver enzyme. It mostly comes from the liver, but very hard or new training can raise it a little too.'),
    'ast': _m('AST', ['ast', 'aspartate aminotransferase', 'ast sgot', 'sgot', 'aspartate transaminase', 'asat'], 'U/L', ENZ,
              ['1920-8'], 'liver', 'core',
              'An enzyme found in the liver AND in muscle. A high AST with a high CK on the same day may be related to '
              'training, not the liver.'),
    'ggt': _m('GGT', ['ggt', 'gamma glutamyl transferase', 'gamma gt', 'gamma glutamyltransferase', 'ggtp'], 'U/L', ENZ,
              ['2324-2'], 'liver', 'core',
              'A liver and bile-duct enzyme that does not come from muscle. It may rise with alcohol or some medicines.'),
    'alp': _m('Alkaline phosphatase', ['alkaline phosphatase', 'alp', 'alk phos', 'alkaline phosphatase total'], 'U/L', ENZ,
              ['6768-6'], 'liver', 'core',
              'An enzyme from liver and bone. It is higher in young athletes whose bones are still growing.'),
    'bilirubin': _m('Bilirubin (total)', ['bilirubin', 'bilirubin total', 'total bilirubin', 'tbil'], 'mg/dL',
                    {'mg/dl': 1.0, 'umol/l': 1 / 17.1}, ['1975-2'], 'liver', 'core',
                    'A yellow breakdown product of old red cells. A mildly high value with otherwise normal liver tests is '
                    'often a harmless inherited pattern (Gilbert\'s), but that is for a doctor to say.'),
    'albumin': _m('Albumin', ['albumin', 'albumin serum', 'serum albumin'], 'g/dL', {'g/dl': 1.0, 'g/l': 0.1}, ['1751-7'],
                  'liver', 'core',
                  'The main blood protein, made by the liver. Dehydration can raise it a little.'),
    # ---------------------------------------------------------------- salts and minerals (core)
    'sodium': _m('Sodium', ['sodium', 'sodium serum', 'na'], 'mmol/L', {'mmol/l': 1.0, 'meq/l': 1.0}, ['2951-2'], 'salts',
                 'core', 'The main salt in the blood. Low may be related to drinking far more than is lost in sweat during '
                 'long events; high may be related to dehydration.'),
    'potassium': _m('Potassium', ['potassium', 'potassium serum', 'k'], 'mmol/L', {'mmol/l': 1.0, 'meq/l': 1.0}, ['2823-3'],
                    'salts', 'core', 'Needed for muscles and heart rhythm. A slow or rough blood draw can falsely raise it.'),
    'chloride': _m('Chloride', ['chloride', 'chloride serum', 'cl'], 'mmol/L', {'mmol/l': 1.0, 'meq/l': 1.0}, ['2075-0'],
                   'salts', 'core', 'A salt that moves with sodium; it reflects hydration and acid balance.'),
    'bicarbonate': _m('Bicarbonate (CO2)', ['bicarbonate', 'co2', 'carbon dioxide', 'carbon dioxide total', 'total co2',
                                            'hco3', 'co2 total'], 'mmol/L', {'mmol/l': 1.0, 'meq/l': 1.0}, ['2028-9'],
                      'salts', 'core', "The blood's main acid buffer. It can dip for a while after very hard exercise."),
    'calcium': _m('Calcium', ['calcium', 'calcium serum', 'calcium total', 'ca'], 'mg/dL',
                  {'mg/dl': 1.0, 'mmol/l': 4.008}, ['17861-6'], 'salts', 'core',
                  'For bones, muscles and nerves. Blood calcium is tightly controlled; it says little about bone strength.'),
    'magnesium': _m('Magnesium', ['magnesium', 'magnesium serum', 'mg'], 'mg/dL', {'mg/dl': 1.0, 'mmol/l': 2.431},
                    ['19123-9'], 'salts', 'core',
                    'For muscles and nerves. Blood levels hold steady even when body stores are low, so a normal result '
                    'does not rule out a low intake.'),
    # ---------------------------------------------------------------- thyroid (core) and REDs hormones (athlete)
    'tsh': _m('TSH', ['tsh', 'thyroid stimulating hormone', 'thyrotropin', 'tsh 3rd generation', 'tsh ultrasensitive'],
              'mIU/L', {'miu/l': 1.0, 'uiu/ml': 1.0, 'mu/l': 1.0, 'uu/ml': 1.0}, ['3016-3'], 'thyroid', 'core',
              'The brain\'s signal to the thyroid. Outside the lab range is worth showing to a doctor; it is read with free T4.'),
    'free_t4': _m('Free T4', ['free t4', 't4 free', 'free thyroxine', 'thyroxine free', 'ft4', 'thyroxine t4 free direct'],
                  'ng/dL', {'ng/dl': 1.0, 'pmol/l': 1 / 12.87}, ['3024-7'], 'thyroid', 'core',
                  'The main thyroid hormone in the blood.'),
    'free_t3': _m('Free T3', ['free t3', 't3 free', 'free triiodothyronine', 'triiodothyronine free', 'ft3'], 'pg/mL',
                  {'pg/ml': 1.0, 'ng/l': 1.0, 'pmol/l': 1 / 1.536}, ['3051-0'], 'hormones', 'athlete',
                  'The active thyroid hormone. A fall may be related to eating too little for the training (low energy '
                  'availability, REDs), even with a normal TSH.', due=120, source='IOC REDs consensus 2023 (CAT2): ' + LAB_ONLY),
    'oestradiol': _m('Oestradiol', ['oestradiol', 'estradiol', 'e2', 'estradiol e2', 'oestradiol e2', 'estradiol serum'],
                     'pg/mL', {'pg/ml': 1.0, 'ng/l': 1.0, 'pmol/l': 1 / 3.671}, ['2243-4'], 'hormones', 'athlete',
                     'The main oestrogen. It changes across the menstrual cycle, so the cycle day matters. Low values may be '
                     'related to low energy availability (REDs).', due=120, source='IOC REDs consensus 2023 (CAT2): ' + LAB_ONLY),
    'lh': _m('LH', ['lh', 'luteinizing hormone', 'luteinising hormone', 'lutropin'], 'IU/L',
             {'iu/l': 1.0, 'miu/ml': 1.0, 'u/l': 1.0}, ['10501-5'], 'hormones', 'athlete',
             'A brain hormone that drives the ovaries and testes. Low with low sex hormones may be related to REDs.',
             due=120, source='IOC REDs consensus 2023 (CAT2): ' + LAB_ONLY),
    'fsh': _m('FSH', ['fsh', 'follicle stimulating hormone', 'follitropin'], 'IU/L', {'iu/l': 1.0, 'miu/ml': 1.0, 'u/l': 1.0},
              ['15067-2'], 'hormones', 'athlete', 'A brain hormone that works with LH on the ovaries and testes.', due=120),
    'shbg': _m('SHBG', ['shbg', 'sex hormone binding globulin', 'sex hormone binding glob'], 'nmol/L', {'nmol/l': 1.0},
               ['13967-5'], 'hormones', 'athlete',
               'The protein that carries sex hormones. It tends to rise with low energy availability, leaving less hormone free.',
               due=120),
    # ---------------------------------------------------------------- vitamins (athlete)
    'b12': _m('Vitamin B12', ['vitamin b12', 'b12', 'cobalamin', 'vitamin b12 serum', 'cyanocobalamin'], 'pg/mL',
              {'pg/ml': 1.0, 'ng/l': 1.0, 'pmol/l': 1.355}, ['2132-9'], 'vitamins', 'athlete',
              'Needed for red cells and nerves. Low may be related to a plant-based diet without supplements.', due=120),
    'folate': _m('Folate', ['folate', 'folic acid', 'folate serum', 'serum folate'], 'ng/mL',
                 {'ng/ml': 1.0, 'ug/l': 1.0, 'nmol/l': 1 / 2.266}, ['2284-8'], 'vitamins', 'athlete',
                 'A B vitamin for making red cells. Low may be related to low intake of greens, beans and grains.', due=120),
    # ---------------------------------------------------------------- optional (weaker evidence)
    'uric_acid': _m('Uric acid', ['uric acid', 'urate'], 'mg/dL', {'mg/dl': 1.0, 'umol/l': 1 / 59.48}, ['3084-1'], 'other',
                    'optional', 'A waste product from protein breakdown. Dehydration and very hard training can raise it.',
                    due=None),
    'homocysteine': _m('Homocysteine', ['homocysteine', 'homocysteine total'], 'umol/L', {'umol/l': 1.0}, ['13965-9'],
                       'other', 'optional', 'An amino acid that rises when B12 or folate is low.', due=None),
    'omega3_index': _m('Omega-3 index', ['omega 3 index', 'omega3 index', 'omega 3 index rbc'], '%', {'%': 1.0}, [],
                       'other', 'optional', 'The share of omega-3 fats in red cell membranes; mostly reflects fish intake.',
                       due=None),
    # ---------------------------------------------------------------- body and circulation (typed by the athlete)
    'bp_systolic': _m('Blood pressure, systolic', ['systolic blood pressure', 'blood pressure systolic', 'systolic',
                                                   'sbp'], 'mmHg', {'mmhg': 1.0}, ['8480-6'], 'heart', 'body',
                      'The top blood-pressure number, the pressure while the heart beats. One reading is never a '
                      'diagnosis: guidelines average at least 2 readings on at least 2 days.',
                      bands=[['<', 120, 'Normal (under 120)', 'ok'], ['<', 130, 'Elevated (120 to 129)', 'watch'],
                             ['<', 140, 'Stage 1 range (130 to 139)', 'watch'], [None, None, 'Stage 2 range (140 or more)', 'act']],
                      band_source=BP25, kind='typed'),
    'bp_diastolic': _m('Blood pressure, diastolic', ['diastolic blood pressure', 'blood pressure diastolic', 'diastolic',
                                                     'dbp'], 'mmHg', {'mmhg': 1.0}, ['8462-4'], 'heart', 'body',
                       'The bottom blood-pressure number, the pressure between beats.',
                       bands=[['<', 80, 'Normal (under 80)', 'ok'], ['<', 90, 'Stage 1 range (80 to 89)', 'watch'],
                              [None, None, 'Stage 2 range (90 or more)', 'act']], band_source=BP25, kind='typed'),
    'spo2': _m('Resting oxygen saturation (SpO2)', ['spo2', 'oxygen saturation', 'resting spo2', 'pulse oximetry'], '%',
               {'%': 1.0}, ['59408-5'], 'heart', 'body',
               'Oxygen in the blood from a finger or wrist sensor at rest. Wrist devices are less exact than clinic '
               'oximeters; it reads lower at altitude.', kind='typed'),
    'waist': _m('Waist circumference', ['waist circumference', 'waist'], 'cm', {'cm': 1.0, 'in': 2.54, 'inch': 2.54,
                                                                                'inches': 2.54}, ['8280-0'],
                'body', 'body', 'Waist measured at the navel; it tracks fat around the organs better than weight alone.',
                kind='typed'),
}

# Health Flo groups the 8 markers that were already in the Atlas too.
EXISTING = {
    'haemoglobin': ('blood_count', 'core', ['718-7'], 365,
                    'The oxygen-carrying protein in red cells. Low may be related to iron deficiency or the larger blood '
                    'volume endurance training builds; high may be related to dehydration or altitude.'),
    'ferritin': ('iron', 'athlete', ['2276-4', '20567-4'], 120,
                 'The body\'s iron store. Low may be related to iron deficiency, common in endurance and female athletes; '
                 'it also rises with inflammation, so a normal value during illness can hide low stores.'),
    'creatine_kinase': ('inflammation', 'athlete', ['2157-6'], 120,
                        'An enzyme that leaks from muscle after hard or new training. High values are usual for days after '
                        'heavy sessions; very high values with dark urine need a doctor straight away.'),
    '25_oh_vitamin_d': ('vitamins', 'athlete', ['62292-8', '14635-7'], 120,
                        'The vitamin D store, made in skin from sunlight and taken in food. Low may be related to little '
                        'sun in winter or indoor training.'),
    'c_reactive_protein': ('inflammation', 'core', ['1988-5', '30522-7'], 365,
                           'A general inflammation marker. It rises with infection, injury and for a day or two after very '
                           'hard exercise. The high-sensitivity test is also used for long-term heart risk.'),
    'cortisol': ('hormones', 'athlete', ['2143-6', '9813-7'], 120,
                 'A stress hormone that is highest in the morning. It is compared only on morning samples.'),
    'testosterone': ('hormones', 'athlete', ['2986-8', '14913-8'], 120,
                     'The main male sex hormone (also present in women). A fall may be related to low energy availability, '
                     'heavy training or poor sleep.'),
    'urea_nitrogen': ('kidney', 'core', ['3094-0', '6299-2'], 365,
                      'A waste product of protein. It rises with high protein intake, dehydration and hard training.'),
}

EXTRA_BANDS = {
    '25_oh_vitamin_d': {'bands': [['<', 30, 'At risk of deficiency (under 30 nmol/L)', 'act'],
                                  ['<', 50, 'Possibly not enough (30 to 49 nmol/L)', 'watch'],
                                  ['<=', 125, 'Adequate (50 to 125 nmol/L)', 'ok'],
                                  [None, None, 'High (over 125 nmol/L): too much can cause harm', 'watch']],
                        'band_source': NIHODS},
    'c_reactive_protein': {'bands': [['<', 1, 'Lower long-term heart risk (under 1 mg/L)', 'ok'],
                                     ['<=', 3, 'Average long-term heart risk (1 to 3 mg/L)', 'ok'],
                                     ['<=', 10, 'Higher long-term heart risk (over 3 mg/L)', 'watch'],
                                     [None, None, 'Over 10 mg/L: usually infection, injury or a very hard recent session; repeat', 'watch']],
                           'band_source': AHACDC, 'band_assay': 'high-sensitivity',
                           'band_note': 'Applies to the high-sensitivity test, away from illness and hard sessions.'},
}

TIER_TEXT = {'core': 'Core panel (guideline-backed, yearly)', 'athlete': 'Athlete panel (2 to 4 times a year)',
             'optional': 'Optional (weaker or mixed evidence)', 'body': 'Typed by the athlete or a device'}


def band_for(entry: dict, value, assay: str = '') -> dict | None:
    """The guideline band a value falls in, or None (no bands, no number, or a band for another assay)."""
    bands = entry.get('bands')
    if not bands or value is None:
        return None
    if entry.get('band_assay') and entry['band_assay'].replace('-', ' ') not in (assay or '').lower().replace('-', ' '):
        return None
    for op, thr, label, level in bands:
        if op is None or (op == '<' and value < thr) or (op == '<=' and value <= thr):
            return {'label': label, 'level': level, 'source': entry.get('band_source', ''), 'note': entry.get('band_note', '')}
    return None
