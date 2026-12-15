"""EEG results by electrode for the 3D brain (Neuro-Buddy EEG workspace, owner 2026-12-13).

Reads the per-channel rows a P02 EEG report already holds (metric ids eeg.shared.channel.<electrode>.<statistic>) and
keeps each row's own flag against the athlete's baseline. Nothing is recalculated here.
(This replaces the Imaging tab's brain and body map and scan viewer, removed by the owner on 2026-12-13.)
"""
from __future__ import annotations

import math
import re

OUTSIDE = ('above_personal_range', 'below_personal_range')
STATUS_RANK = {'outside': 3, 'within': 2, 'descriptive': 1, 'none': 0}
EEG_CHANNEL = re.compile(r'^eeg\.shared\.channel\.([^.]+)\.(.+)$')


def status_of(flag: str | None) -> str:
    f = str(flag or '')
    if f in OUTSIDE:
        return 'outside'
    if f.startswith('within'):
        return 'within'
    return 'descriptive'


def channel_key(raw: str) -> str:
    """'EEG Fp1-Ref' -> 'FP1': the first electrode of a bipolar pair, upper case, without a type prefix."""
    name = re.sub(r'^(EEG|EOG|EMG)[\s_:-]*', '', str(raw or ''), flags=re.I).strip()
    name = re.split(r'[-–/ ]', name)[0] if name else name
    return name.upper()


def row_out(row: dict, report: dict) -> dict:
    keep = ('metric_id', 'label', 'value', 'unit', 'baseline', 'baseline_low', 'baseline_high', 'baseline_sd', 'z', 'flag',
            'date', 'synthetic', 'evidence_id')
    out = {k: row.get(k) for k in keep if k in row}
    out.update(status=status_of(row.get('flag')), report_id=report.get('report_id'), report_title=report.get('title'),
               pipeline_id=report.get('pipeline_id') or row.get('pipeline_id'), module_id=report.get('module_id') or row.get('module_id'))
    for k in ('value', 'baseline', 'baseline_low', 'baseline_high', 'baseline_sd', 'z'):
        v = out.get(k)
        if isinstance(v, float) and not math.isfinite(v):
            out[k] = None
    return out


def electrodes(report: dict) -> list[dict]:
    """One report's results by electrode: [{name, raw, metrics: {statistic: row}}], sorted by name. Rows repeated
    in the evidence (same metric, date and value) are kept once; per-channel recording quality is not a brain measure."""
    found: dict[str, dict] = {}
    seen = set()
    for row in report.get('evidence') or []:
        mid = str(row.get('metric_id') or '')
        key = (mid, row.get('date'), row.get('value'))
        if key in seen:
            continue
        seen.add(key)
        m = EEG_CHANNEL.match(mid)
        if not m:
            continue
        ch, stat = channel_key(m.group(1)), m.group(2)
        found.setdefault(ch, {'name': ch, 'raw': m.group(1), 'metrics': {}})['metrics'][stat] = row_out(row, report)
    return sorted(found.values(), key=lambda e: e['name'])
