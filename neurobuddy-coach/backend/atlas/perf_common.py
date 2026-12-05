"""Shared intake for P04 Endurance and performance (strength, sprint, endurance).

Every P04 shelf holds one *entry*: a small JSON file that the Atlas entry form writes (or a coach uploads), or a
CSV log with one row per set / run / sprint. Endurance and sprint shelves may also hold one side-view video (or
the pose landmark CSV a video produces), analysed with the P03 gait engine (MediaPipe Pose, 2D).

Entry JSON: {"atlas_entry": "p04.<part>/1", "date": "YYYY-MM-DD", ...part fields..., "synthetic": false}
"""
from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import math
import re
from pathlib import Path

from . import gait
from .adapter_base import AdapterInputError

ENTRY_SUFFIXES = ('.json', '.csv', '.txt')


def is_pose_csv(text: str) -> bool:
    head = '\n'.join(text.splitlines()[:40]).lower()
    return 'left_hip_x' in head and 'time_s' in head


def num(v, label, lo=None, hi=None, required=False):
    """A finite number inside [lo, hi], or None when empty and optional."""
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise AdapterInputError(f'{label} is required.')
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise AdapterInputError(f'{label} must be a number; got {str(v)[:20]!r}.') from None
    if not math.isfinite(x):
        raise AdapterInputError(f'{label} must be a finite number.')
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise AdapterInputError(f'{label} must be between {lo:g} and {hi:g}; got {x:g}.')
    return x


def date(v, label='date'):
    if v in (None, ''):
        return None
    try:
        return _dt.date.fromisoformat(str(v).strip()[:10]).isoformat()
    except ValueError:
        raise AdapterInputError(f'{label} must be a date like 2026-12-01; got {str(v)[:20]!r}.') from None


def truthy(v) -> bool:
    return str(v).strip().lower() in ('true', '1', 'yes')


def split_files(folder: Path, names: list[str]):
    """-> (entry file name or None, video/pose file name or None). One of each at most."""
    entries, videos = [], []
    for n in sorted(names):
        low = n.lower()
        if low.endswith(gait.VIDEO_SUFFIXES):
            videos.append(n)
        elif low.endswith(ENTRY_SUFFIXES):
            text = (folder / n).read_text(encoding='utf-8', errors='replace') if (folder / n).is_file() else ''
            (videos if low.endswith(('.csv', '.txt')) and is_pose_csv(text) else entries).append(n)
    if len(entries) > 1:
        raise AdapterInputError(f'One entry file per shelf (found {len(entries)}: {", ".join(entries)}). Use one shelf per session.')
    if len(videos) > 1:
        raise AdapterInputError(f'One video (or pose CSV) per shelf (found {len(videos)}).')
    return (entries[0] if entries else None), (videos[0] if videos else None)


def read_entries(path: Path, part: str) -> tuple[list[dict], dict]:
    """JSON entry -> [entry]; CSV log -> one dict per row (strength: per set). Returns (rows, file meta)."""
    text = path.read_text(encoding='utf-8', errors='replace')
    if path.name.lower().endswith('.json'):
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AdapterInputError(f'The entry file is not valid JSON ({exc.msg}, line {exc.lineno}).') from None
        if not isinstance(doc, dict):
            raise AdapterInputError('The entry JSON must be an object.')
        want = f'p04.{part}/1'
        if doc.get('atlas_entry') != want:
            raise AdapterInputError(f'This is not a {part} entry: "atlas_entry" must be "{want}" '
                                    f'(the file says {str(doc.get("atlas_entry"))[:30]!r}).')
        return [doc], {'form': 'entry form (JSON)', 'synthetic': truthy(doc.get('synthetic'))}
    meta, body = {}, []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith('#'):
            m = re.match(r'^#\s*([A-Za-z_]\w{0,40})\s*:\s*(.{0,300})$', s)
            if m:
                meta[m.group(1).lower()] = m.group(2).strip()
            continue
        body.append(s)
    rows = list(csv.DictReader(io.StringIO('\n'.join(body))))
    if not rows:
        raise AdapterInputError('The CSV has a header but no data rows (an unedited template is never analysed).')
    rows = [{(k or '').strip().lower(): (v or '').strip() for k, v in r.items()} for r in rows]
    return rows, {'form': 'CSV log', 'synthetic': truthy(meta.get('synthetic')), 'meta': meta}


# ------------------------------------------------------------------ video (P03 gait engine)
VIDEO_SETTINGS = [f for f in gait.GaitAdapter.settings if f['id'] in ('pose_model', 'start_s', 'max_seconds')]
VIDEO_DEFAULTS = {'pose_model': 'full', 'start_s': 0, 'max_seconds': 20}


def video_analysis(folder: Path, name: str, params: dict) -> dict:
    """-> {'ok': bool, 'values', 'quality', 'notes', 'detail', 'video', 'fps', 'form', 'error'}. A video that
    cannot be analysed never blocks the entry: its error is reported and the video values stay empty."""
    path = folder / name
    try:
        if name.lower().endswith(gait.VIDEO_SUFFIXES):
            track = gait.ADAPTER._video_track(path, {**VIDEO_DEFAULTS, **params})
        else:
            track = gait.parse_pose_csv(path.read_text(encoding='utf-8', errors='replace'))
        res = gait.analyze_track(track)
    except (AdapterInputError, ValueError) as exc:
        return {'ok': False, 'error': str(exc), 'values': {}, 'quality': 'insufficient', 'notes': [], 'detail': {},
                'video': None, 'fps': None, 'form': None, 'meta': {}}
    return {'ok': True, 'error': None, 'values': res['values'], 'quality': res['quality'], 'notes': res['notes'],
            'detail': res['detail'], 'video': track.get('video'), 'fps': float(track['fps']), 'form': track['form'],
            'meta': track.get('meta') or {}}


def probe(folder: Path, name: str) -> dict:
    """Cheap intake check of the video (pose tracking runs with the job)."""
    if name.lower().endswith(gait.VIDEO_SUFFIXES):
        return {'video': name, **gait.probe_video(folder / name)}
    tr = gait.parse_pose_csv((folder / name).read_text(encoding='utf-8', errors='replace'))
    return {'pose_csv': name, 'fps': tr['fps']}
