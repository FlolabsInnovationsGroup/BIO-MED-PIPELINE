/* Athlete Visualization Buddy (owner 2026-12-15 20:00Z).
   "Emphasis on the interpretation of the numbers, but a focus on the visualization so a coach can see the direction of the
   athlete ... across all of the pipelines", and "most of all showing continuity over time".
   One athlete at a time (team > athlete folders on the left):
     1. what the numbers say overall (one plain paragraph + the direction totals)
     2. continuity over time: every pipeline on one shared date axis, each session a mark (baseline, test, flags)
     3. direction by pipeline: one tile per pipeline with its headline measure over time and a plain reading
     4. drill-down: every measure of a pipeline as a small chart over its sessions, with its own sentence, or as a table
   Numbers come from GET /api/v3/viz/athletes/{id} (backend/atlas/viz.py). Nothing is calculated here except positions
   on the screen. Flags are the pipelines' own ±3 SD rule; "flagged together" means "may be related to", never a cause. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const STORE = 'atlas.viz';
  const saved = (() => { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } })();
  const V = {day: null, links: false, dir: null, sel: saved.sel || null, data: null, pipe: null, range: saved.range || 'all', filter: 'all', table: false, more: 0};
  const remember = () => { try { localStorage.setItem(STORE, JSON.stringify({sel: V.sel, range: V.range})); } catch {} };

  // Colours: status steps (outside / near / within) and direction steps; each always comes with a symbol and a word.
  const ST = {outside: {c: '#dc3c3d', w: 'Outside personal range', s: '!'}, near: {c: '#fbb315', w: 'Close to the edge', s: '~'},
    within: {c: '#0aac23', w: 'Inside personal range', s: '✓'}, none: {c: '#7d8aa6', w: 'No comparison yet', s: '·'}};
  const DIR = {improving: {c: '#0aac23', a: '▲', w: 'Improving'}, declining: {c: '#f18a59', a: '▼', w: 'Declining'},
    rising: {c: '#338ced', a: '↑', w: 'Rising (context)'}, falling: {c: '#338ced', a: '↓', w: 'Falling (context)'},
    steady: {c: '#9c9c9c', a: '●', w: 'About usual'}, unknown: {c: '#5d6a87', a: '·', w: 'No comparison yet'}};
  const BASE_C = '#8f9bb8';

  async function api(path) {
    const res = await fetch('/api' + path, {cache: 'no-store'});
    const body = await res.json().catch(() => null);
    if (!res.ok) { const d = body?.detail; throw new Error(typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`); }
    return body;
  }
  function fail(e) { console.error(e); $('vz-main').innerHTML = `<div class="panel"><p class="error-text">${esc(e.message)}</p></div>`; }
  const safe = fn => Promise.resolve().then(fn).catch(fail);

  const nice = v => {
    if (v == null || !isFinite(v)) return '–';
    const a = Math.abs(v);
    if (a === 0) return '0';
    if (a >= 1000) return Math.round(v).toLocaleString('en');
    if (a >= 1e-3) return String(Number(v.toPrecision(3)));
    return v.toExponential(2);
  };
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const day = s => { const [y, m, d] = s.split('-').map(Number); return Date.UTC(y, m - 1, d); };
  const fmt = s => { if (!s) return 'no date'; const [y, m, d] = s.split('-').map(Number); return `${d} ${MON[m - 1]} ${y}`; };
  const fmtShort = s => { if (!s) return ''; const [, m, d] = s.split('-').map(Number); return `${d} ${MON[m - 1]}`; };

  // ---- tooltip (one shared box; marks carry data-tip) ----------------------------------------------------------------
  const tip = document.createElement('div');
  tip.className = 'vz-tip'; tip.hidden = true; tip.setAttribute('role', 'tooltip');
  document.body.appendChild(tip);
  document.addEventListener('mouseover', e => {
    const t = e.target.closest?.('[data-tip]');
    if (!t || !t.closest('#view-viz')) { tip.hidden = true; return; }
    tip.innerHTML = t.dataset.tip; tip.hidden = false;
  });
  document.addEventListener('mousemove', e => {
    if (tip.hidden) return;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let x = e.clientX + 14, y = e.clientY + 14;
    if (x + w > innerWidth - 8) x = e.clientX - w - 14;
    if (y + h > innerHeight - 8) y = e.clientY - h - 14;
    tip.style.left = x + 'px'; tip.style.top = y + 'px';
  });

  // ---- folders -------------------------------------------------------------------------------------------------------
  async function open(pick) {
    if (pick) { V.sel = pick; remember(); }
    await safe(async () => {
      V.dir = (await api('/v3/directory')).teams || [];
      const all = V.dir.flatMap(t => (t.athletes || []).map(a => a.id));
      if (!V.sel || !all.includes(V.sel)) V.sel = all[0] || null;
      renderTree();
      if (!V.sel) { $('vz-main').innerHTML = '<div class="panel empty">No athletes yet. Add a team and athletes in the Team Input and Bio-Med Center (Input), then run their pipelines.</div>'; return; }
      if (!V.data || V.data.athlete.id !== V.sel) await load();
      else render();
    });
  }
  function renderTree() {
    $('vz-tree').innerHTML = V.dir.length ? V.dir.map(t => `<details class="folder" open><summary>${esc(t.name)}<span class="small-count">${(t.athletes || []).length} athletes</span></summary>
      <div class="folder-inner">${(t.athletes || []).map(a => `<button type="button" class="vz-ath${a.id === V.sel ? ' active' : ''}" data-vz-ath="${esc(a.id)}" aria-pressed="${a.id === V.sel}">${esc(a.name)}</button>`).join('') || '<p class="helper">No athletes in this team yet.</p>'}</div></details>`).join('')
      : '<p class="helper">No teams yet. Add a team and athletes in the Team Input and Bio-Med Center (Input).</p>';
  }
  async function load() {
    $('vz-main').innerHTML = '<div class="panel empty">Gathering every pipeline for this athlete…</div>';
    V.data = await api('/v3/viz/athletes/' + encodeURIComponent(V.sel));
    V.pipe = null; V.filter = 'all'; V.table = false; V.more = 0;
    render();
  }

  // ---- page ----------------------------------------------------------------------------------------------------------
  function render() {
    const D = V.data;
    $('vz-main').innerHTML = `
      <section class="panel vz-head">
        <div class="vz-who"><h2>${esc(D.athlete.name)}</h2><span class="secondary-text">${esc(D.team.name)}</span>${D.synthetic ? '<span class="vz-synth">SYNTHETIC DATA</span>' : ''}</div>
        <p class="vz-summary">${esc(D.summary)}</p>
        ${totalsBar(D.totals)}
        <p class="helper vz-rules">How to read it: each measure is compared with the athlete's own baselines. <b>Outside</b> = beyond the pipeline's ±3 SD personal range (a flag). <b>Close to the edge</b> = 2 to 3 SD (shown, not flagged). <b>Improving / declining</b> is only said where it is clear which way is better (for example sprint speed, strength, recovery scores); other measures say <b>rising / falling</b>, because whether that is good depends on context. A trend needs ${D.rules.trend_min} sessions.</p>
      </section>
      <section class="panel vz-time" aria-labelledby="vz-time-h">
        <div class="vz-row"><div><div class="eyebrow">CONTINUITY OVER TIME</div><h3 id="vz-time-h">Every pipeline on one timeline</h3></div>
          <div class="vz-seg" role="group" aria-label="Time range">${[['all', 'All'], ['365', '12 months'], ['90', '3 months']].map(([k, l]) =>
            `<button type="button" class="secondary-button small-btn${V.range === k ? ' active' : ''}" data-vz-range="${k}" aria-pressed="${V.range === k}">${l}</button>`).join('')}
            <button type="button" class="secondary-button small-btn${V.links ? ' active' : ''}" data-vz-links aria-pressed="${V.links}" title="Lines between pipelines flagged within ${D.rules.link_days} days of each other">Flagged together</button></div></div>
        <div id="vz-swim" class="vz-swim"></div>
        ${legend()}
        <div id="vz-links"></div>
      </section>
      <section class="vz-board-wrap" aria-labelledby="vz-board-h">
        <div class="eyebrow">DIRECTION BY PIPELINE</div><h3 id="vz-board-h">Where each pipeline is heading</h3>
        <div class="vz-board">${D.pipelines.map(tile).join('')}</div>
      </section>
      <section id="vz-drill" class="panel vz-drill" hidden></section>
      <p class="helper">${esc(D.note)}</p>`;
    swim();
    if (V.pipe) drill(V.pipe, false);
  }

  function totalsBar(t) {
    const parts = [['improving', t.improving], ['declining', t.declining], ['rising', t.rising + t.falling], ['steady', t.steady]];
    const n = parts.reduce((s, p) => s + p[1], 0) || 1;
    const lab = {improving: 'Improving', declining: 'Declining', rising: 'Moved (context)', steady: 'About usual'};
    return `<div class="vz-total" role="img" aria-label="${parts.map(([k, v]) => `${lab[k]} ${v}`).join(', ')}">
      <div class="vz-total-bar">${parts.filter(p => p[1]).map(([k, v]) => `<span style="flex:${v};background:${DIR[k].c}" data-tip="<b>${lab[k]}</b>: ${v} measures"></span>`).join('')}</div>
      <div class="vz-total-key">${parts.map(([k, v]) => `<span><i style="color:${DIR[k].c}">${k === 'rising' ? '↕' : DIR[k].a}</i> ${lab[k]} <b>${v}</b></span>`).join('')}</div></div>`;
  }
  function legend() {
    return `<div class="vz-legend" aria-label="Legend">
      <span><svg width="14" height="14"><circle cx="7" cy="7" r="5" fill="none" stroke="${BASE_C}" stroke-width="2"/></svg> Baseline session</span>
      <span><svg width="14" height="14"><circle cx="7" cy="7" r="5.5" fill="${ST.within.c}"/></svg> Test, all inside range</span>
      <span><svg width="14" height="14"><circle cx="7" cy="7" r="5.5" fill="${ST.near.c}"/></svg> Test, some close to the edge</span>
      <span><svg width="14" height="14"><circle cx="7" cy="7" r="5.5" fill="${ST.outside.c}"/><text x="7" y="10.5" font-size="9" text-anchor="middle" fill="#fff" font-weight="800">!</text></svg> Test, some outside range</span>
      <span><svg width="14" height="14"><rect x="2" y="2" width="10" height="10" rx="2" fill="#5d6a87"/></svg> Single file (no comparison)</span>
      <span><svg width="22" height="14"><line x1="1" y1="7" x2="21" y2="7" stroke="#d0a8ff" stroke-width="2" stroke-dasharray="3 3"/></svg> Flagged together within ${V.data.rules.link_days} days (may be related to; press "Flagged together" to draw)</span></div>`;
  }

  // ---- 2. continuity: swimlanes ----------------------------------------------------------------------------------------
  function swim() {
    const D = V.data, box = $('vz-swim');
    const pipes = D.pipelines;
    let cells = D.timeline;
    if (!cells.length) { box.innerHTML = '<p class="helper">No dated sessions yet.</p>'; $('vz-links').innerHTML = ''; return; }
    const last = day(cells[cells.length - 1].date);
    if (V.range !== 'all') cells = cells.filter(c => day(c.date) >= last - Number(V.range) * 864e5);
    const W = Math.max(640, box.clientWidth || 900), L = 190, R = 24, T = 30, rowH = 34, H = T + pipes.length * rowH + 8;
    const t0 = day(cells[0].date), t1 = Math.max(day(cells[cells.length - 1].date), t0 + 864e5);
    const x = d => L + (day(d) - t0) / (t1 - t0) * (W - L - R);
    const yOf = {}; pipes.forEach((p, i) => { yOf[p.id] = T + i * rowH + rowH / 2; });
    // month ticks
    const ticks = []; const s = new Date(t0); let m = new Date(Date.UTC(s.getUTCFullYear(), s.getUTCMonth() + 1, 1));
    const span = (t1 - t0) / 864e5, step = span > 500 ? 3 : span > 200 ? 2 : 1;
    while (m.getTime() <= t1) { ticks.push(m.getTime()); m = new Date(Date.UTC(m.getUTCFullYear(), m.getUTCMonth() + step, 1)); }
    let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Sessions of every pipeline over time">`;
    for (const tk of ticks) {
      const xx = L + (tk - t0) / (t1 - t0) * (W - L - R), d = new Date(tk);
      svg += `<line x1="${xx}" y1="${T - 6}" x2="${xx}" y2="${H - 6}" class="vz-grid"/><text x="${xx}" y="${T - 12}" class="vz-tick" text-anchor="middle">${MON[d.getUTCMonth()]}${d.getUTCMonth() === 0 || tk === ticks[0] ? ' ' + d.getUTCFullYear() : ''}</text>`;
    }
    pipes.forEach((p, i) => {
      const y = yOf[p.id];
      svg += `<rect x="0" y="${T + i * rowH}" width="${W}" height="${rowH}" class="vz-lane${i % 2 ? ' odd' : ''}" data-vz-pipe="${p.id}"/>`;
      svg += `<text x="10" y="${y + 4}" class="vz-lane-label" data-vz-pipe="${p.id}">${esc(p.id)} ${esc(p.name.length > 22 ? p.name.slice(0, 21) + '…' : p.name)}</text>`;
      svg += `<line x1="${L}" y1="${y}" x2="${W - R}" y2="${y}" class="vz-lane-line"/>`;
    });
    // links first (under the marks)
    const shown = new Set(cells.map(c => c.pipeline_id + c.date));
    const lk = D.links.filter(l => shown.has(l.a + l.a_date) && shown.has(l.b + l.b_date));
    for (const l of V.links ? lk : []) {
      svg += `<line x1="${x(l.a_date)}" y1="${yOf[l.a]}" x2="${x(l.b_date)}" y2="${yOf[l.b]}" class="vz-link" data-tip="<b>Flagged together</b> (may be related to, not a cause)<br>${esc(l.a)} on ${fmt(l.a_date)} and ${esc(l.b)} on ${fmt(l.b_date)}, ${l.days} day(s) apart"/>`;
    }
    for (const c of cells) {
      const cx = x(c.date), cy = yOf[c.pipeline_id];
      if (cy == null) continue;
      const pn = pipes.find(p => p.id === c.pipeline_id)?.name || c.pipeline_id;
      const head = `<b>${esc(c.pipeline_id)} ${esc(pn)}</b>, ${fmt(c.date)}<span class="vz-tip-plain">${esc(c.plain)}</span>`;
      const lines = [];
      if (c.baseline) lines.push(`${c.baseline} baseline measure(s)`);
      if (c.test) lines.push(`${c.test} test measure(s)${c.outside ? `, <b style="color:${ST.outside.c}">${c.outside} outside range</b>` : ''}${c.near ? `, ${c.near} close to the edge` : ''}`);
      if (c.single) lines.push(`${c.single} single file(s), no comparison`);
      const t = head + `<span class="vz-tip-nums">${lines.join('<br>')}</span><i>Click to open this pipeline at this date</i>`;
      if (c.test) {
        const st = c.outside ? 'outside' : c.near ? 'near' : 'within';
        svg += `<g class="vz-mark" data-vz-pipe="${c.pipeline_id}" data-vz-date="${c.date}" data-tip="${esc(t)}"><circle cx="${cx}" cy="${cy}" r="12" fill="transparent"/>
          <circle cx="${cx}" cy="${cy}" r="${c.outside ? 8 : 6.5}" fill="${ST[st].c}" stroke="#121a2e" stroke-width="2"/>
          ${c.outside ? `<text x="${cx}" y="${cy + 3.5}" text-anchor="middle" class="vz-bang">!</text>` : ''}</g>`;
      } else if (c.baseline) {
        svg += `<g class="vz-mark" data-vz-pipe="${c.pipeline_id}" data-vz-date="${c.date}" data-tip="${esc(t)}"><circle cx="${cx}" cy="${cy}" r="11" fill="transparent"/><circle cx="${cx}" cy="${cy}" r="5" fill="#121a2e" stroke="${BASE_C}" stroke-width="2"/></g>`;
      } else {
        svg += `<g class="vz-mark" data-vz-pipe="${c.pipeline_id}" data-vz-date="${c.date}" data-tip="${esc(t)}"><rect x="${cx - 10}" y="${cy - 10}" width="20" height="20" fill="transparent"/><rect x="${cx - 5}" y="${cy - 5}" width="10" height="10" rx="2" fill="#5d6a87"/></g>`;
      }
    }
    svg += '</svg>';
    box.innerHTML = svg;
    const undated = D.undated_baselines ? `<p class="helper">${D.undated_baselines} baseline values have no recorded date, so they are not on this timeline; they still count in each measure's chart below.</p>` : '';
    $('vz-links').innerHTML = (lk.length ? `<div class="vz-linklist"><b>Flagged together (may be related to, not a cause):</b> ${lk.slice(0, 8).map(l => `${esc(l.a)} ${fmtShort(l.a_date)} with ${esc(l.b)} ${fmtShort(l.b_date)}`).join(' · ')}${lk.length > 8 ? ` · and ${lk.length - 8} more` : ''}</div>` : '') + undated;
  }

  // ---- 3. direction tiles ----------------------------------------------------------------------------------------------
  function tile(p) {
    const m = p.headline ? V.data.metrics[p.headline] : null;
    const c = p.counts;
    const chip = !p.n_metrics ? `<span class="vz-chip none">${ST.none.s} No comparison yet</span>`
      : p.outside ? `<span class="vz-chip outside">! ${p.outside} outside range</span>`
      : p.near ? `<span class="vz-chip near">~ ${p.near} close to the edge</span>` : `<span class="vz-chip within">✓ All inside range</span>`;
    const dirs = [['improving', c.improving], ['declining', c.declining], ['rising', c.rising], ['falling', c.falling], ['steady', c.steady]]
      .filter(d => d[1]).map(([k, v]) => `<span class="vz-dir" style="--c:${DIR[k].c}" title="${DIR[k].w}"><i>${DIR[k].a}</i>${v} ${DIR[k].w.toLowerCase()}</span>`).join('');
    return `<button type="button" class="vz-tile${V.pipe === p.id ? ' active' : ''}" data-vz-pipe="${p.id}" aria-label="Open ${esc(p.name)}">
      <div class="vz-tile-top"><span class="vz-pid">${esc(p.id)}</span><strong>${esc(p.name)}</strong></div>
      <div class="vz-tile-st">${chip}<span class="secondary-text">${p.last_date ? 'latest ' + fmt(p.last_date) : ''}</span></div>
      ${m ? `<div class="vz-spark-label">${esc(m.label)}${m.unit && !m.label.includes('(' + m.unit + ')') ? ` (${esc(m.unit)})` : ''} ${dirBadge(m.direction)}</div>${chart(m, 280, 74, true)}` : ''}
      <div class="vz-dirs">${dirs}</div>
      <p class="vz-tile-text">${esc(p.plain)}</p></button>`;
  }
  const dirBadge = d => `<span class="vz-badge" style="--c:${DIR[d].c}"><i>${DIR[d].a}</i> ${DIR[d].w}</span>`;

  // A measure over its sessions: personal range band (from the latest test's baselines), usual line, baseline points
  // (hollow), test points (filled, status colour). x = session order, so undated baselines still have their place.
  function chart(m, W, H, spark) {
    const ss = m.sessions.filter(s => s.value != null);
    if (!ss.length) return '';
    const L = m.latest, pad = spark ? 6 : 10, left = spark ? 4 : 46, bottom = spark ? 6 : 22, top = spark ? 6 : 10;
    const vals = ss.map(s => s.value).concat([L.low, L.high, L.mean].filter(v => v != null));
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (hi === lo) { hi += Math.abs(hi) * .05 || 1; lo -= Math.abs(lo) * .05 || 1; }
    const span = hi - lo; lo -= span * .08; hi += span * .08;
    const n = ss.length, x = i => left + (n === 1 ? (W - left - pad) / 2 : i / (n - 1) * (W - left - pad));
    const y = v => top + (hi - v) / (hi - lo) * (H - top - bottom);
    let g = `<svg viewBox="0 0 ${W} ${H}" width="100%" class="vz-chart" role="img" aria-label="${esc(m.label)} over ${n} sessions">`;
    if (L.low != null && L.high != null) g += `<rect x="${left}" y="${y(L.high)}" width="${W - left - pad}" height="${Math.max(1, y(L.low) - y(L.high))}" class="vz-band"/>`;
    if (L.mean != null) g += `<line x1="${left}" x2="${W - pad}" y1="${y(L.mean)}" y2="${y(L.mean)}" class="vz-usual"/>`;
    if (!spark) {
      for (const v of [hi - span * .08, lo + span * .08]) g += `<text x="${left - 6}" y="${y(v) + 3}" text-anchor="end" class="vz-tick">${nice(v)}</text>`;
      if (L.mean != null) g += `<text x="${W - pad}" y="${y(L.mean) - 4}" text-anchor="end" class="vz-tick">usual ${nice(L.mean)}</text>`;
    }
    g += `<polyline points="${ss.map((s, i) => `${x(i)},${y(s.value)}`).join(' ')}" class="vz-line"/>`;
    ss.forEach((s, i) => {
      const tipTxt = `<b>${esc(s.kind === 'test' ? 'Test' : 'Baseline')}</b>: ${esc(s.label)}<br>${fmt(s.date)}<br>${nice(s.value)} ${esc(m.unit)}` +
        (s.kind === 'test' && s.z != null ? `<br>${nice(Math.abs(s.z))} SD ${s.z >= 0 ? 'above' : 'below'} usual · ${ST[s.status].w}` : '');
      if (s.kind === 'test') {
        const st = ST[s.status];
        g += `<g data-tip="${esc(tipTxt)}"><circle cx="${x(i)}" cy="${y(s.value)}" r="10" fill="transparent"/><circle cx="${x(i)}" cy="${y(s.value)}" r="${s.status === 'outside' ? 6 : 5}" fill="${st.c}" stroke="#121a2e" stroke-width="2"/></g>`;
      } else {
        g += `<g data-tip="${esc(tipTxt)}"><circle cx="${x(i)}" cy="${y(s.value)}" r="9" fill="transparent"/><circle cx="${x(i)}" cy="${y(s.value)}" r="4" fill="#121a2e" stroke="${BASE_C}" stroke-width="2"/></g>`;
      }
      if (!spark && (n <= 8 || i === 0 || i === n - 1 || s.kind === 'test')) g += `<text x="${x(i)}" y="${H - 6}" text-anchor="${n > 1 && i === n - 1 ? 'end' : n > 1 && i === 0 ? 'start' : 'middle'}" class="vz-tick">${s.date ? fmtShort(s.date) : 'B' + (i + 1)}</text>`;
    });
    return g + '</svg>';
  }

  // ---- 4. drill-down ---------------------------------------------------------------------------------------------------
  const FILTERS = [['all', 'All'], ['outside', 'Outside range'], ['near', 'Close to the edge'], ['improving', 'Improving'], ['declining', 'Declining'], ['moved', 'Moved (context)']];
  function drill(pid, scroll = true) {
    V.pipe = pid;
    document.querySelectorAll('.vz-tile').forEach(t => t.classList.toggle('active', t.dataset.vzPipe === pid));
    const p = V.data.pipelines.find(x => x.id === pid), box = $('vz-drill');
    if (!p) return;
    const all = p.metric_keys.map(k => V.data.metrics[k]);
    const keep = m => V.filter === 'all' || m.status === V.filter || m.direction === V.filter || (V.filter === 'moved' && (m.direction === 'rising' || m.direction === 'falling'));
    const list = all.filter(keep), shown = list.slice(0, 12 + V.more);
    const singles = p.singles.length ? `<p class="helper">${p.singles.length} single file(s) without a comparison: ${p.singles.slice(0, 6).map(s => esc(s.title || 'file') + (s.date ? ' (' + fmt(s.date) + ')' : '')).join(', ')}.</p>` : '';
    box.hidden = false;
    box.innerHTML = `<div class="vz-row"><div><div class="eyebrow">PIPELINE DRILL-DOWN</div><h3>${esc(p.id)} ${esc(p.name)}</h3></div>
        <div class="actions"><button type="button" class="secondary-button small-btn" data-vz-table aria-pressed="${V.table}">${V.table ? 'Show as charts' : 'Show as table'}</button><button type="button" class="secondary-button small-btn" data-vz-close>Close</button></div></div>
      ${V.day ? dayBox(pid, V.day) : ''}
      <div class="vz-plain"><span class="eyebrow">IN PLAIN WORDS</span><p>${esc(p.plain)}</p></div>
      <p class="vz-numbers"><b>The numbers:</b> ${esc(p.text)}</p>
      <div class="vz-filters" role="group" aria-label="Filter measures">${FILTERS.map(([k, l]) => {
        const n = all.filter(m => k === 'all' || m.status === k || m.direction === k || (k === 'moved' && (m.direction === 'rising' || m.direction === 'falling'))).length;
        return `<button type="button" class="secondary-button small-btn${V.filter === k ? ' active' : ''}" data-vz-filter="${k}" aria-pressed="${V.filter === k}"${n ? '' : ' disabled'}>${l} ${n}</button>`; }).join('')}</div>
      ${singles}
      ${!list.length ? '<p class="helper">No measures match this filter.</p>' : V.table ? table(shown) : `<div class="vz-cards">${shown.map(card).join('')}</div>`}
      ${list.length > shown.length ? `<button type="button" class="secondary-button" data-vz-more>Show ${Math.min(12, list.length - shown.length)} more of ${list.length - shown.length}</button>` : ''}`;
    if (scroll) box.scrollIntoView({behavior: 'smooth', block: 'start'});
  }
  function dayBox(pid, date) {
    const c = V.data.timeline.find(x => x.pipeline_id === pid && x.date === date);
    if (!c) return '';
    return `<div class="vz-plain day"><span class="eyebrow">WHAT HAPPENED ON ${esc(fmt(date).toUpperCase())}</span><p>${esc(c.plain)}</p>
      ${window.AtlasAnat?.enabled ? `<button type="button" class="secondary-button small-btn" data-body-open="${esc(V.sel)}" data-body-date="${esc(date)}">Open on the 3D body</button> ` : ''}<button type="button" class="secondary-button small-btn" data-vz-day-clear>Hide</button></div>`;
  }
  function card(m) {
    const st = ST[m.status];
    return `<article class="vz-card ${m.status}">
      <div class="vz-card-top"><strong>${esc(m.label)}</strong>${m.unit ? `<span class="secondary-text">${esc(m.unit)}</span>` : ''}</div>
      <div class="vz-card-st"><span class="vz-chip ${m.status}">${st.s} ${st.w}</span>${dirBadge(m.direction)}</div>
      ${chart(m, 360, 140, false)}
      <div class="vz-plain small"><span class="eyebrow">WHAT THIS SHOWS</span><p>${esc(m.plain)}</p></div>
      <details class="vz-nums"><summary>The numbers</summary><p class="vz-card-text">${esc(m.text)}</p></details>
      ${m.latest.report_id ? `<a class="vz-open" href="/api/v3/reports/${encodeURIComponent(m.latest.report_id)}/html" target="_blank" rel="noopener">Open the report ↗</a>` : ''}</article>`;
  }
  function table(list) {
    return `<div class="table-scroll"><table class="metrics-table vz-table"><thead><tr><th>Measure</th><th>Latest</th><th>Date</th><th>Usual (mean)</th><th>Personal range</th><th>SD from usual</th><th>Range</th><th>Direction</th><th>Sessions</th></tr></thead><tbody>
      ${list.map(m => { const L = m.latest; return `<tr><td>${esc(m.label)}</td><td>${nice(L.value)} ${esc(m.unit)}</td><td>${fmt(L.date)}</td><td>${nice(L.mean)}</td><td>${L.low != null ? nice(L.low) + ' to ' + nice(L.high) : '–'}</td><td>${L.z != null ? (L.z >= 0 ? '+' : '−') + nice(Math.abs(L.z)) : '–'}</td><td>${ST[m.status].s} ${ST[m.status].w}</td><td>${DIR[m.direction].a} ${DIR[m.direction].w}</td><td>${m.sessions.length}</td></tr>`; }).join('')}</tbody></table></div>`;
  }

  // ---- events ----------------------------------------------------------------------------------------------------------
  document.addEventListener('click', e => {
    if (!e.target.closest('#view-viz')) return;
    const a = e.target.closest('[data-vz-ath]');
    if (a) { location.hash = '#viz/' + a.dataset.vzAth; return; }
    const r = e.target.closest('[data-vz-range]');
    if (r) { V.range = r.dataset.vzRange; remember(); document.querySelectorAll('[data-vz-range]').forEach(b => { const on = b === r; b.classList.toggle('active', on); b.setAttribute('aria-pressed', on); }); swim(); return; }
    const f = e.target.closest('[data-vz-filter]');
    if (f) { V.filter = f.dataset.vzFilter; V.more = 0; drill(V.pipe, false); return; }
    const lb = e.target.closest('[data-vz-links]');
    if (lb) { V.links = !V.links; lb.classList.toggle('active', V.links); lb.setAttribute('aria-pressed', V.links); swim(); return; }
    if (e.target.closest('[data-vz-more]')) { V.more += 12; drill(V.pipe, false); return; }
    if (e.target.closest('[data-vz-table]')) { V.table = !V.table; drill(V.pipe, false); return; }
    if (e.target.closest('[data-vz-close]')) { V.pipe = null; V.day = null; $('vz-drill').hidden = true; document.querySelectorAll('.vz-tile').forEach(t => t.classList.remove('active')); return; }
    if (e.target.closest('[data-vz-day-clear]')) { V.day = null; drill(V.pipe, false); return; }
    const p = e.target.closest('[data-vz-pipe]');
    if (p) { if (V.pipe !== p.dataset.vzPipe) { V.filter = 'all'; V.more = 0; } V.day = p.dataset.vzDate || null; drill(p.dataset.vzPipe); }
  });
  let rz; addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => { if (V.data && !$('view-viz').hidden) swim(); }, 150); });

  window.AtlasViz = {open};
})();
