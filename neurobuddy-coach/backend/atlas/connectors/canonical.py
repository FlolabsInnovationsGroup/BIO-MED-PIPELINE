"""Normalization: provider records -> standard measurements, with the original value and unit kept beside each one.

Only values that are in the source record are used. A value that is missing, not a number, or outside what is physically
possible is reported, never replaced by zero or a guess. Units are converted only when the unit is known (UNITS).
MAPPING_VERSION goes on every measurement; when a rule below changes, raise it and reprocess from the originals.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from .base import Item

MAPPING_VERSION = 'atlas-mapping/3'          # 2: running dynamics, muscle oxygen, core temperature, lab signals. 3: laps, pauses, the decimals of the cadence
DOMAINS = ('performance', 'biomedical', 'neuro')
# where a domain's data belongs in the Atlas (which pipelines may read it)
ROUTES = {'performance': ('P03', 'P04', 'P08', 'P11'), 'biomedical': ('P01', 'P05', 'P07', 'P09'), 'neuro': ('P02', 'P06')}


@dataclass(frozen=True)
class Metric:
    domain: str
    unit: str
    low: float
    high: float


METRICS = {
    'activity.duration': Metric('performance', 's', 1, 60 * 86400), 'activity.elapsed': Metric('performance', 's', 1, 60 * 86400),
    'activity.distance': Metric('performance', 'm', 0, 2_000_000), 'activity.elevation_gain': Metric('performance', 'm', 0, 50_000),
    'activity.energy': Metric('performance', 'kcal', 0, 50_000), 'speed': Metric('performance', 'm/s', 0, 60),
    'cadence': Metric('performance', '1/min', 0, 300), 'cadence.fraction': Metric('performance', '1/min', 0, 1), 'power': Metric('performance', 'W', 0, 3500),
    'power.mean': Metric('performance', 'W', 0, 3500), 'power.weighted': Metric('performance', 'W', 0, 3500),
    'training.tss': Metric('performance', 'TSS', 0, 5000), 'training.icu_load': Metric('performance', 'icu_load', 0, 5000),
    'steps': Metric('performance', 'count', 0, 200_000), 'altitude': Metric('performance', 'm', -500, 10_000),
    'position.latitude': Metric('performance', 'deg', -90, 90), 'position.longitude': Metric('performance', 'deg', -180, 180),
    'acceleration.x': Metric('performance', 'g', -32, 32), 'acceleration.y': Metric('performance', 'g', -32, 32),
    'acceleration.z': Metric('performance', 'g', -32, 32),
    'heart_rate': Metric('biomedical', '1/min', 20, 260), 'heart_rate.mean': Metric('biomedical', '1/min', 20, 260),
    'heart_rate.max': Metric('biomedical', '1/min', 20, 260), 'heart_rate.resting': Metric('biomedical', '1/min', 20, 150),
    'heart_rate.sleeping': Metric('biomedical', '1/min', 20, 150), 'rr_interval': Metric('biomedical', 'ms', 200, 3000),
    'ecg': Metric('biomedical', 'uV', -50_000, 50_000), 'hrv.rmssd': Metric('biomedical', 'ms', 0, 500),
    'hrv.sdnn': Metric('biomedical', 'ms', 0, 500), 'respiratory_rate': Metric('biomedical', '1/min', 3, 80),
    'spo2': Metric('biomedical', '%', 50, 100), 'temperature.device': Metric('biomedical', 'degC', -40, 80),
    'sleep.duration': Metric('biomedical', 's', 60, 24 * 3600), 'sleep.in_bed': Metric('biomedical', 's', 60, 24 * 3600),
    'sleep.deep': Metric('biomedical', 's', 0, 24 * 3600), 'sleep.light': Metric('biomedical', 's', 0, 24 * 3600),
    'sleep.rem': Metric('biomedical', 's', 0, 24 * 3600), 'sleep.awake': Metric('biomedical', 's', 0, 24 * 3600),
    'body.mass': Metric('biomedical', 'kg', 20, 350), 'body.fat': Metric('biomedical', '%', 1, 75),
    # running pods and watches
    'ground_contact_time': Metric('performance', 'ms', 0, 2000), 'ground_contact_balance': Metric('performance', '%', 0, 100),
    'vertical_oscillation': Metric('performance', 'mm', 0, 400), 'vertical_ratio': Metric('performance', '%', 0, 60),
    'step_length': Metric('performance', 'mm', 0, 4000), 'power.form': Metric('performance', 'W', 0, 1000),
    'power.air': Metric('performance', 'W', 0, 3500), 'leg_spring_stiffness': Metric('performance', 'kN/m', 0, 100),
    # motion and force
    'angular_velocity.x': Metric('performance', 'deg/s', -10_000, 10_000), 'angular_velocity.y': Metric('performance', 'deg/s', -10_000, 10_000),
    'angular_velocity.z': Metric('performance', 'deg/s', -10_000, 10_000), 'force': Metric('performance', 'N', -20_000, 20_000),
    'plantar_pressure': Metric('performance', 'kPa', 0, 3000), 'impact': Metric('performance', 'g', 0, 1000),
    'pronation': Metric('performance', 'deg', -90, 90), 'joint_angle': Metric('performance', 'deg', -360, 360),
    'bat_speed': Metric('performance', 'm/s', 0, 70), 'jump_height': Metric('performance', 'm', 0, 2), 'stroke_count': Metric('performance', 'count', 0, 100_000),
    # body
    'ppi_interval': Metric('biomedical', 'ms', 200, 3000), 'temperature.core': Metric('biomedical', 'degC', 30, 45),
    'temperature.skin': Metric('biomedical', 'degC', 0, 50), 'temperature.body': Metric('biomedical', 'degC', 30, 45),
    'vendor.heat_strain_index': Metric('biomedical', 'a.u.', 0, 25), 'vendor.core_quality': Metric('biomedical', 'code', 0, 255),
    'smo2': Metric('biomedical', '%', 0, 100), 'total_haemoglobin': Metric('biomedical', 'g/dL', 0, 40), 'emg': Metric('biomedical', 'uV', -50_000, 50_000),
    'eda': Metric('biomedical', 'uS', 0, 200), 'glucose': Metric('biomedical', 'mg/dL', 10, 800), 'water_intake': Metric('biomedical', 'mL', 0, 20_000),
    'vo2': Metric('biomedical', 'mL/min', 0, 9000), 'vo2.relative': Metric('biomedical', 'mL/kg/min', 0, 110), 'vco2': Metric('biomedical', 'mL/min', 0, 12_000),
    'ventilation': Metric('biomedical', 'L/min', 0, 350), 'sweat_rate': Metric('biomedical', 'L/h', 0, 6), 'sweat_sodium': Metric('biomedical', 'mmol/L', 0, 250),
    # signals in the device's own scale (ADC counts, optical power): the source unit says which scale, and nothing is converted
    'ppg': Metric('biomedical', 'raw', -1e12, 1e12), 'respiration': Metric('biomedical', 'raw', -1e12, 1e12), 'ecg.raw': Metric('biomedical', 'raw', -1e12, 1e12),
    'emg.raw': Metric('biomedical', 'raw', -1e12, 1e12), 'eda.raw': Metric('biomedical', 'raw', -1e12, 1e12),
    # brain. 'exg': electrodes whose place on the body the file does not say, so it is held back like brain data
    'eeg': Metric('neuro', 'uV', -100_000, 100_000), 'exg': Metric('neuro', 'uV', -500_000, 500_000), 'eeg.raw': Metric('neuro', 'raw', -1e12, 1e12),
    # surroundings of a training session
    'environment.temperature': Metric('performance', 'degC', -50, 60), 'environment.wbgt': Metric('performance', 'degC', -30, 50),
    'environment.humidity': Metric('performance', '%', 0, 100), 'environment.wind': Metric('performance', 'm/s', 0, 80),
    'environment.pressure': Metric('performance', 'hPa', 300, 1100), 'environment.solar_radiation': Metric('performance', 'W/m2', 0, 1500)}

# (source unit, standard unit) -> (factor, offset). Same unit: no entry needed.
UNITS = {('min', 's'): (60, 0), ('h', 's'): (3600, 0), ('ms', 's'): (0.001, 0), ('km', 'm'): (1000, 0), ('mi', 'm'): (1609.344, 0),
         ('g', 'kg'): (0.001, 0), ('lb', 'kg'): (0.45359237, 0), ('st', 'kg'): (6.35029318, 0), ('s', 'ms'): (1000, 0),
         ('bpm', '1/min'): (1, 0), ('count/min', '1/min'): (1, 0), ('rpm', '1/min'): (1, 0), ('count/s', '1/min'): (60, 0),
         ('km/h', 'm/s'): (1 / 3.6, 0), ('kJ', 'kcal'): (1 / 4.184, 0), ('Cal', 'kcal'): (1, 0), ('watts', 'W'): (1, 0),
         ('mV', 'uV'): (1000, 0), ('V', 'uV'): (1_000_000, 0), ('fraction', '%'): (100, 0), ('mg', 'g'): (0.001, 0),
         ('C', 'degC'): (1, 0), ('F', 'degC'): (5 / 9, -160 / 9), ('steps', 'count'): (1, 0), ('cm', 'mm'): (10, 0), ('m', 'mm'): (1000, 0),
         ('cm', 'm'): (0.01, 0), ('m/s2', 'g'): (1 / 9.80665, 0), ('rad/s', 'deg/s'): (57.29577951308232, 0), ('kN', 'N'): (1000, 0),
         ('nV', 'uV'): (0.001, 0), ('mph', 'm/s'): (0.44704, 0), ('kn', 'm/s'): (1852 / 3600, 0), ('in', 'm'): (0.0254, 0), ('ft', 'm'): (0.3048, 0),
         ('L', 'mL'): (1000, 0), ('L/min', 'mL/min'): (1000, 0), ('mL/min', 'L/min'): (0.001, 0), ('mL/h', 'L/h'): (0.001, 0),
         ('mEq/L', 'mmol/L'): (1, 0), ('kPa', 'hPa'): (10, 0), ('mbar', 'hPa'): (1, 0), ('inHg', 'hPa'): (33.8638866667, 0), ('N/cm2', 'kPa'): (10, 0),
         ('S', 'uS'): (1_000_000, 0)}
# glucose: 1 mmol/L is 18.0156 mg/dL (molar mass 180.156 g/mol). Not in the table above because sodium uses mmol/L too.
UNITS[('mmol/L', 'mg/dL')] = (18.0156, 0)


class UnitError(ValueError):
    pass


def convert(value: float, unit: str, target: str) -> float:
    if unit == target or target == 'raw':          # raw: the device's own scale, named by the source unit
        return float(value)
    rule = UNITS.get((unit, target))
    if rule is None:
        raise UnitError(f'No known conversion from {unit or "no unit"} to {target}.')
    return float(value) * rule[0] + rule[1]


@dataclass
class Session:
    """One recording, workout, night or weigh-in."""
    external_id: str                          # the provider's id of the record
    kind: str                                 # activity | sleep | weight | hrv | recording | sample
    local_date: str
    start_utc: str | None = None              # None: the source gives no time zone, so UTC is not known
    start_local: str | None = None
    utc_offset_min: int | None = None
    duration_s: float | None = None
    label: str = ''
    synthetic: bool = False


@dataclass
class Value:
    metric: str
    source_metric: str                        # the field name in the source
    source_value: float | str
    source_unit: str
    value: float | None = None
    quality: str = 'unknown'                  # unknown | rejected ("passed" would need a check of the signal itself)
    flags: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    measured_at: str | None = None            # only when it differs from the session's start


@dataclass
class Mark:
    """A lap or a pause: a stretch of the session's own clock, as the device wrote it."""
    kind: str                                 # lap | pause
    start_ms: int                             # after the session's start
    end_ms: int
    source: str                               # the message or element it was read from
    detail: dict = field(default_factory=dict)


def standardize(v: Value) -> Value:
    m = METRICS[v.metric]
    v.value = convert(float(v.source_value) if v.value is None else v.value, v.source_unit, m.unit)
    if not m.low <= v.value <= m.high:
        v.quality = 'rejected'
        v.flags.append(f'outside {m.low:g} to {m.high:g} {m.unit}')
    return v


# provider -> kind -> [(field path in the provider's own record, unit, metric)]
S = 's'
RULES = {
    'garmin': {
        'sleep': [('durationInSeconds', S, 'sleep.in_bed'), ('deepSleepDurationInSeconds', S, 'sleep.deep'),
                  ('lightSleepDurationInSeconds', S, 'sleep.light'), ('remSleepInSeconds', S, 'sleep.rem'),
                  ('awakeDurationInSeconds', S, 'sleep.awake')],
        'activity': [('durationInSeconds', S, 'activity.duration'), ('distanceInMeters', 'm', 'activity.distance'),
                     ('averageHeartRateInBeatsPerMinute', 'bpm', 'heart_rate.mean'), ('maxHeartRateInBeatsPerMinute', 'bpm', 'heart_rate.max'),
                     ('activeKilocalories', 'kcal', 'activity.energy'), ('totalElevationGainInMeters', 'm', 'activity.elevation_gain')],
        'weight': [('weightInGrams', 'g', 'body.mass'), ('bodyFatInPercent', '%', 'body.fat')]},
    'polar': {
        'sleep': [('light_sleep', S, 'sleep.light'), ('deep_sleep', S, 'sleep.deep'), ('rem_sleep', S, 'sleep.rem'),
                  ('total_interruption_duration', S, 'sleep.awake')],
        'activity': [('duration', 'ISO 8601', 'activity.duration'), ('distance', 'm', 'activity.distance'),
                     ('heart_rate.average', 'bpm', 'heart_rate.mean'), ('heart_rate.maximum', 'bpm', 'heart_rate.max'),
                     ('calories', 'kcal', 'activity.energy')],
        'hrv': [('heart_rate_variability_avg', 'ms', 'hrv.rmssd'), ('heart_rate_avg', 'bpm', 'heart_rate.sleeping'),
                ('breathing_rate_avg', '1/min', 'respiratory_rate')],
        'weight': [('weight', 'kg', 'body.mass')]}}
# connectors and files whose readers already give named values: the reader's value is the source here, and says so
LISTED = {'sleep': [('sleep_h', 'h', 'sleep.duration')],
          'activity': [('time_s', S, 'activity.duration'), ('distance_m', 'm', 'activity.distance'), ('avg_hr_bpm', 'bpm', 'heart_rate.mean'),
                       ('avg_hr', 'bpm', 'heart_rate.mean'), ('max_hr_bpm', 'bpm', 'heart_rate.max'), ('avg_power_w', 'W', 'power.mean'),
                       ('weighted_power_w', 'W', 'power.weighted'), ('tss', 'TSS', 'training.tss'), ('icu_load', 'icu_load', 'training.icu_load')],
          'weight': [('body_mass_kg', 'kg', 'body.mass'), ('body_fat_pct', '%', 'body.fat')],
          'hrv': [('resting_hr', 'bpm', 'heart_rate.resting'), ('sleeping_hr', 'bpm', 'heart_rate.sleeping')]}


def _path(rec: dict, path: str):
    for part in path.split('.'):
        rec = rec.get(part) if isinstance(rec, dict) else None
    return rec


def iso_seconds(s) -> float | None:
    m = re.fullmatch(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?)?', str(s or ''))
    if not m or not any(m.groups()):
        return None
    d, h, mi, sec = (float(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + sec


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf')


def values_of(connector: str, item: Item) -> list[Value]:
    rules = RULES.get(connector, {}).get(item.kind) if item.raw else None
    source, listed = (item.raw, False) if rules else (item.summary, True)
    out = []
    for path, unit, metric in rules or LISTED.get(item.kind, []):
        raw = _path(source, path)
        meta = {'read_from': 'the value the Atlas reader lists for this session'} if listed else {}
        if unit == 'ISO 8601':
            secs = iso_seconds(raw)
            if secs is not None:
                v = Value(metric, path, str(raw), unit, value=secs)
                v.source_unit = 's'
                standardize(v)
                v.source_unit = unit
                out.append(v)
            continue
        if _number(raw) and not any(v.metric == metric for v in out):      # avg_hr and avg_hr_bpm are the same value
            out.append(standardize(Value(metric, path, raw, unit, meta=meta)))
    if item.kind == 'hrv' and listed and _number(item.summary.get('hrv_ms')):
        kind = str(item.summary.get('hrv_metric') or '').upper()
        metric = 'hrv.rmssd' if 'RMSSD' in kind else 'hrv.sdnn' if 'SDNN' in kind else None
        if metric:              # an HRV value without its method cannot be compared with anything: left out
            out.append(standardize(Value(metric, 'hrv_ms', item.summary['hrv_ms'], 'ms', meta={'method': item.summary.get('hrv_metric')})))
    return out


def session_of(connector: str, item: Item) -> Session:
    """Times as the source gives them. UTC is filled in only when the source has an offset or a UTC time."""
    raw, s = item.raw or {}, item.summary
    off, start_utc, start_local = s.get('utc_offset_min'), s.get('start_utc'), None
    duration = s.get('time_s')
    if raw.get('startTimeInSeconds') is not None:                                   # Garmin
        t = dt.datetime.fromtimestamp(float(raw['startTimeInSeconds']), dt.timezone.utc)
        start_utc = t.isoformat()
        off = round(float(raw['startTimeOffsetInSeconds']) / 60) if raw.get('startTimeOffsetInSeconds') is not None else None
        duration = raw.get('durationInSeconds')
    elif raw.get('measurementTimeInSeconds') is not None:
        start_utc = dt.datetime.fromtimestamp(float(raw['measurementTimeInSeconds']), dt.timezone.utc).isoformat()
        off = round(float(raw['measurementTimeOffsetInSeconds']) / 60) if raw.get('measurementTimeOffsetInSeconds') is not None else None
    else:
        text = raw.get('sleep_start_time') or raw.get('start_time')                 # Polar: ISO, nights with an offset
        if text:
            try:
                t = dt.datetime.fromisoformat(str(text).replace('Z', '+00:00'))
                start_local = t.replace(tzinfo=None).isoformat()
                if t.tzinfo is not None:
                    off, start_utc = round(t.utcoffset().total_seconds() / 60), t.astimezone(dt.timezone.utc).isoformat()
                elif _number(off):
                    start_utc = (t - dt.timedelta(minutes=off)).replace(tzinfo=dt.timezone.utc).isoformat()
            except ValueError:
                pass
    if start_local is None and start_utc and _number(off):
        start_local = (dt.datetime.fromisoformat(start_utc) + dt.timedelta(minutes=off)).replace(tzinfo=None).isoformat()
    if start_local is None and (s.get('start_local') or s.get('bed_local')) and not start_utc:
        start_local = f'{item.date}T{s["start_local"]}:00' if s.get('start_local') else None
    return Session(item.id, item.kind, item.date, start_utc, start_local, int(off) if _number(off) else None,
                   float(duration) if _number(duration) else None, str(s.get('source_sport') or s.get('sport') or item.title)[:120], item.synthetic)
