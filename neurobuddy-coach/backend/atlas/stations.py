"""Weather stations for P08 past-weather lookup: the Meteostat station list with its hourly-data inventory.

Source: Meteostat (https://meteostat.net), station metadata https://data.meteostat.net/stations.db (SQLite) and hourly
series https://data.meteostat.net/hourly/{year}/{station}.csv.gz. Meteostat publishes the data it redistributes under
Creative Commons Attribution 4.0 (https://meteostat.net/docs/license): free, no sign-up, commercial use allowed with
credit to Meteostat and its data providers (NOAA, Deutscher Wetterdienst, Environment Canada and others).

The server downloads the station database (about 65 MB) in the background on first use, keeps only what P08 needs
(id, name, position, elevation and the first and last day of hourly temperature data) in a small cached index, and
deletes the database. The index is rebuilt when it is older than 30 days. Until then, and in the tests, a bundled
subset (the stations within 50 km of the bundled places) is used.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import sqlite3
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SOURCE = {'id': 'meteostat-stations', 'url': 'https://data.meteostat.net/stations.db',
          'landing': 'https://meteostat.net/docs/data/weather-stations', 'licence': 'CC BY 4.0',
          'licence_url': 'https://meteostat.net/docs/license',
          'citation': 'Meteostat weather stations and hourly data (meteostat.net), CC BY 4.0; '
                      'observations from NOAA, Deutscher Wetterdienst, Environment Canada and other national services.'}
FIELDS = ['id', 'name', 'lat', 'lon', 'elevation_m', 'hourly_start', 'hourly_end']
SUBSET_FILE = Path(__file__).parent / 'fixtures' / 'meteostat' / 'stations_subset.json'
CACHE_DIR: Path | None = None
MAX_AGE_S = 30 * 86400
_LOCK = threading.Lock()
_STATE = {'full': None, 'status': 'not started', 'error': None, 'meta': None}
_SUB: list | None = None


def _rows_to_list(rows: list[list]) -> list[dict]:
    return [dict(zip(FIELDS, r)) for r in rows]


def _subset() -> list[dict]:
    global _SUB
    if _SUB is None:
        _SUB = _rows_to_list(json.loads(SUBSET_FILE.read_text(encoding='utf-8'))['rows'])
    return _SUB


def build_rows(db_path: str | Path) -> list[list]:
    """Stations that have (or had) hourly temperature data, from the Meteostat SQLite file."""
    con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    try:
        q = ('SELECT s.id, COALESCE(n.name, s.id), s.latitude, s.longitude, s.elevation, i.start, i."end" '
             'FROM stations s JOIN inventory i ON i.station = s.id AND i.provider = ? AND i.parameter = ? '
             "LEFT JOIN names n ON n.station = s.id AND n.language = 'en' "
             'WHERE s.latitude IS NOT NULL AND s.longitude IS NOT NULL')
        rows = []
        for sid, name, lat, lon, elev, start, end in con.execute(q, ('hourly', 'temp')):
            rows.append([str(sid), str(name)[:60], round(float(lat), 4), round(float(lon), 4),
                         int(elev) if elev is not None else None, start, end])
        return rows
    finally:
        con.close()


def _cache_file() -> Path:
    return CACHE_DIR / 'stations_hourly_index.json.gz'


def ensure_full(background: bool = True) -> str:
    """Load or download the full station index. Never raises; returns the status."""
    with _LOCK:
        if _STATE['full'] is not None:
            return 'ready'
        stale = False
        if CACHE_DIR is not None and _cache_file().exists():
            try:
                doc = json.loads(gzip.decompress(_cache_file().read_bytes()))
                _STATE.update(full=_rows_to_list(doc['rows']), status='ready', meta=doc['meta'])
                stale = time.time() - _cache_file().stat().st_mtime > MAX_AGE_S
                if not stale:
                    return 'ready'
            except Exception:
                pass
        if _STATE['status'] == 'downloading' or CACHE_DIR is None:
            return _STATE['status']
        if not stale:
            _STATE['status'] = 'downloading'

    def run():
        tmp = None
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(suffix='.db', dir=CACHE_DIR)
            h = hashlib.sha256()
            req = urllib.request.Request(SOURCE['url'], headers={'User-Agent': 'AtlasWeatherClient/1.0'})
            with urllib.request.urlopen(req, timeout=300) as r, open(fd, 'wb') as out:
                for chunk in iter(lambda: r.read(1 << 20), b''):
                    h.update(chunk)
                    out.write(chunk)
            rows = build_rows(tmp)
            if len(rows) < 5000:
                raise ValueError(f'only {len(rows)} stations with hourly data in the download')
            meta = {'downloaded': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                    'sha256': h.hexdigest(), 'stations': len(rows)}
            _cache_file().write_bytes(gzip.compress(json.dumps({'meta': meta, 'rows': rows}, separators=(',', ':')).encode()))
            with _LOCK:
                _STATE.update(full=_rows_to_list(rows), status='ready', error=None, meta=meta)
        except Exception as exc:
            with _LOCK:
                if _STATE['full'] is None:
                    _STATE['status'] = 'failed'
                _STATE['error'] = f'{type(exc).__name__}: {str(exc)[:200]}'
        finally:
            if tmp:
                Path(tmp).unlink(missing_ok=True)
    if background:
        threading.Thread(target=run, daemon=True, name='atlas-meteostat-stations').start()
    else:
        run()
    return _STATE['status']


def table() -> tuple[list[dict], str]:
    if _STATE['full'] is None:
        ensure_full()
    if _STATE['full'] is not None:
        return _STATE['full'], 'full'
    return _subset(), 'subset'


def status() -> dict:
    t, which = table()
    return {'table': which, 'stations': len(t), 'download': _STATE['status'], 'error': _STATE['error'],
            'meta': _STATE['meta'], 'source': SOURCE}


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance (haversine, mean Earth radius 6371 km)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(min(1.0, a)))


def nearest(lat: float, lon: float, elevation_m: float | None, day: str, k: int = 3, max_km: float = 50.0,
            max_dz_m: float = 300.0) -> list[dict]:
    """Up to k stations within max_km whose hourly record has not ended before `day` (YYYY-MM-DD), nearest first.

    The inventory's first day is not used: it only covers Meteostat's current processing run (Heathrow shows 2026
    although its yearly files go back decades); a missing hour is handled by trying the next station.

    Stations more than max_dz_m higher or lower than the place are left out (temperature falls about 6.5 C per km of
    height, so 300 m is about 2 C)."""
    t, _ = table()
    dlat = max_km / 111.0
    hits = []
    for s in t:
        if abs(s['lat'] - lat) > dlat:
            continue
        if s['hourly_end'] and day > s['hourly_end']:
            continue
        d = distance_km(lat, lon, s['lat'], s['lon'])
        if d > max_km:
            continue
        if elevation_m is not None and s['elevation_m'] is not None and abs(s['elevation_m'] - elevation_m) > max_dz_m:
            continue
        hits.append((d, s))
    hits.sort(key=lambda h: h[0])
    return [{**s, 'distance_km': round(d, 1)} for d, s in hits[:k]]
