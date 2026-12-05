"""Public-dataset connectors for P01 (spec section 18).

Each connector is reached from a dataset link (landing page, file URL or DOI) and, where needed, a dataset
ID and version. It resolves the dataset's real manifest (SHA256SUMS.txt, the Zenodo record API or the
CDC file list in this module), verifies published checksums, caches the original files under the data
directory, lists the records the manifest really contains, and converts one record into the input format
of one P01 part. Nothing is redistributed with the app: files are fetched only when a person imports.

Licence status is recorded per dataset. `research_only` datasets need an explicit acknowledgement for each
import and are off until then.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import threading
import zipfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

from . import physionet

MAX_FILE_BYTES = 64 * 1024 * 1024
TIMEOUT_S = 120.0
ALLOWED_HOSTS = {'physionet.org', 'physionet-open.s3.amazonaws.com', 'zenodo.org', 'wwwn.cdc.gov'}
CACHE_ROOT: Path | None = None          # set by api.install()
_LOCK = threading.Lock()
_INDEX_LOCK = threading.Lock()    # one index build at a time (series imports run in parallel)


class DatasetError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------ network + cache
def _fetch(url: str) -> bytes:
    """GET with redirects followed only inside the allowlist (PhysioNet serves open files from S3)."""
    import httpx
    for _ in range(4):
        host = urlparse(url).hostname or ''
        if urlparse(url).scheme != 'https' or host not in ALLOWED_HOSTS:
            raise DatasetError(f'Refusing to fetch from {host or "an unknown host"}: not on the dataset allowlist.', 400)
        try:
            with httpx.Client(timeout=httpx.Timeout(TIMEOUT_S, connect=20.0), follow_redirects=False,
                              headers={'User-Agent': 'Atlas-Dataset-Connector'}) as client:
                with client.stream('GET', url) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get('location'):
                        url = urljoin(url, r.headers['location'])
                        continue
                    if r.status_code == 404:
                        raise DatasetError('The dataset host has no such file.', 404)
                    if r.status_code >= 400:
                        raise DatasetError(f'The dataset host returned HTTP {r.status_code}.', 502)
                    buf = bytearray()
                    for chunk in r.iter_bytes():
                        buf += chunk
                        if len(buf) > MAX_FILE_BYTES:
                            raise DatasetError('File is larger than the connector limit (64 MB).', 413)
                    return bytes(buf)
        except DatasetError:
            raise
        except Exception as exc:
            raise DatasetError(f'Could not reach the dataset host ({type(exc).__name__}).', 502) from exc
    raise DatasetError('Too many redirects.', 502)


fetch = _fetch   # replaced in tests with captured manifests


def _cache_dir(ds_id: str, version: str) -> Path:
    if CACHE_ROOT is None:
        raise DatasetError('Dataset cache is not configured.', 500)
    p = (CACHE_ROOT / ds_id / version)
    p.mkdir(parents=True, exist_ok=True)
    return p


def cached(ds_id: str, version: str, name: str, url: str, algo: str | None = None, expected: str | None = None) -> tuple[Path, str]:
    """Download once, verify the published checksum (if any), keep the bytes. Returns (path, sha256)."""
    folder = _cache_dir(ds_id, version)
    path, stamp = folder / name, folder / f'{name}.sha256'
    with _LOCK:
        if path.is_file() and stamp.is_file():
            return path, stamp.read_text().strip()
        data = fetch(url)
        if algo and expected:
            got = hashlib.new(algo, data).hexdigest()
            if got != expected:
                raise DatasetError(f'{name} failed its published {algo.upper()} check.', 422)
        sha = hashlib.sha256(data).hexdigest()
        tmp = folder / f'.{name}.part'
        tmp.write_bytes(data)
        tmp.replace(path)
        stamp.write_text(sha)
        return path, sha


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _g(v):
    """Compact number formatting for converted CSVs (no invented precision)."""
    return f'{v:g}' if isinstance(v, float) else str(v)


# ------------------------------------------------------------------ dataset definitions
class Dataset:
    id = title = version = host = ''
    landing_url = files_url = license = license_url = terms = ''
    research_only = False
    parts: tuple[str, ...] = ()
    link_patterns: tuple[str, ...] = ()
    checksum_note = ''
    record_note = ''
    athlete_note = ''
    protocols: dict[str, str] = {}      # shelf protocol a series import uses for each part
    series_note = ''                    # how repeated sessions of one person are ordered (empty: no repeats)

    def describe(self) -> dict:
        return {'id': self.id, 'title': self.title, 'version': self.version, 'host': self.host,
                'landing_url': self.landing_url, 'files_url': self.files_url, 'license': self.license,
                'license_url': self.license_url, 'terms': self.terms, 'research_only': self.research_only,
                'parts': list(self.parts), 'checksum_note': self.checksum_note, 'record_note': self.record_note,
                'athlete_note': self.athlete_note, 'inputs': self.inputs(), 'series_note': self.series_note,
                'protocols': dict(self.protocols)}

    def inputs(self) -> dict:
        return {}

    def records(self, part: str) -> list[dict]:
        raise NotImplementedError

    def participants(self, part: str) -> list[dict]:
        """People with more than one session in this part, most sessions first. Needs records with `participant`
        and `order` (chronological where the source releases it). Empty when the source has no repeats."""
        if not self.series_note:
            return []
        per: dict[str, list[dict]] = {}
        for r in self.records(part):
            if r.get('participant') is not None:
                per.setdefault(str(r['participant']), []).append(r)
        out = [{'participant': p, 'sessions': len(rs), 'label': f'{p} · {len(rs)} sessions'}
               for p, rs in per.items() if len(rs) >= 2]
        return sorted(out, key=lambda x: (-x['sessions'], x['participant']))

    def series(self, part: str, participant: str) -> list[dict]:
        """One person's sessions in order, earliest first: all but the last go to Baseline, the last to Testing."""
        rs = [r for r in self.records(part) if str(r.get('participant')) == str(participant)]
        if not self.series_note or len(rs) < 2:
            raise DatasetError('This participant has fewer than two sessions in this dataset.', 422)
        return sorted(rs, key=lambda r: r['order'])

    def convert(self, part: str, record: str) -> dict:
        """{'files': [(name, bytes)], 'provenance': {...}, 'measurement_date': str|None, 'summary': {...}}"""
        raise NotImplementedError

    def _prov(self, record, part, sources, extra=None):
        return {'provider': f'dataset:{self.id}', 'provider_name': self.title, 'dataset': self.id, 'version': self.version,
                'record': record, 'part': part, 'dataset_url': self.landing_url, 'license': self.license,
                'license_url': self.license_url, 'terms': self.terms, 'research_only': self.research_only,
                'checksum_note': self.checksum_note, 'files': sources, **(extra or {})}


class Nsr2db(Dataset):
    id, title, version, host = 'physionet-nsr2db', 'PhysioNet: Normal Sinus Rhythm RR Interval Database', '1.0.0', 'physionet.org'
    landing_url = 'https://physionet.org/content/nsr2db/1.0.0/'
    files_url = 'https://physionet.org/files/nsr2db/1.0.0/'
    license = 'Open Data Commons Attribution License v1.0'
    license_url = 'https://physionet.org/content/nsr2db/view-license/1.0.0/'
    terms = 'Open access. Attribute the dataset and PhysioNet when results are shared.'
    parts = ('hrv',)
    link_patterns = (r'physionet\.org/(content|files)/nsr2db(/1\.0\.0)?', )
    checksum_note = 'Every file is checked against the dataset\'s SHA256SUMS.txt.'
    record_note = '54 long-term (about 24 h) beat-annotation records of adults in normal sinus rhythm (not athletes).'
    athlete_note = 'One record is one person; records are not repeated sessions of the same person.'

    def inputs(self):
        return {'hrv': 'WFDB header (.hea) + beat annotations (.ecg), 128 Hz annotation clock'}

    def records(self, part):
        return [{'id': r, 'label': r} for r in physionet.records('nsr2db')['records']]

    def convert(self, part, record):
        got = physionet.download_record('nsr2db', record)
        prov = self._prov(record, part, got['provenance']['files'])
        return {'files': [(f['name'], f['data']) for f in got['files']], 'provenance': prov,
                'measurement_date': got['header'].get('base_date'), 'summary': {'files': [f['name'] for f in got['files']]}}


class TreadmillCpet(Dataset):
    id, version, host = 'physionet-treadmill-cpet', '1.0.1', 'physionet.org'
    title = 'PhysioNet: Treadmill Maximal Exercise Tests from the Exercise Physiology and Human Performance Lab of the University of Malaga'
    landing_url = 'https://physionet.org/content/treadmill-exercise-cardioresp/1.0.1/'
    files_url = 'https://physionet.org/files/treadmill-exercise-cardioresp/1.0.1/'
    license = 'PhysioNet Contributor Review Health Data License 1.5.0'
    license_url = 'https://physionet.org/content/treadmill-exercise-cardioresp/view-license/1.0.1/'
    terms = ('Open access, but the licence allows scientific research use only and forbids sharing the data with '
             'anyone. The Atlas never ships these files; you fetch them yourself, on this server, after acknowledging '
             'the licence. Do not share reports made from them outside your research team.')
    research_only = True
    parts = ('vo2max', 'cardio_response')
    link_patterns = (r'physionet\.org/(content|files)/treadmill-exercise-cardioresp(/1\.0\.1)?',)
    checksum_note = 'subject-info.csv and test_measure.csv are checked against the dataset\'s SHA256SUMS.txt.'
    record_note = ('992 treadmill graded tests to exhaustion from 857 participants (ages 10-63), breath by breath. '
                   'Test IDs are participant_test (for example 492_31); 16 participants have 3 or more tests. '
                   'Test dates are not released.')
    athlete_note = 'Repeated tests of one participant share the participant ID: import them into one athlete.'
    series_note = ('Test dates are not released; tests are ordered by the test number in the test ID (492_1 before '
                   '492_2), which the dataset describes as the participant\'s first, second, ... test.')
    protocols = {'vo2max': 'treadmill_graded_to_exhaustion', 'cardio_response': 'treadmill_graded_to_exhaustion'}
    NAME = 'treadmill-exercise-cardioresp'

    def inputs(self):
        return {'vo2max': 'test_measure.csv: time (s), Speed (km/h), HR (bpm), VO2 and VCO2 (mL/min), per breath; '
                          'subject-info.csv: Weight (kg)',
                'cardio_response': 'test_measure.csv: time (s), Speed (km/h), HR (bpm); recovery is walking at 5 km/h'}

    def _url(self, name):
        return f'https://physionet.org/files/{self.NAME}/{self.version}/{name}'

    def _files(self):
        sums = {}
        for line in fetch(self._url('SHA256SUMS.txt')).decode('utf-8', 'replace').splitlines():
            parts = line.split()
            if len(parts) == 2 and re.fullmatch(r'[0-9a-f]{64}', parts[0]):
                sums[parts[1].lstrip('*')] = parts[0]
        out = {}
        for name in ('subject-info.csv', 'test_measure.csv'):
            if name not in sums:
                raise DatasetError(f'{name} is not listed in SHA256SUMS.txt.', 422)
            out[name] = cached(self.id, self.version, name, self._url(name), 'sha256', sums[name])
        return out

    def _index(self):
        files = self._files()
        folder = _cache_dir(self.id, self.version)
        idx_path = folder / 'index.json'
        if idx_path.is_file():
            return files, json.loads(idx_path.read_text())
        subjects = {}
        with open(files['subject-info.csv'][0], newline='', encoding='utf-8-sig') as fh:
            for r in csv.DictReader(fh):
                subjects[r['ID_test']] = {'participant': r['ID'], 'age': _num(r['Age']), 'weight_kg': _num(r['Weight']),
                                          'height_cm': _num(r['Height']), 'sex': {'1': 'female', '0': 'male'}.get(r['Sex'].strip(), 'not given')}
        counts = {}
        with open(files['test_measure.csv'][0], newline='', encoding='utf-8-sig') as fh:
            for r in csv.DictReader(fh):
                c = counts.setdefault(r['ID_test'], {'rows': 0, 'vo2': 0})
                c['rows'] += 1
                c['vo2'] += _num(r['VO2']) is not None
        tests = {}
        for tid, s in subjects.items():
            tests[tid] = {**s, **counts.get(tid, {'rows': 0, 'vo2': 0})}
        idx_path.write_text(json.dumps(tests))
        return files, tests

    def records(self, part):
        _, tests = self._index()
        per = {}
        for tid, t in tests.items():
            per.setdefault(t['participant'], []).append(tid)
        def key(tid):
            p, n = tid.split('_')
            return (-len(per[p]), int(p), int(n))
        out = []
        for tid in sorted(tests, key=key):
            t = tests[tid]
            if part == 'vo2max' and t['vo2'] == 0:
                continue
            out.append({'id': tid, 'participant': t['participant'], 'tests_of_participant': len(per[t['participant']]),
                        'order': int(tid.split('_')[1]),
                        'label': f'{tid} · participant {t["participant"]} ({len(per[t["participant"]])} test(s)) · '
                                 f'{t["sex"]}, {_g(t["age"])} y, {_g(t["weight_kg"])} kg'})
        return out

    def _rows(self, tid):
        files, tests = self._index()
        if tid not in tests:
            raise DatasetError('Test ID is not listed in subject-info.csv.', 404)
        rows = []
        with open(files['test_measure.csv'][0], newline='', encoding='utf-8-sig') as fh:
            for r in csv.DictReader(fh):
                if r['ID_test'] == tid:
                    rows.append({'t': _num(r['time']), 'speed': _num(r['Speed']), 'hr': _num(r['HR']),
                                 'vo2': _num(r['VO2']), 'vco2': _num(r['VCO2'])})
        return files, tests[tid], rows

    @staticmethod
    def phases(rows):
        """Phase rule (documented in each converted file): leading samples at speed 0 = rest; then samples at the
        first walking speed = warm-up; exercise runs to the last sample at the test's highest speed; after that =
        recovery (walking at 5 km/h per the dataset description)."""
        n = len(rows)
        i = 0
        while i < n and (rows[i]['speed'] or 0) == 0:
            i += 1
        rest_end = i
        walk = rows[i]['speed'] if i < n else None
        while i < n and rows[i]['speed'] == walk:
            i += 1
        warm_end = i
        top = max(r['speed'] for r in rows if r['speed'] is not None)
        last_top = max(k for k, r in enumerate(rows) if r['speed'] == top)
        out = []
        for k in range(n):
            out.append('rest' if k < rest_end else 'warmup' if k < warm_end else 'exercise' if k <= last_top else 'recovery')
        return out

    def convert(self, part, record):
        if not re.fullmatch(r'\d{1,5}_\d{1,4}', record or ''):
            raise DatasetError('Test ID must look like 492_31.', 400)
        files, info, rows = self._rows(record)
        rows = [r for r in rows if r['t'] is not None and r['speed'] is not None]
        if len(rows) < 20:
            raise DatasetError('This test has too few samples.', 422)
        ph = self.phases(rows)
        dedup, last_t, dropped = [], None, 0
        for r, p in zip(rows, ph):
            if last_t is not None and r['t'] <= last_t:
                dropped += 1
                continue
            dedup.append((r, p))
            last_t = r['t']
        head = [f'# source: {self.title}', f'# dataset: {self.NAME} {self.version} ({self.landing_url})',
                f'# licence: {self.license}; research use only, do not share', f'# test_id: {record}',
                f'# participant_id: {info["participant"]}', '# test_date_note: not released by the dataset',
                '# phase_rule: speed 0 at start = rest; first walking speed = warmup; exercise to the last sample at '
                'the highest speed; afterwards = recovery (walking at 5 km/h)',
                f'# rows_dropped_repeated_time: {dropped}']
        sources = [{'name': n, 'sha256': files[n][1], 'url': self._url(n)} for n in ('subject-info.csv', 'test_measure.csv')]
        if part == 'vo2max':
            lines = head + [f'# body_mass_kg: {_g(info["weight_kg"])}', '# protocol: treadmill_graded_to_exhaustion',
                            '# method: breath_by_breath_cpet (dataset)', 'time_s,phase,vo2_ml_min,vco2_ml_min,hr_bpm,speed_kmh']
            kept = 0
            for r, p in dedup:
                if r['vo2'] is None:
                    continue
                lines.append(','.join([_g(r['t']), p, _g(r['vo2']), _g(r['vco2']) if r['vco2'] is not None else '',
                                       _g(r['hr']) if r['hr'] is not None else '', _g(r['speed'])]))
                kept += 1
            if kept < 20:
                raise DatasetError('This test has no usable VO2 samples.', 422)
            name = f'treadmill_cpet_{record}.csv'
        elif part == 'cardio_response':
            lines = head + ['# protocol: treadmill_graded_to_exhaustion', '# recovery_posture: active (walking at 5 km/h)',
                            'time_s,hr_bpm,phase,speed_kmh']
            for r, p in dedup:
                if r['hr'] is None or not 25 <= r['hr'] <= 240:
                    continue
                lines.append(f'{_g(r["t"])},{_g(r["hr"])},{p},{_g(r["speed"])}')
            name = f'treadmill_hr_{record}.csv'
        else:
            raise DatasetError('This dataset does not feed that part.', 422)
        prov = self._prov(record, part, sources, {'participant': info['participant']})
        return {'files': [(name, ('\n'.join(lines) + '\n').encode())], 'provenance': prov, 'measurement_date': None,
                'summary': {'participant': info['participant'], 'samples': len(dedup), 'rows_dropped_repeated_time': dropped}}


class TrinityGxt(Dataset):
    id, version, host = 'zenodo-10841412', 'v2', 'zenodo.org'
    title = 'Zenodo: Graded Incremental Test Data (Cycling, Running, Kayaking, Rowing), Trinity College Dublin'
    landing_url = 'https://zenodo.org/records/10841412'
    files_url = 'https://zenodo.org/api/records/10841412'
    license = 'Creative Commons Attribution 4.0 International (CC BY 4.0)'
    license_url = 'https://creativecommons.org/licenses/by/4.0/'
    terms = ('CC BY 4.0: credit the Human Performance Laboratory, Trinity College Dublin (doi:10.5281/zenodo.10841412). '
             'The authors describe it as a research and educational resource.')
    parts = ('lactate',)
    link_patterns = (r'zenodo\.org/(records|record|api/records)/10841412', r'10\.5281/zenodo\.10841412')
    checksum_note = 'data_v2.zip is checked against the MD5 published in the Zenodo record API.'
    record_note = ('835 graded incremental tests (cycling, running, rowing, kayaking): per stage power or speed, HR, '
                   'VO2 and blood lactate (YSI 1500 Sport). Names are removed, so tests cannot be linked to one person.')
    athlete_note = 'Each test file is a separate, anonymous athlete; run it as a single dataset.'
    RECORD = '10841412'

    def inputs(self):
        return {'lactate': 'A*.xlsx: Sheet1 sport, test date, body data; Sheet2 stages: Actual Power (W, or km/h for '
                           'running), HR (bpm), VO2 (mL/kg/min), Bla (mmol/L); Sheet3 the lab\'s own derived indices'}

    def _zip(self):
        rec = json.loads(fetch(f'https://zenodo.org/api/records/{self.RECORD}'))
        f = next((x for x in rec.get('files', []) if x.get('key') == 'data_v2.zip'), None)
        if not f or not str(f.get('checksum', '')).startswith('md5:'):
            raise DatasetError('The Zenodo record does not list data_v2.zip with an MD5 checksum.', 422)
        path, sha = cached(self.id, self.version, 'data_v2.zip', f['links']['self'], 'md5', f['checksum'][4:])
        return path, sha, f

    def _book(self, zf, name):
        import openpyxl
        return openpyxl.load_workbook(io.BytesIO(zf.read(name)), data_only=True, read_only=True)

    def records(self, part):
        path, _, _ = self._zip()
        with zipfile.ZipFile(path) as zf:
            wb = self._book(zf, 'data/Data_Summary.xlsx')
            ws = wb.worksheets[0]
            rows = list(ws.iter_rows(values_only=True))
        head = [str(h).strip() if h is not None else '' for h in rows[0]]
        col = {h: i for i, h in enumerate(head)}
        out = []
        for r in rows[1:]:
            f = r[col['file']]
            if not f or not re.fullmatch(r'A\d{1,5}\.xlsx', str(f)):
                continue
            date = r[col['test_date']]
            out.append({'id': str(f)[:-5], 'sport': str(r[col['sport']] or '').strip(),
                        'label': f'{str(f)[:-5]} · {str(r[col["sport"]] or "").strip()} · {str(r[col["gender"]] or "").strip()} · '
                                 f'{date.date().isoformat() if hasattr(date, "date") else "date not given"}'})
        return sorted(out, key=lambda x: int(x['id'][1:]))

    def convert(self, part, record):
        if part != 'lactate':
            raise DatasetError('This dataset feeds the lactate part.', 422)
        if not re.fullmatch(r'A\d{1,5}', record or ''):
            raise DatasetError('Test file must look like A537.', 400)
        path, sha, f = self._zip()
        with zipfile.ZipFile(path) as zf:
            name = f'data/{record}.xlsx'
            if name not in zf.namelist():
                raise DatasetError('This test file is not in data_v2.zip.', 404)
            raw = zf.read(name)
            wb = self._book(zf, name)
            s1 = {str(r[0]).strip().rstrip(':').lower(): r[1] for r in wb.worksheets[0].iter_rows(values_only=True) if r and r[0]}
            stages = list(wb.worksheets[1].iter_rows(values_only=True))
            derived = {str(r[0]).strip(): r[1] for r in wb.worksheets[2].iter_rows(values_only=True) if r and r[0]} if len(wb.worksheets) > 2 else {}
        sport = str(s1.get('test') or s1.get('event') or '').strip().lower()
        unit_col = 'speed_kmh' if sport == 'running' else 'workload_w'
        date = s1.get('test date')
        date = date.date().isoformat() if hasattr(date, 'date') else None
        head = [str(h).strip().lower() if h is not None else '' for h in stages[0]]
        ip, ih, il = head.index('actual power'), head.index('hr'), head.index('bla')
        lines = [f'# source: {self.title}', f'# dataset: zenodo record {self.RECORD} {self.version} (doi:10.5281/zenodo.10841412)',
                 f'# licence: {self.license}', f'# test_id: {record}', f'# sport: {sport or "not given"}',
                 f'# protocol: trinity_gxt_{sport or "unknown"}_3min_stages']
        if date:
            lines.append(f'# test_date: {date}')
        for k, label in (('Load @ 2mmol', 'published_load_at_2mmol'), ('Load @ Tlac', 'published_load_at_tlac_segmented_regression')):
            if _num(derived.get(k)) is not None:
                lines.append(f'# {label}: {_g(float(derived[k]))}')
        lines.append(f'stage,{unit_col},lactate_mmol_l,hr_bpm')
        n, skipped = 0, 0
        for r in stages[1:]:
            p, hr, la = _num(r[ip]) if ip < len(r) else None, _num(r[ih]) if ih < len(r) else None, _num(r[il]) if il < len(r) else None
            if p is None or la is None:
                skipped += 1
                continue
            lines.append(f'{n},{_g(p)},{_g(la)},{_g(hr) if hr is not None else ""}')
            n += 1
        if skipped:
            lines.insert(-n - 1, f'# stages_skipped_missing_values: {skipped}')
        prov = self._prov(record, part, [{'name': 'data_v2.zip', 'sha256': sha, 'md5': f['checksum'][4:], 'url': f['links']['self'],
                                          'member': f'data/{record}.xlsx', 'member_sha256': hashlib.sha256(raw).hexdigest()}],
                          {'published_indices': {k: derived.get(k) for k in ('Load @ 2mmol', 'Load @ Tlac', 'Bla @ Tlac')}})
        return {'files': [(f'trinity_{record}_lactate.csv', ('\n'.join(lines) + '\n').encode())], 'provenance': prov,
                'measurement_date': date, 'summary': {'sport': sport, 'stages': n, 'stages_skipped': skipped,
                                                      'published_load_at_2mmol': derived.get('Load @ 2mmol')}}


class Nhanes1718(Dataset):
    id, version, host = 'cdc-nhanes-2017-2018', '2017-2018 (cycle J)', 'wwwn.cdc.gov'
    title = 'CDC NHANES 2017-2018 laboratory data'
    landing_url = 'https://wwwn.cdc.gov/nchs/nhanes/continuousnhanes/default.aspx?BeginYear=2017'
    files_url = 'https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2017/DataFiles/'
    license = 'Public domain (U.S. government work); cite NCHS'
    license_url = 'https://www.cdc.gov/nchs/data_access/restrictions.htm'
    terms = ('Public-use file. NCHS data-use restrictions apply: use for statistical analysis only and never try '
             'to identify a participant.')
    parts = ('biomarkers',)
    link_patterns = (r'wwwn\.cdc\.gov/nchs/nhanes', r'wwwn\.cdc\.gov/Nchs/Data/Nhanes/Public/2017')
    checksum_note = ('CDC publishes no checksums for these files: the SHA-256 of each downloaded file is recorded '
                     'in the provenance instead.')
    record_note = ('General-population survey (not athletes), one blood draw per participant (SEQN); exam dates are '
                   'not released. CDC gives no clinical reference ranges, so none are shown.')
    athlete_note = 'One SEQN is one person with one sample; run it as a single dataset.'
    # file, variable, marker, unit, method (from the CDC documentation page of each file), comment-code variable
    MARKERS = [
        ('FERTIN_J', 'LBXFER', 'Ferritin', 'ng/mL', 'Roche Cobas e601 sandwich immunoassay', None),
        ('HSCRP_J', 'LBXHSCRP', 'hs-CRP', 'mg/L', 'immunoturbidimetric', 'LBDHRPLC'),
        ('CBC_J', 'LBXHGB', 'Haemoglobin', 'g/dL', 'Beckman Coulter DxH 800 photometry', None),
        ('VID_J', 'LBXVIDMS', '25-OH vitamin D (D2+D3)', 'nmol/L', 'HPLC-MS/MS (CDC)', 'LBDVIDLC'),
        ('BIOPRO_J', 'LBXSCK', 'Creatine kinase', 'IU/L', 'Roche Cobas 6000 (c501)', None),
    ]

    def inputs(self):
        return {'biomarkers': '; '.join(f'{f}.xpt {v} = {m} ({u}, {meth})' for f, v, m, u, meth, _ in self.MARKERS)}

    def _tables(self):
        import pandas as pd
        out, sources = {}, []
        for f in sorted({m[0] for m in self.MARKERS}):
            url = f'{self.files_url}{f}.xpt'
            path, sha = cached(self.id, 'cycle_J', f'{f}.xpt', url)
            if not path.read_bytes()[:6] == b'HEADER':
                path.unlink(missing_ok=True)
                raise DatasetError(f'{f}.xpt is not a SAS transport file (the CDC address may have changed).', 502)
            out[f] = pd.read_sas(path, format='xport').set_index('SEQN')
            sources.append({'name': f'{f}.xpt', 'sha256': sha, 'url': url})
        return out, sources

    def records(self, part):
        tables, _ = self._tables()
        have = None
        for f, v, *_ in self.MARKERS:
            ids = set(tables[f][v].dropna().index.astype(int))
            have = ids if have is None else have & ids
        return [{'id': str(s), 'label': f'SEQN {s} (all {len(self.MARKERS)} markers)'} for s in sorted(have)]

    def convert(self, part, record):
        if part != 'biomarkers':
            raise DatasetError('This dataset feeds the biomarkers part.', 422)
        if not re.fullmatch(r'\d{5,6}', record or ''):
            raise DatasetError('SEQN must be a 5 or 6 digit number.', 400)
        tables, sources = self._tables()
        seqn = float(record)
        lines = [f'# source: {self.title}', f'# dataset: NHANES {self.version}', f'# licence: {self.license}',
                 f'# participant_seqn: {record}', '# date_not_released: NHANES releases no exam dates (2017-2018 cycle)',
                 '# reference_range_note: CDC gives no clinical reference ranges',
                 'date,marker,value,unit,method,reference_low,reference_high,lab,fasting']
        found = 0
        for f, v, marker, unit, method, lc in self.MARKERS:
            t = tables[f]
            val = _num(t.at[seqn, v]) if seqn in t.index else None
            if val is None:
                continue
            text = _g(val)
            if lc and lc in t.columns and _num(t.at[seqn, lc]) == 1:
                text = f'<{round(val * math.sqrt(2), 3):g}'   # below LOD: CDC stores LOD/sqrt(2)
            lines.append(f',{marker},{text},{unit},{method},,,NHANES MEC laboratory,')
            found += 1
        if not found:
            raise DatasetError('This SEQN has none of the connected markers.', 404)
        prov = self._prov(record, part, sources)
        return {'files': [(f'nhanes_{record}_labs.csv', ('\n'.join(lines) + '\n').encode())], 'provenance': prov,
                'measurement_date': None, 'summary': {'markers': found}}


class ZenodoMeditationHrv(Dataset):
    """Kauzlaricova et al., Physiological Signal Dataset on Meditation-Induced Relaxation (Zenodo 21490601).

    14 adults, up to 60 sessions each over about 30 days, Polar H10 chest strap RR intervals. Every session starts
    with a pre-meditation baseline before the participant (home) or supervisor (lab) marks "Start of the meditation".
    The connector uses only that pre-meditation part: the last PRE_S seconds of RR intervals before the marker,
    the same length for every session so sessions are comparable. Sessions with a shorter pre-meditation part
    are not listed."""
    id, version, host = 'zenodo-21490601', '1.0.0', 'zenodo.org'
    title = 'Zenodo: Physiological Signal Dataset on Meditation-Induced Relaxation (Polar H10 RR, repeated sessions)'
    landing_url = 'https://zenodo.org/records/21490601'
    files_url = 'https://zenodo.org/api/records/21490601'
    license = 'Creative Commons Attribution 4.0 International (CC BY 4.0)'
    license_url = 'https://creativecommons.org/licenses/by/4.0/'
    terms = ('CC BY 4.0: credit Kauzlaricova et al., Physiological Signal Dataset on Meditation-Induced Relaxation, '
             'Zenodo, doi:10.5281/zenodo.21490601.')
    parts = ('hrv',)
    link_patterns = (r'zenodo\.org/(records|record|api/records)/21490601', r'10\.5281/zenodo\.21490601')
    checksum_note = 'Measurement_data.zip is checked against the MD5 published in the Zenodo record API.'
    PRE_S = 240.0
    record_note = ('14 young adults (20-25 y, not athletes), up to about 60 sessions each over about 30 days, lab and '
                   'home. Polar H10 chest-strap RR intervals. Only the seated pre-meditation baseline is used: the last '
                   f'{PRE_S:g} s before the "Start of the meditation" marker. Sessions with a shorter baseline are not listed.')
    athlete_note = ('Sessions of one participant share the participant ID (S01-S14): import them into one athlete; '
                    'earlier sessions go to Baseline and the latest to Testing.')
    series_note = ('Calendar dates are de-identified, but session timestamps keep their order and spacing: sessions are '
                   'ordered by session timestamp and labelled with the day since the participant\'s first session.')
    protocols = {'hrv': 'seated_rest_pre_meditation'}
    RECORD = '21490601'

    def inputs(self):
        return {'hrv': 'Measurement_data.zip: one JSON per participant; per session a data array of {type: RR, time ms, '
                       'value RR ms} (Polar H10) and questionnaire entries with the meditation start/end markers'}

    def _zip(self):
        rec = json.loads(fetch(f'https://zenodo.org/api/records/{self.RECORD}'))
        f = next((x for x in rec.get('files', []) if x.get('key') == 'Measurement_data.zip'), None)
        if not f or not str(f.get('checksum', '')).startswith('md5:'):
            raise DatasetError('The Zenodo record does not list Measurement_data.zip with an MD5 checksum.', 422)
        path, sha = cached(self.id, self.version, 'Measurement_data.zip', f['links']['self'], 'md5', f['checksum'][4:])
        return path, sha, f

    @staticmethod
    def iter_measurements(text: str):
        """Decode the "measurements" array one session at a time (files are up to about 110 MB of JSON; a full
        json.loads would need several times that in memory)."""
        dec = json.JSONDecoder()
        m = re.search(r'"measurements"\s*:\s*\[', text)
        if not m:
            raise DatasetError('A participant file has no "measurements" array (the dataset layout changed?).', 422)
        i, n = m.end(), len(text)
        while True:
            while i < n and text[i] in ' \t\r\n,':
                i += 1
            if i >= n:
                raise DatasetError('A participant file ends inside the "measurements" array.', 422)
            if text[i] == ']':
                return
            obj, i = dec.raw_decode(text, i)
            yield obj

    @classmethod
    def sessions_of(cls, subject: str, doc: dict) -> tuple[list[dict], int]:
        """Usable sessions of one participant file, in timestamp order, and how many were skipped."""
        out, skipped = [], 0
        for m in doc.get('measurements', []):
            marks = [int(q['time']) for q in m.get('questionnaires', []) if str(q.get('answer', '')).strip() == 'Start of the meditation']
            data = m.get('data') or []
            rr = [(int(x['time']), _num(x['value'])) for x in data if x.get('type') == 'RR']
            rr = [(t, v) for t, v in rr if v is not None and v > 0]
            if not marks or not rr:
                skipped += 1
                continue
            t0 = min(int(x['time']) for x in data)               # first sample of the recording = session start
            pre_ms = marks[0] - int(m['time'])
            pre = [v for t, v in rr if t - t0 < pre_ms]
            keep, total = [], 0.0
            for v in reversed(pre):                                # last PRE_S seconds before the marker
                keep.append(v)
                total += v / 1000.0
                if total >= cls.PRE_S:
                    break
            if total < cls.PRE_S:
                skipped += 1
                continue
            room = m.get('room')
            out.append({'ts': int(m['time']), 'mid': str(m['id']), 'rr': [round(v) for v in reversed(keep)],
                        'pre_s': round(pre_ms / 1000.0), 'room': room if isinstance(room, str) and room else 'not recorded'})
        out.sort(key=lambda x: x['ts'])
        return out, skipped

    def _index(self):
        path, sha, f = self._zip()
        idx_path = _cache_dir(self.id, self.version) / 'index.json'
        with _INDEX_LOCK:
            if idx_path.is_file():
                return path, sha, f, json.loads(idx_path.read_text())
            index = {}
            with zipfile.ZipFile(path) as zf:
                for name in sorted(zf.namelist()):
                    m = re.fullmatch(r'Measurement_data/subject_(\d{2})_measurements\.json', name)
                    if not m:
                        continue
                    subject = f'S{m.group(1)}'
                    text = zf.read(name).decode('utf-8')
                    sess, skipped = self.sessions_of(subject, {'measurements': self.iter_measurements(text)})
                    del text
                    first = sess[0]['ts'] if sess else 0
                    for k, x in enumerate(sess, 1):
                        index[f'{subject}-{x["mid"]}'] = {'participant': subject, 'order': k, 'of': len(sess), 'member': name,
                                                          'day': (x['ts'] - first) // 86_400_000, 'room': x['room'],
                                                          'pre_s': x['pre_s'], 'rr': x['rr'], 'skipped_in_file': skipped}
            idx_path.write_text(json.dumps(index))
            return path, sha, f, index

    def records(self, part):
        *_, index = self._index()
        return [{'id': rid, 'participant': r['participant'], 'order': r['order'],
                 'label': f'{rid} · participant {r["participant"]} · session {r["order"]} of {r["of"]} · day {r["day"]} · {r["room"]}'}
                for rid, r in sorted(index.items(), key=lambda kv: (kv[1]['participant'], kv[1]['order']))]

    def convert(self, part, record):
        if part != 'hrv':
            raise DatasetError('This dataset feeds the HRV part.', 422)
        if not re.fullmatch(r'S\d{2}-\d{1,6}', record or ''):
            raise DatasetError('Session ID must look like S02-185 (participant-measurement).', 400)
        path, sha, f, index = self._index()
        r = index.get(record)
        if r is None:
            raise DatasetError('This session is not in the dataset, or its pre-meditation baseline is shorter than '
                               f'{self.PRE_S:g} s.', 404)
        lines = [f'# source: {self.title}', f'# dataset: zenodo record {self.RECORD} {self.version} (doi:10.5281/zenodo.{self.RECORD})',
                 f'# licence: {self.license}', f'# participant_id: {r["participant"]}', f'# session_id: {record}',
                 f'# session_order: {r["order"]} of {r["of"]} (by session timestamp)',
                 f'# day_since_first_session: {r["day"]} (calendar dates are de-identified by the dataset)',
                 f'# location: {r["room"]}', '# device: Polar H10 chest strap',
                 f'# segment: last {self.PRE_S:g} s of the pre-meditation baseline ({r["pre_s"]} s long), before the '
                 '"Start of the meditation" marker', 'rr_ms'] + [str(v) for v in r['rr']]
        prov = self._prov(record, part, [{'name': 'Measurement_data.zip', 'sha256': sha, 'md5': f['checksum'][4:],
                                          'url': f['links']['self'], 'member': r['member']}],
                          {'participant': r['participant'], 'session_order': r['order'], 'day_since_first_session': r['day']})
        return {'files': [(f'meditation_{record}_pre_rr.csv', ('\n'.join(lines) + '\n').encode())], 'provenance': prov,
                'measurement_date': None, 'summary': {'participant': r['participant'], 'beats': len(r['rr']),
                                                      'session_order': r['order'], 'day': r['day']}}


class MimicIvDemo(Dataset):
    """MIMIC-IV Clinical Database Demo 2.2 (PhysioNet, ODbL): 100 hospital patients with repeated lab draws."""
    id, version, host = 'physionet-mimic-iv-demo', '2.2', 'physionet.org'
    title = 'PhysioNet: MIMIC-IV Clinical Database Demo (hospital lab results, repeated draws)'
    landing_url = 'https://physionet.org/content/mimic-iv-demo/2.2/'
    files_url = 'https://physionet.org/files/mimic-iv-demo/2.2/'
    license = 'Open Data Commons Open Database License v1.0 (ODbL)'
    license_url = 'https://physionet.org/content/mimic-iv-demo/view-license/2.2/'
    terms = ('Open access under ODbL 1.0: attribute MIMIC-IV Demo (Johnson et al., PhysioNet, doi:10.13026/dp1f-ex47); '
             'a database made from it must stay under ODbL. Never try to identify a patient.')
    parts = ('biomarkers',)
    link_patterns = (r'physionet\.org/(content|files)/mimic-iv-demo(/2\.2)?',)
    checksum_note = 'labevents.csv.gz and d_labitems.csv.gz are checked against the dataset\'s SHA256SUMS.txt.'
    record_note = ('100 hospital (mostly ICU) patients, NOT athletes: lab values reflect illness and treatment. Each record is '
                   'one patient and one draw date with at least one of ferritin, CRP, creatine kinase or 25-OH vitamin D '
                   '(haemoglobin of the same day is added). The hospital lab\'s own reference ranges are kept.')
    athlete_note = ('Draws of one patient share the subject ID: import them into one athlete; earlier dates go to '
                    'Baseline and the latest to Testing.')
    series_note = ('Dates are shifted by MIMIC (consistent within a patient, so order and spacing are real, the year is not): '
                   'draws are ordered by date.')
    protocols = {'biomarkers': 'hospital_routine_draw'}
    # itemid, marker, method text (MIMIC gives the analyte and the hospital lab, not the assay)
    MARKERS = {'50924': ('Ferritin', 'BIDMC hospital lab itemid 50924'),
               '50889': ('C-reactive protein', 'BIDMC hospital lab itemid 50889 (standard CRP; not hs-CRP)'),
               '50910': ('Creatine kinase', 'BIDMC hospital lab itemid 50910'),
               '50853': ('25-OH vitamin D', 'BIDMC hospital lab itemid 50853'),
               '51222': ('Haemoglobin', 'BIDMC hospital lab haematology itemid 51222')}
    ANCHORS = {'50924', '50889', '50910', '50853'}

    def inputs(self):
        return {'biomarkers': 'hosp/labevents.csv.gz (subject_id, itemid, charttime, value, valuenum, valueuom, '
                              'ref_range_lower, ref_range_upper) + hosp/d_labitems.csv.gz; markers: '
                              + ', '.join(f'{m} ({i})' for i, (m, _) in self.MARKERS.items())}

    def _url(self, name):
        return f'{self.files_url}{name}'

    def _index(self):
        sums = {}
        for line in fetch(self._url('SHA256SUMS.txt')).decode('utf-8', 'replace').splitlines():
            parts = line.split()
            if len(parts) == 2 and re.fullmatch(r'[0-9a-f]{64}', parts[0]):
                sums[parts[1].lstrip('*')] = parts[0]
        files = {}
        for name in ('hosp/labevents.csv.gz', 'hosp/d_labitems.csv.gz'):
            if name not in sums:
                raise DatasetError(f'{name} is not listed in SHA256SUMS.txt.', 422)
            files[name] = cached(self.id, self.version, name.replace('/', '_'), self._url(name), 'sha256', sums[name])
        idx_path = _cache_dir(self.id, self.version) / 'index.json'
        with _INDEX_LOCK:
            if idx_path.is_file():
                return files, json.loads(idx_path.read_text())
            import gzip
            with gzip.open(files['hosp/d_labitems.csv.gz'][0], 'rt', newline='') as fh:
                names = {r['itemid']: r['label'] for r in csv.DictReader(fh)}
            for item, (marker, _) in self.MARKERS.items():
                if item not in names:
                    raise DatasetError(f'd_labitems no longer lists itemid {item} ({marker}).', 422)
            draws: dict[str, dict] = {}
            with gzip.open(files['hosp/labevents.csv.gz'][0], 'rt', newline='') as fh:
                for r in csv.DictReader(fh):
                    if r['itemid'] not in self.MARKERS or not re.match(r'\d{4}-\d{2}-\d{2}', r['charttime'] or ''):
                        continue
                    key = f'{r["subject_id"]}_{r["charttime"][:10]}'
                    d = draws.setdefault(key, {'subject': r['subject_id'], 'date': r['charttime'][:10], 'results': {}, 'repeats': 0})
                    res = {'time': r['charttime'], 'value': (r['value'] or '').strip(), 'valuenum': _num(r['valuenum']),
                           'unit': (r['valueuom'] or '').strip(), 'lo': _num(r['ref_range_lower']), 'hi': _num(r['ref_range_upper'])}
                    prev = d['results'].get(r['itemid'])
                    if prev is None or res['time'] < prev['time']:
                        if prev is not None:
                            d['repeats'] += 1
                        d['results'][r['itemid']] = res        # first draw of the day per marker; later ones counted
                    else:
                        d['repeats'] += 1
            index = {k: v for k, v in draws.items() if self.ANCHORS & set(v['results'])}
            per: dict[str, list[str]] = {}
            for k in sorted(index, key=lambda k: index[k]['date']):
                per.setdefault(index[k]['subject'], []).append(k)
            for subject, keys in per.items():
                for n, k in enumerate(keys, 1):
                    index[k]['order'], index[k]['of'] = n, len(keys)
            idx_path.write_text(json.dumps(index))
            return files, index

    def records(self, part):
        _, index = self._index()
        out = []
        for rid, d in sorted(index.items(), key=lambda kv: (int(kv[1]['subject']), kv[1]['date'])):
            markers = ', '.join(self.MARKERS[i][0] for i in self.MARKERS if i in d['results'])
            out.append({'id': rid, 'participant': d['subject'], 'order': d['order'],
                        'label': f'subject {d["subject"]} · draw {d["order"]} of {d["of"]} · {d["date"]} (shifted) · {markers}'})
        return out

    def convert(self, part, record):
        if part != 'biomarkers':
            raise DatasetError('This dataset feeds the biomarkers part.', 422)
        if not re.fullmatch(r'\d{8}_\d{4}-\d{2}-\d{2}', record or ''):
            raise DatasetError('Record must look like 10015860_2148-08-16 (subject_date).', 400)
        files, index = self._index()
        d = index.get(record)
        if d is None:
            raise DatasetError('No draw with a connected marker for this subject and date.', 404)
        lines = [f'# source: {self.title}', f'# dataset: mimic-iv-demo {self.version} ({self.landing_url})',
                 f'# licence: {self.license}', f'# participant_subject_id: {d["subject"]}',
                 f'# draw: {d["order"]} of {d["of"]} for this patient',
                 '# date_note: dates are shifted by MIMIC per patient; order and spacing are real, the calendar year is not',
                 '# population_note: hospital patients, not athletes',
                 f'# same_day_repeats_dropped: {d["repeats"]} (the first result of the day per marker is kept)',
                 'date,marker,value,unit,method,reference_low,reference_high,lab,fasting']
        for item, (marker, method) in self.MARKERS.items():
            r = d['results'].get(item)
            if r is None:
                continue
            text = _g(r['valuenum']) if r['valuenum'] is not None else r['value']
            if not text:
                continue
            text = text.replace(',', ' ')
            lines.append(f'{d["date"]},{marker},{text},{r["unit"]},{method},{_g(r["lo"]) if r["lo"] is not None else ""},'
                         f'{_g(r["hi"]) if r["hi"] is not None else ""},BIDMC (MIMIC-IV demo),')
        sources = [{'name': n, 'sha256': files[n][1], 'url': self._url(n)} for n in files]
        prov = self._prov(record, part, sources, {'participant': d['subject'], 'draw_order': d['order']})
        return {'files': [(f'mimic_{record}_labs.csv', ('\n'.join(lines) + '\n').encode())], 'provenance': prov,
                'measurement_date': d['date'], 'summary': {'participant': d['subject'], 'markers': len(lines) - 9,
                                                           'draw_order': d['order']}}


class AtlasSyntheticP01(Dataset):
    """Labelled synthetic athletes with repeated tests (lactate, biomarkers): no open data has repeats of one person
    for these parts. Files are generated by backend/atlas/synthetic.py and shipped in fixtures/synthetic_p01/;
    nothing is downloaded. Owner request 2026-12-05."""
    id, version, host = 'atlas-synthetic-p01', '1', 'none (shipped with Atlas)'
    title = 'Atlas synthetic athletes for P01 (SYNTHETIC, repeated tests)'
    landing_url = 'atlas-synthetic-p01'
    files_url = 'backend/atlas/fixtures/synthetic_p01/'
    license = 'Synthetic data generated by Atlas (no real person); CC0 1.0'
    license_url = 'https://creativecommons.org/publicdomain/zero/1.0/'
    terms = ('SYNTHETIC: not measurements of anyone. Use it to see how personal baselines behave with several tests; '
             'never interpret it as an athlete\'s physiology.')
    parts = ('lactate', 'biomarkers')
    link_patterns = (r'atlas-synthetic-p01',)
    checksum_note = 'Files ship with Atlas and are regenerated deterministically by backend/atlas/synthetic.py; the SHA-256 of each file is recorded.'
    record_note = ('3 synthetic lactate athletes x 5 Trinity-style step tests, and 3 synthetic athletes x 5-7 morning '
                   'fasted lab panels (ferritin, haemoglobin, CK, 25-OH vitamin D, CRP; some draws in other units).')
    athlete_note = 'Tests of one synthetic athlete share the ID (SL01, SB01, ...): import them into one athlete.'
    series_note = 'Tests are dated and ordered by date: earlier tests go to Baseline, the latest to Testing.'
    protocols = {'lactate': 'synthetic_trinity_style_3min_stages', 'biomarkers': 'morning_fasted_rest_day'}
    SUB = {'lactate': 'lactate', 'biomarkers': 'biomarkers'}

    def inputs(self):
        return {'lactate': 'stage, workload_w or speed_kmh, lactate_mmol_l, hr_bpm (Trinity style)',
                'biomarkers': 'date, marker, value, unit, method, reference_low, reference_high, lab, fasting'}

    def _dir(self, part):
        from .adapter_base import FIXTURE_DIR
        return FIXTURE_DIR / 'synthetic_p01' / self.SUB[part]

    def _meta(self, path):
        meta = {}
        for line in path.read_text().splitlines():
            m = re.match(r'^#\s*([a-z_]+)\s*:\s*(.*)$', line)
            if m:
                meta[m.group(1)] = m.group(2).strip()
        return meta

    def records(self, part):
        if part not in self.parts:
            return []
        out = []
        for f in sorted(self._dir(part).glob('*.csv')):
            pid, n = f.stem.split('-')
            meta = self._meta(f)
            when = meta.get('test_date') or next((ln.split(',')[0] for ln in f.read_text().splitlines()
                                                  if re.match(r'\d{4}-\d{2}-\d{2},', ln)), '')
            out.append({'id': f.stem, 'participant': pid, 'order': int(n[1:]), 'date': when,
                        'label': f'SYNTHETIC {pid} · test {n[1:]} · {when}'})
        return out

    def convert(self, part, record):
        if part not in self.parts:
            raise DatasetError('This dataset feeds the lactate and biomarkers parts.', 422)
        if not re.fullmatch(r'S[LB]\d{2}-[TD]\d{1,2}', record or ''):
            raise DatasetError('Record must look like SL01-T1 or SB01-D1.', 400)
        f = self._dir(part) / f'{record}.csv'
        if not f.is_file():
            raise DatasetError('No such synthetic record for this part.', 404)
        raw = f.read_bytes()
        rec = next(r for r in self.records(part) if r['id'] == record)
        prov = self._prov(record, part, [{'name': f.name, 'sha256': hashlib.sha256(raw).hexdigest(),
                                          'url': f'{self.files_url}{self.SUB[part]}/{f.name}'}],
                          {'synthetic': True, 'participant': rec['participant'],
                           'synthetic_note': 'Generated by Atlas (atlas-synthetic-p01). Not a measurement of a real '
                                             'person: it shows how a personal baseline behaves with several tests. '
                                             'Do not interpret it as anyone\'s physiology.'})
        return {'files': [(f'synthetic_{record}.csv', raw)], 'provenance': prov, 'measurement_date': rec['date'] or None,
                'summary': {'participant': rec['participant'], 'order': rec['order'], 'synthetic': True}}


DATASETS: dict[str, Dataset] = {d.id: d for d in (ZenodoMeditationHrv(), Nsr2db(), TreadmillCpet(), TrinityGxt(), MimicIvDemo(), Nhanes1718(),
                                                 AtlasSyntheticP01())}


def for_part(part: str) -> list[dict]:
    return [d.describe() for d in DATASETS.values() if part in d.parts]


def resolve(link: str, dataset_id: str | None = None) -> Dataset:
    """Dataset link (landing page, file URL or DOI) and/or a dataset ID -> a connected dataset."""
    if dataset_id:
        ds = DATASETS.get(dataset_id.strip())
        if ds is None:
            raise DatasetError(f'No connector for dataset ID {dataset_id!r}.', 404)
        if link and not any(re.search(p, link, re.I) for p in ds.link_patterns):
            raise DatasetError('The link does not point to this dataset.', 422)
        return ds
    text = (link or '').strip()
    for ds in DATASETS.values():
        if any(re.search(p, text, re.I) for p in ds.link_patterns):
            return ds
    raise DatasetError('No connector for this link yet. Connected datasets: ' + ', '.join(d.landing_url for d in DATASETS.values()), 404)
