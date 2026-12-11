"""Automatic filing (owner 2026-12-11 06:06Z): what an athlete sends to their Atlas, or what a connected app (Polar,
Concept2, Withings) syncs, is filed onto the right pipeline shelf, the pipelines run and the AI report is made, with no
Import press by the coach.

It does exactly what the coach's "Import everything" button does in the browser (atlas.js importAll), through the same
API routes, so the same checks apply (file readers, the 2-baseline rule, protocol keys, Withings/Oura kept out of AI):

1. Files in the athlete's folder: every part whose file needs no typed values (no entry form, or a file-only form: lab
   report PDF, resting EEG, morning RR recording) is filed as its trial's role (baseline / testing), baselines first.
   P02 EEG goes to the Neuro-Buddy library. Parts whose form needs typed values stay in the folder for the coach.
2. App exports and connected accounts: nights (P05 sleep) and sessions (P11 competition) are filed like the browser's
   autoExport: the newest is the test, the ones before it (up to the planned baseline count) the baselines; a later
   round files only the new test when 2+ baselines of it are already on file. Weigh-ins stay for the coach (foods).
3. Every part that got something new runs (each new Ready test against its baselines, oldest first, one at a time per
   athlete); P02 starts its EEG comparison.
4. The automatic AI report is requested (it waits on the server until every run has finished).

A short log per pass is kept (table auto_file_log) so the coach sees what was filed and run by itself.
Turn it off with ATLAS_AUTO_FILE=0. It starts ATLAS_AUTO_FILE_DELAY_S (default 45 s) after the last arrival, so a
burst of uploads is filed in one pass.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone

FILE_ONLY = {'recovery_blood', 'lab_pdf', 'injury_eeg', 'morning_hr'}      # same list as atlas.js FILE_ONLY
EXPORT_KINDS = {'sleep': 'nights', 'activity': 'sessions'}              # weigh-ins need the foods: left for the coach
ACTIVE = ('queued', 'running', 'generating_report')
DATE_IN_NAME = re.compile(r'(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})')


def enabled() -> bool:
    return os.environ.get('ATLAS_AUTO_FILE', '1') != '0'


def slug(x) -> str:
    return re.sub(r'^_+|_+$', '', re.sub(r'[^a-z0-9]+', '_', str(x).lower()))[:40]


class AutoFiler:
    """client: an HTTP client on the Atlas app itself (starlette TestClient(app) in the server and in tests)."""

    def __init__(self, client, db=None, wait_s: float = 2.0, max_wait_s: float = 3 * 3600):
        self.c, self.db, self.wait_s, self.max_wait_s = client, db, wait_s, max_wait_s

    # ---- HTTP helpers (raise on errors, like the browser's api())
    def get(self, path, **params):
        r = self.c.get('/api' + path, params=params or None)
        r.raise_for_status()
        return r.json()

    def post(self, path, body=None, files=None, data=None):
        r = self.c.post('/api' + path, json=body if files is None else None, files=files, data=data)
        if r.status_code >= 400:
            try:
                detail = r.json().get('detail')
            except ValueError:
                detail = r.text[:200]
            raise RuntimeError(str(detail)[:300])
        return r.json()

    def delete(self, path):
        self.c.delete('/api' + path)

    # ---- one pass for one athlete
    def process(self, aid: str) -> dict:
        log = {'athlete_id': aid, 'filed': [], 'left': [], 'runs': [], 'not_run': [], 'errors': [], 'ai': None}
        new = self.get(f'/v3/connectors/athletes/{aid}/new')
        if not new.get('total'):
            return log
        plan = self.get(f'/v3/connectors/athletes/{aid}/instructions')
        planned = {(i['pipeline_id'], i['module_id']): i.get('baselines') for i in ((plan.get('instructions') or {}).get('items') or [])}
        pipes = {p['id']: p for p in self.get('/v3/pipelines')['pipelines']}
        touched, eeg = [], False
        for x in new['parts']:
            p = pipes.get(x['pipeline_id'])
            m = next((q for q in (p or {}).get('modules', []) if q['id'] == x['module_id']), None)
            if not p or not m:
                continue
            n = self._files(aid, p, m, log) + self._exports(aid, p, m, planned.get((p['id'], m['id'])) or 3, log)
            if n:
                if p['id'] == 'P02':
                    eeg = True
                else:
                    touched.append((p, m))
        if eeg:
            self._eeg(aid, log)
        for p, m in touched:
            self._run(aid, p, m, log)
        if log['runs'] or eeg:
            try:
                log['ai'] = self.post(f'/v3/ai/auto/{aid}', {}).get('status')
            except Exception as e:  # noqa: BLE001
                log['errors'].append(f'AI report not requested: {e}')
        return log

    def _files(self, aid, p, m, log) -> int:
        inbox = self.get(f'/v3/connectors/athletes/{aid}/inbox', pipeline_id=p['id'], module_id=m['id'])
        form = (m.get('adapter') or {}).get('entry_form')
        trials = sorted([t for t in inbox['trials'] if not t.get('imported_at')],
                        key=lambda t: (t.get('role') == 'testing', str(t.get('date') or '')))
        if not trials:
            return 0
        if p['id'] != 'P02' and form and form not in FILE_ONLY:
            log['left'].append(f'{p["id"]} {m["name"]}: {len(trials)} file(s) need values typed in the form')
            return 0
        k = 0
        for t in trials:
            role = 'testing' if t.get('role') == 'testing' else 'baseline'
            try:
                files = [(f['filename'], self._file(aid, f['id'])) for f in t['files']]
                if p['id'] == 'P02':
                    self.post(f'/v2/athletes/{aid}/recordings', files=[('uploads', (n, b, 'application/octet-stream')) for n, b in files],
                              data={'classification': role})
                else:
                    self._shelf(aid, p, m, role, files, t.get('date'), form)
                self.post(f'/v3/connectors/athletes/{aid}/inbox/{t["files"][0]["id"]}/imported', {'role': role})
                log['filed'].append(f'{p["id"]} {m["name"]}: {", ".join(n for n, _ in files)} as {role}')
                k += 1
            except Exception as e:  # noqa: BLE001 - one bad file must not stop the others
                log['errors'].append(f'{p["id"]} {m["name"]}: {", ".join(f["filename"] for f in t["files"])} not filed. {e}')
        return k

    def _file(self, aid, iid) -> bytes:
        r = self.c.get(f'/api/v3/connectors/athletes/{aid}/inbox/{iid}/file')
        r.raise_for_status()
        return r.content

    def _shelf(self, aid, p, m, role, files, date, form):
        ad = m.get('adapter') or {}
        protocol = next((f.get('default') for f in ad.get('settings') or [] if f.get('id') == 'protocol'), None)
        first = files[0][0]
        d = date or (lambda x: f'{x[1]}-{x[2]}-{x[3]}' if x else None)(DATE_IN_NAME.search(first))
        label = re.sub(r'\.[^.]+$', '', first)[:100] + (f' (+{len(files) - 1})' if len(files) > 1 else '')
        if form == 'injury_eeg':
            protocol, label = 'rest_eyes_closed', f'Resting EEG {d or ""} (eyes closed)'.strip()
        elif form == 'morning_hr':
            protocol, label = 'supine_waking', f'Morning recording {d or ""}'.strip()
        elif form in ('recovery_blood', 'lab_pdf'):
            protocol, label = protocol or 'lab_report', f'Lab report {d or ""}'.strip()
        if m['id'] == 'hrv' and not protocol:
            protocol = 'resting'
        shelf = self.post('/v3/shelves', {'athlete_id': aid, 'pipeline_id': p['id'], 'module_id': m['id'], 'role': role,
                                          'protocol': protocol, 'label': label, 'measurement_date': d})
        try:
            self.post(f'/v3/shelves/{shelf["id"]}/files', files=[('uploads', (n, b, 'application/octet-stream')) for n, b in files])
        except Exception:
            self.delete(f'/v3/shelves/{shelf["id"]}')
            raise

    def _exports(self, aid, p, m, nb, log) -> int:
        part = self.get(f'/v3/connectors/parts/{p["id"]}/{m["id"]}')
        kind = part.get('export_kind')
        if not kind:
            return 0
        inbox = self.get(f'/v3/connectors/athletes/{aid}/inbox', pipeline_id=p['id'], module_id=m['id'])
        exps = [e for e in inbox['exports'] if (e.get('unfiled') or {}).get(kind)]
        if not exps:
            return 0
        if kind not in EXPORT_KINDS:
            log['left'].append(f'{p["id"]} {m["name"]}: {kind} from {exps[0]["source_name"]} (the coach adds the foods)')
            return 0
        e = exps[0]                                   # one export per part per round (browser rule)
        base = f'/v3/connectors/athletes/{aid}/exports/{e["export_id"]}'
        all_items = [i for i in self.get(f'{base}/items', kind=kind, days=3650)['items'] if not i.get('imported')]
        items, event = all_items, None
        if kind == 'activity':
            by = {}
            for i in items:
                by.setdefault(i.get('suggested_event') or '', []).append(i)
            best = sorted(((ev, xs) for ev, xs in by.items() if ev), key=lambda x: -len(x[1]))
            event, items = (best[0][0], best[0][1]) if best else (None, [])
        setting = ((m.get('adapter') or {}).get('entry_options') or {}).get('settings', ['home'])[0] if kind == 'sleep' else None
        word = EXPORT_KINDS[kind]
        try:
            if len(items) < 3:
                later = self._later_round(aid, p['id'], m['id'], kind, all_items, setting)
                if not later:
                    log['left'].append(f'{p["id"]} {m["name"]}: {len(items)} new {word} from {e["source_name"]}, '
                                       'not enough for 2 baselines and a test')
                    return 0
                ev, xs, had = later
                t = self.post(f'{base}/import', {'kind': kind, 'role': 'testing', 'item_ids': [xs[0]['id']], 'event': ev or None,
                                                 'setting': setting})
                log['filed'].append(f'{p["id"]} {m["name"]}: new test {xs[0]["date"]} from {e["source_name"]} '
                                    f'(against the {had} baseline {word} on file)')
                return len(t.get('created') or [])
            k = min(nb, len(items) - 1)
            b = self.post(f'{base}/import', {'kind': kind, 'role': 'baseline', 'item_ids': [i['id'] for i in items[1:k + 1]],
                                             'event': event, 'setting': setting})
            t = self.post(f'{base}/import', {'kind': kind, 'role': 'testing', 'item_ids': [items[0]['id']], 'event': event,
                                             'setting': setting})
            log['filed'].append(f'{p["id"]} {m["name"]}: {len(b.get("created") or [])} baseline {word} and the test '
                                f'{items[0]["date"]} from {e["source_name"]}' + (f' ({event})' if event else ''))
            return len(b.get('created') or []) + len(t.get('created') or [])
        except Exception as ex:  # noqa: BLE001
            log['errors'].append(f'{p["id"]} {m["name"]}: {e["source_name"]} not filed. {ex}')
            return 0

    def _later_round(self, aid, pid, mid, kind, items, setting):
        if not items:
            return None
        d = self.get('/v3/directory', pipeline_id=pid)
        a = next((x for t in d.get('teams') or [] for x in t.get('athletes') or [] if x['id'] == aid), None)
        on_file = [s for s in (a or {}).get('shelves') or [] if s['module_id'] == mid and s['role'] == 'baseline']
        if kind == 'sleep':
            n = len([s for s in on_file if s.get('protocol') == f'night_{setting}'])
            return ('', items, n) if n >= 2 else None
        by = {}
        for i in items:
            if i.get('suggested_event'):
                by.setdefault(i['suggested_event'], []).append(i)
        fits = []
        for ev, xs in by.items():
            proto = f'{(xs[0].get("summary") or {}).get("sport")}_{slug(ev)}'[:40]
            n = len([s for s in on_file if s.get('protocol') == proto])
            if n >= 2:
                fits.append((ev, xs, n))
        fits.sort(key=lambda f: str(f[1][0].get('date')), reverse=True)
        return fits[0] if fits else None

    def _busy(self, aid) -> bool:
        js = self.get('/v3/jobs', limit=200)['jobs']
        return any((j.get('athlete_id') == aid or j.get('target_id') == aid) and j.get('status') in ACTIVE for j in js)

    def _idle(self, aid):
        waited = 0.0
        while self._busy(aid) and waited < self.max_wait_s:
            time.sleep(self.wait_s)
            waited += self.wait_s

    def _run(self, aid, p, m, log):
        d = self.get('/v3/directory', pipeline_id=p['id'])
        a = next((x for t in d.get('teams') or [] for x in t.get('athletes') or [] if x['id'] == aid), None)
        shelves = [s for s in (a or {}).get('shelves') or [] if s['module_id'] == m['id']]
        if not shelves:
            return
        fresh = sorted([s for s in shelves if s['role'] == 'testing' and s.get('status') == 'Ready'],
                       key=lambda s: str(s.get('measurement_date') or s.get('created_at')))
        bodies = [({'mode': 'athlete', 'target_id': aid, 'pipeline_id': p['id'], 'module_id': m['id'], 'test_shelf_id': s['id'],
                    'params': {}}, f'{m["name"]} ({s.get("label") or s["id"][:8]})') for s in fresh] or \
                 [({'mode': 'athlete', 'target_id': aid, 'pipeline_id': p['id'], 'module_id': m['id'], 'params': {}}, m['name'])]
        for body, name in bodies:
            self._idle(aid)
            try:
                v = self.post('/v3/jobs/validate', body)
                if not v.get('eligible'):
                    why = ' '.join((v.get('reasons') or []) + [r for b in v.get('blocked') or [] for r in b.get('reasons') or []])
                    log['not_run'].append(f'{p["id"]} {name}: {why or "not enough data yet (2 baselines and a test are needed)."}')
                    continue
                r = self.post('/v3/jobs', body)
                log['runs'].append(f'{p["id"]} {name}' + (' (already analysed)' if r.get('reused') else ''))
            except Exception as e:  # noqa: BLE001
                log['errors'].append(f'{p["id"]} {name}: run not started. {e}')

    def _eeg(self, aid, log):
        try:
            r = self.post('/v2/jobs', {'mode': 'athlete', 'target_id': aid})
            log['runs'].append(f'P02 EEG comparison ({r.get("status") or "queued"})')
        except Exception as e:  # noqa: BLE001
            log['not_run'].append(f'P02 EEG: {e}')


class Scheduler:
    """Debounced background passes, one at a time per athlete. inline=True (tests) runs the pass at once."""

    def __init__(self, make_filer, save_log, delay_s: float | None = None, inline: bool = False):
        self.make_filer, self.save_log, self.inline = make_filer, save_log, inline
        self.delay_s = float(os.environ.get('ATLAS_AUTO_FILE_DELAY_S', 45)) if delay_s is None else delay_s
        self.lock = threading.Lock()
        self.due: dict[str, float] = {}
        self.running: set[str] = set()

    def schedule(self, aid: str):
        if not enabled() or not aid:
            return
        if self.inline:
            self._pass(aid)
            return
        with self.lock:
            first = aid not in self.due
            self.due[aid] = time.monotonic() + self.delay_s
        if first:
            threading.Thread(target=self._wait_then_run, args=(aid,), daemon=True, name='atlas-auto-file').start()

    def _wait_then_run(self, aid):
        while True:
            with self.lock:
                left = self.due.get(aid, 0) - time.monotonic()
                if left <= 0 and aid not in self.running:
                    self.due.pop(aid, None)
                    self.running.add(aid)
                    break
            time.sleep(max(0.5, min(left, 10)))
        try:
            self._pass(aid)
        finally:
            with self.lock:
                self.running.discard(aid)

    def _pass(self, aid):
        started = datetime.now(timezone.utc).isoformat()
        try:
            log = self.make_filer().process(aid)
        except Exception as e:  # noqa: BLE001 - never take the server down; the coach can still press Import
            log = {'athlete_id': aid, 'filed': [], 'left': [], 'runs': [], 'not_run': [], 'ai': None,
                   'errors': [f'{type(e).__name__}: {str(e)[:300]}']}
            print(f'[atlas auto-file] {aid}: {type(e).__name__}: {e}', flush=True)
        if any(log.get(k) for k in ('filed', 'runs', 'errors', 'left', 'not_run')):
            self.save_log(str(uuid.uuid4()), aid, started, json.dumps(log))
        return log
