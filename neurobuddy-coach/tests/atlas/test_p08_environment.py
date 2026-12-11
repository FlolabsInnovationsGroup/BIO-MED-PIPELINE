"""P08 weather, heat and travel (owner 2026-12-06 00:35Z): place + today's weather (MET Norway) or typed values, and
the last flight for time zones crossed and jet lag."""
import io
import json
from datetime import datetime, timezone

import pytest

from backend.atlas import environment as env, places, registry, synthetic_p08
from backend.atlas.adapter_base import AdapterInputError

from test_atlas_api import cli, wait  # noqa: F401

AD = env.ADAPTER
NYC, LON, TYO, DEN = '5128581', '2643743', '1850147', '5419384'


def test_heat_formulas_known_answers():
    # NWS heat index table: 96 F / 50 % -> about 108 F; 35 C / 50 % -> 105 F = 40.6 C
    assert env.heat_index_c(35, 50) == pytest.approx(40.7, abs=0.2)
    assert env.heat_index_category(env.heat_index_c(35, 50)) == 'NWS danger (103-124 F)'
    assert env.heat_index_c(15, 50) < 15.5                       # cool air: the simple formula, about the air temperature
    assert env.dew_point_c(25, 50) == pytest.approx(13.9, abs=0.1)  # Magnus, Alduchov & Eskridge
    e = 0.60 * 6.105 * 2.718281828 ** (17.27 * 30 / (237.7 + 30))
    assert env.wbgt_estimate_c(30, 60) == pytest.approx(0.567 * 30 + 0.393 * e + 3.94)


def test_flight_time_zones_and_adjustment():
    f = env.flight_summary({'from_id': NYC, 'to_id': LON, 'depart_local': '2026-12-01T19:00', 'arrive_local': '2026-12-02T07:00'}, '2026-12-04')
    assert (f['flight_h'], f['shift_h'], f['direction'], f['days_since'], f['days_left']) == (7.0, 5.0, 'eastward', 2, 3.3)   # Roach & Sargent: 5 zones -> 5.3 days, minus 2
    # summer time: London is UTC+1 in July, New York UTC-4 -> still 5 h; Tokyo from London in October (BST) is 8 h
    f = env.flight_summary({'from_id': LON, 'to_id': TYO, 'depart_local': '2026-10-01T19:00', 'arrive_local': '2026-10-02T16:00'}, '2026-10-02')
    assert f['shift_h'] == 8.0 and f['flight_h'] == 13.0
    f = env.flight_summary({'from_id': LON, 'to_id': TYO, 'depart_local': '2026-11-01T19:00', 'arrive_local': '2026-11-02T16:00'}, '2026-11-02')
    assert f['shift_h'] == 9.0 and f['flight_h'] == 12.0    # after the clocks change in Europe
    w = env.flight_summary({'from_id': LON, 'to_id': NYC, 'depart_local': '2026-12-01T10:00', 'arrive_local': '2026-12-01T13:00'}, '2026-12-01')
    assert w['direction'] == 'westward' and w['shift_h'] == -5.0 and w['days_left'] == 5.3   # 5 zones west: 5.3 days (Roach & Sargent)
    short = env.flight_summary({'from_id': NYC, 'to_id': DEN, 'depart_local': '2026-12-01T08:00', 'arrive_local': '2026-12-01T10:30'}, '2026-12-03')
    assert short['zones'] == 2.0 and short['est_days'] == 0
    with pytest.raises(AdapterInputError, match='Flight time'):
        env.flight_summary({'from_id': NYC, 'to_id': LON, 'depart_local': '2026-12-02T19:00', 'arrive_local': '2026-12-01T07:00'}, None)


def test_entry_values_and_notes():
    e = AD.clean({'date': '2026-12-04', 'place_id': LON, 'weather': {'temp_c': 34, 'rh_pct': 60},
                  'flight': {'from_id': NYC, 'to_id': LON, 'depart_local': '2026-12-01T19:00', 'arrive_local': '2026-12-02T07:00'},
                  'jet_lag_rating': 6})
    v, notes, _ = AD.values_for(e)
    assert v['travel.zones_crossed'] == 5 and v['travel.adjust_days_left'] == 3.3 and v['env.altitude_m'] == 25
    assert any('still adjusting' in n for n in notes) and any('Heat index' in n for n in notes)
    with pytest.raises(AdapterInputError, match='humidity'):
        AD.clean({'weather': {'temp_c': 20}})
    with pytest.raises(AdapterInputError, match='Enter the weather'):
        AD.clean({'date': '2026-12-01'})
    e = AD.clean({'date': '2026-12-01', 'place_id': DEN, 'weather': {'temp_c': 10, 'rh_pct': 30}})
    v, notes, _ = AD.values_for(e)
    assert v['env.altitude_m'] == 1609 and v['travel.zones_crossed'] is None and any('1,500 m' in n for n in notes)   # no flight = unknown


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_weather_now_picks_nearest_hour_and_keeps_credit():
    doc = {'properties': {'meta': {'updated_at': '2026-12-06T00:00:00Z'}, 'timeseries': [
        {'time': '2026-12-06T12:00:00Z', 'data': {'instant': {'details': {'air_temperature': 9.0, 'relative_humidity': 80.0, 'wind_speed': 4.0}},
                                                  'next_1_hours': {'details': {'precipitation_amount': 0.2}}}},
        {'time': '2026-12-06T13:00:00Z', 'data': {'instant': {'details': {'air_temperature': 11.0, 'relative_humidity': 70.0, 'wind_speed': 5.0}}}},
        {'time': '2026-12-06T23:00:00Z', 'data': {'instant': {'details': {'air_temperature': 4.0, 'relative_humidity': 90.0, 'wind_speed': 2.0}}}}]}}
    seen = {}

    def opener(req, timeout):
        seen['url'], seen['ua'] = req.full_url, req.get_header('User-agent')
        return _Resp(json.dumps(doc).encode())
    env._CACHE.clear()
    w = env.weather_now(LON, opener=opener, now=datetime(2026, 12, 6, 12, 20, tzinfo=timezone.utc))
    assert (w['temp_c'], w['rh_pct'], w['precip_mm'], w['today_max_c'], w['today_min_c']) == (9.0, 80.0, 0.2, 11.0, 4.0)
    assert 'lat=51.5085&lon=-0.1257' in seen['url'] and seen['ua'].startswith('AtlasWeatherClient')
    assert 'MET Norway' in w['credit'] and w['source'] == 'met_norway'


def test_places_search():
    assert places.search('denver')[0]['label'] == 'Denver, US (CO)'
    assert places.search('london')[0]['country'] == 'GB'
    assert places.search('') == []


def test_synthetic_series_and_api(cli):
    p = next(x for x in cli.get('/api/v3/pipelines').json()['pipelines'] if x['id'] == 'P08')
    assert {x['id']: x for x in p['modules']}['conditions']['status'] == 'implemented' and registry.pipeline_of('conditions') == 'P08'
    assert next(x for x in cli.get('/api/v3/pipelines').json()['pipelines'] if x['id'] == 'P10')['hidden'] is True
    assert cli.get('/api/v3/places?q=tokyo').json()['places'][0]['timezone'] == 'Asia/Tokyo'
    team = cli.post('/api/v3/teams', json={'name': 'P08 WX03'}).json()['id']
    ath = cli.post('/api/v3/athletes', json={'team_id': team, 'name': 'Synthetic WX03'}).json()['id']
    res = cli.post('/api/v3/datasets/atlas-synthetic-p08/series', json={'athlete_id': ath, 'module_id': 'conditions', 'participant': 'WX03'})
    assert res.status_code == 202, res.text
    for sh in res.json()['shelves']:
        assert wait(cli, f'/api/v3/imports/{sh["import_id"]}')['status'] == 'ready'
    job = cli.post('/api/v3/jobs', json={'mode': 'athlete', 'target_id': ath, 'pipeline_id': 'P08', 'module_id': 'conditions', 'params': {}}).json()
    j = wait(cli, f'/api/v3/jobs/{job["id"]}', timeout=120)
    assert j['status'] == 'completed', j
    rid = j['report_ids'][0]
    ev = {e['metric_id']: e for e in cli.get(f'/api/v3/reports/{rid}/evidence').json()['evidence']}
    assert ev['travel.adjust_days_left']['value'] == 6.0     # 9 zones east: 8 days (Roach & Sargent), tested 2 days after landing
    html = cli.get(f'/api/v3/reports/{rid}/html').text
    assert 'SYNTHETIC' in html and 'still adjusting' in html and 'GeoNames' in html


# ------------------------------------------------------------------ weather for a session's place, date and time (2026-12-08)
import gzip  # noqa: E402

from backend.atlas import stations  # noqa: E402

HEAD = ('year,month,day,hour,temp,temp_source,rhum,rhum_source,prcp,prcp_source,wdir,wdir_source,wspd,wspd_source,'
        'wpgt,wpgt_source,pres,pres_source,tsun,tsun_source,cldc,cldc_source,coco,coco_source\n')
# values from data.meteostat.net/hourly/2025/03772.csv.gz (London Heathrow, 1 July 2025 14:00 UTC), in the column
# layout of the 2026 files (the 2025 file has one more column; columns are read by name)
ROW_OBS = '2025,7,1,14,31.7,isd_lite,34,isd_lite,0.0,isd_lite,250,isd_lite,13.7,isd_lite,28.0,dwd_poi,1013.1,isd_lite,42,dwd_mosmix,8,isd_lite,4,dwd_poi\n'
ROW_MODEL = '2025,7,1,14,30.9,dwd_mosmix,40,dwd_mosmix,,,250,dwd_mosmix,18.0,dwd_mosmix,,,1013.0,dwd_mosmix,,,4,dwd_mosmix,,\n'


def _fake(routes: dict, log: list | None = None):
    def opener(req, timeout):
        url = req.full_url
        if log is not None:
            log.append((url, req.get_header('User-agent')))
        for key, body in routes.items():
            if key in url:
                if isinstance(body, Exception):
                    raise body
                return _Resp(body)
        raise OSError('HTTP 404 ' + url)
    return opener


def _gz(text: str) -> bytes:
    return gzip.compress(text.encode())


def test_session_time_converts_local_to_utc_hour():
    lon = places.get(LON)
    local, utc = env.session_utc(lon, '2025-07-01', '15:10')          # BST = UTC+1
    assert utc == datetime(2025, 7, 1, 14, tzinfo=timezone.utc) and local.utcoffset().total_seconds() == 3600
    _, utc = env.session_utc(places.get(DEN), '2026-12-01', '06:40')    # MST = UTC-7: 13:40 UTC -> nearest hour 14:00
    assert utc == datetime(2026, 12, 1, 14, tzinfo=timezone.utc)
    with pytest.raises(AdapterInputError, match='HH:MM'):
        env.session_utc(lon, '2025-07-01', 'noon')


def test_nearest_stations_distance_and_height():
    assert stations.distance_km(51.5085, -0.1257, 51.4833, -0.45) == pytest.approx(22.6, abs=0.1)
    lon = places.get(LON)
    near = stations.nearest(lon['lat'], lon['lon'], lon['elevation_m'], '2025-07-01', k=10)
    assert near and all(s['distance_km'] <= 50 for s in near)
    assert [s['distance_km'] for s in near] == sorted(s['distance_km'] for s in near)
    den = places.get(DEN)                                                # 1,609 m: no station 300 m lower or higher
    assert all(abs(s['elevation_m'] - 1609) <= 300 for s in stations.nearest(den['lat'], den['lon'], 1609, '2025-07-01', k=10))


def test_past_session_uses_station_observation():
    env._HOURLY_CACHE.clear()
    log = []
    lon = places.get(LON)
    first = stations.nearest(lon['lat'], lon['lon'], lon['elevation_m'], '2025-07-01', k=4)
    # the nearest station has no row for that hour, the second has a model value only, the third an observation
    routes = {f'/2025/{first[0]["id"]}.csv.gz': _gz(HEAD), f'/2025/{first[1]["id"]}.csv.gz': _gz(HEAD + ROW_MODEL),
              f'/2025/{first[2]["id"]}.csv.gz': _gz(HEAD + ROW_OBS)}
    w = env.weather_at(LON, '2025-07-01', '15:00', opener=_fake(routes, log), now=datetime(2026, 12, 8, 12, tzinfo=timezone.utc))
    assert (w['source'], w['kind'], w['temp_c'], w['rh_pct']) == ('meteostat', 'observed', 31.7, 34.0)
    assert w['wind_ms'] == pytest.approx(13.7 / 3.6, abs=0.05) and w['cloud_pct'] == 100   # km/h -> m/s, 8 oktas -> 100 %
    assert w['station']['id'] == first[2]['id'] and w['forecast_time'] == '2025-07-01T14:00:00Z'
    assert w['local_time'] == '15:00' and 'Measured at' in w['summary'] and 'CC BY 4.0' in w['credit']
    assert all(ua.startswith('AtlasWeatherClient') for _, ua in log) and not any('api.met.no' in u for u, _ in log)


def test_past_session_model_value_then_nasa_power_fallback():
    env._HOURLY_CACHE.clear()
    lon = places.get(LON)
    first = stations.nearest(lon['lat'], lon['lon'], lon['elevation_m'], '2025-07-01', k=4)
    power = {'header': {'fill_value': -999.0, 'api': {'version': 'v2.10.5'}}, 'properties': {'parameter': {
        'T2M': {'2025070114': 30.12}, 'RH2M': {'2025070114': 36.4}, 'WS10M': {'2025070114': 4.06}, 'PRECTOTCORR': {'2025070114': 0.0}}}}
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    # only a model value at a station: kept (station-specific) and labelled as a model value
    w = env.weather_at(LON, '2025-07-01', '15:00', now=now, opener=_fake(
        {f'/2025/{first[0]["id"]}.csv.gz': _gz(HEAD + ROW_MODEL), 'power.larc.nasa.gov': json.dumps(power).encode()}))
    assert (w['source'], w['kind'], w['temp_c']) == ('meteostat', 'model', 30.9) and 'Model value' in w['summary']
    # no station has the hour: NASA POWER reanalysis, UTC hour requested
    env._HOURLY_CACHE.clear()
    log = []
    w = env.weather_at(LON, '2025-07-01', '15:00', now=now, opener=_fake({'power.larc.nasa.gov': json.dumps(power).encode()}, log))
    assert (w['source'], w['kind'], w['temp_c'], w['rh_pct'], w['wind_ms']) == ('nasa_power', 'model', 30.1, 36.4, 4.1)
    u = next(u for u, _ in log if 'power.larc' in u)
    assert 'start=20250701&end=20250701' in u and 'time-standard=UTC' in u and 'latitude=51.5085' in u
    # POWER fill values (-999, last 2-3 days) and no station: a plain error, so the coach can type the values
    env._HOURLY_CACHE.clear()
    power['properties']['parameter']['T2M']['2025070114'] = -999.0
    with pytest.raises(AdapterInputError, match='No weather was found'):
        env.weather_at(LON, '2025-07-01', '15:00', now=now, opener=_fake({'power.larc.nasa.gov': json.dumps(power).encode()}))


def test_upcoming_session_uses_forecast_step_and_refuses_too_far():
    series = [{'time': f'2026-12-{d:02d}T{h:02d}:00:00Z', 'data': {'instant': {'details': {'air_temperature': float(d + h / 100), 'relative_humidity': 60.0, 'wind_speed': 3.0}}}}
              for d, h in [(8, 12), (8, 13), (10, 0), (10, 6), (10, 12), (10, 18)]]
    doc = json.dumps({'properties': {'timeseries': series}}).encode()
    now = datetime(2026, 12, 8, 12, 5, tzinfo=timezone.utc)
    env._CACHE.clear()
    w = env.weather_at(LON, '2026-12-10', '13:00', opener=_fake({'api.met.no': doc}), now=now)   # GMT: 13:00 UTC -> 12:00 step
    assert (w['source'], w['kind'], w['forecast_time'], w['forecast_step_h'], w['temp_c']) == ('met_norway', 'forecast', '2026-12-10T12:00:00Z', 6, 10.12)
    env._CACHE.clear()
    with pytest.raises(AdapterInputError, match='No weather was found'):          # 2026-12-09 is a gap of > 3 h in this series
        env.weather_at(LON, '2026-12-09', '09:00', opener=_fake({'api.met.no': doc}), now=now)
    with pytest.raises(AdapterInputError, match='more than 9 days ahead'):
        env.weather_at(LON, '2026-12-25', '10:00', opener=_fake({}), now=now)


def test_entry_keeps_weather_source_and_station():
    e = AD.clean({'date': '2025-07-01', 'place_id': LON, 'weather': {
        'temp_c': 31.7, 'rh_pct': 34, 'source': 'meteostat', 'kind': 'observed', 'session_time': '15:00',
        'forecast_time': '2025-07-01T14:00:00Z', 'station': {'id': '03772', 'name': 'London Heathrow Airport', 'distance_km': 22.6}}})
    assert e['weather']['station']['name'] == 'London Heathrow Airport' and e['weather']['session_time'] == '15:00'
    txt = env.weather_source_text(e['weather'])
    assert txt.startswith('Observed at weather station London Heathrow Airport (22.6 km away), 2025-07-01 14:00 UTC for the session at 15:00 local')
    typed = AD.clean({'date': '2025-07-01', 'weather': {'temp_c': 20, 'rh_pct': 50, 'source': 'bogus', 'kind': 'observed'}})
    assert typed['weather']['source'] == 'typed' and typed['weather']['kind'] is None


def test_weather_at_api_errors(cli):
    r = cli.get('/api/v3/weather/at?place_id=999999999&date=2025-07-01&time=15:00')
    assert r.status_code == 400 and 'Pick the place' in r.json()['detail']
    r = cli.get(f'/api/v3/weather/at?place_id={LON}&date=2031-07-01&time=15:00')
    assert r.status_code == 400 and 'days ahead' in r.json()['detail']
    assert cli.get('/api/v3/weather/stations/status').json()['table'] in ('subset', 'full')
