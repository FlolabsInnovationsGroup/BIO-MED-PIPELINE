"""Load a SYNTHETIC demo athlete for the 3D Body tab (owner 2026-12-14): three baselines and six weekly test sessions of
surface EMG (P03), skin conductance (P06), pulse waveform and breathing belt (P01), so every layer has something to show
(flags, change, a trend over 5+ sessions, left/right, cross-pipeline links), plus three resting EEG baselines and one
testing EEG (P02) whose alpha fades over the left back of the head for the middle of the recording, so the brain has
something to play through. Not a measurement of a person.

Usage, from neurobuddy-coach/ (the Atlas must be running):
    python scripts/seed_body3d_demo.py http://127.0.0.1:8765
    python scripts/seed_body3d_demo.py http://127.0.0.1:8765 --eeg-only <athlete id>   # add only the EEG
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_biosignal_fixtures as gen  # noqa: E402

SEASON = {'E': '2026-11-08', 'F': '2026-11-15', 'G': '2026-11-22', 'H': '2026-11-29', 'I': '2026-12-06', 'J': '2026-12-13'}
PLANS = {   # a slowly developing story: right thigh weaker, more skin-conductance responses, faster pulse and breathing
    'emg': {'E': (1.00, 0.98), 'F': (1.00, 0.93), 'G': (0.99, 0.87), 'H': (1.01, 0.80), 'I': (1.00, 0.72), 'J': (1.00, 0.64)},
    'eda': {k: (lvl, list(range(12, 290, step))) for k, lvl, step in
            (('E', 2.05, 46), ('F', 2.2, 40), ('G', 2.4, 31), ('H', 2.6, 25), ('I', 2.8, 20), ('J', 3.0, 16))},
    'ppg': {'E': (58, 54), 'F': (60, 50), 'G': (61, 46), 'H': (63, 42), 'I': (65, 37), 'J': (67, 33)},
    'breathing': {'E': (12.2, 0.25), 'F': (13.0, 0.30), 'G': (13.8, 0.35), 'H': (14.6, 0.40), 'I': (15.6, 0.45), 'J': (16.8, 0.50)},
}
PARTS = [('P03', 'emg', 'emg', 'emg', 'vastus_lateralis_squat'), ('P06', 'eda', 'eda', 'eda', 'seated_rest_5min'),
         ('P01', 'ppg', 'ppg', 'ppg', 'morning_rest_seated_5min'), ('P01', 'breathing', 'resp', 'breathing', 'seated_rest_5min')]


EEG_CH = ['Fp1', 'Fp2', 'F7', 'F3', 'Fz', 'F4', 'F8', 'T7', 'C3', 'Cz', 'C4', 'T8', 'P7', 'P3', 'Pz', 'P4', 'P8', 'O1', 'O2']
EEG_FS, EEG_S = 256, 180


def synthetic_eeg(seed: int, dip: bool) -> bytes:
    """SYNTHETIC 3-minute resting EEG (19 channels, 256 Hz): pink-ish background, 10 Hz alpha strongest at the back of
    the head. With dip=True, alpha over P7/P3/O1 fades to a fifth from 60 to 120 s (a known answer for the timeline)."""
    from datetime import datetime

    import numpy as np
    from backend.atlas import edf_io
    rng = np.random.default_rng(seed)
    n = EEG_FS * EEG_S
    t = np.arange(n) / EEG_FS
    sigs = []
    for name in EEG_CH:
        white = rng.normal(0, 1, n)
        f = np.fft.rfftfreq(n, 1 / EEG_FS)
        spec = np.fft.rfft(white) / np.maximum(f, 1.0) ** 0.8
        bg = np.fft.irfft(spec, n)
        bg = 6 * bg / bg.std()
        back = name[0] in 'PO'
        amp = (14 if back else 5) * (1 + 0.12 * np.sin(2 * np.pi * t / rng.uniform(13, 29) + rng.uniform(0, 6.28)))
        if dip and name in ('P7', 'P3', 'O1'):
            amp = amp * np.where((t >= 60) & (t < 120), 0.2, 1.0)
        alpha = amp * np.sin(2 * np.pi * 10 * t + 0.6 * np.sin(2 * np.pi * t / 23) + rng.uniform(0, 6.28))
        sigs.append((f'EEG {name}', EEG_FS, bg + alpha))
    return edf_io.write_signal_edf_data(datetime(2026, 12, 13, 9, 0), 1.0, sigs, patient='SYNTHETIC')


def upload_eeg(base, athlete, classification, name, content):
    b = uuid.uuid4().hex
    data = (f'--{b}\r\nContent-Disposition: form-data; name="classification"\r\n\r\n{classification}\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="uploads"; filename="{name}"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n').encode() + content + f'\r\n--{b}--\r\n'.encode()
    req = urllib.request.Request(f'{base}/api/v2/athletes/{athlete}/recordings', data=data, method='POST',
                                 headers={'Content-Type': f'multipart/form-data; boundary={b}'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())


def seed_eeg(base, athlete):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    for k, seed in (('A', 11), ('B', 12), ('C', 13)):
        upload_eeg(base, athlete, 'baseline', f'SYNTHETIC_rest_eeg_{k}.edf', synthetic_eeg(seed, False))
    upload_eeg(base, athlete, 'testing', 'SYNTHETIC_rest_eeg_D.edf', synthetic_eeg(14, True))
    job = call(base, 'POST', '/api/v2/jobs', {'mode': 'athlete', 'target_id': athlete})
    for _ in range(600):
        j = call(base, 'GET', f'/api/v2/jobs/{job["id"]}')
        if j['status'] in ('completed', 'failed'):
            print('P02 eeg', j['status'], j.get('error') or '')
            return j
        time.sleep(1)
    raise RuntimeError('EEG job timed out')


def call(base, method, path, body=None, files=None):
    headers, data = {}, None
    if files:
        b = uuid.uuid4().hex
        chunks = []
        for name, content in files:
            chunks += [f'--{b}\r\nContent-Disposition: form-data; name="uploads"; filename="{name}"\r\n'
                       'Content-Type: text/csv\r\n\r\n'.encode(), content, b'\r\n']
        data = b''.join(chunks) + f'--{b}--\r\n'.encode()
        headers['Content-Type'] = f'multipart/form-data; boundary={b}'
    elif body is not None:
        data, headers['Content-Type'] = json.dumps(body).encode(), 'application/json'
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode() or 'null')


def run(base, athlete, pid, mod):
    body = {'mode': 'athlete', 'target_id': athlete, 'pipeline_id': pid, 'module_id': mod, 'params': {}}
    for attempt in range(10):
        try:
            job = call(base, 'POST', '/api/v3/jobs', body)
            break
        except urllib.error.HTTPError as e:
            # A just-uploaded shelf can briefly read as not eligible on a busy server: wait and try again.
            if e.code != 422 or attempt == 9:
                raise
            time.sleep(2)
    for _ in range(300):
        j = call(base, 'GET', f'/api/v3/jobs/{job["id"]}')
        if j['status'] in ('completed', 'failed'):
            return j
        time.sleep(0.5)
    raise RuntimeError('job timed out')


BLOOD_SERIES = [   # (dataset, pipeline, module, participant): SYNTHETIC blood tests for the "Organs from blood markers" layer
    ('atlas-synthetic-p05', 'P05', 'recovery_blood', 'RC01'),   # hard match: CK, CRP, urea and cortisol up, testosterone down
    ('atlas-synthetic-p09', 'P09', 'injury_blood', 'IJ01'),     # heavy running into winter: vitamin D, ferritin, haemoglobin fall
]


def seed_blood(base, athlete):
    for ds, pid, mod, who in BLOOD_SERIES:
        res = call(base, 'POST', f'/api/v3/datasets/{ds}/series', {'athlete_id': athlete, 'module_id': mod, 'participant': who})
        for sh in res['shelves']:
            for _ in range(240):
                if call(base, 'GET', f'/api/v3/imports/{sh["import_id"]}')['status'] in ('ready', 'failed'):
                    break
                time.sleep(0.5)
        print(pid, mod, who, run(base, athlete, pid, mod)['status'])


def main(base: str) -> None:
    team = call(base, 'POST', '/api/v3/teams', {'name': '3D body demo (SYNTHETIC)'})
    ath = call(base, 'POST', '/api/v3/athletes', {'team_id': team['id'], 'name': 'Demo athlete (SYNTHETIC)'})
    tmp = Path(tempfile.mkdtemp(prefix='body3d-demo-'))
    for pid, mod, prefix, fn, proto in PARTS:
        getattr(gen, fn)(out=tmp, plan=PLANS[fn], dates=SEASON)
        for k in 'ABC':
            s = call(base, 'POST', '/api/v3/shelves', {'athlete_id': ath['id'], 'pipeline_id': pid, 'module_id': mod,
                                                         'role': 'baseline', 'protocol': proto, 'label': f'{prefix}_{k}'})
            call(base, 'POST', f'/api/v3/shelves/{s["id"]}/fixture', {'fixture_id': f'{prefix}_{k}'})
        folder = tmp / ('breathing' if fn == 'breathing' else fn)
        for k in SEASON:
            s = call(base, 'POST', '/api/v3/shelves', {'athlete_id': ath['id'], 'pipeline_id': pid, 'module_id': mod,
                                                         'role': 'testing', 'protocol': proto, 'label': f'{prefix}_{k} (SYNTHETIC)'})
            f = folder / f'{prefix}_{k}.csv'
            call(base, 'POST', f'/api/v3/shelves/{s["id"]}/files', files=[(f.name, f.read_bytes())])
            j = run(base, ath['id'], pid, mod)
            print(pid, mod, k, SEASON[k], j['status'])
    seed_eeg(base, ath['id'])
    seed_blood(base, ath['id'])
    print(json.dumps({'team': team['id'], 'athlete': ath['id']}))


if __name__ == '__main__':
    url = (sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8765').rstrip('/')
    if '--blood-only' in sys.argv:
        seed_blood(url, sys.argv[sys.argv.index('--blood-only') + 1])
    elif '--eeg-only' in sys.argv:
        seed_eeg(url, sys.argv[sys.argv.index('--eeg-only') + 1])
    else:
        main(url)
