"""P08 Environment and context: weather, heat and travel / jet lag (owner request 2026-12-06 00:35Z).

Each baseline or testing session is one day for one athlete. The coach picks where the athlete trains, the date and
the local session time, presses "Find the weather" (or types the values) and can add a flight with its start and end
city and local departure and arrival times. Atlas keeps temperature, humidity, wind and the heat measures for the
report and works out the time zones crossed and how far the athlete is likely to be through adjusting to them.

Sources and formulas (all deterministic, nothing guessed). Weather for the session's local date and time at the place
(owner request 2026-12-08: past and upcoming sessions; free sources only, no provider approval):
- Upcoming (from 1 h ago to 9 days ahead): MET Norway Locationforecast 2.0 "compact" (api.met.no, data CC BY 4.0 /
  NLOD 2.0, "Data from MET Norway"), the forecast step nearest the session hour (hourly for about 2.5 days, then
  6-hourly). Coordinates are sent with 4 decimals and responses are cached, as the MET terms of service require.
- Past: Meteostat hourly station records (data.meteostat.net, CC BY 4.0, commercial use allowed with credit;
  https://meteostat.net/docs/license, checked 2026-12-08; Meteostat used a NonCommercial CC licence in 2021, so
  re-check that page before a commercial launch), nearest station within 50 km and 300 m of height. Meteostat marks the
  origin of every value; an observation is preferred over a value Meteostat filled from a model. Timestamps are UTC,
  wind is km/h (converted to m/s) and cloud cover is in oktas (x 12.5 = %).
- Past, when no station has that hour: NASA POWER hourly API (power.larc.nasa.gov, MERRA-2 reanalysis, public NASA
  data; cite "POWER Project's Hourly 2.x API" and the access date). It lags real time by about 2-3 days.
  Open-Meteo is not used: its free tier is for non-commercial use only.
- Places and time zones: GeoNames cities15000 (CC BY 4.0) with the IANA time zone database (Python zoneinfo).
- Dew point: Magnus formula with Alduchov & Eskridge (1996) constants (a = 17.625, b = 243.04 C).
- Heat index: US National Weather Service algorithm (Rothfusz 1990 regression with the NWS adjustments; the simple
  Steadman form below 80 F). Categories from the NWS: caution 80-90 F, extreme caution 90-103 F, danger 103-124 F,
  extreme danger 125 F or more.
- Estimated WBGT: Australian Bureau of Meteorology approximation WBGT = 0.567 T + 0.393 e + 3.94 (e = water vapour
  pressure, hPa). It has no sun or wind term and no traceable source, overestimates indoors (Lemke & Kjellstrom,
  Ind Health 2012), so it is shown outdoors only and never flagged.
- Heat index: only from 27 C (80 F), where the NWS formula applies.
- Jet lag: expected for flights across 3 or more time zones (Roach & Sargent, Front Physiol 2019;10:927); symptoms
  adaptation takes about 4 days for 3 zones, 6 for 6, 7 (westward) or 8 (eastward) for 9 and 10 for 12 (Roach &
  Sargent 2019, interpolated). Atlas reports this as an estimate, together with the athlete's own 0-10 rating.

Entry JSON: {"atlas_entry": "p08.conditions/1", "date", "setting", "place_id", "place", "weather": {"temp_c",
"rh_pct", "wind_ms", "precip_mm", "cloud_pct", "source" (met_norway | meteostat | nasa_power | typed), "kind" (observed |
model | forecast), "forecast_time" (UTC time of the value), "session_time" (HH:MM local), "station", "fetched_at"}, "flight": {"from_id",
"to_id", "from", "to", "depart_local", "arrive_local"}, "jet_lag_rating", "synthetic"}.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import os
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import places, render, stations
from .adapter_base import AdapterInputError, KIND_BY_METRIC
from .baseline import MetricConfig
from .perf_common import date as _date, num as _num, read_entry, split_files, truthy
from .recovery import _TypedAdapter
from .render import esc, num

FAMILY = 'p08'
SETTINGS = ('outdoor', 'indoor')
MET_URL = 'https://api.met.no/weatherapi/locationforecast/2.0/compact'
MET_CREDIT = 'Data from MET Norway (api.met.no), CC BY 4.0'
JETLAG_MIN_ZONES = 3
HEAT_INDEX_MIN_C = 26.7   # NWS heat index applies from about 80 F; below it the formula still returns a number
# Days to complete adaptation by zones crossed, Roach & Sargent 2019 (Front Physiol 10:927, schedules assuming their
# light and melatonin advice): eastward (advance) is slower than westward at 9 zones (review 2026-12-11).
ADAPT_DAYS = {'westward': [(3, 4), (6, 6), (9, 7), (12, 10)], 'eastward': [(3, 4), (6, 6), (9, 8), (12, 10)]}

METRICS = [
    MetricConfig('env.temp_c', 'Air temperature', 'C', pct_meaningful=False),
    MetricConfig('env.rh_pct', 'Relative humidity', '%'),
    MetricConfig('env.dew_point_c', 'Dew point', 'C', pct_meaningful=False),
    MetricConfig('env.heat_index_c', 'Heat index (feels-like, from 27 C)', 'C', pct_meaningful=False),
    MetricConfig('env.wbgt_est_c', 'Estimated WBGT (BoM formula: no sun or wind term, outdoors only; shown, not flagged)', 'C',
                 pct_meaningful=False, descriptive=True),
    MetricConfig('env.wind_ms', 'Wind speed', 'm/s'),
    MetricConfig('env.altitude_m', 'Altitude of the place', 'm', pct_meaningful=False),
    MetricConfig('travel.zones_crossed', 'Time zones crossed (last flight)', 'h', pct_meaningful=False),
    MetricConfig('travel.flight_h', 'Flight time (last flight)', 'h'),
    MetricConfig('travel.days_since_arrival', 'Days since arrival', 'days', pct_meaningful=False),
    MetricConfig('travel.adjust_days_left', 'Estimated days of adjustment left', 'days', pct_meaningful=False),
    MetricConfig('travel.jet_lag_rating', 'Jet lag rating (0 none - 10 severe, athlete)', 'points', pct_meaningful=False),
]
KIND_BY_METRIC.update({m.metric_id: 'measured-derived' for m in METRICS})
# Weather values are a station observation, a reanalysis or a forecast depending on the day (the report says which).
KIND_BY_METRIC.update({'env.temp_c': 'weather-source', 'env.rh_pct': 'weather-source', 'env.wind_ms': 'weather-source',
                       'travel.jet_lag_rating': 'self-reported'})


# ------------------------------------------------------------------ formulas
def vapour_pressure_hpa(t_c: float, rh: float) -> float:
    return rh / 100 * 6.105 * math.exp(17.27 * t_c / (237.7 + t_c))


def dew_point_c(t_c: float, rh: float) -> float:
    a, b = 17.625, 243.04
    g = math.log(max(rh, 0.1) / 100) + a * t_c / (b + t_c)
    return b * g / (a - g)


def heat_index_c(t_c: float, rh: float) -> float:
    """NWS heat index (https://www.wpc.ncep.noaa.gov/html/heatindex_equation.shtml)."""
    t = t_c * 9 / 5 + 32
    hi = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + rh * 0.094)
    if (hi + t) / 2 >= 80:
        hi = (-42.379 + 2.04901523 * t + 10.14333127 * rh - 0.22475541 * t * rh - 0.00683783 * t * t
              - 0.05481717 * rh * rh + 0.00122874 * t * t * rh + 0.00085282 * t * rh * rh - 0.00000199 * t * t * rh * rh)
        if rh < 13 and 80 <= t <= 112:
            hi -= (13 - rh) / 4 * math.sqrt((17 - abs(t - 95)) / 17)
        elif rh > 85 and 80 <= t <= 87:
            hi += (rh - 85) / 10 * (87 - t) / 5
    return (hi - 32) * 5 / 9


def heat_index_category(hi_c: float) -> str:
    f = hi_c * 9 / 5 + 32
    if f >= 125:
        return 'NWS extreme danger (125 F or more)'
    if f >= 103:
        return 'NWS danger (103-124 F)'
    if f >= 90:
        return 'NWS extreme caution (90-103 F)'
    if f >= 80:
        return 'NWS caution (80-90 F)'
    return 'below the NWS caution level (80 F)'


def wbgt_estimate_c(t_c: float, rh: float) -> float:
    return 0.567 * t_c + 0.393 * vapour_pressure_hpa(t_c, rh) + 3.94


def adapt_days(zones: float, direction: str) -> float:
    """Days to adapt, interpolated in Roach & Sargent's schedule (3 to 12 zones)."""
    tab = ADAPT_DAYS['eastward' if direction == 'eastward' else 'westward']
    z = min(max(zones, tab[0][0]), tab[-1][0])
    for (z0, d0), (z1, d1) in zip(tab, tab[1:]):
        if z0 <= z <= z1:
            return round(d0 + (d1 - d0) * (z - z0) / (z1 - z0), 1)
    return float(tab[-1][1])


def jetlag_curve(zones: float, est_days: float, step: float = 0.5) -> list[tuple[float, float]]:
    """Estimated body-clock misalignment left (hours) by day after arrival: the time shift falls in a straight line to 0
    over Roach & Sargent's adaptation days (their schedule gives the total, not the shape; a straight line is the simplest
    reading of it)."""
    if not est_days or zones < JETLAG_MIN_ZONES:
        return []
    n = int(math.ceil(est_days / step))
    return [(round(k * step, 2), round(max(0.0, zones * (1 - k * step / est_days)), 3)) for k in range(n + 1)]


def _local(dt_text: str, tz: str, label: str) -> datetime:
    try:
        d = datetime.fromisoformat(str(dt_text).strip())
    except ValueError:
        raise AdapterInputError(f'{label}: use date and time like 2026-12-01T21:30.') from None
    return d.replace(tzinfo=ZoneInfo(tz))


def flight_summary(f: dict, session_date: str | None) -> dict:
    a, b = places.get(f['from_id']), places.get(f['to_id'])
    if a is None or b is None:
        raise AdapterInputError('Flight: pick the start and end city from the list.')
    dep = _local(f['depart_local'], a['timezone'], 'Departure (local time)')
    arr = _local(f['arrive_local'], b['timezone'], 'Arrival (local time)')
    # in UTC: Python subtracts two times of the SAME zone on the wall clock, ignoring a daylight-saving change
    hours = (arr.astimezone(timezone.utc) - dep.astimezone(timezone.utc)).total_seconds() / 3600
    if not 0.3 <= hours <= 30:
        raise AdapterInputError(f'Flight time works out at {hours:.1f} h from the local times: check the dates and times '
                                '(each is in the local time of its own city).')
    # Both offsets at the SAME instant (arrival): a daylight-saving change during the flight is not a time-zone shift
    # for the body clock (review 2026-12-11).
    shift = (arr.utcoffset() - arr.astimezone(ZoneInfo(a['timezone'])).utcoffset()).total_seconds() / 3600
    if shift > 12:
        shift -= 24
    elif shift < -12:
        shift += 24
    zones = abs(shift)
    direction = 'eastward' if shift > 0 else 'westward' if shift < 0 else 'same time zone'
    days_since = None
    if session_date:
        days_since = (date.fromisoformat(session_date) - arr.date()).days
    est = adapt_days(zones, direction) if zones >= JETLAG_MIN_ZONES else 0.0
    left = None if days_since is None else max(0.0, est - days_since)
    return {'from': places.label(a), 'to': places.label(b), 'from_tz': a['timezone'], 'to_tz': b['timezone'],
            'depart': dep.isoformat(timespec='minutes'), 'arrive': arr.isoformat(timespec='minutes'),
            'flight_h': hours, 'shift_h': shift, 'zones': zones, 'direction': direction, 'days_since': days_since,
            'est_days': est, 'days_left': left}


# ------------------------------------------------------------------ MET Norway (today's weather)
_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()


def _user_agent() -> str:
    contact = os.environ.get('ATLAS_WEATHER_CONTACT', '').strip()
    return 'AtlasWeatherClient/1.0' + (f' {contact}' if contact else '')


def fetch_met(lat: float, lon: float, opener=None) -> dict:
    """Raw MET compact JSON, cached until its Expires time (at least 10 minutes)."""
    key = (round(lat, 4), round(lon, 4))
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]
    url = f'{MET_URL}?lat={key[0]:.4f}&lon={key[1]:.4f}'
    req = urllib.request.Request(url, headers={'User-Agent': _user_agent(), 'Accept-Encoding': 'identity'})
    with (opener or urllib.request.urlopen)(req, timeout=20) as r:
        doc = json.loads(r.read())
    with _CACHE_LOCK:
        _CACHE[key] = (now + 600, doc)
    return doc


METEOSTAT_URL = 'https://data.meteostat.net/hourly/{year}/{station}.csv.gz'
METEOSTAT_CREDIT = 'Meteostat (meteostat.net), CC BY 4.0, from national weather services (NOAA, DWD, Environment Canada and others)'
POWER_URL = 'https://power.larc.nasa.gov/api/temporal/hourly/point'
POWER_CREDIT = 'NASA POWER Project (power.larc.nasa.gov), Hourly API, MERRA-2 reanalysis'
SOURCE_CREDIT = {'met_norway': MET_CREDIT, 'meteostat': METEOSTAT_CREDIT, 'nasa_power': POWER_CREDIT}
SOURCES = tuple(SOURCE_CREDIT)
FORECAST_DAYS = 9            # MET Norway Locationforecast reaches about 9-10 days ahead
FORECAST_MAX_GAP_H = 3.0     # nearest forecast step must be within 3 h (steps are 1 h, then 6 h after ~2.5 days)
STATION_MAX_KM = 50.0
STATION_MAX_DZ_M = 300.0
# Meteostat records where every value came from; these are model forecasts or reanalysis, not observations.
MODEL_SOURCES = {'dwd_mosmix', 'metno_forecast', 'reanalysis', 'era5'}
_HOURLY_CACHE: dict = {}


def _get(url: str, opener=None, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={'User-Agent': _user_agent(), 'Accept-Encoding': 'identity'})
    with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
        return r.read()


def session_utc(place: dict, day: str, hhmm: str | None) -> tuple[datetime, datetime]:
    """Local date + time at the place -> (local aware datetime, UTC hour it falls in, rounded to the nearest hour)."""
    try:
        d = date.fromisoformat(str(day))
    except ValueError:
        raise AdapterInputError('Give the date as YYYY-MM-DD.') from None
    t = (hhmm or '12:00').strip()
    try:
        hh, mm = (int(x) for x in t.split(':')[:2])
        local = datetime(d.year, d.month, d.day, hh, mm, tzinfo=ZoneInfo(place['timezone']))
    except (ValueError, TypeError):
        raise AdapterInputError('Give the time as HH:MM (24 h, local time at the place).') from None
    utc = local.astimezone(timezone.utc)
    utc_hour = (utc + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
    return local, utc_hour


def _meteostat_rows(station: str, year: int, opener=None, now_s: float | None = None) -> dict:
    """{(month, day, hour): row dict} for one station and year (UTC), cached 1 h for the current year, 1 day else."""
    now_s = now_s if now_s is not None else time.time()
    key = (station, year)
    with _CACHE_LOCK:
        hit = _HOURLY_CACHE.get(key)
        if hit and hit[0] > now_s:
            return hit[1]
    raw = _get(METEOSTAT_URL.format(year=year, station=station), opener, timeout=60)
    text = gzip.decompress(raw).decode('utf-8') if raw[:2] == b'\x1f\x8b' else raw.decode('utf-8')
    rows = {}
    reader = csv.DictReader(io.StringIO(text))
    for r in reader:
        try:
            rows[(int(r['month']), int(r['day']), int(r['hour']))] = r
        except (KeyError, ValueError, TypeError):
            continue
    ttl = 3600 if year >= datetime.now(timezone.utc).year else 86400
    with _CACHE_LOCK:
        if len(_HOURLY_CACHE) > 48:
            _HOURLY_CACHE.clear()
        _HOURLY_CACHE[key] = (now_s + ttl, rows)
    return rows


def _f(r: dict, k: str):
    v = (r.get(k) or '').strip()
    try:
        return float(v) if v else None
    except ValueError:
        return None


def meteostat_hour(place: dict, utc_hour: datetime, opener=None) -> dict | None:
    """Nearest station (<= 50 km, <= 300 m height difference) with temperature and humidity for that UTC hour.

    A station whose temperature and humidity were observed wins over one where Meteostat filled them from a model."""
    model_hit = None
    for st in stations.nearest(place['lat'], place['lon'], place.get('elevation_m'), utc_hour.date().isoformat(),
                               k=4, max_km=STATION_MAX_KM, max_dz_m=STATION_MAX_DZ_M):
        try:
            rows = _meteostat_rows(st['id'], utc_hour.year, opener)
        except Exception:
            continue
        r = rows.get((utc_hour.month, utc_hour.day, utc_hour.hour))
        if not r or _f(r, 'temp') is None or _f(r, 'rhum') is None:
            continue
        srcs = {r.get('temp_source') or '', r.get('rhum_source') or ''}
        observed = not (srcs & MODEL_SOURCES)
        wspd = _f(r, 'wspd')
        cldc = _f(r, 'cldc')
        hit = {'temp_c': _f(r, 'temp'), 'rh_pct': _f(r, 'rhum'),
               'wind_ms': round(wspd / 3.6, 1) if wspd is not None else None,          # Meteostat km/h -> m/s
               'precip_mm': _f(r, 'prcp'),
               'cloud_pct': round(cldc * 12.5) if cldc is not None else None,          # oktas -> %
               'source': 'meteostat', 'kind': 'observed' if observed else 'model',
               'value_time': utc_hour.isoformat().replace('+00:00', 'Z'),
               'station': {'id': st['id'], 'name': st['name'], 'distance_km': st['distance_km'],
                           'elevation_m': st['elevation_m']},
               'value_sources': {k: r.get(f'{k}_source') or None for k in ('temp', 'rhum', 'wspd', 'prcp', 'cldc')}}
        if observed:
            return hit
        model_hit = model_hit or hit
    return model_hit


def power_hour(place: dict, utc_hour: datetime, opener=None) -> dict | None:
    """NASA POWER hourly (MERRA-2 reanalysis grid cell, about 50 x 60 km) for that UTC hour; None if not yet available."""
    d = utc_hour.strftime('%Y%m%d')
    url = (f'{POWER_URL}?parameters=T2M,RH2M,WS10M,PRECTOTCORR&community=RE&longitude={place["lon"]:.4f}'
           f'&latitude={place["lat"]:.4f}&start={d}&end={d}&format=JSON&time-standard=UTC')
    doc = json.loads(_get(url, opener, timeout=60))
    par = (doc.get('properties') or {}).get('parameter') or {}
    fill = (doc.get('header') or {}).get('fill_value', -999.0)
    k = utc_hour.strftime('%Y%m%d%H')

    def g(name):
        v = (par.get(name) or {}).get(k)
        return None if v is None or v == fill or v <= -998 else float(v)
    t, rh = g('T2M'), g('RH2M')
    if t is None or rh is None:
        return None
    ws = g('WS10M')
    return {'temp_c': round(t, 1), 'rh_pct': round(rh, 1), 'wind_ms': round(ws, 1) if ws is not None else None,
            'precip_mm': g('PRECTOTCORR'), 'cloud_pct': None, 'source': 'nasa_power', 'kind': 'model',
            'value_time': utc_hour.isoformat().replace('+00:00', 'Z'), 'station': None,
            'power_version': ((doc.get('header') or {}).get('api') or {}).get('version')}


SOLAR_UNITS = {'Wh/m^2': 1.0, 'W/m^2': 1.0, 'kW-hr/m^2': 1000.0, 'MJ/m^2': 1e6 / 3600}      # to the mean W/m2 of one hour


def solar_hour(place: dict, utc_hour: datetime, opener=None) -> dict | None:
    """Sunlight on level ground during that UTC hour (NASA POWER, modeled from satellite data, grid cell of 1 degree).
    Read with the unit the answer itself states; an unknown unit gives nothing rather than a guess."""
    d = utc_hour.strftime('%Y%m%d')
    doc = json.loads(_get(f'{POWER_URL}?parameters=ALLSKY_SFC_SW_DWN&community=RE&longitude={place["lon"]:.4f}&latitude={place["lat"]:.4f}'
                          f'&start={d}&end={d}&format=JSON&time-standard=UTC', opener, timeout=60))
    v = (((doc.get('properties') or {}).get('parameter') or {}).get('ALLSKY_SFC_SW_DWN') or {}).get(utc_hour.strftime('%Y%m%d%H'))
    factor = SOLAR_UNITS.get(((doc.get('parameters') or {}).get('ALLSKY_SFC_SW_DWN') or {}).get('units'))
    if v is None or factor is None or v == (doc.get('header') or {}).get('fill_value', -999.0) or v < 0:
        return None
    return {'solar_w_m2': round(v * factor, 1), 'source': 'nasa_power', 'kind': 'model', 'value_time': utc_hour.isoformat().replace('+00:00', 'Z')}


def met_hour(place: dict, utc_hour: datetime, opener=None) -> dict | None:
    doc = fetch_met(place['lat'], place['lon'], opener)
    series = (doc.get('properties') or {}).get('timeseries') or []
    if not series:
        return None
    ts = lambda s: datetime.fromisoformat(s['time'].replace('Z', '+00:00'))
    best = min(series, key=lambda s: abs((ts(s) - utc_hour).total_seconds()))
    gap_h = abs((ts(best) - utc_hour).total_seconds()) / 3600
    if gap_h > FORECAST_MAX_GAP_H:
        return None
    inst = best['data']['instant']['details']
    nxt = ((best['data'].get('next_1_hours') or best['data'].get('next_6_hours') or {}).get('details')) or {}
    i = series.index(best)
    step_h = round((ts(series[i + 1]) - ts(best)).total_seconds() / 3600) if i + 1 < len(series) else None
    return {'temp_c': inst.get('air_temperature'), 'rh_pct': inst.get('relative_humidity'),
            'wind_ms': inst.get('wind_speed'), 'cloud_pct': inst.get('cloud_area_fraction'),
            'precip_mm': nxt.get('precipitation_amount') if best['data'].get('next_1_hours') else None,
            'source': 'met_norway', 'kind': 'forecast', 'value_time': best['time'], 'forecast_step_h': step_h,
            'station': None, 'model_updated': ((doc.get('properties') or {}).get('meta') or {}).get('updated_at'),
            '_series': series}


def _describe(w: dict, place_label: str, local: datetime) -> str:
    when = local.strftime('%Y-%m-%d %H:%M')
    vals = f'{w["temp_c"]:g} °C, humidity {w["rh_pct"]:g} %' + (f', wind {w["wind_ms"]:g} m/s' if w.get('wind_ms') is not None else '')
    vt = w['value_time'].replace('T', ' ')[:16] + ' UTC'
    if w['source'] == 'meteostat':
        s = w['station']
        how = 'measured at' if w['kind'] == 'observed' else 'model value (no observation that hour) for'
        where = f'{how} {s["name"]}, {s["distance_km"]:g} km away'
    elif w['source'] == 'nasa_power':
        where = 'NASA POWER reanalysis (model grid about 50 km wide, no station nearby had that hour)'
    else:
        step = w.get('forecast_step_h')
        where = 'MET Norway forecast' + (f' ({step} h steps this far ahead)' if step and step > 1 else '')
    return f'{place_label}, {when} local: {vals}. {where[0].upper() + where[1:]}, for {vt}. {SOURCE_CREDIT[w["source"]]}.'


def weather_at(place_id, day: str, hhmm: str | None, opener=None, now: datetime | None = None) -> dict:
    """Weather for one place at a local date and time, past or upcoming.

    Upcoming (from 1 h ago up to 9 days ahead): MET Norway forecast step nearest that hour.
    Past: the nearest Meteostat station's hourly record (observation preferred), else NASA POWER reanalysis.
    Raises AdapterInputError with a plain reason when nothing fits, so the coach can type the values."""
    p = places.get(place_id)
    if p is None:
        raise AdapterInputError('Pick the place from the list first.')
    now = now or datetime.now(timezone.utc)
    local, utc_hour = session_utc(p, day, hhmm)
    ahead_h = (utc_hour - now).total_seconds() / 3600
    if ahead_h > FORECAST_DAYS * 24:
        raise AdapterInputError(f'{local:%Y-%m-%d} is more than {FORECAST_DAYS} days ahead; forecasts do not reach that '
                                'far. Source it again within 9 days of the session.')
    if utc_hour.year < 1950:
        raise AdapterInputError('Only sessions from 1950 on can be looked up.')
    w = None
    tried = []
    try:
        if ahead_h >= -1:
            tried.append('MET Norway forecast')
            w = met_hour(p, utc_hour, opener)
            if w is None and ahead_h < 3:      # the forecast starts at the current hour; the last hour is in the records
                tried.append('Meteostat stations')
                w = meteostat_hour(p, utc_hour, opener)
        else:
            tried.append('Meteostat stations')
            w = meteostat_hour(p, utc_hour, opener)
            if w is None or w['kind'] != 'observed':
                tried.append('NASA POWER')
                try:
                    pw = power_hour(p, utc_hour, opener)
                except Exception:
                    pw = None
                w = w or pw
    except AdapterInputError:
        raise
    except Exception as exc:
        raise AdapterInputError(f'The weather service could not be reached ({type(exc).__name__}). Type the values instead.') from None
    if w is None:
        recent = ahead_h > -72
        raise AdapterInputError(f'No weather was found for {local:%Y-%m-%d %H:%M} at {places.label(p)} (tried '
                                + ', '.join(tried) + ').' + (' Recent hours can take up to a day to arrive; try again '
                                'later or type the values.' if recent else ' Type the values instead.'))
    series = w.pop('_series', None)
    day_temps = None
    if series:
        tz = ZoneInfo(p['timezone'])
        day_temps = [s['data']['instant']['details'].get('air_temperature') for s in series
                     if datetime.fromisoformat(s['time'].replace('Z', '+00:00')).astimezone(tz).date() == local.date()]
        day_temps = [t for t in day_temps if t is not None] or None
    w.update({'place_id': str(p['geonameid']), 'place': places.label(p), 'timezone': p['timezone'],
              'local_date': local.date().isoformat(), 'local_time': local.strftime('%H:%M'),
              'requested_utc': utc_hour.isoformat().replace('+00:00', 'Z'),
              'forecast_time': w['value_time'], 'fetched_at': now.isoformat(timespec='seconds'),
              'credit': SOURCE_CREDIT[w['source']],
              'today_max_c': max(day_temps) if day_temps else None, 'today_min_c': min(day_temps) if day_temps else None})
    w['summary'] = _describe(w, w['place'], local)
    return w


def weather_source_text(w: dict) -> str:
    """One line for the report: where the weather values came from."""
    at = (' for the session at ' + w['session_time'] + ' local') if w.get('session_time') else ''
    vt = (w.get('forecast_time') or 'the nearest hour').replace('T', ' ')[:16]
    fetched = f' (fetched {w["fetched_at"]})' if w.get('fetched_at') else ''
    if w['source'] == 'met_norway':
        return f'MET Norway forecast for {vt} UTC{at}{fetched}; {MET_CREDIT}'
    if w['source'] == 'meteostat':
        s = w.get('station') or {}
        how = 'Observed at' if w.get('kind') == 'observed' else 'Model value (no observation that hour) at'
        return (f'{how} weather station {s.get("name") or "?"} ({num(s.get("distance_km"))} km away), {vt} UTC{at}'
                f'{fetched}; {METEOSTAT_CREDIT}')
    if w['source'] == 'nasa_power':
        return f'NASA POWER reanalysis (model grid, not a station), {vt} UTC{at}{fetched}; {POWER_CREDIT}'
    return 'typed by the coach' if w['temp_c'] is not None else 'not entered'


# ------------------------------------------------------------------ adapter
class EnvironmentAdapter(_TypedAdapter):
    pipeline_id = 'P08'
    module_id, name, part, noun = 'conditions', 'Weather, heat and travel', 'conditions', 'day'
    engine_version = 'atlas-environment/1.1.0'
    metrics = METRICS
    entry_form = 'conditions'
    entry_options = {'settings': list(SETTINGS)}
    intake_note = ('Workouts sent by the athletes\' apps get their weather by themselves once the training city is set '
                   '(Input, team conversation, "Training city"). For other days, or a flight: use "+ Enter baseline day" or "+ Enter testing day": pick the place, the date and the session time, '
                   'press "Find the weather" (or type the values), and add the last flight if the athlete travelled.')
    settings = [{'id': 'protocol', 'label': 'Setting (compatibility key)', 'type': 'text', 'default': 'conditions_outdoor',
                 'help': 'Outdoor days are compared with outdoor days, indoor days with indoor days.'}]
    default_params = {'protocol': 'conditions_outdoor'}
    limitations = [
        '"Find the weather" uses the session\'s date and local time at the place. For a past session it takes the hourly '
        'record of the nearest weather station (Meteostat, within 50 km and 300 m of height; usually an airport), and '
        'NASA POWER reanalysis (a model grid about 50 km wide) when no station has that hour. For an upcoming session '
        '(up to 9 days ahead) it takes the MET Norway forecast for that hour. None of these is a reading at the venue: '
        'a stadium, track or gym can be hotter (sun, artificial turf, crowds) or cooler, so a measured WBGT at the venue '
        'is better when heat matters.',
        'The last few hours before now can be missing from the station records for up to a day; forecasts more than '
        '2-3 days ahead come in 6-hour steps and change as the day gets closer, so source them again near the session.',
        'The WBGT here is the Bureau of Meteorology formula from temperature and humidity only: it has no sun or wind '
        'term and reads too high indoors (Lemke & Kjellstrom 2012), so it is shown for outdoor days and never flagged. It '
        'is not a measured wet-bulb globe temperature and should not replace one for heat-policy decisions.',
        'Heat risk depends on acclimatisation, clothing, intensity and the athlete; heat policies (for example the ACSM '
        'consensus, Roberts et al., Curr Sports Med Rep 2021;20:470-484) use measured WBGT with local thresholds.',
        'Days of adjustment after a flight are an estimate from Roach & Sargent 2019 (which assumes timed light and '
        'melatonin; without them it can take longer). People differ, and light exposure, sleep and timing of the flight change it. The athlete\'s own jet-lag '
        'rating is the better signal.',
        'Comparing weather with the athlete\'s own baseline days says how unusual today\'s conditions are for this athlete; '
        'it is context for the other pipelines, not a judgement of the athlete.',
    ]
    method_html = ('<p class="note">Weather values are for the session\'s local date and time at the place (or typed by the '
                   'coach): past sessions use the nearest Meteostat weather station\'s hourly record (observations '
                   'preferred; CC BY 4.0), else NASA POWER hourly reanalysis; upcoming sessions use the MET Norway '
                   'Locationforecast 2.0 step nearest that hour. Dew point: Magnus formula (Alduchov &amp; Eskridge 1996). Heat index: '
                   'NWS algorithm (Rothfusz regression with NWS adjustments). Estimated WBGT = 0.567 T + 0.393 e + 3.94 '
                   '(Australian Bureau of Meteorology). Time zones crossed = difference of the two cities\' UTC offsets at '
                   'the arrival time (IANA time zones; a daylight-saving change during the flight is not counted). Jet lag is '
                   'expected from 3 time zones; estimated adjustment = Roach &amp; Sargent 2019 days for the zones and '
                   'direction (interpolated) minus the days since arrival. Each day is compared with the athlete\'s own baseline days of the same '
                   'setting. Places: GeoNames (CC BY 4.0). ' + esc(MET_CREDIT) + '. ' + esc(METEOSTAT_CREDIT) + '. '
                   + esc(POWER_CREDIT) + '.</p>')

    def describe_inputs(self, names):
        ok = [n for n in names if n.lower().endswith('.json')]
        return {'ready': bool(ok), 'missing': [] if ok else ['the day (typed in the form)']}

    def clean(self, e):
        out = {'date': _date(e.get('date')), 'setting': str(e.get('setting') or 'outdoor').strip().lower(),
               'place_id': str(e.get('place_id') or '').strip() or None, 'place': str(e.get('place') or '')[:120],
               'jet_lag_rating': _num(e.get('jet_lag_rating'), 'Jet lag rating', 0, 10),
               'place_from': 'training_city' if e.get('place_from') == 'training_city' else ''}
        if out['setting'] not in SETTINGS:
            raise AdapterInputError('Setting must be outdoor or indoor.')
        if out['place_id']:
            p = places.get(out['place_id'])
            if p is None:
                raise AdapterInputError('The place is not in the place list; pick it again.')
            out['place'] = places.label(p)
            out['altitude_m'] = p.get('elevation_m')
            out['timezone'] = p['timezone']
        w = e.get('weather') or {}
        if not isinstance(w, dict):
            raise AdapterInputError('Weather must be an object.')
        out['weather'] = {
            'temp_c': _num(w.get('temp_c'), 'Air temperature (C)', -50, 60),
            'rh_pct': _num(w.get('rh_pct'), 'Relative humidity (%)', 0, 100),
            'wind_ms': _num(w.get('wind_ms'), 'Wind speed (m/s)', 0, 80),
            'precip_mm': _num(w.get('precip_mm'), 'Rain in the hour (mm)', 0, 300),
            'cloud_pct': _num(w.get('cloud_pct'), 'Cloud cover (%)', 0, 100),
            'source': w.get('source') if w.get('source') in SOURCES else 'typed',
            'kind': w.get('kind') if w.get('kind') in ('observed', 'model', 'forecast') else None,
            'forecast_time': str(w.get('forecast_time') or '')[:25], 'fetched_at': str(w.get('fetched_at') or '')[:32],
            'session_time': str(w.get('session_time') or e.get('time') or '')[:5] or None,
            'station': None}
        st = w.get('station')
        if out['weather']['source'] == 'meteostat' and isinstance(st, dict):
            out['weather']['station'] = {'id': str(st.get('id') or '')[:8], 'name': str(st.get('name') or '')[:60],
                                         'distance_km': _num(st.get('distance_km'), 'Station distance (km)', 0, 100)}
        if out['weather']['source'] == 'typed':
            out['weather']['kind'] = None
        f = e.get('flight')
        out['flight'] = None
        if f:
            if not isinstance(f, dict) or not f.get('from_id') or not f.get('to_id'):
                raise AdapterInputError('Flight: pick both the start and the end city, or remove the flight.')
            if not f.get('depart_local') or not f.get('arrive_local'):
                raise AdapterInputError('Flight: enter the local departure and arrival date and time.')
            out['flight'] = {k: str(f.get(k) or '')[:40] for k in ('from_id', 'to_id', 'depart_local', 'arrive_local')}
        if out['weather']['temp_c'] is None and out['flight'] is None and out['jet_lag_rating'] is None:
            raise AdapterInputError('Enter the weather (or source it), a flight, or a jet lag rating.')
        if out['weather']['temp_c'] is not None and out['weather']['rh_pct'] is None:
            raise AdapterInputError('Relative humidity is needed with the temperature (heat index and WBGT use both).')
        return out

    def values_for(self, e):
        v = {m.metric_id: None for m in METRICS}
        notes = []
        w = e['weather']
        t, rh = w['temp_c'], w['rh_pct']
        if t is not None and rh is not None:
            v['env.temp_c'], v['env.rh_pct'] = t, rh
            v['env.dew_point_c'] = dew_point_c(t, rh)
            if t >= HEAT_INDEX_MIN_C:
                v['env.heat_index_c'] = heat_index_c(t, rh)
            if e['setting'] != 'indoor':
                v['env.wbgt_est_c'] = wbgt_estimate_c(t, rh)
            cat = heat_index_category(v['env.heat_index_c']) if v['env.heat_index_c'] is not None else 'below'
            if not cat.startswith('below') and e['setting'] == 'indoor':
                notes.append(f'Heat index outside {v["env.heat_index_c"]:.1f} C: {cat}. The session was indoors: what counts is the room.')
            elif not cat.startswith('below'):
                notes.append(f'Heat index {v["env.heat_index_c"]:.1f} C: {cat}. Check a measured WBGT at the venue and the '
                             'heat policy before hard sessions.')
        v['env.wind_ms'] = w['wind_ms']
        if e.get('altitude_m') is not None:
            v['env.altitude_m'] = float(e['altitude_m'])
            if e['altitude_m'] >= 1500:
                notes.append(f'{e["place"]} is about {e["altitude_m"]} m above sea level: endurance performance and '
                             'recovery can be affected above about 1,500 m.')
        if e['setting'] == 'indoor' and t is not None:
            notes.append('Indoor session: these values are the weather outside, kept for context. The room can differ.'
                         + (' The workout is counted as indoors because of its type, or because the app marked it so (some apps also do that '
                            'when a run has no GPS track).' if e.get('place_from') else ''))
        e['_flight'] = None
        if e['flight']:
            fs = flight_summary(e['flight'], e['date'])
            e['_flight'] = fs
            v['travel.zones_crossed'] = fs['zones']
            v['travel.flight_h'] = fs['flight_h']
            v['travel.days_since_arrival'] = fs['days_since']
            v['travel.adjust_days_left'] = fs['days_left']
            if fs['days_since'] is not None and fs['days_since'] < 0:
                raise AdapterInputError('The flight arrives after this day: check the dates.')
            if fs['zones'] >= JETLAG_MIN_ZONES and fs['days_left']:
                notes.append(f'Likely still adjusting to the new time zone (estimate): {fs["zones"]:g} time zones '
                             f'{fs["direction"]}, {fs["days_since"]} day(s) since arrival, about {fs["days_left"]:g} day(s) '
                             'of adjustment left (Roach & Sargent 2019 schedule, which assumes timed light and melatonin; eastward '
                             'is slower).')
            elif fs['zones'] < JETLAG_MIN_ZONES:
                notes.append(f'{fs["zones"]:g} time zone(s) crossed: jet lag is not expected below 3; travel fatigue from '
                             f'a {fs["flight_h"]:.1f} h flight can still matter.')
        # no flight entered = unknown, not 0 zones (review 2026-12-11)
        v['travel.jet_lag_rating'] = e['jet_lag_rating']
        if e['jet_lag_rating'] is not None and e['jet_lag_rating'] >= 5:
            notes.append(f'The athlete rates jet lag {e["jet_lag_rating"]:g}/10.')
        return v, notes, 'valid'

    def analyze(self, folder: Path, names: list[str], params: dict) -> dict:
        entry, other = split_files(folder, names)
        if other or not entry:
            raise AdapterInputError('A weather and travel shelf holds one day typed in the form.')
        doc, fmeta = read_entry(folder / entry, self.part, family=FAMILY)
        e = self.clean(doc)
        vals, notes, quality = self.values_for(e)
        fl = e.pop('_flight')
        sess = {'session_id': f'{entry}#{e["date"] or 1}', 'date': e['date'], 'quality': quality, 'values': vals,
                'detail': {'entry': e, 'flight': fl}}
        return {'engine_version': self.engine_version, 'params': params, 'sessions': [sess],
                'source': {'form': fmeta['form'], 'file': entry, 'synthetic': fmeta['synthetic'] or truthy(doc.get('synthetic'))},
                'detail': {'quality': quality}, 'notes': notes}

    def qc_rows(self, a):
        e = a['sessions'][0]['detail']['entry']
        w = e['weather']
        src = weather_source_text(w)
        return super().qc_rows(a) + [('Place', f'{e["place"] or "not given"}' + (f' · {e.get("timezone")}' if e.get('timezone') else '')
                                      + (' · the training city set for the athlete or team, not read from the workout' if e.get('place_from') else '')),
                                     ('Setting', e['setting']), ('Weather values', src),
                                     ('Places', 'GeoNames cities15000 (CC BY 4.0)')] + (
                                         [('Weather stations', 'Meteostat station list (CC BY 4.0)')] if w['source'] == 'meteostat' else [])

    def values_html(self, a):
        out = []
        for sess in a['sessions']:
            d, v = sess['detail'], sess['values']
            e = d['entry']
            out.append(f'<h3>{esc(sess.get("date") or "Undated")} · {esc(e["place"] or "place not given")} · {esc(e["setting"])}</h3>')
            rows = []
            hi = v.get('env.heat_index_c')
            ctx = {'env.heat_index_c': heat_index_category(hi) if hi is not None else '',
                   'env.wbgt_est_c': 'Formula from temperature and humidity only (no sun or wind term); not a measured WBGT.',
                   'env.altitude_m': 'Effects on endurance usually start above about 1,500 m.' if (v.get('env.altitude_m') or 0) >= 1000 else '',
                   'travel.zones_crossed': 'Jet lag is expected from 3 time zones (Roach & Sargent 2019).',
                   'travel.adjust_days_left': 'Estimate from Roach & Sargent 2019: 3 zones about 4 days, 6 zones 6, 9 zones '
                                              '7 westward or 8 eastward, 12 zones 10 days.'}
            if e['setting'] == 'indoor':
                ctx.update({k: 'Outside, not in the room.' for k in ('env.temp_c', 'env.rh_pct', 'env.dew_point_c', 'env.wind_ms')})
            for m in METRICS:
                if v.get(m.metric_id) is None:
                    continue
                rows.append([esc(m.label), f'{num(v[m.metric_id])} {esc(m.unit)}', esc(ctx.get(m.metric_id, ''))])
            out.append(render.table(['Value', 'This day', 'Context (not a judgement)'], rows))
            w = e['weather']
            if w['precip_mm'] is not None or w['cloud_pct'] is not None:
                out.append(f'<p>Rain in the hour: {num(w["precip_mm"])} mm · cloud cover: {num(w["cloud_pct"])} %</p>')
            fl = d.get('flight')
            if fl:
                out.append('<h3>Flight</h3>')
                out.append(render.table(['Item', 'Value'], [
                    ['From', f'{esc(fl["from"])} ({esc(fl["from_tz"])}), departs {esc(fl["depart"])}'],
                    ['To', f'{esc(fl["to"])} ({esc(fl["to_tz"])}), arrives {esc(fl["arrive"])}'],
                    ['Flight time', f'{fl["flight_h"]:.1f} h'],
                    ['Time shift', f'{fl["shift_h"]:+g} h ({esc(fl["direction"])})'],
                    ['Days since arrival', num(fl['days_since'])],
                    ['Estimated days of adjustment left', num(fl['days_left'])]]))
                out.append(self._jetlag_html(fl, a.get('_history_sessions') or [], sess))
        out.append('<div class="card"><strong>Context, not a diagnosis.</strong> Weather comes from the nearest station, a '
                   'reanalysis or a forecast for the city, not a reading at the venue, and the '
                   'heat measures are estimates; jet-lag days are a rule of thumb. Read them with the athlete\'s sleep, '
                   'wellness and performance results from the other pipelines.</div>')
        return ''.join(out)


    @staticmethod
    def _jetlag_html(fl, hist, sess):
        curve = jetlag_curve(fl['zones'], fl['est_days'])
        if not curve:
            return ''
        mark = []
        if fl.get('days_since') is not None and 0 <= fl['days_since'] <= curve[-1][0]:
            ds = fl['days_since']
            mark = [(ds, max(0.0, fl['zones'] * (1 - ds / fl['est_days'])))]
        ratings = []
        for h in list(hist) + [sess]:
            hf = ((h.get('detail') or {}).get('flight')) or {}
            r = (((h.get('detail') or {}).get('entry')) or {}).get('jet_lag_rating')
            if hf.get('arrive') == fl['arrive'] and hf.get('to') == fl['to'] and r is not None and hf.get('days_since') is not None:
                ratings.append((hf['days_since'], r))
        out = ('<h3>Jet-lag recovery, day by day</h3>'
               + render.line_svg(curve, title='Estimated body-clock shift left', x_label='Days after arrival',
                                 y_label='Hours of shift left (estimate)', markers=mark)
               + f'<p class="note">{fl["zones"]:g} time zones {esc(fl["direction"])}: about {fl["est_days"]:g} days to adjust '
                 '(Roach &amp; Sargent 2019, which assumes timed light and melatonin; without them it can take longer). The line '
                 'falls evenly over those days; the red dot is this day. Shown, not flagged.</p>')
        if ratings:
            out += render.table(['Day after arrival', 'Jet-lag rating (0-10)'],
                                [[num(dd), num(rr)] for dd, rr in sorted(set(ratings))])
        return out


ADAPTER = EnvironmentAdapter()
