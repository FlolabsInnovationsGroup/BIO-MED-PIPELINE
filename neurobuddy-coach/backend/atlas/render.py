"""HTML rendering for Atlas reports. Self-contained pages (inline CSS and SVG, no scripts).

Every report carries the eight sections required by the specification (section 09):
1 identity and source, 2 protocol/parameters/QC, 3 values and charts, 4 baseline,
5 elevated/reduced metrics, 6 context and limitations, 7 method and provenance, 8 evidence IDs.
"""
from __future__ import annotations

import html as _html
import math

FLAG_TEXT = {
    'above_personal_range': 'Elevated (above personal range)',
    'below_personal_range': 'Reduced (below personal range)',
    'within_range_higher': 'Within range (higher than reference)',
    'within_range_lower': 'Within range (lower than reference)',
    'within_range': 'Within range',
    'not_established': 'Baseline not established',
    'not_available': 'Metric not available',
    'not_compared_quality': 'Not compared (quality)',
    'no_variance': 'No baseline variance (z not computed)',
    'descriptive': 'Descriptive only',
}

CSS = """
body{font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#0b1020;color:#e6e9f2}
main{max-width:1040px;margin:0 auto;padding:28px}
a{color:#8fb4ff}a:visited{color:#b39dff}
.research-cite{text-decoration:none;white-space:nowrap}.research-cite:hover{text-decoration:underline}.research-list{margin-top:10px;border-top:1px solid #2a3350;padding-top:8px}.research-list h4{margin:0 0 4px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:#a7b0cf}.research-list ol{margin:0;padding-left:20px}.research-list li{font-size:12px;color:#c8cfe6;margin:3px 0}
h1{font-size:24px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 10px;border-bottom:1px solid #2a3350;padding-bottom:6px}
.eyebrow{font-size:11px;letter-spacing:.12em;color:#8b95b5;text-transform:uppercase}
table{border-collapse:collapse;width:100%;margin:6px 0}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #222a44;vertical-align:top}
th{color:#a7b0cf;font-weight:600;font-size:12px}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:#1c2440}
.up{background:#4a1d24;color:#ffb3bd}.down{background:#1d2f4a;color:#b3d4ff}.ok{background:#173a2a;color:#a9f0c8}
.note{color:#a7b0cf}.cutoff{border:1px solid #f87171;color:#fecaca;padding:10px;border-radius:8px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px}
.card{background:#121a33;border:1px solid #222a44;border-radius:8px;padding:10px}
svg{background:#0f1730;border-radius:8px;width:100%;height:auto}
code{font-size:12px;color:#c8cfe6}
"""


def esc(v) -> str:
    return _html.escape('' if v is None else str(v), quote=True)


def num(v, digits=4) -> str:
    if v is None:
        return 'Not available'
    if isinstance(v, float):
        if not math.isfinite(v):
            return 'Not available'
        return f'{v:.{digits}g}' if abs(v) >= 1e-3 or v == 0 else f'{v:.3e}'
    return str(v)


def range_text(lo, hi) -> str:
    """Personal range as text; an edge too wide to be finite reads 'no upper limit'."""
    if lo is None and hi is None:
        return '-'
    return f'{num(lo) if lo is not None else "no lower limit"} to {num(hi) if hi is not None else "no upper limit"}'


def flag_tag(flag: str) -> str:
    cls = 'up' if flag == 'above_personal_range' else 'down' if flag == 'below_personal_range' else 'ok' if flag.startswith('within') else ''
    return f'<span class="tag {cls}">{esc(FLAG_TEXT.get(flag, flag))}</span>'


def page(title: str, body: str) -> str:
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{esc(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>')


def table(header: list[str], rows: list[list[str]]) -> str:
    head = ''.join(f'<th>{esc(h)}</th>' for h in header)
    body = ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in r) + '</tr>' for r in rows)
    return f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def kv(pairs: list[tuple[str, object]]) -> str:
    return table(['Field', 'Value'], [[esc(k), esc(v)] for k, v in pairs])


def nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    """About n round tick values covering [lo, hi] (1, 2, 2.5 or 5 x 10^k steps)."""
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return []
    raw = (hi - lo) / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    t, out = math.ceil(lo / step) * step, []
    while t <= hi + 1e-9 * step and len(out) < 12:
        out.append(round(t, 10))
        t += step
    return out


def line_svg(points: list[tuple[float, float]], *, title: str, x_label: str, y_label: str,
             markers: list[tuple[float, float]] | None = None, band: tuple[float, float] | None = None,
             max_points: int = 2000, dots: bool = False,
             overlays: list[list[tuple[float, float]]] | None = None) -> str:
    """Simple line chart with y-axis ticks. overlays: extra dashed lines (for example a fitted curve). Points are downsampled by stride (never smoothed or invented).
    A band much wider than the data is clipped to the chart and the clipping is stated, so it never squashes the data."""
    if not points:
        return '<p class="note">No data to plot.</p>'
    if len(points) > max_points:
        stride = math.ceil(len(points) / max_points)
        points = points[::stride]
    w, h, pad, left = 900, 260, 46, 70
    over = [o for o in overlays or [] if o]
    xs = [p[0] for p in points] + [m[0] for m in markers or []] + [p[0] for o in over for p in o]
    data_ys = [p[1] for p in points] + [m[1] for m in markers or []] + [p[1] for o in over for p in o]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(data_ys), max(data_ys)
    clipped = False
    if band:
        span = max(y1 - y0, abs(y1) * 0.05, 1e-9)
        lo_lim, hi_lim = y0 - span, y1 + span
        lo_b = band[0] if band[0] is not None else -math.inf
        hi_b = band[1] if band[1] is not None else math.inf
        b0, b1 = max(lo_b, lo_lim), min(hi_b, hi_lim)
        clipped = b0 > lo_b or b1 < hi_b
        y0, y1 = min(y0, b0), max(y1, b1)
        band = (b0, b1)
    if x1 == x0:
        x1 = x0 + 1
    if y1 == y0:
        y0, y1 = y0 - 1, y1 + 1
    sx = lambda x: left + (x - x0) / (x1 - x0) * (w - left - pad)
    sy = lambda y: h - pad - (y - y0) / (y1 - y0) * (h - 2 * pad)
    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}"><title>{esc(title)}</title>']
    for t in nice_ticks(y0, y1):
        parts.append(f'<line x1="{left}" x2="{w - pad}" y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="#222a44" stroke-width="1"/>'
                     f'<text x="{left - 6}" y="{sy(t) + 4:.1f}" fill="#8b95b5" font-size="11" text-anchor="end">{num(t)}</text>')
    if band:
        parts.append(f'<rect x="{left}" y="{sy(band[1]):.1f}" width="{w - left - pad}" height="{max(1, sy(band[0]) - sy(band[1])):.1f}" fill="#1f6f4a" opacity=".25"/>')
    path = ' '.join(f'{sx(x):.1f},{sy(y):.1f}' for x, y in points)
    parts.append(f'<polyline fill="none" stroke="#7fb2ff" stroke-width="1.2" points="{path}"/>')
    for o in over:
        op = ' '.join(f'{sx(x):.1f},{sy(y):.1f}' for x, y in o)
        parts.append(f'<polyline fill="none" stroke="#f2c94c" stroke-width="1.4" stroke-dasharray="6 4" points="{op}"/>')
    if dots:
        for x, y in points:
            parts.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3" fill="#7fb2ff"/>')
    for x, y in markers or []:
        parts.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="5" fill="#ff8a9a"/>')
    parts.append(f'<text x="{left}" y="{h - 10}" fill="#8b95b5" font-size="12">{esc(x_label)}: {num(x0)} to {num(x1)}</text>')
    parts.append(f'<text x="{left}" y="18" fill="#8b95b5" font-size="12">{esc(y_label)}'
                 + (' (personal range extends beyond the chart)' if clipped else '') + '</text>')
    parts.append('</svg>')
    return ''.join(parts)


def multi_line_svg(series: list[dict], *, title: str, x_label: str, y_label: str,
                   band: tuple[list[tuple[float, float]], list[tuple[float, float]]] | None = None) -> str:
    """Several lines on shared axes (series: {points, label, color}); optional shaded band (lower, upper points)."""
    series = [s for s in series if s.get('points')]
    if not series:
        return '<p class="note">No data to plot.</p>'
    w, h, pad = 900, 280, 46
    pts = [p for s in series for p in s['points']] + ([p for side in band for p in side] if band else [])
    xs, ys = [p[0] for p in pts], [float(p[1]) for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    x1 = x1 if x1 != x0 else x0 + 1
    y0, y1 = (y0 - 1, y1 + 1) if y1 == y0 else (y0, y1)
    sx = lambda x: pad + (x - x0) / (x1 - x0) * (w - 2 * pad)
    sy = lambda y: h - pad - (float(y) - y0) / (y1 - y0) * (h - 2 * pad)
    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}"><title>{esc(title)}</title>']
    if band:
        lo, hi = band
        poly = ' '.join(f'{sx(x):.1f},{sy(y):.1f}' for x, y in list(hi) + list(reversed(lo)))
        parts.append(f'<polygon points="{poly}" fill="#7fb2ff" opacity=".18"/>')
    for s in series:
        path = ' '.join(f'{sx(x):.1f},{sy(y):.1f}' for x, y in s['points'])
        parts.append(f'<polyline fill="none" stroke="{esc(s.get("color", "#7fb2ff"))}" stroke-width="1.8" points="{path}"/>')
    lx = pad
    for s in series:
        if s.get('label') == '':                                               # the same line after a gap
            continue
        parts.append(f'<rect x="{lx}" y="26" width="14" height="4" fill="{esc(s.get("color", "#7fb2ff"))}"/>'
                     f'<text x="{lx + 18}" y="32" fill="#c8cfe6" font-size="12">{esc(s.get("label", ""))}</text>')
        lx += 30 + 7 * len(str(s.get('label', '')))
    parts.append(f'<text x="{pad}" y="{h - 10}" fill="#8b95b5" font-size="12">{esc(x_label)}: {num(x0)} to {num(x1)}</text>')
    parts.append(f'<text x="{pad}" y="16" fill="#8b95b5" font-size="12">{esc(y_label)}: {num(y0)} to {num(y1)}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def _frame(w, h, title):
    return [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}"><title>{esc(title)}</title>']


def scatter_svg(points: list[tuple[float, float, str]], *, title: str, x_label: str, y_label: str,
                quadrants: tuple[str, str, str, str] | None = None) -> str:
    """Dots (x, y, label); axes cross at 0 when quadrants are given (labels: top-left, top-right, bottom-left, bottom-right).
    The newest point (last) is drawn larger."""
    if not points:
        return '<p class="note">No data to plot.</p>'
    w, h, pad, left = 900, 320, 46, 70
    m = max([abs(x) for x, _, _ in points] + [abs(y) for _, y, _ in points] + [1.0]) * 1.15
    x0, x1, y0, y1 = (-m, m, -m, m) if quadrants else (min(p[0] for p in points), max(p[0] for p in points),
                                                         min(p[1] for p in points), max(p[1] for p in points))
    x1, y1 = (x1 if x1 != x0 else x0 + 1), (y1 if y1 != y0 else y0 + 1)
    sx = lambda x: left + (x - x0) / (x1 - x0) * (w - left - pad)
    sy = lambda y: h - pad - (y - y0) / (y1 - y0) * (h - 2 * pad)
    parts = _frame(w, h, title)
    if quadrants:
        parts.append(f'<line x1="{sx(0):.1f}" x2="{sx(0):.1f}" y1="{pad}" y2="{h - pad}" stroke="#3a4466"/>'
                     f'<line x1="{left}" x2="{w - pad}" y1="{sy(0):.1f}" y2="{sy(0):.1f}" stroke="#3a4466"/>')
        for (qx, qy, anchor), lab in zip([(left + 6, pad + 14, 'start'), (w - pad - 6, pad + 14, 'end'),
                                         (left + 6, h - pad - 6, 'start'), (w - pad - 6, h - pad - 6, 'end')], quadrants):
            parts.append(f'<text x="{qx}" y="{qy}" fill="#8b95b5" font-size="12" text-anchor="{anchor}">{esc(lab)}</text>')
    for k, (x, y, lab) in enumerate(points):
        last = k == len(points) - 1
        parts.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="{6 if last else 3.5}" fill="{"#ff8a9a" if last else "#7fb2ff"}">'
                     f'<title>{esc(lab)}</title></circle>')
    parts.append(f'<text x="{left}" y="{h - 10}" fill="#8b95b5" font-size="12">{esc(x_label)}</text>'
                 f'<text x="{left}" y="18" fill="#8b95b5" font-size="12">{esc(y_label)}</text></svg>')
    return ''.join(parts)


def heatmap_svg(rows: list[str], cols: list[str], cells: dict, *, title: str, note: str = '',
                colors: tuple[str, str] = ('#5b8cff', '#ff6b6b')) -> str:
    """cells[(row, col)] = value in -3..3 (z). colors = (below usual, above usual); empty = no value."""
    if not rows or not cols:
        return '<p class="note">No data to plot.</p>'
    cw, rh, left, top = max(14, min(60, 760 // max(1, len(cols)))), 22, 190, 34
    w, h = left + cw * len(cols) + 20, top + rh * len(rows) + 30
    parts = _frame(w, h, title)
    for j, c in enumerate(cols):
        if len(cols) <= 14 or j % max(1, len(cols) // 10) == 0:
            parts.append(f'<text x="{left + j * cw + cw / 2:.1f}" y="{top - 8}" fill="#8b95b5" font-size="10" text-anchor="middle">{esc(c)}</text>')
    for i, r in enumerate(rows):
        parts.append(f'<text x="{left - 6}" y="{top + i * rh + 15}" fill="#c8cfe6" font-size="11" text-anchor="end">{esc(r)}</text>')
        for j, c in enumerate(cols):
            v = cells.get((r, c))
            if v is None:
                fill, op = '#222a44', 1
            else:
                z = max(-3.0, min(3.0, float(v)))
                fill, op = (colors[1] if z > 0 else colors[0]), 0.15 + 0.85 * abs(z) / 3
            parts.append(f'<rect x="{left + j * cw}" y="{top + i * rh}" width="{cw - 2}" height="{rh - 2}" fill="{fill}" '
                         f'opacity="{op:.2f}"><title>{esc(r)} {esc(c)}: {num(v)}</title></rect>')
    parts.append(f'<text x="{left}" y="{h - 8}" fill="#8b95b5" font-size="11">{esc(note)}</text></svg>')
    return ''.join(parts)


def bars_svg(bars: list[tuple[str, float]], *, title: str, y_label: str, line: float | None = None) -> str:
    """Vertical bars (label, value) with y ticks; optional dashed reference line."""
    bars = [(l, float(v)) for l, v in bars if v is not None]
    if not bars:
        return '<p class="note">No data to plot.</p>'
    w, h, pad, left = 900, 260, 46, 70
    y1 = max([v for _, v in bars] + [line or 0, 1e-9]) * 1.1
    bw = (w - left - pad) / len(bars)
    sy = lambda y: h - pad - y / y1 * (h - 2 * pad)
    parts = _frame(w, h, title)
    for t in nice_ticks(0, y1):
        parts.append(f'<line x1="{left}" x2="{w - pad}" y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="#222a44"/>'
                     f'<text x="{left - 6}" y="{sy(t) + 4:.1f}" fill="#8b95b5" font-size="11" text-anchor="end">{num(t)}</text>')
    for k, (lab, v) in enumerate(bars):
        x = left + k * bw
        parts.append(f'<rect x="{x + bw * 0.15:.1f}" y="{sy(v):.1f}" width="{bw * 0.7:.1f}" height="{max(0.5, sy(0) - sy(v)):.1f}" '
                     f'fill="#7fb2ff"><title>{esc(lab)}: {num(v)}</title></rect>')
        if len(bars) <= 24:
            parts.append(f'<text x="{x + bw / 2:.1f}" y="{h - pad + 14}" fill="#8b95b5" font-size="10" text-anchor="middle">{esc(lab)}</text>')
    if line is not None:
        parts.append(f'<line x1="{left}" x2="{w - pad}" y1="{sy(line):.1f}" y2="{sy(line):.1f}" stroke="#f2c94c" stroke-dasharray="6 4"/>')
    parts.append(f'<text x="{left}" y="18" fill="#8b95b5" font-size="12">{esc(y_label)}</text></svg>')
    return ''.join(parts)


def sleep_raster_svg(nights: list[tuple[str, float, float]], *, title: str) -> str:
    """One row per night: bar from bedtime to wake time on an 18:00 -> 18:00 clock (minutes after 18:00)."""
    if not nights:
        return '<p class="note">No data to plot.</p>'
    w, rh, left, top, span = 900, 16, 90, 30, 1440.0
    h = top + rh * len(nights) + 26
    sx = lambda m: left + m / span * (w - left - 20)
    parts = _frame(w, h, title)
    for hh in range(0, 25, 3):
        x = sx(hh * 60)
        parts.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{top - 4}" y2="{h - 22}" stroke="#222a44"/>'
                     f'<text x="{x:.1f}" y="{top - 8}" fill="#8b95b5" font-size="10" text-anchor="middle">{(18 + hh) % 24:02d}:00</text>')
    for i, (d, b, e) in enumerate(nights):
        y = top + i * rh
        parts.append(f'<text x="{left - 6}" y="{y + 11}" fill="#c8cfe6" font-size="10" text-anchor="end">{esc(d)}</text>'
                     f'<rect x="{sx(b):.1f}" y="{y + 2}" width="{max(1, sx(e) - sx(b)):.1f}" height="{rh - 4}" fill="#7fb2ff"/>')
    parts.append(f'<text x="{left}" y="{h - 6}" fill="#8b95b5" font-size="11">Bars: bedtime to wake time, one row per night '
                 '(clock from 18:00 to 18:00).</text></svg>')
    return ''.join(parts)


def evidence_table(rows: list[dict]) -> str:
    return table(['Evidence ID', 'Metric', 'Value', 'Baseline', 'Delta', 'Delta %', 'z', 'Flag', 'Quality', 'Baseline version'],
                 [[f'<code>{esc(r["evidence_id"])}</code>', esc(r['label']), f'{esc(r.get("censored") or num(r["value"]))} {esc(r["unit"])}',
                   num(r.get('baseline')), num(r.get('delta')), num(r.get('delta_pct')), num(r.get('z')),
                   flag_tag(r['flag']), esc(r['quality']), f'<code>{esc(r.get("baseline_version") or "")}</code>']
                  for r in rows])


def stats_block(*, threshold_sd: float, min_sessions: int, log_metrics: list[str], excluded: list[dict] | None,
                mode: str) -> str:
    """The statistical rules applied to this report (spec section 12), stated in the report itself."""
    rows = [
        ('Reference model', 'Mean and sample standard deviation of the athlete\'s own earlier sessions (ddof = 1, '
                            'degrees of freedom = n - 1).'),
        ('Log-scale metrics', (', '.join(log_metrics) + ': modelled as ln(value); the reference and range are reported '
                               'back-transformed (geometric mean).') if log_metrics else 'none'),
        ('Minimum sessions', f'{min_sessions} valid compatible sessions per metric. Fewer: the baseline reads "building" '
                             'and nothing is flagged. Every earlier compatible session dated before the test is used (no upper '
                             'limit); one test per comparison. With few sessions the SD itself is uncertain: from 2 sessions it '
                             'rests on 1 degree of freedom and is often smaller than the true day-to-day spread, so the range can '
                             'be narrow. Each added baseline makes the range more reliable.'),
        ('Flag threshold', f'±{threshold_sd:g} SD (configurable working hypothesis, not a validated clinical cut-off).'),
        ('Zero or no variance', 'z is not computed and nothing is flagged; no division by zero.'),
        ('Percent change', 'Only where the reference is a meaningful non-zero denominator.'),
        ('Independence', 'Each session counts once. The same input file on two shelves is excluded as a duplicate, and '
                         'overlapping windows of one recording are never used as separate baseline sessions.'),
        ('Leakage', 'Test sessions are never part of their own reference.'),
    ]
    if mode != 'comparison':
        rows = [('Mode', 'Single dataset: descriptive only, no baseline statistics apply.')] + rows[3:4]
    out = '<h3>Statistical method</h3>' + kv(rows)
    if excluded:
        out += '<p class="note">Excluded inputs: ' + '; '.join(f'{esc(x.get("label"))} ({esc(x.get("reason"))})' for x in excluded) + '.</p>'
    return out


def _day(v) -> int | None:
    """Day number of an ISO date (YYYY-MM-DD...), or None."""
    from datetime import date
    try:
        return date.fromisoformat(str(v)[:10]).toordinal()
    except (TypeError, ValueError):
        return None


def trend_chart(tr: dict) -> str:
    """Baseline sessions against their dates (session order only when a date is missing), test session(s) as red
    dots, personal range (prediction interval) as a green band."""
    hist = [(d, v) for d, v in tr['history']]
    pts_raw = [(d, v) for d, v in hist if v is not None]
    if not pts_raw and not tr['tests']:
        return ''
    if len(pts_raw) < 2:   # one point is not a trend; say so instead of drawing an empty chart
        return (f'<p class="note">{esc(tr["label"])}: no trend chart, only {len(pts_raw)} numeric baseline value(s)'
                + (' (censored or missing results are not plotted).' if len(hist) > len(pts_raw) else '.') + '</p>')
    tests = [(d, v) for d, v in tr['tests'] if v is not None]
    days = [_day(d) for d, _ in pts_raw + tests]
    by_date = all(d is not None for d in days)
    if by_date:
        d0 = min(days)
        pts = [(_day(d) - d0, v) for d, v in pts_raw]
        markers = [(_day(d) - d0, v) for d, v in tests]
        first = min(pts_raw + tests, key=lambda x: _day(x[0]))[0]
        x_label = f'Days since {str(first)[:10]}'
    else:
        n = len(hist)
        pts = [(i, v) for i, (_, v) in enumerate(hist) if v is not None]
        markers = [(n + i, v) for i, (_, v) in enumerate(tests)]
        x_label = 'Session (baseline, then test; dates missing, so spacing is not to time)'
    label = f'{tr["label"]} ({tr["unit"]})'
    return (line_svg(pts or markers, title=f'{tr["label"]}: baseline sessions and test', x_label=x_label,
                     y_label=label, markers=markers, band=tr.get('band'), dots=True)
            + f'<p class="note">{esc(tr["label"])}: blue = {len(pts)} baseline session(s)'
              + (f' from {esc(hist[0][0])} to {esc(hist[-1][0])}' if hist else '')
              + '; red dot(s) = test; green band = personal range.' + _z_text(tr)
              + (f' {esc(tr["caption"])}' if tr.get('caption') else '') + '</p>')


def _z_text(tr: dict) -> str:
    zs = [z for z in tr.get('z') or [] if z is not None]
    if not zs:
        return ''
    return ' Test z score: ' + ', '.join(f'{z:+.2f}' for z in zs) + ' (SD units from the personal mean).'


def cross_reference_block(rows: list[dict]) -> str:
    """Resting HRV and RHR from P01 Physiological / HRV, as P01 reported them (no re-entry, no recalculation)."""
    head = ('<h3>From P01 Physiological / HRV (resting HRV and resting heart rate)</h3>'
            '<p class="note">Taken from this athlete\'s P01 HRV reports so nothing is typed twice. Values, personal ranges '
            'and z scores are P01\'s own (RR intervals, Task Force 1996 methods); P05 does not recalculate them.</p>')
    if not rows:
        return head + ('<p class="note">No P01 HRV reports for this athlete yet. Upload RR intervals or ECG in P01 '
                       'Physiological / HRV and they appear here.</p>')
    by_metric: dict[str, list] = {}
    for r in rows:
        by_metric.setdefault(r['metric_id'], []).append(r)
    out = [head, table(['Date', 'Value', 'Result', 'P01 personal range', 'z', 'P01 flag', 'P01 report'],
                       [[esc(r.get('date') or ''), esc(r['label']), f'{num(r["value"])} {esc(r["unit"])}',
                         range_text(r.get('baseline_low'), r.get('baseline_high')),
                         num(r.get('z')), esc(FLAG_TEXT.get(r.get('flag'), r.get('flag') or '')),
                         f'<a href="{esc(r["report_url"])}">{esc(r["report_title"])}</a>'
                         + (' (synthetic)' if r.get('synthetic') and 'synthetic' not in r['report_title'].lower() else '')]
                        for r in rows])]
    for mid in ('hrv.rmssd_ms', 'hr.resting_bpm'):
        pts = by_metric.get(mid) or []
        if len(pts) >= 2:
            out.append(line_svg([(i, r['value']) for i, r in enumerate(pts)], title=f'P01 {pts[0]["label"]} by session',
                                x_label='P01 session (oldest first)', y_label=f'{pts[0]["label"]} ({pts[0]["unit"]})',
                                markers=[(len(pts) - 1, pts[-1]['value'])]))
            out.append(f'<p class="note">P01 {esc(pts[0]["label"])}: {len(pts)} session(s) from {esc(pts[0].get("date") or "")} '
                       f'to {esc(pts[-1].get("date") or "")}; red dot = latest.</p>')
    return ''.join(out)
