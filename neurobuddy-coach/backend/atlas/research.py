"""Checked research library the AI may cite when it explains what an abnormal value may mean (owner 2026-12-12).

Owner request: "make sure that there are relevant research studies when examining the implications of abnormal values on
each pipeline AND in the combined analysis." A model that writes references from memory can invent them, so the AI never
writes a reference itself. It writes a marker, [ref:<key>], and may only use keys from this library. The renderer turns a
marker into a readable link, "(Plews et al., 2013)", and lists the full reference under the section; a marker whose key is
not in the library is dropped and reported, like a number that is not in the evidence.

Every entry below was looked up on 2026-12-12, not written from memory: DOI, title, first authors, journal, volume, issue,
pages and year were checked against the Crossref record of the DOI (api.crossref.org/works), and the PMID against PubMed
where one is given. Crossref lists no authors for three consensus statements (meeusen2013, thomas2016, sawka2007); their
authors were checked on PubMed. tools/verify_research_refs.py re-checks every DOI against Crossref.

`finding` is a one-line, deliberately cautious summary of what the paper supports, so the AI cites a study for what it
actually says. These are group-level findings; the prompt tells the AI to say "may be related to", never that the study
proves something about this athlete.
"""
from __future__ import annotations

import html as _html
import re

LIBRARY_VERSION = 'atlas-research/1 (checked 2026-12-12)'


def _r(authors, year, title, journal, volume, issue, pages, doi, finding, pmid=None):
    return {'authors': authors, 'year': year, 'title': title, 'journal': journal, 'volume': volume, 'issue': issue,
            'pages': pages, 'doi': doi, 'pmid': pmid, 'finding': finding}


REFERENCES = {
    # ---- heart rate, HRV, aerobic fitness (P01, P05)
    'plews2013': _r('Plews DJ, Laursen PB, Stanley J, Kilding AE, Buchheit M', 2013,
                    'Training adaptation and heart rate variability in elite endurance athletes: opening the door to effective monitoring',
                    'Sports Medicine', '43', '9', '773-781', '10.1007/s40279-013-0071-8',
                    'Day-to-day and weekly-averaged vagal HRV (ln rMSSD) tracks how athletes adapt to training; sustained falls can go with fatigue or poor adaptation.'),
    'buchheit2014': _r('Buchheit M', 2014, 'Monitoring training status with HR measures: do all roads lead to Rome?',
                       'Frontiers in Physiology', '5', None, '73', '10.3389/fphys.2014.00073',
                       'Resting HR, HRV, exercise HR and HR recovery each reflect training status differently and must be read together and in context.'),
    'shaffer2017': _r('Shaffer F, Ginsberg JP', 2017, 'An overview of heart rate variability metrics and norms',
                      'Frontiers in Public Health', '5', None, '258', '10.3389/fpubh.2017.00258',
                      'Explains what time-domain, frequency-domain and non-linear HRV metrics reflect, mainly vagal (parasympathetic) heart control.'),
    'daanen2012': _r('Daanen HAM, Lamberts RP, Kallen VL, Jin A, Van Meeteren NLU', 2012,
                     'A systematic review on heart-rate recovery to monitor changes in training status in athletes',
                     'International Journal of Sports Physiology and Performance', '7', '3', '251-260', '10.1123/ijspp.7.3.251',
                     'Faster HR recovery after exercise often accompanies improved fitness, but it can also speed up with acute fatigue, so read it with performance.'),
    'bassett2000': _r('Bassett DR Jr, Howley ET', 2000,
                      'Limiting factors for maximum oxygen uptake and determinants of endurance performance',
                      'Medicine & Science in Sports & Exercise', '32', '1', '70-84', '10.1097/00005768-200001000-00012',
                      'VO2 max is limited mainly by oxygen delivery; endurance performance also depends on lactate threshold and economy.', pmid='10647532'),
    'midgley2007': _r('Midgley AW, McNaughton LR, Polman R, Marchant D', 2007, 'Criteria for determination of maximal oxygen uptake',
                      'Sports Medicine', '37', '12', '1019-1028', '10.2165/00007256-200737120-00002',
                      'Whether a test reached true VO2 max depends on criteria such as a plateau, peak HR and RER; a lower value can reflect a submaximal test.'),
    'mujika2000': _r('Mujika I, Padilla S', 2000, 'Detraining: loss of training-induced physiological and performance adaptations. Part I',
                     'Sports Medicine', '30', '2', '79-87', '10.2165/00007256-200030020-00002',
                     'Reduced training lowers VO2 max and other cardiorespiratory adaptations within weeks.'),
    'faude2009': _r('Faude O, Kindermann W, Meyer T', 2009, 'Lactate threshold concepts: how valid are they?',
                    'Sports Medicine', '39', '6', '469-490', '10.2165/00007256-200939060-00003',
                    'Lactate thresholds track endurance capacity and training adaptations; a right shift of the curve usually means improved aerobic fitness.'),
    'jamnick2020': _r('Jamnick NA, Pettitt RW, Granata C, Pyne DB, Bishop DJ', 2020,
                      'An examination and critique of current methods to determine exercise intensity',
                      'Sports Medicine', '50', '10', '1729-1756', '10.1007/s40279-020-01322-8',
                      'Different threshold methods (fixed 2 and 4 mmol/L, Dmax, baseline plus 1) give different intensities; compare like with like.'),
    # ---- blood markers (P01 biomarkers, P05 recovery blood, P09 injury blood)
    'lee2017': _r('Lee EC, Fragala MS, Kavouras SA, Queen RM, Pryor JL, Casa DJ', 2017,
                  'Biomarkers in sports and exercise: tracking health, performance, and recovery in athletes',
                  'Journal of Strength and Conditioning Research', '31', '10', '2920-2937', '10.1519/JSC.0000000000002122',
                  'Reviews blood markers of muscle damage (CK), inflammation (CRP), hormones, iron and nutrition and how they shift with training load and recovery.'),
    'brancaccio2007': _r('Brancaccio P, Maffulli N, Limongelli FM', 2007, 'Creatine kinase monitoring in sport medicine',
                         'British Medical Bulletin', '81-82', '1', '209-230', '10.1093/bmb/ldm014',
                         'Serum CK rises after intense or eccentric exercise and reflects muscle stress; athletes have higher, individual reference values.'),
    'meeusen2013': _r('Meeusen R, Duclos M, Foster C, Fry A, Gleeson M, Nieman D, Raglin J, Rietjens G, Steinacker J, Urhausen A', 2013,
                      'Prevention, diagnosis, and treatment of the overtraining syndrome: joint consensus statement of the European College of Sport Science and the American College of Sports Medicine',
                      'Medicine & Science in Sports & Exercise', '45', '1', '186-205', '10.1249/MSS.0b013e318279a10a',
                      'Overreaching and overtraining show as performance decline with mood, sleep and hormonal changes; no single marker diagnoses it.', pmid='23247672'),
    'cadegiani2017': _r('Cadegiani FA, Kater CE', 2017, 'Hormonal aspects of overtraining syndrome: a systematic review',
                        'BMC Sports Science, Medicine and Rehabilitation', '9', None, '14', '10.1186/s13102-017-0079-8',
                        'Basal cortisol and testosterone findings in overtraining are inconsistent; stimulated responses and trends matter more than one value.'),
    'peeling2008': _r('Peeling P, Dawson B, Goodman C, Landers G, Trinder D', 2008,
                      'Athletic induced iron deficiency: new insights into the role of inflammation, cytokines and hormones',
                      'European Journal of Applied Physiology', '103', '4', '381-391', '10.1007/s00421-008-0726-6',
                      'Exercise-induced inflammation raises hepcidin and lowers iron absorption, which can lead to low ferritin in athletes.'),
    'sim2019': _r('Sim M, Garvican-Lewis LA, Cox GR, Govus A, McKay AKA, Stellingwerff T, Peeling P', 2019,
                  'Iron considerations for the athlete: a narrative review',
                  'European Journal of Applied Physiology', '119', '7', '1463-1478', '10.1007/s00421-019-04157-y',
                  'Low iron stores (ferritin) and haemoglobin can impair oxygen transport and endurance; diet, menstruation, altitude and load all affect them.'),
    'owens2018': _r('Owens DJ, Allison R, Close GL', 2018, 'Vitamin D and the athlete: current perspectives and new challenges',
                    'Sports Medicine', '48', 'S1', '3-16', '10.1007/s40279-017-0841-9',
                    'Low vitamin D is common in athletes and is linked to bone health, muscle function and illness; supplementation needs testing first.'),
    # ---- EEG (P02, P09 resting EEG) and cognition
    'cajochen1995': _r('Cajochen C, Brunner DP, Krauchi K, Graw P, Wirz-Justice A', 1995,
                       'Power density in theta/alpha frequencies of the waking EEG progressively increases during sustained wakefulness',
                       'Sleep', '18', '10', '890-894', '10.1093/sleep/18.10.890',
                       'Waking theta and low-alpha power rise with time awake, a marker of growing sleep pressure.'),
    'craig2012': _r('Craig A, Tran Y, Wijesuriya N, Nguyen H', 2012, 'Regional brain wave activity changes associated with fatigue',
                    'Psychophysiology', '49', '4', '574-582', '10.1111/j.1469-8986.2011.01329.x',
                    'Fatigue during a monotonous task goes with higher delta, theta and alpha activity across the scalp.'),
    'wascher2014': _r('Wascher E, Rasch B, Sanger J, Hoffmann S, Schneider D, Rinkenauer G, Heuer H, Gutberlet I', 2014,
                      'Frontal theta activity reflects distinct aspects of mental fatigue',
                      'Biological Psychology', '96', None, '57-65', '10.1016/j.biopsycho.2013.11.010',
                      'Frontal theta increases with time on task and mental fatigue.'),
    'klimesch1999': _r('Klimesch W', 1999, 'EEG alpha and theta oscillations reflect cognitive and memory performance: a review and analysis',
                       'Brain Research Reviews', '29', '2-3', '169-195', '10.1016/S0165-0173(98)00056-3',
                       'Alpha and theta power and the individual alpha peak frequency relate to cognitive and memory performance.'),
    'polich2007': _r('Polich J', 2007, 'Updating P300: an integrative theory of P3a and P3b',
                     'Clinical Neurophysiology', '118', '10', '2128-2148', '10.1016/j.clinph.2007.04.019',
                     'P300 amplitude reflects attention given to a target and latency reflects processing speed; both change with fatigue and arousal.'),
    'donoghue2020': _r('Donoghue T, Haller M, Peterson EJ, Varma P, Sebastian P, Gao R, Noto T, Lara AH, Wallis JD, Knight RT, Shestyuk A, Voytek B', 2020,
                       'Parameterizing neural power spectra into periodic and aperiodic components',
                       'Nature Neuroscience', '23', '12', '1655-1665', '10.1038/s41593-020-00744-x',
                       'The aperiodic (1/f) exponent of the EEG spectrum is separate from oscillations and changes with arousal state and age.'),
    'lim2010': _r('Lim J, Dinges DF', 2010, 'A meta-analysis of the impact of short-term sleep deprivation on cognitive variables',
                  'Psychological Bulletin', '136', '3', '375-389', '10.1037/a0018883',
                  'Short-term sleep loss slows reaction time and impairs vigilance and attention most strongly.'),
    # ---- biomechanics (P03, P04, P11)
    'heiderscheit2011': _r('Heiderscheit BC, Chumanov ES, Michalski MP, Wille CM, Ryan MB', 2011,
                           'Effects of step rate manipulation on joint mechanics during running',
                           'Medicine & Science in Sports & Exercise', '43', '2', '296-302', '10.1249/MSS.0b013e3181ebedf4',
                           'A 5-10% higher step rate lowers loading at the knee and hip and reduces vertical oscillation.'),
    'moore2016': _r('Moore IS', 2016, 'Is there an economical running technique? A review of modifiable biomechanical factors affecting running economy',
                    'Sports Medicine', '46', '6', '793-807', '10.1007/s40279-016-0474-4',
                    'Vertical oscillation, ground contact, stride frequency, trunk lean and leg stiffness are linked with running economy.'),
    'ceyssens2019': _r('Ceyssens L, Vanelderen R, Barton C, Malliaras P, Dingenen B', 2019,
                       'Biomechanical risk factors associated with running-related injuries: a systematic review',
                       'Sports Medicine', '49', '7', '1095-1115', '10.1007/s40279-019-01110-z',
                       'Evidence linking single running-form variables to injury is limited and mixed; some hip and loading measures show associations.'),
    'bishop2018': _r('Bishop C, Turner A, Read P', 2018, 'Effects of inter-limb asymmetries on physical and sports performance: a systematic review',
                     'Journal of Sports Sciences', '36', '10', '1135-1144', '10.1080/02640414.2017.1361894',
                     'Larger between-limb asymmetries tend to go with poorer jumping, sprinting and change-of-direction performance.'),
    'schoenfeld2010': _r('Schoenfeld BJ', 2010, 'Squatting kinematics and kinetics and their application to exercise performance',
                         'Journal of Strength and Conditioning Research', '24', '12', '3497-3506', '10.1519/JSC.0b013e3181bac2d7',
                         'Squat depth, trunk lean and knee travel shift load between the knee, hip and lower back.'),
    'bini2011': _r('Bini R, Hume PA, Croft JL', 2011, 'Effects of bicycle saddle height on knee injury risk and cycling performance',
                   'Sports Medicine', '41', '6', '463-476', '10.2165/11588740-000000000-00000',
                   'Knee angle at the bottom of the pedal stroke (saddle height) affects knee joint load and cycling efficiency.'),
    # ---- performance (P04, P11)
    'suchomel2016': _r('Suchomel TJ, Nimphius S, Stone MH', 2016, 'The importance of muscular strength in athletic performance',
                       'Sports Medicine', '46', '10', '1419-1449', '10.1007/s40279-016-0486-0',
                       'Greater maximal strength goes with better sprint, jump and change-of-direction performance and lower injury rates.'),
    'samozino2016': _r('Samozino P, Rabita G, Dorel S, Slawinski J, Peyrot N, Saez de Villarreal E, Morin JB', 2016,
                       'A simple method for measuring power, force, velocity properties, and mechanical effectiveness in sprint running',
                       'Scandinavian Journal of Medicine & Science in Sports', '26', '6', '648-658', '10.1111/sms.12490',
                       'Sprint split times give F0, V0, Pmax and ratio of force; these describe how an athlete produces horizontal force.'),
    'morin2016': _r('Morin JB, Samozino P', 2016, 'Interpreting power-force-velocity profiles for individualized and specific training',
                    'International Journal of Sports Physiology and Performance', '11', '2', '267-272', '10.1123/ijspp.2015-0638',
                    'A force-velocity profile shows whether an athlete is force- or velocity-deficient and guides which qualities to train.'),
    'barnes2015': _r('Barnes KR, Kilding AE', 2015, 'Running economy: measurement, norms, and determining factors',
                     'Sports Medicine - Open', '1', None, '8', '10.1186/s40798-015-0007-y',
                     'Running economy (oxygen cost at a given speed) varies with training, biomechanics, fatigue and conditions.'),
    'malcata2014': _r('Malcata RM, Hopkins WG', 2014, 'Variability of competitive performance of elite athletes: a systematic review',
                      'Sports Medicine', '44', '12', '1763-1774', '10.1007/s40279-014-0239-x',
                      'Elite performance varies from event to event by a typical amount; changes smaller than that may be normal variation.'),
    # ---- sleep (P05)
    'fullagar2015': _r('Fullagar HHK, Skorski S, Duffield R, Hammes D, Coutts AJ, Meyer T', 2015,
                       'Sleep and athletic performance: the effects of sleep loss on exercise performance, and physiological and cognitive responses to exercise',
                       'Sports Medicine', '45', '2', '161-186', '10.1007/s40279-014-0260-0',
                       'Sleep loss can impair endurance, skill and cognitive performance and alter physiological responses to exercise.'),
    'watson2017': _r('Watson AM', 2017, 'Sleep and athletic performance', 'Current Sports Medicine Reports', '16', '6', '413-418',
                     '10.1249/JSR.0000000000000418',
                     'Insufficient sleep is linked to poorer performance, more injuries and illness, and worse mood in athletes.'),
    'walsh2021': _r('Walsh NP, Halson SL, Sargent C, Roach GD, Nedelec M, Gupta L, et al.', 2021,
                    'Sleep and the athlete: narrative review and 2021 expert consensus recommendations',
                    'British Journal of Sports Medicine', '55', '7', '356-368', '10.1136/bjsports-2020-102025',
                    'Expert consensus on athlete sleep: duration, timing, efficiency and quality, screening, and practical ways to improve sleep.'),
    'milewski2014': _r('Milewski MD, Skaggs DL, Bishop GA, Pace JL, Ibrahim DA, Wren TAL, Barzdukas A', 2014,
                       'Chronic lack of sleep is associated with increased sports injuries in adolescent athletes',
                       'Journal of Pediatric Orthopaedics', '34', '2', '129-133', '10.1097/BPO.0000000000000151',
                       'Adolescent athletes sleeping under 8 hours a night had more injuries.'),
    'ohayon2004': _r('Ohayon MM, Carskadon MA, Guilleminault C, Vitiello MV', 2004,
                     'Meta-analysis of quantitative sleep parameters from childhood to old age in healthy individuals: developing normative sleep values across the human lifespan',
                     'Sleep', '27', '7', '1255-1273', '10.1093/sleep/27.7.1255',
                     'Normal values for total sleep, efficiency, latency, wake after sleep onset and stage percentages by age.'),
    'dijk2009': _r('Dijk DJ', 2009, 'Regulation and functional correlates of slow wave sleep',
                   'Journal of Clinical Sleep Medicine', '5', '2 suppl', 'S6-S15', '10.5664/jcsm.5.2S.S6',
                   'Slow-wave sleep and slow-wave activity rise after longer wake or sleep loss and are linked with recovery processes.'),
    'fernandez2020': _r('Fernandez LMJ, Luthi A', 2020, 'Sleep spindles: mechanisms and functions',
                        'Physiological Reviews', '100', '2', '805-868', '10.1152/physrev.00042.2018',
                        'Sleep spindles (sigma activity in N2) relate to sleep stability and memory consolidation.'),
    # ---- self-report, mood, load (P05, P06, P09)
    'saw2016': _r('Saw AE, Main LC, Gastin PB', 2016,
                  'Monitoring the athlete training response: subjective self-reported measures trump commonly used objective measures: a systematic review',
                  'British Journal of Sports Medicine', '50', '5', '281-291', '10.1136/bjsports-2015-094758',
                  'Self-reported wellness, mood and fatigue respond to training load more sensitively and consistently than common objective markers.'),
    'mclean2010': _r('McLean BD, Coutts AJ, Kelly V, McGuigan MR, Cormack SJ', 2010,
                     'Neuromuscular, endocrine, and perceptual fatigue responses during different length between-match microcycles in professional rugby league players',
                     'International Journal of Sports Physiology and Performance', '5', '3', '367-383', '10.1123/ijspp.5.3.367',
                     'Wellness ratings of fatigue, soreness, sleep, stress and mood dip after matches and recover over the following days.'),
    'laurent2011': _r('Laurent CM, Green JM, Bishop PA, Sjokvist J, Schumacker RE, Richardson MT, Curtner-Smith M', 2011,
                      'A practical approach to monitoring recovery: development of a perceived recovery status scale',
                      'Journal of Strength and Conditioning Research', '25', '3', '620-628', '10.1519/JSC.0b013e3181c69ec6',
                      'The perceived recovery status scale tracks how recovered athletes feel and relates to subsequent performance.'),
    'cheung2003': _r('Cheung K, Hume PA, Maxwell L', 2003, 'Delayed onset muscle soreness: treatment strategies and performance factors',
                     'Sports Medicine', '33', '2', '145-164', '10.2165/00007256-200333020-00005',
                     'Muscle soreness after unaccustomed or eccentric exercise peaks at 24-72 hours and can reduce strength and range of motion.'),
    'terry2003': _r('Terry PC, Lane AM, Fogarty GJ', 2003, 'Construct validity of the Profile of Mood States - Adolescents for use with adults',
                    'Psychology of Sport and Exercise', '4', '2', '125-139', '10.1016/S1469-0292(01)00035-8',
                    'Validates the BRUMS mood scale (tension, depression, anger, vigour, fatigue, confusion) for adults.'),
    'morgan1987': _r("Morgan WP, Brown DR, Raglin JS, O'Connor PJ, Ellickson KA", 1987, 'Psychological monitoring of overtraining and staleness',
                     'British Journal of Sports Medicine', '21', '3', '107-114', '10.1136/bjsm.21.3.107',
                     'Mood disturbance rises with training load and falls with rest; a lower vigour and higher fatigue profile goes with staleness.'),
    'lovibond1995': _r('Lovibond PF, Lovibond SH', 1995,
                       'The structure of negative emotional states: comparison of the Depression Anxiety Stress Scales (DASS) with the Beck Depression and Anxiety Inventories',
                       'Behaviour Research and Therapy', '33', '3', '335-343', '10.1016/0005-7967(94)00075-U',
                       'The DASS stress scale measures tension and irritability separately from depression and anxiety.'),
    'topp2015': _r('Topp CW, Ostergaard SD, Sondergaard S, Bech P', 2015, 'The WHO-5 Well-Being Index: a systematic review of the literature',
                   'Psychotherapy and Psychosomatics', '84', '3', '167-176', '10.1159/000376585',
                   'WHO-5 is a valid, sensitive measure of well-being; low scores warrant a follow-up conversation.'),
    'ivarsson2017': _r('Ivarsson A, Johnson U, Andersen MB, Tranaeus U, Stenling A, Lindwall M', 2017,
                       'Psychosocial factors and sport injuries: meta-analyses for prediction and prevention',
                       'Sports Medicine', '47', '2', '353-365', '10.1007/s40279-016-0578-x',
                       'Stress responses and negative life-event stress are associated with higher injury rates; psychological programmes can reduce them.'),
    'foster2001': _r('Foster C, Florhaug JA, Franklin J, Gottschall L, Hrovatin LA, Parker S, Doleshal P, Dodge C', 2001,
                     'A new approach to monitoring exercise training', 'Journal of Strength and Conditioning Research', '15', '1', '109-115',
                     '10.1519/00124278-200102000-00019',
                     'Session RPE times duration is a valid, simple measure of internal training load.'),
    'gabbett2016': _r('Gabbett TJ', 2016, 'The training-injury prevention paradox: should athletes be training smarter and harder?',
                      'British Journal of Sports Medicine', '50', '5', '273-280', '10.1136/bjsports-2015-095788',
                      'Rapid spikes in load relative to what the athlete is used to are linked with more injuries, while high chronic load can protect.'),
    'impellizzeri2020': _r('Impellizzeri FM, Tenan MS, Kempton T, Novak A, Coutts AJ', 2020,
                           'Acute:chronic workload ratio: conceptual issues and fundamental pitfalls',
                           'International Journal of Sports Physiology and Performance', '15', '6', '907-913', '10.1123/ijspp.2019-0864',
                           'The acute:chronic workload ratio has statistical flaws; it should not be used alone to predict injury.'),
    'soligard2016': _r('Soligard T, Schwellnus M, Alonso JM, Bahr R, Clarsen B, Dijkstra HP, et al.', 2016,
                       'How much is too much? (Part 1) International Olympic Committee consensus statement on load in sport and risk of injury',
                       'British Journal of Sports Medicine', '50', '17', '1030-1041', '10.1136/bjsports-2016-096581',
                       'Poorly managed training and competition load, and non-sport stress, raise injury and illness risk.'),
    # ---- nutrition and body (P07)
    'mountjoy2023': _r('Mountjoy M, Ackerman KE, Bailey DM, Burke LM, Constantini N, Hackney AC, et al.', 2023,
                       "2023 International Olympic Committee's (IOC) consensus statement on Relative Energy Deficiency in Sport (REDs)",
                       'British Journal of Sports Medicine', '57', '17', '1073-1098', '10.1136/bjsports-2023-106994',
                       'Low energy availability can impair health and performance (bone, hormones, immunity, mood, training response).'),
    'loucks2011': _r('Loucks AB, Kiens B, Wright HH', 2011, 'Energy availability in athletes',
                     'Journal of Sports Sciences', '29', 'sup1', 'S7-S15', '10.1080/02640414.2011.588958',
                     'Energy availability (intake minus exercise energy, per kg fat-free mass) below about 30 kcal/kg FFM disrupts metabolic and hormonal function.'),
    'thomas2016': _r('Thomas DT, Erdman KA, Burke LM', 2016,
                     'American College of Sports Medicine Joint Position Statement. Nutrition and athletic performance',
                     'Medicine & Science in Sports & Exercise', '48', '3', '543-568', '10.1249/MSS.0000000000000852',
                     'Position statement on energy, carbohydrate, protein, fat, micronutrient and fluid needs of athletes.', pmid='26891166'),
    'burke2011': _r('Burke LM, Hawley JA, Wong SHS, Jeukendrup AE', 2011, 'Carbohydrates for training and competition',
                    'Journal of Sports Sciences', '29', 'sup1', 'S17-S27', '10.1080/02640414.2011.585473',
                    'Daily carbohydrate needs scale with training load (about 3-12 g/kg/day); low intake can limit high-intensity work.'),
    'kerksick2017': _r('Kerksick CM, Arent S, Schoenfeld BJ, Stout JR, Campbell B, Wilborn CD, et al.', 2017,
                       'International society of sports nutrition position stand: nutrient timing',
                       'Journal of the International Society of Sports Nutrition', '14', None, '33', '10.1186/s12970-017-0189-4',
                       'Carbohydrate during hard sessions longer than about an hour can support performance.'),
    'jeukendrup2014': _r('Jeukendrup A', 2014, 'A step towards personalized sports nutrition: carbohydrate intake during exercise',
                         'Sports Medicine', '44', 'Suppl 1', 'S25-S33', '10.1007/s40279-014-0148-z',
                         'How much carbohydrate is useful during exercise depends on the duration and intensity of the session.'),
    'mcdermott2017': _r('McDermott BP, Anderson SA, Armstrong LE, Casa DJ, Cheuvront SN, Cooper L, et al.', 2017,
                        "National Athletic Trainers' Association Position Statement: Fluid Replacement for the Physically Active",
                        'Journal of Athletic Training', '52', '9', '877-895', '10.4085/1062-6050-52.9.02',
                        'Fluid and sodium needs differ between people; body-mass change corrected for fluid and urine gives the sweat rate.'),
    'jager2017': _r('Jager R, Kerksick CM, Campbell BI, Cribb PJ, Wells SD, Skwiat TM, et al.', 2017,
                    'International Society of Sports Nutrition Position Stand: protein and exercise',
                    'Journal of the International Society of Sports Nutrition', '14', None, '20', '10.1186/s12970-017-0177-8',
                    'About 1.4-2.0 g protein per kg per day supports training adaptation and recovery in most athletes.'),
    'guest2021': _r('Guest NS, VanDusseldorp TA, Nelson MT, Grgic J, Schoenfeld BJ, Jenkins NDM, et al.', 2021,
                    'International society of sports nutrition position stand: caffeine and exercise performance',
                    'Journal of the International Society of Sports Nutrition', '18', None, '1', '10.1186/s12970-020-00383-4',
                    'Caffeine at about 3-6 mg/kg improves performance; higher doses add side effects and late intake can disturb sleep.'),
    'ackland2012': _r('Ackland TR, Lohman TG, Sundgot-Borgen J, Maughan RJ, Meyer NL, Stewart AD, Muller W', 2012,
                      'Current status of body composition assessment in sport', 'Sports Medicine', '42', '3', '227-249',
                      '10.2165/11597140-000000000-00000',
                      'Body-fat estimates differ between methods (DXA, skinfolds, BIA); track change with the same method and conditions.'),
    'sawka2007': _r('Sawka MN, Burke LM, Eichner ER, Maughan RJ, Montain SJ, Stachenfeld NS', 2007,
                    'American College of Sports Medicine position stand. Exercise and fluid replacement',
                    'Medicine & Science in Sports & Exercise', '39', '2', '377-390', '10.1249/mss.0b013e31802ca597',
                    'Body water losses above about 2% of body mass can degrade aerobic and cognitive performance, more so in heat.', pmid='17277604'),
    # ---- environment and travel (P08)
    'racinais2015': _r('Racinais S, Alonso JM, Coutts AJ, Flouris AD, Girard O, Gonzalez-Alonso J, et al.', 2015,
                       'Consensus recommendations on training and competing in the heat',
                       'British Journal of Sports Medicine', '49', '18', '1164-1173', '10.1136/bjsports-2015-094915',
                       'Heat lowers endurance performance and raises heat-illness risk; 1-2 weeks of heat acclimation reduces both.'),
    'periard2015': _r('Periard JD, Racinais S, Sawka MN', 2015,
                      'Adaptations and mechanisms of human heat acclimation: applications for competitive athletes and sports',
                      'Scandinavian Journal of Medicine & Science in Sports', '25', 'S1', '20-38', '10.1111/sms.12408',
                      'Heat acclimation lowers heart rate and core temperature and raises sweat rate and plasma volume over days to weeks.'),
    'ely2007': _r('Ely MR, Cheuvront SN, Roberts WO, Montain SJ', 2007, 'Impact of weather on marathon-running performance',
                  'Medicine & Science in Sports & Exercise', '39', '3', '487-493', '10.1249/mss.0b013e31802d3aba',
                  'Marathon times slow progressively as WBGT rises above cool conditions, more for slower runners.'),
    'wehrlin2006': _r('Wehrlin JP, Hallen J', 2006, 'Linear decrease in VO2max and performance with increasing altitude in endurance athletes',
                      'European Journal of Applied Physiology', '96', '4', '404-412', '10.1007/s00421-005-0081-9',
                      'VO2 max and endurance performance fall roughly linearly with altitude, already from moderate altitude.'),
    'waterhouse2007': _r('Waterhouse J, Reilly T, Atkinson G, Edwards B', 2007, 'Jet lag: trends and coping strategies',
                         'The Lancet', '369', '9567', '1117-1129', '10.1016/S0140-6736(07)60529-7',
                         'Jet lag after crossing time zones disturbs sleep, alertness and performance for several days; light timing speeds adjustment.'),
    'jvr2020': _r('Janse van Rensburg DCC, Jansen van Rensburg A, Fowler P, Fullagar H, Stevens D, Halson S, et al.', 2020,
                  'How to manage travel fatigue and jet lag in athletes? A systematic review of interventions',
                  'British Journal of Sports Medicine', '54', '16', '960-968', '10.1136/bjsports-2019-101635',
                  'Reviews interventions (light exposure, sleep scheduling, melatonin, exercise timing) for travel fatigue and jet lag in athletes.',
                  pmid='32303523'),
    # ---- injury screening (P09)
    'opar2015': _r('Opar DA, Williams MD, Timmins RG, Hickey J, Duhig SJ, Shield AJ', 2015,
                   'Eccentric hamstring strength and hamstring injury risk in Australian footballers',
                   'Medicine & Science in Sports & Exercise', '47', '4', '857-865', '10.1249/MSS.0000000000000465',
                   'Lower eccentric (Nordic) hamstring strength was associated with a higher risk of hamstring strain injury.'),
    'vandyk2019': _r('van Dyk N, Behan FP, Whiteley R', 2019,
                     'Including the Nordic hamstring exercise in injury prevention programmes halves the rate of hamstring injuries: a systematic review and meta-analysis of 8459 athletes',
                     'British Journal of Sports Medicine', '53', '21', '1362-1370', '10.1136/bjsports-2018-100045',
                     'Programmes that include the Nordic hamstring exercise reduce hamstring injuries by about half.'),
    'tyler2001': _r('Tyler TF, Nicholas SJ, Campbell RJ, McHugh MP', 2001,
                    'The association of hip strength and flexibility with the incidence of adductor muscle strains in professional ice hockey players',
                    'The American Journal of Sports Medicine', '29', '2', '124-128', '10.1177/03635465010290020301',
                    'Adductor strength below about 80% of abductor strength was associated with more adductor strains.'),
    'plisky2006': _r('Plisky PJ, Rauh MJ, Kaminski TW, Underwood FB', 2006,
                     'Star Excursion Balance Test as a predictor of lower extremity injury in high school basketball players',
                     "Journal of Orthopaedic & Sports Physical Therapy", '36', '12', '911-919', '10.2519/jospt.2006.2244',
                     'A left-right anterior reach difference of 4 cm or more was associated with higher lower-limb injury risk.'),
    'grindem2016': _r('Grindem H, Snyder-Mackler L, Moksnes H, Engebretsen L, Risberg MA', 2016,
                      'Simple decision rules can reduce reinjury risk by 84% after ACL reconstruction: the Delaware-Oslo ACL cohort study',
                      'British Journal of Sports Medicine', '50', '13', '804-808', '10.1136/bjsports-2016-096031',
                      'Returning to sport with quadriceps and hop limb symmetry below 90% was associated with more knee reinjuries.'),
}

# Which references fit which metrics. First matching topic wins, so specific topics come before broad ones.
TOPICS = [
    ('sleep_eeg_swa', 'Slow-wave sleep and slow-wave activity', r'^eeg\.(delta_nrem|delta_n3|rel_delta_nrem|swa_|sw_)|^psg\.n3', ['dijk2009', 'ohayon2004']),
    ('sleep_eeg_spindles', 'Sleep spindles', r'^eeg\.(sigma|spindle)', ['fernandez2020']),
    ('sleep_eeg_other', 'Sleep EEG', r'^eeg\.(beta_nrem|theta_rem)', ['walsh2021', 'ohayon2004']),
    ('psg', 'Sleep study architecture', r'^psg\.', ['ohayon2004', 'walsh2021', 'fullagar2015']),
    ('sleep', 'Sleep duration and quality', r'^sleep\.|^wellness\.sleep', ['fullagar2015', 'walsh2021', 'watson2017', 'milewski2014']),
    ('hrv', 'Heart rate variability', r'^hrv\.(?!mean_nn)|rmssd|^heart\.ln', ['plews2013', 'buchheit2014', 'shaffer2017']),
    ('resting_hr', 'Resting heart rate', r'^heart\.resting|^hrv\.mean_nn|^hr\.rest', ['buchheit2014', 'meeusen2013']),
    ('hr_recovery', 'Heart-rate recovery and exercise heart rate', r'^hr\.(hrr|recovery|t30|end_|rise)', ['daanen2012', 'buchheit2014']),
    ('vo2', 'VO2 max and peak exercise', r'^vo2\.|^power\.peak|^hr\.peak|^hr\.exercise_peak', ['bassett2000', 'midgley2007', 'mujika2000']),
    ('lactate', 'Lactate thresholds', r'^lactate\.', ['faude2009', 'jamnick2020']),
    ('ck', 'Creatine kinase (muscle damage)', r'\.ck(\.|$)|creatine', ['brancaccio2007', 'lee2017']),
    ('hormones', 'Cortisol and testosterone', r'cortisol|testosterone|t_c_ratio', ['cadegiani2017', 'meeusen2013', 'lee2017']),
    ('iron', 'Iron status and haemoglobin', r'ferritin|\.hb(\.|$)|haemoglobin|hemoglobin|transferrin|iron', ['sim2019', 'peeling2008']),
    ('vitamin_d', 'Vitamin D', r'vitd|vit_d|vitamin_d|25_oh', ['owens2018']),
    ('inflammation', 'Inflammation markers', r'\.crp(\.|$)|c_reactive|\.il6', ['lee2017', 'peeling2008']),
    ('blood_other', 'Blood markers', r'^(bio|blood|inj)\.(?!.*(rel_|eeg))', ['lee2017']),
    ('eeg_alpha_peak', 'Alpha peak frequency', r'alpha_peak|alpha_cog|peak_alpha', ['klimesch1999']),
    ('eeg_aperiodic', 'Aperiodic EEG exponent', r'aperiodic', ['donoghue2020']),
    ('eeg_p300', 'P300', r'p300', ['polich2007']),
    ('eeg_waking', 'Waking EEG power', r'^eeg\.', ['cajochen1995', 'craig2012', 'wascher2014', 'klimesch1999']),
    ('reaction', 'Reaction time and vigilance', r'reaction', ['lim2010']),
    ('asymmetry_hop', 'Hop limb symmetry', r'hop_', ['grindem2016', 'bishop2018']),
    ('asymmetry_balance', 'Y-balance reach', r'ybal', ['plisky2006']),
    ('nordic', 'Eccentric hamstring strength', r'nordic', ['opar2015', 'vandyk2019']),
    ('hip_groin', 'Hip adductor and abductor strength', r'hip_add_n|hip_abd|add_abd', ['tyler2001']),
    ('asymmetry', 'Between-limb asymmetry', r'_si_pct|asym|lsi', ['bishop2018']),
    ('running_form', 'Running form', r'^gait\.|^endurance\.(cadence|step_length|contact|duty|vertical|trunk|knee)|^vid\.run_', ['heiderscheit2011', 'moore2016', 'ceyssens2019']),
    ('lifting_form', 'Lifting form', r'^vid\.lift_', ['schoenfeld2010']),
    ('cycling_form', 'Cycling position', r'^vid\.cyc_', ['bini2011']),
    ('sprint', 'Sprint mechanics', r'^sprint\.', ['samozino2016', 'morin2016']),
    ('strength', 'Maximal strength', r'^strength\.|^comp\.(e1rm|weight)', ['suchomel2016']),
    ('endurance', 'Endurance performance and economy', r'^endurance\.', ['barnes2015', 'bassett2000']),
    ('competition', 'Competition performance', r'^comp\.', ['malcata2014']),
    ('perceived_recovery', 'Perceived recovery', r'^recovery\.prs', ['laurent2011', 'saw2016']),
    ('soreness', 'Muscle soreness', r'^soreness\.|^wellness\.soreness', ['cheung2003', 'mclean2010']),
    ('wellness', 'Wellness questionnaire', r'^wellness\.', ['saw2016', 'mclean2010']),
    ('mood', 'Mood (BRUMS)', r'^brums\.', ['terry2003', 'morgan1987', 'saw2016']),
    ('stress', 'Stress', r'^dass\.|stress', ['lovibond1995', 'ivarsson2017']),
    ('wellbeing', 'Well-being (WHO-5)', r'who5', ['topp2015']),
    ('load', 'Training load', r'rpe|acwr|acute|chronic|^load\.|workload|^atlas\.demand', ['foster2001', 'gabbett2016', 'impellizzeri2020', 'soligard2016']),
    ('motivation', 'Motivation and mindset', r'^atlas\.(motivation|mindset)', ['saw2016', 'morgan1987']),
    ('session_fuel', 'Fueling during a session', r'^diet\.session_', ['kerksick2017', 'jeukendrup2014', 'mcdermott2017']),
    ('energy', 'Energy intake and availability', r'^diet\.(energy|ea_)', ['mountjoy2023', 'loucks2011']),
    ('carbohydrate', 'Carbohydrate intake', r'^diet\.carb', ['burke2011', 'thomas2016']),
    ('protein', 'Protein intake', r'^diet\.protein', ['jager2017', 'thomas2016']),
    ('caffeine', 'Caffeine', r'caffeine', ['guest2021']),
    ('diet_iron', 'Dietary iron', r'^diet\.iron', ['sim2019', 'thomas2016']),
    ('diet_vitd', 'Dietary vitamin D and calcium', r'^diet\.(vit_d|calcium)', ['owens2018', 'thomas2016']),
    ('diet_other', 'Diet', r'^diet\.', ['thomas2016']),
    ('body', 'Body mass and composition', r'^body\.', ['ackland2012', 'mountjoy2023']),
    ('hydration', 'Hydration', r'hydration|sweat|fluid|urine', ['sawka2007', 'mcdermott2017']),
    ('altitude', 'Altitude', r'^env\.altitude', ['wehrlin2006']),
    ('heat', 'Heat and humidity', r'^env\.', ['racinais2015', 'periard2015', 'ely2007']),
    ('travel', 'Travel and jet lag', r'^travel\.', ['waterhouse2007', 'jvr2020']),
]
_TOPICS = [(tid, label, re.compile(rx, re.I), refs) for tid, label, rx, refs in TOPICS]
MAX_PER_SECTION = 10
MAX_INTEGRATED = 24


def topic_for(metric_id: str) -> tuple[str, str, list[str]] | None:
    for tid, label, rx, refs in _TOPICS:
        if rx.search(metric_id or ''):
            return tid, label, refs
    return None


def short_cite(key: str) -> str:
    ref = REFERENCES[key]
    names = [a.strip() for a in ref['authors'].split(',') if a.strip() and a.strip() != 'et al.']
    first = names[0].rsplit(' ', 1)[0] if ' ' in names[0] else names[0]
    if len(names) == 1:
        who = first
    elif len(names) == 2 and 'et al.' not in ref['authors']:
        second = names[1].rsplit(' ', 1)[0] if ' ' in names[1] else names[1]
        who = f'{first} and {second}'
    else:
        who = f'{first} et al.'
    return f'{who}, {ref["year"]}'


def url(key: str) -> str:
    return 'https://doi.org/' + REFERENCES[key]['doi']


def full_cite(key: str) -> str:
    r = REFERENCES[key]
    vol = r['volume'] + (f'({r["issue"]})' if r['issue'] else '')
    title = r['title'] if r['title'][-1:] in '?!.' else r['title'] + '.'
    return f'{r["authors"]} ({r["year"]}). {title} {r["journal"]}, {vol}, {r["pages"]}.'


def entry(key: str, topics: list[str] | None = None) -> dict:
    r = REFERENCES[key]
    out = {'key': key, 'cite_as': f'[ref:{key}]', 'short': short_cite(key), 'reference': full_cite(key),
           'doi': r['doi'], 'url': url(key), 'finding': r['finding']}
    if r.get('pmid'):
        out['pubmed'] = f'https://pubmed.ncbi.nlm.nih.gov/{r["pmid"]}/'
    if topics:
        out['topics'] = topics
    return out


def for_rows(rows: list[dict], limit: int = MAX_PER_SECTION) -> list[dict]:
    """References that fit these evidence rows, in row order (callers pass deviations first). Each carries the topics
    (metric groups) it was chosen for, so the AI cites it next to the right finding."""
    order, topics = [], {}
    for row in rows:
        hit = topic_for(str(row.get('metric_id') or ''))
        if not hit:
            continue
        _tid, label, refs = hit
        for k in refs:
            if k not in topics:
                order.append(k)
                topics[k] = []
            if label not in topics[k]:
                topics[k].append(label)
    return [entry(k, topics[k]) for k in order[:limit]]


# ---------------------------------------------------------------- checking and rendering the AI's citations

MARKER = re.compile(r'\[\s*ref\s*:\s*([A-Za-z0-9_-]+)\s*\]')
# Reference-like text the AI wrote itself instead of a marker, e.g. "(Smith et al., 2019)" or "Smith and Jones (2019)".
_FREE = re.compile(r'\(\s*[A-Z][A-Za-z\'-]+(?:\s+(?:et al\.?|and|&)\s*[A-Za-z\'.-]*)?,?\s+(?:19|20)\d{2}[a-z]?\s*\)'
                   r'|\b[A-Z][A-Za-z\'-]+\s+(?:et al\.?|and [A-Z][A-Za-z\'-]+)\s*\(\s*(?:19|20)\d{2}[a-z]?\s*\)')


def used_keys(text: str) -> list[str]:
    seen = []
    for m in MARKER.finditer(text or ''):
        k = m.group(1).lower()
        if k not in seen:
            seen.append(k)
    return seen


def citation_warnings(text: str) -> list[str]:
    """Markers whose key is not in the checked library (dropped when shown) and reference-like text written without a
    marker (removed when shown). Either means the model tried to cite something that was not checked."""
    bad = [f'unknown reference "{k}"' for k in used_keys(text) if k not in REFERENCES]
    bad += [f'unchecked citation "{m.group(0).strip()}"' for m in _FREE.finditer(MARKER.sub(' ', text or ''))]
    return sorted(set(bad))


def strip_free_citations(text: str) -> str:
    return _FREE.sub('', text or '')


def link_markers_html(escaped: str) -> str:
    """In already-escaped HTML: [ref:key] -> a readable link; unknown keys are removed (never shown as a citation)."""
    def sub(m):
        k = m.group(1).lower()
        if k not in REFERENCES:
            return ''
        return (f'<a class="research-cite" href="{_html.escape(url(k))}" target="_blank" rel="noopener" '
                f'title="{_html.escape(REFERENCES[k]["title"])}">({_html.escape(short_cite(k))})</a>')
    out = MARKER.sub(sub, escaped)
    out = re.sub(r'\)</a>\s*<a class="research-cite"([^>]*)>\(', r';</a> <a class="research-cite"\1>', out)
    return re.sub(r'[ \t]+([.,;:])', r'\1', out)


def markers_to_text(text: str) -> str:
    """Plain text (chat fields shown as text): [ref:key] -> "(Author et al., 2013)"; unknown keys and free citations removed."""
    def sub(m):
        k = m.group(1).lower()
        return f'({short_cite(k)})' if k in REFERENCES else ''
    out = MARKER.sub(sub, strip_free_citations(text or ''))
    out = re.sub(r'\)\s*\(', '; ', out)
    return re.sub(r'[ \t]+([.,;:])', r'\1', out).strip()


def list_html(keys: list[str], heading: str = 'Research cited') -> str:
    keys = [k for k in keys if k in REFERENCES]
    if not keys:
        return ''
    items = []
    for k in keys:
        r = REFERENCES[k]
        links = f'<a href="{_html.escape(url(k))}" target="_blank" rel="noopener">doi:{_html.escape(r["doi"])}</a>'
        if r.get('pmid'):
            links += f' · <a href="https://pubmed.ncbi.nlm.nih.gov/{r["pmid"]}/" target="_blank" rel="noopener">PubMed {r["pmid"]}</a>'
        items.append(f'<li>{_html.escape(full_cite(k))} {links}</li>')
    return f'<div class="research-list"><h4>{_html.escape(heading)}</h4><ol>{"".join(items)}</ol></div>'


def chat_links(keys: list[str]) -> list[dict]:
    return [{'key': k, 'short': short_cite(k), 'title': REFERENCES[k]['title'], 'journal': REFERENCES[k]['journal'],
             'url': url(k)} for k in keys if k in REFERENCES]
