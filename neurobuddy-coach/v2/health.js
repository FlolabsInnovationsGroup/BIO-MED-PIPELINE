/* Health Flo (owner 2026-12-15): "the health side of things ... imagine the best doctor in the world with the most
   comprehensive blood tests ... a portal where essential health blood markers and other essential data related to bodily
   health is detailed and stored", with visualizations. One athlete at a time (team > athlete folders on the left):
     1. overview: plain summary, how to read it (two separate signals: the lab's range and the athlete's own usual)
     2. body systems: one card per system with a range bar per measure
     3. health timeline: every lab report date by body system
     4. system drill-down: each measure over time with the lab range and the athlete's usual range shaded, the guideline
        band scale, the plain sentence, what it measures, and the AI's plain-English explanation on request
     5. lab report history, what is due, the health profile and documents
   Numbers come from GET /api/v3/health/athletes/{id} (backend/atlas/health.py): the P01 biomarkers pipeline's own reading
   and comparison. Nothing is calculated here except positions on the screen. Not a medical diagnosis. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const STORE = 'atlas.health';
  const saved = (() => { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } })();
  const H = {sel: saved.sel || null, dir: null, data: null, sys: null, table: false};
  const remember = () => { try { localStorage.setItem(STORE, JSON.stringify({sel: H.sel})); } catch {} };

  // Attention steps always come with a symbol and a word (never colour alone).
  const AT = {act: {c: '#dc3c3d', s: '!', w: 'Worth a doctor\'s look'}, watch: {c: '#fbb315', s: '~', w: 'Worth watching'},
    ok: {c: '#0aac23', s: '✓', w: 'Usual'}, none: {c: '#7d8aa6', s: '·', w: 'No results yet'}};
  const LAB_C = '#2f7d4a', ME_C = '#5aa0ff', BASE_C = '#8f9bb8';
  const DUE = {due: ['Due now', 'watch'], never: ['Never tested', 'none'], ok: ['Up to date', 'ok'], once_done: ['Done (once is enough)', 'ok']};

  async function api(path, opt = {}) {
    const res = await fetch('/api' + path, {cache: 'no-store', ...opt});
    const body = res.status === 204 ? null : await res.json().catch(() => null);
    if (!res.ok) { const d = body?.detail; throw new Error(typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`); }
    return body;
  }
  function fail(e) { console.error(e); $('hf-main').innerHTML = `<div class="panel"><p class="error-text">${esc(e.message)}</p></div>`; }
  const safe = fn => Promise.resolve().then(fn).catch(fail);
  const nice = v => {
    if (v == null || !isFinite(v)) return '–';
    const a = Math.abs(v);
    if (a === 0) return '0';
    if (a >= 1000) return Math.round(v).toLocaleString('en');
    return String(Number(v.toPrecision(3)));
  };
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const day = s => { const [y, m, d] = s.split('-').map(Number); return Date.UTC(y, m - 1, d); };
  const fmt = s => { if (!s) return 'no date'; const [y, m, d] = s.split('-').map(Number); return `${d} ${MON[m - 1]} ${y}`; };
  const fmtShort = s => { if (!s) return '?'; const [, m, d] = s.split('-').map(Number); return `${d} ${MON[m - 1]}`; };
  const chip = (k, word) => `<span class="hf-chip ${k}">${AT[k].s} ${esc(word || AT[k].w)}</span>`;

  // ---- tooltip -----------------------------------------------------------------------------------------------------------
  const tip = document.createElement('div');
  tip.className = 'vz-tip'; tip.hidden = true; tip.setAttribute('role', 'tooltip');
  document.body.appendChild(tip);
  document.addEventListener('mouseover', e => {
    const t = e.target.closest?.('[data-hf-tip]');
    if (!t || !t.closest('#view-health')) { if (!e.target.closest?.('[data-tip]')) tip.hidden = true; return; }
    tip.innerHTML = t.dataset.hfTip; tip.hidden = false;
  });
  document.addEventListener('mousemove', e => {
    if (tip.hidden || !e.target.closest?.('#view-health')) return;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let x = e.clientX + 14, y = e.clientY + 14;
    if (x + w > innerWidth - 8) x = e.clientX - w - 14;
    if (y + h > innerHeight - 8) y = e.clientY - h - 14;
    tip.style.left = x + 'px'; tip.style.top = y + 'px';
  });

  // ---- folders -------------------------------------------------------------------------------------------------------
  async function open(pick) {
    if (pick) { H.sel = pick; remember(); }
    await safe(async () => {
      H.dir = (await api('/v3/directory')).teams || [];
      const all = H.dir.flatMap(t => (t.athletes || []).map(a => a.id));
      if (!H.sel || !all.includes(H.sel)) H.sel = all[0] || null;
      renderTree();
      if (!H.sel) { $('hf-main').innerHTML = '<div class="panel empty">No athletes yet. Add a team and athletes in the Team Input and Bio-Med Center (Input).</div>'; return; }
      if (!H.data || H.data.athlete.id !== H.sel) await load();
      else render();
    });
  }
  function renderTree() {
    $('hf-tree').innerHTML = H.dir.length ? H.dir.map(t => `<details class="folder" open><summary>${esc(t.name)}<span class="small-count">${(t.athletes || []).length} athletes</span></summary>
      <div class="folder-inner">${(t.athletes || []).map(a => `<button type="button" class="vz-ath${a.id === H.sel ? ' active' : ''}" data-hf-ath="${esc(a.id)}" aria-pressed="${a.id === H.sel}">${esc(a.name)}</button>`).join('') || '<p class="helper">No athletes in this team yet.</p>'}</div></details>`).join('')
      : '<p class="helper">No teams yet.</p>';
  }
  async function load() {
    $('hf-main').innerHTML = '<div class="panel empty">Reading every lab report for this athlete…</div>';
    H.data = await api('/v3/health/athletes/' + encodeURIComponent(H.sel));
    H.sys = null; H.table = false;
    render();
    watchAuto();
  }

  // Owner 2026-12-15 22:04Z: the plain-English reading is written automatically for every measure. The server writes the
  // missing ones in the background; the page asks every few seconds and fills each card as its reading arrives.
  let pollT = null;
  function watchAuto() {
    clearTimeout(pollT);
    const sel = H.sel, st = H.data?.ai_auto;
    if (!st || st.status !== 'running') return;
    pollT = setTimeout(async () => {
      if (H.sel !== sel || $('view-health')?.hidden) return;
      try {
        const r = await api('/v3/health/athletes/' + encodeURIComponent(sel) + '/explain-status');
        if (H.sel !== sel) return;
        const before = Object.keys(H.data.report_explanations || {}).length;
        H.data.report_explanations = r.report_explanations || {};
        H.data.report_cells = r.report_cells ?? H.data.report_cells;
        if (Object.keys(H.data.report_explanations).length !== before || r.auto.status !== 'running') refreshReports();
        for (const [mid, text] of Object.entries(r.explanations)) {
          const m = H.data.markers[mid];
          if (m && !m.ai_explanation) { m.ai_explanation = text; fillAI(mid); }
        }
        H.data.ai_auto = r.auto;
        if (r.auto.status !== 'running') for (const m of Object.values(H.data.markers)) if (!m.ai_explanation) fillAI(m.id);
        autoLine();
      } catch (e) { console.error(e); }
      watchAuto();
    }, 4000);
  }
  function autoLine() {
    const el = $('hf-auto'); if (!el) return;
    const a = H.data.ai_auto || {}, n = Object.values(H.data.markers).length, got = Object.values(H.data.markers).filter(m => m.ai_explanation).length;
    const rn = H.data.report_cells || 0, rg = Object.keys(H.data.report_explanations || {}).length;
    el.textContent = !H.data.ai_configured ? 'The AI is not connected on this server, so the plain-English readings are not written.'
      : a.status === 'ai_off' ? 'This athlete is left out of AI, so no plain-English readings are written.'
      : a.status === 'running' ? `Claude is writing the plain-English readings: ${got} of ${n} measures and ${rg} of ${rn} lab reports by body system done.`
      : got >= n && rg >= rn ? `Every measure (${n}) and every lab report by body system (${rn}) has its plain-English reading.`
      : `${got} of ${n} measures and ${rg} of ${rn} lab reports have their plain-English reading${a.error ? '. Some could not be written: ' + a.error : ''}. The rest are tried again the next time this athlete is opened.`;
  }
  function fillAI(mid) {
    const box = document.querySelector(`[data-hf-ai-box="${CSS.escape(mid)}"]`);
    if (box) box.innerHTML = aiCell(H.data.markers[mid]);
  }

  // ---- page ----------------------------------------------------------------------------------------------------------
  function render() {
    const D = H.data;
    const counts = Object.values(D.markers).reduce((a, m) => { a[m.attention] = (a[m.attention] || 0) + 1; return a; }, {});
    $('hf-main').innerHTML = `
      <section class="panel hf-head">
        <div class="vz-who"><h2>${esc(D.athlete.name)}</h2><span class="secondary-text">${esc(D.team.name)}</span>${D.synthetic ? '<span class="vz-synth">SYNTHETIC DATA</span>' : ''}</div>
        <p class="vz-summary">${esc(D.summary)}</p>
        <div class="hf-counts">${['act', 'watch', 'ok'].map(k => `<span>${chip(k)} <b>${counts[k] || 0}</b></span>`).join('')}</div>
        <p class="helper" id="hf-auto" aria-live="polite"></p>
        <p class="hf-dx" role="note"><b>Not a medical diagnosis.</b> ${esc(D.note.replace('Health Flo is for research and coaching use only. It is not a medical diagnosis. ', ''))}</p>
        <details class="hf-how"><summary>How to read Health Flo</summary>
          <p>Every measure has two separate checks, never mixed:</p>
          <ul><li><span class="hf-key lab"></span><b>The lab's range</b>: the range printed on the lab report. Outside it is "worth a doctor's look".</li>
          <li><span class="hf-key me"></span><b>The athlete's usual</b>: their own earlier results (at least ${D.rules.min_baselines} baselines), from the biomarkers pipeline's ±${D.rules.flag_sd} SD rule. A big change from their usual is "worth watching", even inside the lab's range.</li>
          <li><b>Guideline bands</b> (for example the ADA for HbA1c, KDIGO for kidney filtering) are shown where a named guideline sets cut-points.</li></ul>
          <p>Hollow dots are baseline results, filled dots are test results. Results the lab did not print but that could be worked out (non-HDL cholesterol, transferrin saturation, eGFR) are marked "calculated".</p></details>
      </section>
      <section aria-labelledby="hf-sys-h">
        <div class="eyebrow">BODY SYSTEMS</div><h3 id="hf-sys-h" class="hf-h3">Every part of the body Health Flo tracks</h3>
        <div class="hf-board">${D.systems.map(sysCard).join('')}</div>
      </section>
      <section id="hf-drill" class="panel hf-drill" hidden></section>
      <section class="panel" aria-labelledby="hf-time-h"><div class="eyebrow">HEALTH OVER TIME</div><h3 id="hf-time-h" class="hf-h3">Each lab report, by body system</h3>
        <p class="helper">Every lab report, baseline and test, is explained in plain English for each body system. Click a square to read it.</p>
        <div id="hf-time" class="vz-swim"></div>
        <div id="hf-day" class="vz-plain day" hidden aria-live="polite"></div>
        <div class="vz-legend">${['act', 'watch', 'ok'].map(k => `<span><svg width="14" height="14"><rect x="1" y="1" width="12" height="12" rx="3" fill="${AT[k].c}"/></svg> ${AT[k].w}</span>`).join('')}<span><svg width="14" height="14"><rect x="1.5" y="1.5" width="11" height="11" rx="3" fill="none" stroke="${BASE_C}" stroke-width="2"/></svg> Baseline report (builds the usual range)</span></div></section>
      <div class="hf-two">
        <section class="panel" aria-labelledby="hf-due-h"><div class="eyebrow">WHAT IS DUE</div><h3 id="hf-due-h" class="hf-h3">Tests to book</h3>${dueList()}</section>
        <section class="panel" aria-labelledby="hf-rep-h"><div class="eyebrow">LAB REPORTS</div><h3 id="hf-rep-h" class="hf-h3">Every report Health Flo has read</h3>${reportList()}</section>
      </div>
      <div class="hf-two">
        <section class="panel" aria-labelledby="hf-prof-h"><div class="vz-row"><div><div class="eyebrow">HEALTH PROFILE</div><h3 id="hf-prof-h" class="hf-h3">Medical history</h3></div>
          <button type="button" class="secondary-button small-btn" data-hf-profile-edit>Edit</button></div>${profileView()}</section>
        <section class="panel" aria-labelledby="hf-doc-h"><div class="eyebrow">DOCUMENTS</div><h3 id="hf-doc-h" class="hf-h3">ECG, bone density and doctor's letters</h3>${docsView()}</section>
      </div>`;
    timeline();
    autoLine();
    if (H.sys) drill(H.sys, false);
  }

  function sysCard(s) {
    const ms = s.markers.map(id => H.data.markers[id]);
    const st = s.status === 'none' ? 'none' : s.status;
    return `<button type="button" class="hf-sys ${st}${H.sys === s.id ? ' active' : ''}" data-hf-sys="${esc(s.id)}" aria-pressed="${H.sys === s.id}">
      <div class="hf-sys-top"><strong>${esc(s.name)}</strong>${chip(st, s.status === 'ok' ? 'All usual' : undefined)}</div>
      <p class="hf-sys-about">${esc(s.about)}</p>
      ${ms.length ? `<div class="hf-mini">${ms.slice(0, 6).map(m => `<div class="hf-mini-row"><span class="hf-mini-name" title="${esc(m.name)}">${esc(m.name)}</span>${rangeBar(m, 150, 18)}</div>`).join('')}
        ${ms.length > 6 ? `<span class="helper">and ${ms.length - 6} more</span>` : ''}</div>` : ''}
      <p class="hf-sys-plain">${esc(s.plain)}</p></button>`;
  }
  const shortName = m => m.name.split(' · ')[0];

  // ---- range bar: the lab's range (green band), the athlete's usual (blue outline), every result (ticks), latest (dot) --
  function domain(m) {
    const v = [];
    for (const p of m.series) { if (p.value != null) v.push(p.value); if (p.lab_low != null) v.push(p.lab_low); if (p.lab_high != null) v.push(p.lab_high); }
    if (m.personal) { if (m.personal.low != null) v.push(m.personal.low); if (m.personal.high != null) v.push(m.personal.high); }
    let lo = Math.min(...v), hi = Math.max(...v);
    if (!isFinite(lo)) { lo = 0; hi = 1; }
    if (hi === lo) { hi += Math.abs(hi) * 0.1 || 1; lo -= Math.abs(lo) * 0.1 || 1; }
    const pad = (hi - lo) * 0.08;
    return [Math.max(0, lo - pad), hi + pad];
  }
  function rangeBar(m, W, Hh) {
    const [a, b] = domain(m), x = v => 4 + (v - a) / (b - a) * (W - 8), L = m.latest, mid = Hh / 2;
    const at = AT[m.attention] || AT.none;
    let s = `<svg class="hf-bar" viewBox="0 0 ${W} ${Hh}" width="${W}" height="${Hh}" role="img" aria-label="${esc(shortName(m))}: ${esc(L.censored || nice(L.value))} ${esc(m.unit)}, ${esc(at.w)}">`;
    s += `<rect x="4" y="${mid - 2}" width="${W - 8}" height="4" rx="2" fill="#24304a"/>`;
    if (L.lab_low != null || L.lab_high != null) {
      const x0 = x(L.lab_low ?? a), x1 = x(L.lab_high ?? b);
      s += `<rect x="${x0}" y="${mid - 5}" width="${Math.max(2, x1 - x0)}" height="10" rx="3" fill="${LAB_C}" opacity=".55"/>`;
    }
    if (m.personal && m.personal.low != null && m.personal.high != null) {
      const x0 = x(m.personal.low), x1 = x(m.personal.high);
      s += `<rect x="${x0}" y="${mid - 7}" width="${Math.max(2, x1 - x0)}" height="14" rx="4" fill="none" stroke="${ME_C}" stroke-width="1.5" stroke-dasharray="3 2"/>`;
    }
    for (const p of m.series.slice(0, -1)) if (p.value != null) s += `<line x1="${x(p.value)}" y1="${mid - 4}" x2="${x(p.value)}" y2="${mid + 4}" stroke="${BASE_C}" stroke-width="1.5"/>`;
    if (L.value != null) s += `<circle cx="${x(L.value)}" cy="${mid}" r="${Hh > 20 ? 6 : 4.5}" fill="${at.c}" stroke="#0d1426" stroke-width="1.5"/>`;
    return s + '</svg>';
  }

  // ---- over time: every result on a dated line with both bands shaded -----------------------------------------------
  function lineChart(m, W = 520, Hh = 190) {
    const pts = m.series.filter(p => p.value != null && p.date);
    if (pts.length < 1) return '<p class="helper">No dated numeric results to draw.</p>';
    const [a, b] = domain(m), L = 46, R = 14, T = 12, B = 30;
    const t0 = day(pts[0].date), t1 = Math.max(day(pts[pts.length - 1].date), t0 + 864e5);
    const x = d => pts.length === 1 ? (L + W - R) / 2 : L + (day(d) - t0) / (t1 - t0) * (W - L - R);
    const y = v => T + (1 - (v - a) / (b - a)) * (Hh - T - B);
    const last = m.latest;
    let s = `<svg viewBox="0 0 ${W} ${Hh}" width="100%" class="hf-line" role="img" aria-label="${esc(m.name)} over time">`;
    if (last.lab_low != null || last.lab_high != null) {
      const y0 = y(last.lab_high ?? b), y1 = y(last.lab_low ?? a);
      s += `<rect x="${L}" y="${y0}" width="${W - L - R}" height="${Math.max(1, y1 - y0)}" fill="${LAB_C}" opacity=".22"/>
        <text x="${W - R - 4}" y="${y0 + 11}" text-anchor="end" class="hf-band-t lab">Lab range</text>`;
    }
    if (m.personal && m.personal.low != null) {
      const y0 = y(m.personal.high), y1 = y(m.personal.low);
      s += `<rect x="${L}" y="${y0}" width="${W - L - R}" height="${Math.max(1, y1 - y0)}" fill="${ME_C}" opacity=".10" stroke="${ME_C}" stroke-dasharray="4 3" stroke-opacity=".7"/>
        <line x1="${L}" x2="${W - R}" y1="${y(m.personal.mean)}" y2="${y(m.personal.mean)}" stroke="${ME_C}" stroke-dasharray="2 3" opacity=".8"/>
        <text x="${L + 4}" y="${y0 - 3}" class="hf-band-t me">Their usual</text>`;
    }
    for (const t of [a, (a + b) / 2, b]) s += `<text x="${L - 6}" y="${y(t) + 3}" text-anchor="end" class="vz-tick">${nice(t)}</text>`;
    s += `<line x1="${L}" x2="${W - R}" y1="${Hh - B}" y2="${Hh - B}" class="vz-grid"/>`;
    const dates = [...new Set(pts.map(p => p.date))];
    for (const d of dates) s += `<text x="${x(d)}" y="${Hh - B + 16}" text-anchor="middle" class="vz-tick">${fmtShort(d)}</text>`;
    if (pts.length > 1) s += `<polyline fill="none" stroke="#c3cbe3" stroke-width="1.5" opacity=".6" points="${pts.map(p => `${x(p.date)},${y(p.value)}`).join(' ')}"/>`;
    pts.forEach((p, i) => {
      const out = p.lab_flag === 'below_lab_range' || p.lab_flag === 'above_lab_range';
      const isLast = i === pts.length - 1;
      const fill = p.role === 'baseline' ? '#121a2e' : out ? AT.act.c : isLast ? (AT[m.attention] || AT.ok).c : AT.ok.c;
      const t = `<b>${fmt(p.date)}</b> · ${p.role === 'baseline' ? 'baseline' : 'test'}<br>${esc(nice(p.value))} ${esc(m.unit)}, ${esc(labWords(p.lab_flag))}${p.derived ? '<br><i>calculated: ' + esc(p.derived) + '</i>' : ''}<br><span class="secondary-text">${esc(p.label)} · ${esc(p.source)}</span>`;
      s += `<g data-hf-tip="${esc(t)}"><circle cx="${x(p.date)}" cy="${y(p.value)}" r="11" fill="transparent"/>
        <circle cx="${x(p.date)}" cy="${y(p.value)}" r="${out ? 6.5 : 5}" fill="${fill}" stroke="${p.role === 'baseline' ? BASE_C : '#0d1426'}" stroke-width="2"/>
        ${out ? `<text x="${x(p.date)}" y="${y(p.value) + 3.5}" text-anchor="middle" class="vz-bang">!</text>` : ''}</g>`;
    });
    return s + '</svg>';
  }
  const labWords = f => ({below_lab_range: 'below the lab range', above_lab_range: 'above the lab range', within_lab_range: 'inside the lab range', no_lab_range: 'no lab range given'}[f] || '');

  // ---- guideline bands as one scale with the latest result marked --------------------------------------------------------
  function bandScale(m) {
    if (!m.bands?.length) return '';
    const cur = m.band?.label;
    return `<div class="hf-bands" role="list" aria-label="Guideline bands">${m.bands.map(([op, thr, label, level]) =>
      `<div role="listitem" class="hf-bandseg ${level}${label === cur ? ' cur' : ''}"><span>${esc(label)}</span>${op ? `<i>${op === '<' ? 'under' : 'up to'} ${nice(thr)}</i>` : ''}${label === cur ? '<b>▲ latest</b>' : ''}</div>`).join('')}</div>
      <p class="helper hf-src">Guideline: ${esc(m.band_source)}${m.band_note ? '. ' + esc(m.band_note) : ''}</p>`;
  }

  // ---- system drill-down ---------------------------------------------------------------------------------------------
  function drill(id, scroll = true) {
    H.sys = id;
    document.querySelectorAll('.hf-sys').forEach(t => { t.classList.toggle('active', t.dataset.hfSys === id); t.setAttribute('aria-pressed', t.dataset.hfSys === id); });
    const s = H.data.systems.find(x => x.id === id), box = $('hf-drill');
    if (!s) return;
    const ms = s.markers.map(k => H.data.markers[k]);
    box.hidden = false;
    box.innerHTML = `<div class="vz-row"><div><div class="eyebrow">BODY SYSTEM</div><h3 class="hf-h3">${esc(s.name)}</h3></div>
        <div class="actions">${ms.length ? `<button type="button" class="secondary-button small-btn" data-hf-table aria-pressed="${H.table}">${H.table ? 'Show as charts' : 'Show as table'}</button>` : ''}<button type="button" class="secondary-button small-btn" data-hf-close>Close</button></div></div>
      <div class="vz-plain"><span class="eyebrow">IN PLAIN WORDS</span><p>${esc(s.plain)}</p></div>
      ${!ms.length ? `<p class="helper">No results for this system yet. ${s.counts.missing.length ? 'On the list: ' + esc(s.counts.missing.join(', ')) + '.' : ''}</p>`
        : H.table ? table(ms) : `<div class="hf-cards">${ms.map(card).join('')}</div>`}
      ${ms.length && s.counts.missing.length ? `<p class="helper">Not tested yet: ${esc(s.counts.missing.join(', '))}.</p>` : ''}
      ${ms.length ? `<div class="hf-reps"><div class="eyebrow">REPORT BY REPORT</div><h4 class="hf-h4">Each baseline and the test, in plain English</h4>
        <div id="hf-reps-list">${repList(s)}</div></div>` : ''}`;
    if (scroll) box.scrollIntoView({behavior: 'smooth', block: 'start'});
  }
  function card(m) {
    const at = m.attention in AT ? m.attention : 'none';
    const p = m.personal;
    return `<article class="hf-card ${at}" id="hf-m-${esc(m.id.replace(/[^a-z0-9_]/gi, '_'))}">
      <div class="vz-card-top"><strong>${esc(m.name)}</strong><span class="secondary-text">${esc(m.unit)}</span></div>
      <div class="hf-card-st">${chip(at)}<span class="hf-tier">${esc(H.data.tiers[m.tier] || '')}</span>${m.on_list ? '' : '<span class="hf-tier">Not on the Health Flo list</span>'}</div>
      ${rangeBar(m, 330, 26)}
      <div class="hf-bar-key"><span><i class="hf-key lab"></i>Lab range ${m.latest.lab_low != null || m.latest.lab_high != null ? `${nice(m.latest.lab_low)} to ${nice(m.latest.lab_high)}` : 'not given'}</span>
        <span><i class="hf-key me"></i>Their usual ${p ? `${nice(p.low)} to ${nice(p.high)}` : 'not yet'}</span><span><i class="hf-key dot" style="background:${AT[at].c}"></i>Latest ${esc(m.latest.censored || nice(m.latest.value))}</span></div>
      ${lineChart(m)}
      ${bandScale(m)}
      <div class="vz-plain small"><span class="eyebrow">WHAT THIS SHOWS</span><p>${esc(m.plain)}</p></div>
      <div class="hf-about"><span class="eyebrow">WHAT THIS TEST MEASURES</span><p>${esc(m.about)}</p></div>
      <div class="hf-ai" data-hf-ai-box="${esc(m.id)}">${aiCell(m)}</div>
      <details class="vz-nums"><summary>The numbers</summary>${numbers(m)}</details></article>`;
  }
  function numbers(m) {
    const p = m.personal;
    return `<div class="table-scroll"><table class="metrics-table"><thead><tr><th>Date</th><th>Role</th><th>Value</th><th>Lab range</th><th>Lab check</th><th>Source</th></tr></thead><tbody>
      ${m.series.map(s => `<tr><td>${fmt(s.date)}</td><td>${s.role === 'baseline' ? 'Baseline' : 'Test'}</td><td>${esc(s.censored || nice(s.value))}${s.derived ? ' <span class="hf-tier">calculated</span>' : ''}</td><td>${s.lab_low != null || s.lab_high != null ? `${nice(s.lab_low)} to ${nice(s.lab_high)}` : '–'}</td><td>${esc(labWords(s.lab_flag))}</td><td>${esc(s.label)}</td></tr>`).join('')}</tbody></table></div>
      ${p ? `<p class="vz-card-text">Biomarkers pipeline: usual (mean) ${nice(p.mean)} ${esc(m.unit)} from ${esc(p.n)} baselines; personal range ${nice(p.low)} to ${nice(p.high)} (±3 SD); latest test ${nice(p.value)} on ${fmt(p.date)}, z = ${nice(p.z)}.</p>` : '<p class="vz-card-text">No comparison yet: needs at least 2 baselines and a test.</p>'}
      ${m.loinc.length ? `<p class="helper">LOINC ${esc(m.loinc.join(', '))} · method: ${esc(m.method)}</p>` : ''}`;
  }
  function table(ms) {
    return `<div class="table-scroll"><table class="metrics-table"><thead><tr><th>Measure</th><th>Latest</th><th>Date</th><th>Lab range</th><th>Lab check</th><th>Their usual</th><th>Guideline</th><th>Attention</th></tr></thead><tbody>
      ${ms.map(m => `<tr><td>${esc(m.name)}</td><td>${esc(m.latest.censored || nice(m.latest.value))} ${esc(m.unit)}</td><td>${fmt(m.latest.date)}</td>
        <td>${m.latest.lab_low != null || m.latest.lab_high != null ? `${nice(m.latest.lab_low)} to ${nice(m.latest.lab_high)}` : '–'}</td><td>${esc(labWords(m.latest.lab_flag))}</td>
        <td>${m.personal ? `${nice(m.personal.low)} to ${nice(m.personal.high)}` : 'not yet'}</td><td>${esc(m.band?.label || '–')}</td><td>${chip(m.attention in AT ? m.attention : 'none')}</td></tr>`).join('')}</tbody></table></div>`;
  }
  const md = t => esc(t).split(/\n{2,}/).map(par => /^\s*[-*] /m.test(par)
    ? '<ul>' + par.split(/\n/).filter(l => l.trim()).map(l => `<li>${l.replace(/^\s*[-*] /, '').replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/_(.+?)_/g, '<i>$1</i>')}</li>`).join('') + '</ul>'
    : `<p>${par.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/_(.+?)_/g, '<i>$1</i>').replace(/\n/g, '<br>')}</p>`).join('');

  // ---- health over time: report dates x body systems --------------------------------------------------------------------
  function timeline() {
    const D = H.data, box = $('hf-time');
    const dates = D.dates;
    if (!dates.length) { box.innerHTML = '<p class="helper">No dated lab results yet.</p>'; return; }
    const syss = D.systems.filter(s => s.markers.length);
    const W = Math.max(560, box.clientWidth || 860), L = 200, R = 20, T = 28, rowH = 30, Hh = T + syss.length * rowH + 6;
    const col = (W - L - R) / dates.length;
    let s = `<svg viewBox="0 0 ${W} ${Hh}" width="100%" role="img" aria-label="Lab report dates by body system">`;
    dates.forEach((d, i) => { s += `<text x="${L + col * i + col / 2}" y="${T - 10}" text-anchor="middle" class="vz-tick">${fmtShort(d)} ${d.slice(0, 4)}</text>`; });
    syss.forEach((sy, r) => {
      const y = T + r * rowH;
      s += `<rect x="0" y="${y}" width="${W}" height="${rowH}" class="vz-lane${r % 2 ? ' odd' : ''}" data-hf-sys="${esc(sy.id)}"/>
        <text x="10" y="${y + rowH / 2 + 4}" class="vz-lane-label" data-hf-sys="${esc(sy.id)}">${esc(sy.name.length > 26 ? sy.name.slice(0, 25) + '…' : sy.name)}</text>`;
      dates.forEach((d, i) => {
        const ms = sy.markers.map(k => D.markers[k]).map(m => [m, m.series.find(p => p.date === d)]).filter(([, p]) => p);
        if (!ms.length) return;
        const role = ms.some(([, p]) => p.role === 'testing') ? 'testing' : 'baseline';
        const out = ms.filter(([, p]) => p.lab_flag === 'below_lab_range' || p.lab_flag === 'above_lab_range');
        const isLatest = d === dates[dates.length - 1];
        const unusual = isLatest ? ms.filter(([m]) => m.personal?.status === 'outside' && m.latest.date === d) : [];
        const lvl = out.length ? 'act' : unusual.length ? 'watch' : 'ok';
        const cx = L + col * i + col / 2, cy = y + rowH / 2;
        const t = `<b>${esc(sy.name)}</b>, ${fmt(d)} (${role === 'baseline' ? 'baseline' : 'test'})<br>${ms.length} result(s)${out.length ? `<br><b style="color:${AT.act.c}">Outside the lab range:</b> ${out.map(([m]) => esc(shortName(m))).join(', ')}` : ''}${unusual.length ? `<br><b style="color:${AT.watch.c}">Unusual for them:</b> ${unusual.map(([m]) => esc(shortName(m))).join(', ')}` : ''}<br><i>Click to read this report in plain English</i>`;
        s += role === 'baseline' && lvl === 'ok'
          ? `<g data-hf-cell="${esc(d + '|' + sy.id)}" data-hf-tip="${esc(t)}" class="vz-mark"><rect x="${cx - 9}" y="${cy - 9}" width="18" height="18" rx="4" fill="#121a2e" stroke="${BASE_C}" stroke-width="2"/></g>`
          : `<g data-hf-cell="${esc(d + '|' + sy.id)}" data-hf-tip="${esc(t)}" class="vz-mark"><rect x="${cx - 9}" y="${cy - 9}" width="18" height="18" rx="4" fill="${AT[lvl].c}"/>${lvl !== 'ok' ? `<text x="${cx}" y="${cy + 4}" text-anchor="middle" class="vz-bang">${AT[lvl].s}</text>` : ''}</g>`;
      });
    });
    box.innerHTML = s + '</svg>';
  }

  // ---- due, reports, profile, documents ---------------------------------------------------------------------------------
  function dueList() {
    const rows = H.data.due;
    const want = rows.filter(d => d.status === 'due' || d.status === 'never');
    const okN = rows.length - want.length;
    return `<p class="helper">Core panel yearly, athlete panel about every 4 months, Lp(a) once in adulthood. Optional markers are never asked for.</p>
      <ul class="hf-due">${want.slice(0, 14).map(d => `<li><span class="hf-chip ${DUE[d.status][1]}">${esc(DUE[d.status][0])}</span> <b>${esc(d.name)}</b> <span class="secondary-text">${esc(d.every)}${d.last ? ', last ' + fmt(d.last) : ''}</span></li>`).join('')}</ul>
      ${want.length > 14 ? `<p class="helper">and ${want.length - 14} more.</p>` : ''}<p class="helper">${okN} test${okN !== 1 ? 's are' : ' is'} up to date.</p>`;
  }
  function reportList() {
    const R = H.data.reports;
    if (!R.length) return '<p class="helper">No lab reports yet. Upload a lab report PDF in the Team Input and Bio-Med Center (P01 Biomarkers), connect the athlete\'s health record, or send them the athlete form.</p>';
    return `<ul class="hf-reports">${R.slice().reverse().map(r => `<li><div><b>${fmt(r.date)}</b> · ${r.role === 'baseline' ? 'Baseline' : 'Test'} · ${esc(r.source)}${r.synthetic ? ' · <span class="vz-synth">SYNTHETIC</span>' : ''}</div>
      <div class="secondary-text">${esc(r.label)}: ${r.results} result(s)${r.calculated ? `, ${r.calculated} calculated` : ''}</div>
      ${r.error ? `<p class="error-text">Could not be read: ${esc(r.error)}</p>` : ''}
      ${r.not_used.length ? `<details><summary>${r.not_used.length} line(s) not used</summary><ul>${r.not_used.map(x => `<li>${esc(x)}</li>`).join('')}</ul></details>` : ''}</li>`).join('')}</ul>`;
  }
  function profileView() {
    const P = H.data.profile?.data || {}, F = H.data.profile_fields;
    const keys = Object.keys(F).filter(k => P[k]);
    if (!keys.length) return '<p class="helper">No medical history yet. The athlete can fill it in on their form, or press Edit.</p>';
    return `<dl class="hf-prof">${keys.map(k => `<dt>${esc(F[k])}</dt><dd>${esc(P[k])}</dd>`).join('')}</dl>
      <p class="helper">Updated ${esc((H.data.profile.updated_at || '').slice(0, 10))} by the ${esc(H.data.profile.source || 'coach')}.</p>`;
  }
  function docsView() {
    const ds = H.data.documents;
    return `${ds.length ? `<ul class="hf-reports">${ds.map(d => `<li><div><b>${esc(d.label)}</b> · ${d.doc_date ? fmt(d.doc_date) : 'no date'} · ${esc(H.data.doc_kinds[d.kind] || d.kind)}</div>
        <div class="secondary-text">${esc(d.name)}${d.note ? ' · ' + esc(d.note) : ''} · from the ${esc(d.source)}</div>
        <div class="actions"><a class="secondary-button small-btn" href="/api/v3/health/documents/${encodeURIComponent(d.id)}/file" target="_blank" rel="noopener">Open ↗</a><button type="button" class="secondary-button small-btn" data-hf-doc-del="${esc(d.id)}">Delete</button></div></li>`).join('')}</ul>`
      : '<p class="helper">No documents yet.</p>'}
      <p class="helper">Stored as the doctor wrote them. Health Flo does not read or interpret ECGs or scans.</p>
      <form class="hf-docform" data-hf-docform><select name="kind" aria-label="Kind">${Object.entries(H.data.doc_kinds).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select>
        <input type="date" name="doc_date" aria-label="Date"><input type="file" name="upload" accept=".pdf,.png,.jpg,.jpeg,.txt" required aria-label="File">
        <button type="submit" class="secondary-button small-btn">Add document</button></form>`;
  }
  function profileDialog() {
    const P = H.data.profile?.data || {}, F = H.data.profile_fields;
    const sel = (k, opts) => `<select name="${k}"><option value=""></option>${opts.map(o => `<option${P[k] === o ? ' selected' : ''}>${o}</option>`).join('')}</select>`;
    const input = k => k === 'sex' ? sel(k, ['male', 'female', 'not given']) : k === 'family_heart' ? sel(k, ['yes', 'no', 'not sure'])
      : ['cycle_regular', 'cycle_missed_3m'].includes(k) ? sel(k, ['yes', 'no', 'not sure', 'does not apply'])
      : k === 'last_period' ? `<input type="date" name="${k}" value="${esc(P[k] || '')}">`
      : ['medications', 'supplements', 'conditions', 'family_history', 'notes', 'allergies', 'vaccinations'].includes(k) ? `<textarea name="${k}" rows="2">${esc(P[k] || '')}</textarea>`
      : `<input name="${k}" value="${esc(P[k] || '')}">`;
    let d = $('hf-prof-dialog');
    if (!d) { d = document.createElement('dialog'); d.id = 'hf-prof-dialog'; d.className = 'hf-dialog'; document.body.appendChild(d); }
    d.innerHTML = `<form method="dialog" data-hf-profform><h3>Medical history: ${esc(H.data.athlete.name)}</h3>
      <p class="helper">Kept with the athlete's health data. Only what is useful for a doctor or coach; leave anything blank.</p>
      <div class="hf-form-grid">${Object.keys(F).map(k => `<label class="field">${esc(F[k])}${input(k)}</label>`).join('')}</div>
      <p class="error-text" data-hf-proferr hidden></p>
      <div class="dialog-actions"><button type="button" class="secondary-button" data-hf-profcancel>Cancel</button><button type="submit" class="primary-button">Save</button></div></form>`;
    d.showModal();
  }

  // ---- events --------------------------------------------------------------------------------------------------------
  document.addEventListener('click', e => {
    const v = $('view-health');
    if (!v || v.hidden || !e.target.closest) return;
    const ath = e.target.closest('[data-hf-ath]');
    if (ath) { H.data = null; return void open(ath.dataset.hfAth); }
    const sys = e.target.closest('[data-hf-sys]');
    if (sys && sys.closest('#view-health')) { if (H.sys === sys.dataset.hfSys && sys.classList.contains('hf-sys')) { H.sys = null; $('hf-drill').hidden = true; document.querySelectorAll('.hf-sys').forEach(t => t.classList.remove('active')); return; } return void drill(sys.dataset.hfSys); }
    const cell = e.target.closest('[data-hf-cell]');
    if (cell) return void showDay(cell.dataset.hfCell);
    if (e.target.closest('[data-hf-dayclose]')) { $('hf-day').hidden = true; return; }
    if (e.target.closest('[data-hf-close]')) { H.sys = null; $('hf-drill').hidden = true; document.querySelectorAll('.hf-sys').forEach(t => t.classList.remove('active')); return; }
    if (e.target.closest('[data-hf-table]')) { H.table = !H.table; return void drill(H.sys, false); }
    const ex = e.target.closest('[data-hf-explain]');
    if (ex) return void explain(ex.dataset.hfExplain, ex);
    if (e.target.closest('[data-hf-profile-edit]')) return void profileDialog();
    if (e.target.closest('[data-hf-profcancel]')) return void $('hf-prof-dialog').close();
    const del = e.target.closest('[data-hf-doc-del]');
    if (del) return void safe(async () => { await api('/v3/health/documents/' + encodeURIComponent(del.dataset.hfDocDel), {method: 'DELETE'}); await load(); });
  });
  document.addEventListener('click', e => {   // the dialog lives outside the view
    if (e.target.closest?.('[data-hf-profcancel]')) $('hf-prof-dialog')?.close();
  });
  document.addEventListener('submit', e => {
    const pf = e.target.closest?.('[data-hf-profform]');
    if (pf) {
      e.preventDefault();
      const data = Object.fromEntries(new FormData(pf).entries());
      api('/v3/health/athletes/' + encodeURIComponent(H.sel) + '/profile', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({data})})
        .then(() => { $('hf-prof-dialog').close(); return load(); })
        .catch(err => { const el = pf.querySelector('[data-hf-proferr]'); el.textContent = err.message; el.hidden = false; });
      return;
    }
    const df = e.target.closest?.('[data-hf-docform]');
    if (df) {
      e.preventDefault();
      const fd = new FormData(df);
      safe(async () => { await api('/v3/health/athletes/' + encodeURIComponent(H.sel) + '/documents', {method: 'POST', body: fd}); await load(); });
    }
  });
  const aiBox = t => `<span class="eyebrow">WHAT THIS RESULT COULD MEAN (AI, plain English)</span>${md(t)}<p class="helper">Written by Claude from the numbers above only. Not a diagnosis.</p>`;
  const sysDates = s => [...new Set(s.markers.flatMap(k => H.data.markers[k].series.map(p => p.date)).filter(Boolean))].sort();
  const dayRole = (s, d) => s.markers.some(k => H.data.markers[k].series.some(p => p.date === d && p.role === 'testing')) ? 'testing' : 'baseline';
  function repText(key) {
    const t = (H.data.report_explanations || {})[key];
    if (t) return md(t);
    if (!H.data.ai_configured) return '<p class="helper">The AI is not connected on this server, so this report is not explained.</p>';
    if ((H.data.ai_auto || {}).status === 'ai_off') return '<p class="helper">This athlete is left out of AI, so this report is not explained.</p>';
    if ((H.data.ai_auto || {}).status === 'running') return '<p class="helper hf-ai-wait">Claude is writing what this report shows…</p>';
    return '<p class="helper">Not written yet. It is tried again the next time this athlete is opened.</p>';
  }
  function repList(s) {
    return sysDates(s).map(d => {
      const role = dayRole(s, d);
      return `<article class="hf-rep" data-hf-rep="${esc(d + '|' + s.id)}"><div class="hf-rep-top"><b>${fmt(d)}</b><span class="hf-tier">${role === 'testing' ? 'Test report' : 'Baseline report'}</span></div>${repText(d + '|' + s.id)}</article>`;
    }).join('');
  }
  function showDay(key) {
    const [d, sid] = key.split('|'), s = H.data.systems.find(x => x.id === sid), box = $('hf-day');
    if (!s || !box) return;
    box.hidden = false; box.dataset.key = key;
    box.innerHTML = `<span class="eyebrow">${esc(s.name.toUpperCase())}, ${esc(fmt(d).toUpperCase())} · ${dayRole(s, d) === 'testing' ? 'TEST REPORT' : 'BASELINE REPORT'} (AI, plain English)</span>
      ${repText(key)}<p class="helper">Written by Claude from the results of that report only. Not a diagnosis.</p>
      <div class="actions"><button type="button" class="secondary-button small-btn" data-hf-sys="${esc(sid)}">Open ${esc(s.name)}</button><button type="button" class="secondary-button small-btn" data-hf-dayclose>Close</button></div>`;
  }
  function refreshReports() {
    const box = $('hf-day');
    if (box && !box.hidden && box.dataset.key) showDay(box.dataset.key);
    const list = $('hf-reps-list'), s = H.sys && H.data.systems.find(x => x.id === H.sys);
    if (list && s) list.innerHTML = repList(s);
  }
  function aiCell(m) {
    if (m.ai_explanation) return `<div class="hf-ai-text">${aiBox(m.ai_explanation)}</div>`;
    if (!H.data.ai_configured) return '<span class="helper">The AI is not connected on this server; the written explanation above is shown.</span>';
    if ((H.data.ai_auto || {}).status === 'ai_off') return '<span class="helper">This athlete is left out of AI; the written explanation above is shown.</span>';
    if ((H.data.ai_auto || {}).status === 'running') return '<p class="helper hf-ai-wait">Claude is writing what this result could mean…</p>';
    return `<button type="button" class="secondary-button small-btn" data-hf-explain="${esc(m.id)}">Write what this result could mean (AI)</button>`;
  }
  async function explain(mid, btn) {   // only when the automatic writer could not do this one
    btn.disabled = true; btn.textContent = 'Claude is reading this result…';
    try {
      const r = await api('/v3/health/athletes/' + encodeURIComponent(H.sel) + '/explain', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({metric_id: mid})});
      H.data.markers[mid].ai_explanation = r.explanation;
      fillAI(mid); autoLine();
    } catch (err) {
      btn.insertAdjacentHTML('afterend', `<p class="error-text">${esc(err.message)}</p>`);
      btn.disabled = false; btn.textContent = 'Write what this result could mean (AI)';
    }
  }
  addEventListener('resize', () => { if (H.data && !$('view-health')?.hidden) timeline(); });

  window.AtlasHealth = {open, reload: () => H.sel && safe(load)};
})();
