/* Imaging tab (owner 2026-12-13): brain and body display built from the pipelines, brain and body scans, and free
   research outlines (SynthSeg, DeepACSA) that run on the Atlas server. Nothing is calculated here: colours and numbers
   come from the server, which takes them from the pipeline reports and the outline runs. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const num = v => v === null || v === undefined || Number.isNaN(v) ? '–' : (typeof v === 'number' ? Number(v.toPrecision(4)).toString() : String(v));
  const STORE = 'atlas.imaging';
  const st = {opts: null, dir: null, athlete: null, map: null, sel: {kind: 'region', id: 'brain'}, metric: '', scan: null,
              view: {axis: 'axial', index: null, wc: null, ww: null, seg: ''}, poll: null};
  const STATUS_NAME = {outside: 'Outside personal range', within: 'Within personal range', descriptive: 'No baseline yet', none: 'No data'};

  async function api(path, options = {}) {
    const res = await fetch('/api' + path, {cache: 'no-store', ...options});
    const body = await res.json().catch(() => null);
    if (!res.ok) {
      const d = body?.detail;
      throw new Error(typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`);
    }
    return body;
  }
  const post = (path, obj) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(obj)});
  function notify(msg, type = 'normal') { const el = $('global-banner'); el.textContent = msg; el.className = 'banner' + (type === 'error' ? ' error' : type === 'success' ? ' success' : ''); el.hidden = false; }
  async function safe(fn) { try { await fn(); } catch (e) { notify(e.message, 'error'); console.error(e); } }
  const remember = () => { try { localStorage.setItem(STORE, JSON.stringify({athlete: st.athlete})); } catch {} };
  const recall = () => { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } };

  // ------------------------------------------------------------------ load and pick an athlete
  async function load(athleteId) {
    if (!st.opts) {
      st.opts = await api('/v3/imaging/options');
      $('img-notice').textContent = st.opts.not_diagnostic;
      $('img-region').innerHTML = Object.entries(st.opts.regions).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('');
      $('img-modality').innerHTML += Object.entries(st.opts.modalities).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('');
      $('img-pipeline').innerHTML += st.opts.pipelines.map(p => `<option value="${esc(p.id)}">${esc(p.id)} ${esc(p.name)}</option>`).join('');
    }
    st.dir = await api('/v3/directory');
    const teams = st.dir.teams.filter(t => t.athletes.length);
    if (!teams.length) {
      $('img-body').hidden = true; $('img-empty').hidden = false;
      $('img-empty').innerHTML = '<p>No athletes yet. Add a team and athletes in <a href="#intake">Input</a>; their pipeline results appear here.</p>';
      $('img-team').innerHTML = $('img-athlete').innerHTML = '';
      return;
    }
    $('img-empty').hidden = true;
    const want = athleteId || st.athlete || recall().athlete;
    const team = teams.find(t => t.athletes.some(a => a.id === want)) || teams[0];
    $('img-team').innerHTML = teams.map(t => `<option value="${esc(t.id)}" ${t.id === team.id ? 'selected' : ''}>${esc(t.name)}</option>`).join('');
    fillAthletes(team, want);
    await openAthlete($('img-athlete').value);
  }
  function fillAthletes(team, want) {
    const a = team.athletes.find(x => x.id === want) || team.athletes[0];
    $('img-athlete').innerHTML = team.athletes.map(x => `<option value="${esc(x.id)}" ${x.id === a.id ? 'selected' : ''}>${esc(x.name)}</option>`).join('');
  }
  $('img-team').addEventListener('change', () => safe(async () => {
    const t = st.dir.teams.find(x => x.id === $('img-team').value); fillAthletes(t); await openAthlete($('img-athlete').value);
  }));
  $('img-athlete').addEventListener('change', () => safe(() => openAthlete($('img-athlete').value)));

  async function openAthlete(id) {
    if (st.athlete !== id) { st.scan = null; st.sel = {kind: 'region', id: 'brain'}; T.picked = {}; T.stat = {}; T.mode = {}; T.tl = {}; T.frame = {}; T.band = {}; T.stage = {}; }
    st.athlete = id; remember();
    st.map = await api(`/v3/imaging/athletes/${id}/map`);
    $('img-body').hidden = false;
    renderMaps(); renderDetail(); renderMeasures(); renderScanList(); safe(render3d);
    if (st.scan && st.map.scans.some(s => s.id === st.scan.id)) await openScan(st.scan.id, true);
    else $('img-viewer').innerHTML = '<div class="empty">Choose a scan to view it.</div>';
  }

  // ------------------------------------------------------------------ brain (EEG electrodes) and body figures
  function zColour(z) {
    if (z === null || z === undefined || !Number.isFinite(z)) return '#536675';
    const p = Math.min(1, Math.abs(z) / 5);
    return z < 0 ? `rgb(${Math.round(45 - 12 * p)},${Math.round(115 - 55 * p)},${Math.round(175 + 65 * p)})`
                 : `rgb(${Math.round(90 + 155 * p)},${Math.round(120 - 65 * p)},${Math.round(115 - 65 * p)})`;
  }
  function electrodeZ(e) {
    if (st.metric) return e.metrics[st.metric]?.z ?? null;
    let best = null;                                   // largest change of any statistic, with its sign
    for (const m of Object.values(e.metrics)) if (Number.isFinite(m.z) && (best === null || Math.abs(m.z) > Math.abs(best))) best = m.z;
    return best;
  }
  function renderMaps() {
    const m = st.map, regions = Object.fromEntries(m.regions.map(r => [r.id, r]));
    const metrics = m.brain.metrics;
    $('img-eeg-metric').innerHTML = `<option value="">Largest change of any statistic</option>` + metrics.map(x => `<option value="${esc(x)}" ${x === st.metric ? 'selected' : ''}>${esc(x)}</option>`).join('');
    $('img-eeg-metric').disabled = !metrics.length;
    const els = m.brain.electrodes.filter(e => e.pos);
    const brainCls = `img-r img-${regions.brain.status}${st.sel.kind === 'region' && st.sel.id === 'brain' ? ' img-sel' : ''}`;
    $('img-brain').innerHTML = `<svg viewBox="-1.3 -1.3 2.6 2.6" role="img" aria-label="Top view of the head with EEG electrodes">
      <path d="M -0.12 -0.99 L 0 -1.17 L 0.12 -0.99" class="img-head-line"/>
      <path d="M -1 -0.12 Q -1.13 0 -1 0.12 M 1 -0.12 Q 1.13 0 1 0.12" class="img-head-line"/>
      <circle cx="0" cy="0" r="1" class="${brainCls}" data-region="brain" tabindex="0" role="button" aria-label="Brain and mind: ${esc(STATUS_NAME[regions.brain.status])}"><title>Brain and mind: all brain values</title></circle>
      ${els.map(e => { const z = electrodeZ(e); const out = st.metric ? e.metrics[st.metric]?.status === 'outside' : e.status === 'outside';
        return `<g class="img-el${st.sel.kind === 'el' && st.sel.id === e.name ? ' img-sel' : ''}" data-el="${esc(e.name)}" tabindex="0" role="button" aria-label="Electrode ${esc(e.name)}">
          <circle cx="${e.pos[0]}" cy="${-e.pos[1]}" r="0.085" fill="${zColour(z)}" class="${out ? 'img-el-out' : ''}"><title>${esc(e.name)}: z ${num(z)}</title></circle>
          <text x="${e.pos[0]}" y="${-e.pos[1] + 0.028}">${esc(e.name)}</text></g>`; }).join('')}
      <text x="-1.22" y="1.25" class="img-side">L</text><text x="1.14" y="1.25" class="img-side">R</text>
    </svg>`;
    $('img-eeg-legend').innerHTML = els.length
      ? `<span><i style="background:${zColour(-4)}"></i>below baseline</span><span><i style="background:${zColour(4)}"></i>above baseline</span><span><i class="img-ring"></i>outside ±3 SD</span><span>Top view, nose up, left on the left. From P02 EEG channel statistics.</span>`
      : `<span>No EEG by electrode yet: compare P02 EEG recordings (baselines and a test) to see the head map. Other brain values are listed on the right.</span>`;
    const r = id => regions[id];
    const cls = id => `img-r img-${r(id).status}${st.sel.kind === 'region' && st.sel.id === id ? ' img-sel' : ''}`;
    const shape = (id, svg) => svg.replace('<X', `<g class="${cls(id)}" data-region="${id}" tabindex="0" role="button" aria-label="${esc(r(id).name)}: ${esc(STATUS_NAME[r(id).status])}${r(id).scans.length ? `, ${r(id).scans.length} scan(s)` : ''}"><title>${esc(r(id).name)}</title>`).replace('X>', '</g>');
    const scanDot = (id, x, y) => r(id).scans.length ? `<g class="img-scan-dot" data-region="${id}"><circle cx="${x}" cy="${y}" r="7"/><text x="${x}" y="${y + 3.5}">${r(id).scans.length}</text></g>` : '';
    $('img-bodymap').innerHTML = `<svg viewBox="0 0 220 430" role="img" aria-label="Front view of the body">
      ${shape('brain', '<X<circle cx="110" cy="38" r="26"/>X>')}
      <rect x="101" y="62" width="18" height="12" class="img-neck"/>
      ${shape('upper_body', '<X<path d="M 72 78 L 52 84 L 36 170 L 30 238 L 44 240 L 54 176 L 72 118 Z"/><path d="M 148 78 L 168 84 L 184 170 L 190 238 L 176 240 L 166 176 L 148 118 Z"/>X>')}
      ${shape('trunk', '<X<path d="M 72 76 L 148 76 L 146 200 L 74 200 Z"/>X>')}
      ${shape('heart_lungs', '<X<path d="M 118 108 C 118 98 132 96 134 106 C 136 96 150 98 150 108 C 150 120 134 130 134 136 C 134 130 118 120 118 108 Z"/><ellipse cx="92" cy="118" rx="14" ry="22" class="img-lung"/>X>')}
      ${shape('hips', '<X<path d="M 74 200 L 146 200 L 150 238 L 70 238 Z"/>X>')}
      ${shape('thigh_right', '<X<path d="M 70 238 L 108 238 L 104 322 L 78 322 Z"/>X>')}
      ${shape('thigh_left', '<X<path d="M 112 238 L 150 238 L 142 322 L 116 322 Z"/>X>')}
      ${shape('knees', '<X<circle cx="91" cy="332" r="11"/><circle cx="129" cy="332" r="11"/>X>')}
      ${shape('leg_right', '<X<path d="M 80 343 L 102 343 L 99 400 L 84 400 Z"/>X>')}
      ${shape('leg_left', '<X<path d="M 118 343 L 140 343 L 136 400 L 121 400 Z"/>X>')}
      ${shape('feet', '<X<ellipse cx="88" cy="410" rx="14" ry="7"/><ellipse cx="132" cy="410" rx="14" ry="7"/>X>')}
      ${shape('blood', '<X<path d="M 200 104 C 200 104 188 122 188 130 C 188 137 193 142 200 142 C 207 142 212 137 212 130 C 212 122 200 104 200 104 Z"/>X>')}
      <text x="200" y="156" class="img-cap">blood</text>
      ${scanDot('brain', 132, 20)}${scanDot('upper_body', 40, 92)}${scanDot('trunk', 82, 190)}${scanDot('heart_lungs', 150, 96)}${scanDot('hips', 140, 212)}
      ${scanDot('thigh_right', 74, 252)}${scanDot('thigh_left', 146, 252)}${scanDot('knees', 110, 320)}${scanDot('leg_right', 78, 360)}${scanDot('leg_left', 142, 360)}${scanDot('feet', 110, 420)}
      <text x="8" y="425" class="img-side">Athlete's R</text><text x="166" y="425" class="img-side">Athlete's L</text>
    </svg>
    <div class="img-chips">${['whole_body', 'conditions', 'other'].map(id => `<button type="button" class="img-chip ${cls(id)}" data-region="${id}">${esc(r(id).name)} <small>${r(id).rows.length}</small></button>`).join('')}</div>`;
    $('img-legend').innerHTML = ['outside', 'within', 'descriptive', 'none'].map(s => `<span><i class="img-${s}"></i>${esc(STATUS_NAME[s])}</span>`).join('') +
      `<span>${st.map.reports.length} pipeline report(s) used · ${esc(st.map.note)}</span>`;
  }
  function select(kind, id) { st.sel = {kind, id}; renderMaps(); renderDetail(); }
  document.addEventListener('click', e => {
    if (!e.target.closest('#view-imaging')) return;
    const el = e.target.closest('[data-el]'); if (el) return select('el', el.dataset.el);
    const r = e.target.closest('[data-region]'); if (r) return select('region', r.dataset.region);
  });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const t = e.target.closest?.('#view-imaging [data-el], #view-imaging g[data-region], #view-imaging circle[data-region]'); if (!t) return;
    e.preventDefault(); t.dataset.el ? select('el', t.dataset.el) : select('region', t.dataset.region);
  });
  $('img-eeg-metric').addEventListener('change', () => { st.metric = $('img-eeg-metric').value; renderMaps(); renderDetail(); });

  function rowsTable(rows) {
    if (!rows.length) return '<p class="helper">Nothing from the pipelines here yet.</p>';
    const groups = {};
    for (const r of rows) (groups[r.group] ||= []).push(r);
    return Object.entries(groups).map(([g, rs]) => `<h4>${esc(g)}</h4><table class="img-table"><thead><tr><th>Measure</th><th>Value</th><th>Personal range</th><th>z</th><th>Status</th><th>From</th></tr></thead><tbody>
      ${rs.map(r => `<tr class="img-row-${esc(r.status)}"><td>${esc(r.label || r.metric_id)}${r.synthetic ? ' <span class="img-synth">SYNTHETIC</span>' : ''}<small>${esc(r.date || '')}</small></td>
        <td>${num(r.value)} ${esc(r.unit || '')}</td><td>${r.baseline_low !== null && r.baseline_low !== undefined ? `${num(r.baseline_low)} to ${num(r.baseline_high)}` : r.baseline !== null && r.baseline !== undefined ? `mean ${num(r.baseline)}` : '–'}</td>
        <td>${num(r.z)}</td><td>${esc(STATUS_NAME[r.status] || r.status)}</td>
        <td>${r.report_id ? `<a href="/api/v3/reports/${esc(r.report_id)}/html" target="_blank" rel="noopener">${esc(r.pipeline_id)} ${esc(r.report_title || '')} ↗</a>` : `${esc(r.pipeline_id === 'IMG' ? 'Imaging' : r.pipeline_id || '')} ${esc(r.report_title || '')}`}</td></tr>`).join('')}</tbody></table>`).join('');
  }
  function renderDetail() {
    const m = st.map;
    if (st.sel.kind === 'el') {
      const e = m.brain.electrodes.find(x => x.name === st.sel.id);
      if (!e) return select('region', 'brain');
      const rows = Object.entries(e.metrics).map(([k, v]) => ({...v, label: k, group: `Electrode ${e.name} (P02 EEG)`}));
      $('img-detail').innerHTML = `<h2>Electrode ${esc(e.name)}</h2>${rowsTable(rows)}`;
      return;
    }
    const r = m.regions.find(x => x.id === st.sel.id) || m.regions[0];
    const scans = m.scans.filter(s => r.scans?.includes(s.id));
    const eegNote = r.id === 'brain' && m.brain.electrodes.length ? `<p class="helper">${m.brain.electrodes.length} electrode(s) on the head map: click one for its statistics.</p>` : '';
    $('img-detail').innerHTML = `<h2>${esc(r.name)}</h2><p class="helper">${esc(STATUS_NAME[r.status])} · ${r.counts.outside} outside, ${r.counts.within} within, ${r.counts.descriptive} without a baseline</p>${eegNote}${rowsTable(r.rows)}
      ${scans.length ? `<h4>Scans here</h4><div class="img-chips">${scans.map(s => `<button type="button" class="img-chip" data-open-scan="${esc(s.id)}">${esc(s.label)} · ${esc(s.scan_date || '')}</button>`).join('')}</div>` : ''}`;
  }

  // ------------------------------------------------------------------ imaging measures (baseline scans vs test)
  function chart(row) {
    const pts = row.series.filter(p => Number.isFinite(p.value));
    if (pts.length < 2) return '';
    const W = 260, H = 90, pad = 10, vals = pts.map(p => p.value).concat([row.baseline_low, row.baseline_high].filter(Number.isFinite));
    const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
    const x = i => pad + i * (W - 2 * pad) / (pts.length - 1), y = v => H - pad - (v - lo) / span * (H - 2 * pad);
    const band = Number.isFinite(row.baseline_low) && Number.isFinite(row.baseline_high) ? `<rect x="${pad}" y="${y(row.baseline_high)}" width="${W - 2 * pad}" height="${Math.max(1, y(row.baseline_low) - y(row.baseline_high))}" class="img-band"/>` : '';
    return `<svg viewBox="0 0 ${W} ${H}" class="img-chart" role="img" aria-label="${esc(row.label)} over the scans">${band}
      <polyline points="${pts.map((p, i) => `${x(i)},${y(p.value)}`).join(' ')}" class="img-line"/>
      ${pts.map((p, i) => `<circle cx="${x(i)}" cy="${y(p.value)}" r="4" class="img-pt-${esc(p.role)}"><title>${esc(p.date)} ${esc(p.role)}: ${num(p.value)} ${esc(row.unit)}</title></circle>`).join('')}</svg>`;
  }
  function renderMeasures() {
    const groups = st.map.imaging_measures;
    if (!groups.length) {
      $('img-measures').innerHTML = `<p class="helper">No outlines yet. Open a scan below and run a free research outline (brain structures from MRI, muscle cross-sectional area from ultrasound). With two or more baseline scans and a testing scan of the same body part, the testing scan is compared with the athlete's own baseline (±3 SD), as in the pipelines. ${esc(st.opts.research_only)}</p>`;
      return;
    }
    $('img-measures').innerHTML = `<p class="helper">${esc(st.opts.research_only)} Blue = baseline scans, red = testing scan, grey = record only; the shaded band is the personal range.</p>` +
      groups.map(g => `<h3>${esc(g.tool_name)} · ${esc(g.region_name)} <small class="status">${esc(g.state)}</small></h3>
        <div class="img-measure-grid">${g.rows.map(r => `<div class="img-measure img-row-${esc(r.flag && r.flag.includes('personal_range') ? 'outside' : String(r.flag || '').startsWith('within') ? 'within' : 'descriptive')}">
          <strong>${esc(r.label)}</strong><span>${num(r.value)} ${esc(r.unit)}${r.z !== null && r.z !== undefined ? ` · z ${num(r.z)}` : ''} · ${esc(String(r.flag || '').replaceAll('_', ' '))}${r.synthetic ? ' · SYNTHETIC' : ''}</span>${chart(r)}</div>`).join('')}</div>`).join('');
  }

  // ------------------------------------------------------------------ scans: list, upload, viewer, outlines
  function renderScanList() {
    const scans = st.map.scans.slice().reverse();
    $('img-scan-list').innerHTML = scans.length ? scans.map(s => `<button type="button" class="img-scan${st.scan?.id === s.id ? ' img-sel' : ''}" data-open-scan="${esc(s.id)}">
        <strong>${esc(s.label)}</strong><small>${esc(s.modality_name)} · ${esc(s.region_name)} · ${esc(s.scan_date || '')} · ${esc(s.role)}${s.synthetic ? ' · SYNTHETIC' : ''}</small></button>`).join('')
      : '<p class="helper">No scans for this athlete yet.</p>';
  }
  document.addEventListener('click', e => { const b = e.target.closest('#view-imaging [data-open-scan]'); if (b) safe(() => openScan(b.dataset.openScan)); });
  $('img-upload').addEventListener('submit', e => { e.preventDefault(); safe(async () => {
    const fd = new FormData();
    fd.append('athlete_id', st.athlete);
    for (const [k, id] of [['region', 'img-region'], ['modality', 'img-modality'], ['role', 'img-role'], ['scan_date', 'img-date'], ['pipeline_id', 'img-pipeline'], ['label', 'img-label']]) fd.append(k, $(id).value);
    for (const f of $('img-files').files) fd.append('files', f);
    $('img-upload-btn').disabled = true; notify('Uploading and reading the scan…');
    try {
      const s = await api('/v3/imaging/scans', {method: 'POST', body: fd});
      notify(`Scan stored: ${s.label}.${s.meta.warnings.length ? ' ' + s.meta.warnings.join(' ') : ''}`, 'success');
      $('img-upload').reset(); st.scan = s; await openAthlete(st.athlete);
    } finally { $('img-upload-btn').disabled = false; }
  }); });
  document.addEventListener('click', e => { const b = e.target.closest('#view-imaging [data-img-synth]'); if (!b) return; safe(async () => {
    const s = await post('/v3/imaging/scans/synthetic', {athlete_id: st.athlete, kind: b.dataset.imgSynth, role: $('img-role').value, scan_date: $('img-date').value || null});
    st.scan = s; await openAthlete(st.athlete);
  }); });

  async function openScan(id, keepView) {
    st.scan = await api(`/v3/imaging/scans/${id}`);
    if (!keepView) st.view = {axis: 'axial', index: null, wc: null, ww: null, seg: (st.scan.segmentations.find(g => g.status === 'completed') || {}).id || ''};
    renderScanList(); renderViewer();
  }
  const WINDOWS = {CT: [['Brain', 40, 80], ['Soft tissue', 40, 400], ['Bone', 400, 1800], ['Lung', -600, 1500]]};
  function renderViewer() {
    const s = st.scan, m = s.meta, v = st.view, threeD = m.shape[0] > 1 && !m.rgb && !m.frames;
    const done = s.segmentations.filter(g => g.status === 'completed'), busy = s.segmentations.find(g => ['queued', 'running'].includes(g.status));
    const seg = done.find(g => g.id === v.seg);
    const isUS = s.modality === 'US';
    $('img-viewer').innerHTML = `<div class="img-view-head"><div><strong>${esc(s.label)}</strong><small>${esc(s.modality_name)} · ${esc(s.region_name)} · ${esc(s.scan_date || '')} · ${m.shape.join(' × ')}${m.spacing_known ? ` · voxel ${m.spacing_mm.map(x => num(x)).join(' × ')} mm` : ' · no scale in the file'}${s.synthetic ? ' · <span class="img-synth">SYNTHETIC</span>' : ''}</small></div>
        <button type="button" class="secondary-button small-btn" id="img-del">Delete scan</button></div>
      ${m.warnings.length ? `<p class="warning-text">${esc(m.warnings.join(' '))}</p>` : ''}
      <div class="img-controls">
        ${threeD ? ['axial', 'coronal', 'sagittal'].map(a => `<button type="button" class="secondary-button small-btn${v.axis === a ? ' active' : ''}" data-axis="${a}">${a}</button>`).join('') : ''}
        ${m.rgb ? '' : `<select id="img-win" aria-label="Window"><option value="">Auto contrast</option>${(WINDOWS[s.modality] || [['Wider', null, 1.6], ['Narrower', null, 0.6]]).map(([n, c, w]) => `<option value="${c},${w}">${n}</option>`).join('')}</select>`}
        <select id="img-seg" aria-label="Outline"><option value="">No outline</option>${done.map(g => `<option value="${esc(g.id)}" ${g.id === v.seg ? 'selected' : ''}>${esc(g.tool_name)} · ${esc(g.created_at.slice(0, 16).replace('T', ' '))}</option>`).join('')}</select>
      </div>
      <div class="img-stage"><span class="img-o img-o-top" id="img-o-top"></span><span class="img-o img-o-left" id="img-o-left"></span>
        <img id="img-slice" alt="Scan slice"><span class="img-o img-o-right" id="img-o-right"></span><span class="img-o img-o-bottom" id="img-o-bottom"></span></div>
      <label class="field img-slider">Slice <span id="img-pos"></span><input type="range" id="img-index" min="0" max="0" value="0"></label>
      <div class="img-tools"><h4>Free research outlines (run on this server)</h4>
        ${s.tools.length ? s.tools.map(t => `<div class="img-tool"><div><strong>${esc(t.name)}</strong><small>${esc(t.ready ? 'Ready' : t.reason || '')}</small></div>
          <button type="button" class="secondary-button small-btn" data-run-tool="${esc(t.id)}" ${t.ready && !busy ? '' : 'disabled'}>Make outline</button></div>`).join('') : '<p class="helper">No free outline tool for this kind of scan yet.</p>'}
        ${busy ? `<p class="helper" id="img-busy">${esc(busy.tool_name)}: ${esc(busy.status)}… (the first run downloads the model)</p>` : ''}
        ${s.segmentations.filter(g => g.status === 'failed').slice(0, 1).map(g => `<p class="warning-text">Last outline failed: ${esc(g.error || '')}</p>`).join('')}
        ${isUS ? `<form class="img-scale" id="img-scale"><label class="field">Image scale, mm per pixel<input type="number" step="0.0001" min="0.001" id="img-mmpx" value="${s.scale_mm_per_px || ''}" placeholder="${s.scale_mm_per_px_used ? num(s.scale_mm_per_px_used) + ' (from the file)' : 'not known'}"></label><label class="field">or image depth, cm<input type="number" step="0.1" min="0.5" id="img-depth"></label><button type="submit" class="secondary-button small-btn">Set scale</button></form>` : ''}
      </div>
      ${seg ? `<div class="img-seg-result"><h4>${esc(seg.tool_name)}</h4><p class="helper">${esc(seg.result.note)} ${esc(seg.result.reference)}. Licence: ${esc(seg.result.licence)}.</p>
        <table class="img-table"><tbody>${seg.result.measures.filter(x => !x.detail).map(x => `<tr><td>${esc(x.label)}</td><td>${num(x.value)} ${esc(x.unit)}</td></tr>`).join('')}</tbody></table>
        ${seg.result.measures.some(x => x.detail) ? `<details><summary>Every structure</summary><table class="img-table"><tbody>${seg.result.measures.filter(x => x.detail).map(x => `<tr><td>${esc(x.label)}</td><td>${num(x.value)} ${esc(x.unit)}</td></tr>`).join('')}</tbody></table></details>` : ''}
        <button type="button" class="link-button" data-del-seg="${esc(seg.id)}">Delete this outline</button></div>` : ''}
      <form class="img-edit" id="img-edit"><label class="field">Use<select id="img-e-role">${['record', 'baseline', 'testing'].map(r => `<option ${r === s.role ? 'selected' : ''}>${r}</option>`).join('')}</select></label>
        <label class="field">Date<input type="date" id="img-e-date" value="${esc(s.scan_date || '')}"></label><button type="submit" class="secondary-button small-btn">Save</button></form>`;
    if (busy) schedulePoll();
    drawSlice();
  }
  async function drawSlice() {
    const s = st.scan, v = st.view;
    const q = new URLSearchParams({axis: v.axis, size: '768'});
    if (v.index !== null) q.set('index', v.index);
    if (v.wc !== null) { q.set('wc', v.wc); q.set('ww', v.ww); }
    if (v.seg) q.set('seg', v.seg);
    const res = await fetch(`/api/v3/imaging/scans/${s.id}/slice?${q}`, {cache: 'no-store'});
    if (!res.ok) { const b = await res.json().catch(() => ({})); notify(b.detail || 'Could not draw the scan.', 'error'); return; }
    const img = $('img-slice'); if (!img) return;
    if (img.src) URL.revokeObjectURL(img.src);
    img.src = URL.createObjectURL(await res.blob());
    const i = +res.headers.get('X-Slice-Index'), n = +res.headers.get('X-Slice-Count');
    v.index = i;
    const r = $('img-index'); r.max = String(n - 1); r.value = String(i); r.disabled = n < 2;
    r.closest('.img-slider').hidden = n < 2;
    $('img-pos').textContent = `${i + 1} of ${n}${s.meta.frames ? ' (frames)' : ''}`;
    const labels = JSON.parse(res.headers.get('X-Slice-Labels') || '{}');
    for (const k of ['top', 'left', 'right', 'bottom']) $('img-o-' + k).textContent = labels[k] || '';
  }
  let slideTimer = null;
  document.addEventListener('input', e => {
    if (e.target.id !== 'img-index') return;
    st.view.index = +e.target.value; clearTimeout(slideTimer); slideTimer = setTimeout(() => safe(drawSlice), 60);
  });
  document.addEventListener('change', e => {
    if (e.target.id === 'img-win') {
      const [c, w] = e.target.value.split(',');
      const auto = st.scan.meta.auto_window;
      if (!e.target.value) { st.view.wc = st.view.ww = null; }
      else if (c === 'null') { st.view.wc = auto[0]; st.view.ww = auto[1] * +w; }
      else { st.view.wc = +c; st.view.ww = +w; }
      safe(drawSlice);
    } else if (e.target.id === 'img-seg') { st.view.seg = e.target.value; safe(async () => { renderViewer(); }); }
  });
  document.addEventListener('click', e => {
    if (!e.target.closest('#img-viewer')) return;
    const ax = e.target.closest('[data-axis]');
    if (ax) { st.view.axis = ax.dataset.axis; st.view.index = null; return safe(async () => renderViewer()); }
    const run = e.target.closest('[data-run-tool]');
    if (run) return safe(async () => {
      await post(`/v3/imaging/scans/${st.scan.id}/segment`, {tool: run.dataset.runTool, index: st.view.index || 0});
      notify('Making the outline. The first run of a tool downloads its model, which can take a few minutes.');
      await openScan(st.scan.id, true);
    });
    const ds = e.target.closest('[data-del-seg]');
    if (ds) return safe(async () => { if (!confirm('Delete this outline and its numbers?')) return; await api(`/v3/imaging/segmentations/${ds.dataset.delSeg}`, {method: 'DELETE'}); st.view.seg = ''; await openAthlete(st.athlete); });
    if (e.target.id === 'img-del') return safe(async () => {
      if (!confirm(`Delete the scan "${st.scan.label}" and its outlines? This cannot be undone.`)) return;
      await api(`/v3/imaging/scans/${st.scan.id}`, {method: 'DELETE'}); st.scan = null; await openAthlete(st.athlete);
    });
  });
  document.addEventListener('submit', e => {
    if (e.target.id === 'img-scale') { e.preventDefault(); return safe(async () => {
      const mm = parseFloat($('img-mmpx').value), cm = parseFloat($('img-depth').value);
      await post(`/v3/imaging/scans/${st.scan.id}`, Number.isFinite(cm) ? {depth_cm: cm} : {scale_mm_per_px: mm});
      await openScan(st.scan.id, true); notify('Scale saved.', 'success');
    }); }
    if (e.target.id === 'img-edit') { e.preventDefault(); return safe(async () => {
      await post(`/v3/imaging/scans/${st.scan.id}`, {role: $('img-e-role').value, scan_date: $('img-e-date').value || null});
      await openAthlete(st.athlete); notify('Saved.', 'success');
    }); }
  });
  function schedulePoll() {
    clearTimeout(st.poll);
    st.poll = setTimeout(() => safe(async () => {
      if ($('view-imaging').hidden || !st.scan) return;
      const before = st.scan.segmentations.find(g => ['queued', 'running'].includes(g.status));
      const s = await api(`/v3/imaging/scans/${st.scan.id}`);
      const after = s.segmentations.find(g => g.id === before?.id);
      if (after && ['completed', 'failed'].includes(after.status)) {
        if (after.status === 'completed') { st.view.seg = after.id; notify(`${after.tool_name}: outline ready.`, 'success'); }
        else notify(`${after.tool_name}: ${after.error || 'failed'}`, 'error');
        await openAthlete(st.athlete);
      } else { st.scan = s; renderViewer(); }
    }), 3000);
  }

  // ------------------------------------------------------------------ 3D brain (reference model), one per EEG test
  // Owner 2026-12-13: Sleep and Wakefulness settings; one brain per test the athlete has (sleep; oddball, motor
  // imagery, unspecified), each labelled with its test. Colours are the pipelines' own flags (anatomy.py).
  const T = {views: [], state: 'sleep', picked: {}, stat: {}, poll: null, auto: true,
             mode: {}, tl: {}, frame: {}, band: {}, stage: {}, timer: {}, tpoll: {}};
  const USUAL_BAND = {sleep: 'delta', motor: 'beta', oddball: 'alpha', unspecified: 'alpha'};
  const RANK = {outside: 3, within: 2, descriptive: 1, none: 0};
  function waitFor3d() {
    return window.AtlasAnatomy3D ? Promise.resolve() : new Promise(res => window.addEventListener('atlas-anatomy3d-ready', res, {once: true}));
  }
  function clear3d() {
    Object.values(T.timer).forEach(clearInterval); T.timer = {};
    Object.values(T.tpoll).forEach(clearTimeout); T.tpoll = {};
    T.views.forEach(v => { try { v.dispose(); } catch (e) { /* already gone */ } }); T.views = [];
  }
  function msg3d(text) { clear3d(); $('img-3d-brains').innerHTML = `<p class="helper" id="img-3d-msg">${esc(text)}</p>`; }
  function lightFor(brain, stat) {          // the worst flag per part, for one statistic or all ('' = largest change)
    if (brain.kind === 'structure') return brain.parts;
    const out = {};
    for (const e of brain.electrodes) {
      for (const [mid, m] of Object.entries(e.metrics)) {
        if (stat && mid !== stat) continue;
        const row = {label: `${e.name}: ${mid}`, metric_id: mid, value: m.value, z: m.z, status: m.status || 'descriptive',
                     why: `Electrode ${e.name} sits over this area (scalp EEG).`};
        for (const p of e.parts) {
          const s = out[p] ||= {status: 'none', z: null, rows: []};
          s.rows.push(row);
          const better = RANK[row.status] > RANK[s.status] || (RANK[row.status] === RANK[s.status] && Math.abs(row.z || 0) > Math.abs(s.z || 0));
          if (better) { s.status = row.status; s.z = row.z; }
        }
      }
    }
    return out;
  }
  const statOf = b => T.stat[b.report_id] ?? b.default_stat ?? '';
  const modeOf = b => T.mode[b.report_id] || 'whole';
  const clock = s => `${Math.floor(s / 3600) ? Math.floor(s / 3600) + ':' : ''}${String(Math.floor(s / 60) % 60).padStart(Math.floor(s / 3600) ? 2 : 1, '0')}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
  function framesOf(b) {                   // the windows shown: all, or one sleep stage
    const tl = T.tl[b.report_id]; if (!tl) return [];
    const st = T.stage[b.report_id] || '';
    return tl.starts.map((_, k) => k).filter(k => !st || tl.stages?.[k] === st);
  }
  function lightTime(b) {                  // one window: each electrode's z against the baselines, worst per part
    const tl = T.tl[b.report_id], band = T.band[b.report_id], k = T.frame[b.report_id] ?? 0, out = {};
    if (!tl) return out;
    tl.channels.forEach((c, j) => {
      const z = tl.z[band][k]?.[j];
      if (z === null || z === undefined) return;
      const row = {label: `${c.name}: ${band} (relative power, %)`, metric_id: band, value: tl.value[band][k][j], z,
                   status: Math.abs(z) >= tl.z_outside ? 'outside' : 'within', why: `Electrode ${c.name}, ${clock(tl.starts[k])} to ${clock(tl.starts[k] + tl.window_s)}.`};
      for (const p of c.parts) {
        const s = out[p] ||= {status: 'none', z: null, rows: []};
        s.rows.push(row);
        if (RANK[row.status] > RANK[s.status] || (RANK[row.status] === RANK[s.status] && Math.abs(z) > Math.abs(s.z || 0))) { s.status = row.status; s.z = z; }
      }
    });
    return out;
  }
  async function loadTimeline(i, b) {
    const ctl = document.querySelector(`[data-tctl="${i}"]`); if (!ctl) return;
    clearTimeout(T.tpoll[b.report_id]);
    if (!T.tl[b.report_id]) {
      const r = await api(`/v3/imaging/brain-timeline/${encodeURIComponent(b.report_id)}`);
      if (r.status === 'unavailable') { ctl.innerHTML = `<span class="helper">${esc(r.reason)}</span>`; return; }
      if (r.status !== 'ready') {
        ctl.innerHTML = `<span class="helper">Working out activity window by window from the original files${b.test === 'sleep' ? ' (a full night takes a minute or two)' : ''}…</span>`;
        T.tpoll[b.report_id] = setTimeout(() => safe(() => loadTimeline(i, b)), 4000); return;
      }
      T.tl[b.report_id] = r;
      T.band[b.report_id] ||= r.bands.includes(USUAL_BAND[b.test]) ? USUAL_BAND[b.test] : r.bands[0];
      T.frame[b.report_id] = 0;
    }
    const tl = T.tl[b.report_id];
    const stages = tl.stages ? [...new Set(tl.stages.filter(Boolean))] : [];
    const order = ['W', 'N1', 'N2', 'N3', 'REM'], NAME = {W: 'Awake', N1: 'N1 (light)', N2: 'N2', N3: 'N3 (deep)', REM: 'REM'};
    ctl.innerHTML = `<label>Band <select data-tband="${i}">${tl.bands.map(x => `<option value="${x}" ${x === T.band[b.report_id] ? 'selected' : ''}>${x}${x === USUAL_BAND[b.test] ? ' (usual for this test)' : ''}</option>`).join('')}</select></label>
      ${stages.length ? `<label>Sleep stage <select data-tstage="${i}"><option value="">Whole night</option>${order.filter(x => stages.includes(x)).map(x => `<option value="${x}" ${T.stage[b.report_id] === x ? 'selected' : ''}>${NAME[x]}</option>`).join('')}</select></label>` : ''}
      <button type="button" class="secondary-button small-btn" data-tplay="${i}">${T.timer[b.report_id] ? 'Pause' : 'Play'}</button>
      <input type="range" min="0" value="0" data-tslider="${i}" aria-label="Time in the recording"><span class="helper" data-tlabel="${i}"></span>`;
    syncSlider(i, b);
  }
  function syncSlider(i, b) {
    const fr = framesOf(b), tl = T.tl[b.report_id], sl = document.querySelector(`[data-tslider="${i}"]`); if (!sl || !tl) return;
    if (!fr.includes(T.frame[b.report_id])) T.frame[b.report_id] = fr[0] ?? 0;
    sl.max = Math.max(0, fr.length - 1); sl.value = Math.max(0, fr.indexOf(T.frame[b.report_id]));
    const k = T.frame[b.report_id];
    document.querySelector(`[data-tlabel="${i}"]`).textContent = fr.length
      ? `${clock(tl.starts[k])} to ${clock(tl.starts[k] + tl.window_s)} of ${clock(tl.duration_s)}${tl.stages?.[k] ? ` · ${tl.stages[k]}` : ''} · step ${fr.indexOf(k) + 1} of ${fr.length}`
      : 'No windows of this stage.';
    paintCard(i, b);
  }
  function togglePlay(i, b) {
    const id = b.report_id;
    if (T.timer[id]) { clearInterval(T.timer[id]); delete T.timer[id]; }
    else {
      const fr = framesOf(b); if (!fr.length) return;
      const step = Math.max(1, Math.ceil(fr.length / 150));          // a whole file plays in about a minute
      T.timer[id] = setInterval(() => {
        const f = framesOf(b), pos = f.indexOf(T.frame[id]);
        if (pos + step >= f.length) { clearInterval(T.timer[id]); delete T.timer[id]; T.frame[id] = f[f.length - 1]; syncSlider(i, b);
          const btn = document.querySelector(`[data-tplay="${i}"]`); if (btn) btn.textContent = 'Play'; return; }
        T.frame[id] = f[pos + step]; syncSlider(i, b);
      }, 400);
    }
    const btn = document.querySelector(`[data-tplay="${i}"]`); if (btn) btn.textContent = T.timer[id] ? 'Pause' : 'Play';
  }
  function brainsFor(state) {
    const a = st.map.anatomy;
    return state === 'structure' ? (a.structure ? [a.structure] : []) : a.states[state].brains;
  }
  async function render3d() {
    if (!st.map) return;
    clearTimeout(T.poll);
    const a = st.map.anatomy;
    if (T.auto) {                           // open on a state the athlete has data for
      T.state = a.states.sleep.brains.length ? 'sleep' : a.states.wake.brains.length ? 'wake' : a.structure ? 'structure' : 'sleep';
    }
    document.querySelector('[data-3d="structure"]').hidden = !a.structure;
    document.querySelectorAll('[data-3d]').forEach(b => {
      const n = b.dataset['3d'] === 'structure' ? (a.structure ? 1 : 0) : a.states[b.dataset['3d']].brains.length;
      b.classList.toggle('active', b.dataset['3d'] === T.state);
      b.textContent = `${b.dataset['3d'] === 'structure' ? 'MRI structure' : a.states[b.dataset['3d']].name}${n ? ` (${n})` : ''}`;
    });
    $('img-3d-note').textContent = T.state === 'structure' ? a.structure.note : a.note;
    const state = await api('/v3/imaging/anatomy');
    if (!state.ready) {
      msg3d(state.error || `Preparing the 3D brain on the server: a one-time ${state.download_mb} MB download of BodyParts3D. This takes a minute or two.`);
      if (!state.error) T.poll = setTimeout(() => safe(render3d), 5000);
      return;
    }
    const list = brainsFor(T.state);
    clear3d();
    const host = $('img-3d-brains');
    const extra = T.state === 'sleep' ? a.states.sleep.extra.map(x => `<details class="img-3d-extra"><summary>${esc(x.title)}: ${x.rows.length} whole-night EEG value(s)</summary><p class="helper">${esc(x.note)}</p>${lightRows(x.rows)}</details>`).join('') : '';
    if (!list.length) { host.innerHTML = `<p class="helper" id="img-3d-msg">${esc(T.state === 'structure' ? 'No MRI volumes yet.' : a.states[T.state].empty)}</p>${extra}`; return; }
    host.innerHTML = list.map((b, i) => `<article class="img-3d-card" data-i="${i}">
        <header><h3>${esc(b.label)}</h3><span class="helper">${esc([b.date, b.title].filter(Boolean).join(' · '))}</span>
          ${b.stats?.length ? `<label class="img-3d-stat">EEG statistic <select data-stat="${i}"><option value="" ${statOf(b) === '' ? 'selected' : ''}>Largest change of any statistic</option>${b.stats.map(s => `<option value="${esc(s)}" ${statOf(b) === s ? 'selected' : ''}>${esc(s)}${s === b.default_stat ? ' (usual for this test)' : ''}</option>`).join('')}</select></label>` : ''}</header>
        ${b.kind === 'eeg' && !b.message ? `<div class="img-3d-time" data-time="${i}"><div class="img-3d-modes" role="tablist"><button type="button" class="secondary-button small-btn ${modeOf(b) === 'whole' ? 'active' : ''}" data-tmode="whole" data-i="${i}">Whole recording</button><button type="button" class="secondary-button small-btn ${modeOf(b) === 'time' ? 'active' : ''}" data-tmode="time" data-i="${i}">Over time</button></div><div class="img-3d-tctl" data-tctl="${i}"></div></div>` : ''}
        <div class="img-3d-grid"><div class="img-3d-stage" data-stage="${i}"></div><aside class="img-3d-info" data-info="${i}" aria-live="polite"></aside></div></article>`).join('') + extra;
    await waitFor3d();
    for (const [i, b] of list.entries()) {
      let view;
      try { view = new window.AtlasAnatomy3D.AnatomyView(host.querySelector(`[data-stage="${i}"]`), (scene, key) => { T.picked[b.report_id || 'mri'] = key; paintCard(i, b); }); }
      catch (e) { msg3d('This browser cannot show 3D (WebGL is off). The flat maps below show the same results.'); return; }
      T.views.push(view);
      await view.show('brain', lightFor(b, statOf(b)));
      view.setSeeThrough($('img-3d-see').checked);
      paintCard(i, b);
      if (b.kind === 'eeg' && modeOf(b) === 'time') safe(() => loadTimeline(i, b));
    }
    const attrib = T.views[0]?.data?.meta?.attribution;
    $('img-3d-attrib').textContent = `Opens seen from above like a scalp map: front at the top, the athlete's left on the left. Drag to rotate, scroll to zoom, click a part to see what lit it up. ${attrib || ''}`;
  }
  function paintCard(i, b) {
    const view = T.views[i]; if (!view) return;
    const timeMode = b.kind === 'eeg' && modeOf(b) === 'time' && T.tl[b.report_id];
    const lit = timeMode ? lightTime(b) : lightFor(b, statOf(b));
    view.paint(lit);
    const key = T.picked[b.report_id || 'mri'];
    const litKeys = Object.keys(lit).filter(k => lit[k].status !== 'none');
    let body = b.message ? `<p class="helper">${esc(b.message)}</p>` : '';
    const stat = statOf(b);
    if (timeMode) {
      const tl = T.tl[b.report_id], k = T.frame[b.report_id];
      body += `<p class="helper">Showing <strong>${esc(T.band[b.report_id])}</strong> from ${clock(tl.starts[k])} to ${clock(tl.starts[k] + tl.window_s)}${tl.stages?.[k] ? ` (${esc(tl.stages[k])})` : ''}, compared with ${tl.baseline_recordings} baseline recordings${tl.stages ? ' (same sleep stage)' : ''}. Red or blue: |z| of ${tl.z_outside} or more.</p><p class="img-3d-note">${esc(tl.note)}</p>`;
    } else if (b.kind === 'eeg' && !b.message) body += `<p class="helper">Showing ${stat ? `<strong>${esc(stat)}</strong>` : '<strong>the largest change of any statistic</strong>'}${stat && stat === b.default_stat && b.default_why ? `. ${esc(b.default_why)}` : ''}</p>`;
    if (key) body += `<h4>${esc(view.partLabel(key))}</h4>${lightRows(lit[key]?.rows)}`;
    else if (litKeys.length) body += `<p class="helper">Lit up: ${litKeys.map(k => esc(view.partLabel(k))).join(', ')}. Click a part for the values behind it.</p>`;
    else if (!b.message) body += `<p class="helper">${timeMode ? 'Nothing measured in this window.' : 'Nothing lights up for this statistic.'}</p>`;
    if (b.unplaced?.length) body += `<p class="helper">Not on a standard 10-20 position, so not drawn: ${esc(b.unplaced.join(', '))}.</p>`;
    document.querySelector(`[data-info="${i}"]`).innerHTML = body;
  }
  function lightRows(rows) {
    if (!rows?.length) return '<p class="helper">Nothing from the pipelines lights this part.</p>';
    const sorted = [...rows].sort((x, y) => RANK[y.status] - RANK[x.status] || Math.abs(y.z || 0) - Math.abs(x.z || 0));
    return `<table class="img-table"><thead><tr><th>Measure</th><th>Value</th><th>z</th><th>Status</th></tr></thead><tbody>${sorted.slice(0, 40).map(r => `<tr class="img-row-${esc(r.status)}">
      <td>${esc(r.label || r.metric_id)}<small>${esc(r.why || '')}</small></td><td>${num(r.value)} ${esc(r.unit || '')}</td><td>${num(r.z)}</td><td>${esc(STATUS_NAME[r.status] || r.status)}</td></tr>`).join('')}</tbody></table>
      ${rows.length > 40 ? `<p class="helper">${rows.length - 40} more not shown.</p>` : ''}`;
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-3d]'); if (!b) return;
    T.state = b.dataset['3d']; T.auto = false; safe(render3d);
  });
  document.addEventListener('click', e => {
    const m = e.target.closest?.('[data-tmode]'), p = e.target.closest?.('[data-tplay]');
    if (!(m || p) || !st.map) return;
    const i = Number((m || p).dataset.i ?? p.dataset.tplay), b = brainsFor(T.state)[i]; if (!b) return;
    if (p) { togglePlay(i, b); return; }
    T.mode[b.report_id] = m.dataset.tmode;
    document.querySelectorAll(`[data-tmode][data-i="${i}"]`).forEach(x => x.classList.toggle('active', x === m));
    if (m.dataset.tmode === 'time') safe(() => loadTimeline(i, b));
    else { clearInterval(T.timer[b.report_id]); delete T.timer[b.report_id]; document.querySelector(`[data-tctl="${i}"]`).innerHTML = ''; paintCard(i, b); }
  });
  document.addEventListener('input', e => {
    const sl = e.target.closest?.('[data-tslider]'); if (!sl || !st.map) return;
    const i = Number(sl.dataset.tslider), b = brainsFor(T.state)[i];
    T.frame[b.report_id] = framesOf(b)[Number(sl.value)] ?? 0; syncSlider(i, b);
  });
  document.addEventListener('change', e => {
    const bd = e.target.closest?.('[data-tband]'), sg = e.target.closest?.('[data-tstage]');
    if ((bd || sg) && st.map) {
      const i = Number((bd || sg).dataset.tband ?? sg.dataset.tstage), b = brainsFor(T.state)[i];
      if (bd) T.band[b.report_id] = bd.value; else T.stage[b.report_id] = sg.value;
      syncSlider(i, b); return;
    }
    const sel = e.target.closest?.('[data-stat]'); if (!sel || !st.map) return;
    const i = Number(sel.dataset.stat), b = brainsFor(T.state)[i];
    T.stat[b.report_id] = sel.value; paintCard(i, b);
  });
  $('img-3d-see').addEventListener('change', () => T.views.forEach(v => v.setSeeThrough($('img-3d-see').checked)));

  window.AtlasImaging = {load: id => load(id)};
  if (location.hash.startsWith('#imaging')) safe(() => load(location.hash.split('/')[1]));
})();
