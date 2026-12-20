/* ANAT-002 / ANAT-004 additions to the 3D Analysis Buddy (owner 2026-12-19 21:37Z "add the code to the atlas").
   Purely additive: this file only ADDS panels next to the existing 3D body window (v2/body3d.js). It asks the server
   whether the switch is on (GET /api/v3/body3d/anat/status, 404 when ATLAS_ANAT004 is off) and does nothing otherwise.

   What it adds, all read from the server, nothing calculated here (backend/atlas/anat.py):
   - "Evidence on the body": each result at the selected part marked Measured / Derived / Simulated / Missing with a
     colour AND a line pattern, never colour alone (WCAG 2.2, 1.4.1 Use of Color).
   - a "No scan" card: the body is one reference body, not the athlete's anatomy (the scans tab stays removed, 13 Dec).
   - a Sensor section under the selected part: SENIAM surface-EMG placement, when one is published for that part.
   - a date chip when the body was opened from a day in the Visualization Buddy, with "Back to timeline".
   - the CT test panel (ANAT-002): numbers only from a reviewed result file. No CT images or masks.
   - evidence marks ON the body (owner 2026-12-19 22:59Z): each callout line drawn from a body part takes the colour and
     line pattern of its result's state, in the same colours as the legend badges. Owner 2026-12-20 02:50Z: no letters or
     rings on the body ("too dense"), only the colour-coded lines. The results colours on the tissues themselves are unchanged.
   - imaging-tools placeholder + sample body slot (owner 2026-12-20 03:50Z "combine both so when we find the placeholder,
     we can add it"): a raw scan saved before TotalSegmentator is installed shows as "waiting for the imaging tools"; a
     "Sample body" button stays disabled until a public, pre-traced CT is added to the slot (backend/atlas/ct_sample.py). */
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
    svg.querySelectorAll('polyline.bd-ov-pin[data-metric]').forEach(line => {
      const state = stateOf(line.dataset.metric), L = LOOK[state];
      line.setAttribute('stroke', L.c); line.setAttribute('stroke-width', '2.2'); line.setAttribute('stroke-linecap', 'round');
      line.style.opacity = '1'; line.style.stroke = L.c;
      if (L.dash) line.setAttribute('stroke-dasharray', L.dash);
    });
  };

  async function get(path) {
    const res = await fetch('/api/v3' + path, {cache: 'no-store'});
    if (!res.ok) throw new Error(`${res.status}`);
    return res.json();
  }
  const body = () => window.AtlasBody3D?.state;

  function badge(state) {
    const s = A.status?.states?.[state]; if (!s) return '';
    return `<span class="an-badge an-${esc(state)}" title="${esc(s.text)}">${esc(s.name)}</span>`;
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
    $('an-legend').innerHTML = '<div class="eyebrow">EVIDENCE ON THE BODY</div><p class="helper">Where each result at a part of the body comes from. Each state has its own colour and line pattern.</p>' +
      Object.keys(A.status.states).map(k => `<div class="an-leg">${badge(k)}${lineSample(k)}<small>${esc(A.status.states[k].text)}</small></div>`).join('') +
      `<label class="an-toggle"><input type="checkbox" id="an-marks"${A.marks ? ' checked' : ''}> Colour the label lines on the body</label>
       <p class="helper">On the body: each label line takes its result's colour and line pattern. The yellow dashed lines between parts are the existing cross-pipeline links, not a state.</p>`;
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

  // ---- the athlete's own body from their CT scan (owner 2026-12-20: "the CT scans are used to make an athlete body and
  //      if not the original one is used"). Research only, not a diagnosis; a radiologist's review is recorded here.
  const DECISION = {agree: 'Agrees with the scan', corrections_needed: 'Corrections needed', not_reviewable: 'Could not be judged'};
  // Which body is on the stage: the athlete's own scan (default when there is one), the sample body (a public CT, once
  // one is added: owner 2026-12-20 03:50Z) or the reference body.
  function mode() {
    if (A.bodyMode === 'sample' && A.sample?.status === 'ready') return 'sample';
    if (A.bodyMode === 'reference') return 'reference';
    return A.scan?.status === 'scan' ? 'scan' : 'reference';
  }
  function switchHtml() {
    const m = mode(), hasScan = A.scan?.status === 'scan', hasSample = A.sample?.status === 'ready';
    const b = (id, label, on, ok, why) => `<button type="button" class="secondary-button small-btn${on ? ' active' : ''}" data-an-body="${id}" aria-pressed="${on}"${ok ? '' : ` disabled title="${esc(why)}"`}>${label}</button>`;
    return `<div class="an-switch" role="group" aria-label="Which body">
        ${b('scan', "Athlete's own scan", m === 'scan', hasScan, 'No traced CT scan for this athlete yet.')}
        ${b('sample', 'Sample body', m === 'sample', hasSample, 'No sample CT body has been added yet.')}
        ${b('reference', 'Reference body', m === 'reference', true, '')}</div>
      ${m === 'sample' ? `<p class="an-warn"><strong>SAMPLE BODY, not this athlete.</strong> ${esc(A.sample.provenance.dataset)}, case ${esc(A.sample.provenance.case_id)} (${esc(A.sample.provenance.licence)}). ${esc(A.sample.provenance.attribution)}${A.sample.synthetic ? ' SYNTHETIC test image.' : ''}</p>` : ''}
      ${hasSample ? '' : `<details><summary>Sample body: none added yet</summary><p class="helper">${esc(A.sample?.text || '')}</p><ul class="an-list">${(A.sample?.requirements || []).map(r => `<li><small>${esc(r)}</small></li>`).join('')}</ul></details>`}`;
  }
  function waitingHtml(list) {
    if (!list?.length) return '';
    return `<div class="eyebrow">WAITING FOR THE IMAGING TOOLS</div>
      <ul class="an-list">${list.map(w => `<li><strong>${esc(w.label)}</strong><small>${esc(w.measurement_date || String(w.created_at).slice(0, 10))} · saved, not traced yet</small></li>`).join('')}</ul>
      <p class="helper">${esc(A.scan.tools_text || '')}</p>`;
  }
  function scanCard() {
    const sc = A.scan, box = $('an-scan'); if (!box) return;
    if (!sc || sc.status !== 'scan') {
      const msg = sc?.status === 'waiting' ? `<strong>${esc(sc.text)}</strong>` : `<strong>No CT scan.</strong> ${esc(sc?.text || '')}`;
      box.innerHTML = `<div class="eyebrow">ATHLETE'S OWN BODY</div><p>${msg}</p>${sc ? waitingHtml(sc.waiting) : ''}${switchHtml()}`;
      return;
    }
    const own = mode() === 'scan';
    const rows = sc.structures.map(x => `<tr><td>${esc(x.snomed || x.ts_label)}</td><td>${x.touches_border ? 'cut off by the scan edge' : `${n3(x.volume_ml)} mL`}</td>
      <td>${x.hu_mean != null ? `${n3(x.hu_mean)} HU` : '–'}</td><td>${x.body_region ? `<button type="button" class="link-button" data-an-region="${esc(x.body_region)}">${esc(x.body_region)}</button>` : 'not on the reference body'}</td></tr>`).join('');
    const signed = sc.signoff.length
      ? `<ul class="an-list">${sc.signoff.map(r => `<li><strong>${esc(DECISION[r.decision])}</strong><small>${esc(r.reviewer)} (${esc(r.role)}), ${esc(String(r.created_at).slice(0, 16).replace('T', ' '))} UTC${r.note ? ': ' + esc(r.note) : ''}</small></li>`).join('')}</ul>`
      : '<p class="an-warn"><strong>Not reviewed.</strong> No radiologist has checked this scan\'s outlines yet.</p>';
    box.innerHTML = `<div class="eyebrow">ATHLETE'S OWN BODY (CT)</div>
      <p class="an-warn"><strong>${esc(sc.note)}</strong></p>
      ${sc.synthetic ? '<p class="an-warn"><strong>SYNTHETIC.</strong> A made-up phantom scan, not anatomy.</p>' : ''}
      <p class="helper">${esc(sc.label)} · ${esc(sc.date || 'no date')} · ${esc(sc.protocol || '')} · contrast: ${esc(sc.contrast || 'not known')} · ${sc.structures.length} structures</p>
      ${switchHtml()}
      <p class="helper" id="an-scan-pick">${own ? 'Click a structure on the scan to see its results on the body.' : ''}</p>
      ${waitingHtml(sc.waiting)}
      <details><summary>Every structure on the scan</summary><div class="table-scroll"><table class="metrics-table an-table"><thead><tr><th>Structure</th><th>Volume</th><th>Attenuation</th><th>3D body part</th></tr></thead><tbody>${rows}</tbody></table></div>
        <p class="helper">Volumes from TotalSegmentator outlines (voxels x voxel size). Not compared with population ranges yet; compared with the athlete's own earlier scans in the P07 report.</p></details>
      <div class="eyebrow">RADIOLOGIST REVIEW</div>${signed}
      <details><summary>Record a review</summary><form class="an-signoff" data-shelf="${esc(sc.shelf_id)}">
        <label>Name <input name="reviewer" required minlength="2" maxlength="120"></label>
        <label>Role <input name="role" value="Radiologist" maxlength="80"></label>
        <label>Decision <select name="decision">${Object.entries(DECISION).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select></label>
        <label>Note <textarea name="note" maxlength="2000" rows="2"></textarea></label>
        <button type="submit" class="secondary-button small-btn">Save review</button>
        <p class="helper">The app has no logins, so this records the name typed here; it is not a verified signature.</p></form></details>`;
  }
  function source() {
    const m = mode();
    if (m === 'scan') return {key: A.scan.shelf_id, url: A.scan.shapes_url, what: "The athlete's scan"};
    if (m === 'sample') return {key: 'sample', url: A.sample.shapes_url, what: 'The sample body'};
    return null;
  }
  function stageBody() { if (source()) showScan(); else hideScan(); }
  async function showScan() {
    const stage = $('bd-stage'), src = source(); if (!stage || !src) return;
    let host = $('an-scan-host');
    if (!host) { host = document.createElement('div'); host.id = 'an-scan-host'; host.className = 'an-scan-host'; stage.append(host); }
    stage.classList.add('an-scan-on');
    if (A.view && A.viewFor === src.key) { A.view.resize(); return; }
    A.view?.dispose(); A.view = null; host.innerHTML = '';
    try {
      const mod = await import('./anat-scan.js');
      const res = await fetch(src.url, {cache: 'no-store'});
      if (!res.ok) throw new Error(`${res.status}`);
      const doc = await res.json();
      A.view = new mod.ScanView(host, u => {
        const t = $('an-scan-pick');
        if (t) t.textContent = `${u.label.replace(/_/g, ' ')}${u.cut ? ' (cut off by the scan edge, no volume)' : ''}${u.region ? '' : ': not a part of the reference body'}`;
        if (u.region && body()?.athlete) window.AtlasBody3D.openWindow(body().athlete, u.region);
      });
      A.viewFor = src.key;
      A.view.load(doc);
    } catch (e) {
      host.innerHTML = `<p class="helper an-scan-err">${src.what} could not be drawn (${esc(e.message)}). The reference body is shown.</p>`;
      stage.classList.remove('an-scan-on');
    }
  }
  function hideScan() {
    $('bd-stage')?.classList.remove('an-scan-on');
    if (A.athlete !== A.viewAthlete) { A.view?.dispose(); A.view = null; A.viewFor = null; $('an-scan-host')?.remove(); }
  }

  async function athleteChanged(id) {
    if (id !== A.athlete) { A.view?.dispose(); A.view = null; A.viewFor = null; $('an-scan-host')?.remove(); $('bd-stage')?.classList.remove('an-scan-on'); }
    A.athlete = id; A.viewAthlete = id; A.evidence = null; A.scan = null;
    try {
      const [scan, ev, sample] = await Promise.all([get(`/body3d/athletes/${encodeURIComponent(id)}/scan`),
        get(`/body3d/athletes/${encodeURIComponent(id)}/evidence-states`), A.sample ? A.sample : get('/body3d/ct/sample').catch(() => null)]);
      if (A.athlete !== id) return;
      A.scan = scan; A.sample = sample;
      scanCard();
      stageBody();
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
    const which = e.target.closest('[data-an-body]');
    if (which && !which.disabled) { A.bodyMode = which.dataset.anBody; scanCard(); stageBody(); }
  });
  document.addEventListener('submit', async e => {
    const form = e.target.closest?.('form.an-signoff'); if (!form || !A.enabled) return;
    e.preventDefault();
    const f = new FormData(form);
    const res = await fetch(`/api/v3/body3d/ct/scans/${encodeURIComponent(form.dataset.shelf)}/signoff`, {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(Object.fromEntries(f.entries()))});
    if (!res.ok) { form.querySelector('.helper').textContent = `Not saved (${res.status}). Check the name and decision.`; return; }
    A.scan.signoff = (await res.json()).signoff; scanCard();
  });
  document.addEventListener('atlas-body3d', onPaint);

  get('/body3d/anat/status').then(s => { A.status = s; A.enabled = true; document.documentElement.classList.add('anat-on'); onPaint(); })
    .catch(() => { A.enabled = false; });   // 404: the switch is off, so nothing is added anywhere
})();
