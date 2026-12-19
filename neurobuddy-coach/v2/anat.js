/* ANAT-002 / ANAT-004 additions to the 3D Analysis Buddy (owner 2026-12-19 21:37Z "add the code to the atlas").
   Purely additive: this file only ADDS panels next to the existing 3D body window (v2/body3d.js). It asks the server
   whether the switch is on (GET /api/v3/body3d/anat/status, 404 when ATLAS_ANAT004 is off) and does nothing otherwise.

   What it adds, all read from the server, nothing calculated here (backend/atlas/anat.py):
   - "Evidence on the body": each result at the selected part marked Measured / Derived / Simulated / Missing with a
     letter AND a pattern, never colour alone (WCAG 2.2, 1.4.1 Use of Color).
   - a "No scan" card: the body is one reference body, not the athlete's anatomy (the scans tab stays removed, 13 Dec).
   - a Sensor section under the selected part: SENIAM surface-EMG placement, when one is published for that part.
   - a date chip when the body was opened from a day in the Visualization Buddy, with "Back to timeline".
   - the CT test panel (ANAT-002): numbers only from a reviewed result file. No CT images or masks.
   - evidence marks ON the body (owner 2026-12-19 22:59Z): each callout line drawn from a body part takes the colour and
     line pattern of its result's state, and every part with a result gets a small ring with the state's letter, in the
     same colours as the legend badges. The results colours on the tissues themselves are unchanged. */
(() => {
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const n3 = v => v === null || v === undefined ? '–' : Number(Number(v).toPrecision(3)).toString();
  const A = {enabled: false, status: null, states: {}, athlete: null, sensors: new Map(), ct: null, date: null};
  window.AtlasAnat = A;
  // same colours as the legend badges (v2/anat.css); the pattern repeats the state so colour is never the only cue
  const LOOK = {measured: {c: '#4fc3a1', dash: ''}, derived: {c: '#8fb4ff', dash: '7 4'},
                simulated: {c: '#e0a84c', dash: '1.5 4'}, missing: {c: '#9aa3b2', dash: '2 6'}};
  const ORDER = ['measured', 'derived', 'simulated', 'missing'];
  const MARKS_KEY = 'atlas.anat.marks';
  A.marks = localStorage.getItem(MARKS_KEY) !== 'off';
  const SVGNS = 'http://www.w3.org/2000/svg';
  const el = (tag, attrs) => { const e = document.createElementNS(SVGNS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; };
  function lineSample(state) {
    const L = LOOK[state];
    return `<svg class="an-sample" width="34" height="10" aria-hidden="true"><line x1="1" y1="5" x2="33" y2="5" stroke="${L.c}" stroke-width="2.5" stroke-linecap="round"${L.dash ? ` stroke-dasharray="${L.dash}"` : ''}/></svg>`;
  }
  function redrawMarks() { if (A.svg && A.regionScreen) A.overlay(A.svg, A.regionScreen); }   // only the marks: no repaint of the body
  function stateOf(key) { return A.evidence?.[key]?.state || 'missing'; }

  // called by body3d.js overlay() every time the labels are redrawn (camera moves, date changes)
  A.overlay = (svg, regionScreen) => {
    A.svg = svg; A.regionScreen = regionScreen;
    svg.querySelectorAll('.an-mark').forEach(m => m.remove());
    if (!A.enabled || !A.marks || !A.evidence) {
      svg.querySelectorAll('polyline.bd-ov-pin[data-metric]').forEach(l => { l.removeAttribute('style'); ['stroke', 'stroke-width', 'stroke-dasharray', 'stroke-linecap'].forEach(a => l.removeAttribute(a)); });
      return;
    }
    const st = body(); const f = st?.data?.frames?.[st.frame]; if (!f) return;
    const pinned = new Set();
    svg.querySelectorAll('polyline.bd-ov-pin[data-metric]').forEach(line => {
      const state = stateOf(line.dataset.metric), L = LOOK[state];
      line.setAttribute('stroke', L.c); line.setAttribute('stroke-width', '2.2'); line.setAttribute('stroke-linecap', 'round');
      line.style.opacity = '1'; line.style.stroke = L.c;
      if (L.dash) line.setAttribute('stroke-dasharray', L.dash);
      pinned.add(line.dataset.part);
    });
    const byRegion = new Map();
    for (const [key, m] of Object.entries(st.data.metrics || {})) {
      if (!f.rows?.[key]) continue;
      for (const r of m.parts || []) { if (!byRegion.has(r)) byRegion.set(r, {measured: 0, derived: 0, simulated: 0, missing: 0}); byRegion.get(r)[stateOf(key)]++; }
    }
    for (const [region, n] of byRegion) {
      const p = regionScreen(region); if (!p) continue;
      const state = ORDER.reduce((best, k) => n[k] > n[best] ? k : best, ORDER[0]), L = LOOK[state];
      const g = el('g', {class: 'an-mark'});
      const title = el('title', {}); title.textContent = `${region}: ` + ORDER.filter(k => n[k]).map(k => `${n[k]} ${A.status.states[k].name.toLowerCase()}`).join(', ');
      const ring = el('circle', {cx: p[0], cy: p[1], r: pinned.has(region) ? 8 : 7, fill: '#0b1020', 'fill-opacity': '.75', stroke: L.c, 'stroke-width': '2.2'});
      if (L.dash) ring.setAttribute('stroke-dasharray', state === 'derived' ? '4 2.5' : L.dash);
      const t = el('text', {x: p[0], y: p[1] + 3.5, 'text-anchor': 'middle', class: 'an-mark-letter', fill: L.c});
      t.textContent = A.status.states[state].letter;
      g.append(title, ring, t); svg.append(g);
    }
  };

  async function get(path) {
    const res = await fetch('/api/v3' + path, {cache: 'no-store'});
    if (!res.ok) throw new Error(`${res.status}`);
    return res.json();
  }
  const body = () => window.AtlasBody3D?.state;

  function badge(state) {
    const s = A.status?.states?.[state]; if (!s) return '';
    return `<span class="an-badge an-${esc(state)}" title="${esc(s.text)}"><b>${esc(s.letter)}</b> ${esc(s.name)}</span>`;
  }

  // ---- panels in the side column ------------------------------------------------------------------------------------
  function ensurePanels() {
    const side = document.querySelector('#bd-window .bd-side');
    if (!side || $('an-side')) return !!side;
    const box = document.createElement('section');
    box.id = 'an-side'; box.className = 'an-side'; box.setAttribute('aria-label', 'Evidence, scan and CT test');
    box.innerHTML = `<div class="an-card" id="an-legend"></div>
      <div class="an-card an-noscan" id="an-scan"></div>
      <details class="an-card" id="an-ct"><summary>CT test (ANAT-002): research numbers</summary><div id="an-ct-body"><p class="helper">Loading…</p></div></details>`;
    side.prepend(box);
    $('an-legend').innerHTML = '<div class="eyebrow">EVIDENCE ON THE BODY</div><p class="helper">Where each result at a part of the body comes from. Letters and line patterns as well as colour.</p>' +
      Object.keys(A.status.states).map(k => `<div class="an-leg">${badge(k)}${lineSample(k)}<small>${esc(A.status.states[k].text)}</small></div>`).join('') +
      `<label class="an-toggle"><input type="checkbox" id="an-marks"${A.marks ? ' checked' : ''}> Show these lines and rings on the body</label>
       <p class="helper">On the body: each label line and the ring on each part take its result's colour and line pattern. A ring shows the state of most results at that part; hover it for the counts. The yellow dashed lines between parts are the existing cross-pipeline links, not a state.</p>`;
    $('an-marks').addEventListener('change', e => { A.marks = e.target.checked; localStorage.setItem(MARKS_KEY, A.marks ? 'on' : 'off'); redrawMarks(); });
    $('an-ct').addEventListener('toggle', () => { if ($('an-ct').open) loadCt(); });
    return true;
  }

  function dateChip() {
    const head = document.querySelector('#bd-window .bd-head');
    if (!head) return;
    let chip = $('an-date');
    if (!A.date) { chip?.remove(); return; }
    if (!chip) { chip = document.createElement('span'); chip.id = 'an-date'; chip.className = 'an-date'; head.append(chip); }
    chip.innerHTML = `Opened from the timeline: ${esc(A.date)} <button type="button" class="link-button" data-an-back>Back to timeline</button>`;
  }

  async function athleteChanged(id) {
    A.athlete = id; A.evidence = null;
    try {
      const [scan, ev] = await Promise.all([get(`/body3d/athletes/${encodeURIComponent(id)}/scan`),
        get(`/body3d/athletes/${encodeURIComponent(id)}/evidence-states`)]);
      if (A.athlete !== id) return;
      $('an-scan').innerHTML = `<div class="eyebrow">SCAN</div><p><strong>No scan.</strong> ${esc(scan.text)}</p>`;
      A.evidence = ev.metrics;
      redrawMarks();
    } catch (e) { $('an-scan').innerHTML = `<p class="helper">Scan status could not be read (${esc(e.message)}).</p>`; }
    regionPanel();
  }

  // ---- what the selected part shows: evidence states + sensor ------------------------------------------------------
  async function regionPanel() {
    const st = body(); const box = $('bd-region');
    if (!st?.data || !box || !st.selected) return;
    const region = st.selected;
    const f = st.data.frames?.[st.frame];
    const keys = Object.entries(st.data.metrics || {}).filter(([k, m]) => (m.parts || []).includes(region) && f?.rows?.[k]).map(([k]) => k);
    const ev = A.evidence || {};
    const list = keys.length ? keys.map(k => {
      const e = ev[k] || {state: 'missing'}; const m = st.data.metrics[k];
      return `<li>${badge(e.state)} <span>${esc(m.pipeline_id)} · ${esc(m.label)}${e.reported ? ' <small>(reported)</small>' : ''}</span></li>`;
    }).join('') : `<li>${badge('missing')} <span>No result at this part of the body for this date.</span></li>`;
    let sec = $('an-region');
    if (!sec || !box.contains(sec)) { sec = document.createElement('section'); sec.id = 'an-region'; sec.className = 'an-region'; box.append(sec); }
    sec.dataset.region = region;
    sec.innerHTML = `<div class="eyebrow">EVIDENCE HERE</div><ul class="an-list">${list}</ul><div id="an-sensor"></div>`;
    let s = A.sensors.get(region);
    if (!s) { try { s = await get(`/body3d/sensors/${encodeURIComponent(region)}`); A.sensors.set(region, s); } catch (e) { s = {has_sensor: false, text: `Sensor catalogue could not be read (${e.message}).`}; } }
    if (sec.dataset.region !== region || !$('an-sensor')) return;
    $('an-sensor').innerHTML = '<div class="eyebrow">SENSOR</div>' + (!s.has_sensor ? `<p class="helper">${esc(s.text)}</p>` :
      `<p class="helper">${esc(s.sensor.type)}, read by ${esc(s.sensor.reader?.name || s.sensor.reader)}. ${s.status === 'transcribed_unchecked' ? 'Placement text transcribed from SENIAM, not yet checked against the source.' : ''}</p>
       <ul class="an-list">${s.muscles.map(m => `<li><strong>${esc(m.name)}</strong><small>${esc(m.placement)}</small></li>`).join('')}</ul>`);
  }

  // ---- CT test panel: numbers only ----------------------------------------------------------------------------------
  async function loadCt() {
    const box = $('an-ct-body'); if (!box) return;
    try { A.ct = await get('/body3d/ct-benchmark'); } catch (e) { box.innerHTML = `<p class="helper">The CT test results could not be read (${esc(e.message)}).</p>`; return; }
    const r = A.ct;
    const refused = r.refused?.length ? `<p class="helper">${r.refused.length} result file(s) were refused: ${r.refused.map(x => `${esc(x.file)} (${esc(x.problems[0])})`).join('; ')}</p>` : '';
    if (r.status === 'none') { box.innerHTML = `<p class="helper">${esc(r.text)}</p>${refused}`; return; }
    const models = r.models || [];
    const banner = (r.synthetic ? '<p class="an-warn"><strong>SYNTHETIC.</strong> Made-up numbers that test the panel. Not a benchmark.</p>' : '') +
      (r.status === 'blocked' ? `<p class="an-warn"><strong>Blocked.</strong> ${esc(r.blocked?.reason)} Next: ${esc(r.blocked?.unblock_by)} (${esc(r.blocked?.next_date)}).</p>` : '') +
      (r.status === 'smoke_test' ? '<p class="an-warn"><strong>Smoke test.</strong> A few cases to check the pipeline runs. Not a result.</p>' : '');
    const head = `<p class="helper">${esc(r.note)}</p>${banner}
      <p class="helper">${esc(r.dataset.name)} · ${r.dataset.cases} scans · ${esc(r.dataset.licence)} · run ${esc(r.run_date)} · protocol ${esc(r.protocol_version)}</p>
      <ul class="an-list">${models.map(m => `<li><strong>${esc(m.name)} ${esc(m.version)}</strong><small>${esc(m.licence)} · ${m.validation === 'peer_reviewed' ? 'peer reviewed' : m.validation === 'preprint_only' ? 'preprint only, not peer reviewed' : 'no published validation'}</small></li>`).join('')}</ul>`;
    const rowsHtml = (r.structures || []).map(s => `<tr>
        <td>${s.body_region ? `<button type="button" class="link-button" data-an-region="${esc(s.body_region)}">${esc(s.ts_label)}</button>` : esc(s.ts_label)}<small>${esc(s.match)}</small></td>
        ${models.map(m => { const x = s.results[m.id]; return x ? `<td>${n3(x.dice.median)} <small>[${n3(x.dice.ci_low)}–${n3(x.dice.ci_high)}]</small></td><td>${n3(x.nsd.median)}</td>` : '<td>–</td><td>–</td>'; }).join('')}
        <td>${s.comparison ? `${n3(s.comparison.p_holm)}${s.comparison.significant ? ' ✱' : ''}` : '–'}</td></tr>`).join('');
    box.innerHTML = head + `<div class="table-scroll"><table class="metrics-table an-table"><thead><tr><th>Structure</th>
      ${models.map(m => `<th>${esc(m.name)} Dice</th><th>NSD</th>`).join('')}<th>p (Holm)</th></tr></thead><tbody>${rowsHtml}</tbody></table></div>
      <p class="helper">Dice and NSD: median with 95% bootstrap interval, higher is better (Metrics Reloaded). ✱ = difference significant after Holm correction. Click a structure to show its part on the body.</p>
      ${(r.limits || []).length ? `<p class="helper"><strong>Limits:</strong> ${r.limits.map(esc).join(' ')}</p>` : ''}${refused}`;
  }

  // ---- open the body on a date from the Visualization Buddy ---------------------------------------------------------
  async function openOnDate(athlete, date) {
    A.date = date;
    location.hash = '#body';
    await window.AtlasBody3D?.openWindow?.(athlete);
    const st = body(); const i = (st?.data?.frames || []).findIndex(f => String(f.date).slice(0, 10) === String(date).slice(0, 10));
    const sl = $('bd-slider');
    if (i >= 0 && sl) { sl.value = String(i); sl.dispatchEvent(new Event('input')); }
    dateChip();
  }

  function onPaint() {
    if (!A.enabled || !ensurePanels()) return;
    const st = body();
    if (st?.athlete && st.athlete !== A.athlete) athleteChanged(st.athlete);
    else regionPanel();
    dateChip();
  }

  document.addEventListener('click', e => {
    if (!A.enabled) return;
    const open = e.target.closest('[data-body-open]');
    if (open) { e.preventDefault(); openOnDate(open.dataset.bodyOpen, open.dataset.bodyDate); return; }
    if (e.target.closest('[data-an-back]')) { A.date = null; dateChip(); $('bd-close')?.click(); location.hash = '#viz'; return; }
    const reg = e.target.closest('[data-an-region]');
    if (reg && body()?.athlete) window.AtlasBody3D.openWindow(body().athlete, reg.dataset.anRegion);
  });
  document.addEventListener('atlas-body3d', onPaint);

  get('/body3d/anat/status').then(s => { A.status = s; A.enabled = true; document.documentElement.classList.add('anat-on'); onPaint(); })
    .catch(() => { A.enabled = false; });   // 404: the switch is off, so nothing is added anywhere
})();
