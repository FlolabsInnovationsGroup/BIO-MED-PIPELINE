"""Build backend/atlas/data/device_registry.json from the 72-device matrix (Wearable-Integration-Matrix-72.xlsx).

    python tools/build_device_registry.py path/to/Wearable-Integration-Matrix-72.xlsx

Every column of every row is copied as written (`original`). The rest of each entry is the capability manifest: which
connector serves the device, by which route, which metrics it would give, what it needs and how far the work is.

"Verified" in the matrix means that a maker's documentation was read. It never means that a connector exists, so the
implementation status is set here by hand, row by row (BUILT), and everything else is "Research-listed".
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

import openpyxl

SHEET = '72-device matrix'
OUT = Path(__file__).resolve().parents[1] / 'backend' / 'atlas' / 'data' / 'device_registry.json'
FAMILY = {'Manufacturer API': 'A', 'Own app (SDK or Bluetooth)': 'C', 'File import': 'D', 'Aggregator or hub': 'B',
          'Partner agreement': 'F', 'Lab connector': 'C', 'No integration': None, 'Manual entry': None}

# measure words in the matrix -> metric codes of backend/atlas/connectors/canonical.py ('' = a group with no single metric)
MEASURES = {
    'hr': ['heart_rate'], 'hrv': ['hrv.rmssd'], 'rr': ['rr_interval'], 'ppi': ['ppi_interval'], 'ecg': ['ecg'], 'ecg (6 leads)': ['ecg'],
    'ppg': ['ppg'], 'eda': ['eda'], 'emg': ['emg'], 'spo2': ['spo2'], 'sleep': ['sleep.duration'], 'temperature': ['temperature.skin'],
    'breathing': ['respiration'], 'breathing force': ['respiration'], 'rate': ['respiratory_rate'], 'weight': ['body.mass'],
    'body composition': ['body.fat'], 'glucose': ['glucose'], 'glucose (with cgm)': ['glucose'], 'stress': ['vendor.stress'],
    'recovery': ['vendor.recovery'], 'strain': ['vendor.strain'], 'bia': ['body.impedance'], 'daily health': ['vendor.daily'],
    'activities': ['activity.duration', 'activity.distance'], 'activity': ['activity.duration'], 'workouts': ['activity.duration'],
    'gps': ['position'], 'route': ['position'], 'gnss': ['position'], 'motion': ['acceleration'], 'acceleration': ['acceleration'],
    'imu': ['acceleration', 'angular_velocity'], 'inertial data': ['acceleration', 'angular_velocity'], 'inertial load': ['vendor.load'],
    'load': ['vendor.load'], 'speed': ['speed'], 'steps': ['steps'], 'cadence': ['cadence'], 'running power': ['power'],
    'ground time': ['ground_contact_time'], 'running dynamics': ['ground_contact_time'], 'orientation': ['orientation'],
    'joint angles': ['joint_angle'], 'impact': ['impact'], 'head impacts': ['impact'], 'foot motion': ['foot_motion'],
    'foot pressure': ['plantar_pressure'], 'plantar pressure': ['plantar_pressure'], 'pronation': ['pronation'], 'force': ['force'],
    'vertical force': ['force'], 'strength': ['force'], 'indoor position': ['position'], 'uwb or gps position': ['position'],
    'rfid position': ['position'], 'shots': ['shots'], 'player and ball position': ['position'], 'bat speed': ['bat_speed'],
    'swing path': ['swing_path'], 'swim pace': ['speed'], 'stroke': ['stroke_count'], 'swim laps': ['activity.laps'], 'eeg': ['eeg'],
    'eeg (8 channels)': ['eeg'], 'fnirs (athena)': ['fnirs'], 'core temperature': ['temperature.core'],
    'core temperature estimate': ['temperature.core'], 'skin temperature': ['temperature.skin'], 'sweat rate': ['sweat_rate'],
    'electrolytes': ['sweat_electrolytes'], 'chloride': ['sweat_electrolytes'], 'muscle oxygen (smo2)': ['smo2'],
    'total haemoglobin': ['total_haemoglobin'], 'vo2': ['vo2'], 'vco2': ['vco2'], 'ventilation': ['ventilation'],
    'water intake': ['water_intake'], 'wbgt': ['environment.wbgt'], 'humidity': ['environment.humidity'], 'wind': ['environment.wind'],
    'pressure': ['environment.pressure']}
PERFORMANCE = ('activity.', 'position', 'acceleration', 'angular_velocity', 'speed', 'steps', 'cadence', 'power', 'ground_contact_time',
               'orientation', 'joint_angle', 'impact', 'foot_motion', 'plantar_pressure', 'pronation', 'force', 'shots', 'bat_speed',
               'swing_path', 'stroke_count', 'vendor.load', 'vendor.strain', 'environment.')
NEURO = ('eeg', 'fnirs')

# rows with code in this repository: row -> (connector, routes, note). None of them was tested with a real device or account.
IN_DEV = 'In development'
BUILT = {
    1: ('garmin', ['A', 'D'], 'FIT files are read now. The push API is coded and waits for a Garmin developer app.'),
    2: ('garmin', ['A', 'D'], 'Same connector as row 1.'),
    3: ('applehealth', ['B', 'D'], 'export.zip is read now. The phone bridge has its server side and an iOS source draft; the iOS app was never built.'),
    5: ('googlehealth', ['A', 'D'], 'Takeout files are read now. The Google Health connector covers food days only so far.'),
    6: ('coros', ['D'], 'FIT files exported from the COROS app are read now. The Partner API needs an approval from COROS.'),
    8: ('polar', ['A', 'D'], 'AccessLink is coded and waits for client keys. FIT, TCX and GPX files are read now.'),
    9: ('polar', ['A', 'D'], 'Same AccessLink connector as row 8; not checked with this model.'),
    10: ('account_export', ['D'], 'The CSV export is read now. The WHOOP API is not coded.'),
    12: ('withings', ['A'], 'Sleep and weigh-ins are coded and wait for client keys. ECG, SpO2 and temperature are not read yet.'),
    13: ('account_export', ['D'], "The CSV export is read now and stays out of AI (Oura's terms). The Oura API is not coded."),
    16: ('polar_h10', ['C'], 'The server side of live ECG, RR, heart rate and motion is tested with a simulated stream. The iOS source draft was never built.'),
    18: ('garmin', ['D'], 'Read from the FIT file of the paired watch when that file lists the strap.'),
    19: ('wahoo', ['A', 'D'], 'The Wahoo cloud connector is coded and waits for client keys.'),
    43: ('intervals', ['A'], 'Through Intervals.icu, coded and waiting for client keys; not checked with FORM data.'),
    54: ('eeg_file', ['D'], 'Mind Monitor CSV goes to the existing EEG pipeline (P02).'),
    55: ('eeg_file', ['D'], 'EDF goes to the existing EEG pipeline (P02); not checked with an EPOC X file.'),
    58: ('eeg_file', ['D'], 'BrainVision files go to the existing EEG pipeline (P02); not checked with a LiveAmp file.'),
    69: ('withings', ['A'], 'Same connector as row 12.'),
    70: ('withings', ['A'], 'Same connector as row 12.'),
}
# connectors the plan names but nobody has coded: row -> connector id
PLANNED = {4: 'samsung_health', 7: 'suunto', 11: 'health_connect', 14: 'ultrahuman', 15: 'samsung_health', 17: 'polar_ble', 20: 'movesense',
           21: 'lsl', 22: 'edf_file', 23: 'edf_file', 24: 'cloud_object_s3', 25: 'kardia', 26: 'catapult', 27: 'catapult_csv', 28: 'catapult',
           29: 'statsports', 30: 'activity_file', 31: 'polar_team_pro', 32: 'kinexon', 33: 'zebra', 34: 'shottracker', 35: 'imu_csv',
           37: 'imu_csv', 38: 'lsl', 39: 'activity_file', 41: 'runscribe_csv', 42: 'moticon_file', 44: 'applehealth', 45: 'prevent',
           46: 'blast_csv', 47: 'hawkin', 48: 'vald', 49: 'emg_file', 50: 'emg_file', 51: 'opensignals_file', 53: 'emg_file', 56: 'eeg_file',
           57: 'lsl', 59: 'eeg_file', 60: 'activity_file', 61: 'cortemp_file', 62: 'nix_file', 64: 'activity_file', 65: 'cpet_file',
           66: 'cpet_file', 67: 'lsl', 68: 'dexcom', 71: 'health_connect', 72: 'kestrel_csv'}
# permissions known from the makers' documentation; everything else says that it has not been checked
SCOPES = {'garmin': ['HEALTH_EXPORT', 'ACTIVITY_EXPORT'], 'polar': ['accesslink.read_all'], 'withings': ['user.metrics', 'user.activity'],
          'intervals': ['ACTIVITY:READ', 'WELLNESS:READ']}
PHONE = {'applehealth': ['HealthKit read access, type by type', 'HealthKit background delivery'], 'polar_h10': ['Bluetooth', 'Bluetooth in the background'],
         'samsung_health': ['Samsung Health data permissions, type by type'], 'health_connect': ['Health Connect read permissions, type by type'],
         'polar_ble': ['Bluetooth'], 'movesense': ['Bluetooth']}
# how a FIT file or a provider names the device: used to link a real device to its row, never to guess
MATCH = {1: {'garmin_product': ['fr965'], 'name': r'forerunner 965'},
         2: {'garmin_product': ['fenix8', 'fenix8_small', 'fenix8_solar', 'fenix8_solar_large', 'vivoactive5'], 'name': r'(f[eē]nix 8|v[ií]voactive 5)\b'},
         3: {'name': r'^apple watch', 'hardware': r'^Watch\d'}, 6: {'name': r'coros pace 3\b'}, 8: {'name': r'(polar )?vantage v3\b'},
         9: {'name': r'^polar loop\b'}, 16: {'name': r'^polar h10\b'}, 17: {'name': r'verity sense'},
         18: {'garmin_product': ['hrm_pro_plus'], 'name': r'hrm-pro plus'}}


def slug(s: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', s.lower().replace('ē', 'e').replace('í', 'i')).strip('_')


def domain(code: str) -> str:
    return 'neuro' if code.startswith(NEURO) else 'performance' if code.startswith(PERFORMANCE) else 'biomedical'


def entry(row: dict, links: dict) -> dict:
    no = int(row['No'])
    metrics, unmapped = [], []
    for word in re.split(r',\s*', str(row['Measures'] or '')):
        codes = MEASURES.get(word.strip().lower())
        if codes is None:
            unmapped.append(word)
        for code in codes or []:
            if no == 72 and code == 'temperature.skin':
                code = 'environment.temperature'
            if code not in [m['code'] for m in metrics]:
                metrics.append({'code': code, 'domain': domain(code)})
    built = BUILT.get(no)
    connector = built[0] if built else PLANNED.get(no)
    fam = FAMILY[row['Route type']]
    return {
        'device_id': f'wx{no:02d}_{slug(row["Manufacturer"])}_{slug(row["Model"])}'[:80], 'row': no,
        'manufacturer': row['Manufacturer'], 'model': row['Model'], 'category': row['Category'],
        'recommended_connection': row['Recommended connection'], 'route_type': row['Route type'],
        'priority': row['Pilot priority'], 'evidence': row['Evidence'],
        'open_questions': [] if str(row['Still open'] or '').strip().lower() in ('', 'none', 'none major') else [row['Still open']],
        'connector_id': connector, 'connector_coded': bool(built), 'families': built[1] if built else [fam] if fam else [],
        'supported_metrics': metrics, 'unmapped_measures': unmapped,
        'metrics_basis': "the matrix column 'Measures' (documentation); not proof that the connector delivers each one",
        'required_permissions': {'provider_scopes': SCOPES.get(connector), 'phone': PHONE.get(connector, []),
                                 'note': None if connector in SCOPES or connector in PHONE else 'not checked against the maker documentation yet',
                                 'athlete_consent': sorted({f'collect:{m["domain"]}' for m in metrics})},
        'implementation_status': IN_DEV if built else 'Research-listed',
        'status_note': built[2] if built else ('The plan is not to build this one.' if row['Pilot priority'] == 'Not planned' else 'No code yet.'),
        'match': MATCH.get(no, {}), 'original': row, 'source_links': links}


def main(path: str) -> None:
    data = Path(path).read_bytes()
    ws = openpyxl.load_workbook(path)[SHEET]
    rows = list(ws.iter_rows())
    h = next(i for i, r in enumerate(rows) if str(r[0].value) == 'No')
    head = [str(c.value) for c in rows[h]]
    out = []
    for r in rows[h + 1:]:
        if r[0].value is None:
            continue
        row = {k: c.value for k, c in zip(head, r)}
        out.append(entry(row, {k: c.hyperlink.target for k, c in zip(head, r) if c.hyperlink}))
    assert [d['row'] for d in out] == list(range(1, 73)), 'expected rows 1 to 72'
    doc = {'schema': 'atlas-device-registry/1', 'source_file': Path(path).name, 'source_sha256': hashlib.sha256(data).hexdigest(),
           'built_on': dt.date.today().isoformat(), 'columns': head,
           'note': 'A working list: the original list of 72 names was not found. No device, account or live API was tested.',
           'devices': out}
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(len(out), 'devices;', sum(d['connector_coded'] for d in out), 'with code; unmapped measures:',
          {d['row']: d['unmapped_measures'] for d in out if d['unmapped_measures']})


if __name__ == '__main__':
    main(sys.argv[1])
