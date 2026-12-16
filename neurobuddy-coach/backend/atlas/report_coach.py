"""HTML for the coach-first part of the P10 AI report (owner 2026-12-16, HPI AI Report Implementation Specification v2,
section 3): coach overview, priority findings (Layer A facts printed by the server, Layer B written by Claude), optimization
opportunities, integrated timeline and patterns, now / later / monitor actions, every flagged finding, and scientific
traceability. Layer A is never model text: it is rendered from the plan's finding objects."""
from __future__ import annotations

from . import research
from .render import esc, num, table
from .report_plan import ACTION_TYPES, CLASS_WORDS, RELIABILITY_WORDS, STATUS_WORDS

CSS = """
.hpi-banner{border-radius:8px;padding:10px 12px;margin:10px 0}.hpi-draft{border:1px solid #f59e0b;background:#3a2a0c;color:#fde6b0}
.hpi-checked{border:1px solid #2f7d55;background:#10291d;color:#bdf2d3}.hpi-synth{border:1px solid #6b7bb5;background:#161f3d;color:#cdd6f6}
.hpi-chips{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}.hpi-chip{font-size:12px;border-radius:10px;padding:1px 8px;border:1px solid #33406a;background:#151d38}
.hpi-chip.meas{border-color:#2f7d55}.hpi-chip.none{opacity:.6;border-style:dashed}.hpi-chip.hf{border-color:#c084fc}
.hpi-brief{font-size:15px;line-height:1.6}.hpi-first{border-left:3px solid #8fb4ff;padding:4px 10px;margin:8px 0}
.hpi-alert{border-left:3px solid #f87171;padding:4px 10px;margin:6px 0}
.hpi-f{background:#121a33;border:1px solid #222a44;border-radius:8px;padding:10px 12px;margin:10px 0}
.hpi-f h3{margin:0 0 4px;font-size:15px}.hpi-a{font-size:13px;color:#c8cfe6;background:#0f1730;border-radius:6px;padding:6px 8px;margin:6px 0}
.hpi-a b,.hpi-b b{color:#a7b0cf;font-weight:600}.hpi-b p{margin:4px 0}.hpi-meta{font-size:12px;color:#a7b0cf}
.hpi-f details{margin-top:6px}.hpi-f summary{cursor:pointer;color:#8fb4ff;font-size:13px}
.hpi-h{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#8b95b5;margin:12px 0 4px}
.hpi-act td:first-child{white-space:nowrap}.hpi-fail{color:#fca5a5}.hpi-pass{color:#a9f0c8}
"""

PIPE_NAMES = {'HF': 'Health Flo'}


def _v(x, unit=''):
    if x is None:
        return 'not available'
    return f'{num(float(x))}{(" " + esc(unit)) if unit else ""}'


def fact_html(f: dict) -> str:
    """Layer A: the statistical fact, straight from the finding object."""
    o, p, c, e = f['observation'], f['personal_reference'], f['comparison'], f.get('external_reference') or {}
    parts = [f'<b>Measured:</b> {_v(o["value"], o["unit"])} on {esc(o["date"] or "an undated session")}'
             f' ({esc(PIPE_NAMES.get(f["pipeline_id"], f["pipeline_id"]))} {esc(f.get("module_id") or "")}'
             f'{", protocol " + esc(o["protocol"]) if o.get("protocol") else ""})']
    if e.get('kind') == 'lab_range':
        parts.append(f'<b>Lab range:</b> {_v(e.get("low"))} to {_v(e.get("high"), o["unit"])}, {esc(e.get("check") or "")}')
    if p.get('low') is not None or p.get('mean') is not None:
        parts.append(f'<b>Athlete\'s usual:</b> {_v(p.get("low"))} to {_v(p.get("high"), o["unit"])}'
                     f' (mean {_v(p.get("mean"))}, {num(p["n"]) if p.get("n") is not None else "?"} earlier sessions)')
    if c.get('z') is not None:
        parts.append(f'<b>Deviation:</b> z = {num(float(c["z"]), 3)}'
                     + (f', change {num(float(c["delta_pct"]), 3)} %' if c.get('delta_pct') is not None else '')
                     + (f', flag rule ±{num(c["threshold_sd"])} SD' if c.get('threshold_sd') else ''))
    if f.get('channels'):
        parts.append('<b>Channels:</b> ' + esc(', '.join(f['channels'])))
    if f.get('values_in_order'):
        parts.append('<b>Results in order:</b> ' + esc('; '.join(f'{v[0]}: {num(v[1]) if isinstance(v[1], (int, float)) else v[1]}'
                                                                 for v in f['values_in_order'] if isinstance(v, (list, tuple)))))
    return '<div class="hpi-a">' + '<br>'.join(parts) + '</div>'


def _rel(f):
    r = f['interpretability']['baseline_reliability']
    return f'<span class="tag">{esc(r)} baseline</span>'


def _chips(ids, by_id):
    out = []
    for i in ids or []:
        f = by_id.get(i)
        if f:
            out.append(f'<span class="hpi-chip{" hf" if f["pipeline_id"] == "HF" else ""}" title="{esc(f["title"])}">'
                       f'{esc(PIPE_NAMES.get(f["pipeline_id"], f["pipeline_id"]))}: {esc(f["title"][:48])}</span>')
    return '<span class="hpi-chips">' + ''.join(out) + '</span>' if out else ''


def _why(f, research_keys):
    o = f['origin']
    lines = [f'Class: {esc(CLASS_WORDS.get(f["class"], f["class"]))}',
             f'Baseline reliability: {esc(RELIABILITY_WORDS.get(f["interpretability"]["baseline_reliability"], ""))}']
    for lim in f['interpretability'].get('limitations') or []:
        lines.append('Limitation: ' + esc(lim))
    rel = f['relationships']
    if rel.get('also_seen_in'):
        lines.append('Same sample also shown in ' + esc(', '.join(PIPE_NAMES.get(x, x) for x in rel['also_seen_in']))
                     + ': one observation, not independent confirmation.')
    if rel.get('members'):
        lines.append(f'{len(rel["members"])} channel rows grouped here.')
    if o.get('report_id'):
        lines.append(f'Source report: <a href="/api/v3/reports/{esc(o["report_id"])}/html" target="_blank" rel="noopener">open the '
                     f'{esc(f["pipeline_id"])} report</a> · evidence <code>{esc(o.get("evidence_id") or "")}</code>')
    elif f['pipeline_id'] == 'HF':
        lines.append('Source: Health Flo (the P01 biomarkers pipeline). Open Health Flo for the full history.')
    if o.get('synthetic'):
        lines.append('Source data are SYNTHETIC (test fixture).')
    lines.append(f'Finding ID <code>{esc(f["finding_id"])}</code>')
    return ('<details><summary>Why this finding? (source and checks)</summary><div class="hpi-meta">' + '<br>'.join(lines)
            + '</div>' + (research.list_html(research_keys) if research_keys else '') + '</details>')


def render_top(plan: dict, coach: dict | None, validation: dict) -> str:
    by_id = {f['finding_id']: f for f in plan['priority'] + plan['others']}
    for f in plan['priority'] + plan['others']:
        for m in f['relationships'].get('members') or []:
            by_id.setdefault(m, f)
    coach = coach or {}
    out = [f'<style>{CSS}</style>']
    if validation['status'] == 'checked':
        out.append('<div class="hpi-banner hpi-checked"><b>Checked.</b> The AI explanations passed the seven publish checks '
                   '(coverage, numbers tied to their finding, references, same-sample duplicates, dates, safety, action '
                   'links). Checked means these checks found no problem, not that every conclusion is medically validated.</div>')
    else:
        out.append('<div class="hpi-banner hpi-draft"><b>Draft: needs review.</b> The AI explanation did not pass every publish '
                   'check, so read it as a draft. The measured facts (grey boxes and tables) come straight from the '
                   'pipelines and are not affected. Reasons: ' + esc('; '.join(
                       p for c in validation['checks'].values() for p in c['problems'])[:900]) + '</div>')
    if plan['synthetic']:
        out.append('<div class="hpi-banner hpi-synth"><b>SYNTHETIC test data.</b> The explanations describe what the patterns '
                   'would mean if they were real. Nothing here is a recommendation for a real athlete.</div>')
    # 1. Coach overview
    da = plan['data_age']
    out.append('<h2 id="overview">Coach overview</h2>')
    out.append(table(['Athlete', 'Team', 'Report date', 'Newest data', 'Findings'], [[
        esc(plan['athlete']['name']), esc(plan['team']['name']), esc(str(plan['generated_at'])[:10]),
        esc(f'{da["newest"]} ({da["days_since_newest"]} days before the report)' if da.get('newest') else 'no dated data'),
        esc(f'{plan["counts"]["findings"]} flagged ({plan["counts"]["flagged_rows"]} rows), {plan["counts"]["lab_attention"]} outside a lab range')]]))
    chips = []
    for c in plan['coverage']:
        cls = 'meas' if c['state'] == 'measured' else 'none'
        tip = '; '.join(f'{m["name"]}: {m["state"]}' for m in c['modules'])
        chips.append(f'<span class="hpi-chip {cls}" title="{esc(tip)}">{esc(c["pipeline_id"])} {esc(c["name"])}: '
                     f'{esc(c["state"] if c["state"] != "measured" else (c["newest"] or "undated"))}'
                     f'{" · " + str(c["flagged"]) + " flagged" if c["flagged"] else ""}</span>')
    chips.append(f'<span class="hpi-chip hf">Health Flo: {"results" if plan["health_present"] else "no results"}</span>')
    out.append('<div class="hpi-h">Data coverage (hover for each module)</div><div class="hpi-chips">' + ''.join(chips) + '</div>')
    alerts = [f for f in plan['priority'] if f['class'] == 'lab_attention']
    if alerts:
        out.append('<div class="hpi-h">Needs attention</div>' + ''.join(
            f'<div class="hpi-alert"><b>{esc(f["title"])}</b> {_v(f["observation"]["value"], f["observation"]["unit"])} on '
            f'{esc(f["observation"]["date"])}, {esc((f.get("external_reference") or {}).get("check") or "")}: worth showing to '
            f'the team doctor.</div>' for f in alerts))
    ov = coach.get('overview') or {}
    if ov.get('plain_english'):
        out.append('<div class="hpi-h">Coach briefing</div><div class="hpi-brief">'
                   + ''.join(f'<p>{esc(p)}</p>' for p in ov['plain_english'].split('\n') if p.strip()) + '</div>')
        if ov.get('first_priority'):
            out.append(f'<div class="hpi-first"><b>First priority this week:</b> {esc(ov["first_priority"])}</div>')
        if ov.get('main_uncertainty'):
            out.append(f'<p class="note"><b>Main uncertainty:</b> {esc(ov["main_uncertainty"])}</p>')
    else:
        out.append('<p class="note">No AI briefing (the AI answer was unavailable). The findings below are the measured facts.</p>')
    # 2. Priority findings
    out.append('<h2 id="priority">Priority findings</h2><p class="note">Chosen by the server, not by the AI: anything outside a '
               'lab range first, then the clearest change in each pipeline. Grey box = measured facts; below it, what it may mean.</p>')
    expl = {p.get('finding_id'): p for p in coach.get('priority_findings') or []}
    for n, f in enumerate(plan['priority'], 1):
        p = expl.get(f['finding_id']) or {}
        st = STATUS_WORDS.get(p.get('interpretation_status'), '')
        head = p.get('headline') or f['title']
        out.append(f'<div class="hpi-f" id="{esc(f["finding_id"])}"><h3>{n}. {esc(head)}</h3>'
                   f'<div class="hpi-meta">{esc(PIPE_NAMES.get(f["pipeline_id"], f["pipeline_id"]))} · {esc(f["title"])} · '
                   f'{esc(CLASS_WORDS.get(f["class"], f["class"]))} · {_rel(f)}'
                   f'{" · <span class=tag>" + esc(st) + "</span>" if st else ""}'
                   f'{" · evidence " + esc(p["evidence_strength"]) if p.get("evidence_strength") else ""}</div>'
                   + fact_html(f))
        if p:
            alts = p.get('alternatives') or []
            out.append('<div class="hpi-b">'
                       + f'<p><b>In plain English:</b> {esc(p.get("plain_english", ""))}</p>'
                       + (f'<p><b>Other explanations:</b> {esc("; ".join(alts))}</p>' if alts else '')
                       + (f'<p><b>What to do:</b> {esc(p["action"])}</p>' if p.get('action') else '')
                       + (f'<p><b>How we will know:</b> {esc(p["next_check"])}</p>' if p.get('next_check') else '')
                       + '</div>')
        elif f.get('plain'):
            out.append(f'<div class="hpi-b"><p><b>In plain English:</b> {esc(f["plain"])}</p></div>')
        out.append(_why(f, [k.strip('[]').replace('ref:', '') for k in p.get('research_ids') or []]) + '</div>')
    # 3. Optimization opportunities
    opps = coach.get('optimization_opportunities') or []
    out.append('<h2 id="opportunities">Optimization opportunities</h2>')
    if opps:
        out.append(''.join(f'<div class="hpi-f"><h3>{esc(o.get("title", ""))}</h3>{_chips(o.get("finding_ids"), by_id)}'
                           f'<div class="hpi-b"><p>{esc(o.get("opportunity", ""))}</p><p><b>How:</b> {esc(o.get("how", ""))}</p>'
                           f'<p><b>Track:</b> {esc(o.get("measure", ""))}</p></div></div>' for o in opps))
    else:
        out.append('<p class="note">None written.</p>')
    # 4. Integrated timeline
    out.append('<h2 id="timeline">Integrated timeline</h2><p class="note">When each priority finding was measured, newest first. '
               'Findings weeks apart are not treated as the same period.</p>')
    rows = sorted(plan['priority'], key=lambda f: str(f['observation']['date'] or ''), reverse=True)
    out.append(table(['Date', 'Source', 'Finding', 'Result'], [[
        esc(f['observation']['date'] or 'undated'), esc(PIPE_NAMES.get(f['pipeline_id'], f['pipeline_id'])), esc(f['title']),
        esc(str(f['comparison']['flag'] or '').replace('_', ' ')) + f' · {_v(f["observation"]["value"], f["observation"]["unit"])}']
        for f in rows]))
    pats = coach.get('integrated_patterns') or []
    if pats:
        out.append('<div class="hpi-h">Patterns across pipelines</div>')
        for pt in pats:
            out.append(f'<div class="hpi-f"><h3>{esc(pt.get("title", ""))}</h3>'
                       + (f'<div class="hpi-meta">Supports: {_chips(pt.get("agreeing_ids") or pt.get("finding_ids"), by_id)}</div>')
                       + (f'<div class="hpi-meta">Points the other way: {_chips(pt.get("conflicting_ids"), by_id)}</div>'
                          if pt.get('conflicting_ids') else '')
                       + f'<div class="hpi-b"><p><b>Timing:</b> {esc(pt.get("time_basis", ""))}</p>'
                       f'<p><b>Possible explanation:</b> {esc(pt.get("possible_explanation", ""))}</p>'
                       + (f'<p><b>Other explanations:</b> {esc("; ".join(pt.get("alternatives") or []))}</p>' if pt.get('alternatives') else '')
                       + f'<p><b>What would tell them apart:</b> {esc(pt.get("what_would_discriminate", ""))}</p></div></div>')
    # 5. Actions
    acts = coach.get('actions') or []
    out.append('<h2 id="actions">Actions: now, later, monitor</h2><p class="note">Options for the coach to adapt and approve, '
               'not prescriptions. Anything about a lab result goes through the team doctor.</p>')
    for hz, label in (('now', 'Do now (this week)'), ('later', 'Later (coming weeks and months)'), ('monitor', 'Monitor')):
        items = [a for a in acts if a.get('horizon') == hz]
        if not items:
            continue
        out.append(f'<div class="hpi-h">{esc(label)}</div>' + '<table class="hpi-act"><thead><tr><th>Who decides</th><th>Action</th>'
                   '<th>Based on</th><th>Track and re-check</th><th>Stop or refer if</th></tr></thead><tbody>' + ''.join(
                       f'<tr><td>{esc(ACTION_TYPES.get(a.get("type"), a.get("type")))}</td><td>{esc(a.get("action", ""))}'
                       + (f'<br><span class="hpi-meta">General guidance: {esc(a["general_guidance"])}</span>' if a.get('general_guidance') else '')
                       + f'</td><td>{_chips(a.get("linked_findings"), by_id)}</td><td>{esc(a.get("monitor", ""))}<br>'
                       f'<span class="hpi-meta">{esc(a.get("reevaluation", ""))}</span></td><td>{esc(a.get("stop_or_escalate", ""))}</td></tr>'
                       for a in items) + '</tbody></table>')
    if not acts:
        out.append('<p class="note">No actions written.</p>')
    # every flagged finding, once
    out.append('<h2 id="all-findings">All flagged findings</h2><p class="note">Every flagged finding appears once. The same sample '
               'shown in two pipelines is marked; EEG channel rows are grouped by measurement.</p>')
    for c in plan['coverage'] + [{'pipeline_id': 'HF', 'name': 'Health Flo'}]:
        fs = [f for f in plan['priority'] + plan['others'] if f['pipeline_id'] == c['pipeline_id']]
        if not fs:
            continue
        out.append(f'<details><summary>{esc(c["pipeline_id"] if c["pipeline_id"] != "HF" else "")} {esc(c["name"])} ({len(fs)})</summary>'
                   + table(['Finding', 'Date', 'Value', 'Usual', 'z', 'Baseline', 'Note'], [[
                       esc(f['title']) + (' <span class="tag">priority</span>' if f in plan['priority'] else ''),
                       esc(f['observation']['date'] or ''), _v(f['observation']['value'], f['observation']['unit']),
                       f'{_v(f["personal_reference"]["low"])} to {_v(f["personal_reference"]["high"])}',
                       num(float(f['comparison']['z']), 3) if f['comparison']['z'] is not None else '',
                       esc(f['interpretability']['baseline_reliability']),
                       esc(('same sample as ' + ', '.join(PIPE_NAMES.get(x, x) for x in f['relationships']['also_seen_in']))
                           if f['relationships'].get('also_seen_in') else '')] for f in fs]) + '</details>')
    return ''.join(out)


def render_traceability(plan: dict, validation: dict, coach_meta: dict) -> str:
    rows = []
    for k, c in validation['checks'].items():
        rows.append([esc(k.replace('_', ' ')), '<span class="hpi-pass">passed</span>' if c['passed']
                     else '<span class="hpi-fail">failed</span>', esc('; '.join(c['problems'])[:600])])
    rel = {}
    for f in plan['priority'] + plan['others']:
        r = f['interpretability']['baseline_reliability']
        rel[r] = rel.get(r, 0) + 1
    return ('<h3>Publish checks</h3>' + table(['Check', 'Result', 'Problems'], rows)
            + ('<p class="note">Notes: ' + esc('; '.join(validation['warnings'])) + '</p>' if validation['warnings'] else '')
            + '<h3>Coverage and reliability</h3>' + table(['Pipeline', 'State', 'Reports', 'Dates', 'Flagged', 'Not measured modules'], [[
                esc(c['pipeline_id'] + ' ' + c['name']), esc(c['state']), esc(c['reports']),
                esc(f'{c["oldest"]} to {c["newest"]}' if c['newest'] else 'undated'), esc(c['flagged']),
                esc(', '.join(f'{m["name"]} ({m["state"]})' for m in c['modules'] if m['state'] != 'measured'))] for c in plan['coverage']])
            + '<p class="note">Baseline reliability of the flagged findings: '
            + esc(', '.join(f'{k} {v}' for k, v in sorted(rel.items()))) + '. Preliminary = two earlier sessions.</p>'
            + table(['Field', 'Value'], [[esc(k), esc(v)] for k, v in [
                ('Report plan', plan['schema']), ('Coach report schema', coach_meta.get('schema')),
                ('Coach report model', coach_meta.get('model') or 'none'), ('Attempts', coach_meta.get('attempts')),
                ('Publish status', validation['status']),
                ('Same-sample groups across pipelines', plan['counts']['shared_origin_groups'])]]))
