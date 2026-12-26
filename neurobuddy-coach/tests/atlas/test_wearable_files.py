"""Sensors inside a watch's file, laboratory recordings, the table import, and the new phone sources.
Every file here is SYNTHETIC, written by this test from the makers' published formats. No real device was used."""
import datetime as dt
import io
import json
import struct

import numpy as np
import pytest

from backend.atlas.connectors import device_registry, labfiles, recordings, synthetic_exports as se, tables
from backend.atlas.connectors.base import Device
from backend.atlas.connectors.exports import ExportError
from backend.atlas.connectors.gateway import find_gaps

from test_atlas_api import cli  # noqa: F401
from test_connectors import _athlete, _connect, _db, _demo_env, dcli  # noqa: F401
from test_wearables import API, START, pair, share, upload, values


def series(f):
    return {x.source_metric: x for x in f.recordings[0].series}


# ---------------------------------------------------------------- FIT with fields a sensor's app added
def fit_with_sensors(fields, rows, maker=1, product=4315, late_end=True) -> bytes:
    """fields: [(name, unit, native number or None)], each a float32 developer field. rows: one list of values per second.
    late_end=False writes the start again as the session's own time, as some watches do."""
    ts, body = (lambda s: int((START - se.FIT_EPOCH).total_seconds() + s)), bytearray()

    def define(local, glob, items, dev=()):
        body.extend(struct.pack('<BBBHB', 0x40 | local | (0x20 if dev else 0), 0, 0, glob, len(items)))
        for x in items:
            body.extend(struct.pack('<BBB', *x))
        if dev:
            body.append(len(dev))
            for x in dev:
                body.extend(struct.pack('<BBB', *x))
    define(0, 0, [(0, 1, 0x00), (1, 2, 0x84), (2, 2, 0x84), (3, 4, 0x8C), (4, 4, 0x86)])
    body.extend(struct.pack('<BBHHII', 0, 4, maker, product, 3999000002, ts(0)))
    define(1, 207, [(1, 16, 0x0D), (3, 1, 0x02)])
    body.extend(struct.pack('<B16sB', 1, b'SYNTHETIC APP 01', 0))
    for i, (name, unit, native) in enumerate(fields):
        define(2, 206, [(0, 1, 0x02), (1, 1, 0x02), (2, 1, 0x02), (3, 32, 0x07), (8, 16, 0x07), (14, 2, 0x84), (15, 1, 0x02)])
        body.extend(struct.pack('<BBBB32s16sHB', 2, 0, i, 0x88, name.encode(), unit.encode(), 20, 0xFF if native is None else native))
    define(3, 20, [(253, 4, 0x86), (3, 1, 0x02)], [(i, 4, 0) for i in range(len(fields))])
    for t, row in enumerate(rows):
        body.extend(struct.pack(f'<BIB{len(row)}f', 3, ts(t), 150, *row))
    n = len(rows) - 1
    define(4, 18, [(253, 4, 0x86), (2, 4, 0x86), (7, 4, 0x86), (5, 1, 0x00)])
    body.extend(struct.pack('<BIIIB', 4, ts(n if late_end else 0), ts(0), n * 1000, 1))
    head = struct.pack('<BBHI4s', 14, 0x20, 2132, len(body), b'.FIT')
    data = head + struct.pack('<H', se.fit_crc(head)) + bytes(body)
    return data + struct.pack('<H', se.fit_crc(data))


def test_sensor_fields_known_answers():
    f = recordings.read(fit_with_sensors(
        [('core_temperature', '°C', 139), ('skin_temperature', '°C', None), ('Vertical Oscillation', 'Centimeters', 39), ('Leg Spring Stiffness', 'KN/m', None),
         ('mySmO2', '%', 57), ('secretScore', 'pts', None), ('Ground Time', 'furlongs', 41)], [[37.5, 34.25, 6.5, 9.5, 61.0, 7.0, 1.0]] * 5), 'SYNTHETIC.fit')
    got = {x.metric: (x.source_unit, x.values[0]) for x in f.recordings[0].series}
    assert got['temperature.core'] == ('C', 37.5) and got['temperature.skin'] == ('C', 34.25) and got['smo2'] == ('%', 61.0)
    assert got['vertical_oscillation'] == ('cm', 6.5) and got['leg_spring_stiffness'] == ('kN/m', 9.5)
    assert 'ground_contact_time' not in got                                    # a unit nobody knows is not guessed
    assert 'secretScore' in f.notes[0] and 'Ground Time' in f.notes[0]


def test_samples_survive_a_session_that_ends_when_it_starts():
    f = recordings.read(fit_with_sensors([('mySmO2', '%', 57)], [[60.0 + i] for i in range(16)], late_end=False), 'SYNTHETIC.fit')
    assert series(f)['heart_rate'].t_ms == [i * 1000 for i in range(16)] and f.recordings[0].session.duration_s == 15


def test_core_and_stryd_fields_arrive_with_their_units(cli):  # noqa: F811
    aid = _athlete(cli)
    assert upload(cli, aid, fit_with_sensors([('core_temperature', '°C', 139), ('Vertical Oscillation', 'Centimeters', 39)], [[38.0, 7.5]] * 4)).status_code == 201
    share(cli, aid, 'biomedical', 'performance')
    sig = {s['metric']: s for s in cli.get(f'{API}/athletes/{aid}/signals').json()['signals']}
    assert sig['temperature.core']['unit'] == 'degC' and sig['temperature.core']['domain'] == 'biomedical'
    csv = cli.get(f'{API}/athletes/{aid}/signals/{sig["vertical_oscillation"]["id"]}').text
    assert csv.rstrip().endswith('3000,75') and '# unit: mm' in csv and 'in cm' in csv                       # 7.5 cm is 75 mm


@pytest.mark.parametrize('name,row', [('Suunto Race', 7), ('Suunto Race S', None), ('stryd 25', 39), ('moxy 3', 64), ('greenteg 5', None), ('OpenBCI Cyton', 56), ('Empatica EmbracePlus', 24)])
def test_sensor_names_and_rows(name, row):
    assert device_registry.match(Device(name)) == row


# ---------------------------------------------------------------- EDF / BDF
def edf(channels, seconds, *, bdf=False, date='05.12.26', plus='', blocks=None) -> bytes:
    """channels: [(label, unit, physical min, max, samples per second, digital values)]"""
    top = 2 ** 23 if bdf else 2 ** 15
    pad = lambda v, n: str(v).encode('latin-1').ljust(n)[:n]  # noqa: E731
    n = len(channels)
    out = (b'\xffBIOSEMI' if bdf else pad('0', 8)) + pad('SYNTHETIC', 80) + pad('SYNTHETIC', 80) + pad(date, 8) + pad('07.30.00', 8) + pad(256 * (n + 1), 8) \
        + pad(plus, 44) + pad(seconds if blocks is None else blocks, 8) + pad(1, 8) + pad(n, 4)
    for col, width in ((0, 16), (None, 80), (1, 8), (2, 8), (3, 8), (-top, 8), (top - 1, 8), (None, 80), (4, 8), (None, 32)):
        for c in channels:
            out += pad('' if col is None else c[col] if col in (0, 1, 2, 3, 4) else col, width)
    for s in range(seconds):
        for c in channels:
            for v in c[5][s * c[4]:(s + 1) * c[4]]:
                out += int(v).to_bytes(3 if bdf else 2, 'little', signed=True)
    return out


@pytest.mark.parametrize('bdf', [False, True])
def test_edf_scale_rates_and_unknown_channels(bdf, tmp_path):
    top = 2 ** 23 if bdf else 2 ** 15
    ch = [('ECG I', 'mV', -10, 10, 4, [0, top - 1, -top, 0] * 3), ('Accelerometer_X', 'mg', -2000, 2000, 2, [top - 1] * 6), ('Mystery', 'xx', 0, 1, 1, [0, 0, 0])]
    data = edf(ch, 3, bdf=bdf)
    f = labfiles.read(data, 'SYNTHETIC.bdf' if bdf else 'SYNTHETIC.edf', True)
    got, s = series(f), f.recordings[0].session
    assert got['ECG I'].metric == 'ecg' and got['ECG I'].source_unit == 'mV' and got['ECG I'].hz == 4 and got['ECG I'].t_ms[:3] == [0, 250, 500]
    assert got['ECG I'].values[1:3] == [10, -10] and got['ECG I'].values[0] == pytest.approx(20 / (2 * top - 1) / 2, abs=1e-9)
    assert got['Accelerometer_X'].metric == 'acceleration.x' and got['Accelerometer_X'].values[0] == 2000
    assert 'Mystery' in f.notes[-1] and s.start_utc is None and s.start_local == '2026-12-05T07:30:00' and s.duration_s == 3
    # the same numbers as an independent reader (MNE)
    import mne
    p = tmp_path / ('SYNTHETIC.bdf' if bdf else 'SYNTHETIC.edf')
    p.write_bytes(edf(ch[:1], 3, bdf=bdf))
    raw = (mne.io.read_raw_bdf if bdf else mne.io.read_raw_edf)(p, preload=True, verbose='ERROR')
    assert raw.info['sfreq'] == 4 and np.allclose(raw.get_data()[0] * 1000, got['ECG I'].values, atol=1e-6)


def test_edf_refuses_what_it_cannot_place():
    ch = [('ECG', 'uV', -100, 100, 4, [1] * 12)]
    with pytest.raises(ExportError, match='pauses'):
        labfiles.read(edf(ch, 3, plus='EDF+D'), 'x.edf')
    short = labfiles.read(edf(ch, 2, blocks=3), 'x.edf')
    assert 'promises 3 blocks and the file holds 2' in short.notes[0] and len(short.recordings[0].series[0].values) == 8
    assert '1 January 1985' in labfiles.read(edf(ch, 3, date='01.01.85'), 'x.edf').notes[0]
    with pytest.raises(ExportError):
        labfiles.read(b'0       ' + b'rubbish' * 50, 'x.edf')


@pytest.mark.parametrize('label,unit,kind,want', [
    ('EEG Fp1-Ref', 'uV', '', ('eeg', 'uV')), ('C3', 'µV', '', ('eeg', 'uV')), ('C3', '', '', None), ('TP9', 'microvolts', 'EEG', ('eeg', 'uV')), ('ch1', '', 'EEG', ('eeg.raw', 'a.u.')),
    ('EMG vastus', 'mV', '', ('emg', 'mV')), ('Resp thorax', 'Ohm', '', ('respiration', 'Ohm')), ('GSR', 'uS', '', ('eda', 'uS')), ('Accel Y', 'm/s^2', '', ('acceleration.y', 'm/s2')),
    ('Accel', 'g', '', None), ('Accel Y', '', '', None), ('Gyro Z', 'deg/s', '', ('angular_velocity.z', 'deg/s')), ('SpO2', '%', '', ('spo2', '%')), ('Temp', 'degC', '', None)])
def test_channel_names(label, unit, kind, want):
    assert labfiles.channel(label, unit, kind) == want


# ---------------------------------------------------------------- OpenSignals, OpenBCI, XDF, Empatica
def opensignals(rows, converted=0, sensors=('ECG', 'LUX')) -> bytes:
    n = len(sensors)
    head = {'00:07:80:00:00:01': {'sensor': list(sensors), 'device name': 'SYNTHETIC', 'column': ['nSeq', 'DI', *(f'CH{i + 1}' for i in range(n))], 'time': '9:33:55.606', 'date': '2026-12-5',
                                  'sampling rate': 100, 'resolution': [16] * n, 'channels': list(range(1, n + 1)), 'device': 'biosignalsplux', 'position': 0, 'convertedValues': converted}}
    return ('# OpenSignals Text File Format\n# ' + json.dumps(head) + '\n# EndOfHeader\n' + ''.join('\t'.join(map(str, r)) + '\t\n' for r in rows)).encode()


def test_opensignals_counts_and_lost_samples():
    f = labfiles.read(opensignals([(i % 65536, 0, 1000 + i, 5) for i in (65533, 65534, 65535, 65536, 65540, 65541)]), 'SYNTHETIC.txt')
    x = f.recordings[0].series[0]
    assert x.metric == 'ecg.raw' and x.source_unit == 'count' and x.values[0] == 1000 + 65533 and x.t_ms == [0, 10, 20, 30, 70, 80]       # 3 lost, over the counter's restart
    assert [g['missing'] for g in find_gaps(x.t_ms, 1000 / x.hz)] == [3] and 'LUX' in f.notes[0] and f.device.key == 'plux:00:07:80:00:00:01'
    assert f.recordings[0].session.start_local == '2026-12-05T09:33:55.606000' and f.recordings[0].session.start_utc is None
    with pytest.raises(ExportError, match='which unit'):
        labfiles.read(opensignals([(0, 0, 1, 1), (1, 0, 1, 1)], converted=1), 'SYNTHETIC.txt')


def openbci(numbers, t0=1_796_457_600.0, board='OpenBCI_GUI$BoardCytonSerial') -> bytes:
    cols = ['Sample Index', 'EXG Channel 0', 'EXG Channel 1', 'Accel Channel 0', 'Accel Channel 1', 'Accel Channel 2', 'Timestamp', 'Marker Channel', 'Timestamp (Formatted)']
    rows = [f'{n % 256}, {i}.5, 2.0, 0.1, 0.2, 0.9, {t0 + n / 250:.6f}, 0, 2026-12-05 00:00:00.000' for i, n in enumerate(numbers)]
    return '\n'.join(['%OpenBCI Raw EXG Data', '%Number of channels = 2', '%Sample Rate = 250 Hz', f'%Board = {board}', ', '.join(cols), *rows]).encode()


def test_openbci_lost_packets_even_more_than_one_round_of_the_counter():
    f = labfiles.read(openbci([*range(10), *range(13, 20), *range(620, 630)]), 'SYNTHETIC.txt')
    x = f.recordings[0].series[0]
    assert (x.metric, x.source_unit, x.hz, x.values[:2]) == ('exg', 'uV', 250, [0.5, 1.5]) and x.t_ms[1] == 4 and f.device.name == 'OpenBCI Cyton'
    assert [g['missing'] for g in find_gaps(x.t_ms, 4)] == [3, 600]
    assert f.recordings[0].session.start_utc == '2026-12-05T08:00:00+00:00' and {s.metric for s in f.recordings[0].series} == {'exg', 'acceleration.x', 'acceleration.y', 'acceleration.z'}
    with pytest.raises(ExportError):
        labfiles.read(openbci([0, 7, 14, 21]), 'SYNTHETIC.txt')


def xdf(streams, when='2026-12-05T08:00:00+0100') -> bytes:
    """A small XDF 1.0 file. streams: [(name, type, rate, [(label, unit)], [(time, values)])]"""
    def chunk(tag, body):
        n = len(body) + 2
        return (b'\x01' + struct.pack('<B', n) if n < 256 else b'\x04' + struct.pack('<I', n)) + struct.pack('<H', tag) + body
    out = b'XDF:' + chunk(1, f'<?xml version="1.0"?><info><version>1.0</version>{f"<datetime>{when}</datetime>" if when else ""}</info>'.encode())
    for sid, (name, kind, rate, chans, samples) in enumerate(streams, 1):
        ch = ''.join(f'<channel><label>{a}</label><unit>{u}</unit></channel>' for a, u in chans)
        out += chunk(2, struct.pack('<I', sid) + (f'<?xml version="1.0"?><info><name>{name}</name><type>{kind}</type><channel_count>{len(chans)}</channel_count><nominal_srate>{rate}</nominal_srate>'
                     f'<channel_format>double64</channel_format><source_id>synthetic-{sid}</source_id><desc><channels>{ch}</channels></desc></info>').encode())
        out += chunk(3, struct.pack('<I', sid) + b'\x04' + struct.pack('<I', len(samples)) + b''.join(b'\x08' + struct.pack('<d', t) + struct.pack(f'<{len(v)}d', *v) for t, v in samples))
        out += chunk(6, struct.pack('<I', sid) + b'<?xml version="1.0"?><info></info>')
    return out


def test_xdf_streams_on_one_clock():
    two = [('Crown', 'EEG', 10, [('C3', 'microvolts'), ('CP3', 'microvolts')], [(100 + i / 10, (i, -i)) for i in range(20)]),
           ('Belt', 'Respiration', 5, [('Force', 'N')], [(100.5 + i / 5, (float(i),)) for i in range(10)]), ('Notes', 'Other', 0, [('x', '')], [(101.0, (1.0,))])]
    f = labfiles.read(xdf(two), 'SYNTHETIC.xdf')
    got, s = series(f), f.recordings[0].session
    assert got['Crown: C3'].metric == 'eeg' and got['Crown: C3'].values[:3] == [0, 1, 2] and got['Crown: C3'].t_ms[1] == pytest.approx(100, abs=0.01)
    assert (got['Belt: Force'].metric, got['Belt: Force'].source_unit) == ('respiration', 'N') and got['Belt: Force'].t_ms[0] == pytest.approx(500, abs=0.01)
    assert 'Notes: x' in f.notes[-1] and s.start_utc == '2026-12-05T07:00:00+00:00' and s.utc_offset_min == 60 and f.device.key == 'lsl:synthetic-1'
    with pytest.raises(ExportError, match='which day'):
        labfiles.read(xdf(two, when=None), 'SYNTHETIC.xdf')
    assert not any('damaged' in n for n in f.notes)
    cut = labfiles.read(xdf(two) + b'\xff' * 40, 'SYNTHETIC.xdf')
    assert any('damaged' in n for n in cut.notes) and len(cut.recordings[0].series[0].values) == 20
    with pytest.raises(ExportError):
        labfiles.read(b'XDF:' + b'\xff' * 40, 'SYNTHETIC.xdf')


def empatica(version=(6, 5, 0)) -> bytes:
    import fastavro
    rec = lambda name, fields: {'type': 'record', 'name': name, 'fields': fields}  # noqa: E731
    fl = lambda n, t: {'name': n, 'type': t}  # noqa: E731
    nums, base = {'type': 'array', 'items': 'float'}, [fl('timestampStart', 'long'), fl('samplingFrequency', 'float')]
    imu = rec('imu', [fl(k, 'int') for k in ('physicalMin', 'physicalMax', 'digitalMin', 'digitalMax')] + [fl('conversionFactor', 'float')])
    schema = rec('SYNTHETIC', [fl('schemaVersion', rec('v', [fl(k, 'int') for k in ('major', 'minor', 'patch')])), fl('timezone', 'int'), fl('deviceSn', 'string'), fl('rawData', rec('raw', [
        fl('accelerometer', rec('acc', base + [fl('imuParams', imu)] + [fl(a, {'type': 'array', 'items': 'int'}) for a in 'xyz'])),
        fl('eda', rec('eda', base + [fl('values', nums)])), fl('bvp', rec('bvp', base + [fl('values', nums)]))]))])
    t0 = 1_796_457_600_000_000
    doc = {'schemaVersion': dict(zip(('major', 'minor', 'patch'), version)), 'timezone': 3600, 'deviceSn': 'SYNTH-1', 'rawData': {
        'accelerometer': {'timestampStart': t0, 'samplingFrequency': 64.0, 'imuParams': {'physicalMin': -16, 'physicalMax': 16, 'digitalMin': -32768, 'digitalMax': 32768, 'conversionFactor': 0.0005},
                          'x': [2048, 0], 'y': [0, 0], 'z': [0, 2048]},
        'eda': {'timestampStart': t0 + 500_000, 'samplingFrequency': 4.0, 'values': [0.5, 0.75]}, 'bvp': {'timestampStart': 0, 'samplingFrequency': 0.0, 'values': []}}}
    out = io.BytesIO()
    fastavro.writer(out, fastavro.parse_schema(schema), [doc])
    return out.getvalue()


def test_empatica_scale_by_file_version():
    new, old = (series(labfiles.read(empatica(v), 'SYNTHETIC.avro')) for v in ((6, 5, 0), (6, 4, 0)))
    assert new['accelerometer.x'].values == pytest.approx([1.024, 0]) and old['accelerometer.x'].values == pytest.approx([1.0, 0.0])       # 2048 x 0.0005; 32 g over 65536 steps
    assert new['eda'].t_ms == [500, 750] and new['eda'].source_unit == 'uS' and set(new) == {'accelerometer.x', 'accelerometer.y', 'accelerometer.z', 'eda'}
    f = labfiles.read(empatica(), 'SYNTHETIC.avro')
    assert f.device.key == 'empatica:SYNTH-1' and f.recordings[0].session.start_local == '2026-12-05T09:00:00'


def test_lab_file_goes_through_the_same_door(cli):  # noqa: F811
    aid = _athlete(cli)
    r = upload(cli, aid, openbci(range(50)), 'SYNTHETIC_openbci.txt')
    assert r.status_code == 201 and r.json()['source'] == 'lab_file' and r.json()['counts'] == {}
    assert cli.get(f'{API}/athletes/{aid}/signals').json()['signals'] == []                                   # not shared yet
    share(cli, aid, 'neuro', 'performance')
    sig = cli.get(f'{API}/athletes/{aid}/signals').json()['signals']
    assert {(s['connector_id'], s['metric'], s['synthetic']) for s in sig} >= {('lab_file', 'exg', 1), ('lab_file', 'acceleration.x', 1)}
    o = cli.get(f'{API}/athletes/{aid}/originals').json()['originals'][0]
    assert cli.get(f'{API}/athletes/{aid}/originals/{o["id"]}').content == openbci(range(50))
    assert cli.post(f'{API}/athletes/{aid}/originals/{o["id"]}/reprocess').json()['signals'] == 5
    assert cli.get(f'{API}/athletes/{aid}/wearables').json()['devices'][0]['registry_row'] == 56
    upload(cli, aid, b'%OpenBCI Raw EXG Data\nbroken', 'SYNTHETIC_broken.txt')
    assert 'not a complete OpenBCI file' in cli.get(f'{API}/athletes/{aid}/wearables').json()['quarantine'][0]['reason']


def test_zip_with_a_watch_file_and_a_lab_file_keeps_both(cli):  # noqa: F811
    import zipfile
    aid, out = _athlete(cli), io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        z.writestr('SYNTHETIC_ride.fit', fit_with_sensors([('mySmO2', '%', 57)], [[60.0]] * 5))
        z.writestr('SYNTHETIC_ecg.edf', edf([('ECG', 'uV', -100, 100, 4, [1] * 12)], 3))
    assert upload(cli, aid, out.getvalue(), 'SYNTHETIC.zip').json()['counts'] == {'activity': 1}
    assert {(s['connector_id'], s['n']) for s in cli.get(f'{API}/athletes/{aid}/wearables').json()['signals']} == {('garmin', 2), ('lab_file', 1)}


# ---------------------------------------------------------------- tables
INSOLE = 'SYNTHETIC export\ntime;Fz;note\ns;N;\n0,00;1.234,5;a\n0,01;12,5;b\n0,02;;c\n0,05;oops;d\n0,06;99.9;e\n'
SWINGS = 'Date,Bat speed (mph),Hands\n12/05/2026 2:05 PM,60,1\n12/05/2026 2:05 PM,70,1\n12/06/2026 9:00 AM,500,1\n'


def add(c, aid, text, layout, name='SYNTHETIC_table.csv', **form):
    return c.post(f'{API}/athletes/{aid}/tables', files={'upload': (name, text.encode())}, data={'layout': json.dumps(layout), 'tz': 'Europe/Lisbon', **form})


SIGNAL = {'shape': 'signal', 'header_line': 2, 'skip_after': 1, 'delimiter': ';', 'decimal': ',', 'time_format': 'elapsed_s', 'time_column': 0,
          'columns': [{'column': 1, 'metric': 'force', 'unit': 'N'}], 'device_row': 42, 'name': 'insole left'}
ROWS = {'shape': 'rows', 'header_line': 1, 'delimiter': ',', 'decimal': '.', 'time_format': 'mdy', 'time_column': 0, 'columns': [{'column': 1, 'metric': 'bat_speed', 'unit': 'mph'}],
        'device_row': 46, 'name': 'swings'}


def test_look_cuts_columns_and_stores_nothing(cli):  # noqa: F811
    aid = _athlete(cli)
    look = lambda text, name='SYNTHETIC.txt': cli.post(f'{API}/athletes/{aid}/tables/look', files={'upload': (name, text)}).json()  # noqa: E731
    got = look(INSOLE.encode())
    assert (got['delimiter'], got['header_line'], got['columns'], got['saved']) == (';', 2, ['time', 'Fz', 'note'], []) and got['rows'][0] == ['s', 'N', '']
    assert look(openbci(range(5))) == {'reader': 'export'}
    assert cli.get(f'{API}/athletes/{aid}/wearables').json()['originals'] == []
    assert cli.post(f'{API}/athletes/{aid}/tables/look', files={'upload': ('x.csv', b'no columns here')}).status_code == 422
    assert cli.post(f'{API}/athletes/{aid}/tables/look', files={'upload': ('x.csv', b'a\x00\x01\x00' * 9)}).status_code == 422


def test_signal_table_known_answers(cli):  # noqa: F811
    aid = _athlete(cli)
    assert add(cli, aid, INSOLE, SIGNAL).status_code == 422                                                   # the start is missing
    r = add(cli, aid, INSOLE, SIGNAL, start='2026-07-01T10:00:00').json()
    assert r['signals'] == 1 and r['not_read'] == {'rows': 5, 'empty': 1, 'not_a_number': 2, 'out_of_range': 0, 'rows_without_time': 0}       # "99.9" is no number with decimal commas
    share(cli, aid, 'performance')
    s = cli.get(f'{API}/athletes/{aid}/signals').json()['signals'][0]
    assert s['metric'] == 'force' and s['samples'] == 2 and s['start_utc'] == '2026-07-01T09:00:00+00:00'     # Lisbon in summer
    assert cli.get(f'{API}/athletes/{aid}/signals/{s["id"]}').text.splitlines()[-2:] == ['0,1234.5', '10,12.5']
    assert cli.get(f'{API}/athletes/{aid}/wearables').json()['devices'][0]['registry_row'] == 42
    assert add(cli, aid, INSOLE, SIGNAL, start='2026-07-01T10:00:00').json()['duplicates'] == 1
    # the layout is offered again, only for the same columns
    look = lambda text: cli.post(f'{API}/athletes/{aid}/tables/look', files={'upload': ('SYNTHETIC.csv', text.encode())}).json()['saved']  # noqa: E731
    assert [x['name'] for x in look(INSOLE)] == ['insole left'] and look(SWINGS) == []


def test_a_corrected_layout_replaces_the_first_reading(cli):  # noqa: F811
    aid = _athlete(cli)
    add(cli, aid, INSOLE, SIGNAL, start='2026-07-01T10:00:00')
    fixed = {**SIGNAL, 'columns': [{'column': 1, 'metric': 'plantar_pressure', 'unit': 'kPa'}]}
    assert add(cli, aid, INSOLE, fixed, start='2026-07-01T10:00:00').json()['signals'] == 1
    share(cli, aid, 'performance')
    assert [s['metric'] for s in cli.get(f'{API}/athletes/{aid}/signals').json()['signals']] == ['plantar_pressure']
    assert _db(cli).execute('SELECT COUNT(*) FROM connector_signals').fetchone()[0] == 2 and _db(cli).execute('SELECT COUNT(*) FROM connector_originals').fetchone()[0] == 1
    o = cli.get(f'{API}/athletes/{aid}/originals').json()['originals'][0]
    assert cli.post(f'{API}/athletes/{aid}/originals/{o["id"]}/reprocess').json()['signals'] == 1
    assert [s['metric'] for s in cli.get(f'{API}/athletes/{aid}/signals').json()['signals']] == ['plantar_pressure']


def test_table_of_tests_known_answers(cli):  # noqa: F811
    aid = _athlete(cli)
    r = add(cli, aid, SWINGS, ROWS).json()
    assert r['sessions'] == 3 and r['measurements'] == 3 and r['rejected'] == 1 and r['not_read']['out_of_range'] == 1
    share(cli, aid, 'performance')
    got = sorted(values(cli, aid)['measurements'], key=lambda m: m['value'])
    assert [round(m['value'], 4) for m in got] == [26.8224, 31.2928, 223.52] and got[2]['quality'] == 'rejected' and got[0]['source'] == {'metric': 'Bat speed (mph)', 'value': '60.0', 'unit': 'mph'}
    assert got[0]['measured_at'] == '2026-12-05T14:05:00+00:00' and got[2]['local_date'] == '2026-12-06'


@pytest.mark.parametrize('change,word', [
    ({'columns': [{'column': 1, 'metric': 'bat_speed', 'unit': 'N'}]}, 'conversion'), ({'columns': [{'column': 1, 'metric': 'made_up', 'unit': 'N'}]}, 'Unknown measurement'),
    ({'time_format': 'none', 'time_column': None}, 'samples per second'), ({'time_format': 'elapsed_s'}, 'date of each test'), ({'columns': [{'column': 0, 'metric': 'force', 'unit': 'N'}]}, 'one meaning'),
    ({'time_format': 'iso'}, 'no row has a time'), ({'columns': [{'column': 9, 'metric': 'force', 'unit': 'N'}]}, 'needs 10'), ({'decimal': ','}, 'same sign')])
def test_layouts_that_make_no_sense_are_refused(cli, change, word):  # noqa: F811
    r = add(cli, _athlete(cli), SWINGS, {**ROWS, **change})
    assert r.status_code == 422 and word in r.json()['detail']


def test_table_times():
    from zoneinfo import ZoneInfo
    z = ZoneInfo('Europe/Lisbon')
    st = lambda *a: tables._stamp(*a, z).isoformat()  # noqa: E731
    assert st('31/12/2026 9:05:01', None, 'dmy') == '2026-12-31T09:05:01+00:00' and st('12/31/26 12:05 AM', None, 'mdy') == '2026-12-31T00:05:00+00:00'
    assert st('31.07.2026', '12:05', 'dmy') == '2026-07-31T12:05:00+01:00' and st('2026-07-01T10:00:00Z', None, 'iso') == '2026-07-01T10:00:00+00:00'
    with pytest.raises(ValueError):
        st('12/31/2026 10:00', None, 'dmy')


def test_backwards_time_is_refused(cli):  # noqa: F811
    r = add(cli, _athlete(cli), INSOLE.replace('0,02;;c', '0,00;5;c'), SIGNAL, start='2026-07-01T10:00:00')
    assert r.status_code == 422 and 'backwards' in r.json()['detail']


# ---------------------------------------------------------------- the phone: Health Connect, Verity Sense, Movesense
def test_health_connect_samples(cli):  # noqa: F811
    aid = _athlete(cli)
    key = pair(cli, aid)
    at = lambda s: (START + dt.timedelta(seconds=s)).isoformat()  # noqa: E731
    one = lambda i, kind, secs=0, **kw: {'uuid': f'synthetic-{i:04d}', 'type': kind, 'start': at(0), 'end': at(secs), 'utc_offset_min': 0, **kw}  # noqa: E731
    body = {'connector': 'health_connect', 'batch_id': 'synthetic-batch', 'synthetic': True, 'samples': [
        one(1, 'HeartRateVariabilityRmssdRecord', value=42, unit='ms'), one(2, 'OxygenSaturationRecord', value=97, unit='%'), one(3, 'OxygenSaturationRecord', value=0.97, unit='fraction'),
        one(4, 'SleepSessionRecord', 1800, category='STAGE_TYPE_DEEP'), one(5, 'ExerciseSessionRecord', 1800, distance_m=5000), one(6, 'HydrationRecord', value=0.25, unit='L'),
        one(7, 'SkinTemperatureRecord', value=0.2, unit='degC'), one(8, 'BloodGlucoseRecord', value=5.5, unit='mmol/L')]}
    r = cli.post(f'{API}/phone/batches', json=body, headers=key).json()
    assert [x['uuid'][-1] for x in r['refused']] == ['3', '7']
    share(cli, aid, 'biomedical', 'performance')
    got = {m['metric']: (m['value'], m['connector_id']) for m in values(cli, aid)['measurements']}
    assert got['hrv.rmssd'] == (42, 'health_connect') and got['spo2'][0] == 97 and got['sleep.deep'][0] == 1800 and got['activity.distance'][0] == 5000
    assert got['water_intake'][0] == 250 and got['glucose'][0] == pytest.approx(99.0858)
    cli.post(f'{API}/phone/batches', json={**body, 'batch_id': 'synthetic-delete', 'samples': [], 'deleted': ['synthetic-0001']}, headers=key)
    assert 'hrv.rmssd' not in {m['metric'] for m in values(cli, aid)['measurements']}


def test_optical_and_motion_sensors(cli):  # noqa: F811
    aid = _athlete(cli)
    key = pair(cli, aid)

    def send(connector, name, pieces, close, **rec):
        return cli.post(f'{API}/phone/batches', headers=key, json={
            'connector': connector, 'batch_id': f'batch-{connector}', 'synthetic': True, 'device': {'name': name, 'id': 'SYNTH9'}, 'close': close,
            'recording': {'recording_id': f'rec-{connector}', 'start': START.isoformat(), 'synthetic': True, **rec},
            'pieces': [{'recording_id': f'rec-{connector}', 'seq': 0, **p} for p in pieces]})
    r = send('polar_sense', 'Polar Verity Sense', [{'signal': 'ppg_0', 'start_ms': 0, 'values': [1, 2, 3]}, {'signal': 'ppg_1', 'start_ms': 0, 'values': [7, 8, 9]},
                                                   {'signal': 'ppi', 'values': [800, 810]}], {'ppg_0': 1, 'ppg_1': 1, 'ppi': 1}, ppg_hz=55)
    assert r.json()['closed'] == {'signals': 3, 'missing_pieces': {}}
    assert send('polar_sense', 'Polar Verity Sense', [{'signal': 'ecg', 'start_ms': 0, 'values': [1]}], None, ecg_hz=130).status_code == 422               # it has no ECG
    assert send('movesense', 'Movesense 0001', [{'signal': 'acc_x', 'start_ms': 0, 'values': [9.80665]}, {'signal': 'gyr_z', 'start_ms': 0, 'values': [5]}], {'acc_x': 1, 'gyr_z': 1},
                acc_hz=52, gyr_hz=52, units={'acc_x': 'm/s2'}).json()['closed']['signals'] == 2
    share(cli, aid, 'biomedical', 'performance')
    sig = cli.get(f'{API}/athletes/{aid}/signals').json()['signals']
    assert sorted(s['source_metric'] for s in sig) == ['acc_x', 'gyr_z', 'ppg_0', 'ppg_1', 'ppi']              # two light channels stay two signals
    acc = next(s for s in sig if s['source_metric'] == 'acc_x')
    assert cli.get(f'{API}/athletes/{aid}/signals/{acc["id"]}').text.splitlines()[-1] == '1'                   # 9.80665 m/s2 is 1 g
    assert {d['registry_row'] for d in cli.get(f'{API}/athletes/{aid}/wearables').json()['devices']} == {17, 20}


def test_registry_counts_after_this_stage():
    rows = device_registry.load()['devices']
    no_code = [d['row'] for d in rows if not d['connector_coded']]
    assert no_code == [14, 25, 26, 28, 29, 31, 32, 33, 34, 36, 40, 45, 47, 48, 52, 63, 68]
    assert all('table import' in d['status_note'] for d in rows if d['connector_id'] == 'table_file')
