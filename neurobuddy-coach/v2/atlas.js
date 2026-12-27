/* Team Input and Bio-Med Center (formerly Pipeline Atlas) front end, inside Human Performance Intelligence (owner 2026-12-15): after Enter as coach,
   big buttons choose between Team Input and Bio-Med Center (Input, Reports, Architecture), Advanced Analysis Buddy (the former AI Analysis tab,
   owner 2026-12-15 20:35Z), 3D Analysis Buddy, Scheduling Buddy, Health Flo and Athlete Visualization Buddy.
   The Neuro-Buddy EEG workspace (app.js + shelf-ui.js) is pipeline P02 and keeps its own views.
   Drag objects carry only stable IDs and type descriptors, never file bytes or tokens. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const MIME = 'application/x-api-workspace-object';
  const EEG_TABS = ['library', 'analysis', 'advanced', 'brain'];   // brain = 3D brain (v2/brain3d.js), owner 2026-12-13
  const ATLAS_VIEWS = ['atlas', 'pipeline', 'intake', 'reports', 'ai', 'architecture', 'body', 'schedule', 'health', 'viz'];   // body = 3D Analysis Buddy (v2/body3d.js); schedule = Scheduling Buddy (v2/schedule.js); health = Health Flo (owner 2026-12-15)
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = v => v === null || v === undefined || Number.isNaN(v) ? '–' : (typeof v === 'number' ? Number(v.toPrecision(4)).toString() : String(v));
  const STORE = 'atlas.last';
  const LIVE = ['implemented', 'existing', 'fixture', 'reference'];
  const RUNNABLE = ['implemented', 'fixture'];
  const STATUS_TEXT = {implemented: '', existing: '', fixture: ' (synthetic fixture data only)', reference: ' (reference view)', planned: ' (planned)', deferred: ' (deferred)'};
  const st = {
    pipelines: [], pipeline: null, module: null, directory: {teams: []}, target: null, validation: null, job: null,
    reports: null, aiItems: [], aiPackages: null, aiStatus: null,
    last: (() => { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } })(),
  };
  const remember = patch => { Object.assign(st.last, patch); try { localStorage.setItem(STORE, JSON.stringify(st.last)); } catch {} };

  async function api(path, options = {}) {
    let res;
    try { res = await fetch('/api' + path, {cache: 'no-store', ...options}); }
    catch (e) {
      if (st.unloading) return new Promise(() => {});   // the page is reloading (for example for a layout): not a server error
      throw new Error('Cannot reach the local server. ' + e.message);
    }
    const body = await res.json().catch(() => null);
    if (!res.ok) {
      const d = body?.detail;
      const msg = typeof d === 'string' ? d : d?.message ? [d.message, ...(d.reasons || [])].join(' ') : `Request failed (${res.status})`;
      const err = new Error(msg); err.status = res.status; err.detail = d; throw err;
    }
    return body;
  }
  const post = (path, obj) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(obj)});
  function notify(message, type = 'normal') { const el = $('global-banner'); el.textContent = message; el.className = 'banner' + (type === 'error' ? ' error' : type === 'success' ? ' success' : ''); el.hidden = false; }
  async function safe(fn) { try { await fn(); } catch (e) { notify(e.message, 'error'); console.error(e); } }
  const statusClass = s => ({'Ready': 'ready', 'Report ready': 'ready', 'completed': 'ready', 'Failed': 'fail', 'failed': 'fail', 'Needs files': 'warn', 'interrupted': 'warn'}[s] || '');
  const badge = s => `<span class="status ${statusClass(s)}">${esc(String(s).replaceAll('_', ' '))}</span>`;

  // ------------------------------------------------------------------ routing
  function hideAll() {
    for (const v of ATLAS_VIEWS) $('view-' + v).hidden = true;
    for (const v of EEG_TABS) $('view-' + v).hidden = true;
    $('eeg-subnav').hidden = true;
    document.body.classList.remove('ai-full-open');   // the full-window chat lives in the AI view only
    $('rc-tab').hidden = $('rc-side').hidden = true; document.body.classList.remove('rc-open');   // statistics chat: Reports only
    $('am-tab').hidden = $('am-side').hidden = true;                                              // AI modes: AI Analysis only
    $('ug-tab').hidden = $('ug-side').hidden = true;                                              // Guide: Input only
  }
  function setNav(view) { document.querySelectorAll('[data-view]').forEach(b => b.classList.toggle('active', b.dataset.view === view)); }
  // Buddies (owner 2026-12-15 06:13Z, buttons on the entry card since 07:30Z). Team Input and Bio-Med Center keeps the side menu; the other buddies use the whole width.
  const SOLO = {ai: 'ai', body: 'body', schedule: 'schedule', health: 'health', viz: 'viz'};   // ai = Advanced Analysis Buddy (owner 2026-12-15 20:35Z)
  const BUDDY_NAME = {biomed: 'Team Input and Bio-Med Center', ai: 'Advanced Analysis Buddy', body: '3D Analysis Buddy', schedule: 'Scheduling Buddy', health: 'Health Flo', viz: 'Athlete Visualization Buddy'};
  function setBuddy(name) {
    document.body.classList.toggle('buddy-solo', name !== 'biomed');
    document.body.dataset.buddy = name;
    if ($('buddy-current')) $('buddy-current').textContent = 'COACH · ' + BUDDY_NAME[name].toUpperCase();
    document.querySelectorAll('[data-buddy]').forEach(b => b.classList.toggle('active', b.dataset.buddy === name));
  }
  // The buddy buttons sit on the entry card after "Enter as coach" (owner 2026-12-15 07:30Z), not in a tab bar.
  document.querySelectorAll('[data-buddy]').forEach(b => b.addEventListener('click', () => {
    const name = b.dataset.buddy;
    sessionStorage.setItem('atlas.role', 'coach'); $('entry').hidden = true;
    location.hash = '#' + (name === 'biomed' ? (st.lastBio || 'intake') : SOLO[name]);
  }));
  function showEEG() {  // called by app.js navigate() after it shows its own view
    for (const v of ATLAS_VIEWS) $('view-' + v).hidden = true;
    $('eeg-subnav').hidden = false; setNav('atlas'); setBuddy('biomed'); st.lastBio = location.hash.slice(1) || 'library'; document.body.classList.remove('ai-full-open', 'rc-open'); $('rc-tab').hidden = $('rc-side').hidden = true;
    $('am-tab').hidden = $('am-side').hidden = true; $('ug-tab').hidden = $('ug-side').hidden = true;
    remember({pipeline: 'P02', module: 'eeg'});
  }
  // Embedded in the Input tab's check window: the pipeline page alone, filtered to the athlete being entered.
  const QS = new URLSearchParams(location.search), EMBED = QS.get('embed') === '1';
  if (EMBED) {
    document.body.classList.add('embed');
    const q = QS.get('q') || '';
    if (q) {
      if ($('atlas-search')) $('atlas-search').value = q;
      setTimeout(() => { const ls = $('library-search'); if (ls) { ls.value = q; ls.dispatchEvent(new Event('input')); } }, 600);
    }
  }
  function route() {
    if (!location.hash && !EMBED && st.uiStart && !st.uiStarted) { st.uiStarted = true; location.hash = st.uiStart; return; }   // layout mode: where the site opens
    st.uiStarted = true;
    const h = location.hash.slice(1) || (EMBED ? 'atlas' : 'intake');
    if (EEG_TABS.includes(h)) return;  // app.js owns these
    const [view, pid, mid] = h.split('/');
    hideAll();
    if (SOLO[view]) setBuddy(view); else { setBuddy('biomed'); st.lastBio = h; }
    $('global-banner').hidden = true;
    if (view === 'pipeline' && pid) {
      const p = st.pipelines.find(x => x.id === pid);
      const m = p && (p.modules.find(x => x.id === mid) || p.modules.find(x => x.id === st.last.module) || p.modules[0]);
      if (m?.id === 'eeg') { location.hash = '#library'; return; }
      setNav('atlas'); $('view-pipeline').hidden = false;
      if (p) safe(() => openPipeline(p, m));
      return;
    }
    if (view === 'atlas' && !EMBED) { location.hash = '#intake'; return; }    // the Pipeline Atlas tab is merged into Input (owner 2026-12-08)
    if (view === 'intake') { setNav('intake'); $('view-intake').hidden = false; $('ug-tab').hidden = false; setUGOpen(st.ugOpen); safe(loadIntake); return; }
    if (view === 'reports') { setNav('reports'); $('view-reports').hidden = false; $('rc-tab').hidden = false; setRCOpen(st.rcOpen); safe(loadReports); return; }
    if (view === 'ai') { setNav('ai'); $('view-ai').hidden = false; $('am-tab').hidden = false; setAMOpen(st.amOpen); safe(loadAI); return; }
    if (view === 'body') { setNav('body'); $('view-body').hidden = false; window.AtlasBody3D?.open(); return; }   // 3D Analysis Buddy
    if (view === 'schedule') { setNav('schedule'); $('view-schedule').hidden = false; window.AtlasSchedule?.open(pid); return; }   // Scheduling Buddy
    if (view === 'viz') { setNav('viz'); $('view-viz').hidden = false; window.AtlasViz?.open(pid); return; }   // Athlete Visualization Buddy
    if (view === 'health') { setNav('health'); $('view-health').hidden = false; window.AtlasHealth?.open(pid); return; }   // Health Flo (v2/health.js)
    if (view === 'architecture') { setNav('architecture'); $('view-architecture').hidden = false; showArch(pid || st.arch || 'overview'); return; }
    if (view === 'imaging') { location.hash = '#brain'; return; }   // the Imaging tab was removed; its 3D brain lives in the EEG workspace (owner 2026-12-13)
    setNav('atlas'); $('view-atlas').hidden = false; safe(loadAtlas);
  }
  document.querySelectorAll('[data-view]').forEach(b => b.addEventListener('click', () => { location.hash = '#' + b.dataset.view; }));
  // Architecture tab (owner 2026-12-13): empty since 2026-12-14; the owner is directing a new presentation.
  // Views: overview (step 1, 07:50Z) and the pipeline math wheel (owner 2026-12-14 15:09Z).
  const ARCH_VIEWS = ['overview', 'wheel', 'security'];   // security tree: owner 2026-12-14 15:31Z
  function showArch(name) {
    if (!ARCH_VIEWS.includes(name)) name = 'overview';
    st.arch = name;
    const f = $('arch-frame'), src = 'architecture/' + name + '?embed=1&theme=dark';   // Archify viewer options
    if (f && f.getAttribute('src') !== src) f.setAttribute('src', src);
    const nt = $('arch-newtab'); if (nt) nt.setAttribute('href', 'architecture/' + name + '?theme=dark');
    document.querySelectorAll('[data-arch]').forEach(b => { const on = b.dataset.arch === name; b.classList.toggle('active', on); b.setAttribute('aria-pressed', on ? 'true' : 'false'); });
  }
  document.querySelectorAll('[data-arch]').forEach(b => b.addEventListener('click', () => { location.hash = '#architecture/' + b.dataset.arch; }));
  window.addEventListener('hashchange', route);

  // ------------------------------------------------------------------ atlas grid
  async function loadPipelines() { st.pipelines = (await api('/v3/pipelines')).pipelines; return st.pipelines; }
  async function loadAtlas() {
    await loadPipelines();
    const shown = st.pipelines.filter(p => !p.hidden);
    const total = shown.reduce((n, p) => n + p.reports, 0);
    $('atlas-summary').textContent = `${shown.length} pipelines · ${total} report(s)`;
    $('atlas-grid').innerHTML = shown.map(p => {
      const live = p.modules.filter(m => LIVE.includes(m.status));
      const runStatus = p.reports ? 'Report ready' : p.datasets ? 'Ready' : 'No data';
      return `<article class="atlas-card${live.length ? '' : ' atlas-card-planned'}">
        <a class="atlas-card-link" href="#pipeline/${p.id}" aria-label="Open ${esc(p.id)} ${esc(p.name)}"></a>
        <div class="atlas-card-head"><span class="atlas-num">${esc(p.id.slice(1))}</span><div><h3>${esc(p.name)}</h3><p>${esc(p.scope)}</p></div></div>
        <div class="atlas-modules">${p.modules.map(m => `<a href="#pipeline/${p.id}/${m.id}" class="atlas-module atlas-${esc(m.status)}" title="${esc(m.status)}">${esc(m.name)}</a>`).join('')}</div>
        <div class="atlas-card-foot">${badge(live.length ? runStatus : 'planned')}<small>${p.datasets} dataset(s) · ${p.reports} report(s)</small></div>
      </article>`;
    }).join('');
  }

  // ------------------------------------------------------------------ pipeline workspace
  async function openPipeline(p, m) {
    if (!st.pipelines.length) await loadPipelines();
    p = st.pipelines.find(x => x.id === p.id); m = p.modules.find(x => x.id === m.id);
    st.pipeline = p; st.module = m; remember({pipeline: p.id, module: m.id});
    $('pipeline-crumbs').innerHTML = `<a href="#atlas">Team Input and Bio-Med Center</a><span aria-hidden="true">/</span><a href="#pipeline/${p.id}">${esc(p.id)} ${esc(p.name)}</a><span aria-hidden="true">/</span><strong>${esc(m.name)}</strong>`;
    $('pipeline-eyebrow').textContent = `PIPELINE ATLAS / ${p.id} ${p.name.toUpperCase()}`;
    $('pipeline-title').textContent = `${p.name} · ${m.name}`;
    $('pipeline-scope').textContent = p.scope;
    $('module-select').innerHTML = p.modules.map(x => `<option value="${esc(x.id)}" ${x.id === m.id ? 'selected' : ''}>${esc(x.name)}${esc(STATUS_TEXT[x.status] ?? ' (' + x.status + ')')}</option>`).join('');
    $('pipeline-sources').innerHTML = (m.providers || []).map(pr => `<div class="atlas-source atlas-${esc(pr.status)}"><strong>${esc(pr.name)}</strong><small>${esc(pr.kind.replace('_', ' '))} · ${esc(pr.status)}</small></div>`).join('')
      || (m.references ? `<div class="atlas-source atlas-reference"><strong>Source: ${esc(m.references)}</strong><small>reference view · not recalculated</small></div>` : '<div class="atlas-source atlas-planned"><strong>No data source connected yet</strong><small>Sources appear here when this sub-pipeline is built.</small></div>');
    const usable = RUNNABLE.includes(m.status) && m.id !== 'ai_analysis';
    $('pipeline-reports').hidden = true;
    if (LIVE.includes(m.status) && m.id !== 'ai_analysis') safe(() => renderReportsPanel($('pipeline-reports'), p.id, null, m.id));
    $('pipeline-workspace').hidden = !usable;
    $('pipeline-planned').hidden = usable;
    if (m.status === 'reference') { await renderReference(p, m); return; }
    if (!usable) {
      const all = (await api(`/v3/providers?pipeline_id=${p.id}&module_id=${m.id}`)).providers;
      $('pipeline-planned').innerHTML = m.id === 'ai_analysis'
        ? `<h2>${esc(m.name)}</h2><p>P10 uses reports, not raw data. Open the <a href="#ai">Advanced Analysis Buddy</a> to select reports and build the evidence package.</p>`
        : `<div class="eyebrow">${esc(m.status.toUpperCase())}</div><h2>${esc(m.name)} is not built yet</h2><p>This sub-pipeline is listed so the atlas is complete. It has no parser or calculations yet, so nothing can be imported or processed here. No placeholder results are shown.</p>`
          + (all.length ? '<h3>Planned sources and their requirements</h3><ul>' + all.map(x => `<li><strong>${esc(x.name)}</strong>: ${esc(x.requirements || x.note || x.status)}</li>`).join('') + '</ul>' : '');
      return;
    }
    renderSettings();
    clearTarget();
    await loadDirectory();
    if (st.pending && st.pending.module_id === m.id) { const o = st.pending; st.pending = null; await chooseTarget(o); }
  }
  $('module-select').addEventListener('change', e => { location.hash = `#pipeline/${st.pipeline.id}/${e.target.value}`; });

  const HRV_SETTINGS = [
    {id: 'protocol', label: 'Protocol', type: 'text', default: 'resting', help: 'Only shelves with the same protocol are compared'},
    {id: 'rr_unit', label: 'RR unit', type: 'select', default: 'auto', options: [{value: 'auto', label: 'Auto-detect'}, {value: 'ms', label: 'Milliseconds'}, {value: 's', label: 'Seconds'}]},
    {id: 'window_start_s', label: 'Window start (s)', type: 'number', default: 0, min: 0, step: 1},
    {id: 'window_s', label: 'Window length (s, 0 = whole record)', type: 'number', default: 300, min: 0, step: 1},
    {id: 'threshold_sd', label: 'Flag threshold (± SD)', type: 'select', default: 3, options: [2, 2.5, 3, 3.5].map(v => ({value: v, label: `±${v} SD`})), help: 'Configurable working hypothesis, not a validated cut-off'},
  ];
  const HRV_HELP = "HRV: RMSSD, SDNN, pNN50, mean NN and mean heart rate from normal-to-normal intervals; LF and HF power (spline + Welch) for 120-600 s windows only. Inputs: beat annotations, RR tables or raw ECG (beats detected with NeuroKit2). A comparison needs at least 2 ready baseline shelves (more are all used) and exactly 1 testing shelf, with the same protocol; flags use the athlete's own baseline (±3 SD, configurable). PhysioNet nsr2db records are about 24 h long: pick a comparable window, for example 300 s.";
  const moduleSettings = () => st.module.id === 'hrv' ? HRV_SETTINGS : (st.module.adapter?.settings || []);
  const settingKey = id => `${st.pipeline.id}/${st.module.id}/${id}`;
  function renderSettings() {
    const ad = st.module.adapter || {};
    const saved = st.last.settings || {};
    const fields = moduleSettings().map(f => {
      const v = saved[settingKey(f.id)] ?? (f.id === 'protocol' && st.module.id === 'hrv' ? st.last.protocol : undefined) ?? f.default;
      const input = f.type === 'select'
        ? `<select id="set-${esc(f.id)}" data-setting="${esc(f.id)}">${f.options.map(o => `<option value="${esc(o.value)}" ${String(o.value) === String(v) ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select>`
        : `<input id="set-${esc(f.id)}" data-setting="${esc(f.id)}" ${f.type === 'number' ? `type="number" step="${esc(f.step ?? 'any')}" ${f.min !== undefined ? `min="${esc(f.min)}"` : ''}` : 'maxlength="40"'} value="${esc(v)}">`;
      return `<label class="field" ${f.help ? `title="${esc(f.help)}"` : ''}>${esc(f.label)}${input}</label>`;
    }).join('');
    const help = st.module.id === 'hrv' ? HRV_HELP
      : `${ad.synthetic_only ? 'No verified real dataset exists for this sub-pipeline yet: use the labelled synthetic fixtures to test it, or upload your own export. Reports made from fixtures are marked SYNTHETIC. ' : ''}A comparison needs ${ad.min_baseline_shelves} ready baseline shelf(s) with the same protocol and at least ${ad.metrics?.[0]?.min_sessions ?? 2} valid baseline sessions per metric; otherwise the baseline reads "building" and nothing is flagged. Flags use the athlete's own baseline (±3 SD, a configurable working hypothesis).`;
    $('atlas-settings').innerHTML = `<div class="atlas-settings-grid">${fields}</div><p class="helper">${esc(help)}</p>`;
    $('atlas-settings').querySelectorAll('[data-setting]').forEach(el => el.addEventListener('change', () => {
      const all = {...(st.last.settings || {})};
      all[settingKey(el.dataset.setting)] = el.value;
      remember({settings: all, ...(el.dataset.setting === 'protocol' && st.module.id === 'hrv' ? {protocol: el.value} : {})});
      safe(revalidate);
    }));
  }
  const params = () => {
    const out = {};
    for (const f of moduleSettings()) { const el = $('set-' + f.id); if (el) out[f.id] = f.type === 'number' ? +el.value : el.value; }
    return out;
  };

  async function renderReference(p, m) {
    const d = await api(`/v3/references?pipeline_id=${p.id}&module_id=${m.id}`);
    const src = st.pipelines.find(x => x.id === d.source.pipeline_id);
    const srcMod = src?.modules.find(x => x.id === d.source.module_id);
    const byAthlete = {};
    for (const r of d.reports) (byAthlete[r.athlete_name || r.athlete_id] ||= []).push(r);
    $('pipeline-planned').innerHTML = `<div class="eyebrow">REFERENCE VIEW · NOT RECALCULATED</div><h2>${esc(m.name)}</h2>
      <p>These observations come from <a href="#pipeline/${esc(d.source.pipeline_id)}/${esc(d.source.module_id)}">${esc(d.source.pipeline_id)} ${esc(src?.name || '')} / ${esc(srcMod?.name || d.source.module_id)}</a>. They are shown here, filed under this pipeline in Reports, and counted once in AI evidence (under ${esc(d.source.pipeline_id)}). To add data, import it in the source pipeline.</p>
      ${Object.entries(byAthlete).map(([name, reps]) => `<h3>${esc(name)}</h3>${reps.map(r => `<div class="report-meta"><p><strong>${esc(r.title)}</strong> · ${esc(r.role)} · measured ${esc(r.measurement_date || 'not recorded')} · quality ${esc(r.quality || '–')}</p>
        <p>${r.observations.map(o => `${esc(o.label)} ${esc(num(o.value))} ${esc(o.unit)} (${esc(String(o.flag).replaceAll('_', ' '))})`).join(' · ') || 'No numeric observations.'}</p>
        <a class="secondary-button small-btn" href="${esc(r.html_url)}" target="_blank" rel="noopener">Open source report</a></div>`).join('')}`).join('') || '<p class="helper">No source reports yet.</p>'}`;
  }

  async function loadDirectory() {
    st.directory = await api(`/v3/directory?pipeline_id=${st.pipeline.id}`);   // every part of the pipeline
    st.checkins = parts().some(m => m.adapter?.entry_form === 'checkin') ? await api('/v3/checkins?module_id=checkin').catch(() => null) : null;
    renderTree();
    if (!$('view-intake').hidden && st.intake?.pid === st.pipeline.id) renderIntakePanel();
    watchCheckins();
  }
  const dragAttr = obj => `draggable="true" data-drag='${esc(JSON.stringify(obj))}'`;
  function renderTree() {
    const q = ($('atlas-search').value || '').toLowerCase();
    const match = s => !q || s.toLowerCase().includes(q);
    const teams = st.directory.teams;
    if (!teams.length) { $('atlas-tree').innerHTML = '<div class="library-receiver"><strong>Your directory starts here</strong><p>Create a Team, add an Athlete, then add Baseline or Testing shelves and import data. Teams and athletes are shared by every pipeline, including EEG.</p></div>'; return; }
    const pid = st.pipeline.id, mid = st.module.id;
    $('atlas-tree').innerHTML = teams.map(t => {
      const athletes = t.athletes.filter(a => match(t.name) || match(a.name) || a.shelves.some(s => match(s.label)));
      if (q && !athletes.length && !match(t.name)) return '';
      return `<details class="folder team-folder" open><summary ${dragAttr({kind: 'team', id: t.id, pipeline_id: pid, module_id: mid})}><span>▱ ${esc(t.name)} <small class="small-count">${t.athletes.length} athlete(s)</small></span>
        <span class="team-actions"><button type="button" class="secondary-button small-btn" data-select='${esc(JSON.stringify({kind: 'team', id: t.id}))}'>Select team</button><button type="button" class="secondary-button small-btn" data-add-athlete="${esc(t.id)}">+ Athlete</button>${delShelvesBtn({team_id: t.id, pipeline_id: pid}, `all shelves of team ${t.name} in ${pid}`, t.athletes.reduce((n, a) => n + a.shelves.length, 0))}<button type="button" class="danger-button small-btn" data-del-team="${esc(t.id)}" data-name="${esc(t.name)}" data-athletes="${t.athletes.length}" title="Delete the team with its athletes, files and reports in every pipeline">Delete team</button></span></summary>
        <div class="folder-inner">${athletes.map(a => athleteHTML(a, pid, mid)).join('') || '<p class="helper">No athletes yet.</p>'}</div></details>`;
    }).join('');
  }
  // Parts of the pipeline that take data (built or fixture-only); reference and planned parts have no shelves.
  const parts = () => st.pipeline.modules.filter(x => RUNNABLE.includes(x.status) && x.id !== 'ai_analysis');
  const modById = id => st.pipeline.modules.find(x => x.id === id);
  function acceptsHTML(m, compact) {
    const items = m.inputs || [];
    if (!items.length) return '';
    const sup = items.filter(i => i.status === 'supported'), planned = items.filter(i => i.status !== 'supported');
    const tpl = i => i.template_url ? ` <a class="atlas-template" href="${esc(i.template_url)}" download title="Download a CSV template with the expected columns">template</a>` : '';
    if (compact) return `<div class="atlas-accepts"><span class="atlas-accepts-label">Upload:</span>${sup.map(i => `<span class="atlas-accept" title="${esc(i.columns)}">${esc(i.label)} <small>${esc(i.formats)}</small>${tpl(i)}</span>`).join('')}${planned.map(i => `<span class="atlas-accept atlas-accept-planned" title="${esc(i.columns)}">${esc(i.label)} <small>planned</small></span>`).join('')}</div>`;
    return `<table class="atlas-input-table"><thead><tr><th>Data type</th><th>Format</th><th>Expected content</th><th></th></tr></thead><tbody>${items.map(i => `<tr class="${i.status === 'supported' ? '' : 'atlas-accept-planned'}"><td>${esc(i.label)}</td><td>${esc(i.formats)}</td><td>${esc(i.columns)}</td><td>${i.status === 'supported' ? (i.template_url ? `<a href="${esc(i.template_url)}" download>Template</a>` : '') : 'planned'}</td></tr>`).join('')}</tbody></table>`;
  }
  // "Delete shelves" for a team, an athlete or one part (in this pipeline). Hidden when there is nothing to delete.
  const delShelvesBtn = (scope, what, n) => n ? `<button type="button" class="danger-button small-btn" data-del-shelves='${esc(JSON.stringify({...scope, what, n}))}' title="Delete ${esc(what)} (reports are kept)">Delete shelves</button>` : '';
  function shelfHTML(s) {
    return `<div class="recording" ${dragAttr({kind: 'shelf', id: s.id, pipeline_id: s.pipeline_id, module_id: s.module_id})}>
        <div class="recording-top"><strong><span class="atlas-role${s.role === 'reference' ? ' atlas-role-ref' : ''}" title="${esc(s.role)}">${s.role === 'baseline' ? 'B' : s.role === 'reference' ? 'R' : 'T'}</span> ${esc(s.label)}</strong>${badge(s.status)}</div>
        <small>Protocol ${esc(s.protocol)}${s.measurement_date ? ' · measured ' + esc(s.measurement_date) : ''}${s.provenance ? ' · ' + esc(s.provenance.provider_name) + ' ' + esc(s.provenance.record) : ''}</small>
        ${s.files.length ? `<div class="file-pills">${s.files.map(f => `<span class="file-pill" title="SHA-256 ${esc(f.sha256)}">${esc(f.name)}</span>`).join('')}</div>` : ''}
        ${s.missing.length ? `<small class="warning-text">Missing: ${esc(s.missing.join('; '))}</small>` : ''}
        <div class="actions">${modById(s.module_id)?.adapter?.entry_form && !modById(s.module_id)?.adapter?.entry_keeps_upload ? '' : `<button type="button" class="secondary-button small-btn" data-import="${esc(s.id)}">+ Upload data</button>`}<button type="button" class="secondary-button small-btn" data-select='${esc(JSON.stringify({kind: 'shelf', id: s.id, pipeline_id: s.pipeline_id, module_id: s.module_id}))}'>Select</button><button type="button" class="danger-icon" data-delete-shelf="${esc(s.id)}" aria-label="Delete shelf ${esc(s.label)}" title="Delete shelf (reports are kept)">×</button></div>
      </div>`;
  }
  function partHTML(a, m) {
    const shelves = a.shelves.filter(s => s.module_id === m.id);
    const group = role => shelves.filter(s => s.role === role).map(shelfHTML).join('') || '<p class="helper">None yet.</p>';
    const current = m.id === st.module.id;
    const ref = !!(m.adapter && m.adapter.reference_footage);
    const tag = m.status === 'fixture' ? '<span class="atlas-part-tag atlas-fixture">synthetic fixtures only</span>' : '<span class="atlas-part-tag atlas-implemented">real data</span>';
    return `<details class="folder part-folder${current ? ' part-current' : ''}" data-part="${esc(m.id)}" ${current || shelves.length ? 'open' : ''}>
      <summary ${dragAttr({kind: 'athlete', id: a.id, pipeline_id: st.pipeline.id, module_id: m.id})}><span>◇ ${esc(m.name)} ${tag} <small class="small-count">${shelves.length} shelf(s)</small></span>
        <span class="athlete-actions"><button type="button" class="secondary-button small-btn" data-connect="${esc(a.id)}" data-module="${esc(m.id)}" title="Sign in to an app (Garmin, Polar...), or open an app and bring its exported file">From an app or file</button>${current ? '<span class="atlas-part-processing">processing this part</span>' : `<button type="button" class="secondary-button small-btn" data-process-part="${esc(m.id)}">Process this part</button>`}${delShelvesBtn({athlete_id: a.id, pipeline_id: st.pipeline.id, module_id: m.id}, `all ${m.name} shelves of ${a.name}`, shelves.length)}</span></summary>
      <div class="folder-inner">${m.adapter && m.adapter.entry_form && !m.adapter.entry_keeps_upload ? '' : acceptsHTML(m, true)}
        <div class="group-heading">BASELINE</div>${group('baseline')}<div class="group-heading">TESTING</div>${group('testing')}
        ${ref ? `<div class="group-heading" title="Footage of a runner whose form you consider a model. Every video of this part is compared with all reference clips in the workspace.">REFERENCE FOOTAGE (model form)</div>${group('reference')}` : ''}
        ${m.adapter && m.adapter.entry_form ? `<div class="actions atlas-entry-actions">${['baseline', 'testing'].map(role => `<button type="button" class="primary-button small-btn" data-enter="${esc(a.id)}" data-module="${esc(m.id)}" data-role="${role}">${entryButton(m.adapter.entry_form, role)}</button>`).join('')}</div><p class="helper">${m.adapter.entry_form === 'checkin' ? 'At least 2 answered baseline check-ins, then 1 testing check-in; an answered testing check-in is compared automatically.' : 'At least 2 baseline sessions, then 1 testing session; saving the testing session starts the analysis and comparison.'} ${ENTRY_HINT[m.adapter.entry_form] || ''}</p>${m.adapter.entry_form === 'checkin' ? checkinWindow(a) : ''}${m.adapter.entry_keeps_upload ? `<div class="actions"><button type="button" class="secondary-button small-btn" data-add-shelf="${esc(a.id)}" data-module="${esc(m.id)}" data-role="baseline">+ Baseline shelf (CSV)</button><button type="button" class="secondary-button small-btn" data-add-shelf="${esc(a.id)}" data-module="${esc(m.id)}" data-role="testing">+ Testing shelf (CSV)</button></div>` : ''}` : `
        <div class="actions"><button type="button" class="secondary-button small-btn" data-add-shelf="${esc(a.id)}" data-module="${esc(m.id)}" data-role="baseline">+ Baseline shelf</button><button type="button" class="secondary-button small-btn" data-add-shelf="${esc(a.id)}" data-module="${esc(m.id)}" data-role="testing">+ Testing shelf</button>${ref ? `<button type="button" class="secondary-button small-btn" data-add-shelf="${esc(a.id)}" data-module="${esc(m.id)}" data-role="reference">+ Reference shelf</button>` : ''}</div>`}</div></details>`;
  }
  function athleteHTML(a, pid, mid) {
    const n = a.shelves.length;
    return `<details class="folder athlete-folder" open><summary ${dragAttr({kind: 'athlete', id: a.id, pipeline_id: pid, module_id: mid})}><span>♙ ${esc(a.name)} <small class="small-count">${n} shelf(s) in ${esc(pid)}</small></span>
      <span class="athlete-actions"><button type="button" class="secondary-button small-btn" data-select='${esc(JSON.stringify({kind: 'athlete', id: a.id}))}'>Select athlete</button>${delShelvesBtn({athlete_id: a.id, pipeline_id: pid}, `all shelves of ${a.name} in ${pid}`, n)}<button type="button" class="danger-button small-btn" data-del-athlete="${esc(a.id)}" data-name="${esc(a.name)}" title="Delete this athlete with their files, reports and Atlas" aria-label="Delete athlete ${esc(a.name)}">Delete athlete</button></span></summary>
      <div class="folder-inner">${parts().map(m => partHTML(a, m)).join('')}</div></details>`;
  }
  function protocolFor(mid) {
    if (mid === st.module.id) return params().protocol;
    const saved = (st.last.settings || {})[`${st.pipeline.id}/${mid}/protocol`];
    if (saved) return saved;
    if (mid === 'hrv') return st.last.protocol || 'resting';
    return (modById(mid)?.adapter?.settings || []).find(f => f.id === 'protocol')?.default;
  }
  function askName(title) {
    return new Promise(resolve => {
      const dlg = $('atlas-name-dialog'), input = $('atlas-name-value');
      $('atlas-name-title').textContent = title; input.value = '';
      const done = v => { dlg.close(); $('atlas-name-form').onsubmit = null; $('atlas-name-cancel').onclick = null; resolve(v); };
      $('atlas-name-form').onsubmit = e => { e.preventDefault(); done(input.value.trim() || null); };
      $('atlas-name-cancel').onclick = () => done(null);
      dlg.showModal(); input.focus();
    });
  }
  $('atlas-search').addEventListener('input', renderTree);
  $('atlas-add-team').addEventListener('click', () => safe(async () => {
    const name = await askName('Create Team'); if (!name) return;
    await post('/v3/teams', {name}); await loadDirectory();
  }));
  // Shared by the pipeline directory and the guided intake panel (same buttons, same endpoints).
  function treeClick(e) {
    const b = e.target.closest('button'); if (!b) return;
    if (b.closest('summary')) e.preventDefault();
    if (b.dataset.addAthlete) safe(async () => { const name = await askName('Create Athlete'); if (!name) return; await post('/v3/athletes', {team_id: b.dataset.addAthlete, name}); await loadDirectory(); });
    if (b.dataset.addShelf) safe(async () => { const mid = b.dataset.module || st.module.id; await post('/v3/shelves', {athlete_id: b.dataset.addShelf, pipeline_id: st.pipeline.id, module_id: mid, role: b.dataset.role, protocol: protocolFor(mid)}); await loadDirectory(); });
    if (b.dataset.ciCopy) safe(async () => { await navigator.clipboard.writeText(b.dataset.ciCopy); notify('Check-in link copied. Send it to the athlete yourself (it works once).', 'success'); });
    if (b.dataset.ciResend) safe(async () => { const r = await post(`/v3/checkins/${b.dataset.ciResend}/resend`, {}); notify(r.delivery.sent ? `Sent again to ${r.email}.` : (r.delivery.error ? `Not sent: ${r.delivery.error}` : 'Dev mode: nothing is emailed. Copy the link instead.'), r.delivery.sent ? 'success' : 'normal'); await loadDirectory(); });
    if (b.dataset.ciCancel) safe(async () => { if (!confirm('Cancel this check-in? The link stops working.')) return; await api('/v3/checkins/' + b.dataset.ciCancel, {method: 'DELETE'}); await loadDirectory(); });
    if (b.dataset.ciView) safe(() => viewCheckin(b.dataset.ciView));
    if (b.dataset.ciRefresh) safe(loadDirectory);
    if (b.dataset.enter) openEntry(b.dataset.enter, b.dataset.module, b.dataset.role);
    if (b.dataset.connect) openConnectors(b.dataset.connect, b.dataset.module);
    if (b.dataset.processPart) location.hash = `#pipeline/${st.pipeline.id}/${b.dataset.processPart}`;
    if (b.dataset.select) { const o = JSON.parse(b.dataset.select); safe(() => chooseTarget({pipeline_id: st.pipeline.id, module_id: st.module.id, ...o})); }
    if (b.dataset.import) openImport(b.dataset.import);
    if (b.dataset.delShelves) safe(async () => {
      const {what, n, ...scope} = JSON.parse(b.dataset.delShelves);
      if (!confirm(`Delete ${what}?\n\nThis deletes ${n} shelf(s) and their uploaded files and entries. Reports already made from them are kept. This cannot be undone.`)) return;
      const r = await post('/v3/shelves/delete', scope);
      notify(`Deleted ${r.shelves} shelf(s). Reports were kept.`, 'success'); await loadDirectory();
    });
    if (b.dataset.delTeam) safe(async () => {
      if (!confirm(`Delete team "${b.dataset.name}"?\n\nThis permanently deletes its ${b.dataset.athletes} athlete(s), all their uploaded files in every pipeline (EEG included) and every report. This cannot be undone.`)) return;
      await api('/v3/teams/' + b.dataset.delTeam, {method: 'DELETE'});
      notify(`Team "${b.dataset.name}" deleted.`, 'success'); await loadDirectory();
    });
    if (b.dataset.deleteShelf) safe(async () => { if (!confirm('Delete this shelf and its files? Reports made from it are kept.')) return; await api('/v3/shelves/' + b.dataset.deleteShelf, {method: 'DELETE'}); await loadDirectory(); });
  }
  $('atlas-tree').addEventListener('click', treeClick);
  // ------------------------------------------------------------------ P04 entry form (strength, sprint, endurance)
  // Writes the session as a JSON entry file on a new shelf (one session per shelf), plus an optional video.
  const today = () => new Date().toISOString().slice(0, 10);
  const opt = (v, label, sel) => `<option value="${esc(v)}"${v === sel ? ' selected' : ''}>${esc(label)}</option>`;
  const fld = (id, label, attrs = '', help = '') => `<label class="field">${esc(label)}<input id="ent-${id}" ${attrs}>${help ? `<small class="secondary-text">${esc(help)}</small>` : ''}</label>`;
  const splitRow = (d = '', t = '') => `<div class="atlas-entry-row" data-row><span>Split</span><input type="number" step="0.5" min="1" placeholder="distance m" aria-label="Split distance (m)" value="${esc(d)}" data-k="distance_m"><input type="number" step="0.01" min="0.1" placeholder="time s" aria-label="Split time (s)" value="${esc(t)}" data-k="time_s"></div>`;
  const VIDEO_ACCEPT = '.mp4,.mov,.avi,.m4v,.webm';
  const ENTRY_HINT = {strength: 'Pick the exercise and type the weight.', sprint: 'Type the distance and time and add the video of the athlete running.',
    endurance: 'Type the distance and time and add the video of the athlete running.', sleep: 'Type bedtime, wake time and, if known, hours asleep.',
    wellness: 'Five 1-5 ratings each morning.', soreness: 'Overall muscle soreness 0-10, legs and upper body if useful.',
    perceived_recovery: 'One 0-10 rating of how recovered the athlete feels.',
    recovery_blood: 'Upload the lab report PDF. Atlas reads CK, CRP, urea, cortisol and testosterone itself; anything it cannot read for sure is left out and listed in the report.',
    lab_pdf: 'Upload the lab report PDF. Atlas reads the results itself; anything it cannot read for sure is left out and listed in the report.', morning_hr: 'Upload the morning recording from the chest strap or HRV app (RR intervals) or a raw ECG. Atlas computes resting heart rate, RMSSD and ln RMSSD itself.'};
  ENTRY_HINT.intake = 'Type body weight (and body fat % with its method) and every food eaten that day with its grams; Atlas computes the nutrients.';
  ENTRY_HINT.checkin = 'Type the athlete\'s email and press Send: they get a private link to a questionnaire on mood, motivation, stress, mindset and workload. Their answers appear below and are filed automatically.';
  ENTRY_HINT.injury_eeg = 'Upload a resting EEG file (EDF, BDF or FIF). Atlas compares it with the athlete\'s own baseline recordings.';
  ENTRY_HINT.injury_screen = 'Type the screening tests done that day (Nordic, hip strength, hop, Y-balance, reaction time).';
  ENTRY_HINT.swim = 'Pick the stroke and pool, type the distance and time, and add a side-view video above the water.';
  ENTRY_HINT.event = 'Pick the sport (running, swimming, cycling or lifting; one athlete can have baselines in several sports), name the event, type the time or the weight lifted, and add a side-view video if you have one.';
  ENTRY_HINT.conditions = 'Pick the place, the date and the session time, press "Find the weather" (past or upcoming, or type it) and add the flight if the athlete travelled. Heat, humidity and jet lag go into the report.';
  const entryButton = (part, role) => part === 'event' ? `+ Enter ${role} performance` : part === 'intake' || part === 'conditions' ? `+ Enter ${role} day` : part === 'checkin' ? `+ Send ${role} check-in` : FILE_ONLY[part] ? `+ Upload ${role} ${FILE_ONLY[part].noun}` : `+ Enter ${role} session`;

  // ---- P06 emailed check-in (owner 2026-12-05 23:31Z): send a link, answers come back into the response window
  const CI_STATUS = {sent: 'Waiting for answers', filing: 'Saving answers', answered: 'Answered', expired: 'Expired', cancelled: 'Cancelled'};
  const ciWhen = iso => iso ? iso.slice(0, 16).replace('T', ' ') : '';
  function checkinWindow(a) {
    const all = st.checkins?.checkins || [], mine = all.filter(c => c.athlete_id === a.id);
    const mail = st.checkins?.mail;
    const row = c => `<li class="atlas-ci-row atlas-ci-${esc(c.status)}">
        <div><span class="atlas-role" title="${esc(c.role)}">${c.role === 'baseline' ? 'B' : 'T'}</span> <strong>${esc(c.email)}</strong> <span class="atlas-ci-status">${esc(CI_STATUS[c.status] || c.status)}</span></div>
        <small>Sent ${esc(ciWhen(c.created_at))} UTC${c.status === 'sent' ? ` · link valid until ${esc(ciWhen(c.expires_at))}` : ''}${c.answered_at ? ` · answered ${esc(ciWhen(c.answered_at))}` : ''}${c.delivery?.mode === 'dev' ? ' · not emailed (dev mode)' : c.delivery?.sent ? ' · emailed' : c.delivery?.error ? ` · <span class="warning-text">email failed: ${esc(c.delivery.error)}</span>` : ''}${c.note ? ' · ' + esc(c.note) : ''}</small>
        <div class="actions">${c.status === 'sent' ? `<button type="button" class="secondary-button small-btn" data-ci-copy="${esc(c.link)}">Copy link</button><button type="button" class="secondary-button small-btn" data-ci-resend="${esc(c.id)}">${mail?.mode === 'smtp' ? 'Resend email' : 'Retry email'}</button><button type="button" class="secondary-button small-btn" data-ci-cancel="${esc(c.id)}">Cancel</button>` : ''}${c.status === 'answered' ? `<button type="button" class="primary-button small-btn" data-ci-view="${esc(c.id)}">View answers</button>` : ''}</div></li>`;
    return `<div class="atlas-ci-window"><div class="group-heading">RESPONSES <button type="button" class="secondary-button small-btn" data-ci-refresh="1">Refresh</button></div>
      ${mail && mail.mode !== 'smtp' ? '<p class="helper warning-text">Dev mode: no email provider is set up, so Atlas does not email the athlete. Use "Copy link" and send it yourself.</p>' : ''}
      ${mine.length ? `<ul class="atlas-ci-list">${mine.map(row).join('')}</ul>` : '<p class="helper">No check-ins sent to this athlete yet.</p>'}</div>`;
  }
  // Owner (2026-12-06): an athlete's answers appear in the open pipeline on their own, no refresh. While any check-in
  // is waiting, the list is checked every 4 s (paused while the tab is hidden); a change reloads the directory.
  const ciKey = list => (list || []).map(c => c.id + ':' + c.status).sort().join('|');
  function watchCheckins() {
    clearTimeout(st.ciTimer);
    const waiting = (st.checkins?.checkins || []).some(c => c.status === 'sent' || c.status === 'filing');
    if (!waiting || st.pipeline?.id !== 'P06') return;
    st.ciTimer = setTimeout(() => safe(async () => {
      if (document.hidden || st.pipeline?.id !== 'P06') return watchCheckins();
      const now = await api('/v3/checkins?module_id=checkin').catch(() => null);
      if (!now || ciKey(now.checkins) === ciKey(st.checkins?.checkins)) { if (now) st.checkins = now; return watchCheckins(); }
      const before = Object.fromEntries((st.checkins?.checkins || []).map(c => [c.id, c.status]));
      const fresh = now.checkins.filter(c => c.status === 'answered' && before[c.id] && before[c.id] !== 'answered');
      await loadDirectory();      // shelves, Responses and the waiting list; calls watchCheckins again
      for (const c of fresh) {
        const label = `Check-in from ${c.email} (${c.role})`;
        if (c.job_id) { notify(`${label} answered. Comparing it with the baselines…`, 'success'); pollJob(c.job_id, label); }
        else notify(`${label} answered and saved as a ${c.role} session.${c.note ? ' ' + c.note : ''}`, 'success');
      }
    }), 4000);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden && st.pipeline?.id === 'P06') safe(loadDirectory); });
  async function sendCheckin(athleteId, role) {
    const status = $('atlas-entry-status'), email = (val('email') || '').trim();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { status.textContent = 'Type the athlete\'s email address.'; status.className = 'import-status error'; return; }
    $('atlas-entry-save').disabled = true; status.textContent = 'Sending…'; status.className = 'import-status';
    try {
      const r = await post('/v3/checkins', {athlete_id: athleteId, role, email, days_valid: +(val('days') || 7)});
      remember({checkin_email: {...(st.last.checkin_email || {}), [athleteId]: email}});
      $('atlas-entry-dialog').close();
      if (r.delivery.sent) notify(`Check-in sent to ${email} (${role}). The answers will appear under Responses.`, 'success');
      else if (r.delivery.mode === 'dev') notify(`Dev mode: nothing was emailed. Copy the link under Responses and send it to ${email} yourself.`, 'normal');
      else notify(`The check-in was created but the email failed: ${r.delivery.error}. Use "Copy link" or "Resend email".`, 'error');
    } catch (e) { status.textContent = e.message; status.className = 'import-status error'; $('atlas-entry-save').disabled = false; }
    await loadDirectory();
  }
  async function viewCheckin(id) {
    const r = await api(`/v3/checkins/${id}/response`), q = r.questionnaire, e = r.entry, ans = e.answers;
    const sec = s => `<h3>${esc(s.title)}</h3><table class="atlas-input-table"><tbody>${s.items.map(([i, label]) => `<tr><td>${esc(label)}</td><td>${ans[i]} · ${esc(s.scale[ans[i]])}</td></tr>`).join('')}</tbody></table>`;
    $('atlas-entry-context').textContent = `P06 · CHECK-IN · ${r.request.role.toUpperCase()}${e.synthetic ? ' · SYNTHETIC' : ''}`;
    $('atlas-entry-title').textContent = `Answers from ${r.request.email}, ${e.date}`;
    $('atlas-entry-body').innerHTML = `<div class="atlas-ci-answers">
      <p class="helper">The athlete does not see any score. Scores and the comparison with this athlete's baseline are in the report once 2 baselines and a testing check-in are answered. Not a diagnosis.</p>
      <h3>In the athlete's own words</h3>${q.open.map(o => `<div class="atlas-ci-open"><strong>${esc(o.question)}</strong><p>${e.open[o.id] ? esc(e.open[o.id]).replaceAll('\n', '<br>') : '<em>(left blank)</em>'}</p></div>`).join('')}
      <p class="helper">If anything the athlete wrote worries you about their safety, follow your club's or organisation's safeguarding procedure.</p>
      <h3>Motivation, mindset and workload (0-10, Atlas items, not a validated scale)</h3><table class="atlas-input-table"><tbody>${q.atlas_items.map(i => `<tr><td>${esc(i.question)}</td><td>${ans[i.id]} <small>(0 ${esc(i.lo)} - 10 ${esc(i.hi)})</small></td></tr>`).join('')}</tbody></table>
      ${q.sections.map(sec).join('')}</div>`;
    $('atlas-entry-status').textContent = '';
    $('atlas-entry-save').hidden = true; $('atlas-entry-cancel').textContent = 'Close';
    const dlg = $('atlas-entry-dialog'), close = () => { dlg.close(); $('atlas-entry-save').hidden = false; $('atlas-entry-cancel').textContent = 'Cancel'; };
    $('atlas-entry-close').onclick = close; $('atlas-entry-cancel').onclick = close; $('atlas-entry-form').onsubmit = ev => ev.preventDefault();
    dlg.showModal();
  }
  const more = (inner) => `<details class="atlas-entry-more"><summary>More details (optional)</summary>${inner}</details>`;
  const rate = (id, label, anchors) => `<label class="field">${esc(label)} <small class="secondary-text">${esc(anchors)}</small><select id="ent-${id}" required><option value="">–</option>${[1, 2, 3, 4, 5].map(n => `<option value="${n}">${n}</option>`).join('')}</select></label>`;
  const rate10 = (id, label, anchors, req = true) => `<label class="field">${esc(label)} <small class="secondary-text">${esc(anchors)}</small><select id="ent-${id}"${req ? ' required' : ''}><option value="">–</option>${[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(n => `<option value="${n}">${n}</option>`).join('')}</select></label>`;
  // ---- P07 food rows: search USDA FoodData Central on the server, pick a food, type grams
  const foodRow = () => `<div class="atlas-food-row" data-food-row><div class="atlas-food-pick"><input type="search" data-k="name" placeholder="Search a food, e.g. oats" aria-label="Food" autocomplete="off"><ul class="atlas-food-list" hidden></ul></div><input type="number" data-k="grams" step="1" min="0.1" max="5000" placeholder="grams" aria-label="Grams"><small data-k="est" class="secondary-text"></small><button type="button" class="danger-icon" data-food-del aria-label="Remove food">×</button></div>`;
  function foodTotal() {
    const t = {kcal: 0, carb: 0, prot: 0, fat: 0};
    document.querySelectorAll('#ent-foods [data-food-row]').forEach(r => {
      const p = r.dataset.per ? JSON.parse(r.dataset.per) : null, g = +r.querySelector('[data-k=grams]').value || 0;
      const est = r.querySelector('[data-k=est]');
      if (!p || !g) { est.textContent = ''; return; }
      const f = k => (p[k] || 0) * g / 100;
      t.kcal += f('energy_kcal'); t.carb += f('carb_g'); t.prot += f('protein_g'); t.fat += f('fat_g');
      est.textContent = `${Math.round(f('energy_kcal'))} kcal`;
    });
    const el = $('ent-food-total');
    if (el) el.textContent = t.kcal ? `So far: ${Math.round(t.kcal)} kcal · carbohydrate ${Math.round(t.carb)} g · protein ${Math.round(t.prot)} g · fat ${Math.round(t.fat)} g (Atlas recomputes everything, including vitamins and minerals, when you save).` : '';
    return t;
  }
  function wireFoods() {
    const box = $('ent-foods'); if (!box) return;
    const add = () => { box.insertAdjacentHTML('beforeend', foodRow()); };
    for (let i = 0; i < 3; i++) add();
    $('ent-add-food').onclick = () => { add(); box.lastElementChild.querySelector('[data-k=name]').focus(); };
    let timer = null, seq = 0;
    box.addEventListener('input', e => {
      const r = e.target.closest('[data-food-row]'); if (!r) return;
      if (e.target.dataset.k === 'grams') return foodTotal();
      delete r.dataset.fdc; delete r.dataset.per; foodTotal();
      const q = e.target.value.trim(), list = r.querySelector('.atlas-food-list');
      clearTimeout(timer);
      if (q.length < 2) { list.hidden = true; return; }
      const mine = ++seq;
      timer = setTimeout(() => safe(async () => {
        const res = await api('/v3/foods?limit=20&q=' + encodeURIComponent(q));
        if (mine !== seq) return;
        list.innerHTML = res.foods.length ? res.foods.map(f => `<li><button type="button" data-pick='${esc(JSON.stringify({id: f.fdc_id, name: f.name, per: f.per_100g}))}'>${esc(f.name)} <small>${f.per_100g.energy_kcal ?? '?'} kcal/100 g</small></button></li>`).join('')
          : `<li class="helper">No food matches "${esc(q)}". Try fewer or different words.${res.table.table === 'subset' ? ' The full food table is still loading on the server; only 71 common foods are available for now.' : ''}</li>`;
        list.hidden = false;
      }), 200);
    });
    box.addEventListener('keydown', e => {   // Enter picks the first match instead of saving the day
      if (e.key !== 'Enter' || !e.target.closest('[data-food-row]')) return;
      e.preventDefault();
      if (e.target.dataset.k === 'name') e.target.closest('[data-food-row]').querySelector('[data-pick]')?.click();
    });
    box.addEventListener('click', e => {
      const del = e.target.closest('[data-food-del]'); if (del) { del.closest('[data-food-row]').remove(); foodTotal(); return; }
      const b = e.target.closest('[data-pick]'); if (!b) return;
      const f = JSON.parse(b.dataset.pick), r = b.closest('[data-food-row]');
      r.dataset.fdc = f.id; r.dataset.per = JSON.stringify(f.per);
      r.querySelector('[data-k=name]').value = f.name; b.closest('.atlas-food-list').hidden = true;
      r.querySelector('[data-k=grams]').focus(); foodTotal();
    });
  }
  // ---- P08 place picker (GeoNames on the server), the session's weather (station record, reanalysis or forecast) and the optional flight
  const placePick = (id, label, ph) => `<label class="field">${esc(label)}<div class="atlas-food-pick" data-place="${id}"><input type="search" id="ent-${id}" placeholder="${esc(ph)}" autocomplete="off"><ul class="atlas-food-list" hidden></ul></div></label>`;
  function wirePlaces() {
    let timer = null, seq = 0;
    document.querySelectorAll('[data-place]').forEach(box => {
      const inp = box.querySelector('input'), list = box.querySelector('ul');
      inp.addEventListener('input', () => {
        delete box.dataset.pid; delete box.dataset.label; clearTimeout(timer);
        const q = inp.value.trim(); if (q.length < 2) { list.hidden = true; return; }
        const mine = ++seq;
        timer = setTimeout(() => safe(async () => {
          const res = await api('/v3/places?limit=12&q=' + encodeURIComponent(q)); if (mine !== seq) return;
          list.innerHTML = res.places.length ? res.places.map(p => `<li><button type="button" data-pid="${esc(p.geonameid)}" data-label="${esc(p.label)}">${esc(p.label)} <small>${esc(p.timezone)}${p.elevation_m != null ? ' · ' + p.elevation_m + ' m' : ''}</small></button></li>`).join('')
            : `<li class="helper">No city matches "${esc(q)}" (cities with 15,000+ people).${res.table.table === 'subset' ? ' The full place list is still loading on the server.' : ''}</li>`;
          list.hidden = false;
        }), 200);
      });
      inp.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); list.querySelector('[data-pid]')?.click(); } });
      list.addEventListener('click', e => {
        const b = e.target.closest('[data-pid]'); if (!b) return;
        box.dataset.pid = b.dataset.pid; box.dataset.label = b.dataset.label; inp.value = b.dataset.label; list.hidden = true;
      });
    });
    const last = (st.last.p08_place || {})[st.entryAthlete];
    if (last) { const b = document.querySelector('[data-place="place"]'); b.dataset.pid = last.id; b.dataset.label = last.label; $('ent-place').value = last.label; }
    $('ent-getwx').onclick = () => safe(async () => {
      const b = document.querySelector('[data-place="place"]'), out = $('ent-wx-status');
      if (!b.dataset.pid) { out.textContent = 'Pick the place from the list first.'; out.className = 'helper error'; return; }
      if (!$('ent-date').value) { out.textContent = 'Enter the date of the session first.'; out.className = 'helper error'; return; }
      out.textContent = 'Finding the weather…'; out.className = 'helper';
      try {
        const q = `place_id=${encodeURIComponent(b.dataset.pid)}&date=${encodeURIComponent($('ent-date').value)}&time=${encodeURIComponent($('ent-sesstime').value || '12:00')}`;
        const w = await api('/v3/weather/at?' + q);
        $('ent-temp').value = w.temp_c ?? ''; $('ent-rh').value = w.rh_pct ?? ''; $('ent-wind').value = w.wind_ms ?? '';
        $('ent-rain').value = w.precip_mm ?? ''; $('ent-cloud').value = w.cloud_pct ?? '';
        st.wx = w;
        out.textContent = w.summary + (w.today_min_c != null ? ` That day: ${w.today_min_c} to ${w.today_max_c} °C.` : '');
      } catch (e) { out.textContent = e.message; out.className = 'helper error'; }
    });
    ['temp', 'rh', 'wind', 'rain', 'cloud', 'date', 'sesstime'].forEach(k => $('ent-' + k).addEventListener('input', () => { st.wx = null; }));
    document.querySelector('[data-place="place"] input').addEventListener('input', () => { st.wx = null; });
    $('ent-add-flight').onclick = () => { $('ent-flight').hidden = false; $('ent-add-flight').hidden = true; };
    $('ent-del-flight').onclick = () => { $('ent-flight').hidden = true; $('ent-add-flight').hidden = false; };
  }
  function entryForm(part, m) {
    const o = m.adapter.entry_options || {};
    if (part === 'conditions') return `<div class="group-heading">WEATHER WHERE THE ATHLETE TRAINS</div><div class="atlas-entry-grid">
        ${placePick('place', 'Place', 'Search a city, e.g. Denver')}
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}
        ${fld('sesstime', 'Session time (local time there)', `type="time" value="${new Date().toTimeString().slice(0, 5)}"`)}
        <label class="field">Setting<select id="ent-setting">${(o.settings || []).map(x => opt(x, x[0].toUpperCase() + x.slice(1), 'outdoor')).join('')}</select></label></div>
      <div class="actions"><button type="button" class="secondary-button small-btn" id="ent-getwx">Find the weather for this date and time</button></div>
      <p class="helper" id="ent-wx-status">Past sessions: the nearest weather station's record for that hour (or a NASA reanalysis). Upcoming sessions, up to 9 days ahead: the MET Norway forecast. Or type the values.</p>
      <div class="atlas-entry-grid">
        ${fld('temp', 'Air temperature (°C)', 'type="number" step="0.1" min="-50" max="60"')}
        ${fld('rh', 'Relative humidity (%)', 'type="number" step="1" min="0" max="100"')}
        ${fld('wind', 'Wind (m/s, optional)', 'type="number" step="0.1" min="0" max="80"')}
        ${fld('rain', 'Rain in the hour (mm, optional)', 'type="number" step="0.1" min="0" max="300"')}
        ${fld('cloud', 'Cloud cover (%, optional)', 'type="number" step="1" min="0" max="100"')}</div>
      <div class="group-heading">TRAVEL</div>
      <div class="actions"><button type="button" class="secondary-button small-btn" id="ent-add-flight">+ Add a flight</button></div>
      <div id="ent-flight" hidden><div class="atlas-entry-grid">
        ${placePick('from', 'From (start city)', 'e.g. New York')}
        ${fld('dep', 'Departure (local time there)', 'type="datetime-local"')}
        ${placePick('to', 'To (end city)', 'e.g. London')}
        ${fld('arr', 'Arrival (local time there)', 'type="datetime-local"')}</div>
        <button type="button" class="secondary-button small-btn" id="ent-del-flight">Remove the flight</button></div>
      <div class="atlas-entry-grid">${fld('jl', 'Jet lag rating, athlete (0 none - 10 severe, optional)', 'type="number" step="1" min="0" max="10"')}</div>
      <p class="helper">Atlas keeps temperature, humidity, the heat index and an estimated WBGT for the report, and from the flight works out the time zones crossed and how far the athlete is likely to be through adjusting (about 1 day per time zone, longer eastward). Weather comes from the nearest station, a reanalysis or a forecast, not a reading at the venue. Not a diagnosis.</p>`;
    if (part === 'intake') return `<div class="atlas-entry-grid">
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}
        <label class="field">Kind of day<select id="ent-daytype">${(o.day_types || []).map(x => opt(x, x[0].toUpperCase() + x.slice(1) + ' day', 'training')).join('')}</select></label>
        ${fld('bm', 'Body weight (kg)', 'type="number" step="0.1" min="25" max="250" required', 'Morning, after the toilet, before eating.')}
        ${fld('bf', 'Body fat % (optional)', 'type="number" step="0.1" min="2" max="60"')}
        <label class="field">Body fat measured by<select id="ent-bfm"><option value="">–</option>${(o.bf_methods || []).map(x => opt(x.id, x.label, (st.last.p07_bfm || {})[st.entryAthlete] || '')).join('')}</select></label>
        <label class="field">Sex (for reference intakes, optional)<select id="ent-sex"><option value="">–</option>${opt('female', 'Female', (st.last.p07_sex || {})[st.entryAthlete] || '')}${opt('male', 'Male', (st.last.p07_sex || {})[st.entryAthlete] || '')}</select></label>
        ${fld('tkcal', 'Training energy this day (kcal, optional)', 'type="number" step="10" min="0" max="8000"', 'From the watch or a lab estimate. With body fat % it gives energy availability.')}
        ${fld('age', 'Age (years, for reference intakes, optional)', `type="number" step="1" min="10" max="100" value="${esc(String((st.last.p07_age || {})[st.entryAthlete] || ''))}"`)}</div>
      <div class="group-heading">FOODS EATEN THIS DAY</div>
      <div id="ent-foods" class="atlas-food-rows"></div>
      <div class="actions"><button type="button" class="secondary-button small-btn" id="ent-add-food">+ Add food</button></div>
      <p class="helper" id="ent-food-total"></p>
      <p class="helper">Type part of a food name (for example "rice cooked", "chicken breast roasted", "banana") and pick it from the list, then type the grams eaten. Atlas looks every food up in USDA FoodData Central and computes energy, carbohydrate, protein, fat, fibre, vitamins and minerals. Include drinks, oils and sauces. Body fat % from different methods is not compared. Not a diagnosis.</p>`;
    if (part === 'checkin') return `<div class="atlas-entry-grid">
        ${fld('email', 'Athlete\'s email', `type="email" required autocomplete="off" placeholder="name@example.com" value="${esc((st.last.checkin_email || {})[st.entryAthlete] || '')}"`)}
        <label class="field">Link valid for<select id="ent-days">${[3, 7, 14].map(d => opt(String(d), `${d} days`, '7')).join('')}</select></label></div>
      <p class="helper">The athlete gets a private link (it works once) to ${o.questions || 47} rating questions and ${o.open_questions || 5} written questions: mood right now (Brunel Mood Scale, BRUMS), stress over the past week (DASS-21 stress items), well-being over two weeks (WHO-5), motivation, mindset and workload (Atlas items, not a validated scale), and open questions on how they are managing the workload. About 8 minutes. The athlete never sees a score.</p>
      ${st.checkins?.mail?.mode === 'smtp' ? '' : '<p class="helper warning-text">Dev mode: no email provider is set up yet, so nothing is emailed. After you press Send, copy the link under Responses and send it to the athlete yourself.</p>'}`;
    if (part === 'event') return `<div class="atlas-entry-grid">
        <label class="field">Sport / activity (also picks the video analysis)<select id="ent-sport">${(o.sports || []).map(x => opt(x.id, x.label, (st.last.p11_sport || {})[st.entryAthlete] || 'running')).join('')}</select></label>
        ${fld('event', 'Event', `type="text" maxlength="60" required placeholder="e.g. 5000 m, 100 m freestyle, back squat" value="${esc((st.last.p11_event || {})[st.entryAthlete] || '')}"`)}
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}</div>
      <div class="atlas-entry-grid" id="ent-timed">
        ${fld('dist', 'Distance (m)', 'type="number" step="any" min="1"')}
        ${fld('time', 'Time (h:mm:ss, mm:ss or seconds)', 'type="text" placeholder="e.g. 17:45.3"')}</div>
      <div class="atlas-entry-grid" id="ent-lift" hidden>
        ${fld('kg', 'Weight lifted (kg)', 'type="number" step="0.5" min="0" max="600"')}
        ${fld('reps', 'Reps (optional)', 'type="number" step="1" min="1" max="50"')}</div>
      <label class="field">Video of the movement (optional)<input id="ent-video" type="file" accept="${VIDEO_ACCEPT}"><small class="secondary-text">Side view, camera still at hip height, whole body in frame (swimming: the arm above the water, at least 3 strokes).</small><small class="secondary-text" id="ent-video-what"></small></label>
      <p class="helper">Only the same sport and event are compared (a 5000 m with 5000 m runs, a back squat with back squats). The movement in the video is compared with the athlete's own baseline videos.</p>`;
    if (part === 'injury_eeg') return `${filePicker(part)}<div class="atlas-entry-grid">${fld('date', 'Recording date', `type="date" value="${today()}"`)}
        <label class="field">Condition<select id="ent-eyes">${opt('eyes_closed', 'Eyes closed, seated', 'eyes_closed')}${opt('eyes_open', 'Eyes open, seated', '')}</select></label></div>
      <p class="helper">2-5 minutes of resting EEG, same device and montage each time. Record baselines before the season. Atlas compares band power and the alpha peak with the athlete's own baselines; no EEG measure predicts injury, so this is a change check, not a risk score.</p>`;
    if (part === 'injury_screen') return `<div class="atlas-entry-grid">${fld('date', 'Date', `type="date" value="${today()}" required`)}
        ${(o.fields || []).map(x => fld(x.id, `${x.label} (${x.unit})`, `type="number" step="any" min="${x.min}" max="${x.max}"`)).join('')}
        ${fld('device', 'Device / set-up (optional)', 'type="text" maxlength="80" placeholder="e.g. NordBord, handheld dynamometer"')}
        ${fld('prev', 'Previous injury (optional)', 'type="text" maxlength="300" placeholder="e.g. right hamstring strain, March 2026"')}</div>
      <p class="helper">Type only the tests done today. Atlas works out the left-right differences, hip adduction : abduction ratio and hop symmetry, and compares each with the athlete's own baselines. Not an injury prediction.</p>`;
    if (part === 'morning_hr') return `${filePicker(part)}<label class="field">Position on waking<select id="ent-position">${(o.positions || []).map(x => opt(x, x, 'supine')).join('')}</select></label>
      <p class="helper">Nothing to type. Upload the RR-interval export (Polar Sensor Logger, Polar Flow, Elite HRV, Kubios, HRV Logger, or one interval per line) or a raw ECG CSV with a "# fs_hz:" line. Record 2-5 min lying still on waking, same strap and position every morning. Atlas skips the first minute, then computes resting heart rate, RMSSD and ln RMSSD; anything it cannot read is listed in the report. App summary screens and PDFs are not read: Atlas computes the values from the recording.</p>`;
    if (FILE_ONLY[part]) return `${filePicker(part)}<p class="helper">Nothing to type: Atlas reads the values, units, the lab's reference ranges and the draw date from the PDF when it is saved. Results it cannot read for sure are left out of the statistics and listed in the report. Use the same lab and the same time of day (morning, fasted) each time. Not a diagnosis.</p>`;
    if (part === 'soreness') return `<div class="atlas-entry-grid">
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}
        ${(o.items || []).map(i => rate10(i.id, i.label + (i.required ? '' : ' (optional)'), '0 not sore at all - 10 severely sore', i.required)).join('')}</div>
      <p class="helper">0-10 perceived soreness scale (Sikorski et al. 2013), higher = more sore. Ask every morning the same way, before training. Sharp or joint pain is an injury question, not soreness.</p>`;
    if (part === 'perceived_recovery') return `<div class="atlas-entry-grid">
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}
        ${rate10('prs', 'How recovered do you feel?', '0 very poorly recovered / extremely tired · 5 adequately recovered · 10 very well recovered / highly energetic')}</div>
      <p class="helper">Perceived Recovery Status scale (Laurent et al. 2011). Ask before the warm-up with the scale in front of the athlete.</p>`;
    if (part === 'sleep') return `<div class="atlas-entry-grid">
        ${fld('date', 'Morning of (date)', `type="date" value="${today()}" required`)}
        ${fld('bed', 'Bedtime', 'type="time" required')}
        ${fld('wake', 'Wake time', 'type="time" required')}
        ${fld('sleep', 'Hours asleep (h:mm, optional)', 'type="text" placeholder="7:30" pattern="[0-9:.]+"', 'From a wearable or the athlete\'s estimate. Needed for sleep efficiency.')}
        ${rate('quality', 'Sleep quality (optional)', '1 poor - 5 excellent').replace(' required', '')}</div>
      ${more(`<div class="atlas-entry-grid">
        ${fld('lat', 'Time to fall asleep (min)', 'type="number" step="1" min="0" max="240"')}
        ${fld('awk', 'Awakenings', 'type="number" step="1" min="0" max="50"')}
        <label class="field">Where slept<select id="ent-setting">${(o.settings || []).map(x => opt(x, x, 'home')).join('')}</select></label></div>`)}
      <p class="helper">Population guidance (7-9 h; efficiency 85 % or more) is shown in the report for context only. Atlas compares each night with this athlete's own nights and does not diagnose sleep problems.</p>`;
    if (part === 'wellness') return `<div class="atlas-entry-grid">
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}
        ${(o.items || []).map(i => rate(i.id, i.label, i.anchors)).join('')}</div>
      <p class="helper">Five 1-5 ratings (McLean et al. 2010), higher = better. Ask every morning the same way, before training.</p>`;
    if (part === 'strength') return `<div class="atlas-entry-grid">
        <label class="field">Exercise<select id="ent-exercise">${(o.exercises || []).map(x => opt(x.id, x.label, st.last.p04_exercise || 'back_squat')).join('')}<option value="other">Other…</option></select></label>
        ${fld('other', 'Other exercise name', 'type="text" maxlength="30" placeholder="e.g. landmine press" disabled')}
        ${fld('weight', 'Weight (kg)', 'type="number" step="0.5" min="0" max="600" required', 'Pull-ups, chin-ups and dips: the added weight.')}
        ${fld('reps', 'Reps (optional)', 'type="number" step="1" min="1" max="100"', 'With reps the report also estimates a 1RM.')}
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}</div>`;
    if (part === 'swim') return `<div class="atlas-entry-grid">
        <label class="field">Stroke<select id="ent-stroke">${(o.strokes || []).map(x => opt(x, x, 'freestyle')).join('')}</select></label>
        <label class="field">Pool<select id="ent-pool">${(o.pools || []).map(x => opt(x, x.replace('_', ' ').replace('m ', ' m '), '25m_pool')).join('')}</select></label>
        ${fld('distance', 'Distance (m)', 'type="number" step="1" min="10" max="10000" value="100" required')}
        ${fld('dur', 'Time (mm:ss or seconds)', 'type="text" placeholder="1:05.3" required pattern="[0-9:.]+"')}
        <label class="field">Video of the athlete swimming<input id="ent-video" type="file" accept="${VIDEO_ACCEPT}" required><small class="secondary-text">Side view above the water, camera still, at least 3 full strokes.</small></label>
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}</div>
      <p class="helper">Atlas measures the stroke rate from the video, then speed (distance / time) and distance per stroke cycle (speed / stroke rate). Swims are compared only with the same stroke, distance and pool.</p>`;
    if (part === 'sprint') return `<div class="atlas-entry-grid">
        ${fld('distance', 'Distance (m)', 'type="number" step="0.5" min="5" max="400" value="30" required')}
        ${fld('time', 'Time (s)', 'type="number" step="0.01" min="0.5" max="60" required')}
        <label class="field">Video of the athlete sprinting<input id="ent-video" type="file" accept="${VIDEO_ACCEPT}" required><small class="secondary-text">Side view, camera still, 60 frames/s or more (120-240 better).</small></label>
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}</div>
      ${more(`<div class="atlas-entry-grid">
        <label class="field">Start<select id="ent-start">${(o.starts || []).map(x => opt(x, x, 'standing')).join('')}</select></label>
        <label class="field">Timing<select id="ent-timing">${(o.timings || []).map(x => opt(x, x, 'gates')).join('')}</select></label>
        <label class="field">Clip shows<select id="ent-phase">${opt('max_velocity', 'maximal-velocity phase', 'max_velocity')}${opt('acceleration', 'acceleration phase', '')}</select></label>
        ${fld('offset', 'Time offset added (s)', 'type="number" step="0.01" min="0" max="1.5" value="0"', 'If the clock starts after the first movement.')}
        ${fld('bm', 'Body mass (kg)', 'type="number" step="0.1" min="30" max="200"')}
        ${fld('height', 'Height (m)', 'type="number" step="0.01" min="1.2" max="2.3"', 'Body mass and height add air resistance to the force values.')}
        ${fld('temp', 'Air temperature (°C)', 'type="number" step="0.5" min="-20" max="50"')}
        ${fld('wind', 'Wind (m/s, head wind negative)', 'type="number" step="0.1" min="-10" max="10" value="0"')}</div>
      <div class="group-heading">SPLIT TIMES (2 or more give the acceleration profile)</div><div id="ent-rows">${splitRow()}${splitRow()}</div>
      <button type="button" class="secondary-button small-btn" id="ent-add-row">+ Add split</button>`)}
      <p class="helper">Running economy (oxygen cost at a steady speed) does not apply to maximal sprints; the report shows speed, step and contact measures from the video instead.</p>`;
    return `<div class="atlas-entry-grid">
        ${fld('km', 'Distance (km)', 'type="number" step="0.01" min="0.1" max="300" required')}
        ${fld('dur', 'Time (h:mm:ss or mm:ss)', 'type="text" placeholder="45:00" required pattern="[0-9:]+"')}
        <label class="field">Video of the athlete running<input id="ent-video" type="file" accept="${VIDEO_ACCEPT}" required><small class="secondary-text">Side view, camera still at hip height; 50 frames/s or more for contact time.</small></label>
        ${fld('date', 'Date', `type="date" value="${today()}" required`)}</div>
      ${more(`<div class="atlas-entry-grid">
        <label class="field">Effort<select id="ent-effort">${(o.efforts || []).map(x => opt(x, x.replace('_', ' '), 'steady')).join('')}</select></label>
        <label class="field">Surface<select id="ent-surface">${(o.surfaces || []).map(x => opt(x, x, 'road')).join('')}</select></label>
        ${fld('vspeed', 'Speed while filmed (km/h)', 'type="number" step="0.1" min="3" max="40"', 'For step length; otherwise the run\'s average speed is used.')}
        ${fld('hr', 'Mean heart rate (bpm)', 'type="number" step="1" min="60" max="225"')}
        ${fld('elev', 'Elevation gain (m)', 'type="number" step="1" min="0" max="10000"')}
        ${fld('bm', 'Body mass (kg)', 'type="number" step="0.1" min="30" max="200"')}
        ${fld('vo2', 'Steady-state VO2 (ml/kg/min, gas analyser only)', 'type="number" step="0.1" min="10" max="90"', 'Only this gives true running economy.')}
        ${fld('rer', 'RER (gas analyser)', 'type="number" step="0.01" min="0.6" max="1.4"')}</div>`)}
      <p class="helper">True running economy needs oxygen uptake from a gas analyser. Without it the report says "Not measured" and uses labelled proxies (heart rate, video cadence and bounce).</p>`;
  }

  // ---- lab report PDFs (owner 2026-12-05 22:14Z: the coach only uploads the PDF; the server reads it)
  // Parts where the coach only uploads a file and Atlas reads it (owner 2026-12-05: lab PDFs, then the morning recording)
  const FILE_ONLY = {recovery_blood: {noun: 'lab report', label: 'Lab report PDF', accept: '.pdf,application/pdf'},
    lab_pdf: {noun: 'lab report', label: 'Lab report PDF', accept: '.pdf,application/pdf'},
    injury_eeg: {noun: 'EEG recording', label: 'Resting EEG file (EDF, BDF or FIF)', accept: '.edf,.bdf,.fif'},
    morning_hr: {noun: 'recording', label: 'Morning recording (RR intervals or ECG)', accept: '.csv,.txt,.tsv'}};
  const filePicker = part => `<label class="field">${FILE_ONLY[part].label}<input id="ent-file" type="file" accept="${FILE_ONLY[part].accept}" required></label>`;
  const dateInName = n => { const x = n.match(/(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})/); return x ? `${x[1]}-${x[2]}-${x[3]}` : null; };
  async function saveFileEntry(athleteId, m, part, role) {
    const status = $('atlas-entry-status'), f = $('ent-file').files[0];
    if (!f) { status.textContent = `Choose the ${FILE_ONLY[part].label.toLowerCase()}.`; status.className = 'import-status error'; return; }
    $('atlas-entry-save').disabled = true; status.textContent = 'Reading the file…'; status.className = 'import-status';
    let shelf = null;
    try {
      let d, protocol, label;
      if (part === 'injury_eeg') {
        d = val('date') || dateInName(f.name); protocol = `rest_${val('eyes') || 'eyes_closed'}`;
        label = `Resting EEG ${d || ''} (${(val('eyes') || 'eyes_closed').replace('_', ' ')})`;
      } else if (part === 'morning_hr') {      // the server reads the date from the file; the name gives the shelf a date early
        d = dateInName(f.name) || st.trialDate || null; protocol = `${val('position') || 'supine'}_waking`;   // else the athlete's trial date
        label = `Morning recording ${d || '(date not in the file name)'}`;
      } else {
        const fd0 = new FormData(); fd0.append('upload', f);
        const r = await api('/v3/labpdf/extract', {method: 'POST', body: fd0});      // only for the shelf's date and name
        d = r.draw_date && !r.draw_date.ambiguous ? r.draw_date.iso : (st.trialDate || null);
        protocol = ((m.adapter.settings || []).find(x => x.id === 'protocol') || {}).default || 'lab_report';
        label = `Lab report ${d || '(draw date not read)'}`;
      }
      shelf = await post('/v3/shelves', {athlete_id: athleteId, pipeline_id: st.pipeline.id, module_id: m.id, role, protocol, label, measurement_date: d});
      const fd = new FormData(); fd.append('uploads', f);
      await api(`/v3/shelves/${shelf.id}/files`, {method: 'POST', body: fd});
      $('atlas-entry-dialog').close(); notify(`Saved: ${label} (${role}).`, 'success');
      if (role === 'testing') await autoProcess(athleteId, m, label, protocol).catch(e => notify(`Saved, but processing did not start: ${e.message}`, 'error'));
    } catch (e) {
      if (shelf) await api('/v3/shelves/' + shelf.id, {method: 'DELETE'}).catch(() => null);
      status.textContent = e.message; status.className = 'import-status error'; $('atlas-entry-save').disabled = false;
    }
    await loadDirectory();
  }
  const val = id => { const el = $('ent-' + id); return el && el.value !== '' ? el.value : null; };
  const numv = id => val(id) === null ? null : +val(id);
  function seconds(s) {
    if (!s) return null;
    const p = s.split(':').map(Number);
    if (p.some(x => !Number.isFinite(x))) return null;
    return p.reduce((acc, x) => acc * 60 + x, 0);
  }
  function rows() {
    return [...document.querySelectorAll('#ent-rows [data-row]')].map(r => Object.fromEntries([...r.querySelectorAll('input')].map(i => [i.dataset.k, i.value === '' ? null : +i.value])))
      .filter(r => Object.values(r).some(v => v !== null));
  }
  function buildEntry(part, m) {
    const date = val('date');
    if (part === 'strength') {
      let ex = val('exercise');
      if (ex === 'other') { const name = (val('other') || '').trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, ''); if (!name) throw new Error('Name the exercise.'); ex = 'other_' + name.slice(0, 33); }
      const label = ex.startsWith('other_') ? ex.slice(6).replaceAll('_', ' ') : (m.adapter.entry_options.exercises.find(x => x.id === ex) || {}).label;
      remember({p04_exercise: ex.startsWith('other_') ? st.last.p04_exercise : ex});
      if (numv('weight') === null) throw new Error('Type the weight.');
      return {entry: {date, exercise: ex, weight_kg: numv('weight'), reps: numv('reps')}, protocol: ex, label: `${label} ${numv('weight')} kg ${date}`};
    }
    if (part === 'event') {
      const sport = val('sport'), kind = (m.adapter.entry_options.sports.find(x => x.id === sport) || {}).kind, ev = (val('event') || '').trim();
      if (!ev) throw new Error('Name the event.');
      remember({p11_sport: {...(st.last.p11_sport || {}), [st.entryAthlete]: sport}, p11_event: {...(st.last.p11_event || {}), [st.entryAthlete]: ev}});
      const protocol = `${sport}_${ev.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 40)}`;
      if (kind === 'lift') {
        if (numv('kg') === null) throw new Error('Type the weight lifted.');
        return {entry: {date, sport, event: ev, weight_kg: numv('kg'), reps: numv('reps')}, protocol, label: `${ev} ${numv('kg')} kg${numv('reps') ? ' x ' + numv('reps') : ''} ${date}`};
      }
      const tx = val('time'), secs = tx === null ? null : (tx.includes(':') ? seconds(tx) : +tx);
      if (!(secs > 0)) throw new Error('Type the time (h:mm:ss, mm:ss or seconds).');
      return {entry: {date, sport, event: ev, distance_m: numv('dist'), time_s: secs}, protocol, label: `${ev} ${tx} ${date}`};
    }
    if (part === 'injury_screen') {
      const vals = Object.fromEntries((m.adapter.entry_options.fields || []).map(x => [x.id, numv(x.id)]));
      if (Object.values(vals).every(x => x === null)) throw new Error('Type at least one test result.');
      return {entry: {date, ...vals, device: val('device') || '', previous_injury: val('prev') || ''}, protocol: 'screen_standard',
              label: `Screening ${date} · ${Object.values(vals).filter(x => x !== null).length} test value(s)`};
    }
    if (part === 'conditions') {
      const pb = document.querySelector('[data-place="place"]'), setting = val('setting') || 'outdoor';
      if ($('ent-place').value.trim() && !pb.dataset.pid) throw new Error('Pick the place from the list.');
      const w = {temp_c: numv('temp'), rh_pct: numv('rh'), wind_ms: numv('wind'), precip_mm: numv('rain'), cloud_pct: numv('cloud')};
      w.session_time = val('sesstime') || null;
      if (st.wx) Object.assign(w, {source: st.wx.source, kind: st.wx.kind, forecast_time: st.wx.forecast_time, fetched_at: st.wx.fetched_at, station: st.wx.station || null});
      let flight = null;
      if (!$('ent-flight').hidden) {
        const f = document.querySelector('[data-place="from"]'), t = document.querySelector('[data-place="to"]');
        if (!f.dataset.pid || !t.dataset.pid) throw new Error('Pick the start and end city of the flight from the lists.');
        if (!val('dep') || !val('arr')) throw new Error('Enter the local departure and arrival times.');
        flight = {from_id: f.dataset.pid, to_id: t.dataset.pid, depart_local: val('dep'), arrive_local: val('arr')};
      }
      if (w.temp_c === null && !flight && numv('jl') === null) throw new Error('Source or type the weather, or add a flight.');
      if (pb.dataset.pid) remember({p08_place: {...(st.last.p08_place || {}), [st.entryAthlete]: {id: pb.dataset.pid, label: pb.dataset.label}}});
      const where = pb.dataset.label ? pb.dataset.label.split(',')[0] : '';
      return {entry: {date, setting, place_id: pb.dataset.pid || null, place: pb.dataset.label || '', weather: w, flight, jet_lag_rating: numv('jl')},
              protocol: `conditions_${setting}`,
              label: `${where || 'Conditions'} ${date}${w.temp_c !== null ? ` · ${w.temp_c} °C ${w.rh_pct ?? '?'} %` : ''}${flight ? ' · flight' : ''}`};
    }
    if (part === 'intake') {
      const items = [...document.querySelectorAll('#ent-foods [data-food-row]')].map(r => ({fdc_id: r.dataset.fdc || '', name: r.querySelector('[data-k=name]').value.trim(), grams: r.querySelector('[data-k=grams]').value === '' ? null : +r.querySelector('[data-k=grams]').value}))
        .filter(x => x.name || x.grams !== null);
      if (!items.length) throw new Error('Add at least one food with its grams.');
      const bad = items.find(x => !x.fdc_id); if (bad) throw new Error(`Pick "${bad.name || 'the food'}" from the list so Atlas knows which food it is.`);
      const noG = items.find(x => !(x.grams > 0)); if (noG) throw new Error(`Type the grams for ${noG.name}.`);
      if (numv('bm') === null) throw new Error('Type the body weight.');
      if (numv('bf') !== null && !val('bfm')) throw new Error('Say how body fat % was measured.');
      const dt = val('daytype') || 'training';
      remember({p07_age: {...(st.last.p07_age || {}), [st.entryAthlete]: val('age') || ''}, p07_sex: {...(st.last.p07_sex || {}), [st.entryAthlete]: val('sex') || ''}, p07_bfm: {...(st.last.p07_bfm || {}), [st.entryAthlete]: val('bfm') || ''}});
      const kcal = Math.round(foodTotal().kcal);
      return {entry: {date, body_mass_kg: numv('bm'), body_fat_pct: numv('bf'), body_fat_method: val('bfm'), sex: val('sex'), age: numv('age'), training_kcal: numv('tkcal'), day_type: dt, foods: items},
              protocol: `day_${dt}`, label: `${dt[0].toUpperCase() + dt.slice(1)} day ${date} · ${numv('bm')} kg · ${kcal} kcal`};
    }
    if (part === 'sleep') {
      const sl = val('sleep'), h = sl === null ? null : (sl.includes(':') ? seconds(sl) / 60 : +sl);
      if (sl !== null && !(h > 0)) throw new Error('Type hours asleep as h:mm (7:30) or hours (7.5).');
      const setting = val('setting') || 'home';
      return {entry: {date, bedtime: val('bed'), wake_time: val('wake'), sleep_h: h === null ? null : Math.round(h * 100) / 100,
                      latency_min: numv('lat'), awakenings: numv('awk'), quality: numv('quality'), setting},
              protocol: `night_${setting}`, label: `Night to ${date}${h ? ` · ${Math.round(h * 10) / 10} h asleep` : ''}`};
    }
    if (part === 'wellness') {
      const items = Object.fromEntries((m.adapter.entry_options.items || []).map(i => [i.id, numv(i.id)]));
      if (Object.values(items).some(x => x === null)) throw new Error('Rate all five items.');
      const total = Object.values(items).reduce((a, b) => a + b, 0);
      return {entry: {date, ...items}, protocol: 'mclean_5item', label: `Wellness ${date} · ${total}/25`};
    }
    if (part === 'soreness') {
      const items = Object.fromEntries((m.adapter.entry_options.items || []).map(i => [i.id, numv(i.id)]));
      if (items.overall === null) throw new Error('Rate overall muscle soreness (0-10).');
      return {entry: {date, ...items}, protocol: 'pss_0_10', label: `Soreness ${date} · ${items.overall}/10`};
    }
    if (part === 'perceived_recovery') {
      if (numv('prs') === null) throw new Error('Rate how recovered the athlete feels (0-10).');
      return {entry: {date, prs: numv('prs')}, protocol: 'prs_0_10', label: `Perceived recovery ${date} · ${numv('prs')}/10`};
    }
    if (part === 'swim') {
      if (!$('ent-video')?.files?.[0]) throw new Error('Add the video of the athlete swimming.');
      const t = seconds(val('dur'));   // 1:05.3 or 65.3
      if (!(t > 0)) throw new Error('Enter the time as mm:ss (1:05.3) or seconds (65.3).');
      const d = numv('distance'), stroke = val('stroke'), pool = val('pool');
      return {entry: {date, stroke, pool, distance_m: d, time_s: Math.round(t * 100) / 100},
              protocol: `${stroke}_${d}m_${pool}`, label: `${d} m ${stroke} ${date}`};
    }
    if (!$('ent-video')?.files?.[0]) throw new Error('Add the video of the athlete running.');
    if (part === 'sprint') {
      const d = numv('distance'), start = val('start'), timing = val('timing');
      return {entry: {date, distance_m: d, time_s: numv('time'), start, timing, time_offset_s: numv('offset') || 0, body_mass_kg: numv('bm'),
                      height_m: numv('height'), temperature_c: numv('temp'), wind_m_s: numv('wind') || 0, video_phase: val('phase'), splits: rows()},
              protocol: `${d}m_${start}_${timing}`, label: `${d} m sprint ${date}`};
    }
    const km = numv('km'), dur = seconds(val('dur')), effort = val('effort'), surface = val('surface');
    if (!dur) throw new Error('Enter the time as h:mm:ss or mm:ss.');
    return {entry: {date, distance_m: km === null ? null : Math.round(km * 1000), duration_s: dur, avg_hr_bpm: numv('hr'), effort, surface,
                    elevation_gain_m: numv('elev'), body_mass_kg: numv('bm'), steady_vo2_ml_kg_min: numv('vo2'), rer: numv('rer'), video_speed_kmh: numv('vspeed')},
            protocol: `${effort}_run_${surface}`, label: `${km} km ${effort.replace('_', ' ')} run ${date}`};
  }
  // Wiring of the entry form widgets; shared by the entry dialog and the guided intake chat.
  function wireEntry(part, m) {
    const ex = $('ent-exercise'); if (ex) ex.addEventListener('change', () => { $('ent-other').disabled = ex.value !== 'other'; });
    if (part === 'intake') wireFoods();
    if (part === 'conditions') { st.wx = null; wirePlaces(); }
    if (part === 'event') {
      const kinds = Object.fromEntries((m.adapter.entry_options.sports || []).map(x => [x.id, x.kind]));
      const what = Object.fromEntries((m.adapter.entry_options.sports || []).map(x => [x.id, x.video || '']));
      const sync = () => { const lift = kinds[$('ent-sport').value] === 'lift'; $('ent-lift').hidden = !lift; $('ent-timed').hidden = lift; $('ent-video-what').textContent = what[$('ent-sport').value] || ''; };
      $('ent-sport').addEventListener('change', sync); sync();
    }
    $('ent-add-row')?.addEventListener('click', () => { const n = document.querySelectorAll('#ent-rows [data-row]').length + 1; $('ent-rows').insertAdjacentHTML('beforeend', splitRow()); });
  }
  function openEntry(athleteId, mid, role) {
    const m = modById(mid), part = m.adapter.entry_form;
    $('atlas-entry-context').textContent = `${st.pipeline.id} · ${m.name.toUpperCase()} · ${role.toUpperCase()}`;
    st.entryAthlete = athleteId;
    $('atlas-entry-title').textContent = part === 'checkin' ? `Send ${role} check-in` : FILE_ONLY[part] ? `Upload ${role} ${FILE_ONLY[part].noun}: ${m.name}` : `Enter ${role} session: ${m.name}`;
    $('atlas-entry-body').innerHTML = entryForm(part, m);
    $('atlas-entry-status').textContent = ''; $('atlas-entry-status').className = 'import-status';
    $('atlas-entry-save').disabled = false; $('atlas-entry-save').textContent = part === 'checkin' ? 'Send' : FILE_ONLY[part] ? 'Upload and read' : 'Save session';
    $('atlas-entry-save').hidden = false; $('atlas-entry-cancel').textContent = 'Cancel';
    wireEntry(part, m);
    const dlg = $('atlas-entry-dialog'), close = () => dlg.close();
    $('atlas-entry-close').onclick = close; $('atlas-entry-cancel').onclick = close;
    $('atlas-entry-form').onsubmit = e => { e.preventDefault(); part === 'checkin' ? sendCheckin(athleteId, role) : FILE_ONLY[part] ? saveFileEntry(athleteId, m, part, role) : saveEntry(athleteId, m, part, role); };
    dlg.showModal();
  }
  async function saveEntry(athleteId, m, part, role) {
    const status = $('atlas-entry-status');
    let built;
    try { built = buildEntry(part, m); } catch (e) { status.textContent = e.message; status.className = 'import-status error'; return; }
    $('atlas-entry-save').disabled = true; status.textContent = 'Saving and checking…'; status.className = 'import-status';
    let shelf = null;
    try {
      shelf = await post('/v3/shelves', {athlete_id: athleteId, pipeline_id: st.pipeline.id, module_id: m.id, role, protocol: built.protocol.slice(0, 40), label: built.label.slice(0, 120), measurement_date: built.entry.date});
      const fd = new FormData();
      const stamp = (built.entry.date || today()).replaceAll('-', '');
      fd.append('uploads', new File([JSON.stringify({atlas_entry: `${st.pipeline.id.toLowerCase()}.${part}/1`, ...built.entry}, null, 1)], `${part}_entry_${stamp}.json`, {type: 'application/json'}));
      const vid = $('ent-video')?.files?.[0]; if (vid) fd.append('uploads', vid);
      await api(`/v3/shelves/${shelf.id}/files`, {method: 'POST', body: fd});
      $('atlas-entry-dialog').close(); notify(`Saved: ${built.label} (${role}, compared with ${built.protocol}).`, 'success');
      st.lastSavedShelf = shelf.id;
      if (role === 'testing') await autoProcess(athleteId, m, built.label, built.protocol.slice(0, 40)).catch(e => notify(`Saved, but processing did not start: ${e.message}`, 'error'));
    } catch (e) {
      if (shelf) await api('/v3/shelves/' + shelf.id, {method: 'DELETE'}).catch(() => null);   // no empty shelf left behind
      status.textContent = e.message; status.className = 'import-status error'; $('atlas-entry-save').disabled = false;
    }
    await loadDirectory();
  }

  // ------------------------------------------------------------------ from an app or a file (owner 2026-12-08)
  // One window per pipeline (a part picker at the top), opened from every part and from the guided intake chat.
  // Route 1, sign in and allow: the athlete signs in on the provider's own page in a popup (OAuth); the window lists
  // the sessions and the coach files them. Route 2, open the app and bring the file: "Open <app>" opens the real site
  // in a new window (sites refuse to be framed); the export is dropped in the + box and filed like any upload.
  // Route 3, for typed parts: open the app next to the form and read the values. The Atlas never sees a password.
  const EEG_ACCEPT = '.edf,.bdf,.set,.fdt,.vhdr,.eeg,.vmrk,.fif';
  const VIDEO_RE = /\.(mp4|mov|avi|m4v|webm)$/i;
  const cx = {sec: 0, wear: null, table: null, export: null, drop: null, incoming: [], inbox: [], aid: null, pid: null, mid: null, p: null, kind: null, providers: [], accounts: [], routes: null, view: null, items: null, poll: null, filed: 0, intake: false, onClose: null};
  const cxMod = () => cx.p.modules.find(x => x.id === cx.mid);
  const cxParts = () => cx.p.modules.filter(x => ['implemented', 'existing'].includes(x.status) && x.id !== 'ai_analysis');
  function cStatus(msg, type) { const el = $('atlas-connect-status'); el.textContent = msg || ''; el.className = 'import-status' + (type ? ' ' + type : ''); }
  function openConnectors(aid, mid, pid = st.pipeline?.id, opts = {}) {
    const p = st.pipelines.find(x => x.id === pid);
    if (!p) { notify('Unknown pipeline.', 'error'); return Promise.resolve(0); }
    clearInterval(cx.poll);
    Object.assign(cx, {aid, pid, mid, p, view: null, items: null, poll: null, filed: 0, intake: !!opts.intake, export: null});
    const ath = findAthlete(aid);
    $('atlas-connect-context').textContent = `${p.id} ${p.name.toUpperCase()}${ath ? ' · ' + ath.name.toUpperCase() : ''}`;
    $('atlas-connect-title').textContent = 'From an app or file';
    const dlg = $('atlas-connect-dialog');
    $('atlas-connect-close').onclick = () => dlg.close();
    cStatus('');
    return new Promise(resolve => {
      dlg.onclose = () => { clearInterval(cx.poll); cx.poll = null; const n = cx.filed; cx.onClose = null; resolve(n); };
      safe(async () => { await loadConnectors(); if (!dlg.open) dlg.showModal(); });
    });
  }
  function findAthlete(aid) {
    for (const t of st.directory?.teams || []) for (const a of t.athletes || []) if (a.id === aid) return a;
    return null;
  }
  async function loadConnectors() {
    const [p, a, r, w, dv, rg] = await Promise.all([api('/v3/connectors'), api(`/v3/connectors/athletes/${cx.aid}`), api(`/v3/connectors/parts/${cx.pid}/${cx.mid}`),
      ...[`/v3/connectors/athletes/${cx.aid}/wearables`, '/v3/connectors/devices', '/v3/connectors/registry'].map(u => api(u).catch(() => null))]);
    cx.wear = w; if (dv && rg) p.devices = {...dv, connectors: rg.connectors};
    cx.routes = r; cx.kind = r.signin[0]?.kind || r.export_kind || null;
    const ids = new Set(r.signin.map(x => x.provider));
    cx.providers = p.providers.filter(x => ids.has(x.id)); cx.accounts = a.accounts; cx.meta = p;
    await loadDrop();
    renderConnectors();
  }
  const KIND_WORD = {sleep: 'nights of sleep', activity: 'timed sessions', weight: 'weigh-ins'};
  const openBtn = e => e.url ? `<button type="button" class="secondary-button small-btn" data-cx-open="${esc(e.url)}" title="Opens ${esc(e.name)} in a new window. Sign in there; the Atlas never sees the password.">Open ${esc(e.name)} ↗</button>` : `<span class="helper">${esc(e.name)}</span>`;
  function signinHTML() {
    const acc = Object.fromEntries(cx.accounts.map(a => [a.provider, a]));
    const rows = cx.providers.map(p => {
      const a = acc[p.id], on = a && a.status === 'connected';
      const state = on ? `<span class="status ready">connected${a.demo ? ' (SYNTHETIC)' : ''}</span>` : a ? `<span class="status warn">${esc(a.status)}</span>` : '<span class="status">not connected</span>';
      const note = [p.history_note, p.terms_note].filter(Boolean).map(t => `<p class="helper">${esc(t)}</p>`).join('');
      const err = a && a.last_error ? `<p class="helper atlas-connect-err">${esc(a.last_error)}</p>` : '';
      const actions = !p.configured
        ? `<p class="helper">Not set up yet: FloLabs needs a ${esc(p.name)} developer app (${esc(p.env.join(', '))}). <a href="${esc(p.register_url)}" target="_blank" rel="noopener">Register</a></p>`
        : on
          ? `<div class="actions"><button type="button" class="primary-button small-btn" data-cx-show="${esc(p.id)}">Show ${esc(KIND_WORD[cx.kind])}</button><button type="button" class="secondary-button small-btn" data-cx-off="${esc(p.id)}">Disconnect</button></div>`
          : `<details class="atlas-connect-consent"><summary>Connect ${esc(p.name)}</summary>
              <ul>${p.consent.map(l => `<li>${esc(l)}</li>`).join('')}</ul>
              <label class="check"><input type="checkbox" data-cx-ok="${esc(p.id)}"> The athlete is here, has read this and agrees.</label>
              <div class="actions"><button type="button" class="primary-button small-btn" data-cx-start="${esc(p.id)}">Athlete signs in to ${esc(p.name)}</button></div>
              <p class="helper">Not with you? Send them a link instead (it works once):</p>
              <div class="actions"><input type="email" class="atlas-connect-email" data-cx-email="${esc(p.id)}" placeholder="athlete@email (optional)" maxlength="254"><button type="button" class="secondary-button small-btn" data-cx-invite="${esc(p.id)}">Make link</button></div>
            </details>`;
      return `<div class="atlas-connect-row"><div class="atlas-connect-head"><strong>${esc(p.name)}</strong> ${state}</div>${err}${actions}${on ? note : ''}</div>`;
    }).join('');
    return `${H('SIGN IN AND ALLOW')}<p class="helper">The athlete signs in on the app's own page and presses Allow. Then pick the sessions to file.</p>${rows}${cx.view && cx.view !== 'export' ? itemsHTML() : ''}`;
  }
  function fileHTML() {
    const m = cxMod(), r = cx.routes;
    const tpl = (m.inputs || []).find(i => i.status === 'supported' && i.template_url);
    const fit = e => e.fit === 'native' ? '<span class="atlas-part-tag atlas-implemented">read as it comes</span>' : `<span class="atlas-part-tag atlas-fixture">save with the template columns</span>`;
    const apps = r.file.map(e => `<div class="atlas-connect-app"><div>${openBtn(e)} ${fit(e)}</div><p class="helper">Download ${esc(e.export)}.</p></div>`).join('');
    const notes = [...new Set(r.file.map(e => e.note).filter(Boolean))].map(n => `<p class="helper">${esc(n)}</p>`).join('');
    const accept = cx.pid === 'P02' ? EEG_ACCEPT : m.id === 'hrv' ? HRV_ACCEPT : (m.adapter?.accept || '');
    return `${H('OPEN THE APP AND BRING THE FILE')}
      <p class="helper">Open the app, sign in there and download the export, then add it here.${tpl && r.file.some(e => e.fit === 'template') ? ` <a href="${esc(tpl.template_url)}" download>CSV template</a>` : ''}</p>
      <div class="atlas-connect-apps">${apps}</div>${notes}
      <div class="atlas-connect-drop" id="cx-drop">
        <label class="field">File as<select id="cx-file-role"><option value="baseline">Baseline (2 or more)</option><option value="testing">Testing (exactly 1)</option></select></label>
        <label class="intake-plus" title="Add the exported file(s)"><input type="file" id="cx-file" multiple accept="${esc(accept)}"><span class="intake-plus-btn" aria-hidden="true">+</span><span>Add the exported file(s), or drop them here</span></label>
      </div>`;
  }
  function lookHTML() {
    const m = cxMod(), r = cx.routes, ef = m.adapter?.entry_form;
    const apps = r.look.map(e => `<div class="atlas-connect-app"><div>${openBtn(e)}</div><p class="helper">Read ${esc(e.what)}.</p></div>`).join('');
    const type = cx.intake ? '<p class="helper">Then close this window and type the values in the chat.</p>'
      : ef ? `<div class="actions">${['baseline', 'testing'].map(role => `<button type="button" class="secondary-button small-btn" data-cx-type="${role}">Type the ${role} session</button>`).join('')}</div>` : '';
    return `${H('OPEN THE APP AND READ THE VALUES')}<p class="helper">This part is typed in. Open the app next to the Atlas and copy the values across.</p><div class="atlas-connect-apps">${apps}</div>${type}`;
  }
  const H = t => `<div class="group-heading">${++cx.sec} · ${t}</div>`;
  const KIND_PLURAL = {sleep: 'nights', activity: 'sessions', weight: 'weigh-ins', hrv: 'HRV / resting-HR days (listed only: the Atlas computes HRV from a recording)'};
  function exportHTML() {
    const r = cx.routes, e = cx.export;
    const apps = r.export.map(x => `<div class="atlas-connect-app"><div>${openBtn(x)}</div><p class="helper">${esc(x.how)}</p></div>`).join('');
    const sum = e ? `<div class="atlas-connect-row"><strong>${esc(e.synthetic ? 'SYNTHETIC ' : '')}${esc(e.source_name)}</strong> <span class="helper">${esc(e.from || '')} to ${esc(e.to || '')}</span>
        <p class="helper">${Object.entries(e.counts).map(([k, n]) => `${n} ${KIND_PLURAL[k] || k}`).join(' · ')}</p>${(e.notes || []).map(n => `<p class="helper atlas-connect-err">${esc(n)}</p>`).join('')}</div>` : '';
    return `${H('DROP THE WHOLE-ACCOUNT EXPORT (NO SIGN-IN, NO APPROVAL)')}
      <p class="helper">The athlete downloads their own export for free; drop it here. The list of sessions waits 24 hours for you; the original file is kept encrypted until the athlete deletes it on their page.</p>
      <details class="atlas-connect-planned"><summary>Where to get the export</summary><div class="atlas-connect-apps">${apps}</div></details>
      <div class="atlas-connect-drop" id="cx-exp-drop"><label class="intake-plus" title="Add the export"><input type="file" id="cx-exp-file" accept=".zip,.xml,.fit,.gz,.tcx,.gpx,.json,.csv"><span class="intake-plus-btn" aria-hidden="true">+</span><span>Add the export (.zip, export.xml, .fit, .fit.gz, .csv), or drop it here</span></label></div>
      ${cx.export?.via === 'athlete' ? '' : sum}${cx.view === 'export' && cx.export?.via !== 'athlete' ? itemsHTML() : ''}`;
  }
  // The athlete's own drop page (owner 2026-12-08): a personal link; what they send waits here, in the Incoming tray.
  async function loadDrop() {
    const [d, i] = await Promise.all([api(`/v3/connectors/droplinks/${cx.aid}`), api(`/v3/connectors/athletes/${cx.aid}/inbox?pipeline_id=${cx.pid}&module_id=${cx.mid}`)]);
    cx.drop = d; cx.incoming = i.exports; cx.inbox = i.files; cx.trials = i.trials;
  }
  const atTime = t => (t || '').slice(0, 16).replace('T', ' ');
  const SHORT = {sleep: ['night', 'nights'], activity: ['session', 'sessions'], weight: ['weigh-in', 'weigh-ins'], hrv: ['HRV / resting-HR day', 'HRV / resting-HR days']};
  function dropHTML() {
    const d = cx.drop || {}, lim = d.limits || {};
    const rows = (cx.incoming || []).map(x => {
      const what = Object.entries(x.counts).map(([k, n]) => `${n} ${(SHORT[k] || [k, k])[n === 1 ? 0 : 1]}${x.fits[k] ? ` → ${x.fits[k]}` : ''}`).join(' · ') || 'nothing usable';
      const open = cx.export?.export_id === x.export_id && cx.view === 'export';
      return `<div class="atlas-connect-row${open ? ' atlas-connect-open' : ''}"><div class="atlas-connect-head"><strong>${esc(x.synthetic ? 'SYNTHETIC ' : '')}${esc(x.source_name)}</strong>
        <span class="helper">${esc(x.filename || '')} · received ${esc(atTime(x.received_at))} · ${esc(x.from || '')} to ${esc(x.to || '')}</span>
        ${x.ai_allowed ? '' : '<span class="status warn">no AI</span>'}${x.filed ? `<span class="status ready">${x.filed} filed</span>` : '<span class="status">new</span>'}</div>
        <p class="helper">${esc(what)}</p>
        <div class="actions"><button type="button" class="primary-button small-btn" data-cx-incoming="${esc(x.export_id)}">Show its ${esc(KIND_WORD[cx.kind] || 'sessions')}</button>
        <button type="button" class="secondary-button small-btn" data-cx-incoming-del="${esc(x.export_id)}">Remove</button></div></div>`;
    }).join('');
    const link = d.link
      ? `<div class="actions"><input class="atlas-connect-email" id="cx-drop-link" readonly value="${esc(d.link)}" aria-label="The athlete's link"><button type="button" class="secondary-button small-btn" data-cx-drop="copy">Copy</button></div>
         <p class="helper">Made ${esc(atTime(d.created_at))}${d.last_used_at ? ` · last file ${esc(atTime(d.last_used_at))}` : ' · nothing sent yet'}. Anyone with the link can send files; nobody can read anything through it.</p>
         <div class="actions"><input type="email" class="atlas-connect-email" id="cx-drop-email" placeholder="athlete@email" maxlength="254" value="${esc(d.email || '')}"><button type="button" class="secondary-button small-btn" data-cx-drop="new">New link${d.email ? ' and email it' : ''}</button><button type="button" class="secondary-button small-btn" data-cx-drop="off">Switch off</button></div>`
      : `<div class="actions"><input type="email" class="atlas-connect-email" id="cx-drop-email" placeholder="athlete@email (optional)" maxlength="254"><button type="button" class="primary-button small-btn" data-cx-drop="new">Make the athlete's link</button></div>`;
    const kb = n => n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
    const files = (cx.trials || []).map(t => `<div class="atlas-connect-row"><div class="atlas-connect-head"><strong>${esc(trialName(t))}</strong>
        <span class="helper">${esc(t.files.map(f => f.filename).join(', '))} · ${esc(kb(t.files.reduce((a, f) => a + (f.size || 0), 0)))} · received ${esc(atTime(t.received_at))}</span>
        ${t.imported_at ? `<span class="status ready">imported as ${esc(t.imported_role)}</span>` : '<span class="status">new</span>'}</div>
        <div class="actions">${isFormTrial(t) && t.imported_at ? '' : `<button type="button" class="${t.role !== 'testing' ? 'primary-button' : 'secondary-button'} small-btn" data-cx-inbox="${esc(t.trial_id)}" data-role="baseline">Import as baseline</button>
        <button type="button" class="${t.role === 'testing' ? 'primary-button' : 'secondary-button'} small-btn" data-cx-inbox="${esc(t.trial_id)}" data-role="testing">Import as the test</button>`}
        <button type="button" class="secondary-button small-btn" data-cx-inbox-del="${esc(t.files[0].id)}">Remove</button></div></div>`).join('');
    const n = (cx.trials || []).length + (cx.incoming || []).length;
    return `${H(`IMPORT ATHLETE DATA (${n})`)}
      <p class="helper">The athlete has a folder with one shelf per pipeline: each data type, where to get it, and a + to add the file. What they put on the <strong>${esc(cx.pid)} ${esc(cxMod().name)}</strong> shelf waits here for ${esc(lim.kept_days || 30)} days; import it as a baseline or the test. Up to ${esc(lim.max_files || 5)} files, ${esc(lim.max_mb || 2048)} MB per send.</p>
      ${files}${rows}${n ? '' : '<p class="helper">Nothing from the athlete for this part yet.</p>'}
      <details class="atlas-connect-planned" ${d.link ? '' : 'open'}><summary>The athlete's folder link</summary>${link}</details>`;
  }
  async function dropAction(what) {
    if (what === 'copy') { const v = $('cx-drop-link').value; await navigator.clipboard?.writeText(v).catch(() => null); return cStatus('Link copied.', 'success'); }
    if (what === 'off') {
      if (!confirm('Switch off this link? The athlete can no longer send files with it. What they already sent stays.')) return;
      await api(`/v3/connectors/droplinks/${cx.aid}`, {method: 'DELETE'}); cStatus('Link switched off.', 'success');
    } else {
      if (cx.drop?.link && !confirm('Make a new link? The current one stops working.')) return;
      const email = $('cx-drop-email')?.value.trim() || null;
      const r = await post(`/v3/connectors/droplinks/${cx.aid}`, {email, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'});
      if (r.delivery?.sent) cStatus(`Link emailed to ${email}.`, 'success');
      else { await navigator.clipboard?.writeText(r.link).catch(() => null); cStatus(`Link copied${email ? ' (no email provider is set up, so send it yourself)' : ''}: ${r.link}`, 'success'); }
    }
    await loadDrop(); renderConnectors();
  }
  async function cxExport(f) {
    cStatus(`Reading ${f.name}… a large Apple Health export can take a minute or two.`);
    const fd = new FormData(); fd.append('upload', f); fd.append('tz', Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
    try {
      cx.export = await api(`/v3/connectors/athletes/${cx.aid}/exports`, {method: 'POST', body: fd});
      cStatus(`Read the ${cx.export.source_name}. Tick the ${KIND_WORD[cx.kind]} to file.`, 'success');
      await showItems('export');
    } catch (e) { cStatus(e.message, 'error'); }
  }
  function plannedHTML() {
    const r = cx.routes;
    return `<details class="atlas-connect-planned"><summary>Not connected yet (${r.planned.length})</summary><ul>${r.planned.map(e => `<li><strong>${esc(e.name)}</strong>: ${esc(e.why)}</li>`).join('')}</ul></details>`;
  }
  function renderConnectors() {
    const r = cx.routes, m = cxMod();
    const demo = cx.meta.demo ? '<p class="banner atlas-connect-demo">Demo mode: every signed-in account here is SYNTHETIC. No real app is contacted.</p>' : '';
    const picker = `<label class="field">Part<select id="cx-part">${cxParts().map(x => `<option value="${esc(x.id)}" ${x.id === cx.mid ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>`;
    cx.sec = 0;
    const none = !r.signin.length && !r.export?.length && !r.file.length && !r.look.length ? `<p class="helper">${esc(m.name)} has no app or file route yet${m.adapter?.entry_form ? '; use its own form' : ''}.</p>` : '';
    $('atlas-connect-body').innerHTML = demo + picker
      + `<p class="helper">Whatever you bring in lands in <strong>${esc(cx.pid)} ${esc(m.name)}</strong> and is filed as a baseline or the testing session, exactly like a typed or uploaded one. The athlete's password never reaches the Atlas.</p>`
      + (['file', 'export', 'mixed'].includes(r.athlete_mode) ? dropHTML() + (cx.view === 'export' && cx.export?.via === 'athlete' ? itemsHTML() : '') : '') + (r.signin.length ? signinHTML() : '') + (r.export?.length ? exportHTML() : '') + (r.file.length ? fileHTML() : '') + (r.look.length ? lookHTML() : '') + none + (r.planned.length ? plannedHTML() : '') + wearablesHTML();
  }
  // The 72 wearables of the matrix, with the stage of each one as the server gives it, and what arrived for this athlete.
  function wearablesHTML() {
    const w = cx.wear, reg = cx.meta.devices;
    if (!w || !reg) return '';
    const name = Object.fromEntries(reg.connectors.map(c => [c.id, c.name]));
    const got = w.counts.map(c => `<li>${esc(name[c.connector_id] || c.connector_id)}: ${c.measurements} ${esc(c.domain)} values, ${esc(c.first)} to ${esc(c.last)}</li>`).join('')
      + w.signals.map(c => `<li>${esc(name[c.connector_id] || c.connector_id)}: ${c.n} ${esc(c.domain)} signals, sample by sample</li>`).join('');
    const devs = w.devices.map(d => `<li>${esc(d.name)}${d.identified ? '' : ' (name only, no serial number)'}, last seen ${esc(d.last_seen.slice(0, 10))}</li>`).join('');
    const bad = w.quarantine.map(q => `<li>${esc(q.name || '')}: ${esc(q.reason)}</li>`).join('');
    const word = w.shared.length ? `The athlete shares: ${esc(w.shared.join(', '))}.` : 'The athlete has not shared the values with you, so only the numbers of records show here.';
    const rows = reg.devices.map(d => `<tr><td>${d.row}</td><td>${esc(d.manufacturer)} ${esc(d.model)}</td><td>${esc(d.recommended_connection)}</td><td>${esc(d.priority.replace(/^\d /, ''))}</td><td title="${esc(d.status_note)}">${esc(d.implementation_status)}</td></tr>`).join('');
    const stage = Object.entries(reg.by_status).map(([k, n]) => `${n} ${k}`).join(', ');
    const open = w.shared.includes('performance') && w.signals.length ? '<p><button type="button" class="secondary-button small-btn" data-ses-open>Open the training sessions: watch, video and weather on one clock</button></p>' : '';
    return `${H('WEARABLES')}<p class="helper">${word}</p>${open}<p><button type="button" class="secondary-button small-btn" data-pr-open>Match exercise videos with workouts</button></p>
      <div class="atlas-connect-drop"><label class="intake-plus"><input type="file" id="cx-wear-file" accept=".fit,.tcx,.gpx,.gz,.zip,.edf,.bdf,.xdf,.avro,.csv,.txt,.tsv"><span class="intake-plus-btn" aria-hidden="true">+</span><span>Add a file from any device (watch, lab recording, or a CSV/TXT table)</span></label></div>
      ${cx.table ? tableHTML() : ''}${got ? `<ul class="helper">${got}</ul>` : '<p class="helper">Nothing from a wearable is stored for this athlete yet.</p>'}
      ${devs ? `<details class="atlas-connect-planned"><summary>Devices seen (${w.devices.length})</summary><ul>${devs}</ul></details>` : ''}
      ${bad ? `<details class="atlas-connect-planned"><summary>Files that could not be read (${w.quarantine.length})</summary><ul>${bad}</ul></details>` : ''}
      <details class="atlas-connect-planned"><summary>All ${reg.total} devices: ${esc(stage)}</summary><p class="helper">“In development” means that code exists. No device was tested with real hardware or a real account yet.</p>
      <div class="atlas-wear-table"><table class="atlas-connect-items"><thead><tr><th>#</th><th>Device</th><th>Planned route</th><th>Priority</th><th>Stage</th></tr></thead><tbody>${rows}</tbody></table></div></details>`;
  }
  // A table no maker documents: the person says what each column is. Nothing is filled in for them except how the text is cut.
  const cellNum = (s, d) => d === ',' ? /^-?\d+(,\d+)?$/.test(s) : /^-?\d+(\.\d+)?(e-?\d+)?$/i.test(s);
  const options = (list, now) => list.map(([v, t]) => `<option value="${esc(String(v))}"${String(v) === String(now ?? '') ? ' selected' : ''}>${esc(t)}</option>`).join('');
  async function wearFile(f) {
    cStatus(`Reading ${f.name}…`); cx.table = null;
    const fd = () => { const d = new FormData(); d.append('upload', f); return d; };
    let look = null;
    if (/\.(csv|txt|tsv)$/i.test(f.name)) look = await api(`/v3/connectors/athletes/${cx.aid}/tables/look`, {method: 'POST', body: fd()});
    if (look && !look.reader) {
      const meta = await api('/v3/connectors/table-layouts'), cells = look.rows.flat();
      const decimal = look.delimiter !== ',' && cells.filter(c => /^-?\d+,\d+$/.test(c)).length > cells.filter(c => /^-?\d+\.\d+$/.test(c)).length ? ',' : '.';
      const skip = look.rows.findIndex(r => r.some(c => cellNum(c, decimal)));
      cx.table = {file: f, look, meta, cols: {}, v: {shape: 'signal', header_line: look.header_line, skip_after: Math.max(0, skip), delimiter: look.delimiter, decimal,
        time_format: '', time_column: '', clock_column: '', hz: '', device_row: '', name: '', start: ''}};
      cStatus('Say what each column is, then store the file.');
    } else {
      const d = fd(); d.append('tz', Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
      const r = await api(`/v3/connectors/athletes/${cx.aid}/exports`, {method: 'POST', body: d});
      const n = Object.values(r.counts).reduce((a, b) => a + b, 0);
      cStatus(`${f.name} was read as: ${r.source_name}. It is being stored under WEARABLES${n ? `; ${n} sessions can also be filed for a comparison` : ''}.`, 'success');
      await new Promise(ok => setTimeout(ok, 1200)); await loadConnectors();
    }
    renderConnectors();
  }
  function tableHTML() {
    const {file, look, meta, cols, v} = cx.table, names = look.columns.map((c, i) => [i, c || `column ${i + 1}`]);
    const sel = (key, label, list, hint) => `<label class="field">${label}<select data-tb="${key}">${options(list, v[key])}</select>${hint ? `<small class="secondary-text">${hint}</small>` : ''}</label>`;
    const words = m => m.metric.replace(/[._]/g, ' ');
    const groups = now => ['performance', 'biomedical', 'neuro'].map(d => `<optgroup label="${d}">${options(meta.metrics.filter(m => m.domain === d).map(m => [m.metric, words(m)]), now)}</optgroup>`).join('');
    const rel = /^(elapsed|none)/.test(v.time_format);
    const rows = names.map(([i, n]) => {
      const c = cols[i] || {}, m = meta.metrics.find(x => x.metric === c.metric), t = String(i) === String(v.time_column) || String(i) === String(v.clock_column);
      const eg = look.rows.slice(v.skip_after, v.skip_after + 3).map(r => r[i]).filter(Boolean).join(', ');
      return `<tr><td>${esc(n)}<br><span class="helper">${esc(eg)}</span></td><td>${t ? 'Time' : `<select data-tb-metric="${i}" aria-label="What ${esc(n)} is"><option value="">Not read</option>${groups(c.metric)}</select>`}</td>
        <td>${m && !t ? `<select data-tb-unit="${i}" aria-label="Unit of ${esc(n)}">${options([['', 'Unit?'], ...m.units.map(u => [u, u])], c.unit)}</select>` : ''}</td></tr>`;
    }).join('');
    const same = look.saved.map(l => `<button type="button" class="secondary-button small-btn" data-tb-use="${esc(l.id)}">Use the layout “${esc(l.name)}”</button>`).join(' ');
    return `<div class="atlas-table-map"><strong>${esc(file.name)}</strong>
      <p class="helper">The Atlas does not guess what a column is. Columns marked “Not read” stay in the original file only.</p>${same ? `<p>${same}</p>` : ''}
      <div class="atlas-table-fields">
        ${sel('shape', 'Each row is', [['signal', 'one sample of a recording'], ['rows', 'one test, swing or session']])}
        ${sel('time_format', 'How time is written', [['', 'Choose…'], ...Object.entries(meta.time_formats)])}
        ${v.time_format === 'none' ? `<label class="field">Samples per second<input data-tb="hz" type="number" min="0" step="any" value="${esc(v.hz)}"></label>` : sel('time_column', 'Time column', [['', 'Choose…'], ...names])}
        ${/^(iso|dmy|mdy)$/.test(v.time_format) ? sel('clock_column', 'Clock in another column', [['', 'No, date and time stand together'], ...names]) : ''}
        ${rel ? `<label class="field">When the recording started<input data-tb="start" type="datetime-local" step="1" value="${esc(v.start)}"></label>` : ''}
        ${sel('decimal', 'Decimals are written with', [['.', 'a point (1.5)'], [',', 'a comma (1,5)']])}
        <label class="field">Lines under the names without data<input data-tb="skip_after" type="number" min="0" max="20" value="${esc(v.skip_after)}"></label>
        ${sel('device_row', 'Device', [['', 'Another device'], ...cx.meta.devices.devices.map(d => [d.row, `${d.manufacturer} ${d.model}`])])}
        <label class="field">Name of this layout<input data-tb="name" type="text" maxlength="80" value="${esc(v.name)}" placeholder="for example: insoles, left foot"></label>
      </div>
      <div class="atlas-table-cols"><table class="atlas-connect-items"><thead><tr><th>Column</th><th>What it is</th><th>Unit</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p class="helper">Times without a zone are read as ${esc(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC')}.</p>
      <button type="button" class="primary-button small-btn" id="tb-store">Store this file</button> <button type="button" class="secondary-button small-btn" id="tb-cancel">Cancel</button></div>`;
  }
  async function storeTable() {
    const {file, cols, v} = cx.table, num = x => x === '' || x == null ? null : Number(x);
    const columns = Object.entries(cols).filter(([i, c]) => c.metric && i !== String(v.time_column) && i !== String(v.clock_column)).map(([i, c]) => ({column: +i, metric: c.metric, unit: c.unit || ''}));
    const lack = !v.time_format ? 'Choose how time is written.' : !columns.length ? 'Name at least one column.' : columns.some(c => !c.unit) ? 'Choose the unit of each column.' : !v.name.trim() ? 'Give this layout a name.'
      : v.time_format === 'none' && !v.hz ? 'Give the samples per second.' : v.time_format !== 'none' && v.time_column === '' ? 'Choose the time column.' : /^(elapsed|none)/.test(v.time_format) && !v.start ? 'Say when the recording started.' : '';
    if (lack) { cStatus(lack, 'error'); return; }
    const none = v.time_format === 'none', layout = {shape: v.shape, header_line: +v.header_line, skip_after: +v.skip_after || 0, delimiter: v.delimiter, decimal: v.decimal, time_format: v.time_format,
      time_column: none ? null : num(v.time_column), clock_column: /^(iso|dmy|mdy)$/.test(v.time_format) ? num(v.clock_column) : null, hz: none ? num(v.hz) : null, columns, device_row: num(v.device_row), name: v.name.trim()};
    const fd = new FormData(); fd.append('upload', file); fd.append('layout', JSON.stringify(layout)); fd.append('tz', Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
    if (/^(elapsed|none)/.test(v.time_format)) fd.append('start', v.start);
    const r = await api(`/v3/connectors/athletes/${cx.aid}/tables`, {method: 'POST', body: fd}), n = r.not_read;
    cx.table = null; await loadConnectors(); renderConnectors();
    const odd = [[n.empty, 'empty cells'], [n.not_a_number, 'cells that are not numbers'], [n.rows_without_time, 'rows without a time'], [n.out_of_range, 'values outside the possible range']].filter(x => x[0]).map(x => `${x[0]} ${x[1]}`).join(', ');
    cStatus(r.duplicates ? 'This file was stored before with the same layout. Nothing changed.' : `Stored: ${r.measurements || 0} values and ${r.signals || 0} signals from ${n.rows} rows.${r.not_permitted ? ' The athlete does not allow some of this data, so it was left out.' : ''}${odd ? ` Found: ${odd}.` : ''}`, 'success');
  }
  function itemsHTML() {
    const data = cx.items, srcName = cx.view === 'export' ? (cx.export?.source_name || 'Export') : cx.providers.find(x => x.id === cx.view)?.name || '';
    if (!data) return '<p class="helper">Loading…</p>';
    const head = `<div class="group-heading">${esc(srcName.toUpperCase())}: ${esc(KIND_WORD[cx.kind])} ${esc(data.from)} to ${esc(data.to)}</div>${data.push_only ? `<p class="helper">${esc(srcName)} sends new data to the Atlas after each sync; only what arrived since connecting is listed.</p>` : ''}`;
    if (!data.items.length) return head + '<p class="helper">Nothing in this period.</p>';
    if (cx.kind === 'weight') return head + `<table class="atlas-connect-items"><tbody>${data.items.map(i => `<tr><td>${esc(i.date)}</td><td>${esc(i.title)}</td><td><button type="button" class="secondary-button small-btn" data-cx-weight="${esc(i.id)}">Use in a P07 day</button></td></tr>`).join('')}</tbody></table><p class="helper">A P07 day also needs the foods eaten, so a weigh-in fills the day form's weight and body fat; you add the foods.</p>`;
    const rows = data.items.map(i => `<tr class="${i.imported ? 'done' : ''}"><td><input type="checkbox" data-cx-item="${esc(i.id)}" ${i.imported ? 'disabled' : ''} aria-label="${esc(i.title)}"></td><td>${esc(i.date)}</td><td>${esc(i.title)}</td><td>${i.imported ? `filed as ${esc(i.imported.role)}` : ''}</td></tr>`).join('');
    const sleepOpts = (cxMod().adapter.entry_options?.settings || ['home']).map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join('');
    const extra = cx.kind === 'sleep'
      ? `<label class="field">Where the athlete slept<select id="cx-setting">${sleepOpts}</select></label>`
      : `<label class="field">Event name (the same for the baselines and the testing session)<input id="cx-event" maxlength="60" value="${esc(data.items.find(i => !i.imported)?.suggested_event || '')}"></label>`;
    return head + `<table class="atlas-connect-items"><tbody>${rows}</tbody></table>
      <div class="atlas-entry-grid">${extra}<label class="field">File as<select id="cx-role"><option value="baseline">Baseline (2 or more)</option><option value="testing">Testing (exactly 1)</option></select></label></div>
      <div class="actions"><button type="button" class="primary-button small-btn" id="cx-import">File the ticked sessions</button></div>`;
  }
  async function showItems(pid) {
    cx.view = pid; cx.items = null; renderConnectors();
    const url = pid === 'export' ? `/v3/connectors/athletes/${cx.aid}/exports/${cx.export.export_id}/items?kind=${cx.kind}&days=3650`
      : `/v3/connectors/athletes/${cx.aid}/${pid}/items?kind=${cx.kind}&days=60`;
    try { cx.items = await api(url); }
    catch (e) { cx.view = null; cStatus(e.message, 'error'); }
    renderConnectors();
  }
  async function startConnect(pid) {
    const ok = document.querySelector(`[data-cx-ok="${pid}"]`);
    if (!ok?.checked) { cStatus('Tick that the athlete has read what is shared and agrees.', 'error'); return; }
    const popup = window.open('about:blank', 'atlas-connect', 'width=520,height=720');
    const r = await post(`/v3/connectors/athletes/${cx.aid}/${pid}/start`, {consent: true}).catch(e => { popup?.close(); throw e; });
    if (popup) popup.location = r.authorize_url; else window.open(r.authorize_url, '_blank', 'noopener');
    cStatus('Waiting for the athlete to sign in in the other window…');
    const until = Date.now() + r.expires_in_s * 1000;
    clearInterval(cx.poll);
    cx.poll = setInterval(() => safe(async () => {
      const a = (await api(`/v3/connectors/athletes/${cx.aid}`)).accounts;
      const mine = a.find(x => x.provider === pid && x.status === 'connected');
      if (mine || Date.now() > until || (popup && popup.closed && !mine)) {
        clearInterval(cx.poll); cx.poll = null; cx.accounts = a; renderConnectors();
        if (mine) { cStatus('Connected.', 'success'); popup?.close(); await showItems(pid); }
        else cStatus('Not connected. The window was closed or the sign-in expired.', 'error');
      }
    }), 2000);
  }
  async function importTicked() {
    const ids = [...document.querySelectorAll('[data-cx-item]:checked')].map(x => x.dataset.cxItem);
    const role = $('cx-role').value;
    if (!ids.length) return cStatus('Tick at least one session.', 'error');
    if (role === 'testing' && ids.length !== 1) return cStatus('A testing round is exactly one session.', 'error');
    const body = {kind: cx.kind, role, item_ids: ids, event: $('cx-event')?.value.trim() || null, setting: $('cx-setting')?.value || null};
    if (cx.kind === 'activity' && !body.event) return cStatus('Name the event first.', 'error');
    $('cx-import').disabled = true; cStatus('Filing…');
    try {
      const r = await post(cx.view === 'export' ? `/v3/connectors/athletes/${cx.aid}/exports/${cx.export.export_id}/import` : `/v3/connectors/athletes/${cx.aid}/${cx.view}/import`, body);
      cx.filed += r.created.length;
      const errs = r.errors.length ? ` ${r.errors.length} not filed: ${r.errors.map(e => e.error).join(' ')}` : '';
      cStatus(`Filed ${r.created.length} ${role} session(s).${errs}`, errs ? 'error' : 'success');
      await loadDirectory();
      if (role === 'testing' && r.created.length) await runIfReady(r.created[0].label, r.created[0].protocol);
      if (cx.export?.via === 'athlete') await loadDrop();
      await showItems(cx.view);
    } catch (e) { cStatus(e.message, 'error'); if ($('cx-import')) $('cx-import').disabled = false; }
  }
  async function runIfReady(label, protocol) {      // same auto-run as a typed testing session, in the window's pipeline
    if (st.pipeline?.id !== cx.pid) return;
    await autoProcess(cx.aid, cxMod(), label, protocol).catch(e => notify(`Filed, but processing did not start: ${e.message}`, 'error'));
  }
  function handOver(inputId, files, role) {          // parts whose file goes through their own form (date, eyes, protocol...)
    $('atlas-connect-dialog').close();
    openEntry(cx.aid, cx.mid, role);
    const inp = $(inputId); if (!inp) return;
    const dt = new DataTransfer(); files.forEach(f => dt.items.add(f)); inp.files = dt.files;
    inp.dispatchEvent(new Event('change', {bubbles: true}));
  }
  // A file from the athlete's folder goes through exactly the same route as one the coach drops in the + box.
  const trialName = t => `${t.role === 'testing' ? 'Testing' : t.role === 'baseline' ? 'Baseline' : 'Trial'} ${t.number}${t.date ? ' · ' + t.date : ''}`;
  async function trialFiles(aid, t) { return Promise.all(t.files.map(f => inboxFile(aid, f))); }
  async function inboxFile(aid, row) {
    const res = await fetch(`/api/v3/connectors/athletes/${aid}/inbox/${row.id}/file`, {cache: 'no-store'});
    if (!res.ok) throw new Error('The file is no longer in the athlete\'s folder.');
    return new File([await res.blob()], row.filename, {type: VIDEO_RE.test(row.filename) ? 'video/mp4' : /\.pdf$/i.test(row.filename) ? 'application/pdf' : ''});
  }
  async function importInbox(id, role) {
    const t = cx.trials.find(x => x.trial_id === id); if (!t || t.filing || (isFormTrial(t) && t.imported_at)) return;   // one day is filed once
    t.filing = true;
    try { await importTrial(t, role); } finally { t.filing = false; }
  }
  // Files also go in by themselves: say first that this one is being imported by hand, and take that back when the upload fails.
  async function claimed(aid, t, role, upload) {
    const url = `/v3/connectors/athletes/${aid}/inbox/${t.files[0].id}/imported`;
    if ((await post(url, {role})).already) return 'taken';
    let ok = false;
    try { return ok = await upload(); } finally { if (!ok) await api(url, {method: 'DELETE'}).catch(e => console.error(e)); }
  }
  async function importTrial(t, role) {
    cStatus(`Fetching ${trialName(t)} from the athlete's folder…`);
    const files = await trialFiles(cx.aid, t);
    const done = await claimed(cx.aid, t, role, () => isFormTrial(t) ? cxForm(files, role) : cxFiles(files, role, t.date, t.condition));
    if (done === 'taken') cStatus(`${trialName(t)} went into the pipelines by itself a moment ago.`);
    if (done === 'filed' && $('atlas-connect-dialog').open) { await loadDrop(); renderConnectors(); }
  }
  // A day the Atlas wrote itself (the athlete's form, a food app, the weather, a scale) keeps its own protocol and label,
  // so it is compared with the days it belongs to: the same filing as the chat's Import.
  async function cxForm(files, role) {
    try {
      const meta = JSON.parse(await files.find(f => FORM_ENTRY.test(f.name)).text()).atlas_form || {};
      cStatus('Uploading and checking…');
      await formEntry(cx.aid, cx.p, cxMod(), role, files);
      const label = meta.label || files[0].name;
      cx.filed++; cStatus(`Filed ${label} as ${role}.`, 'success');
      await loadDirectory();
      if (role === 'testing') await runIfReady(label, (meta.protocol || 'form').slice(0, 40));
      return 'filed';
    } catch (e) { cStatus(e.message, 'error'); return false; }
  }
  async function cxFiles(files, role, date = null, condition = null) {
    if (!files.length) return false;
    const m = cxMod(), ef = m.adapter?.entry_form;
    if (role === 'testing' && cx.pid !== 'P02' && files.length > 1 && !m.id.match(/hrv|sleep_study/)) { cStatus('A testing round is one session: add its file(s) one session at a time.', 'error'); return false; }
    if (cx.pid === 'P02') {
      const fd = new FormData(); fd.append('classification', role); files.forEach(f => fd.append('uploads', f));
      cStatus('Uploading…');
      const r = await api(`/v2/athletes/${cx.aid}/recordings`, {method: 'POST', body: fd}).catch(e => { cStatus(e.message, 'error'); return null; });
      if (r) { cx.filed++; cStatus(`Saved ${r.source_name} as ${role} in the P02 EEG library.`, 'success'); return 'filed'; }
      return false;
    }
    const pdf = files.every(f => /\.pdf$/i.test(f.name)), video = files.some(f => VIDEO_RE.test(f.name));
    if (FILE_ONLY[ef] && (pdf || !['lab_pdf', 'recovery_blood'].includes(ef))) { handOver('ent-file', files.slice(0, 1), role); return 'handed'; }
    if (ef && video) { handOver('ent-video', files.filter(f => VIDEO_RE.test(f.name)).slice(0, 1), role); return 'handed'; }
    const d = date || files.map(f => dateInName(f.name)).find(Boolean) || null;
    const protocol = String(condition || protocolFor(m.id) || 'default').slice(0, 40);
    const label = files[0].name.replace(/\.[^.]+$/, '').slice(0, 100) + (files.length > 1 ? ` (+${files.length - 1})` : '');
    let shelf = null;
    cStatus('Uploading and checking…');
    try {
      shelf = await post('/v3/shelves', {athlete_id: cx.aid, pipeline_id: cx.pid, module_id: m.id, role, protocol, label, measurement_date: d});
      const fd = new FormData(); files.forEach(f => fd.append('uploads', f));
      await api(`/v3/shelves/${shelf.id}/files`, {method: 'POST', body: fd});
      cx.filed++; cStatus(`Filed ${label} as ${role} (${protocol}).`, 'success');
      await loadDirectory();
      if (role === 'testing') await runIfReady(label, protocol);
      return 'filed';
    } catch (e) {
      if (shelf) await api('/v3/shelves/' + shelf.id, {method: 'DELETE'}).catch(() => null);
      cStatus(e.message, 'error');
      return false;
    }
  }
  function useWeight(itemId) {
    const i = cx.items.items.find(x => x.id === itemId); if (!i) return;
    $('atlas-connect-dialog').close();
    openEntry(cx.aid, cx.mid, 'baseline');
    const set = (id, v) => { const el = $(id); if (el && v != null) el.value = v; };
    set('ent-date', i.date); set('ent-bm', i.summary.body_mass_kg); set('ent-bf', i.summary.body_fat_pct);
    if (i.summary.body_fat_pct != null) set('ent-bfm', i.summary.body_fat_method || 'bia_scale');
    $('atlas-entry-status').textContent = `Weight from ${cx.view === 'export' ? cx.export?.source_name : cx.providers.find(p => p.id === cx.view)?.name || 'the app'}${i.synthetic ? ' (SYNTHETIC)' : ''}. Add the foods, then save.`;
  }
  const cxBody = $('atlas-connect-body');
  cxBody?.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.cxOpen) window.open(b.dataset.cxOpen, '_blank', 'popup=yes,width=1100,height=820,noopener,noreferrer');
    if (b.dataset.cxShow) safe(() => showItems(b.dataset.cxShow));
    if (b.dataset.cxStart) safe(() => startConnect(b.dataset.cxStart));
    if (b.dataset.cxOff) safe(async () => {
      if (!confirm('Disconnect this app? The Atlas deletes its access key and any cached data. Sessions already filed stay.')) return;
      const r = await api(`/v3/connectors/athletes/${cx.aid}/${b.dataset.cxOff}`, {method: 'DELETE'});
      cx.view = null; cStatus(r.note || 'Disconnected.', 'success'); await loadConnectors();
    });
    if (b.dataset.cxInvite) safe(async () => {
      const email = document.querySelector(`[data-cx-email="${b.dataset.cxInvite}"]`)?.value.trim() || null;
      const r = await post(`/v3/connectors/athletes/${cx.aid}/${b.dataset.cxInvite}/invite`, {email});
      if (r.delivery?.sent) cStatus(`Link emailed to ${email}. It works once.`, 'success');
      else { await navigator.clipboard?.writeText(r.link).catch(() => null); cStatus(`Link copied (works once): ${r.link}`, 'success'); }
    });
    if (b.dataset.cxType) { const role = b.dataset.cxType; $('atlas-connect-dialog').close(); openEntry(cx.aid, cx.mid, role); }
    if (b.id === 'cx-import') safe(importTicked);
    if (b.id === 'tb-store') safe(async () => { try { await storeTable(); } catch (x) { cStatus(x.message, 'error'); } });
    if (b.id === 'tb-cancel') { cx.table = null; cStatus(''); renderConnectors(); }
    if (b.dataset.tbUse) {
      const {columns, header, ...l} = cx.table.look.saved.find(x => x.id === b.dataset.tbUse).layout;
      Object.assign(cx.table.v, Object.fromEntries(Object.entries(l).map(([k, x]) => [k, x ?? '']))); cx.table.cols = Object.fromEntries(columns.map(c => [c.column, {metric: c.metric, unit: c.unit}]));
      renderConnectors();
    }
    if (b.dataset.cxDrop) safe(() => dropAction(b.dataset.cxDrop));
    if (b.dataset.cxInbox) safe(() => importInbox(b.dataset.cxInbox, b.dataset.role));
    if (b.dataset.cxInboxDel) safe(async () => {
      if (!confirm('Remove this file from the athlete\'s folder? Sessions already imported stay.')) return;
      await api(`/v3/connectors/athletes/${cx.aid}/inbox/${b.dataset.cxInboxDel}`, {method: 'DELETE'});
      await loadDrop(); renderConnectors();
    });
    if (b.dataset.cxIncoming) { cx.export = {...cx.incoming.find(x => x.export_id === b.dataset.cxIncoming), via: 'athlete'}; safe(() => showItems('export')); }
    if (b.dataset.cxIncomingDel) safe(async () => {
      if (!confirm('Remove this file from the tray? Sessions already filed stay.')) return;
      await api(`/v3/connectors/athletes/${cx.aid}/exports/${b.dataset.cxIncomingDel}`, {method: 'DELETE'});
      if (cx.export?.export_id === b.dataset.cxIncomingDel) { cx.export = null; cx.view = null; }
      await loadDrop(); renderConnectors();
    });
    if (b.dataset.cxWeight) useWeight(b.dataset.cxWeight);
  });
  cxBody?.addEventListener('change', e => {
    if (e.target.id === 'cx-part') { cx.mid = e.target.value; const keep = cx.view === 'export' && cx.export; cx.view = null; cStatus(''); safe(async () => { await loadConnectors(); if (keep && cx.routes.export_kind) await showItems('export'); }); }
    if (e.target.id === 'cx-wear-file') { const f = e.target.files[0]; e.target.value = ''; if (f) safe(async () => { try { await wearFile(f); } catch (x) { cStatus(x.message, 'error'); renderConnectors(); } }); }
    const d = e.target.dataset;
    if (cx.table && (d.tb || d.tbMetric || d.tbUnit)) cStatus('');
    if (cx.table && d.tb) { cx.table.v[d.tb] = e.target.value; if (e.target.tagName === 'SELECT' || d.tb === 'skip_after') renderConnectors(); }
    if (cx.table && d.tbMetric) { const m = cx.table.meta.metrics.find(x => x.metric === e.target.value); cx.table.cols[d.tbMetric] = m ? {metric: m.metric, unit: m.units.length === 1 ? m.unit : ''} : {}; renderConnectors(); }
    if (cx.table && d.tbUnit) cx.table.cols[d.tbUnit].unit = e.target.value;
    if (e.target.id === 'cx-exp-file') { const f = e.target.files[0]; e.target.value = ''; if (f) safe(() => cxExport(f)); }
    if (e.target.id === 'cx-file') { const files = [...e.target.files]; e.target.value = ''; safe(() => cxFiles(files, $('cx-file-role').value)); }
  });
  cxBody?.addEventListener('dragover', e => { const z = e.target.closest('#cx-drop, #cx-exp-drop'); if (z) { e.preventDefault(); z.classList.add('drag-over'); } });
  cxBody?.addEventListener('dragleave', e => e.target.closest('#cx-drop, #cx-exp-drop')?.classList.remove('drag-over'));
  cxBody?.addEventListener('drop', e => {
    const z = e.target.closest('#cx-drop, #cx-exp-drop'); if (!z || !e.dataTransfer.files.length) return;
    e.preventDefault(); z.classList.remove('drag-over');
    if (z.id === 'cx-exp-drop') { const f = e.dataTransfer.files[0]; safe(() => cxExport(f)); return; }
    const files = [...e.dataTransfer.files]; safe(() => cxFiles(files, $('cx-file-role').value));
  });
  // The P02 EEG workspace (shelf-ui.js) has its own athlete rows: its "From an app or file" button lands here.
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-atlas-apps]'); if (!b) return;
    e.preventDefault(); e.stopPropagation();
    openConnectors(b.dataset.atlasApps, 'eeg', 'P02');
  }, true);

  // A saved testing session is processed straight away (owner 2026-12-05): the video is pose-tracked and the
  // session compared with that athlete's baselines of the same exercise / event / session type.
  async function autoProcess(athleteId, m, label, protocol) {
    const body = {mode: 'athlete', target_id: athleteId, pipeline_id: st.pipeline.id, module_id: m.id, params: {}};
    const v = await post('/v3/jobs/validate', body);
    const mine = (v.plans || []).some(p => p.protocol === protocol);
    if (!v.eligible || !mine) {
      const why = [...(v.reasons || []), ...(v.blocked || []).flatMap(b => b.reasons || [])].join(' ');
      notify(`Saved ${label}. Not processed yet: ${mine && why ? why : 'it needs at least 2 baseline sessions of the same kind (same exercise, event or session type) for this athlete.'}`, 'normal');
      return;
    }
    const r = await post('/v3/jobs', body);
    notify(`Saved ${label}. ${['sprint', 'endurance', 'swim'].includes(m.adapter.entry_form) ? 'Analysing the video and comparing it' : 'Comparing it'} with the baselines…`, 'success');
    pollJob(r.id, label);
  }

  document.addEventListener('dragstart', e => {
    const el = e.target.closest?.('[data-drag]'); if (!el) return;
    e.dataTransfer.setData(MIME, el.dataset.drag); e.dataTransfer.effectAllowed = 'copy';
  });
  function attachDrop(el, cb) {
    el.addEventListener('dragover', e => { if ([...e.dataTransfer.types].includes(MIME)) { e.preventDefault(); el.classList.add('drag-over'); } });
    el.addEventListener('dragleave', () => el.classList.remove('drag-over'));
    el.addEventListener('drop', e => { el.classList.remove('drag-over'); const d = e.dataTransfer.getData(MIME); if (d) { e.preventDefault(); safe(() => cb(JSON.parse(d))); } });
  }

  // ------------------------------------------------------------------ processing
  function clearTarget() { st.target = null; st.validation = null; $('atlas-validation').innerHTML = ''; $('atlas-run').disabled = true; $('atlas-drop-title').textContent = 'Drop a shelf, athlete or team here'; }
  async function chooseTarget(obj) {
    if (obj.pipeline_id === st.pipeline.id && obj.module_id && obj.module_id !== st.module.id && modById(obj.module_id) && RUNNABLE.includes(modById(obj.module_id).status)) {
      st.pending = obj; location.hash = `#pipeline/${st.pipeline.id}/${obj.module_id}`; return;   // switch to that part, then select it
    }
    if (obj.pipeline_id && (obj.pipeline_id !== st.pipeline.id || obj.module_id !== st.module.id)) {
      $('atlas-validation').innerHTML = `<p class="error-text">Wrong sub-pipeline: this item belongs to ${esc(obj.pipeline_id)} / ${esc(obj.module_id)}. It is not converted.</p>`; $('atlas-run').disabled = true; return;
    }
    const mode = obj.kind === 'shelf' ? 'single' : obj.kind;
    if (!['single', 'athlete', 'team'].includes(mode)) { $('atlas-validation').innerHTML = '<p class="error-text">Drop a shelf, an athlete or a team.</p>'; return; }
    $('atlas-mode').value = mode;
    st.target = {mode, id: obj.id};
    await revalidate();
  }
  async function revalidate() {
    if (!st.target) return;
    const mode = $('atlas-mode').value;
    if (mode !== st.target.mode) { $('atlas-validation').innerHTML = `<p class="warning-text">The selected item is a ${st.target.mode === 'single' ? 'shelf' : st.target.mode}. Choose the matching mode or drop another item.</p>`; $('atlas-run').disabled = true; return; }
    const v = await post('/v3/jobs/validate', {mode, target_id: st.target.id, pipeline_id: st.pipeline.id, module_id: st.module.id, params: params()});
    st.validation = v;
    const plans = v.plans || [];
    $('atlas-drop-title').textContent = plans.length === 1 ? `${plans[0].athlete_name}: ${plans[0].test_label || 'no testing shelf'}` : `${plans.length} eligible athlete(s)`;
    $('atlas-validation').innerHTML = (v.eligible ? '<p class="ok-text">Eligible. Compatibility checked by the server.</p>' : '')
      + (v.reasons || []).map(r => `<p class="error-text">${esc(r)}</p>`).join('')
      + plans.map(p => `<p class="helper">${esc(p.athlete_name)} · test: ${esc(p.test_label || '–')} · baselines: ${p.baseline_shelf_ids.length}${(p.excluded || []).length ? ' · excluded: ' + p.excluded.map(x => esc(x.label + ' (' + x.reason + ')')).join(', ') : ''}</p>`).join('')
      + (v.blocked || []).map(b => `<p class="warning-text">Blocked: ${esc(b.athlete_name)}: ${esc(b.reasons.join(' '))}</p>`).join('');
    $('atlas-run').disabled = !v.eligible;
    $('atlas-run').textContent = `Run ${st.module.name.split(' ')[0]} pipeline`;
  }
  $('atlas-mode').addEventListener('change', () => safe(revalidate));
  attachDrop($('atlas-drop'), chooseTarget);
  $('atlas-run').addEventListener('click', () => safe(async () => {
    $('atlas-run').disabled = true;
    const r = await post('/v3/jobs', {mode: st.target.mode, target_id: st.target.id, pipeline_id: st.pipeline.id, module_id: st.module.id, params: params()});
    if (r.reused) notify('Same inputs and settings as an existing run: showing that result instead of recomputing.', 'success');
    pollJob(r.id);
  }));
  async function pollJob(id, autoLabel = null) {
    const j = await api('/v3/jobs/' + id);
    const links = (j.report_ids || []).map(rid => `<button type="button" class="primary-button small-btn" data-rw-open="${esc(rid)}">Open reports</button>`).join(' ');
    const children = (j.result?.children || []).map(c => `<li>${esc(c.athlete_name)}: ${badge(c.status)} ${esc(c.error || '')}</li>`).join('');
    $('atlas-progress').innerHTML = `<div class="report-meta"><p>Job ${badge(j.status)} · stage ${esc(j.stage || '')}</p>${j.error ? `<p class="error-text">${esc(j.error)}</p>` : ''}${children ? `<ul>${children}</ul>` : ''}<div class="actions">${links}${['failed', 'interrupted'].includes(j.status) ? `<button type="button" class="secondary-button small-btn" data-retry="${esc(j.id)}">Retry</button>` : ''}</div></div>`;
    if (['queued', 'running', 'generating_report'].includes(j.status)) setTimeout(() => safe(() => pollJob(id, autoLabel)), 1000);
    else {
      await loadDirectory(); $('atlas-run').disabled = !st.validation?.eligible;
      if (st.pipeline) safe(() => renderReportsPanel($('pipeline-reports'), st.pipeline.id, null, st.module?.id));
      if (autoLabel) notify(j.status === 'completed' ? `${autoLabel}: report ready (Reports, or "Open report" under Processing).` : `${autoLabel}: processing ${j.status}. ${j.error || ''}`, j.status === 'completed' ? 'success' : 'error');
    }
  }
  $('atlas-progress').addEventListener('click', e => {
    const r = e.target.closest('[data-retry]'); if (r) safe(async () => { const j = await post(`/v3/jobs/${r.dataset.retry}/retry`, {}); pollJob(j.id); });
    const o = e.target.closest('[data-rw-open]'); if (o) safe(() => openReportWindow(o.dataset.rwOpen));
  });

  // ------------------------------------------------------------------ import dialog (per-pipeline connector)
  function findShelf(id) { for (const t of st.directory.teams) for (const a of t.athletes) { const s = a.shelves.find(x => x.id === id); if (s) return {t, a, s}; } return null; }
  function openImport(shelfId) {
    const hit = findShelf(shelfId); if (!hit) return;
    const {t, a, s} = hit;
    const m = modById(s.module_id) || st.module;
    const ad = m.adapter || {};
    const providers = m.providers || [];
    const isHRV = m.id === 'hrv';
    const downloads = providers.find(p => p.kind === 'local_file');
    $('atlas-import-context').textContent = `${st.pipeline.id} ${st.pipeline.name.toUpperCase()} / ${m.name.toUpperCase()}`;
    $('atlas-import-title').textContent = `Import into ${s.label}`;
    $('atlas-import-body').innerHTML = `<p class="helper">Locked context: team <strong>${esc(t.name)}</strong> · athlete <strong>${esc(a.name)}</strong> · shelf <strong>${esc(s.label)}</strong> (${esc(s.role)}, protocol ${esc(s.protocol)}).</p>
      <h3 class="atlas-import-h">Data this part accepts</h3>${acceptsHTML(m, false)}
      <p class="helper">Every upload is checked before the shelf turns Ready. If a file does not match, nothing is added and the reason is shown below.</p>
      <div class="import-source-options">
      <button type="button" class="source-option" id="imp-dataset"><strong>◇ Public dataset (link + dataset ID)</strong><small>Fetch a real record from a connected public dataset. The manifest is read from the source and published checksums are verified.</small></button>
      ${(ad.fixtures || []).length ? `<button type="button" class="source-option" id="imp-fixture"><strong>◈ Synthetic fixture (labelled)</strong><small>Known-answer test data, not a real athlete. Reports made from it are marked SYNTHETIC.</small></button>` : ''}
      <button type="button" class="source-option" id="imp-downloads"><strong>↓ Downloads</strong><small>${esc(isHRV ? 'RR interval CSV/TXT, raw single-lead ECG CSV (ecg_mv column, "# fs_hz: 250" line), or a WFDB header (.hea) with its beat annotation file.' : (ad.intake_note || downloads?.name || ''))}</small></button></div>
      ${providers.filter(p => p.status === 'planned').map(p => `<p class="helper">Planned: ${esc(p.name)} (not connected; needs ${p.kind === 'app' ? 'provider approval' : 'review'}).</p>`).join('')}
      <div id="imp-panel"></div>`;
    $('imp-dataset').addEventListener('click', () => safe(() => datasetPanel(s, m)));
    $('imp-fixture')?.addEventListener('click', () => fixturePanel(s, ad));
    $('imp-downloads').addEventListener('click', () => downloadsPanel(s, isHRV ? '.csv,.txt,.tsv,.hea,.ecg,.atr,.qrs,.ann,.ari,.beat' : ad.accept));
    $('atlas-import-dialog').showModal();
  }
  function fixturePanel(s, ad) {
    $('imp-panel').innerHTML = `<label class="field">Fixture <select id="imp-fixture-id">${ad.fixtures.map(f => `<option value="${esc(f.id)}">${esc(f.label)}</option>`).join('')}</select></label>
      <p class="helper">Synthetic fixtures replace the files on this shelf. They exist to verify parsing, units and calculations.</p>
      <div class="dialog-actions"><button type="button" class="primary-button" id="imp-fixture-go">Load fixture</button></div><p id="imp-status" class="import-status" role="status"></p>`;
    $('imp-fixture-go').addEventListener('click', () => safe(async () => {
      try {
        const r = await post(`/v3/shelves/${s.id}/fixture`, {fixture_id: $('imp-fixture-id').value});
        $('imp-status').textContent = `Loaded and validated. Shelf status: ${r.shelf.status}.`; $('imp-status').className = 'import-status success';
      } catch (e) { $('imp-status').textContent = e.message; $('imp-status').className = 'import-status error'; }
      await loadDirectory();
    }));
  }
  $('atlas-import-close').addEventListener('click', () => $('atlas-import-dialog').close());
  // Public-dataset connector: a link (landing page, file URL or DOI) and a dataset ID resolve to a connected dataset.
  async function datasetPanel(s, m) {
    const list = (await api(`/v3/datasets?module_id=${encodeURIComponent(m.id)}`)).datasets;
    if (!list.length) { $('imp-panel').innerHTML = '<p class="helper">No public dataset is connected for this part yet.</p>'; return; }
    $('imp-panel').innerHTML = `<label class="field">Connected dataset <select id="ds-pick">${list.map(d => `<option value="${esc(d.id)}">${esc(d.title)}${d.research_only ? ' (research use only)' : ''}</option>`).join('')}</select></label>
      <div class="atlas-settings-grid"><label class="field">Dataset link <input id="ds-link" maxlength="300"></label><label class="field">Dataset ID <input id="ds-id" maxlength="40"></label></div>
      <div class="dialog-actions"><button type="button" class="secondary-button" id="ds-resolve">Resolve link</button></div>
      <div id="ds-info"></div><p id="imp-status" class="import-status" role="status" hidden></p>`;
    const fill = () => { const d = list.find(x => x.id === $('ds-pick').value); $('ds-link').value = d.landing_url; $('ds-id').value = d.id; $('ds-info').innerHTML = ''; };
    $('ds-pick').addEventListener('change', fill); fill();
    $('ds-resolve').addEventListener('click', () => safe(async () => {
      const status = $('imp-status');
      let d;
      try { d = await post('/v3/datasets/resolve', {link: $('ds-link').value, dataset_id: $('ds-id').value || null, module_id: m.id}); }
      catch (e) { status.hidden = false; status.textContent = e.message; status.className = 'import-status error'; return; }
      status.hidden = true;
      $('ds-info').innerHTML = `<div class="dataset-summary"><strong>${esc(d.title)} · ${esc(d.version)}</strong>
          <small>${esc(d.record_note)}</small><small>${esc(d.athlete_note)}</small>
          <small>Files and data types: ${esc(d.inputs[m.id] || '')}</small><small>${esc(d.checksum_note)}</small>
          <small>Licence: <a href="${esc(d.license_url)}" target="_blank" rel="noopener">${esc(d.license)}</a> ${/^https:/.test(d.landing_url) ? ` · <a href="${esc(d.landing_url)}" target="_blank" rel="noopener">Dataset page</a>` : ' · generated by Atlas, nothing downloaded'}</small></div>
        ${d.research_only ? `<div class="atlas-license-warning"><strong>Research use only. Off until you acknowledge it.</strong><p>${esc(d.terms)}</p><label><input type="checkbox" id="ds-ack"> I have read the licence and will use these files for research only, without sharing them.</label></div>` : `<p class="helper">${esc(d.terms)}</p>`}
        <div class="dialog-actions"><button type="button" class="secondary-button" id="ds-load" ${d.research_only ? 'disabled' : ''}>List records</button></div><div id="ds-records"></div>`;
      $('ds-ack')?.addEventListener('change', e => { $('ds-load').disabled = !e.target.checked; });
      $('ds-load').addEventListener('click', () => safe(async () => {
        const ack = !!$('ds-ack')?.checked;
        $('ds-records').innerHTML = '<p class="helper">Reading the manifest and fetching the dataset files (first time only, then cached on this server)…</p>';
        let r;
        try { r = await api(`/v3/datasets/${encodeURIComponent(d.id)}/records?module_id=${encodeURIComponent(m.id)}&acknowledge_license=${ack}`); }
        catch (e) { $('ds-records').innerHTML = `<p class="import-status error">${esc(e.message)}</p>`; return; }
        const opts = recs => recs.slice(0, 400).map(x => `<option value="${esc(x.id)}">${esc(x.label)}</option>`).join('');
        $('ds-records').innerHTML = `<label class="field">Record (${r.records.length} in the manifest) <input id="ds-filter" placeholder="Filter records"><select id="ds-record" size="6">${opts(r.records)}</select></label>
          <div class="dialog-actions"><button type="button" class="primary-button" id="ds-go">Import record</button></div>`;
        $('ds-record').selectedIndex = 0;
        seriesPanel(s, m, d, ack);
        $('ds-filter').addEventListener('input', e => { const q = e.target.value.toLowerCase(); $('ds-record').innerHTML = opts(r.records.filter(x => x.label.toLowerCase().includes(q))); $('ds-record').selectedIndex = 0; });
        $('ds-go').addEventListener('click', () => safe(async () => {
          const rec = $('ds-record').value; if (!rec) return;
          $('ds-go').disabled = true; status.hidden = false; status.className = 'import-status'; status.textContent = `Importing ${rec}…`;
          try {
            const imp = await post('/v3/imports', {shelf_id: s.id, provider: 'dataset', dataset: d.id, record: rec, link: $('ds-link').value, acknowledge_license: ack});
            for (;;) { const i = await api('/v3/imports/' + imp.id); if (i.status !== 'importing') { status.textContent = i.status === 'ready' ? `Imported ${rec}, converted and validated. Shelf is ready.` : 'Import failed: ' + i.error; status.className = 'import-status ' + (i.status === 'ready' ? 'success' : 'error'); break; } await new Promise(res => setTimeout(res, 800)); }
          } catch (e) { status.textContent = e.message; status.className = 'import-status error'; }
          $('ds-go').disabled = false; await loadDirectory();
        }));
      }));
    }));
  }
  // Repeated sessions of one person: earlier sessions go to Baseline shelves, the latest to a Testing shelf.
  async function seriesPanel(s, m, d, ack) {
    if (!d.series_note) { $('ds-records').insertAdjacentHTML('beforeend', `<p class="helper">${esc(d.athlete_note)}</p>`); return; }
    let r;
    try { r = await api(`/v3/datasets/${encodeURIComponent(d.id)}/participants?module_id=${encodeURIComponent(m.id)}&acknowledge_license=${ack}`); }
    catch (e) { return; }
    if (!r.participants.length) return;
    const box = document.createElement('div');
    box.className = 'dataset-series';
    box.innerHTML = `<h3 class="atlas-import-h">Repeated sessions of one person</h3>
      <p class="helper">Imports every session of the chosen person into this athlete: earlier sessions on Baseline shelves (oldest first), the latest on a Testing shelf, protocol <code>${esc(d.protocols?.[m.id] || 'resting')}</code>. ${esc(d.series_note)}</p>
      <label class="field">Person (${r.participants.length} with 2 or more sessions) <select id="ds-person">${r.participants.map(p => `<option value="${esc(p.participant)}">${esc(p.label)}</option>`).join('')}</select></label>
      <div class="dialog-actions"><button type="button" class="primary-button" id="ds-series-go">Import all sessions of this person</button></div><p id="ds-series-status" class="import-status" role="status"></p>`;
    $('ds-records').appendChild(box);
    $('ds-series-go').addEventListener('click', () => safe(async () => {
      const out = $('ds-series-status'); $('ds-series-go').disabled = true; out.className = 'import-status'; out.textContent = 'Creating shelves and importing…';
      try {
        const res = await post(`/v3/datasets/${encodeURIComponent(d.id)}/series`, {athlete_id: s.athlete_id, module_id: m.id, participant: $('ds-person').value, link: $('ds-link').value, acknowledge_license: ack});
        for (;;) {
          const all = await Promise.all(res.shelves.map(x => api('/v3/imports/' + x.import_id)));
          const left = all.filter(i => i.status === 'importing').length, failed = all.filter(i => i.status === 'failed');
          out.textContent = `${res.baselines} baseline + 1 testing session: ${all.length - left} of ${all.length} imported${failed.length ? `, ${failed.length} failed (${failed[0].error})` : ''}.`;
          if (!left) break; await new Promise(ok => setTimeout(ok, 1000));
        }
        const short = res.baselines < res.min_baseline_sessions_for_deviation;
        out.className = 'import-status ' + (short ? 'error' : 'success');
        if (short) out.textContent += ` Only ${res.baselines} baseline session(s): the report shows the values, but a deviation (z, flag) needs ${res.min_baseline_sessions_for_deviation}.`;
      } catch (e) { out.textContent = e.message; out.className = 'import-status error'; }
      $('ds-series-go').disabled = false; await loadDirectory();
    }));
  }
  function downloadsPanel(s, accept) {
    $('imp-panel').innerHTML = `<input type="file" id="imp-files" multiple accept="${esc(accept || '')}"><p id="imp-status" class="import-status" role="status"></p>`;
    $('imp-files').addEventListener('change', () => safe(async () => {
      const fd = new FormData(); for (const f of $('imp-files').files) fd.append('uploads', f);
      $('imp-status').textContent = 'Uploading and checking…'; $('imp-status').className = 'import-status';
      try {
        const r = await api(`/v3/shelves/${s.id}/files`, {method: 'POST', body: fd});
        $('imp-status').textContent = `Stored ${r.stored.length} file(s). Shelf status: ${r.shelf.status}${r.shelf.missing.length ? ' (missing ' + r.shelf.missing.join('; ') + ')' : ''}.`;
        $('imp-status').className = 'import-status success';
      } catch (e) { $('imp-status').textContent = e.message; $('imp-status').className = 'import-status error'; $('imp-files').value = ''; }
      await loadDirectory();
    }));
  }

  // ------------------------------------------------------------------ reports
  const pipelineName = id => st.pipelines.find(p => p.id === id)?.name || id;
  const moduleName = (pid, mid) => st.pipelines.find(p => p.id === pid)?.modules.find(m => m.id === mid)?.name || mid;
  function groupReports(data, keep) {
    const tree = [];
    for (const t of data.teams) {
      const athletes = data.athletes.filter(a => a.team_id === t.id).map(a => {
        const mine = data.reports.filter(r => r.athlete_id === a.id && keep(r));
        const pipes = {};
        for (const r of mine) { ((pipes[r.pipeline_id] ||= {})[r.module_id] ||= []).push(r); }
        return {a, pipes, n: mine.length};
      });
      tree.push({t, athletes});
    }
    return tree;
  }
  // Report folders: Team -> Athlete -> pipeline type -> longitudinal report, with a folder below it holding
  // one report per baseline file and one for the testing file. Single and AI reports sit beside them.
  const when = r => esc((r.created_at || '').slice(0, 16).replace('T', ' '));
  function reportRow(r, extra = '') {
    const meta = `${when(r)}${r.group_role === 'longitudinal' ? (r.version_id ? ' · longitudinal: ' + esc(currentVersion().name) + ' statistics' : ' · longitudinal: z scores vs baseline') : r.group_role === 'baseline' ? ' · baseline file' : r.group_role === 'testing' ? ' · testing file' : ' · ' + esc(r.role)}`
      + `${r.revision > 1 ? ' · rev ' + r.revision : ''}${r.active ? '' : ' (earlier)'}${r.quality ? ' · quality ' + esc(r.quality) : ''}`
      + `${r.reference ? ` · shown from ${esc(r.reference_of.pipeline_id)}, not recomputed` : ''}${r.source === 'synthetic_fixture' ? ' · SYNTHETIC' : ''}${extra}`;
    const del = r.reference ? '' : `<button type="button" class="danger-icon" data-del-report="${esc(r.report_id)}" title="Delete this report" aria-label="Delete report ${esc(r.title)}">🗑</button>`;
    return `<div class="report-row"><button type="button" class="run-item${st.openReport === r.report_id ? ' active' : ''}" data-report="${esc(r.report_id)}"><strong>${esc(r.title)}</strong><small>${meta}</small></button>${del}</div>`;
  }
  function reportFolderBody(reps, kids) {
    const order = r => r.group_role === 'longitudinal' ? 0 : r.role === 'ai' ? 2 : 1;
    return reps.slice().sort((a, b) => order(a) - order(b)).map(r => {
      const files = (kids[r.report_id] || []).map((f, i) => [f, i]).sort(([a, i], [b, j]) => (a.group_role === 'testing') - (b.group_role === 'testing') || (a.created_at || '').localeCompare(b.created_at || '') || i - j).map(([f]) => f);
      if (!files.length) return reportRow(r);
      const nb = files.filter(f => f.group_role === 'baseline').length, nt = files.length - nb;
      return `<div class="longitudinal">${reportRow(r)}<details class="folder file-folder"${files.some(f => f.report_id === st.openReport) ? ' open' : ''}><summary>▸ Baseline and testing files <small class="small-count">${nb} baseline · ${nt} testing</small></summary><div class="folder-inner">${files.map(f => reportRow(f)).join('')}</div></details></div>`;
    }).join('');
  }
  async function loadReports() {
    if (!st.pipelines.length) await loadPipelines();
    const sel = $('report-filter-pipeline');
    if (sel.options.length === 1) sel.insertAdjacentHTML('beforeend', st.pipelines.filter(p => p.id !== 'P10').map(p => `<option value="${p.id}">${p.hidden ? '' : p.id + ' '}${esc(p.name)}</option>`).join(''));
    if (!st.versions) await loadVersions();
    const data = await api('/v3/reports?include_files=true' + ($('report-filter-history').checked ? '&include_history=true' : '') + (vq() ? '&' + vq() : ''));
    st.reports = data;
    const pf = sel.value, rf = $('report-filter-role').value;
    const kids = {};
    for (const r of data.reports) if (r.parent_id && !r.reference) (kids[r.parent_id] ||= []).push(r);
    // Owner 2026-12-06: AI reports (P10) live only at the bottom of the AI Analysis tab, not in Reports.
    const keep = r => !r.parent_id && r.pipeline_id !== 'P10' && (!pf || r.pipeline_id === pf) && (!rf || r.role === rf);
    const pending = data.pending_jobs;
    $('atlas-pending').hidden = !pending.length; $('atlas-pending').textContent = pending.length;
    $('atlas-jobs').hidden = !pending.length;
    clearTimeout(st.reportsTimer);   // jobs still running (for example a version being built): refresh when they finish
    if (pending.length && !$('view-reports').hidden) st.reportsTimer = setTimeout(() => safe(loadReports), 2500);
    $('atlas-jobs').innerHTML = pending.map(j => `<span class="status">${esc(j.pipeline_id)} ${esc(j.module_id)} · ${esc(j.status.replaceAll('_', ' '))}</span>`).join(' ');
    const tree = groupReports(data, keep);
    $('reports-tree').innerHTML = tree.map(({t, athletes}) => {
      const total = athletes.reduce((n, x) => n + x.n, 0);
      return `<details class="folder team-folder" open><summary><span>▱ ${esc(t.name)} <small class="small-count">${athletes.length} athlete(s) · ${total} report(s)</small></span>
        <button type="button" class="danger-icon" data-del-team="${esc(t.id)}" data-name="${esc(t.name)}" data-athletes="${athletes.length}" title="Delete this team" aria-label="Delete team ${esc(t.name)}">🗑</button></summary><div class="folder-inner">${athletes.map(({a, pipes, n}) => `
      <details class="folder athlete-folder" ${n ? 'open' : ''}><summary><span>♙ ${esc(a.name)} <small class="small-count">${n} report(s)</small></span><button type="button" class="danger-icon" data-del-athlete="${esc(a.id)}" data-name="${esc(a.name)}" title="Delete this athlete with their files, reports and Atlas" aria-label="Delete athlete ${esc(a.name)}">🗑</button></summary><div class="folder-inner">
      ${Object.entries(pipes).sort().map(([pid, mods]) => { const n = Object.values(mods).reduce((k, r) => k + r.length, 0);
        return `<details class="folder pipeline-folder" open><summary>📁 ${esc(pipelineName(pid))} <small class="small-count">${esc(pid)} · ${n} report(s)</small></summary><div class="folder-inner">${
        Object.entries(mods).sort(([a], [b]) => moduleName(pid, a).localeCompare(moduleName(pid, b))).map(([mid, reps]) => `<details class="folder part-folder-r" open><summary>📂 ${esc(moduleName(pid, mid))} <small class="small-count">${reps.length}</small></summary><div class="folder-inner">${reportFolderBody(reps, kids)}</div></details>`).join('')}</div></details>`; }).join('')
      || '<p class="helper">No reports for this athlete.</p>'}</div></details>`).join('') || '<p class="helper">No athletes in this team.</p>'}</div></details>`;
    }).join('') || '<div class="empty">No teams yet. Create one in any pipeline.</div>';
    fillAthletes();
    if (!st.aiStatus) st.aiStatus = await api('/v3/ai/status').catch(() => ({configured: false}));
    if (!$('rc-side').hidden) renderRC();
    if (st.openReport && data.reports.some(r => r.report_id === st.openReport)) showReport(st.openReport);
    else if (st.openReport) { st.openReport = null; $('report-preview').innerHTML = '<div class="empty">Select a report to preview the original HTML.</div>'; }
  }
  function showReport(id) {
    const r = st.reports?.reports.find(x => x.report_id === id); if (!r) return;
    st.openReport = id;
    document.querySelectorAll('#reports-tree [data-report]').forEach(b => b.classList.toggle('active', b.dataset.report === id));
    const download = r.source === 'neurobuddy' ? r.html_url : r.html_url + '?download=true';
    $('report-preview').innerHTML = `<div class="report-meta"><p><strong>${esc(r.title)}</strong></p>
      <p>${esc(r.pipeline_id)} ${esc(pipelineName(r.pipeline_id))} / ${esc(moduleName(r.pipeline_id, r.module_id))} · ${esc(r.role)} · revision ${r.revision}${r.active ? ' (active)' : ' (earlier)'}</p>
      ${r.parent_id ? `<p>Filed under the longitudinal report: <button type="button" class="link-button" data-report="${esc(r.parent_id)}">${esc(st.reports.reports.find(x => x.report_id === r.parent_id)?.title || 'open')}</button></p>` : ''}
      <p>Measured ${esc(r.measurement_date || 'not recorded')} · generated ${esc(r.created_at.slice(0, 19).replace('T', ' '))} · engine ${esc(r.engine_version)} · source ${esc(r.source || '–')} · quality ${esc(r.quality || '–')}</p>
      <div class="actions"><button type="button" class="primary-button small-btn" data-rw-open="${esc(r.report_id)}">Open in the report window</button><a class="secondary-button small-btn" href="${esc(r.html_url)}" target="_blank" rel="noopener">Open original HTML</a><a class="secondary-button small-btn" href="${esc(download)}" download>Download</a><a class="secondary-button small-btn" href="${esc(r.evidence_url)}" target="_blank" rel="noopener">Evidence JSON</a></div></div>
      <iframe class="atlas-frame" title="${esc(r.title)}" sandbox="allow-scripts allow-popups" src="${esc(r.html_url)}"></iframe>`;
  }
  $('report-preview').addEventListener('click', e => {
    const w = e.target.closest('[data-rw-open]'); if (w) { safe(() => openReportWindow(w.dataset.rwOpen, st.reports?.reports)); return; }
    const b = e.target.closest('[data-report]'); if (b) showReport(b.dataset.report);
  });
  $('reports-tree').addEventListener('click', e => {
    const team = e.target.closest('[data-del-team]');
    if (team) {
      e.preventDefault(); e.stopPropagation();
      return safe(async () => {
        if (!confirm(`Delete team "${team.dataset.name}"?\n\nThis permanently deletes its ${team.dataset.athletes} athlete(s), all their uploaded files in every pipeline (EEG included) and every report. This cannot be undone.`)) return;
        await api('/v3/teams/' + team.dataset.delTeam, {method: 'DELETE'});
        await loadReports();
      });
    }
    const del = e.target.closest('[data-del-report]');
    if (del) {
      const r = st.reports?.reports.find(x => x.report_id === del.dataset.delReport); if (!r) return;
      const files = st.reports.reports.filter(x => x.parent_id === r.report_id).length;
      const msg = r.parent_id ? `Delete "${r.title}"?\n\nOnly this file report is removed. The longitudinal report and the uploaded files stay.`
        : `Delete "${r.title}"?\n\nThis removes the report${files ? `, the ${files} baseline and testing file report(s) in its folder` : ''} and its earlier revisions. Uploaded files stay, so you can run it again.`;
      return safe(async () => {
        if (!confirm(msg)) return;
        await api('/v3/reports/' + encodeURIComponent(r.report_id), {method: 'DELETE'});
        await loadReports();
      });
    }
    const b = e.target.closest('[data-report]'); if (b) showReport(b.dataset.report);
  });
  for (const id of ['report-filter-pipeline', 'report-filter-role', 'report-filter-history']) $(id).addEventListener('change', () => safe(loadReports));

  // ------------------------------------------------------------------ statistics chatbot beside the Reports tab
  // Owner 2026-12-12 23:07Z: the Reports tab stays exactly as it was; a chatbot on the side steers the statistics. Each
  // conversation is one version of the Atlas: same teams, athletes and AI analysis, only the statistics layer differs.
  // Picking a conversation in the chat's dropdown opens the same site with that version's statistics.
  st.version = (() => { try { return localStorage.getItem('atlas.version') || 'standard'; } catch (e) { return 'standard'; } })();
  st.rcOpen = (() => { try { return localStorage.getItem('atlas.rcOpen') === '1'; } catch (e) { return false; } })();
  st.rcFull = (() => { try { return localStorage.getItem('atlas.rcFull') === '1'; } catch (e) { return false; } })();
  const store = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  const vq = () => st.version && st.version !== 'standard' ? 'version_id=' + encodeURIComponent(st.version) : '';
  const subj = () => { const v = $('rc-athlete').value; return v.startsWith('team:') ? {team_id: v.slice(5)} : v ? {athlete_id: v} : {}; };
  const subjQ = () => Object.entries(subj()).map(([k, v]) => k + '=' + encodeURIComponent(v)).join('&');
  async function loadVersions() {
    const data = await api('/v3/versions');
    st.versions = data.versions; st.steering = data.steering;
    if (!st.versions.some(v => v.id === st.version)) { st.version = 'standard'; store('atlas.version', 'standard'); }
    $('rc-convo').innerHTML = st.versions.map(v => `<option value="${esc(v.id)}"${v.id === st.version ? ' selected' : ''}>${v.id === 'standard' ? 'Standard Atlas (no conversation)' : esc(v.name)}</option>`).join('');
    renderVersionNow();
  }
  function currentVersion() { return (st.versions || []).find(v => v.id === st.version) || {id: 'standard', name: 'Standard Atlas', summary: []}; }
  function renderVersionNow() {
    const v = currentVersion(), std = v.id === 'standard';
    $('rc-now').innerHTML = std ? 'The site shows the <strong>Standard Atlas</strong>. Start a conversation to make your own version of the statistics.'
      : `The site shows <strong>${esc(v.name)}</strong>: ${esc(v.summary.join('; '))}.`;
    $('rc-tab-version').textContent = std ? '' : ' · ' + v.name;
    $('rc-delete').hidden = std;
    renderBuild();
  }
  // "Build your statistics" (owner 2026-12-13 05:13Z / 05:18Z): plain choices, a family per aspect of performance.
  // Every choice is one the engine runs (the server checks it); toggling it saves this version and rebuilds its reports.
  const FLAG_WORDS = {above_personal_range: 'well above usual', below_personal_range: 'well below usual', within_range_higher: 'a little above usual',
    within_range_lower: 'a little below usual', within_range: 'at usual', hidden: 'hidden', descriptive: 'shown only',
    not_established: 'not enough sessions yet', no_variance: 'no change in earlier sessions', not_available: 'no value'};
  const flagWords = f => FLAG_WORDS[f] || (f || '').replaceAll('_', ' ');
  function renderBuild() {
    const cat = st.steering; if (!cat) return;
    const v = currentVersion(), on = v.on || [], all = v.settings?.all || {};
    // the two Standard choices show as on while nothing else fills their slot for every pipeline
    const isOn = id => on.find(o => o.id === id) || (id === 'compare_usual' && !all.window && {id})
      || (id === 'flags_balanced' && !('threshold_sd' in all) && !all.change_rule && {id});
    const aspect = st.rcAspect;
    $('rc-build-count').textContent = on.length ? `· ${on.length} choice(s) added` : '· nothing added yet';
    $('rc-aspects').innerHTML = cat.aspects.map(a => `<button type="button" class="rc-chip${aspect === a.id ? ' sel' : ''}${isOn('focus_' + a.id) ? ' on' : ''}" data-rc-aspect="${esc(a.id)}" title="${a.pipelines.length ? 'From ' + esc(a.pipelines.join(', ')) : 'No pipeline measures this yet'}">${esc(a.label)}</button>`).join('');
    const A = cat.aspects.find(a => a.id === aspect);
    $('rc-aspect-actions').hidden = !A;
    if (A) {
      const who = () => $('rc-athlete').selectedOptions[0]?.textContent || 'this athlete';
      $('rc-aspect-actions').innerHTML = `<strong>${esc(A.label)}</strong>${A.pipelines.length ? ` <small>(from ${esc(A.pipelines.join(', '))})</small>` : ' <small>(no pipeline measures this yet)</small>'}
        <button type="button" data-rc-ask="${esc(`Suggest a set of graphs and numbers that tell a better story of ${A.label.toLowerCase()} for ${who()}.`)}">📈 Graphs and numbers that tell its story</button>
        <button type="button" data-rc-ask="${esc(`Suggest a different way to compare ${who()}'s earlier sessions with the test for ${A.label.toLowerCase()}.`)}">⚖ A different way to compare it</button>
        <button type="button" data-rc-steer="focus_${esc(A.id)}"${isOn('focus_' + A.id) ? ' class="on"' : ''}>★ ${isOn('focus_' + A.id) ? 'Shown first (press to undo)' : 'Show it first'}</button>`;
    }
    const groups = ['compare', 'graph', 'stat'];
    $('rc-toggles').innerHTML = groups.map(g => `<span class="q-head">${esc(cat.groups[g].toUpperCase())}</span><div class="rc-chips">` + cat.steers.filter(x => x.group === g).map(x => {
      const o = isOn(x.id);
      const val = x.value ? ` <input type="number" class="rc-val" data-rc-val="${esc(x.id)}" min="${x.value.min}" max="${x.value.max}" step="${x.value.integer ? 1 : 0.5}" value="${o?.value ?? x.value.default}" aria-label="${esc(x.value.label)}">` : '';
      return `<span class="rc-chip-wrap"><button type="button" class="rc-chip${o ? ' on' : ''}" data-rc-steer="${esc(x.id)}" title="${esc(x.explain)}">${o ? '✓ ' : ''}${esc(x.label)}${o?.pipeline ? ' (' + esc(o.pipeline) + ')' : ''}</button>${val}</span>`;
    }).join('') + '</div>').join('') + '<p class="helper">Hover a choice to see what it does. Choices apply to every team and athlete in this conversation; the Standard Atlas never changes.</p>';
  }
  async function steer(id) {
    const spec = st.steering.steers.find(x => x.id === id); if (!spec) return;
    if (st.version === 'standard') await newConversation();      // a choice starts a conversation = its own version
    const v = currentVersion(), was = (v.on || []).find(o => o.id === id);
    const input = document.querySelector(`[data-rc-val="${CSS.escape(id)}"]`);
    const value = input ? +input.value : null;
    // a "compare" choice that is on with another number is updated, not switched off
    const remove = !!was && !(spec.value && value != null && value !== was.value);
    await post(`/v3/versions/${encodeURIComponent(v.id)}/steer`, {steers: [{id, value, remove}]});
    const r = await post(`/v3/versions/${encodeURIComponent(v.id)}/run`, {});
    await loadVersions();
    notify(`${remove ? 'Removed' : 'Added'}: ${spec.label}. ${r.jobs.length} report(s) of "${currentVersion().name}" are being rebuilt.`, 'success');
    await loadReports();
  }
  $('rc-build').addEventListener('click', e => {
    const a = e.target.closest('[data-rc-aspect]'), s2 = e.target.closest('[data-rc-steer]'), q = e.target.closest('[data-rc-ask]');
    if (a) { st.rcAspect = st.rcAspect === a.dataset.rcAspect ? null : a.dataset.rcAspect; return renderBuild(); }
    if (s2) return safe(() => steer(s2.dataset.rcSteer));
    if (q) { if (!$('rc-athlete').value) return notify('Choose a team or an athlete first.', 'error'); return safe(() => sendRC(q.dataset.rcAsk)); }
  });
  function fillAthletes() {
    const sel = $('rc-athlete'), open = st.reports?.reports.find(r => r.report_id === st.openReport);
    const keep = sel.value || open?.athlete_id || st.last.rcAthlete || '';
    const teams = st.reports?.teams || [], athletes = st.reports?.athletes || [];
    // every team with all its athletes, in every conversation (owner 2026-12-12 23:20Z); a whole team can be read at once
    sel.innerHTML = '<option value="">Choose a team or an athlete</option>' + teams.map(t => { const mine = athletes.filter(a => a.team_id === t.id);
      return `<optgroup label="${esc(t.name)}"><option value="team:${esc(t.id)}"${mine.length ? '' : ' disabled'}>All ${mine.length} athlete(s) in ${esc(t.name)}</option>${mine.map(a => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join('')}</optgroup>`; }).join('');
    if ([...sel.options].some(o => o.value === keep)) sel.value = keep;
  }
  function setRCOpen(on) {
    st.rcOpen = !!on; store('atlas.rcOpen', st.rcOpen ? '1' : '0');
    const show = st.rcOpen && !$('view-reports').hidden;
    $('rc-side').hidden = !show; $('rc-tab').setAttribute('aria-expanded', String(show));
    document.body.classList.toggle('rc-open', show);
    setRCFull(st.rcFull);
    if (show) safe(async () => { if (!st.versions) await loadVersions(); fillAthletes(); if (!st.rc) await loadRC(true); });
  }
  function setRCFull(on) {
    st.rcFull = !!on; store('atlas.rcFull', st.rcFull ? '1' : '0');
    $('rc-side').classList.toggle('full', st.rcFull);
    const b = $('rc-full'); b.setAttribute('aria-pressed', String(st.rcFull));
    b.textContent = st.rcFull ? '⤡ Side panel' : '⤢ Full window';
    const log = $('rc-log'); log.scrollTop = log.scrollHeight;
  }
  $('rc-tab').addEventListener('click', () => setRCOpen(!st.rcOpen));
  $('rc-close').addEventListener('click', () => setRCOpen(false));
  $('rc-full').addEventListener('click', () => setRCFull(!st.rcFull));
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && st.rcFull && !$('rc-side').hidden) setRCFull(false); });
  async function switchVersion(id) {
    st.version = id; store('atlas.version', id); st.openReport = null; st.rc = null;
    renderVersionNow(); $('rc-convo').value = id;
    await loadReports(); await loadRC(true);
  }
  $('rc-convo').addEventListener('change', () => safe(() => switchVersion($('rc-convo').value)));
  $('rc-athlete').addEventListener('change', () => safe(async () => { remember({rcAthlete: $('rc-athlete').value}); renderRC(); renderBuild(); if (st.rc && !st.rc.turns.length) await loadRC(true); }));
  async function newConversation() {
    const v = await post('/v3/versions', {});
    await loadVersions(); await switchVersion(v.id);
    return v;
  }
  $('rc-new').addEventListener('click', () => safe(newConversation));
  $('rc-delete').addEventListener('click', () => safe(async () => {
    const v = currentVersion(); if (v.id === 'standard') return;
    if (!confirm(`Delete the conversation "${v.name}"?\n\nIts version of the statistics and that version's reports go. Teams, athletes, uploads, the AI analysis and the Standard Atlas stay.`)) return;
    await api('/v3/versions/' + encodeURIComponent(v.id), {method: 'DELETE'});
    await loadVersions(); await switchVersion('standard');
  }));
  async function loadRC(start) {
    const vid = st.version;
    if (vid === 'standard') { st.rc = {turns: [], status: 'idle', categories: {}}; renderRC(); return; }
    let c = await api('/v3/versions/' + encodeURIComponent(vid) + '/chat');
    if (st.version !== vid) return;
    const aid = $('rc-athlete').value;
    if (start && aid && !c.turns.length && c.status !== 'thinking' && st.aiStatus?.configured && !$('rc-side').hidden) {
      try { c = await post(`/v3/versions/${encodeURIComponent(vid)}/chat?${subjQ()}`, {}); }
      catch (e) { c = {...c, status: 'failed', error: e.message}; }
    }
    st.rc = c; renderRC();
    clearTimeout(st.rcTimer);
    if (c.status === 'thinking') st.rcTimer = setTimeout(() => safe(() => loadRC(false)), 2500);
  }
  function proposalHTML(p, i) {
    if (!p) return '';
    const ok = !p.problems.length;
    const label = x => esc(x.label) + (x.value ? ` (${esc(x.value)})` : '') + (x.pipeline ? ` for ${esc(x.pipeline)}` : '');
    return `<div class="rc-proposal"><strong>Suggested change to this version: ${esc(p.name)}</strong>${p.description ? `<p>${esc(p.description)}</p>` : ''}
      <ul>${(p.steers || []).map(x => `<li>${x.remove ? '✕ Remove' : '✓ Add'}: ${label(x)}</li>`).join('') || p.summary.map(x => `<li>${esc(x)}</li>`).join('')}</ul>
      ${p.problems.length ? `<p class="warning-text">The Atlas cannot run: ${esc(p.problems.join(' '))}</p>` : ''}
      <div class="rc-preview" id="rc-preview-${i}"></div>
      <div class="actions"><button type="button" class="secondary-button small-btn" data-rc-preview="${i}"${ok ? '' : ' disabled'}>Preview what changes</button>
      <button type="button" class="primary-button small-btn" data-rc-apply="${i}"${ok ? '' : ' disabled'}>Apply to this version</button>
      <button type="button" class="secondary-button small-btn" data-rc-ask="${esc(RC_NEW_SET)}">↻ Suggest a different set</button></div></div>`;
  }
  function renderRC() {
    const c = st.rc, log = $('rc-log'), aid = $('rc-athlete').value, std = st.version === 'standard';
    const busy = !c || c.status === 'thinking';
    $('rc-send').disabled = busy || !st.aiStatus?.configured || !aid; $('rc-new').disabled = busy;
    if (!st.aiStatus?.configured) { log.innerHTML = '<p class="helper">Configure the AI backend to use the statistics chat.</p>'; $('rc-options').innerHTML = $('rc-questions').innerHTML = ''; return; }
    if (!aid) { log.innerHTML = '<p class="helper">Choose a team or an athlete: Claude reads their statistics (a team athlete by athlete, never pooled). The version you build applies to every team and athlete.</p>'; $('rc-options').innerHTML = $('rc-questions').innerHTML = ''; return; }
    if (!c) { log.innerHTML = '<p class="ai-thinking">Loading…</p>'; return; }
    if (std && !c.turns.length) {
      log.innerHTML = '<p class="helper">Ask a question or press "+ New conversation". Each conversation is its own version of the Atlas: the same site, teams, athletes and AI analysis, with the statistics you steer it to. Pick it again later from the dropdown to open the site in that version.</p>';
      $('rc-options').innerHTML = '<span class="q-head">STEER THE STATISTICS</span>' + ['Which graphs and numbers would tell a better story of fatigue here?', 'Which graphs and numbers would tell a better story of sleep and recovery?', 'Show me a different way to compare the earlier sessions with the test.', 'What can the Atlas not show me yet, and what would it need?'].map(q => `<button type="button" data-rc-ask="${esc(q)}">${esc(q)}</button>`).join('');
      $('rc-questions').innerHTML = ''; return;
    }
    let n = 0;
    log.innerHTML = c.turns.filter(t => !(t.role === 'user' && t.text === 'Start the breakdown.')).map(t => {
      if (t.role === 'user') return `<div class="ai-msg user">${esc(t.text === RC_NEW_SET ? '↻ Show me a new set of options' : t.text)}${t.athlete ? `<small class="rc-who">about ${esc(t.athlete)}</small>` : ''}</div>`;
      const i = n++;
      return `<div class="ai-msg assistant">${t.reply_html}
        ${t.requirements?.length ? `<div class="rc-req"><strong>What this needs that the Atlas does not have yet</strong><ul>${t.requirements.map(r => `<li>${esc(r)}</li>`).join('')}</ul></div>` : ''}
        ${proposalHTML(t.proposal, i)}
        ${t.research?.length ? `<div class="ai-research"><strong>Research behind this answer</strong><ol>${t.research.map(r => `<li><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.short)}</a>: ${esc(r.title)}. <em>${esc(r.journal)}</em></li>`).join('')}</ol></div>` : ''}
        ${t.citation_warnings?.length ? `<p class="warning-text">Removed citations that are not in the checked research library: ${esc(t.citation_warnings.join('; '))}.</p>` : ''}
        ${t.numeric_warnings?.length ? `<p class="warning-text">Numbers not found in this athlete's statistics: ${esc(t.numeric_warnings.join(', '))}. Check them before acting.</p>` : ''}</div>`;
    }).join('')
      + (c.status === 'thinking' ? `<p class="ai-thinking">${c.turns.length <= 1 ? 'Claude is reading every pipeline\'s statistics (about a minute)…' : 'Claude is answering…'}</p>` : '')
      + (c.status === 'failed' ? `<p class="error-text">${esc(c.error || 'The answer failed.')} Send it again.</p>` : '');
    log.scrollTop = log.scrollHeight;
    st.rcProposals = c.turns.filter(t => t.role === 'assistant').map(t => t.proposal);
    const last = [...c.turns].reverse().find(t => t.role === 'assistant');
    $('rc-options').innerHTML = last && !busy ? '<span class="q-head">STEER THE STATISTICS</span>' + last.options.map(o => `<button type="button" data-rc-ask="${esc(o.prompt)}" title="${esc(o.prompt)}">${esc(c.categories[o.category] || o.category)}: ${esc(o.label)}</button>`).join('')
      + `<button type="button" class="rc-new-set" data-rc-ask="${esc(RC_NEW_SET)}" title="Not what you want? Claude suggests a fresh set that does not repeat these">↻ Show me a new set of options</button>` : '';
    $('rc-questions').innerHTML = last && !busy && last.coach_questions.length ? '<span class="q-head">QUESTIONS A COACH COULD ASK</span>' + last.coach_questions.map(q => `<button type="button" data-rc-ask="${esc(q)}">${esc(q)}</button>`).join('') : '';
  }
  const RC_NEW_SET = 'Show me a new set of options.';   // the server expands it with everything already shown
  async function sendRC(text) {
    text = (text || '').trim(); const aid = $('rc-athlete').value; if (!text || !aid) return;
    if (st.version === 'standard') await newConversation();      // the first message starts a new conversation = version
    const vid = st.version;
    let c = await api('/v3/versions/' + encodeURIComponent(vid) + '/chat');
    if (!c.turns.length) {                                        // the breakdown comes first, then the coach's question
      await post(`/v3/versions/${encodeURIComponent(vid)}/chat?${subjQ()}`, {});
      for (let k = 0; k < 120; k++) { await new Promise(r => setTimeout(r, 2500)); c = await api('/v3/versions/' + encodeURIComponent(vid) + '/chat'); st.rc = c; renderRC(); if (c.status !== 'thinking') break; }
    }
    st.rc = await post(`/v3/versions/${encodeURIComponent(vid)}/chat?${subjQ()}`, {message: text});
    $('rc-input').value = ''; renderRC(); await loadRC(false);
  }
  $('rc-form').addEventListener('submit', e => { e.preventDefault(); safe(() => sendRC($('rc-input').value)); });
  $('rc-input').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); safe(() => sendRC($('rc-input').value)); } });
  for (const id of ['rc-options', 'rc-questions']) $(id).addEventListener('click', e => { const b = e.target.closest('[data-rc-ask]'); if (b) safe(() => sendRC(b.dataset.rcAsk)); });
  $('rc-log').addEventListener('click', e => {
    const pv = e.target.closest('[data-rc-preview]'), ap = e.target.closest('[data-rc-apply]'), nq = e.target.closest('[data-rc-ask]');
    if (nq) return safe(() => sendRC(nq.dataset.rcAsk));
    if (pv) return safe(async () => {
      const p = st.rcProposals[+pv.dataset.rcPreview];
      const r = await post('/v3/versions/preview', {...subj(), settings: p.settings});
      const fmt = x => x == null ? '–' : (typeof x === 'number' ? +x.toPrecision(5) : x);
      const adds = (p.steers || []).filter(x => !x.remove && !x.id.startsWith('compare_') && !x.id.startsWith('flags_'));
      $('rc-preview-' + pv.dataset.rcPreview).innerHTML = `<p>Measures marked well above or below usual${subj().team_id ? ' across the team' : ' for this athlete'}: ${r.flagged_standard} in the Standard Atlas, ${r.flagged_version} with this change (${r.compared} measures).</p>`
        + (adds.length ? `<p>After Apply, every report of this version also shows: ${adds.map(x => esc(x.label.toLowerCase())).join(', ')}.</p>` : '')
        + (r.changed.length ? `<div class="table-scroll"><table class="metrics-table"><thead><tr><th>Measure</th><th>Test</th><th>Standard</th><th>With this change</th></tr></thead><tbody>${r.changed.map(x => `<tr><td>${x.athlete && subj().team_id ? esc(x.athlete) + ' · ' : ''}${esc(x.pipeline_id)} ${esc(x.label)}</td><td>${fmt(x.value)} ${esc(x.unit || '')}</td><td>${esc(flagWords(x.standard.flag))}</td><td>${esc(flagWords(x.version.flag))}${x.version.note ? ' · ' + esc(x.version.note) : ''}</td></tr>`).join('')}</tbody></table></div>` : '<p>No measure changes its reading.</p>');
    });
    if (ap) return safe(async () => {
      const p = st.rcProposals[+ap.dataset.rcApply], v = currentVersion();
      if (v.id === 'standard') return;
      await api('/v3/versions/' + encodeURIComponent(v.id), {method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: p.name || v.name, description: p.description, settings: p.settings})});
      const r = await post(`/v3/versions/${encodeURIComponent(v.id)}/run`, {});
      await loadVersions();
      notify(`"${currentVersion().name}" now uses these statistics. ${r.jobs.length} report(s) are being rebuilt for every athlete` + (r.failed.length ? `; ${r.failed.length} could not run: ${r.failed.map(f => f.title + ' (' + f.error + ')').join('; ')}` : '.'), r.failed.length ? 'error' : 'success');
      await loadReports();
    });
  });

  // ------------------------------------------------------------------ side-chat modes (owner 2026-12-13 05:54Z)
  // AI modes (AI Analysis) and layout modes (Guide on the Input tab) share one pattern with the statistics chat: each
  // conversation is one mode, Original is always in the dropdown, the toggles and the chat's Apply only use the
  // server-validated catalogue. The chosen mode is kept per browser; stats versions, AI modes and layouts mix freely.
  const MODE_NEW_SET = 'Show me a new set of options.';
  function modeChat(cfg) {
    const p = cfg.p, $p = id => $(p + '-' + id), S = {mode: 'original', modes: null, cat: null, chat: null, timer: null, proposals: []};
    try { S.mode = localStorage.getItem(cfg.storeKey) || 'original'; } catch (e) {}
    const path = id => cfg.path + (id ? '/' + encodeURIComponent(id) : '');
    const current = () => (S.modes || []).find(m => m.id === S.mode) || {id: 'original', name: 'Original', summary: [], on: [], settings: {}, css: {}};
    async function load() {
      const d = await api(path()); S.modes = d.modes; S.cat = d.catalogue; cfg.onCatalogue?.(d.catalogue);
      if (!S.modes.some(m => m.id === S.mode)) { S.mode = 'original'; store(cfg.storeKey, 'original'); }
      $p('convo').innerHTML = S.modes.map(m => `<option value="${esc(m.id)}"${m.id === S.mode ? ' selected' : ''}>${m.id === 'original' ? esc(cfg.originalLabel) : esc(m.name)}</option>`).join('');
      renderNow(); if (!cfg.keepPreview?.()) cfg.onChange?.(current());
    }
    function renderNow() {
      const m = current(), orig = m.id === 'original';
      $p('now').innerHTML = orig ? cfg.originalText : `${esc(cfg.follows)} <strong>${esc(m.name)}</strong>: ${esc(m.summary.join('; ').replace(/\.$/, ''))}.`;
      $p('delete').hidden = orig;
      if (!S.cat) return;
      const on = new Set(m.on || []);
      $p('build-count').textContent = orig ? '· Original' : `· ${Object.keys(m.settings || {}).length} change(s)`;
      $p('toggles').innerHTML = S.cat.groups.map(g => `<span class="q-head">${esc(g.label.toUpperCase())}${g.one_choice ? '' : ' (pick any)'}</span><div class="rc-chips">`
        + g.choices.map(c => `<button type="button" class="rc-chip${on.has(c.id) ? ' on' : ''}" data-steer="${esc(c.id)}">${on.has(c.id) ? '✓ ' : ''}${esc(c.label)}</button>`).join('') + '</div>').join('')
        + `<p class="helper">A ${esc(cfg.noun)} cannot: ${esc(S.cat.cannot_do.join(' '))}</p>`;
      if ($p('wish')) $p('wish').value = m.settings?.wish || '';
      cfg.renderExtra?.(m);
    }
    async function choose(id) { S.mode = id; store(cfg.storeKey, id); S.chat = null; renderNow(); $p('convo').value = id; cfg.onChange?.(current()); await loadChat(true); }
    async function create(settings) { const m = await post(path(), settings ? {settings} : {}); await load(); await choose(m.id); return m; }
    async function steer(body) {
      if (S.mode === 'original') await create();
      await post(path(S.mode) + '/steer', body);
      cfg.onApply?.(); await load(); notify(`"${current().name}" updated. ${cfg.applied}`, 'success');
    }
    async function loadChat(start) {
      const mid = S.mode;
      if (mid === 'original') { S.chat = {turns: [], status: 'idle', categories: {}}; render(); return; }
      let c = await api(path(mid) + '/chat');
      if (S.mode !== mid) return;
      if (start && !c.turns.length && c.status !== 'thinking' && st.aiStatus?.configured && cfg.visible()) {
        try { c = await post(path(mid) + '/chat', {}); } catch (e) { c = {...c, status: 'failed', error: e.message}; }
      }
      S.chat = c; render();
      clearTimeout(S.timer);
      if (c.status === 'thinking') S.timer = setTimeout(() => safe(() => loadChat(false)), 2500);
    }
    function render() {
      const c = S.chat, log = $p('log'), busy = !c || c.status === 'thinking';
      $p('send').disabled = busy || !st.aiStatus?.configured; $p('new').disabled = busy;
      if (!st.aiStatus?.configured) { log.innerHTML = `<p class="helper">Configure the AI backend to use this chat. The toggles above still work.</p>`; $p('options').innerHTML = $p('questions').innerHTML = ''; return; }
      if (!c) { log.innerHTML = '<p class="ai-thinking">Loading…</p>'; return; }
      if (S.mode === 'original' && !c.turns.length) {
        log.innerHTML = `<p class="helper">${esc(cfg.originalHelp)}</p>` + (cfg.onNew ? '<p><button type="button" class="primary-button" data-pick>⬚ Select an area of the Atlas</button></p>' : '');
        $p('options').innerHTML = `<span class="q-head">${esc(cfg.steerHead)}</span>` + cfg.starters.map(q => `<button type="button" data-ask="${esc(q)}">${esc(q)}</button>`).join('');
        $p('questions').innerHTML = ''; return;
      }
      let n = 0;
      log.innerHTML = c.turns.filter(t => !(t.role === 'user' && t.text === 'Start.')).map(t => {
        if (t.role === 'user') return `<div class="ai-msg user">${esc(t.text === MODE_NEW_SET ? '↻ Show me a new set of options' : t.text)}</div>`;
        const i = n++, pr = t.proposal;
        return `<div class="ai-msg assistant">${t.reply_html}${pr ? `<div class="rc-proposal"><strong>Suggested change to this ${esc(cfg.noun)}: ${esc(pr.name)}</strong>${pr.description ? `<p>${esc(pr.description)}</p>` : ''}
          <ul>${pr.steers.map(x => `<li>${x.remove ? '✕ Remove' : '✓ Add'}: ${esc(x.label)}</li>`).join('')}${pr.wish ? `<li>In your words: "${esc(pr.wish)}"</li>` : ''}${pr.area_changed ? `<li>✎ New look for the area "${esc(pr.area_changed)}"</li>` : ''}${pr.css_changed ? `<li>✎ New look for the whole site: its own styles (${(pr.settings.css || '').length} characters)</li>` : ''}${(pr.ops || []).map(o => `<li>↹ ${esc(o)}</li>`).join('')}</ul>
          ${pr.problems.length ? `<p class="warning-text">A ${esc(cfg.noun)} cannot: ${esc(pr.problems.join(' '))}</p>` : ''}
          <div class="actions">${cfg.preview ? `<button type="button" class="secondary-button small-btn" data-preview="${i}"${pr.problems.length ? ' disabled' : ''}>👁 Preview</button>` : ''}<button type="button" class="primary-button small-btn" data-apply="${i}"${pr.problems.length ? ' disabled' : ''}>Apply to this ${esc(cfg.noun)}</button>
          <button type="button" class="secondary-button small-btn" data-ask="${esc(MODE_NEW_SET)}">↻ Suggest a different set</button></div></div>` : ''}</div>`;
      }).join('') + (c.status === 'thinking' ? '<p class="ai-thinking">Claude is answering…</p>' : '') + (c.status === 'failed' ? `<p class="error-text">${esc(c.error || 'The answer failed.')} Send it again.</p>` : '');
      requestAnimationFrame(() => { log.scrollTop = log.scrollHeight; });
      S.proposals = c.turns.filter(t => t.role === 'assistant').map(t => t.proposal);
      const last = [...c.turns].reverse().find(t => t.role === 'assistant');
      $p('options').innerHTML = last && !busy ? `<span class="q-head">${esc(cfg.steerHead)}</span>` + last.options.map(o => `<button type="button" data-ask="${esc(o.prompt)}" title="${esc(o.prompt)}">${esc(c.categories[o.category] || o.category)}: ${esc(o.label)}</button>`).join('')
        + `<button type="button" class="rc-new-set" data-ask="${esc(MODE_NEW_SET)}">↻ Show me a new set of options</button>` : '';
      $p('questions').innerHTML = last && !busy && last.coach_questions.length ? '<span class="q-head">REQUESTS A COACH COULD MAKE</span>' + last.coach_questions.map(q => `<button type="button" data-ask="${esc(q)}">${esc(q)}</button>`).join('') : '';
    }
    async function send(text) {
      text = (text || '').trim(); if (!text) return;
      if (S.mode === 'original') await create();
      S.chat = await post(path(S.mode) + '/chat', {message: text});
      $p('input').value = ''; render(); await loadChat(false);
    }
    $p('convo').addEventListener('change', () => safe(() => choose($p('convo').value)));
    $p('new').addEventListener('click', () => safe(() => cfg.onNew ? cfg.onNew() : create()));
    $p('delete').addEventListener('click', () => safe(async () => {
      const m = current(); if (m.id === 'original') return;
      if (!confirm(`Delete "${m.name}"? Its conversation goes, and this goes back to Original.`)) return;
      await api(path(m.id), {method: 'DELETE'}); await load(); await choose('original');
    }));
    $p('build').addEventListener('click', e => {
      const b = e.target.closest('[data-steer]'); if (!b) return;
      const id = b.dataset.steer, on = (current().on || []).includes(id);
      safe(() => steer({steers: [{id, remove: on}]}));
    });
    if ($p('wish-save')) $p('wish-save').addEventListener('click', () => safe(() => steer({steers: [], wish: $p('wish').value})));
    $p('form').addEventListener('submit', e => { e.preventDefault(); safe(() => send($p('input').value)); });
    $p('input').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); safe(() => send($p('input').value)); } });
    for (const id of ['options', 'questions', 'log']) $p(id).addEventListener('click', e => {
      const q = e.target.closest('[data-ask]'), ap = e.target.closest('[data-apply]'), pv = e.target.closest('[data-preview]');
      if (e.target.closest('[data-pick]')) return cfg.onNew?.();
      if (q) return safe(() => send(q.dataset.ask));
      if (pv) return cfg.preview(S.proposals[+pv.dataset.preview]);
      if (ap) return safe(async () => {
        const pr = S.proposals[+ap.dataset.apply], m = current(); if (m.id === 'original') return;
        cfg.onApply?.();
        await api(path(m.id), {method: 'PUT', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({name: pr.name || m.name, description: pr.description, settings: pr.settings})});
        await load(); notify(`"${current().name}" saved. ${cfg.applied}`, 'success');
      });
    });
    return {S, current, load, loadChat, render, choose, create, send};
  }

  // AI modes on AI Analysis: the coach chat sends the chosen mode with every message.
  const AM = modeChat({p: 'am', path: '/v3/ai-modes', storeKey: 'atlas.aiMode', noun: 'mode', originalLabel: 'Original (the chat as built)',
    originalText: 'The coach chat runs as built (<strong>Original</strong>). Start a conversation to make a mode: how deep it explains, through which science, what it puts weight on.',
    follows: 'The coach chat follows', applied: 'The coach chat follows it from the next answer.', steerHead: 'STEER THE AI',
    originalHelp: 'Say how the coach chat should explain, or press "+ New conversation". Each conversation is one mode; pick it again later from the dropdown. Original is always there.',
    starters: ['Explain the biology and chemistry behind every finding in depth.', 'Put more weight on what is causing each finding, and the context around it.', 'Write the answers so the athlete can read them directly.', 'Keep answers brief: the three most important points.'],
    visible: () => !$('am-side').hidden,
    onChange: m => { const orig = m.id === 'original'; $('am-tab-mode').textContent = orig ? '' : ' · ' + m.name; $('ai-chat-mode').textContent = orig ? '' : 'mode: ' + m.name; }});
  Object.defineProperty(st, 'aiMode', {get: () => AM.S.mode});
  st.amOpen = (() => { try { return localStorage.getItem('atlas.amOpen') === '1'; } catch (e) { return false; } })();
  st.amFull = false;
  function setAMOpen(on) {
    st.amOpen = !!on; store('atlas.amOpen', st.amOpen ? '1' : '0');
    const show = st.amOpen && !$('view-ai').hidden;
    $('am-side').hidden = !show; $('am-tab').setAttribute('aria-expanded', String(show));
    document.body.classList.toggle('rc-open', show);
    $('am-side').classList.toggle('full', st.amFull);
    if (show) safe(async () => { if (!AM.S.modes) await AM.load(); if (!AM.S.chat) await AM.loadChat(true); });
    else if (!AM.S.modes) safe(AM.load);
  }
  $('am-tab').addEventListener('click', () => setAMOpen(!st.amOpen));
  $('am-close').addEventListener('click', () => setAMOpen(false));
  $('am-full').addEventListener('click', () => { st.amFull = !st.amFull; $('am-side').classList.toggle('full', st.amFull); $('am-full').textContent = st.amFull ? '⤡ Side panel' : '⤢ Full window'; });

  // Layout modes (Guide > Modes on the Input tab): the chosen layout applies to the whole site, in this browser.
  // A layout may carry its own stylesheet (settings.css, sanitised on the server: no url(), @import, script or "<") and
  // page changes on named parts only (settings.ops: move / hide / show / rename a label). No script is ever taken from
  // the chat. After applying, the menu and the Guide must still be usable, or the site goes back to Original by itself.
  // Alt+Shift+O, or ?original=1 in the address, always opens the Original site.
  if (new URLSearchParams(location.search).get('original') === '1') { store('atlas.uiMode', 'original'); store('atlas.uiLayout', 'null'); }
  st.uiRegions = (() => { try { return JSON.parse(localStorage.getItem('atlas.uiRegions') || '{}'); } catch (e) { return {}; } })();
  addEventListener('beforeunload', () => { st.unloading = true; });
  const PICK = new URLSearchParams(location.search).get('pick') === '1' && window.parent !== window;   // the Atlas inside the area picker
  if (PICK) document.documentElement.classList.add('picking');
  function applyOps(ops) {
    for (const o of ops || []) {
      const el = document.querySelector(st.uiRegions[o.target] || '#none'); if (!el) continue;
      if (o.op === 'hide') el.setAttribute('data-ui-hidden', '');
      else if (o.op === 'show') el.removeAttribute('data-ui-hidden');
      else if (o.op === 'text') {
        const tn = [...el.childNodes].reverse().find(n => n.nodeType === 3 && n.textContent.trim());
        if (tn) { if (!tn.uiOrig) tn.uiOrig = tn.textContent; tn.textContent = ' ' + o.text; } else el.textContent = o.text;
      } else if (o.op === 'move') {
        const ref = document.querySelector(st.uiRegions[o.ref] || '#none'); if (!ref || el.contains(ref)) continue;
        ({before: () => ref.before(el), after: () => ref.after(el), start: () => ref.prepend(el), end: () => ref.append(el)})[o.where]();
      }
    }
  }
  function applyLayout(m, opts = {}) {
    const root = document.documentElement, s = m?.settings || {};
    if (st.uiOpsOn && !opts.first && JSON.stringify(s.ops || []) !== JSON.stringify(st.uiOpsOn)) {   // page changes are undone by a fresh page
      const keep = JSON.stringify({id: m?.id || 'original', name: m?.name, settings: s, css: m?.css || {}});
      if (opts.preview) { try { sessionStorage.setItem('atlas.uiPreview', keep); } catch (e) {} } else store('atlas.uiLayout', keep);
      location.reload(); return;
    }
    for (const a of [...root.attributes]) if (a.name.startsWith('data-ui-')) root.removeAttribute(a.name);
    for (const [k, v] of Object.entries(s)) if (k !== 'css' && k !== 'ops') root.setAttribute('data-ui-' + k.replace(/_/g, '-'), Array.isArray(v) ? v.join(' ') : v);
    const css = m?.css || {};
    root.style.setProperty('--ui-zoom', css.zoom || 1);
    if (css.accent) { root.style.setProperty('--accent', css.accent); root.style.setProperty('--accent-hover', css.accent); }
    else { root.style.removeProperty('--accent'); root.style.removeProperty('--accent-hover'); }
    let tag = document.getElementById('ui-mode-css');
    if (!tag) { tag = document.createElement('style'); tag.id = 'ui-mode-css'; document.head.append(tag); }
    tag.textContent = [s.css || '', ...(s.areas || []).map(a => a.css || '')].join('\n');
    if (s.ops?.length) { applyOps(s.ops); st.uiOpsOn = s.ops; } else st.uiOpsOn = null;
    st.uiStart = css.start || null;
    $('ug-tab-mode').textContent = m && m.id !== 'original' ? ' · ' + (opts.preview ? 'preview of ' : '') + m.name : '';
    if (!opts.preview) store('atlas.uiLayout', JSON.stringify({id: m?.id || 'original', name: m?.name, settings: s, css}));
    if (m && m.id !== 'original') setTimeout(() => checkLayout(m, opts), 400);
  }
  function usable(el) {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect(); if (r.width < 8 || r.height < 8) return false;
    const x = Math.min(Math.max(r.left + r.width / 2, 0), innerWidth - 1), y = Math.min(Math.max(r.top + r.height / 2, 0), innerHeight - 1);
    const hit = document.elementFromPoint(x, y);
    return !!hit && (el.contains(hit) || hit.contains(el)) && getComputedStyle(el).visibility !== 'hidden' && +getComputedStyle(el).opacity > 0.2;
  }
  function checkLayout(m, opts, tries = 0) {
    if (!$('entry').hidden || PICK) return;
    const bad = [...document.querySelectorAll('.nav [data-view]')].filter(b => !usable(b)).map(b => b.textContent.trim());
    if (!$('view-intake').hidden && $('ug-side').hidden && !usable($('ug-tab'))) bad.push('the Guide tab');
    if (!bad.length) return contrastCheck(m);
    if (tries < 4) return setTimeout(() => checkLayout(m, opts, tries + 1), 500);   // a moving (revolving, sliding) tab gets a few looks
    notify(`"${m.name}" hid or covered ${bad.join(', ')}, so the site went back to ${opts.preview ? 'the layout before the preview' : 'Original'}.`, 'error');
    if (opts.preview) { st.uiPreview = null; applyLayout(UM.current()); } else safe(() => UM.choose('original'));
  }
  // Readability: text that is too faint against what is behind it (contrast below 3:1) is named, so the coach can ask
  // the chat to fix it or go back to Original. Nothing is changed automatically.
  function lum(c) {
    const m = (c || '').match(/[\d.]+/g); if (!m) return null;
    const [r, g, b] = m.slice(0, 3).map(v => { v = +v / 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return {l: 0.2126 * r + 0.7152 * g + 0.0722 * b, a: m[3] === undefined ? 1 : +m[3]};
  }
  function bgOf(el) {
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) { const c = lum(getComputedStyle(e).backgroundColor); if (c && c.a > 0.5) return c.l; }
    return lum(getComputedStyle(document.body).backgroundColor)?.l ?? 0;
  }
  function contrastCheck(m) {
    const probes = {'page titles': '.view:not([hidden]) h1', 'menu tabs': '.nav-button', 'panel text': '.view:not([hidden]) .panel h2',
      'folders': '.view:not([hidden]) .folder > summary', 'chat messages': '.ai-msg', 'Guide panel': '#ug-side h3', 'buttons': '.view:not([hidden]) .primary-button'};
    const faint = [];
    for (const [name, sel] of Object.entries(probes)) {
      const el = [...document.querySelectorAll(sel)].find(e => e.getClientRects().length); if (!el) continue;
      const fg = lum(getComputedStyle(el).color)?.l, bg = bgOf(el); if (fg == null) continue;
      const ratio = (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05);
      if (ratio < 3) faint.push(name);
    }
    if (faint.length) notify(`"${m.name}": some text is hard to read (${faint.join(', ')}). Ask the chat to fix the contrast, or pick Original.`, 'error');
  }
  document.addEventListener('keydown', e => { if (e.altKey && e.shiftKey && (e.key === 'O' || e.key === 'o')) { store('atlas.uiMode', 'original'); store('atlas.uiLayout', 'null'); location.reload(); } });
  try {   // before the first paint of the views; a preview that needed a fresh page is shown once, the chosen layout stays chosen
    const pv = sessionStorage.getItem('atlas.uiPreview'); sessionStorage.removeItem('atlas.uiPreview');
    if (pv) { st.uiPreview = JSON.parse(pv); applyLayout(st.uiPreview, {first: true, preview: true}); }
    else applyLayout(JSON.parse(localStorage.getItem('atlas.uiLayout') || 'null'), {first: true});
  } catch (e) {}
  const UM = modeChat({p: 'um', path: '/v3/ui-modes', storeKey: 'atlas.uiMode', noun: 'layout', originalLabel: 'Original (the site as built)',
    originalText: 'The site looks as built (<strong>Original</strong>). Start a conversation and describe the site you want: a new theme, a different arrangement, bigger or calmer, renamed tabs. Original is always one click away (or Alt+Shift+O).',
    follows: 'The site uses', applied: 'The site uses it now, in this browser.', steerHead: 'SHAPE THE LAYOUT',
    originalHelp: 'Press "Select an area", drag a box over any part of the Atlas, then describe how it should change. Each conversation is one version of the site; select more areas in the same conversation. Original is always there.',
    starters: ['Give the whole site a clean light theme with square cards.', 'On Reports, put the report preview above the directory and make it full width.', 'Make it feel like a calm dashboard: fewer borders, more space, softer colours.', 'Rename the tabs to Data, Results and AI coach, and open the site on Results.'],
    visible: () => !$('ug-side').hidden && !$('ug-pane-modes').hidden,
    onChange: m => { st.uiPreview = null; applyLayout(m); },
    keepPreview: () => !!st.uiPreview, onApply: () => { st.uiPreview = null; }, onNew: () => openPicker(),
    renderExtra: m => renderAreas(m),
    onCatalogue: c => { st.uiRegions = c.regions || {}; store('atlas.uiRegions', JSON.stringify(st.uiRegions)); },
    preview: pr => { st.uiPreview = {id: 'preview', name: pr.name, settings: pr.settings, css: pr.css_values || {}};
      applyLayout(st.uiPreview, {preview: true}); notify(`Previewing "${pr.name}". Apply keeps it; choosing a conversation in the dropdown, or Alt+Shift+O, ends the preview.`, 'success'); }});
  safe(UM.load);

  // ---- area picker (owner 2026-12-13 07:02Z): the Atlas opens in a window; the coach drags a box over any area (like the
  // Mac screenshot tool), the page finds the element that best matches the box, and the layout chat changes that area.
  function renderAreas(m) {
    const areas = m?.settings?.areas || [], act = m?.settings?.active_area;
    $('um-areas').innerHTML = m && m.id !== 'original' ? `<div class="rc-chips">${areas.map((a, i) => `<span class="rc-chip${i === act ? ' sel' : ''}"><button type="button" class="link-button" data-area-sel="${i}" title="Talk about this area">${i + 1}. ${esc(a.label)}${a.css ? ' ✎' : ''}</button> <button type="button" class="link-button" data-area-show="${i}" title="Show it on the site">👁</button> <button type="button" class="link-button" data-area-del="${i}" title="Remove this area and its changes">✕</button></span>`).join('')}
      <button type="button" class="secondary-button small-btn" data-pick>⬚ Select ${areas.length ? 'another' : 'an'} area</button></div>` : '';
  }
  $('um-areas').addEventListener('click', e => {
    const m = UM.current(), path = '/v3/ui-modes/' + encodeURIComponent(m.id) + '/areas/';
    const sel = e.target.closest('[data-area-sel]'), show = e.target.closest('[data-area-show]'), del = e.target.closest('[data-area-del]');
    if (e.target.closest('[data-pick]')) return openPicker();
    if (sel) return safe(async () => { await post(path + sel.dataset.areaSel + '/select', {}); await UM.load(); notify(`The chat now talks about "${UM.current().settings.areas[+sel.dataset.areaSel].label}".`, 'success'); });
    if (del) return safe(async () => {
      if (!confirm('Remove this area and the changes made to it?')) return;
      await api(path + del.dataset.areaDel, {method: 'DELETE'}); await UM.load();
    });
    if (show) {
      const a = m.settings.areas[+show.dataset.areaShow], h = {intake: 'intake', reports: 'reports', ai: 'ai', eeg: 'library'}[a.page];
      if (st.ugFull) $('ug-full').click();
      if (h && location.hash.slice(1) !== h) location.hash = '#' + h;
      setTimeout(() => { const el = document.querySelector(a.selector); if (!el) return notify('That area is not on this page right now.', 'error');
        el.scrollIntoView({behavior: 'smooth', block: 'center'}); el.classList.remove('ug-spot'); void el.offsetWidth; el.classList.add('ug-spot'); setTimeout(() => el.classList.remove('ug-spot'), 4200); }, 600);
    }
  });
  const PK = {mode: 'select', box: null, el: null};
  function openPicker() {
    const h = location.hash && !['#intake'].includes(location.hash) ? location.hash : '#reports';
    $('pick-frame').src = '/?pick=1' + h;
    $('pick-overlay').hidden = false; document.body.classList.add('pick-open');
    pickMode('select'); pickReset();
  }
  function closePicker() { $('pick-overlay').hidden = true; document.body.classList.remove('pick-open'); $('pick-frame').src = 'about:blank'; }
  function pickMode(mode) {
    PK.mode = mode; $('pick-capture').hidden = mode !== 'select';
    $('pick-select').setAttribute('aria-pressed', String(mode === 'select')); $('pick-browse').setAttribute('aria-pressed', String(mode === 'browse'));
    $('pick-hint').textContent = mode === 'select' ? 'Drag a box over the area you want to change.' : 'Click around the Atlas to reach the page you want, then press Select area.';
  }
  function pickReset() { PK.el = null; $('pick-box').hidden = true; $('pick-confirm').hidden = true; frameDoc()?.querySelectorAll('.pick-mark').forEach(e => e.classList.remove('pick-mark')); }
  const frameDoc = () => { try { return $('pick-frame').contentDocument; } catch (e) { return null; } };
  function iou(r, b) {
    const x = Math.max(0, Math.min(r.right, b.x + b.w) - Math.max(r.left, b.x)), y = Math.max(0, Math.min(r.bottom, b.y + b.h) - Math.max(r.top, b.y));
    const i = x * y; return i / (r.width * r.height + b.w * b.h - i || 1);
  }
  function bestElement(doc, b) {
    let el = doc.elementFromPoint(b.x + b.w / 2, b.y + b.h / 2), best = null, score = 0;
    const skip = new Set([doc.documentElement, doc.body, doc.querySelector('.app'), doc.querySelector('.main')]);
    for (; el && el.nodeType === 1; el = el.parentElement) {
      if (skip.has(el) || el.classList.contains('view')) continue;
      const sc = iou(el.getBoundingClientRect(), b); if (sc > score) { score = sc; best = el; }
    }
    return best;
  }
  function cssPath(el, doc) {
    const esc_ = v => (window.CSS && CSS.escape) ? CSS.escape(v) : v.replace(/[^\w-]/g, '\\$&');
    if (el.id) return '#' + esc_(el.id);
    const parts = [];
    for (let e = el; e && e.nodeType === 1 && e !== doc.body; e = e.parentElement) {
      if (e.id) { parts.unshift('#' + esc_(e.id)); break; }
      let p = e.tagName.toLowerCase();
      const cls = [...e.classList].filter(c => /^[a-z][\w-]*$/i.test(c) && !/^(active|current|open|on|sel|pick-mark|ug-spot)$/.test(c)).slice(0, 2);
      if (cls.length) p += '.' + cls.join('.');
      const sib = e.parentElement ? [...e.parentElement.children].filter(x => x.tagName === e.tagName) : [];
      if (sib.length > 1) p += `:nth-of-type(${sib.indexOf(e) + 1})`;
      parts.unshift(p);
      if (parts.length >= 6) break;
    }
    const sel = parts.join(' > ');
    try { return doc.querySelector(sel) === el ? sel : null; } catch (e) { return null; }
  }
  function areaLabel(el) {
    const h = el.matches('h1,h2,h3,button,label') ? el : el.querySelector('h1,h2,h3,.eyebrow,legend,summary');
    const t = (el.getAttribute('aria-label') || h?.textContent || el.textContent || '').replace(/\s+/g, ' ').trim();
    return (t.slice(0, 50) || el.tagName.toLowerCase()) + (t.length > 50 ? '…' : '');
  }
  function outline(el) {
    const lines = []; let n = 0;
    (function walk(e, d) {
      if (n++ > 80 || d > 4) return;
      const t = e.matches('h1,h2,h3,h4,button,label,summary,.eyebrow,th,legend') ? ' "' + e.textContent.replace(/\s+/g, ' ').trim().slice(0, 40) + '"' : '';
      lines.push('  '.repeat(d) + e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].filter(c => c !== 'pick-mark').map(c => '.' + c).join('') + t);
      for (const c of e.children) if (!['SCRIPT', 'STYLE', 'SVG', 'svg', 'IFRAME'].includes(c.tagName)) walk(c, d + 1);
    })(el, 0);
    return lines.join('\n').slice(0, 4000);
  }
  const pageOf = doc => { const h = (doc.defaultView.location.hash.slice(1) || 'intake').split('/')[0];
    return {intake: 'intake', reports: 'reports', ai: 'ai', pipeline: 'pipeline', library: 'eeg', analysis: 'eeg', advanced: 'eeg', brain: 'eeg'}[h] || 'all'; };
  $('pick-capture').addEventListener('pointerdown', e => {
    pickReset(); const r = $('pick-capture').getBoundingClientRect();
    PK.start = {x: e.clientX - r.left, y: e.clientY - r.top}; $('pick-capture').setPointerCapture(e.pointerId);
  });
  $('pick-capture').addEventListener('pointermove', e => {
    if (!PK.start) return; const r = $('pick-capture').getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    PK.box = {x: Math.min(x, PK.start.x), y: Math.min(y, PK.start.y), w: Math.abs(x - PK.start.x), h: Math.abs(y - PK.start.y)};
    Object.assign($('pick-box').style, {left: PK.box.x + 'px', top: PK.box.y + 'px', width: PK.box.w + 'px', height: PK.box.h + 'px'}); $('pick-box').hidden = false;
  });
  $('pick-capture').addEventListener('pointerup', () => {
    PK.start = null; const doc = frameDoc(); if (!doc || !PK.box || PK.box.w < 12 || PK.box.h < 12) return pickReset();
    const el = bestElement(doc, PK.box), sel = el && cssPath(el, doc);
    if (!el || !sel) { notify('Nothing to select there. Drag over a panel, a title or a list.', 'error'); return pickReset(); }
    PK.el = el; PK.area = {selector: sel, label: areaLabel(el), page: pageOf(doc), outline: outline(el)};
    el.classList.add('pick-mark');
    const r = el.getBoundingClientRect();
    Object.assign($('pick-box').style, {left: r.left + 'px', top: r.top + 'px', width: r.width + 'px', height: r.height + 'px'});
    $('pick-label').textContent = PK.area.label; $('pick-confirm').hidden = false;
  });
  $('pick-select').addEventListener('click', () => pickMode('select'));
  $('pick-browse').addEventListener('click', () => { pickReset(); pickMode('browse'); });
  $('pick-cancel').addEventListener('click', closePicker);
  $('pick-again').addEventListener('click', pickReset);
  $('pick-use').addEventListener('click', () => safe(async () => {
    const a = PK.area; if (!a) return;
    closePicker();
    if (st.ugPane !== 'modes') setUGPane('modes');
    const m = UM.current();
    if (m.id === 'original') { await UM.create({areas: [a], active_area: 0}); return; }      // the chat opens on this area
    await post('/v3/ui-modes/' + encodeURIComponent(m.id) + '/areas', a); await UM.load();
    await UM.send(`I selected the area "${a.label}". What could it look like?`);
  }));
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('pick-overlay').hidden) closePicker(); });

  // Guide (Input tab): UI = questions answered from the site map, with each place's screenshot and "Show me".
  st.ugOpen = (() => { try { return localStorage.getItem('atlas.ugOpen') === '1'; } catch (e) { return false; } })();
  st.ugPane = 'ui'; st.ugFull = false;
  try { if (sessionStorage.getItem('atlas.ugPane') === 'modes') setTimeout(() => setUGPane('modes', true), 0); } catch (e) {}   // after a fresh page for a layout's page changes
  function setUGOpen(on) {
    st.ugOpen = !!on; store('atlas.ugOpen', st.ugOpen ? '1' : '0');
    const show = st.ugOpen && !$('view-intake').hidden;
    $('ug-side').hidden = !show; $('ug-tab').setAttribute('aria-expanded', String(show));
    document.body.classList.toggle('rc-open', show);
    $('ug-side').classList.toggle('full', st.ugFull);
    if (show) safe(async () => {
      if (!st.aiStatus) st.aiStatus = await api('/v3/ai/status').catch(() => ({configured: false}));
      if (st.ugPane === 'ui') await loadGuide(); else { if (!UM.S.modes) await UM.load(); await UM.loadChat(true); }
    });
  }
  function setUGPane(pane, quiet) {
    st.ugPane = pane; try { sessionStorage.setItem('atlas.ugPane', pane); } catch (e) {}
    $('ug-btn-ui').setAttribute('aria-selected', String(pane === 'ui')); $('ug-btn-modes').setAttribute('aria-selected', String(pane === 'modes'));
    $('ug-pane-ui').hidden = pane !== 'ui'; $('ug-pane-modes').hidden = pane !== 'modes';
    if (!quiet) setUGOpen(true); else if (!$('ug-side').hidden) setUGOpen(true);
  }
  $('ug-tab').addEventListener('click', () => setUGOpen(!st.ugOpen));
  $('ug-close').addEventListener('click', () => setUGOpen(false));
  $('ug-btn-ui').addEventListener('click', () => setUGPane('ui'));
  $('ug-btn-modes').addEventListener('click', () => setUGPane('modes'));
  $('ug-full').addEventListener('click', () => { st.ugFull = !st.ugFull; $('ug-side').classList.toggle('full', st.ugFull); $('ug-full').textContent = st.ugFull ? '⤡ Side panel' : '⤢ Full window'; });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    if (st.amFull && !$('am-side').hidden) $('am-full').click();
    if (st.ugFull && !$('ug-side').hidden) $('ug-full').click();
  });
  const GUIDE_STARTERS = ['How do I add a team and its athletes?', 'How do I import the files my athletes sent?', 'Where do I see an athlete\'s reports?', 'How do I get an AI analysis of an athlete?', 'How do I change how the site looks?'];
  async function loadGuide() {
    const c = await api('/v3/ui-guide/chat'); st.guide = c; renderGuide();
    clearTimeout(st.guideTimer);
    if (c.status === 'thinking') st.guideTimer = setTimeout(() => safe(loadGuide), 2500);
  }
  function renderGuide() {
    const c = st.guide, log = $('ug-log'), busy = !c || c.status === 'thinking';
    $('ug-send').disabled = busy || !st.aiStatus?.configured;
    if (!st.aiStatus?.configured) { log.innerHTML = '<p class="helper">Configure the AI backend to ask the Guide.</p>'; $('ug-options').innerHTML = $('ug-questions').innerHTML = ''; return; }
    if (!c) { log.innerHTML = '<p class="ai-thinking">Loading…</p>'; return; }
    log.innerHTML = (c.turns.length ? '' : '<p class="helper">Ask where something is or how to do it. The answer shows each place with a screenshot; "Show me" opens it on the site and highlights it.</p>')
      + c.turns.map(t => t.role === 'user' ? `<div class="ai-msg user">${esc(t.text === MODE_NEW_SET ? '↻ Show me a new set of options' : t.text)}</div>`
        : `<div class="ai-msg assistant">${t.reply_html}${t.steps.length ? `<ol class="ug-steps">${t.steps.map(s => { const pl = c.places[s.place] || {};
          return `<li><strong>${esc(s.label)}</strong><span>${esc(s.text)}</span><img src="${esc(pl.shot)}" alt="Screenshot: ${esc(s.label)}" loading="lazy"><button type="button" class="secondary-button small-btn" data-show="${esc(s.place)}">👁 Show me</button></li>`; }).join('')}</ol>` : ''}</div>`).join('')
      + (c.status === 'thinking' ? '<p class="ai-thinking">Claude is answering…</p>' : '') + (c.status === 'failed' ? `<p class="error-text">${esc(c.error || 'The answer failed.')} Send it again.</p>` : '');
    requestAnimationFrame(() => { log.scrollTop = log.scrollHeight; });
    const last = [...c.turns].reverse().find(t => t.role === 'assistant');
    $('ug-options').innerHTML = busy ? '' : '<span class="q-head">ASK THE GUIDE</span>' + (last ? last.options.map(o => `<button type="button" data-ask="${esc(o.prompt)}" title="${esc(o.prompt)}">${esc(c.categories[o.category] || o.category)}: ${esc(o.label)}</button>`).join('')
      + `<button type="button" class="rc-new-set" data-ask="${esc(MODE_NEW_SET)}">↻ Show me a new set of options</button>` : GUIDE_STARTERS.map(q => `<button type="button" data-ask="${esc(q)}">${esc(q)}</button>`).join(''));
    $('ug-questions').innerHTML = last && !busy && last.coach_questions.length ? '<span class="q-head">QUESTIONS YOU COULD ASK</span>' + last.coach_questions.map(q => `<button type="button" data-ask="${esc(q)}">${esc(q)}</button>`).join('') : '';
  }
  async function sendGuide(text) {
    text = (text || '').trim(); if (!text) return;
    st.guide = await post('/v3/ui-guide/chat', {message: text}); $('ug-input').value = ''; renderGuide(); await loadGuide();
  }
  function showPlace(id) {
    const pl = st.guide?.places?.[id]; if (!pl) return;
    if (st.ugFull) $('ug-full').click();
    if (pl.hash && location.hash.slice(1) !== pl.hash) location.hash = '#' + pl.hash;
    let tries = 0;
    const find = () => {
      const el = document.querySelector(pl.sel);
      if (!el || el.offsetParent === null && el.id !== 'view-library') { if (++tries < 20) return setTimeout(find, 250); notify(`"${st.guide.places[id] ? id : ''}" is not on the screen right now. It may need data first.`, 'error'); return; }
      el.scrollIntoView({behavior: 'smooth', block: 'center'});
      el.classList.remove('ug-spot'); void el.offsetWidth; el.classList.add('ug-spot');
      setTimeout(() => el.classList.remove('ug-spot'), 4200);
    };
    setTimeout(find, 300);
  }
  $('ug-form').addEventListener('submit', e => { e.preventDefault(); safe(() => sendGuide($('ug-input').value)); });
  $('ug-input').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); safe(() => sendGuide($('ug-input').value)); } });
  for (const id of ['ug-options', 'ug-questions', 'ug-log']) $(id).addEventListener('click', e => {
    const q = e.target.closest('[data-ask]'), sh = e.target.closest('[data-show]');
    if (q) return safe(() => sendGuide(q.dataset.ask));
    if (sh) return showPlace(sh.dataset.show);
  });
  $('ug-clear').addEventListener('click', () => safe(async () => { await api('/v3/ui-guide/chat', {method: 'DELETE'}); await loadGuide(); }));

  // ------------------------------------------------------------------ AI analysis
  async function loadAI() {
    if (!st.pipelines.length) await loadPipelines();
    const [data, status] = await Promise.all([api('/v3/reports'), api('/v3/ai/status')]);
    st.reports = data; st.aiStatus = status;
    $('atlas-ai-status').textContent = status.configured ? `AI backend: ${status.provider} (${status.endpoint_host || ''})` : 'AI backend: not configured';
    $('atlas-ai-status').className = status.configured ? 'header-chip' : 'not-connected';
    const tree = groupReports(data, r => r.pipeline_id !== 'P10');
    $('ai-tree').innerHTML = tree.map(({t, athletes}) => `<details class="folder team-folder" open><summary ${dragAttr({kind: 'team', id: t.id})}>▱ ${esc(t.name)}
      <button type="button" class="secondary-button small-btn" data-ai='${esc(JSON.stringify({kind: 'team', id: t.id, label: t.name}))}'>Select team</button></summary><div class="folder-inner">
      ${athletes.filter(x => x.n).map(({a, pipes}) => `<details class="folder athlete-folder" open><summary ${dragAttr({kind: 'athlete', id: a.id})}>♙ ${esc(a.name)}
        <button type="button" class="secondary-button small-btn" data-ai='${esc(JSON.stringify({kind: 'athlete', id: a.id, label: a.name}))}'>Drag all / Select</button></summary><div class="folder-inner">
        ${Object.entries(pipes).sort().map(([pid, mods]) => Object.entries(mods).map(([mid, reps]) => `<div class="group-heading">${esc(pid)} ${esc(moduleName(pid, mid))}</div>` + reps.map(r => `
          <div class="recording" ${dragAttr({kind: 'report', id: r.report_id, pipeline_id: r.pipeline_id, module_id: r.module_id})}><div class="recording-top"><strong>${esc(r.title)}</strong><span class="status">${esc(r.role === 'descriptive' ? 'descriptive' : r.role)}</span></div>
          <small>${esc(r.created_at.slice(0, 16).replace('T', ' '))}${r.pipeline_id === 'P10' ? ' · AI report, excluded from AI input by default' : ''}${r.reference ? ` · same report as ${esc(r.reference_of.pipeline_id)}, counted once` : ''}${r.source === 'synthetic_fixture' ? ' · SYNTHETIC' : ''}</small>
          <div class="actions"><button type="button" class="secondary-button small-btn" data-ai='${esc(JSON.stringify({kind: 'report', id: r.report_id, label: r.title + ' · ' + a.name}))}'>Select</button></div></div>`).join('')).join('')).join('')}
      </div></details>`).join('') || '<p class="helper">No reports yet.</p>'}</div></details>`).join('') || '<div class="empty">No reports yet.</div>';
    renderAISelection();
    renderAIReports();
    if (status.configured) safe(startAutoAll);
    if (!AM.S.modes) safe(AM.load);
    if (!$('am-side').hidden) safe(() => AM.loadChat(true));   // the AI status is known now
  }
  // Owner 2026-12-06: the generated AI report is shown at the bottom of the AI Analysis page.
  // Owner 2026-12-06 22:14Z: the report sits in a drawer on the left that the coach opens; a coach chat sits beside it.
  function renderAIReports(pick) {
    renderChatFolders();
    // Owner 2026-12-14 22:04Z: no coach chat under the folders; a chat opens only from an athlete's folder (window).
    if (!st.aiAthlete) { $('ai-reports-list').innerHTML = ''; $('ai-workspace').hidden = true; st.chatFor = null; document.body.classList.remove('ai-full-open'); return; }
    const ai = (st.reports?.reports || []).filter(r => r.pipeline_id === 'P10' && !r.reference && (!st.aiAthlete || r.athlete_id === st.aiAthlete))
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
    if (!ai.length) { $('ai-reports-list').innerHTML = '<p class="helper">' + (st.aiAthlete ? esc(autoText(st.aiAthlete, 0)) : 'No AI report yet. Select reports above and press Process with AI.') + '</p>'; $('ai-workspace').hidden = true; st.chatFor = null; document.body.classList.remove('ai-full-open'); return; }
    const cur = ai.find(r => r.report_id === pick) || ai.find(r => r.report_id === st.aiShown) || ai[0];
    st.aiShown = cur.report_id;
    $('ai-reports-list').innerHTML = ai.map(r => `<button type="button" class="${r.report_id === cur.report_id ? 'primary-button' : 'secondary-button'} small-btn" data-ai-show="${esc(r.report_id)}">${esc(r.title)} · ${esc(r.created_at.slice(0, 16).replace('T', ' '))}</button>`).join('')
      + ` <a class="secondary-button small-btn atlas-newtab" href="/api/v3/reports/${esc(cur.report_id)}/html" target="_blank" rel="noopener" title="Open this AI report in a new browser tab">Open in a new tab <span aria-hidden="true">↗</span></a>`
      + ` <a class="secondary-button small-btn" href="#schedule/${esc(cur.athlete_id)}" data-acw-close="1" title="This athlete's recommended schedule, made from the AI report and editable">📅 Open schedule in the Scheduling Buddy</a>`
      + ` <button type="button" class="danger-icon" data-ai-del="${esc(cur.report_id)}" title="Delete this AI report" aria-label="Delete this AI report">🗑</button>`;
    $('ai-workspace').hidden = false;
    if (st.aiAthlete) $('acw-meta').textContent = `${ai.length} AI report(s) for this athlete, newest first · showing the one from ${cur.created_at.slice(0, 16).replace('T', ' ')}`;
    setDrawer(st.aiDrawerOpen);
    if (st.aiFull === undefined) { let f = false; try { f = localStorage.getItem('atlas.aiChatFull') === '1'; } catch (e) { /* ignore */ } st.aiFull = f; }
    setChatFull(st.aiFull);
    if (st.chatFor !== cur.report_id) { st.chatFor = cur.report_id; st.chat = null; renderChat(); safe(() => loadChat(true)); }
  }
  function setDrawer(open) {
    st.aiDrawerOpen = !!open;
    const frame = $('ai-report-frame'), btn = $('ai-drawer-toggle');
    $('ai-workspace').classList.toggle('drawer-open', st.aiDrawerOpen);
    btn.setAttribute('aria-expanded', String(st.aiDrawerOpen));
    btn.textContent = st.aiDrawerOpen ? '◀ Close AI report' : '📄 Open AI report';
    frame.hidden = !st.aiDrawerOpen;
    const src = `/api/v3/reports/${encodeURIComponent(st.aiShown || '')}/html`;
    if (st.aiDrawerOpen && st.aiShown && frame.getAttribute('src') !== src) frame.setAttribute('src', src);
  }
  $('ai-drawer-toggle').addEventListener('click', () => setDrawer(!st.aiDrawerOpen));
  // Owner 2026-12-12: "the chatbot should open to a full length context window". The chat is full height by default;
  // Full window puts the chat (and the AI report, when open) over the whole screen. The choice is remembered.
  // Owner 2026-12-14 19:37Z: coach chats by team > athlete; an athlete opens their own chat in a window.
  function renderChatFolders() {
    const box = $('ai-chat-folders'); if (!box) return;
    const data = st.reports || {teams: [], athletes: [], reports: []};
    const ai = (data.reports || []).filter(r => r.pipeline_id === 'P10' && !r.reference);
    const html = (data.teams || []).map(t => {
      const aths = (data.athletes || []).filter(a => a.team_id === t.id);
      if (!aths.length) return '';
      const rows = aths.map(a => {
        const mine = ai.filter(r => r.athlete_id === a.id).sort((x, y) => y.created_at.localeCompare(x.created_at));
        const job = st.autoAll?.[a.id], busy = job && ['queued', 'waiting', 'running'].includes(job.status);
        const info = mine.length ? `${mine.length} AI report(s) · latest ${esc(mine[0].created_at.slice(0, 16).replace('T', ' '))}${busy ? ' · updating with new reports…' : ''}` : esc(autoText(a.id, 0));
        return `<button type="button" class="ai-cf-athlete${st.aiAthlete === a.id ? ' current' : ''}${busy ? ' busy' : ''}" data-ai-chat-athlete="${esc(a.id)}">
          <strong>♙ ${esc(a.name)}</strong><small>${info}</small></button>`;
      }).join('');
      const n = ai.filter(r => aths.some(a => a.id === r.athlete_id)).length;
      return `<details class="folder team-folder" open><summary>▱ ${esc(t.name)} <span class="small-count">${aths.length} athlete(s) · ${n} AI report(s)</span></summary><div class="folder-inner">${rows}</div></details>`;
    }).join('');
    const out = html || '<p class="helper">No teams yet.</p>';
    if (box._html === out) return;   // unchanged: keep the buttons (a click is not lost mid-poll)
    box._html = out; box.innerHTML = out;
  }
  // Automatic AI reports for every athlete (owner 2026-12-14 19:44Z): the server queues each athlete whose AI report is
  // missing or older than their newest pipeline report and writes them one at a time; the page shows progress.
  function autoText(aid, n) {
    if (st.aiOff?.includes(aid)) return 'Left out of AI: no AI report is written';
    const j = st.autoAll?.[aid], has = (st.reports?.reports || []).some(r => r.athlete_id === aid && r.pipeline_id !== 'P10');
    if (j?.status === 'queued') return 'Waiting in line: its AI report is written automatically';
    if (j?.status === 'waiting') return 'Waiting for its pipeline runs to finish, then the AI report is written';
    if (j?.status === 'running') return 'Claude is writing the AI report now (a few minutes)…';
    if (j?.status === 'failed') return 'The automatic AI report failed: ' + (j.error || 'unknown error') + '. It is tried again when new reports arrive.';
    if (!has || j?.status === 'nothing') return 'No finished pipeline reports yet: the AI report is written automatically once there are';
    return n ? '' : (st.aiStatus?.configured ? 'The AI report is written automatically' : 'AI backend not configured');
  }
  async function startAutoAll() {
    const all = await post('/v3/ai/auto-all', {});
    st.autoAll = all.athletes || {}; st.aiOff = all.ai_off || [];
    renderChatFolders(); if (st.aiAthlete) renderAIReports();
    pollAutoAll();
  }
  function pollAutoAll() {
    clearTimeout(st.autoAllTimer);
    const busy = () => Object.values(st.autoAll || {}).some(j => ['queued', 'waiting', 'running'].includes(j.status));
    if (!busy()) return;
    st.autoAllTimer = setTimeout(() => safe(async () => {
      const before = JSON.stringify(Object.entries(st.autoAll || {}).map(([k, v]) => [k, v.status]));
      const all = await api('/v3/ai/auto-all');
      st.autoAll = all.athletes || {}; st.aiOff = all.ai_off || [];
      if (JSON.stringify(Object.entries(st.autoAll).map(([k, v]) => [k, v.status])) !== before) {
        st.reports = await api('/v3/reports');          // a finished AI report appears in the folders and the window
        const pick = st.aiAthlete ? (st.reports.reports || []).filter(r => r.pipeline_id === 'P10' && r.athlete_id === st.aiAthlete)
          .sort((x, y) => y.created_at.localeCompare(x.created_at))[0]?.report_id : undefined;
        renderAIReports(pick);
      } else renderChatFolders();
      pollAutoAll();
    }), 5000);
  }
  const ACW_NODES = ['ai-reports-list', 'ai-workspace'];   // the training protocol moved to the Scheduling Buddy (owner 2026-12-15)
  function openAthleteChat(aid) {
    const data = st.reports || {}, a = (data.athletes || []).find(x => x.id === aid); if (!a) return;
    const t = (data.teams || []).find(x => x.id === a.team_id);
    st.aiAthlete = aid;
    const body = $('acw-body');
    for (const id of ACW_NODES) body.appendChild($(id));
    $('acw-eyebrow').textContent = 'COACH CHAT · ' + (t ? t.name : 'TEAM');
    $('acw-title').textContent = a.name;
    const latest = (data.reports || []).filter(r => r.pipeline_id === 'P10' && !r.reference && r.athlete_id === aid)
      .sort((x, y) => y.created_at.localeCompare(x.created_at))[0];
    renderAIReports(latest?.report_id);
    const dlg = $('ai-chat-window'); if (!dlg.open) dlg.showModal();
  }
  function closeAthleteChat() {
    if (!st.aiAthlete) return;
    st.aiAthlete = null;
    const anchor = $('ai-chat-elsewhere');
    for (const id of ACW_NODES.slice().reverse()) anchor.after($(id));
    anchor.hidden = true;
    renderAIReports();
  }
  $('ai-chat-folders').addEventListener('click', e => { const b = e.target.closest('[data-ai-chat-athlete]'); if (b && !b.disabled) openAthleteChat(b.dataset.aiChatAthlete); });
  $('acw-close').addEventListener('click', () => $('ai-chat-window').close());
  document.addEventListener('click', e => { if (e.target.closest('[data-acw-close]') && $('ai-chat-window').open) $('ai-chat-window').close(); });
  $('ai-chat-window').addEventListener('close', closeAthleteChat);
  function setChatFull(on) {
    st.aiFull = !!on;
    try { localStorage.setItem('atlas.aiChatFull', st.aiFull ? '1' : '0'); } catch (e) { /* private mode */ }
    const full = st.aiFull && !st.aiAthlete;   // the athlete window is already near full screen
    $('ai-workspace').classList.toggle('full', full);
    document.body.classList.toggle('ai-full-open', full && !$('ai-workspace').hidden);
    const b = $('ai-chat-full'); b.setAttribute('aria-pressed', String(st.aiFull));
    b.textContent = st.aiFull ? '⤡ Leave full window' : '⤢ Full window';
    const log = $('ai-chat-log'); log.scrollTop = log.scrollHeight;
  }
  $('ai-chat-full').addEventListener('click', () => { setChatFull(!st.aiFull); if (st.aiFull) $('ai-chat-input').focus(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && st.aiFull && !st.aiAthlete) setChatFull(false); });

  // The ideal training protocol button was removed (owner 2026-12-15 06:13Z): schedules are made and edited in the
  // Scheduling Buddy (v2/schedule.js). The /api/v3/ai/protocol endpoints stay for protocols saved earlier.

  // ------------------------------------------------------------------ coach chat
  async function loadChat(start) {
    const id = st.chatFor; if (!id) return;
    let c = await api('/v3/ai/chat/' + encodeURIComponent(id));
    if (id !== st.chatFor) return;
    if (start && !c.turns.length && c.status !== 'thinking' && st.aiStatus?.configured) c = await post('/v3/ai/chat/' + encodeURIComponent(id), {mode_id: st.aiMode});
    st.chat = c; renderChat();
    clearTimeout(st.chatTimer);
    if (c.status === 'thinking') st.chatTimer = setTimeout(() => safe(() => loadChat(false)), 2500);
  }
  // Owner 2026-12-14: every finding is numbered, the statistical finding first and its plain-English meaning under it;
  // "Putting it all together" uses the same format. Briefings stored before atlas-coach-chat/7 keep their old layout.
  function chatFindings(items, start) {
    return `<ol class="ai-findings" start="${start}">${items.map(f => `<li><p class="ai-stat">${esc(f.statistic)}</p>${f.meaning ? `<p class="ai-meaning"><span>In plain English:</span> ${esc(f.meaning)}</p>` : ''}</li>`).join('')}</ol>`;
  }
  function chatBriefing(t) {
    let n = 1;
    const pipes = (t.pipelines || []).map(p => {
      const f = p.findings || [];
      const body = f.length ? chatFindings(f, n) : `<p class="abn">${esc(p.abnormal || '')}</p><p>${esc(p.interpretation || '')}</p>`;
      n += f.length;
      const title = p.pipeline_id === 'HF' ? 'Health Flo (health markers)' : `${p.pipeline_id} ${p.name}`;   // Health Flo: owner 2026-12-15
      return `<div class="ai-pipe${p.pipeline_id === 'HF' ? ' ai-pipe-health' : ''}"><strong>${esc(title)}</strong>${body}</div>`;
    }).join('');
    const tog = t.together?.length ? `<div class="ai-combined"><strong>Putting it all together</strong>${chatFindings(t.together, 1)}</div>`
      : t.combined ? `<div class="ai-combined"><strong>Putting it all together</strong><p>${esc(t.combined)}</p></div>` : '';
    // Owner 2026-12-15 23:20Z: below Putting it all together, what to do right away and later, based on the readings.
    const actList = (items, head) => items?.length ? `<p class="ai-act-head">${esc(head)}</p><ol class="ai-findings">${items.map(a => `<li><p class="ai-stat">${esc(a.action)}</p>${a.based_on ? `<p class="ai-meaning"><span>Based on:</span> ${esc(a.based_on)}</p>` : ''}</li>`).join('')}</ol>` : '';
    const acts = t.actions && (t.actions.now?.length || t.actions.later?.length)
      ? `<div class="ai-combined ai-actions"><strong>What to do to optimise performance</strong>${actList(t.actions.now, 'Do now (today and this week)')}${actList(t.actions.later, 'In the future (coming weeks and months)')}</div>` : '';
    return pipes + tog + acts;
  }
  function renderChat() {
    const c = st.chat, log = $('ai-chat-log');
    const busy = !c || c.status === 'thinking';
    $('ai-chat-send').disabled = busy || !st.aiStatus?.configured; $('ai-chat-reset').disabled = busy;
    if (!st.aiStatus?.configured) { log.innerHTML = '<p class="helper">Configure the AI backend to use the coach chat.</p>'; $('ai-chat-options').innerHTML = $('ai-chat-questions').innerHTML = ''; return; }
    if (!c) { log.innerHTML = '<p class="ai-thinking">Loading…</p>'; return; }
    log.innerHTML = c.turns.filter(t => !(t.role === 'user' && t.text === 'Start the briefing.')).map(t => t.role === 'user'
      ? `<div class="ai-msg user">${esc(t.text)}</div>`
      : `<div class="ai-msg assistant">${t.mode ? `<small class="am-chip">mode: ${esc(t.mode)}</small>` : ''}${t.reply_html}
          ${chatBriefing(t)}
          ${t.research?.length ? `<div class="ai-research"><strong>Research behind this answer</strong><ol>${t.research.map(r => `<li><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.short)}</a>: ${esc(r.title)}. <em>${esc(r.journal)}</em></li>`).join('')}</ol></div>` : ''}
          ${t.citation_warnings?.length ? `<p class="warning-text">Removed citations that are not in the checked research library: ${esc(t.citation_warnings.join('; '))}.</p>` : ''}
          ${t.numeric_warnings?.length ? `<p class="warning-text">Numbers not found in this athlete's evidence: ${esc(t.numeric_warnings.join(', '))}. They may be dates, event names or general guidance; check them before acting.</p>` : ''}</div>`).join('')
      + (c.status === 'thinking' ? `<p class="ai-thinking">${c.turns.length <= 1 ? 'Claude is reading every pipeline and writing the briefing (about a minute)…' : 'Claude is answering…'}</p>` : '')
      + (c.status === 'failed' ? `<p class="error-text">${esc(c.error || 'The answer failed.')} Send it again.</p>` : '');
    log.scrollTop = log.scrollHeight;
    const last = [...c.turns].reverse().find(t => t.role === 'assistant');
    $('ai-chat-options').innerHTML = last && !busy ? '<span class="q-head">STEER THE CONVERSATION</span>' + last.options.map(o => `<button type="button" data-chat-ask="${esc(o.prompt)}" title="${esc(o.prompt)}">${esc(c.categories[o.category] || o.category)}: ${esc(o.label)}</button>`).join('') : '';
    $('ai-chat-questions').innerHTML = last && !busy && last.coach_questions.length ? '<span class="q-head">QUESTIONS A COACH COULD ASK</span>' + last.coach_questions.map(q => `<button type="button" data-chat-ask="${esc(q)}">${esc(q)}</button>`).join('') : '';
  }
  async function sendChat(text) {
    text = (text || '').trim(); if (!text || !st.chatFor) return;
    st.chat = await post('/v3/ai/chat/' + encodeURIComponent(st.chatFor), {message: text, mode_id: st.aiMode});
    $('ai-chat-input').value = ''; renderChat(); await loadChat(false);
  }
  $('ai-chat-form').addEventListener('submit', e => { e.preventDefault(); safe(() => sendChat($('ai-chat-input').value)); });
  $('ai-chat-input').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); safe(() => sendChat($('ai-chat-input').value)); } });
  for (const id of ['ai-chat-options', 'ai-chat-questions']) $(id).addEventListener('click', e => { const b = e.target.closest('[data-chat-ask]'); if (b) safe(() => sendChat(b.dataset.chatAsk)); });
  $('ai-chat-reset').addEventListener('click', () => safe(async () => {
    if (!confirm('Start a new conversation? The current chat is cleared and the briefing is written again.')) return;
    await api('/v3/ai/chat/' + encodeURIComponent(st.chatFor), {method: 'DELETE'});
    st.chat = null; renderChat(); await loadChat(true);
  }));
  function labelFor(o) {
    if (o.label) return o.label;
    if (o.kind === 'team') return st.reports.teams.find(t => t.id === o.id)?.name || 'Team';
    if (o.kind === 'athlete') return st.reports.athletes.find(a => a.id === o.id)?.name || 'Athlete';
    return st.reports.reports.find(r => r.report_id === o.id)?.title || 'Report';
  }
  function addAI(o) {
    if (!['report', 'athlete', 'team'].includes(o.kind)) throw new Error('Drop a report, an athlete or a team.');
    if (!st.aiItems.some(x => x.kind === o.kind && x.id === o.id)) st.aiItems.push({kind: o.kind, id: o.id, label: labelFor(o)});
    st.aiPackages = null; renderAISelection();
  }
  function renderAISelection() {
    $('ai-selection').innerHTML = st.aiItems.map((x, i) => `<span class="atlas-chip">${esc(x.kind)}: ${esc(x.label)} <button type="button" data-ai-remove="${i}" aria-label="Remove ${esc(x.label)}">×</button></span>`).join('');
    const has = st.aiItems.length > 0;
    $('ai-preview').disabled = !has; $('ai-clear').disabled = !has; $('ai-download').disabled = !st.aiPackages;
    $('ai-process').disabled = !has || !st.aiStatus?.configured;
    $('ai-process').title = st.aiStatus?.configured ? '' : 'Configure the AI backend first (see docs/AI_ANALYSIS_API.md). Preview and download still work.';
  }
  $('ai-reports-list').addEventListener('click', e => {
    const d = e.target.closest('[data-ai-del]');
    if (d) return safe(async () => {
      if (!confirm('Delete this AI report? The pipeline reports it was made from stay.')) return;
      await api('/v3/reports/' + encodeURIComponent(d.dataset.aiDel), {method: 'DELETE'});
      st.aiShown = null; await loadAI();
    });
    const b = e.target.closest('[data-ai-show]'); if (b) renderAIReports(b.dataset.aiShow);
  });
  attachDrop($('ai-drop'), addAI);
  $('ai-tree').addEventListener('click', e => { const b = e.target.closest('[data-ai]'); if (b) { e.preventDefault(); safe(() => addAI(JSON.parse(b.dataset.ai))); } });
  $('ai-selection').addEventListener('click', e => { const b = e.target.closest('[data-ai-remove]'); if (b) { st.aiItems.splice(+b.dataset.aiRemove, 1); st.aiPackages = null; renderAISelection(); } });
  $('ai-clear').addEventListener('click', () => { st.aiItems = []; st.aiPackages = null; $('ai-summary').innerHTML = ''; $('ai-json').hidden = true; renderAISelection(); });
  const aiBody = () => ({items: st.aiItems.map(({kind, id}) => ({kind, id})), date_range_days: +$('ai-range').value || null});
  $('ai-preview').addEventListener('click', () => safe(async () => {
    const r = await post('/v3/ai/preview', aiBody());
    st.aiPackages = r;
    $('ai-summary').innerHTML = r.packages.map(p => `<div class="report-meta"><p><strong>${esc(p.athlete.name)}</strong> · ${p.reports.length} report(s) · ${p.counts.deviations} deviation(s) · ${p.counts.within_range} within range · ${p.counts.descriptive} descriptive</p>
      <p>${p.sections.filter(s => s.pipeline_id !== 'P10').map(s => `<span class="status ${s.reports.length ? (s.deviations.length ? 'fail' : 'ready') : ''}">${esc(s.pipeline_id)} ${s.reports.length ? s.deviations.length + ' dev.' : 'no data'}</span>`).join(' ')}</p>
      ${p.excluded.length ? `<p class="helper">Excluded: ${p.excluded.map(e => esc(e.reason)).join('; ')}</p>` : ''}</div>`).join('');
    $('ai-json').textContent = JSON.stringify(r.packages, null, 2); $('ai-json').hidden = false;
    renderAISelection();
  }));
  $('ai-download').addEventListener('click', () => {
    if (!st.aiPackages) return;
    const blob = new Blob([JSON.stringify(st.aiPackages.packages, null, 2)], {type: 'application/json'});
    const url = URL.createObjectURL(blob), a = document.createElement('a'); a.href = url; a.download = 'atlas-evidence-package.json'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $('ai-process').addEventListener('click', () => safe(async () => {
    $('ai-process').disabled = true;
    const r = await post('/v3/ai/jobs', aiBody());
    $('ai-progress').innerHTML = `<p class="helper">Processing ${r.athletes} athlete(s) independently…</p>`;
    for (;;) {
      const j = await api('/v3/ai/jobs/' + r.id);
      if (!['queued', 'running'].includes(j.status)) {
        const kids = j.result?.children || [];
        $('ai-progress').innerHTML = `<div class="report-meta"><p>AI run ${badge(j.status)}${j.error ? ' · ' + esc(j.error) : ''}</p><ul>${kids.map(c => `<li>${esc(c.athlete_name)}: ${badge(c.status)} ${c.report_id ? `<a class="secondary-button small-btn atlas-newtab" href="/api/v3/reports/${esc(c.report_id)}/html" target="_blank" rel="noopener">Open AI report <span aria-hidden="true">↗</span></a>` : esc(c.error || '')}${c.numeric_warnings?.length ? ` <span class="warning-text">Numbers not in evidence: ${esc(c.numeric_warnings.join(', '))}</span>` : ''}</li>`).join('')}</ul><p class="helper">The AI report is filed under P10 in Reports.</p></div>`;
        const newest = kids.find(c => c.report_id)?.report_id;
        st.reports = await api('/v3/reports'); renderAIReports(newest);
        break;
      }
      await new Promise(res => setTimeout(res, 1500));
    }
    renderAISelection();
  }));

  // ------------------------------------------------------------------ guided intake (owner 2026-12-06 23:05Z, 2026-12-07 01:39Z)
  // A scripted chat that talks the coach through every visible pipeline for one athlete: it asks one question at a
  // time, and the coach answers by typing, with a chip, or with an inline "+" upload box. Answers are written into
  // the SAME entry forms (rendered off screen in the entry dialog) and saved with the same functions as the pipeline
  // pages (saveEntry, saveFileEntry, sendCheckin, /v3/shelves uploads and fixtures, /api/v2 EEG recordings), so the
  // data lands exactly as if it were entered by hand. The pipeline pages themselves are unchanged. No AI calls.
  const INTAKE_STORE = 'atlas.intake';
  const INTAKE_ACTIVE = ['queued', 'running', 'generating_report'];
  class Cancelled extends Error {}
  // Conversations (owner 2026-12-08): one per team (create the team, add its athletes) and one per athlete (the
  // pipeline-by-pipeline prompting). Kept in this browser: {current: key, convos: {'team:<id>' | 'ath:<id>' | 'new': state}}.
  const CONVO_STORE = 'atlas.intake.convos';
  const convoKey = x => x.athlete_id ? `ath:${x.athlete_id}` : x.team_id ? `team:${x.team_id}` : 'new';
  function convoStore() {
    let c = null;
    try { c = JSON.parse(localStorage.getItem(CONVO_STORE) || 'null'); } catch {}
    if (!c) {                                   // the single conversation of earlier versions becomes the first one
      c = {current: 'new', convos: {}};
      try { const old = JSON.parse(localStorage.getItem(INTAKE_STORE) || 'null'); if (old) { c.convos[convoKey(old)] = old; c.current = convoKey(old); } } catch {}
    }
    return c;
  }
  const writeStore = c => { try { localStorage.setItem(CONVO_STORE, JSON.stringify(c)); } catch {} };
  const loadIntakeState = () => { const c = convoStore(); return c.convos[c.current] || null; };
  const saveIntake = () => {
    if (!st.intake || st.noSave) return;              // noSave: the team conversation is importing for one of its athletes
    const {pid, ...keep} = st.intake, c = convoStore(), key = convoKey(keep);
    if (key !== c.current) delete c.convos[c.current];          // 'new' became a team, or a team picked its athlete
    c.convos[key] = keep; c.current = key; writeStore(c);
  };
  const freshConvo = (team, athlete) => ({step: athlete ? 'plan' : team ? 'athlete' : 'team',
    team_id: team?.id || null, team_name: team?.name || '', athlete_id: athlete?.id || null, athlete_name: athlete?.name || '', runs: {}, done: {}, log: []});
  function switchConvo(key, seed) {
    cancelAsk();
    if (st.intake) saveIntake();
    const c = convoStore();
    st.intake = c.convos[key] || seed || freshConvo(null, null);
    st.intake.runs ||= {}; st.intake.done ||= {}; st.intake.log ||= [];
    if (st.intake.log.at(-1)?.ask) st.intake.log.pop();   // the unanswered question is asked again below
    c.current = convoKey(st.intake); c.convos[c.current] = st.intake; writeStore(c);
    renderIntakeLog();
    if (!st.intake.log.length) say('bot', st.intake.athlete_id ? `This is ${athleteName()}'s conversation (team ${st.intake.team_name}). First the instructions for ${athleteName()}, then what they send goes into the pipelines.`
      : st.intake.team_id ? `This is the conversation of team ${st.intake.team_name}. Add its athletes here; then I ask how many baselines will be needed and send the instructions to all of them. Each athlete also has a conversation of their own.` : 'A new team: give it a name, then add its athletes.');
    closeConvoMenu();
    safe(() => intakeGo(st.intake.step, true));
  }
  // The sliding team menu (top right of the Input tab): teams, with their athletes as nested folders.
  async function renderConvoMenu() {
    const [dir, fresh] = await Promise.all([api('/v3/directory'), api('/v3/connectors/new').catch(() => ({athletes: {}}))]);
    const c = convoStore(), cur = c.current;
    const nw = id => fresh.athletes[id] ? ` <span class="convo-new" title="Trials the athlete added that are not imported yet">${fresh.athletes[id]} new</span>` : '';
    const has = k => c.convos[k]?.log?.length ? ' <span class="convo-dot" title="Conversation started">●</span>' : '';
    $('convo-menu-body').innerHTML = `<button type="button" class="primary-button small-btn wide" data-convo="new">+ New team</button>`
      + (dir.teams.length ? dir.teams.map(t => `<div class="convo-team${cur === 'team:' + t.id || t.athletes.some(a => cur === 'ath:' + a.id) ? ' open' : ''}">
          <button type="button" class="convo-team-btn${cur === 'team:' + t.id ? ' current' : ''}" data-convo="team:${esc(t.id)}" data-team="${esc(t.id)}"><span aria-hidden="true">▱</span> ${esc(t.name)}<small>${t.athletes.length} athlete(s)${has('team:' + t.id)}</small></button>
          <div class="convo-athletes">${t.athletes.map(a => `<button type="button" class="convo-ath${cur === 'ath:' + a.id ? ' current' : ''}" data-convo="ath:${esc(a.id)}" data-team="${esc(t.id)}" data-athlete="${esc(a.id)}"><span aria-hidden="true">📁</span> ${esc(a.name)}${has('ath:' + a.id)}${nw(a.id)}</button>`).join('') || '<p class="helper">No athletes yet.</p>'}</div></div>`).join('')
        : '<p class="helper">No teams yet.</p>');
    st.convoDir = dir;
    if (pruneConvos(dir)) switchConvo('new', freshConvo(null, null));
  }
  function closeConvoMenu() { $('convo-menu')?.classList.remove('open'); $('convo-toggle')?.setAttribute('aria-expanded', 'false'); }
  $('convo-toggle')?.addEventListener('click', () => {
    const m = $('convo-menu'), open = !m.classList.contains('open');
    m.classList.toggle('open', open); $('convo-toggle').setAttribute('aria-expanded', String(open));
    if (open) safe(renderConvoMenu);
  });
  $('convo-close')?.addEventListener('click', closeConvoMenu);
  $('convo-menu-body')?.addEventListener('click', e => {
    const b = e.target.closest('[data-convo]'); if (!b) return;
    const key = b.dataset.convo, dir = st.convoDir || {teams: []};
    const team = dir.teams.find(t => t.id === b.dataset.team), ath = team?.athletes.find(a => a.id === b.dataset.athlete);
    if (key === 'new') { const c = convoStore(); delete c.convos.new; writeStore(c); return switchConvo('new', freshConvo(null, null)); }
    switchConvo(key, freshConvo(team, ath));
  });
  // Delete an athlete from anywhere (owner 2026-12-09: teams, athletes, reports and AI reports must all be deletable).
  function forgetConvos(match) {
    const c = convoStore(); let cur = false;
    for (const k of Object.keys(c.convos)) if (match(k)) { delete c.convos[k]; if (k === c.current) cur = true; }
    if (cur) { c.current = 'new'; delete c.convos.new; }       // start clean, not on an older 'new' conversation
    writeStore(c);
    try { localStorage.removeItem(INTAKE_STORE); } catch {}     // the single conversation of earlier versions
    if (cur) { st.intake = null; }
    return cur;
  }
  // Conversations live in this browser, so a team or athlete deleted elsewhere (another tab, the Reports or pipeline
  // page, another browser, a wipe) leaves its chat behind. Owner 2026-12-09: a deleted team's chat must go too, so every
  // conversation whose team or athlete no longer exists on the server is dropped. Returns true if the open one went.
  function pruneConvos(dir) {
    const teams = new Set(dir.teams.map(t => t.id)), aths = new Set(dir.teams.flatMap(t => t.athletes.map(a => a.id)));
    const c = convoStore();
    const gone = Object.entries(c.convos).filter(([, x]) => x && ((x.team_id && !teams.has(x.team_id)) || (x.athlete_id && !aths.has(x.athlete_id)))).map(([k]) => k);
    // no team left at all (everything deleted): an unfinished 'new' conversation is from before, start it over too
    if (!teams.size && (c.convos.new?.log?.length || 0) > 2) gone.push('new');
    if (!gone.length) return false;
    return forgetConvos(k => gone.includes(k));
  }
  async function afterDelete() {
    st.convoDirAt = 0;
    if (!$('view-reports')?.hidden) await loadReports();
    if (st.pipeline && !$('view-pipeline')?.hidden) await loadDirectory();
    if (!$('view-intake')?.hidden) {
      if (!st.intake) switchConvo('new', freshConvo(null, null)); else await refreshConvoList();
    }
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-del-athlete]'); if (!b) return;
    e.preventDefault(); e.stopPropagation();
    safe(async () => {
      if (!confirm(`Delete athlete "${b.dataset.name}"?\n\nThis permanently deletes their files in every pipeline (EEG included), their reports and AI reports, check-ins and their Atlas (link, files, messages). The team stays. This cannot be undone.`)) return;
      await api('/v3/athletes/' + b.dataset.delAthlete, {method: 'DELETE'});
      forgetConvos(k => k === 'ath:' + b.dataset.delAthlete);
      notify(`Athlete "${b.dataset.name}" deleted.`, 'success'); await afterDelete();
    });
  }, true);
  const intakeSteps = () => ['team', 'athlete', 'plan', 'folder', ...st.pipelines.filter(p => !p.hidden).map(p => p.id), 'done'];
  const intakeParts = p => p.modules.filter(x => RUNNABLE.includes(x.status) && x.id !== 'ai_analysis');
  const athleteName = () => st.intake.athlete_name;
  const UPLOAD_ASK = {
    hrv: 'please upload the heart rate data: an RR-interval export (CSV or TXT), a raw single-lead ECG CSV, or a WFDB header (.hea) with its beat annotation file',
    cardio_response: 'please upload the heart rate recording of the heart rate response test',
    vo2max: 'please upload the VO2 max test export from the metabolic cart',
    lactate: 'please upload the lactate step test (stage, power or speed, lactate and heart rate)',
    gait: 'please upload the running video (side view) or the pose CSV',
    sleep_study: 'please upload the overnight sleep study: the PSG EDF file and its hypnogram',
    ppg: 'please upload the pulse waveform (PPG) recording: a CSV with a "# fs_hz:" line and a ppg column, or an Empatica BVP.csv',
    breathing: 'please upload the respiration belt recording: a CSV with a "# fs_hz:" line and a resp column',
    emg: 'please upload the surface EMG recording: a CSV with a "# fs_hz:" line and emg_left_mv / emg_right_mv columns',
    eda: 'please upload the skin conductance (EDA) recording: a CSV with a "# fs_hz:" line and an eda_us column, or an Empatica EDA.csv',
  };
  const HRV_ACCEPT = '.csv,.txt,.tsv,.hea,.ecg,.atr,.qrs,.ann,.ari,.beat';
  const NOUN = {checkin: 'check-ins', intake: 'days of food and body weight', conditions: 'days of conditions', lab_pdf: 'lab reports', recovery_blood: 'lab reports',
    injury_eeg: 'resting EEG recordings', morning_hr: 'morning recordings', event: 'competition results', injury_screen: 'screening sessions'};

  function say(who, text) { const last = st.intake.log.at(-1); if (who === 'bot' && last?.who === 'bot' && last.text === text) return; st.intake.log.push({who, text, at: Date.now()}); if (st.intake.log.length > 300) st.intake.log.splice(0, st.intake.log.length - 300); saveIntake(); renderIntakeLog(); }
  // Owner 2026-12-10: the chat must be legible, spaced and numbered. Each Atlas message is numbered (1, 2, 3...) with
  // its time; your answer sits under it, labelled. Lines become paragraphs, "• " lines a list, links are clickable.
  const msgTime = at => at ? new Date(at).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}) : '';
  const linkify = h => h.replace(/(https?:\/\/[^\s<]+[^\s<.,;:)])/g, '<a href="$1" target="_blank" rel="noopener">$1</a>');
  function msgBody(text) {
    const out = [];
    let list = [];
    const flush = () => { if (list.length) { out.push(`<ul>${list.map(x => `<li>${x}</li>`).join('')}</ul>`); list = []; } };
    for (const line of String(text).split('\n')) {
      const t = line.trim();
      if (!t) { flush(); continue; }
      if (/^[•\-]\s/.test(t)) { list.push(linkify(esc(t.replace(/^[•\-]\s+/, '')))); continue; }
      flush();
      // a long line becomes short paragraphs of two sentences each
      const sents = t.length > 200 ? t.split(/(?<=[.?!])\s+(?=[A-Z0-9"(])/) : [t];
      for (let i = 0; i < sents.length; i += 2) out.push(`<p>${linkify(esc(sents.slice(i, i + 2).join(' ')))}</p>`);
    }
    flush();
    return out.join('');
  }
  function renderIntakeLog() {
    let n = 0;
    $('intake-log').innerHTML = st.intake.log.map(m => {
      const coach = m.who === 'coach';
      if (!coach) n++;
      return `<div class="intake-msg ${coach ? 'coach' : 'bot'}"><div class="intake-msg-head">${coach ? '<span class="intake-who">Your answer</span>' : `<span class="intake-num" aria-label="Message ${n}">${n}</span><span class="intake-who">Atlas</span>`}<time>${esc(msgTime(m.at))}</time></div><div class="intake-msg-body">${msgBody(m.text)}</div></div>`;
    }).join('');
    scrollChat();
  }
  const scrollChat = () => { const s = $('intake-scroll'); s.scrollTop = s.scrollHeight; };

  // ---- ask(): one question, one answer. q = {text, input, min, max, placeholder, chips, multi, upload, optional, widget}
  function ask(q) {
    return new Promise((resolve, reject) => {
      if (st.ask) st.ask.reject(new Cancelled());
      if (q.text) { say('bot', q.text); st.intake.log.at(-1).ask = true; saveIntake(); }
      const done = () => { st.ask = null; $('intake-ask').innerHTML = ''; $('intake-form').hidden = true; };
      st.ask = {q, resolve: (v, shown) => { done(); if (shown !== undefined) say('coach', shown); resolve(v); }, reject: e => { done(); reject(e); }};
      renderAsk();
    });
  }
  const cancelAsk = () => { if (st.ask) st.ask.reject(new Cancelled()); };
  function renderAsk() {
    const q = st.ask.q, box = $('intake-ask');
    const chips = (q.chips || []).map((c, i) => `<button type="button" class="intake-chip${c.primary ? ' primary' : ''}" data-chip="${i}"${['string', 'number'].includes(typeof c.value) ? ` data-value="${esc(c.value)}"` : ''}>${esc(c.label)}</button>`).join('');
    const multi = q.multi ? `<div class="intake-chips">${q.multi.map((c, i) => `<button type="button" class="intake-chip toggle" data-multi="${i}" aria-pressed="false">${esc(c.label)}</button>`).join('')}</div><div class="intake-chips"><button type="button" class="intake-chip primary" data-multi-done="1">Done</button></div>` : '';
    const up = q.upload ? `<label class="intake-plus" title="Add file${q.upload.multiple ? 's' : ''}"><input type="file" data-upload ${q.upload.multiple ? 'multiple' : ''} accept="${esc(q.upload.accept || '')}"><span class="intake-plus-btn" aria-hidden="true">+</span><span>${esc(q.upload.label || 'Add file')}</span></label>` : '';
    box.dataset.field = q.field || '';      // which form field is being asked (also lets tests answer by field)
    box.innerHTML = `${q.widget || ''}${up}${multi}${chips ? `<div class="intake-chips">${chips}</div>` : ''}<p class="import-status" id="intake-ask-status" role="status"></p>`;
    const form = $('intake-form'), input = $('intake-input');
    form.hidden = !q.input;
    if (q.input) {
      input.type = q.input === 'number' ? 'number' : q.input; input.step = q.step || 'any';
      input.min = q.min ?? ''; input.max = q.max ?? ''; input.placeholder = q.placeholder || 'Type your answer';
      input.value = ''; input.maxLength = 300; setTimeout(() => input.focus(), 0);
    }
    if (q.onRender) q.onRender(box);
    scrollChat();
  }
  $('intake-ask').addEventListener('click', e => {
    const a = st.ask; if (!a) return;
    const c = e.target.closest('[data-chip]');
    if (c) { const chip = a.q.chips[+c.dataset.chip]; a.resolve(chip.value, chip.label); return; }
    const t = e.target.closest('[data-multi]');
    if (t) { t.setAttribute('aria-pressed', t.getAttribute('aria-pressed') === 'true' ? 'false' : 'true'); return; }
    if (e.target.closest('[data-multi-done]')) {
      const on = [...$('intake-ask').querySelectorAll('[data-multi][aria-pressed="true"]')].map(b => a.q.multi[+b.dataset.multi]);
      a.resolve(on.map(x => x.value), on.length ? on.map(x => x.label).join(', ') : 'None');
    }
  });
  $('intake-ask').addEventListener('change', e => {
    const a = st.ask; if (!a || !e.target.matches('[data-upload]')) return;
    const files = [...e.target.files]; if (!files.length) return;
    a.resolve(files, files.map(f => f.name).join(', '));
  });

  async function loadIntake() {
    if (!st.pipelines.length) await loadPipelines();
    const [dir, waiting] = await Promise.all([api('/v3/directory').catch(() => null), api('/v3/connectors/new').catch(() => null)]);
    if (waiting) { st.convoNew = waiting.athletes || {}; st.convoNewPipes = waiting.pipelines || {}; }
    if (dir) { if (st.intake) saveIntake(); pruneConvos(dir); st.convoDir = dir; st.convoDirAt = Date.now(); }
    const fresh = !loadIntakeState();
    st.intake = loadIntakeState() || {step: 'team', team_id: null, team_name: '', athlete_id: null, athlete_name: '', runs: {}, done: {}, log: []};
    st.intake.runs ||= {}; st.intake.done ||= {};
    if (!intakeSteps().includes(st.intake.step)) st.intake.step = 'team';
    renderIntakeLog();
    if (fresh) say('bot', 'Hi coach. Make a team here (or pick one), then add its athletes. Each team and each athlete has its own conversation, listed on the left. I ask one thing: how many baselines will be needed. Then you press Send instructions and the athlete gets them as a message in their Atlas. What they add then goes into the pipelines by itself; What went in shows it. In the team conversation the same steps cover every athlete of the team at once, and athletes can add themselves with the team ID.');
    else if (st.intake.step !== 'team') say('bot', `Picking up where we left off: ${st.intake.step === 'athlete' ? 'the athlete' : st.intake.step === 'done' ? 'the summary' : st.intake.step}.`);
    await intakeGo(st.intake.step, true);
    watchIntake();
  }
  // Pipelines that hold data for an athlete (owner 2026-12-12 23:37Z: populated pipelines must show on the side):
  // files already imported into the pipeline's shelves, plus files the athlete added that are not imported yet.
  function pipesOf(athletes) {
    const out = {}, waiting = st.convoNewPipes || {};
    for (const a of athletes) {
      for (const sh of a.shelves || []) {
        const o = out[sh.pipeline_id] ||= {files: 0, shelves: 0, waiting: 0};
        o.shelves += 1; o.files += (sh.files || []).length;
      }
      for (const [pid, n] of Object.entries(waiting[a.id] || {})) (out[pid] ||= {files: 0, shelves: 0, waiting: 0}).waiting += n;
    }
    return Object.keys(out).sort().map(pid => ({pid, ...out[pid]}));
  }
  function pipesHTML(athletes) {
    const rows = pipesOf(athletes);
    if (!rows.length) return '';
    const name = pid => st.pipelines.find(p => p.id === pid)?.name || pid;
    return `<div class="convo-pipes">${rows.map(r => `<a class="convo-pipe" href="#pipeline/${esc(r.pid)}" title="Open ${esc(name(r.pid))}"><span>${esc(r.pid)} ${esc(name(r.pid))}</span><small>${r.files ? `${r.files} file(s)` : ''}${r.files && r.waiting ? ' · ' : ''}${r.waiting ? `<span class="convo-new">${r.waiting} new</span>` : ''}</small></a>`).join('')}</div>`;
  }
  // The left column (owner 2026-12-09): the conversations, team by team with each athlete's conversation inside.
  function renderRail() {
    const dir = st.convoDir || {teams: []}, c = convoStore(), cur = c.current;
    const fresh = st.convoNew || {};
    const nw = id => fresh[id] ? ` <span class="convo-new" title="Files the athlete added that are not imported yet">${fresh[id]} new</span>` : '';
    $('intake-rail').innerHTML = `<div class="eyebrow">CONVERSATIONS</div><button type="button" class="primary-button small-btn wide" data-convo="new">+ New team</button>`
      + (dir.teams.length ? dir.teams.map(t => `<div class="convo-team${cur === 'team:' + t.id || t.athletes.some(a => cur === 'ath:' + a.id) ? ' open' : ''}">
          <button type="button" class="convo-team-btn${cur === 'team:' + t.id ? ' current' : ''}" data-convo="team:${esc(t.id)}" data-team="${esc(t.id)}"><span><span aria-hidden="true">▱</span> ${esc(t.name)}</span><small>${t.athletes.length} athlete(s) <span class="convo-del" role="button" tabindex="0" data-del-team="${esc(t.id)}" data-name="${esc(t.name)}" data-athletes="${t.athletes.length}" title="Delete this team" aria-label="Delete team ${esc(t.name)}">🗑</span></small></button>
          <div class="convo-athletes">${t.athletes.map(a => `<button type="button" class="convo-ath${cur === 'ath:' + a.id ? ' current' : ''}" data-convo="ath:${esc(a.id)}" data-team="${esc(t.id)}" data-athlete="${esc(a.id)}"><span aria-hidden="true">📁</span> ${esc(a.name)}${nw(a.id)}<span class="convo-del" role="button" tabindex="0" data-del-athlete="${esc(a.id)}" data-name="${esc(a.name)}" title="Delete this athlete" aria-label="Delete athlete ${esc(a.name)}">🗑</span></button>${pipesHTML([a])}`).join('') || '<p class="helper">No athletes yet.</p>'}</div></div>`).join('')
        : '<p class="helper">No teams yet.</p>')
      + `<button type="button" class="secondary-button small-btn intake-restart" id="intake-restart">Start this conversation over</button>`;
    $('intake-chip').textContent = athleteName() ? `${st.intake.team_name} · ${athleteName()}` : st.intake.team_name || 'Not started';
    if (!st.convoDirAt || Date.now() - st.convoDirAt > 8000) { st.convoDirAt = Date.now(); safe(refreshConvoList); }
  }
  async function refreshConvoList() {
    const [dir, fresh] = await Promise.all([api('/v3/directory'), api('/v3/connectors/new').catch(() => ({athletes: {}}))]);
    st.convoDir = dir; st.convoNew = fresh.athletes || {}; st.convoNewPipes = fresh.pipelines || {}; st.convoDirAt = Date.now();
    if (pruneConvos(dir)) { if (!$('view-intake')?.hidden) return switchConvo('new', freshConvo(null, null)); }
    renderRail();
  }
  $('intake-rail').addEventListener('click', e => {
    const del = e.target.closest('.convo-del');
    if (del) {
      e.preventDefault(); e.stopPropagation();
      if (del.dataset.delAthlete) return;                       // the document handler deletes athletes
      return safe(async () => {
        if (!confirm(`Delete team "${del.dataset.name}"?\n\nThis permanently deletes its ${del.dataset.athletes} athlete(s), their files in every pipeline, their Atlas and every report and AI report. This cannot be undone.`)) return;
        await api('/v3/teams/' + del.dataset.delTeam, {method: 'DELETE'});
        forgetConvos(k => k === 'team:' + del.dataset.delTeam || (st.convoDir?.teams.find(t => t.id === del.dataset.delTeam)?.athletes || []).some(a => k === 'ath:' + a.id));
        notify(`Team "${del.dataset.name}" deleted.`, 'success'); await afterDelete();
      });
    }
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.convo) {
      const key = b.dataset.convo, dir = st.convoDir || {teams: []};
      const team = dir.teams.find(t => t.id === b.dataset.team), ath = team?.athletes.find(a => a.id === b.dataset.athlete);
      if (key === 'new') { const c = convoStore(); delete c.convos.new; writeStore(c); return switchConvo('new', freshConvo(null, null)); }
      return switchConvo(key, freshConvo(team, ath));
    }
    if (b.id === 'intake-restart') {
      if (!confirm('Clear this conversation and start it again? Nothing already saved is deleted.')) return;
      const x = st.intake, c = convoStore(); delete c.convos[c.current]; writeStore(c); st.intake = null;
      switchConvo(convoKey(x), freshConvo(x.team_id ? {id: x.team_id, name: x.team_name} : null, x.athlete_id ? {id: x.athlete_id, name: x.athlete_name} : null)); return;
    }
    if (b.dataset.go && st.intake.athlete_id && ['team', 'athlete'].includes(b.dataset.go))     // the team's own conversation
      return switchConvo(`team:${st.intake.team_id}`, freshConvo({id: st.intake.team_id, name: st.intake.team_name}, null));
    if (b.dataset.go) safe(() => intakeGo(b.dataset.go, true));
    if (b.dataset.check) openCheck(b.dataset.check);
  });
  // The pipeline's own page in a window, filtered to this athlete: for checking (and, if needed, correcting) what was entered.
  function openCheck(pid) {
    const p = st.pipelines.find(x => x.id === pid); if (!p) return;
    const dlg = $('pipeline-check-dialog');
    $('pc-context').textContent = `CHECK WHAT WAS ENTERED${athleteName() ? ' · ' + athleteName().toUpperCase() : ''}`;
    $('pc-title').textContent = `${p.id} ${p.name}`;
    const q = encodeURIComponent(athleteName() || '');
    const mine = new Set((st.directory?.teams || []).flatMap(t => t.athletes).find(x => x.id === st.intake.athlete_id)?.shelves?.map(x => x.module_id) || []);
    const mid = p.modules.find(m => mine.has(m.id))?.id;     // open on the first part that already has this athlete's data
    $('pc-frame').src = `${location.pathname}?embed=1&q=${q}#${pid === 'P02' ? 'library' : `pipeline/${pid}${mid ? '/' + mid : ''}`}`;
    $('pc-close').onclick = () => dlg.close();
    dlg.onclose = () => { $('pc-frame').src = 'about:blank'; safe(async () => { if (st.pipeline) await loadDirectory(); renderRail(); }); };   // no pipeline chosen yet after a reload
    dlg.showModal();
  }
  const nextStep = step => { const s = intakeSteps(); return s[Math.min(s.indexOf(step) + 1, s.length - 1)]; };

  async function intakeGo(step, announce) {
    cancelAsk();
    const tok = st.intakeTok = (st.intakeTok || 0) + 1;
    st.intake.step = step; st.intake.pid = null; saveIntake();
    $('intake-panel').innerHTML = ''; $('intake-actions').innerHTML = '';
    renderRail();
    try {
      if (step === 'team') await teamStep();
      else if (step === 'athlete') await athleteStep();
      else if (step === 'plan') { $('intake-actions').innerHTML = analyzeBtn(); await planStep(); }
      else if (step === 'folder') {
        $('intake-actions').innerHTML = analyzeBtn();
        const how = await folderStep();
        if (tok !== st.intakeTok) return;
        if (how === 'manual') return intakeGo(st.pipelines.filter(p => !p.hidden)[0].id, true);
        return intakeGo('done', true);
      }
      else if (step === 'done') {
        $('intake-actions').innerHTML = analyzeBtn();
        // new files in the athlete's Atlas since the last import: back to the connector (owner 2026-12-09)
        const n = st.intake.athlete_id ? await api(`/v3/connectors/athletes/${st.intake.athlete_id}/new`).catch(() => null) : null;
        if (n?.total && newSeen[st.intake.athlete_id] !== newSig(n)) { newSeen[st.intake.athlete_id] = newSig(n); return intakeGo('folder', true); }
        return intakeDone(announce);
      }
      else {
        const p = st.pipelines.find(x => x.id === step);
        st.pipeline = p; st.module = {id: '__intake', name: 'Guided intake', adapter: null}; st.intake.pid = p.id;
        $('intake-actions').innerHTML = `<button type="button" class="secondary-button" data-intake="skip">Skip ${esc(p.id)}</button>${analyzeBtn()}`;
        if (p.id !== 'P02') await loadDirectory();      // fills the "saved so far" panel
        await runPipeline(p);
        if (!st.intake.done[p.id]) st.intake.done[p.id] = 'nothing added';
      }
    } catch (e) {
      if (e instanceof Cancelled || tok !== st.intakeTok) return;
      console.error(e);
      const again = await ask({text: `Something went wrong: ${e.message}`, chips: [{label: `Try ${step} again`, value: true, primary: true}, {label: 'Skip it', value: false}]}).catch(() => null);
      if (again === null || tok !== st.intakeTok) return;
      if (again) return intakeGo(step, false);
    }
    if (tok !== st.intakeTok) return;
    await intakeGo(nextStep(step), true);
  }
  $('intake-actions').addEventListener('click', e => {
    if (e.target.closest('[data-intake="analyze"]')) { say('coach', 'Analyze'); safe(analyzeAll); return; }
    if (e.target.closest('[data-intake="new"]')) { newFromAthlete(); return; }
    const b = e.target.closest('[data-intake="skip"]'); if (!b) return;
    const id = st.intake.step;
    say('coach', `Skip ${id}`); st.intake.done[id] = 'skipped';
    safe(() => intakeGo(nextStep(id), true));
  });

  // ---- the athlete's instructions (owner 2026-12-09): one question, the number of baseline files; the instructions for
  // every part the athlete sends are made from it and sent, with the Send instructions button, to the athlete's Atlas.
  const BASELINE_Q = 'How many baselines will be needed?';
  const BASELINE_HELP = 'At least 2. After the baselines comes 1 testing file per round.';
  async function planItems(n) {
    const folder = await api('/v3/connectors/folder');
    return folder.shelves.flatMap(sh => sh.parts.filter(x => ['file', 'export', 'mixed', 'checkin'].includes(x.mode))
      .map(x => ({pipeline_id: sh.id, module_id: x.module_id, baselines: n, conditions: x.condition || ''})));
  }
  const instructionsSummary = (n, items, whom) => `The instructions for ${whom} are ready: ${n} baseline files and then 1 testing file for each of ${items.length} parts in ${[...new Set(items.map(i => i.pipeline_id))].join(', ')}, each with its usual conditions (same protocol, same time of day). They arrive as a message in the athlete's Atlas; no email.`;
  async function instructionsFor(whom, sendLabel) {
    for (;;) {
      const n = await ask({text: `${BASELINE_Q} ${BASELINE_HELP}`,
        input: 'number', min: 2, max: 30, step: 1, integer: true, placeholder: 'Number of baselines', chips: [2, 3, 5, 7].map(k => ({label: String(k), value: k, primary: k === 3}))});
      const items = await planItems(n);
      const go = await ask({text: instructionsSummary(n, items, whom), chips: [{label: sendLabel, value: 'send', primary: true}, {label: 'Change the number', value: 'change'}]});
      if (go === 'send') return {n, items};
    }
  }
  async function planStep() {
    const aid = st.intake.athlete_id, name = athleteName();
    const prev = (await api(`/v3/connectors/athletes/${aid}/instructions`)).instructions;
    if (prev) {
      const keep = await ask({text: `${name}'s instructions were sent on ${prev.created_at.slice(0, 10)}: ${prev.items[0]?.baselines ?? '?'} baseline files and 1 test for each of ${prev.items.length} parts.`,
        chips: [{label: 'Keep them', value: true, primary: true}, {label: 'Send new ones', value: false}]});
      if (keep) return;
    }
    const r = await instructionsFor(name, 'Send instructions');
    const out = await post(`/v3/connectors/athletes/${aid}/instructions`, {items: r.items, note: '', email: null, message: true, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'});
    say('bot', `Sent. ${name} has the instructions as a message in their Atlas.\nThe first time only, give ${name} the link to their Atlas: ${out.link}\n(Folder ID ${out.folder_id}.) Everything you send later appears there.`);
    const c = await ask({text: `Copy ${name}'s link?`, chips: [{label: 'Continue', value: false, primary: true}, {label: `Copy ${name}'s link`, value: true}]});
    if (c) { await navigator.clipboard?.writeText(out.link).catch(() => null); say('bot', 'Copied.'); }
  }
  // ---- the athlete's folder (owner 2026-12-09): the coach sees what is in it and imports everything new in one step;
  // every file goes to its pipeline, then the pipelines run. Typed-only parts (forms) stay for "Enter data myself".
  function filingText(f, name) {
    if (f.held) return `Nothing of ${name} goes into the pipelines right now. ${f.held}`;
    const wait = f.waiting.filter(x => x.person).length + f.out.filter(x => x.state === 'failed').length;
    return `What ${name} adds goes into the pipelines by itself, and new tests are analysed. ${f.filed.length ? `${f.filed.length} item${f.filed.length === 1 ? '' : 's'} went in so far.` : 'Nothing went in yet.'}${wait ? ` ${wait} need${wait === 1 ? 's' : ''} you: open What went in.` : ''}`;
  }
  async function folderStep() {
    const aid = st.intake.athlete_id, name = athleteName();
    for (;;) {
      const [n, f, msg] = await Promise.all([api(`/v3/connectors/athletes/${aid}/new`), api(`/v3/connectors/athletes/${aid}/filings`).catch(() => ({on: false})), api(`/v3/connectors/athletes/${aid}/messages?mark_read=true`).catch(() => ({messages: [], unread: 0}))]);
      if (msg.unread) msg.messages.filter(x => x.sender === 'athlete').slice(-msg.unread).forEach(x => say('bot', `${name} wrote (${x.created_at.slice(0, 16).replace('T', ' ')} UTC): ${x.body}`));
      const how = await ask({text: f.on ? filingText(f, name) : n.total ? `${name} has added files to their Atlas (${n.total} not imported yet). Press Connector to see ${name}'s Atlas, then Import sends everything into the pipelines.`
                                           : `When ${name} has added files to their Atlas, press Connector to see them, then Import sends everything into the pipelines.`,
        chips: [{label: 'Connector', value: 'open', primary: true}, ...(f.on ? [{label: 'What went in', value: 'filed'}] : []), {label: 'Match exercise videos', value: 'pairs'}, {label: `Message ${name}`, value: 'msg'},
                {label: 'Enter data myself', value: 'manual'}, {label: 'Face scan or PIN', value: 'face'}, {label: 'AI use', value: 'ai'}, {label: 'Age and parent', value: 'age'}, {label: 'Sign-up agreement', value: 'signup'}, {label: 'Go to the summary', value: 'done'}]});
      if (how === 'manual' || how === 'done') return how;
      if (how === 'filed') { fiTry(() => openFilings(aid)); continue; }
      if (how === 'pairs') { prTry(() => openPairs(aid)); continue; }
      if (how === 'face') { await faceStep(aid, name); continue; }
      if (how === 'ai') { await aiUseStep(aid, name); continue; }
      if (how === 'age') { await ageStep(aid, name); continue; }
      if (how === 'signup') { await signupStep(aid, name); continue; }
      if (how === 'msg') {
        const text = await ask({text: `Message to ${name} (it appears in their Atlas):`, input: 'text', placeholder: 'Your message', chips: [{label: 'Cancel', value: ''}]});
        if (text) { await post(`/v3/connectors/athletes/${aid}/messages`, {body: text}); say('bot', `Sent to ${name}'s Atlas.`); }
        continue;
      }
      await checkLifts(aid, name);
      if (await openAtlasView(aid, name) === 'import') { await importAll(aid); return 'done'; }
    }
  }
  // Owner 2026-12-10 and 2026-12-25: the athlete opens their Atlas with a face scan (their own consent) or a PIN, their choice.
  // The coach sees which one is set up and can reset it (new phone, scans that no longer match, forgotten PIN); then they choose again.
  async function faceStep(aid, name) {
    const f = await api(`/v3/athletes/${aid}/face-scan`);
    if (!f.lock_on) { say('bot', 'The face scan and PIN lock is switched off on this server: athletes open their Atlas with the link alone.'); return; }
    const what = f.way === 'pin' ? 'PIN' : 'face scan';
    const v = await ask({text: f.way ? `${name} opens their Atlas with a ${what}, set up on ${(f.consent_at || f.pin_at).slice(0, 10)}${f.last_match_at ? `; last used: ${f.last_match_at.slice(0, 16).replace('T', ' ')} UTC` : ''}. ${f.open_sessions ? `${name}'s Atlas is open on ${f.open_sessions} device(s) now.` : `${name}'s Atlas is locked now.`} Reset it if it no longer works or ${name} wants the other way: the next time ${name} opens the link, they choose again.`
      : `${name} has not chosen yet. The first time ${name} opens their link they choose a PIN or a face scan. The face scan needs their consent, and nobody has to use it.`,
      chips: [...(f.way ? [{label: `Reset the ${what}`, value: 'reset'}] : []), {label: 'Back', value: 'back'}]});
    if (v !== 'reset') return;
    await api(`/v3/athletes/${aid}/face-scan`, {method: 'DELETE'});
    say('bot', `Reset. ${name}'s ${what} is deleted and their Atlas is locked; ${name} chooses a PIN or a face scan the next time they open their link.`);
  }
  // Age, and under 18 the company's case by case decision with a parent's written agreement (owner 2026-12-24 and 25). The
  // athlete answers on their own page. Recorded here: the direct conversation with the parent, the signed paper and its choices, or a no.
  // What the athlete agreed to at sign-up (2026-12-25). Read only: a coach cannot agree or sign for an athlete.
  async function signupStep(aid, name) {
    const a = await api(`/v3/athletes/${aid}/signup`);
    if (!a.check_on) { say('bot', 'The sign-up agreement is switched off on this server.'); return; }
    const at = (a.at || '').slice(0, 10);
    const text = {
      none: `${name} has not agreed yet. ${name} is asked the next time they open their link, after the age question. Until ${name} says yes, the AI stays off for them.`,
      paper: `${name} is under 18, so a parent or legal guardian agrees on paper. See Age and parent.`,
      left: `${name} took their agreement back on ${at}. Their page is closed, nothing new can be added and nothing goes to the AI. What is already stored stays until you delete it.`,
      renew: `${name} agreed on ${at}, but the text changed since. ${name} reads and agrees again the next time they open their link.`,
      joined: `${name} agreed on ${at} to share their data with you. AI at sign-up: ${a.ai_at_signup ? 'yes' : 'no'} (the choice now is under AI use). ${name} lives in ${(a.places || [])[0]}${(a.places || []).length > 1 ? ` and also trains in ${a.places.slice(1).join(' and ')}` : ''}.${(a.signed || []).map(s => ` ${s.state} section signed as "${s.name}", version ${s.version}.`).join('')}`}[a.status];
    const v = await ask({text, chips: [...(a.agreements ? [{label: 'Open the signed record', value: 'open'}] : []), {label: 'Back', value: 'back'}]});
    if (v === 'open') window.open(`/api/v3/athletes/${aid}/signup/record`, '_blank', 'noopener');
  }
  async function ageStep(aid, name) {
    const a = await api(`/v3/athletes/${aid}/age`);
    if (!a.check_on) { say('bot', 'The age question is switched off on this server.'); return; }
    const day = s => (s || '').slice(0, 10);
    const text = {
      unknown: `${name} has not been asked yet. The age question comes the next time ${name} opens their link.`,
      adult: `${name} is 18 or over. No parent's agreement is needed.`,
      waiting: `${name} is ${a.under_13 ? 'under 13' : a.age}. Under 18 the company decides case by case: FloLabs Innovations Group talks directly with a parent or legal guardian, decides, and needs their signed agreement. Until that is recorded here, nothing new can be added and nothing goes to the AI.`,
      agreed: `${name} is ${a.age} and may use the app. ${a.talked_by} talked with ${a.talked_with} on ${a.talked_on}. ${a.parent_name} (${a.relation === 'guardian' ? 'legal guardian' : 'parent'}) signed on ${a.signed_on}. Recorded on ${day(a.decided_at)}. Face scan: ${a.face_ok ? 'yes' : 'no'}. The AI choice is under AI use.`,
      declined: `${a.refused_by === 'company' ? 'The company decided no' : 'A parent or legal guardian did not agree, or took the agreement back'} (recorded on ${day(a.decided_at)}). Nothing new can be added and nothing goes to the AI.`}[a.status];
    const minor = ['waiting', 'declined', 'agreed'].includes(a.status);
    const v = await ask({text, chips: [...(minor ? [{label: a.status === 'agreed' ? 'Record a newer agreement' : 'Record the conversation and agreement', value: 'signed'}] : []),
      ...(a.status === 'agreed' ? [{label: 'The parent took it back', value: 'parent'}] : a.status === 'waiting' ? [{label: 'The parent said no', value: 'parent'}] : []),
      ...(['waiting', 'agreed'].includes(a.status) ? [{label: 'The company decided no', value: 'company'}] : []),
      ...(a.status !== 'unknown' ? [{label: 'The date was wrong: ask again', value: 'reset'}] : []), {label: 'Back', value: 'back'}]});
    if (v === 'reset') {
      const sure = await ask({text: `Clear ${name}'s answer${a.status === 'agreed' ? ' and the parent\'s agreement' : ''}? ${name} is asked again on their next visit.`, chips: [{label: 'Clear it', value: true}, {label: 'Cancel', value: false, primary: true}]});
      if (sure) { await api(`/v3/athletes/${aid}/age`, {method: 'DELETE'}); say('bot', 'Cleared.'); }
    } else if (v === 'parent' || v === 'company') {
      const sure = await ask({text: `Record that ${v === 'company' ? 'the company decided no' : a.status === 'agreed' ? 'the parent took the agreement back' : 'the parent said no'}? ${name}'s page closes, nothing new is added, nothing goes to the AI and a face scan is deleted. What is already stored stays until you delete it.`, chips: [{label: 'Record it', value: true}, {label: 'Cancel', value: false, primary: true}]});
      if (sure) { await saveAgreement(aid, {received: false, refused_by: v}); say('bot', 'Recorded.'); }
    } else if (v === 'signed') {
      const yesNo = [{label: 'Yes', value: 'yes'}, {label: 'No', value: 'no'}, {label: 'Cancel', value: ''}], stop = {label: 'Cancel', value: ''};
      const has = await ask({text: `Has FloLabs Innovations Group talked directly with a parent or legal guardian of ${name}, decided yes, and received the signed agreement?${a.under_13 ? ` ${name} is under 13, so stricter US children's privacy rules apply. They also need a time limit for keeping the data, which the app does not have yet. Check with your lawyer before you say yes.` : ''}`, chips: [{label: 'Yes, all three', value: 'yes'}, {label: 'Not yet', value: 'no'}]});
      if (has !== 'yes') { say('bot', `Nothing recorded. ${name}'s page stays closed until all three are done.`); return; }
      const type = (text, placeholder, extra = []) => ask({text, input: 'text', placeholder, chips: [...extra, stop]});
      const talked_with = await type('Which parent or legal guardian did the company talk with? Full name:', 'Full name');
      if (!talked_with) return;
      const talked_by = await type('Who from the company talked with them? Full name:', 'Full name');
      if (!talked_by) return;
      const talked_on = await type('Date of the conversation (year-month-day):', '2026-12-25');
      if (!talked_on) return;
      const who = await type('Now copy the signed paper. Full name of the person who signed:', 'Full name', [{label: talked_with, value: talked_with}]);
      if (!who) return;
      const relation = await ask({text: `Is ${who} a parent or a legal guardian?`, chips: [{label: 'Parent', value: 'parent'}, {label: 'Legal guardian', value: 'guardian'}, stop]});
      if (!relation) return;
      const signed_on = await type('Date next to the signature (year-month-day):', '2026-12-25');
      if (!signed_on) return;
      const birth_month = a.birth_known ? '' : await type(`${name} answered that they are under 13, so the app did not keep the birth month. Copy it from the paper (year-month):`, '2015-06');
      if (!a.birth_known && !birth_month) return;
      const where = await ask({text: `Does ${name} live or train in Washington or Illinois? Each of these states has its own page that the parent also signs.`, chips: [{label: 'Neither', value: 'none'}, {label: 'Washington', value: 'WA'}, {label: 'Illinois', value: 'IL'}, {label: 'Both', value: 'WA,IL'}, stop]});
      if (!where) return;
      const states = where === 'none' ? [] : where.split(',');
      if (states.length) {
        const page = await ask({text: `Is the page for ${states.map(s => ({WA: 'Washington', IL: 'Illinois'})[s]).join(' and ')} signed?${states.includes('WA') ? ' On the Washington page both answers, collecting and sharing, have to be yes.' : ''}${states.includes('IL') ? ' On the Illinois page a no to the face scan is fine: the athlete uses a PIN.' : ''}`, chips: [{label: 'Yes', value: 'yes'}, {label: 'Not yet', value: 'no'}]});
        if (page !== 'yes') { say('bot', `Nothing recorded. ${name}'s page stays closed until that page is signed.`); return; }
      }
      const ai = await ask({text: `Did they say yes to AI for ${name}? If the paper does not say, choose No.`, chips: yesNo});
      if (!ai) return;
      const face = await ask({text: 'Did they say yes to the face scan? If the paper does not say, choose No.', chips: yesNo});
      if (!face) return;
      const r = await saveAgreement(aid, {received: true, company_agreed: true, company_has_paper: true, talked_with, talked_by, talked_on, parent_name: who, relation, signed_on, birth_month, states, state_pages_signed: states.length > 0, ai: ai === 'yes', face: face === 'yes'}).catch(e => ({error: e.message}));
      say('bot', r.error ? `Not saved. ${r.error}` : `Recorded. ${name}'s page is open now. AI: ${ai}. Face scan: ${face}${face === 'no' ? ` (${name} uses a PIN)` : ''}. The paper itself stays with the company, not in the app.`);
    }
  }
  const saveAgreement = (aid, body) => api(`/v3/athletes/${aid}/age/agreement`, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  // Leave one athlete out of AI (2026-12-24). The athlete can also do it on their own page; what they switched off
  // themselves only they can switch on again.
  async function aiUseStep(aid, name) {
    const p = await api(`/v3/athletes/${aid}/privacy`);
    const own = p.ai_off && p.set_by === 'athlete', byParent = p.ai_off && p.set_by === 'parent';
    const v = await ask({text: p.held ? `Nothing about ${name} is sent to the AI right now. ${p.held}` : own ? `${name} left themselves out of AI on ${p.updated_at.slice(0, 10)}. Nothing about ${name} is sent to the AI. Only ${name} can switch it on again, on their own page.`
      : byParent ? `A parent or legal guardian left ${name} out of AI on ${p.updated_at.slice(0, 10)}. While ${name} is under 18 it can only change with a newer signed agreement, under Age and parent.`
      : p.ai_off ? `${name} is left out of AI (set by a coach on ${p.updated_at.slice(0, 10)}). Nothing about ${name} is sent to the AI.`
      : `AI is on for ${name}: their results can go into AI reports and coach chats. If ${name} asks not to have AI used, leave them out here. The pipelines and their reports keep working.`,
      chips: [...(p.held || own || byParent ? [] : [p.ai_off ? {label: `Use AI for ${name} again`, value: 'on'} : {label: `Leave ${name} out of AI`, value: 'off'}]), {label: 'Back', value: 'back'}]});
    if (v !== 'on' && v !== 'off') return;
    await api(`/v3/athletes/${aid}/privacy`, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ai_off: v === 'off'})});
    say('bot', v === 'off' ? `Done. Nothing about ${name} is sent to the AI from now on. AI reports written before stay until you delete them.` : `AI is on for ${name} again.`);
  }
  // The connector (owner 2026-12-09): the athlete's Atlas as the athlete sees it, read only, with one Import button.
  async function openAtlasView(aid, name) {
    const n = await api(`/v3/connectors/athletes/${aid}/new`);
    return openAtlasDialog(`${name}'s Atlas`, `/api/v3/connectors/athletes/${aid}/atlas-view?t=${Date.now()}`,
      n.total ? `${n.total} item(s) not imported yet${n.parts.length ? ` in ${[...new Set(n.parts.map(x => x.pipeline_id))].join(', ')}` : ''}.` : 'Nothing new to import yet.', n.total);
  }
  function openAtlasDialog(title, url, countText, total) {
    const dlg = $('atlas-view-dialog');
    $('av-title').textContent = title;
    $('av-frame').src = url;
    $('av-count').textContent = countText;
    $('av-import').disabled = !total;
    $('av-import').textContent = total ? `Import everything (${total})` : 'Import';
    return new Promise(resolve => {
      let out = 'close';
      $('av-import').onclick = () => { out = 'import'; dlg.close(); };
      $('av-close').onclick = () => dlg.close();
      dlg.onclose = () => { $('av-frame').src = 'about:blank'; resolve(out); };
      dlg.showModal();
    });
  }
  // A later round from a connected app (owner 2026-12-10: runs arrive by themselves): the baselines are already on file,
  // so the newest new session is the test. -> [event, sessions] whose baselines on file are >= 2, or null.
  const slugJS = x => String(x).toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40);
  async function laterRound(aid, pid, mid, kind, all, setting) {
    const dir = await api(`/v3/directory?pipeline_id=${pid}`).catch(() => null);
    const onFile = (dir?.teams || []).flatMap(t => t.athletes).find(a => a.id === aid)?.shelves?.filter(s => s.module_id === mid && s.role === 'baseline') || [];
    if (!all.length) return null;
    if (kind === 'sleep') return onFile.filter(s => s.protocol === `night_${setting}`).length >= 2 ? ['', all, onFile.length] : null;
    if (kind !== 'activity') return null;
    const byEvent = {};
    all.forEach(i => { if (i.suggested_event) (byEvent[i.suggested_event] ||= []).push(i); });
    const fit = Object.entries(byEvent).map(([ev, xs]) => [ev, xs, onFile.filter(s => s.protocol === `${xs[0].summary?.sport}_${slugJS(ev)}`.slice(0, 40)).length])
      .filter(x => x[2] >= 2).sort((x, y) => String(y[1][0].date).localeCompare(String(x[1][0].date)));
    return fit[0] || null;
  }
  async function importAll(aid, quiet) {
    const name = athleteName();
    if (!quiet) say('coach', 'Import everything');
    const got = await post(`/v3/connectors/athletes/${aid}/filings/now`, {}), done = {};
    got.now.forEach(x => { const m = st.pipelines.find(q => q.id === x.pipeline_id)?.modules.find(q => q.id === x.module_id), k = `${x.pipeline_id} ${m?.name || x.module_id}`; done[k] = (done[k] || 0) + 1; st.intake.done[x.pipeline_id] = 'added'; });
    const left = got.waiting.filter(x => x.person).map(x => `${x.name} (${x.part}): ${x.why}`).concat(got.refused.map(x => `${x.name}: ${x.why}`));
    st.intake.pid = null; saveIntake(); renderRail();
    // what is still in the folder now is not asked again at the summary; "New from the athlete" still offers it
    const now = await api(`/v3/connectors/athletes/${aid}/new`).catch(() => null);
    if (now?.total) newSeen[aid] = newSig(now);
    say('bot', `Imported from ${name}'s Atlas:\n${Object.entries(done).map(([k, n]) => `• ${k}: ${n}`).join('\n') || '• nothing'}${left.length ? `\nStill waiting:\n${left.map(x => `• ${x}`).join('\n')}` : ''}\nThe analysis runs by itself now. The reports appear in Reports.`);
    await autoAI(aid, name);
  }
  // Owner 2026-12-09: the reports go to AI Analysis by themselves. The server waits until every run of the athlete has
  // finished, then makes the AI report (the same one as the Generate button); this chat only says when it is ready.
  async function autoAI(aid, name) {
    const r = await post(`/v3/ai/auto/${aid}`, {}).catch(e => ({status: 'error', error: e.message}));
    if (r.status === 'not_configured') { say('bot', 'The AI report is not made automatically: the AI is not set up on this server.'); return; }
    if (r.status === 'ai_off') { say('bot', `${name} is left out of AI, so no AI report is made. The pipeline reports are in Reports.`); return; }
    if (!['waiting', 'running'].includes(r.status)) { say('bot', `The AI report did not start. ${r.error || ''} You can press Make the AI report again on the athlete's summary.`.trim()); return; }
    say('bot', `When every report of ${name} is ready, the AI report is made automatically from all of ${name}'s pipeline reports (usually a few minutes). It appears in the Advanced Analysis Buddy.`);
    watchAutoAI(aid, name);
  }
  const autoWatch = {};
  function watchAutoAI(aid, name) {
    if (autoWatch[aid]) return;
    const me = st.intake;                          // the conversation that asked; it is told even if another one is open
    const tell = text => {
      if (st.intake === me) return say('bot', text);
      const c = convoStore(), k = convoKey(me);
      if (c.convos[k]) { c.convos[k].log.push({who: 'bot', text, at: Date.now()}); writeStore(c); }
    };
    autoWatch[aid] = setInterval(() => safe(async () => {
      const a = await api(`/v3/ai/auto/${aid}`).catch(() => null);
      if (!a || ['waiting', 'running'].includes(a.status)) return;
      clearInterval(autoWatch[aid]); delete autoWatch[aid];
      tell(a.status === 'completed' ? `AI report for ${name} ready. Open it in the Advanced Analysis Buddy, next to the coach chat.`
        : a.status === 'nothing' ? `No AI report for ${name}: ${a.error}`
        : `The AI report for ${name} did not finish. ${a.error || ''} You can press Make the AI report again on the athlete's summary.`.trim());
    }), 10000);
  }
  // Owner 2026-12-09: no Analyze step. Import from the athlete's Atlas runs every pipeline and then the AI report by itself.
  const analyzeBtn = () => st.intake?.athlete_id ? '<button type="button" class="primary-button" data-intake="new" title="The athlete\'s Atlas: see what they added and import it; the analysis runs by itself">Connector</button>' : '';
  async function analyzeAll() {
    cancelAsk();
    st.intakeTok = (st.intakeTok || 0) + 1;
    say('bot', `Analysing everything entered for ${athleteName()}: every part with at least 2 baselines and a test is run.`);
    for (const p of st.pipelines.filter(x => !x.hidden)) {
      if (p.id === 'P02') {
        const lib = await api('/v2/library');
        if ((lib.teams.flatMap(t => t.athletes).find(x => x.id === st.intake.athlete_id)?.recordings || []).length && !(st.intake.runs.P02 || []).length) await continueEEG();
        continue;
      }
      if (!intakeParts(p).length) continue;
      st.pipeline = p; st.module = {id: '__intake', name: 'Guided intake', adapter: null};
      await runParts(p, intakeParts(p));
    }
    await autoAI(st.intake.athlete_id, athleteName());
    await intakeGo('done', true);
  }
  async function teamStep() {
    const dir = await api('/v3/directory?pipeline_id=P01');
    const v = await ask({text: 'First, the team. Type a new team name, or pick an existing team.', input: 'text', placeholder: 'New team name',
      chips: dir.teams.map(t => ({label: `${t.name} (${t.athletes.length} athlete${t.athletes.length === 1 ? '' : 's'})`, value: t}))});
    if (typeof v === 'string') {
      const t = await post('/v3/teams', {name: v.trim().slice(0, 80)});
      Object.assign(st.intake, {team_id: t.id, team_name: t.name || v, athlete_id: null, athlete_name: ''});
      say('bot', `Created team ${st.intake.team_name}.`); st.convoDirAt = 0;
    } else Object.assign(st.intake, {team_id: v.id, team_name: v.name, athlete_id: null, athlete_name: ''});
    saveIntake();
  }
  // The team's conversation (owner 2026-12-09): add the athletes, then the same one question as for an athlete (how many
  // baselines), Send instructions to every athlete of the team, and Connector: every athlete's Atlas in one view
  // (Team > athlete > data per pipeline), with one Import that files everything exactly as an athlete's Import does.
  const sendPlan = (aid, items) => post(`/v3/connectors/athletes/${aid}/instructions`, {items, note: '', email: null, message: true, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'});
  async function addAthletes(team, text) {
    const names = text.split(',').map(x => x.trim().slice(0, 80)).filter(Boolean);
    const have = new Set(team.athletes.map(x => x.name.trim().toLowerCase())), made = [], skipped = [];
    for (const nm of names) {
      // two athletes with the same name in one team split their data (owner test 2026-12-09): never merge by name, ask
      if (have.has(nm.toLowerCase())) {
        const pick = await ask({text: `Team ${team.name} already has an athlete called ${nm}. Create a second athlete with the same name?`,
          chips: [{label: 'No, skip', value: false, primary: true}, {label: 'Create a second one', value: true}]});
        if (!pick) { skipped.push(nm); continue; }
      }
      const a = await post('/v3/athletes', {team_id: team.id, name: nm}); have.add(nm.toLowerCase()); made.push({id: a.id, name: a.name || nm});
    }
    say('bot', `Added ${made.length} athlete(s) to ${team.name}: ${made.map(x => x.name).join(', ') || 'none'}.${skipped.length ? ` Not added again: ${skipped.join(', ')}.` : ''}`);
    const plan = (await api(`/v3/teams/${team.id}/plan`)).plan;
    if (plan && made.length) {                         // athletes added after the team's instructions get the same ones
      const items = await planItems(plan.baselines), links = [];
      for (const a of made) { try { const o = await sendPlan(a.id, items); links.push(`• ${a.name}: ${o.link}`); } catch (e) { say('bot', `${a.name}: instructions not sent. ${e.message}`); } }
      say('bot', `Sent the team's instructions (${plan.baselines} baselines, then 1 test) to ${links.length} new athlete(s) as a message in their Atlas. Give each one their link the first time:\n${links.join('\n')}`);
    }
    st.convoDirAt = 0;
  }
  // The team ID (owner 2026-12-09): athletes enter it under "Enter as athlete > Join a team" and are added by themselves.
  const joinLink = code => `${location.origin}/?join=${encodeURIComponent(code)}`;
  const joinText = jc => jc.active ? `Team ID for your athletes: ${jc.code}. They open the Atlas, choose Enter as athlete, then Join a team, or open ${joinLink(jc.code)}. Each one is added to the team with their own Atlas.`
    : 'The team ID is switched off: nobody can join by themselves. Choose Team ID to make a new one.';
  async function teamIdStep(team) {
    let jc = await api(`/v3/teams/${team.id}/join-code`);
    for (;;) {
      const v = await ask({text: `${joinText(jc)}${jc.joined ? ` ${jc.joined} athlete(s) joined with a team ID so far.` : ''}`,
        chips: [...(jc.active ? [{label: 'Copy the join link', value: 'copy', primary: true}] : []), {label: jc.active ? 'Make a new ID (the old one stops working)' : 'Make a new ID', value: 'new'},
                ...(jc.active ? [{label: 'Switch it off', value: 'off'}] : []), {label: 'Back', value: 'back'}]});
      if (v === 'back') return;
      if (v === 'copy') { await navigator.clipboard?.writeText(joinLink(jc.code)).catch(() => null); say('bot', 'Copied.'); return; }
      jc = v === 'new' ? await post(`/v3/teams/${team.id}/join-code`, {}) : await api(`/v3/teams/${team.id}/join-code`, {method: 'DELETE'});
    }
  }
  // ---- team email (owner 2026-12-09): like a CRM, the coach picks athletes and writes to them from their own mailbox.
  // The invite holds the team ID and what Human Performance Intelligence does. Addresses are kept per athlete on the server.
  const emailTemplates = (team, jc) => ({
    invite: {subject: `Join ${team.name} on Human Performance Intelligence`, body:
`Hi,

I'm using Human Performance Intelligence to follow your training, recovery and well-being. Please join our team:

1. Open the athlete side of Human Performance Intelligence: ${location.origin}/?as=athlete
2. Choose "Join a team".
3. Type the team ID ${jc.active ? jc.code : '(ask me for it)'} and your name.${jc.active ? `
   Or open this link, which fills in the team ID: ${joinLink(jc.code)}` : ''}

What Human Performance Intelligence does:
- You get your own Atlas: a page where you send your files, such as heart rate and HRV recordings, lab results, sleep, daily check-ins and exports from apps like Garmin, Apple Health, WHOOP or Oura.
- My instructions are waiting there: first a few baseline files (your normal state), then one test file each round.
- Each test is compared with your own baseline across the pipelines: physiology, brain (EEG), running movement, performance, recovery, mood and stress, nutrition, environment, injury risk and competition.
- I get a report for each part, plus an AI summary that explains the results and suggests a training plan. We go through it together.

Thanks,
`},
    reminder: {subject: `${team.name}: please send your files on Human Performance Intelligence`, body:
`Hi,

A reminder to send your files in your Atlas on Human Performance Intelligence: the baseline files first, then this round's test. Open the athlete side of Human Performance Intelligence, ${location.origin}/?as=athlete, and open your Atlas there (on the device where you joined), or use the link to your Atlas.

Thanks,
`},
    custom: {subject: `${team.name}`, body: 'Hi,\n\n\n\nThanks,\n'},
  });
  // Addresses pasted from anywhere ("Ann <ann@x.com>, bo@y.com" or one per line).
  const parseEmails = t => [...new Set((String(t).match(/[^\s<>,;:"'()[\]]+@[^\s<>,;:"'()[\]]+\.[^\s<>,;:"'()[\]]+/g) || []).map(x => x.replace(/\.+$/, '').toLowerCase()))];
  async function emailTeam(team) {
    const [c, jc, iv] = await Promise.all([api(`/v3/teams/${team.id}/contacts`), api(`/v3/teams/${team.id}/join-code`), api(`/v3/teams/${team.id}/invites`)]);
    const T = emailTemplates(team, jc), dlg = $('email-dialog');
    // one list: the team's athletes, then addresses invited who have not joined yet (owner 2026-12-09: right after the
    // team is made nobody has joined, so the coach pastes the addresses)
    const rows = c.athletes.map(x => ({...x, kind: 'athlete'}));
    const known = () => new Set(rows.filter(x => x.email).map(x => x.email.toLowerCase()));
    for (const i of iv.invites.filter(i => !i.joined && !known().has(i.email))) rows.push({kind: 'invite', invite_id: i.id, email: i.email, name: '', last_emailed_at: i.last_invited_at, times: i.times});
    $('em-title').textContent = `Email the athletes of ${team.name}`;
    const when = x => x.kind === 'invite' ? (x.last_emailed_at ? `invited ${x.last_emailed_at.slice(0, 10)}${x.times > 1 ? ` (${x.times}×)` : ''}, not joined yet` : 'new, not invited yet')
      : x.last_emailed_at ? `emailed ${x.last_emailed_at.slice(0, 10)}` : x.joined_with_team_id ? 'joined' : 'not emailed yet';
    const draw = () => {
      $('em-list').innerHTML = rows.length ? rows.map((x, i) => x.kind === 'invite'
        ? `<label class="em-row em-invite"><input type="checkbox" data-em-pick="${i}" ${x.picked !== false ? 'checked' : ''}><span class="helper">Not joined yet</span><span class="em-addr">${esc(x.email)}</span><small>${esc(when(x))}${x.invite_id ? ` <button type="button" class="link-button" data-em-drop="${i}" aria-label="Remove ${esc(x.email)}">remove</button>` : ''}</small></label>`
        : `<label class="em-row"><input type="checkbox" data-em-pick="${i}" ${x.email && x.picked !== false ? 'checked' : ''}><span>${esc(x.name)}</span>
        <input type="email" data-em-addr="${i}" value="${esc(x.email || '')}" placeholder="email address" aria-label="Email of ${esc(x.name)}"><small title="${esc(x.last_subject || '')}">${esc(when(x))}</small></label>`).join('')
        : '<p class="helper">No athletes yet. Paste their email addresses below: they get the invite with the team ID and the link, and each one is added to the team when they join.</p>';
      count();
    };
    const pickBox = i => $('em-list').querySelector(`[data-em-pick="${i}"]`);
    const picked = () => rows.filter((x, i) => pickBox(i)?.checked && x.email);
    const count = () => { const p = picked(), noMail = rows.filter(x => !x.email).length; $('em-count').textContent = `${p.length} selected${noMail ? `, ${noMail} without an email address` : ''}`; $('em-all').checked = !!p.length && p.length === rows.filter(x => x.email).length; };
    const fill = k => { $('em-subject').value = T[k].subject; $('em-body').value = T[k].body; };
    const status = (t, ok) => { $('em-status').textContent = t; $('em-status').className = `helper ${ok ? 'ok-text' : 'error-text'}`; };
    $('em-kind').value = 'invite'; fill('invite'); $('em-status').textContent = ''; $('em-paste').value = ''; draw();
    $('em-kind').onchange = () => fill($('em-kind').value);
    $('em-all').onchange = () => { rows.forEach((x, i) => { const b = pickBox(i); if (b) { b.checked = $('em-all').checked && !!x.email; x.picked = b.checked; } }); count(); };
    $('em-add').onclick = () => {
      const have = known(), list = parseEmails($('em-paste').value), add = list.filter(e => !have.has(e) && !rows.some(x => x.kind === 'invite' && x.email === e));
      if (!list.length) return status('No email address found. Paste addresses separated by commas, spaces or new lines.');
      rows.push(...add.map(e => ({kind: 'invite', email: e, name: ''}))); $('em-paste').value = ''; draw();
      status(`Added ${add.length} address(es) to the list${list.length > add.length ? `; ${list.length - add.length} already there` : ''}. They are invited when you press Gmail, Outlook or Email app.`, true);
    };
    $('em-list').onclick = e => {
      const i = e.target.dataset?.emDrop; if (i === undefined) return;
      e.preventDefault();
      const x = rows[+i];
      safe(async () => { await api(`/v3/teams/${team.id}/invites/${x.invite_id}`, {method: 'DELETE'}); rows.splice(+i, 1); draw(); status(`Removed ${x.email}.`, true); });
    };
    $('em-list').onchange = e => {
      const i = e.target.dataset.emAddr;
      if (i === undefined) { const k = e.target.dataset.emPick; if (k !== undefined) rows[+k].picked = e.target.checked; return count(); }
      const x = rows[+i], v = e.target.value.trim();
      safe(async () => {
        try { const r = await api(`/v3/athletes/${x.athlete_id}/contact`, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({email: v || null})}); x.email = r.email; status(v ? `Saved ${x.name}'s address.` : `Removed ${x.name}'s address.`, true); }
        catch (err) { status(`${x.name}: ${err.message}`); }
        const b = pickBox(i); if (b) b.checked = !!x.email; count();
      });
    };
    const send = via => {
      if ($('em-paste').value.trim()) $('em-add').onclick();         // addresses pasted but not added yet
      const p = picked();
      if (!p.length) return status('Pick at least one athlete with an email address, or paste addresses and press Add.');
      const to = p.map(x => x.email).join(','), su = $('em-subject').value, body = $('em-body').value;
      if (via === 'copy') { navigator.clipboard?.writeText(p.map(x => x.email).join(', ')); return status('Addresses copied.', true); }
      // several athletes go in Bcc, so they do not see each other's addresses
      const url = via === 'gmail' ? `https://mail.google.com/mail/?view=cm&fs=1&${p.length > 1 ? 'bcc' : 'to'}=${encodeURIComponent(to)}&su=${encodeURIComponent(su)}&body=${encodeURIComponent(body)}`
        : via === 'outlook' ? `https://outlook.office.com/mail/deeplink/compose?${p.length > 1 ? 'bcc' : 'to'}=${encodeURIComponent(to)}&subject=${encodeURIComponent(su)}&body=${encodeURIComponent(body)}`
        : `mailto:${p.length > 1 ? `?bcc=${encodeURIComponent(to)}&` : `${encodeURIComponent(to)}?`}subject=${encodeURIComponent(su)}&body=${encodeURIComponent(body)}`;
      window.open(url, via === 'app' ? '_self' : '_blank', 'noopener');
      const aths = p.filter(x => x.kind === 'athlete'), inv = p.filter(x => x.kind === 'invite');
      if (aths.length) post(`/v3/teams/${team.id}/emails`, {athlete_ids: aths.map(x => x.athlete_id), subject: su, kind: $('em-kind').value, via}).catch(() => null);
      if (inv.length) post(`/v3/teams/${team.id}/invites`, {emails: inv.map(x => x.email), subject: su, via}).then(r => {
        const by = Object.fromEntries(r.invites.map(i => [i.email, i]));
        for (const x of inv) if (by[x.email]) Object.assign(x, {invite_id: by[x.email].id, last_emailed_at: by[x.email].last_invited_at, times: by[x.email].times});
        draw();
      }).catch(() => null);
      const where = via === 'app' ? 'your email app' : via === 'gmail' ? 'Gmail' : 'Outlook';
      status(`Opened in ${where} for ${p.length} address(es). Press Send there.`, true);
      say('bot', `Email "${su}" opened in ${where} for ${[...aths.map(x => x.name), ...(inv.length ? [`${inv.length} invited address(es)`] : [])].join(', ')}. Press Send there. Each athlete who joins with the team ID is added to ${team.name} and gets the instructions in their Atlas.`);
    };
    dlg.querySelectorAll('[data-em]').forEach(b => { b.onclick = () => send(b.dataset.em); });
    return new Promise(resolve => { $('em-close').onclick = () => dlg.close(); dlg.onclose = () => resolve(); dlg.showModal(); });
  }
  async function sendTeamInstructions(team, n) {
    const items = await planItems(n), k = team.athletes.length;
    const go = await ask({text: instructionsSummary(n, items, k ? `all ${k} athletes of ${team.name}` : `team ${team.name}`) + ' Athletes who join later with the team ID get them as soon as they join.',
      chips: [{label: k ? `Send instructions to all ${k}` : 'Save for the team', value: 'send', primary: true}, {label: 'Change the number', value: 'change'}]});
    if (go !== 'send') return false;
    const r = await post(`/v3/teams/${team.id}/plan`, {baselines: n, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'});
    say('bot', r.sent.length ? `Sent to ${r.sent.length} athlete(s): each one has the instructions as a message in their own Atlas. Athletes who joined with the team ID already have their link; the others need it the first time:\n${r.sent.map(x => `• ${x.name}: ${x.link}`).join('\n')}`
      : `Saved. Every athlete who joins team ${team.name} gets these instructions in their Atlas at once.`);
    return true;
  }
  // P08 weather by itself (owner 2026-12-23): every outdoor workout an app sends gets the weather of its hour. The Atlas
  // only needs the training city, once per team, and per athlete when someone trains elsewhere. GPS is not used.
  async function askCity(text, chips) {
    for (;;) {
      const q = await ask({text: `${text}\nType the city name.`, input: 'text', placeholder: 'e.g. Denver', chips});
      if (typeof q !== 'string' || q.startsWith('__')) return q;
      const res = await api('/v3/places?limit=8&q=' + encodeURIComponent(q));
      if (!res.places.length) { say('bot', `No city matches "${q}" (cities with 15,000+ people). Try another spelling or a nearby city.`); continue; }
      const pick = await ask({text: 'Which one?', chips: res.places.map(x => ({label: x.label, value: x})).concat({label: 'None of these', value: null})});
      if (pick) return pick;
    }
  }
  const put = (path, body) => api(path, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const weatherLine = a => `${a.name}: ${a.place ? a.place.label : 'no city'}${a.place?.from === 'athlete' ? ' (own city)' : ''}, ${a.days_filled} day${a.days_filled === 1 ? '' : 's'} filled in` + [[a.waiting, 'waiting'], [a.away, 'in another time zone (add the city by hand)'],
    [a.not_found, 'without a weather record'], [a.no_time, 'without a start time'], [a.indoor, 'indoors, left out']].filter(x => x[0]).map(x => `, ${x[0]} ${x[1]}`).join('');
  async function cityStep(team) {
    for (;;) {
      const s = await api(`/v3/teams/${team.id}/training-place`);
      const v = await askCity(`P08 weather fills in by itself for outdoor workouts that athletes' apps send, at the hour they started. It uses the training city, not GPS. ${s.place ? `Training city of ${team.name}: ${s.place.label}.` : `Team ${team.name} has no training city yet, so the weather waits.`}${s.athletes.length ? `\n${s.athletes.map(a => `• ${weatherLine(a)}`).join('\n')}` : ''}\nWhich city does the team train in?`,
        [{label: s.place ? 'Keep it' : 'Later', value: '__back', primary: !!s.place}, ...(s.athletes.length ? [{label: 'One athlete trains elsewhere', value: '__one'}] : []), ...(s.place ? [{label: 'Remove the city', value: '__clear'}] : [])]);
      if (v === '__back') return;
      if (v === '__one') {
        const a = await ask({text: 'Which athlete?', chips: s.athletes.map(x => ({label: x.name, value: x})).concat({label: 'Back', value: null})});
        if (!a) continue;
        const c = await askCity(`Where does ${a.name} train?`, [{label: 'Back', value: '__back'}, ...(a.place?.from === 'athlete' ? [{label: "Use the team's city", value: '__clear'}] : [])]);
        if (c === '__back') continue;
        await put(`/v3/athletes/${a.athlete_id}/training-place`, {place_id: c === '__clear' ? null : String(c.geonameid)});
        say('bot', c === '__clear' ? `${a.name} uses the team's city again.` : `${a.name} trains in ${c.label}.`); continue;
      }
      await put(`/v3/teams/${team.id}/training-place`, {place_id: v === '__clear' ? null : String(v.geonameid)});
      say('bot', v === '__clear' ? 'Removed. P08 weather waits until a city is set.' : `Training city: ${v.label}. The weather of new outdoor workouts now appears under Connector by itself.`);
      return;
    }
  }
  // Owner 2026-12-09: right after the team's answer, offer to email every athlete the link and the team ID.
  async function offerInvite(team) {
    const jc = await api(`/v3/teams/${team.id}/join-code`);
    if (!jc.active) return;
    const v = await ask({text: `Next: email your athletes the invite, with the link to the athlete side of the Atlas and the team ID ${jc.code}. You paste their addresses; it opens in your own Gmail, Outlook or email app. Each athlete who joins is added to ${team.name} by themselves and gets the instructions.`,
      chips: [{label: 'Email the invite to your athletes', value: 'email', primary: true}, {label: 'Later', value: 'later'}]});
    if (v === 'email') await emailTeam(team);
  }
  async function athleteStep() {
    for (;;) {
      const dir = await api('/v3/directory'); st.convoDir = dir; saveIntake(); renderRail();
      const team = dir.teams.find(t => t.id === st.intake.team_id);
      if (!team) { say('bot', 'That team no longer exists.'); st.intake.team_id = null; return teamStep(); }
      const [pl, jc] = await Promise.all([api(`/v3/teams/${team.id}/plan`), api(`/v3/teams/${team.id}/join-code`)]);
      const n = team.athletes.length, plan = pl.plan;
      const people = team.athletes.map(a => ({label: a.name, value: a}));
      const who = n ? `Team ${team.name} has ${n} athlete${n === 1 ? '' : 's'}: ${team.athletes.map(a => a.name).join(', ')}.` : `Team ${team.name} has no athletes yet.`;
      if (!plan) {
        const v = await ask({text: `${who} ${joinText(jc)}\n${BASELINE_Q} ${BASELINE_HELP} (You can also type athletes' names, separated by commas, to add them yourself.)`,
          input: 'text', placeholder: 'Number of baselines, or names to add', chips: [...[2, 3, 5, 7].map(k => ({label: String(k), value: k, primary: k === 3})), {label: 'Team ID', value: 'id'}, {label: 'Email athletes', value: 'email'}, ...people]});
        if (v === 'id') { await teamIdStep(team); continue; }
        if (v === 'email') { await emailTeam(team); continue; }
        if (typeof v === 'number' || /^\s*\d+\s*$/.test(v)) {
          const k = Number(v);
          if (k < 2 || k > 30) { say('bot', 'The number of baselines is from 2 to 30.'); continue; }
          if (await sendTeamInstructions(team, k)) {
            if (!(await api(`/v3/teams/${team.id}/training-place`)).place) await cityStep(team);
            await offerInvite(team);
          }
          continue;
        }
        if (typeof v !== 'string') { say('bot', `Opening ${v.name}'s conversation.`); return openAthleteConvo(team, v); }
        await addAthletes(team, v); continue;
      }
      const v = await ask({text: `${who} The instructions (${plan.baselines} baselines, then 1 test) were ${n ? 'sent to every athlete' : 'saved'} on ${plan.created_at.slice(0, 10)}; athletes who join with the team ID get them at once. ${n ? '' : 'Email the invite (the link and the team ID) to your athletes so they can join. '}What they add goes into the pipelines by itself. Connector shows the whole team's Atlas; its Import files the rest at once and then makes the AI report.`,
        input: 'text', placeholder: 'Athlete name(s) to add',
        chips: [{label: 'Connector', value: 'connector', primary: !!n}, {label: n ? 'Email athletes' : 'Email the invite to your athletes', value: 'email', primary: !n}, {label: 'Team ID', value: 'id'}, {label: 'Training city (weather)', value: 'city'}, {label: 'Change the number of baselines', value: 'change'}, {label: 'Refresh', value: 'refresh'}, ...people]});
      if (v === 'city') { await cityStep(team); continue; }
      if (v === 'connector') { await teamConnector(team); continue; }
      if (v === 'email') { await emailTeam(team); continue; }
      if (v === 'id') { await teamIdStep(team); continue; }
      if (v === 'refresh') continue;
      if (v === 'change') {
        const k = await ask({text: `${BASELINE_Q} ${BASELINE_HELP}`, input: 'number', min: 2, max: 30, step: 1, integer: true, placeholder: 'Number of baselines',
          chips: [2, 3, 5, 7].map(x => ({label: String(x), value: x, primary: x === plan.baselines}))});
        await sendTeamInstructions(team, k); continue;
      }
      if (typeof v !== 'string') { say('bot', `Opening ${v.name}'s conversation.`); return openAthleteConvo(team, v); }
      await addAthletes(team, v);
    }
  }
  function openAthleteConvo(team, a) {
    st.intake.step = 'athlete'; saveIntake();                     // the team conversation waits for the next athlete
    switchConvo(`ath:${a.id}`, freshConvo({id: team.id, name: team.name}, a));
    throw new Cancelled();
  }
  // Run fn as if this were the athlete's conversation (the import code reads st.intake.athlete_id), while the lines stay
  // in the team's conversation. The athlete's runs and parts go to the athlete's own conversation afterwards.
  async function asAthlete(team, a, fn) {
    const me = st.intake, key = 'ath:' + a.id, mine = convoStore().convos[key] || {};
    const keep = {athlete_id: me.athlete_id, athlete_name: me.athlete_name, runs: me.runs, done: me.done, pid: me.pid};
    Object.assign(me, {athlete_id: a.id, athlete_name: a.name, runs: mine.runs || {}, done: mine.done || {}});
    st.noSave = true;
    try { return await fn(); }
    finally {
      st.noSave = false;
      const c = convoStore(), ath = c.convos[key] || freshConvo(team, a);
      Object.assign(ath, {runs: me.runs, done: me.done});
      if (['plan', 'folder'].includes(ath.step)) ath.step = 'done';
      (ath.log ||= []).push({who: 'bot', text: `Imported from the team conversation (${team.name}) on ${new Date().toISOString().slice(0, 10)}. The reports are being made.`, at: Date.now()});
      c.convos[key] = ath;
      // the team conversation keeps watching the runs it started and says when each report is ready
      for (const [p, rs] of Object.entries(me.runs)) { const live = rs.filter(r => INTAKE_ACTIVE.includes(r.status) && !(keep.runs[p] || []).some(k => k.id === r.id)); if (live.length) (keep.runs[p] ||= []).push(...live); }
      Object.assign(me, keep);
      const {pid, ...t} = me; c.convos['team:' + team.id] = t;
      writeStore(c);
    }
  }
  // Lifts typed in the description of a weight training activity (owner 2026-12-23): the athlete checks them on their page;
  // what they have not checked yet is offered here. Nothing reaches P04 before one of them says the reading is right.
  async function checkLifts(aid, name) {
    const {waiting} = await api(`/v3/connectors/athletes/${aid}/lifts`).catch(() => ({waiting: []}));
    if (!waiting.length) return;
    const go = await ask({text: `${name} typed lifts in ${waiting.length} weight training workout${waiting.length === 1 ? '' : 's'} (${[...new Set(waiting.map(w => w.provider_name))].join(', ')}). The Atlas read the weight and reps. ${name} can check them in their Atlas, or you can check them here. They go to P04 Strength only after that.`,
      chips: [{label: `Check ${waiting.length} now`, value: true, primary: true}, {label: `Leave it to ${name}`, value: false}]});
    if (!go) return;
    for (const w of waiting) {
      const read = w.lifts.map(l => `• ${l.label}: ${l.line}`).join('\n') || '• no lift could be read';
      const v = await ask({text: `${w.synthetic ? 'SYNTHETIC ' : ''}${w.name || 'Weight training'}, ${w.date}${w.changed ? ' (changed since it was last checked)' : ''}\n${w.text && !w.from_sets ? `Typed:\n${w.text.slice(0, 1500)}\n` : ''}Read as:\n${read}${w.unread.length ? `\nNot read, so not used:\n${w.unread.map(u => `• ${u}`).join('\n')}` : ''}${w.needs_unit ? '\nSome weights have no unit. Are they in kg or lb?' : ''}`,
        chips: [...(!w.lifts.length ? [] : w.needs_unit ? [{label: 'Right, in kg', value: 'kg'}, {label: 'Right, in lb', value: 'lb'}] : [{label: 'This is right', value: 'yes', primary: true}]),
          {label: 'Later', value: 'later'}, {label: 'Do not use it', value: 'no'}]});
      if (v === 'later') continue;
      try {
        const r = await post(`/v3/connectors/athletes/${aid}/lifts`, {provider: w.provider, item_id: w.item_id, digest: w.digest, use: v !== 'no', unit: ['kg', 'lb'].includes(v) ? v : null});
        say('bot', v === 'no' ? 'Left out.' : `${r.filed.length ? `Ready to import: ${r.filed.join(', ')}.` : 'Nothing was added.'}${r.skipped.length ? ` Already there for that date: ${r.skipped.join(', ')}.` : ''}`);
      } catch (e) { say('bot', e.message); }
    }
  }
  async function teamConnector(team) {
    for (const a of team.athletes) await checkLifts(a.id, a.name);
    const counts = await Promise.all(team.athletes.map(a => api(`/v3/connectors/athletes/${a.id}/new`).then(n => ({a, n})).catch(() => ({a, n: {total: 0, parts: []}}))));
    const withNew = counts.filter(x => x.n.total), total = withNew.reduce((k, x) => k + x.n.total, 0);
    const r = await openAtlasDialog(`Team ${team.name}: the athletes' Atlas`, `/api/v3/connectors/teams/${team.id}/atlas-view?t=${Date.now()}`,
      total ? `${total} item(s) not imported yet, from ${withNew.map(x => `${x.a.name} (${x.n.total})`).join(', ')}.` : 'Nothing new to import yet from any athlete of the team.', total);
    if (r !== 'import') return;
    say('coach', `Import everything (${total})`);
    for (const {a} of withNew) {
      say('bot', `${a.name}:`);
      try { await asAthlete(team, a, () => importAll(a.id, true)); }
      catch (e) { if (e instanceof Cancelled) throw e; say('bot', `${a.name}: the import stopped. ${e.message}`); }
    }
    st.convoDirAt = 0; renderRail();
    watchIntake();
    say('bot', `Done for ${withNew.length} athlete(s). Each athlete's reports appear in Reports and in their own conversation.`);
  }
  // Typed answer for the bottom box
  $('intake-form').addEventListener('submit', e => {
    e.preventDefault();
    const a = st.ask, input = $('intake-input'); if (!a || !a.q.input) return;
    const raw = input.value.trim(), status = $('intake-ask-status');
    if (!raw) { if (status) { status.textContent = 'Type an answer, or use one of the buttons.'; status.className = 'import-status error'; } return; }
    if (a.q.input === 'number') {
      const n = Number(raw);
      if (!Number.isFinite(n) || (a.q.min !== undefined && n < a.q.min) || (a.q.max !== undefined && n > a.q.max)) { status.textContent = `Type a number${a.q.min !== undefined ? ` from ${a.q.min}` : ''}${a.q.max !== undefined ? ` to ${a.q.max}` : ''}.`; status.className = 'import-status error'; return; }
      if (a.q.integer && !Number.isInteger(n)) { status.textContent = 'Type a whole number.'; status.className = 'import-status error'; return; }
      a.resolve(n, raw); return;
    }
    a.resolve(raw, a.q.input === 'datetime-local' ? raw.replace('T', ' ') : raw);
  });

  // ---- one pipeline
  async function runPipeline(p) {
    if (p.id === 'P02') return eegScript(p);
    const ps = intakeParts(p);
    if (!ps.length) { say('bot', `${p.id} ${p.name} has nothing to fill in yet: its parts are planned or reuse data from other pipelines.`); return; }
    let chosen;
    if (ps.length === 1) {
      const go = await ask({text: `${p.id} ${p.name}. ${p.scope}\nDo you want to add ${ps[0].name.toLowerCase()} data for ${athleteName()}?`, chips: [{label: 'Yes', value: true, primary: true}, {label: `Skip ${p.id}`, value: false}]});
      chosen = go ? ps : [];
    } else {
      chosen = await ask({text: `${p.id} ${p.name}. ${p.scope}\nWhich of these do you want to add for ${athleteName()}? Pick one or more, then press Done.`, multi: ps.map(m => ({label: m.name, value: m}))});
    }
    if (!chosen.length) { st.intake.done[p.id] = 'skipped'; say('bot', `Skipping ${p.id}.`); return; }
    for (const m of chosen) await runPart(p, m);
    await runParts(p, chosen);
  }
  // "From an app or file" in the chat (owner 2026-12-08): the same window as on the pipeline page, then back to the chat.
  const shelfCount = (mid) => (st.directory.teams.flatMap(t => t.athletes).find(x => x.id === st.intake.athlete_id)?.shelves || []).filter(s => s.module_id === mid).length;
  // The athlete's folder is the main way data comes in (owner 2026-12-09): for every part the athlete sends, "Import
  // athlete data" is offered first, also while the shelf is still empty, and says plainly what is (not) there.
  async function folderLink(aid) {
    const d = await api(`/v3/connectors/droplinks/${aid}`).catch(() => null);
    if (d?.link) return d;
    return post(`/v3/connectors/droplinks/${aid}`, {email: null, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'});
  }
  async function viaApps(p, m) {
    const r = await api(`/v3/connectors/parts/${p.id}/${m.id}`).catch(() => null);
    const athletePart = !!r && ['file', 'export', 'mixed'].includes(r.athlete_mode);
    const names = r ? [...r.signin.map(x => x.name), ...r.file.map(x => x.name), ...r.look.map(x => x.name)].filter((x, i, a) => a.indexOf(x) === i).slice(0, 5).join(', ') : '';
    let how;
    for (;;) {
      const inbox = athletePart ? await api(`/v3/connectors/athletes/${st.intake.athlete_id}/inbox?pipeline_id=${p.id}&module_id=${m.id}`).catch(() => null) : null;
      const waiting = inbox ? inbox.trials.filter(x => !x.imported_at).length + (EXPORT_KINDS[r.export_kind] ? inbox.exports.filter(x => x.unfiled?.[r.export_kind]).length : 0) : 0;
      const done = inbox ? inbox.trials.filter(x => x.imported_at).length : 0;
      if (!athletePart && !names) return 'here';
      const sent = !athletePart ? '' : waiting ? `${athleteName()} put ${waiting} trial(s) or export(s) on the ${p.id} ${m.name} shelf of their folder that are not imported yet. `
        : `${athleteName()}'s ${p.id} ${m.name} shelf has nothing new${done ? ` (${done} trial(s) already imported)` : ''}. `;
      how = await ask({text: `${sent}${m.name}: ${athletePart ? 'import from the athlete\'s folder, ' : ''}add it here in the chat${names ? `, or bring it from an app or a file (${names})` : ''}?`,
        chips: [...(athletePart ? [{label: waiting ? `Import athlete data (${waiting})` : 'Import athlete data (nothing yet)', value: 'athlete', primary: true}] : []),
                {label: 'Here in the chat', value: 'here', primary: !athletePart}, ...(names ? [{label: 'From an app or file', value: 'apps'}] : []), {label: `Skip ${m.name}`, value: 'skip'}]});
      if (how !== 'athlete') break;
      if (waiting) return fromAthlete(p, m, inbox, r.export_kind);
      const d = await folderLink(st.intake.athlete_id).catch(() => null);
      const used = d?.last_used_at ? `The folder link last received a file on ${d.last_used_at.slice(0, 10)}, but nothing for this shelf.` : 'No file has come in through the folder link yet.';
      const next = await ask({text: `${athleteName()} has not added anything to the ${p.id} ${m.name} shelf yet. ${used}\nThe athlete opens their folder link, opens the ${p.id} shelf, taps + on ${m.name} and adds each trial with its date (baseline or test). Then press Check again.`,
        chips: [{label: 'Check again', value: 'again', primary: true}, {label: `Copy ${athleteName()}'s folder link`, value: 'copy'}, {label: 'Enter it here instead', value: 'here'}, {label: `Skip ${m.name}`, value: 'skip'}]});
      if (next === 'copy') {
        if (d?.link) { await navigator.clipboard?.writeText(d.link).catch(() => null); say('bot', `Copied. ${athleteName()}'s folder: ${d.link}${d.folder_id ? `\nFolder ID: ${d.folder_id}` : ''}`); }
        else say('bot', 'The folder link could not be made. Open the athlete page to make one.');
        continue;
      }
      if (next !== 'again') return next;
    }
    if (how !== 'apps') return how;
    if (p.id !== 'P02') await loadDirectory();
    const before = p.id === 'P02' ? 0 : shelfCount(m.id);
    say('bot', `The window is open. ${r.signin.length ? 'Sign in and allow, then tick the sessions; ' : ''}${r.file.length ? 'Open the app, download the export and drop it in the + box; ' : ''}${r.look.length ? 'Open the app to read the values; ' : ''}close the window when you are done.`);
    const filedHere = await openConnectors(st.intake.athlete_id, m.id, p.id, {intake: true});
    const more = await ask({text: 'Back in the chat. Move on, or add more sessions here?', chips: [{label: 'Move on', value: false, primary: true}, {label: 'Add more here', value: true}]});
    let n = filedHere;
    if (p.id !== 'P02') { await loadDirectory(); n = Math.max(0, shelfCount(m.id) - before); }
    if (n) { st.intake.done[p.id] = 'added'; say('bot', `${m.name}: ${n} session(s) added from the window.`); }
    else say('bot', `${m.name}: nothing was added from the window.`);
    return more ? 'here' : 'done';
  }
  // ---- over the season (owner 2026-12-08): the athlete keeps sending trials; the chat offers only what is new
  // since the coach's last import. The server keeps "imported" per trial, so this holds in any browser.
  // athlete id -> what the coach already saw (said "Not now" to, or left after "Import everything"); kept with the conversation
  const newSeen = new Proxy({}, {get: (_, k) => (st.intake.seenNew || {})[k], set: (_, k, v) => { (st.intake.seenNew ||= {})[k] = v; saveIntake(); return true; }});
  const newSig = n => JSON.stringify(n.parts.map(x => [x.pipeline_id, x.module_id, x.baseline, x.testing, x.exports.length]));
  // "New from the athlete": the connector step again (owner 2026-12-09: imports go through the athlete's Atlas)
  function newFromAthlete() { say('coach', 'Connector'); cancelAsk(); safe(() => intakeGo('folder', true)); }
  // ---- "Import athlete data": what the athlete put on this part's shelf of their folder, filed through the chat
  const EXPORT_KINDS = {sleep: 'nights', activity: 'sessions', weight: 'weigh-ins'};
  let presetVals = null;           // field id -> value from the athlete's weigh-in, offered as "Use ..." by the next form
  let presetFile = null;           // a file from the athlete's folder, used by the next file question of a form
  // The athlete's folder as the coach sees it from the chat: every pipeline shelf, only the one being filled usable.
  async function openAthleteFolder(aid, name, pid, mid, exportKind) {
    const [folder, inbox] = await Promise.all([api('/v3/connectors/folder'), api(`/v3/connectors/athletes/${aid}/inbox`)]);
    const dlg = $('athlete-folder-dialog'), body = $('af-body');
    $('af-context').textContent = `THE ATHLETE'S FOLDER · NOW FILLING ${pid}`;
    $('af-title').textContent = name;
    $('af-status').textContent = '';
    const mine = (p2, m2) => inbox.trials.filter(t => t.pipeline_id === p2 && t.module_id === m2);
    const expFits = inbox.exports.map(e => ({...e, n: exportKind ? (e.counts[exportKind] || 0) : 0})).filter(e => e.n);
    const firstExp = expFits.find(e => e.unfiled?.[exportKind])?.export_id;     // one export per round (it brings its own test)
    const partHTML = (sh, x) => {
      const cur = sh.id === pid && x.module_id === mid, ts = mine(sh.id, x.module_id);
      const head = `<div class="af-shelf-head"><span>${esc(x.name)}</span><span class="helper">${ts.length} trial(s)${x.mode === 'typed' ? ' · typed by the coach' : x.mode === 'checkin' ? ' · wellness check-in on the athlete\'s page' : ''}</span></div>`;
      if (!cur) return `<div class="af-part other">${head}</div>`;
      const fresh = ts.filter(t => !t.imported_at), old = ts.filter(t => t.imported_at);
      const rows = (fresh.length ? `<p class="af-new-head">New since your last import: ${fresh.length}</p>` : old.length ? '<p class="helper">Nothing new: every trial here is already imported.</p>' : '') + fresh.map(t => `<label class="af-trial"><input type="checkbox" data-af-trial="${esc(t.trial_id)}" checked>
          <span><strong class="af-role-${esc(t.role || 'baseline')}">${esc(trialName(t))}</strong><br><span class="helper">${esc(t.files.map(f => f.filename).join(', '))}${t.imported_at ? ` · already imported as ${esc(t.imported_role)}` : ''}</span></span>
          <select data-af-role="${esc(t.trial_id)}" aria-label="File as"><option value="baseline" ${t.role !== 'testing' ? 'selected' : ''}>Baseline</option><option value="testing" ${t.role === 'testing' ? 'selected' : ''}>The test</option></select></label>`).join('')
        + (old.length ? `<details class="af-old"><summary>Imported earlier: ${old.length} (not imported again)</summary>${old.map(t => `<div class="af-trial done"><span><strong class="af-role-${esc(t.imported_role || t.role || 'baseline')}">${esc(trialName(t))}</strong><br><span class="helper">${esc(t.files.map(f => f.filename).join(', '))} · imported ${esc((t.imported_at || '').slice(0, 10))} as ${esc(t.imported_role)}</span></span></div>`).join('')}</details>` : '');
      const exps = expFits.map(e => `<label class="af-trial"><input type="checkbox" data-af-export="${esc(e.export_id)}" ${e.export_id === firstExp ? 'checked' : ''}>
          <span><strong>${esc(e.source_name)}</strong><br><span class="helper">${e.n} ${esc(EXPORT_KINDS[exportKind] || 'items')}, ${esc(e.from || '')} to ${esc(e.to || '')}${e.n - (e.unfiled?.[exportKind] || 0) ? ` · ${e.n - (e.unfiled?.[exportKind] || 0)} already used` : ''}${e.ai_allowed ? '' : ' · no AI'}</span></span><span class="helper">the chat picks</span></label>`).join('');
      return `<div class="af-part">${head}${rows || exps ? rows + exps : '<p class="helper">The athlete has not added anything here yet.</p>'}</div>`;
    };
    body.innerHTML = `<div class="af-head"><span class="af-icon" aria-hidden="true">📁</span><div><strong>${esc(name)}</strong><span class="af-badge">Athlete</span>
        <p class="helper">What the athlete added, shelf by shelf. Only the ${esc(pid)} shelf can be used now; tick what to import and choose baseline or the test.</p></div></div>`
      + folder.shelves.map(sh => `<section class="af-shelf ${sh.id === pid ? 'current' : 'locked'}" ${sh.id === pid ? '' : 'aria-disabled="true" inert'}>
          <div class="af-shelf-head"><span><span class="af-pid">${esc(sh.id)}</span>${esc(sh.name)}</span>${sh.id === pid ? '<span class="status ready">now filling</span>' : ''}</div>
          ${sh.parts.map(x => partHTML(sh, x)).join('')}</section>`).join('')
      + `<div class="actions"><button type="button" class="primary-button" id="af-go">Import the ticked ones into the chat</button><button type="button" class="secondary-button" id="af-cancel">Cancel</button></div>`;
    body.querySelector('.af-shelf.current')?.scrollIntoView?.({block: 'nearest'});
    return new Promise(resolve => {
      let out = null;
      dlg.onclose = () => resolve(out);
      $('af-close').onclick = () => dlg.close();
      $('af-cancel').onclick = () => dlg.close();
      $('af-go').onclick = () => {
        const trials = [...body.querySelectorAll('[data-af-trial]:checked')].map(c => ({t: inbox.trials.find(t => t.trial_id === c.dataset.afTrial), role: body.querySelector(`[data-af-role="${c.dataset.afTrial}"]`).value}));
        const exportsSel = [...body.querySelectorAll('[data-af-export]:checked')].map(c => expFits.find(e => e.export_id === c.dataset.afExport));
        const tests = trials.filter(x => x.role === 'testing').length;
        if (tests > 1) { $('af-status').textContent = 'One test per round: choose the test for one trial only, then import the next one in the next round.'; $('af-status').className = 'import-status error'; return; }
        // each app export gives its own newest night / session / weigh-in as a test, so one export per round too
        if (tests + exportsSel.length > 1) { $('af-status').textContent = 'One test per round: an app export brings its own test, so tick one export (and no test trial) now; the others stay in the folder for the next round.'; $('af-status').className = 'import-status error'; return; }
        const had = (st.directory?.teams || []).flatMap(t => t.athletes).find(x => x.id === aid)?.shelves?.filter(s2 => s2.module_id === mid && s2.role === 'baseline').length || 0;
        if (tests && pid !== 'P02' && had + trials.filter(x => x.role === 'baseline').length < 2) { $('af-status').textContent = `A test needs at least 2 baselines: ${had} on file, ${trials.filter(x => x.role === 'baseline').length} ticked.`; $('af-status').className = 'import-status error'; return; }
        out = {trials, exports: exportsSel}; dlg.close();
      };
      dlg.showModal();
    });
  }
  async function fromAthlete(p, m, inbox, exportKind) {
    let n = 0;
    const pick = await openAthleteFolder(st.intake.athlete_id, athleteName(), p.id, m.id, EXPORT_KINDS[exportKind] ? exportKind : null);
    if (!pick || !(pick.trials.length || pick.exports.length)) { say('bot', `${m.name}: nothing was imported from the athlete's folder.`); return 'here'; }
    if (pick.trials.length) say('coach', `Import from ${athleteName()}'s folder: ${pick.trials.map(x => `${trialName(x.t)} as ${x.role === 'testing' ? 'the test' : 'a baseline'}`).join('; ')}`);
    const plan = [...pick.trials].sort((a, b) => (a.role === 'testing') - (b.role === 'testing') || String(a.t.date).localeCompare(String(b.t.date)));
    for (const {t, role} of plan) {
      try {
        const now = (await api(`/v3/connectors/athletes/${st.intake.athlete_id}/inbox?pipeline_id=${p.id}&module_id=${m.id}`)).trials.find(x => x.trial_id === t.trial_id);
        if (!now || now.imported_at) { say('bot', `${trialName(t)}: already imported${now?.imported_at ? ` on ${now.imported_at.slice(0, 10)}` : ''}, skipped.`); continue; }
        const files = await trialFiles(st.intake.athlete_id, t);
        const ok = await claimed(st.intake.athlete_id, t, role, () => chatImport(p, m, role, files, t.date, t.condition));
        if (ok === 'taken') say('bot', `${trialName(t)}: went into the pipelines by itself a moment ago, skipped.`);
        else if (ok) n++;
      } catch (e) { if (e instanceof Cancelled) throw e; say('bot', `${trialName(t)}: not imported. ${e.message}`); }
    }
    for (const e of pick.exports) n += await chatExport(p, m, e, exportKind);
    if (n) { st.intake.done[p.id] = 'added'; say('bot', `${m.name}: ${n} session(s) imported from ${athleteName()}'s folder.`); }
    else say('bot', `${m.name}: nothing was imported from the athlete's folder.`);
    return 'done';
  }
  let presetDate = null;
  // The athlete's form (owner 2026-12-11) sends a typed part as the entry JSON this app's own form writes (+ its video):
  // it is filed exactly as a typed session, with the protocol and label the form worked out.
  const FORM_ENTRY = /_entry_\d{8}\.json$/i;
  const isFormTrial = t => t.files.some(f => FORM_ENTRY.test(f.filename));
  async function formEntry(aid, p, m, role, files) {
    const ej = files.find(f => FORM_ENTRY.test(f.name)), doc = JSON.parse(await ej.text()), meta = doc.atlas_form || {};
    delete doc.atlas_form;
    let shelf = null;
    try {
      shelf = await post('/v3/shelves', {athlete_id: aid, pipeline_id: p.id, module_id: m.id, role, protocol: (meta.protocol || 'form').slice(0, 40),
        label: (meta.label || ej.name).slice(0, 120), measurement_date: doc.date || null});
      const fd = new FormData();
      fd.append('uploads', new File([JSON.stringify(doc, null, 1)], ej.name, {type: 'application/json'}));
      files.filter(f => f !== ej).forEach(f => fd.append('uploads', f));
      await api(`/v3/shelves/${shelf.id}/files`, {method: 'POST', body: fd});
      return true;
    } catch (e) {
      if (shelf) await api('/v3/shelves/' + shelf.id, {method: 'DELETE'}).catch(() => null);
      throw e;
    }
  }
  async function chatImport(p, m, role, files, date = null, condition = null) {
    const f = files[0], names = files.map(x => x.name).join(', ');
    if (files.some(x => FORM_ENTRY.test(x.name))) {
      say('bot', `Importing ${m.name} from the athlete's form${date ? ` (${date})` : ''} as ${role === 'testing' ? 'the testing session' : 'a baseline'}.`);
      return formEntry(st.intake.athlete_id, p, m, role, files);
    }
    say('bot', `Importing ${names}${date ? ` (${date})` : ''} as ${role === 'testing' ? 'the testing session' : 'a baseline'}.`);
    if (p.id === 'P02') {
      const fd = new FormData(); fd.append('classification', role); files.forEach(x => fd.append('uploads', x));
      const r = await api(`/v2/athletes/${st.intake.athlete_id}/recordings`, {method: 'POST', body: fd});
      say('bot', `Saved ${r.source_name} in the P02 EEG library.`); return true;
    }
    if (m.adapter?.entry_form) {
      presetFile = f; presetDate = date; st.trialDate = date;
      try { return (await session(p, m, role, role === 'testing' ? 'Testing session' : 'Baseline')) > 0; }
      finally { presetFile = null; presetDate = null; st.trialDate = null; }
    }
    let shelf = null;
    try {
      shelf = await post('/v3/shelves', {athlete_id: st.intake.athlete_id, pipeline_id: p.id, module_id: m.id, role, protocol: condition || protocolFor(m.id),
        label: f.name.replace(/\.[^.]+$/, '').slice(0, 100) + (files.length > 1 ? ` (+${files.length - 1})` : ''), measurement_date: date || dateInName(f.name)});
      const fd = new FormData(); files.forEach(x => fd.append('uploads', x));
      const r = await api(`/v3/shelves/${shelf.id}/files`, {method: 'POST', body: fd});
      say('bot', `Saved ${names} (${r.shelf.status}${r.shelf.missing.length ? `; still needs ${r.shelf.missing.join('; ')}` : ''}).`);
      await loadDirectory();
      return true;
    } catch (e) {
      if (shelf) await api('/v3/shelves/' + shelf.id, {method: 'DELETE'}).catch(() => null);
      throw e;
    }
  }
  async function chatExport(p, m, e, kind) {
    if (kind === 'weight') return chatWeighins(p, m, e);
    const base = `/v3/connectors/athletes/${st.intake.athlete_id}/exports/${e.export_id}`;
    let items = (await api(`${base}/items?kind=${kind}&days=3650`)).items.filter(i => !i.imported);
    const word = EXPORT_KINDS[kind];
    let event = null;
    if (kind === 'activity') {
      // the event with enough sessions, not just the newest session's event (a single 2000 m row last must not hide 7 runs)
      const byEvent = {};
      items.forEach(i => { (byEvent[i.suggested_event || ''] ||= []).push(i); });
      const ok = Object.entries(byEvent).filter(([ev, xs]) => ev && xs.length >= 3).sort((x, y) => y[1].length - x[1].length);
      if (ok.length > 1) event = await ask({text: `${e.source_name} has sessions of several events. Which event is this round?`,
        chips: ok.map(([ev, xs], k) => ({label: `${ev} (${xs.length})`, value: ev, primary: !k})).concat({label: 'Leave it', value: null})});
      else event = ok.length ? ok[0][0] : (items[0]?.suggested_event || null);
      if (ok.length > 1 && !event) return 0;
      items = items.filter(i => i.suggested_event === event);
    }
    if (items.length < 3) {
      const set0 = kind === 'sleep' ? (m.adapter?.entry_options?.settings || ['home'])[0] : null;
      const later = await laterRound(st.intake.athlete_id, p.id, m.id, kind, items, set0);
      if (later && await ask({text: `${e.source_name} has ${items.length} new ${word}${event ? ` of "${event}"` : ''}. ${later[2]} baseline ${word} are already on file. File the newest (${later[1][0].date}) as this round's test?`,
        chips: [{label: 'Yes, file the test', value: true, primary: true}, {label: 'Leave it', value: null}]})) {
        const t = await post(`${base}/import`, {kind, role: 'testing', item_ids: [later[1][0].id], event: later[0] || null, setting: set0});
        say('bot', `Filed the test (${later[1][0].date}) from ${e.source_name}.`);
        await loadDirectory();
        return t.created.length;
      }
      say('bot', `${e.source_name}: ${items.length} ${word}${event ? ` of ${event}` : ''}, not enough for 2 baselines and a test.`); return 0;
    }
    const most = Math.min(items.length - 1, 30);
    const k = await ask({text: `${e.source_name} (${e.from} to ${e.to}) has ${items.length} ${word}${event ? ` of "${event}"` : ''}. The newest (${items[0].date}) becomes the test. How many ${word} before it are the baselines?`,
      chips: [...new Set([2, 3, 5, 7, most])].filter(x => x >= 2 && x <= most).map(x => ({label: String(x), value: x, primary: x === Math.min(7, most)})).concat({label: 'Leave it', value: null})});
    if (!k) return 0;
    const setting = kind === 'sleep' ? await ask({text: 'Where did the athlete sleep on these nights?', chips: (m.adapter?.entry_options?.settings || ['home']).map((x, i) => ({label: x, value: x, primary: !i}))}) : null;
    const b = await post(`${base}/import`, {kind, role: 'baseline', item_ids: items.slice(1, k + 1).map(i => i.id), event, setting});
    const t = await post(`${base}/import`, {kind, role: 'testing', item_ids: [items[0].id], event, setting});
    say('bot', `Filed ${b.created.length} baseline ${word} and the test (${items[0].date}) from ${e.source_name}${e.ai_allowed ? '' : '. Oura data stays out of the AI analysis'}.`);
    await loadDirectory();
    return b.created.length + t.created.length;
  }
  // Weigh-ins from the athlete's watch / scale export (P07): each one fills a P07 day's date, weight and body fat;
  // the coach confirms them and adds the foods. Saved days are recorded so they are not offered again.
  async function chatWeighins(p, m, e) {
    const base = `/v3/connectors/athletes/${st.intake.athlete_id}/exports/${e.export_id}`;
    const items = (await api(`${base}/items?kind=weight&days=3650`)).items.filter(i => !i.imported);
    if (items.length < 3) { say('bot', `${e.source_name}: ${items.length} weigh-in(s) not used yet, not enough for 2 baselines and a test.`); return 0; }
    const most = Math.min(items.length - 1, 30);
    const k = await ask({text: `${e.source_name} (${e.from} to ${e.to}) has ${items.length} weigh-ins not used yet. The newest (${items[0].date}) becomes the test day. How many weigh-ins before it are the baseline days? For each day I fill in the weight and you add the foods eaten.`,
      chips: [...new Set([2, 3, 5, 7, most])].filter(x => x >= 2 && x <= most).map(x => ({label: String(x), value: x, primary: x === Math.min(3, most)})).concat({label: 'Leave it', value: null})});
    if (!k) return 0;
    const plan = [...items.slice(1, k + 1).reverse().map((i, n) => ({i, role: 'baseline', label: `Baseline ${n + 1} of ${k}`})), {i: items[0], role: 'testing', label: 'Testing session'}];
    let n = 0;
    for (const {i, role, label} of plan) {
      const sm = i.summary || {};
      say('bot', `Weigh-in ${i.date}: ${i.title} from ${e.source_name}.`);
      presetVals = {'ent-date': i.date, 'ent-bm': sm.body_mass_kg, 'ent-bf': sm.body_fat_pct, 'ent-bfm': sm.body_fat_pct != null ? (sm.body_fat_method || 'bia_scale') : null};
      st.lastSavedShelf = null;
      let ok = 0;
      try { ok = await session(p, m, role, label); } finally { presetVals = null; }
      if (ok && st.lastSavedShelf) { await post(`${base}/used`, {item_id: i.id, shelf_id: st.lastSavedShelf, role}); n++; }
    }
    await loadDirectory();
    return n;
  }
  async function runPart(p, m) {
    if (m.adapter?.entry_form !== 'checkin') { const via = await viaApps(p, m); if (via !== 'here') return; }
    const ef = m.adapter?.entry_form, noun = NOUN[ef] || NOUN[m.id] || 'baseline sessions';
    const hint = ef && ENTRY_HINT[ef] ? ` ${ENTRY_HINT[ef]}` : '';
    const n = await ask({text: `${m.name}: how many baseline ${noun.replace(/^baseline /, '')} will you add? At least 2 are needed for a comparison; more make the baseline steadier. Then I will ask for the testing one.${hint}`,
      input: 'number', min: 2, max: 30, step: 1, integer: true, placeholder: 'Number of baselines', chips: [2, 3, 4, 5].map(k => ({label: String(k), value: k})).concat({label: `Skip ${m.name}`, value: null})});
    if (n === null) return;
    let ok = 0;
    if (ef === 'checkin') return checkinPart(p, m, n);
    for (let i = 1; i <= n; i++) ok += await session(p, m, 'baseline', `Baseline ${i} of ${n}`);
    ok += await session(p, m, 'testing', 'Testing session');
    st.intake.done[p.id] = 'added';
    say('bot', `${m.name}: ${ok} session(s) saved.`);
  }
  // Starts every part that now has enough data (same validate + run calls as the pipeline page, default settings).
  async function runParts(p, parts) {
    const started = [], notRun = [];
    await loadDirectory();
    const recent = (await api('/v3/jobs?limit=200')).jobs;      // a saved testing session is analysed straight away
    const a = st.directory.teams.flatMap(t => t.athletes).find(x => x.id === st.intake.athlete_id);
    // A running analysis of this athlete marks all of the athlete's shelves as busy, so parts are run one after another.
    const idle = async () => {
      for (let i = 0; i < 120; i++) {
        const js = (await api('/v3/jobs?limit=200')).jobs;
        if (!js.some(j => (j.athlete_id === st.intake.athlete_id || j.target_id === st.intake.athlete_id) && INTAKE_ACTIVE.includes(j.status))) return;
        await new Promise(r => setTimeout(r, 2000));
      }
    };
    for (const m of parts) {
      if (!(a?.shelves || []).some(s => s.module_id === m.id)) continue;
      // Later rounds (owner 2026-12-09): when several new tests arrived since the last import, each one gets its own
      // report against the baselines, oldest first, so no round is skipped (also a new test dated before an older one).
      const fresh = (a.shelves || []).filter(s => s.module_id === m.id && s.role === 'testing' && s.status === 'Ready')
        .sort((x, y) => String(x.measurement_date || x.created_at).localeCompare(String(y.measurement_date || y.created_at)));
      if (fresh.length) {
        for (const t of fresh) {
          await idle();
          const b = {mode: 'athlete', target_id: st.intake.athlete_id, pipeline_id: p.id, module_id: m.id, test_shelf_id: t.id, params: {}};
          const v = await post('/v3/jobs/validate', b);
          if (!v.eligible) { notRun.push(`${m.name} (${t.label}): ${[...(v.reasons || []), ...(v.blocked || []).flatMap(x => x.reasons || [])].join(' ') || 'not enough data yet.'}`); continue; }
          const r = await post('/v3/jobs', b);
          (st.intake.runs[p.id] ||= []).push({kind: 'v3', id: r.id, module: `${m.name} (${t.label})`, status: r.status || 'queued', pid: p.id, who: athleteName()});
          started.push(`${m.name} (${t.label})`);
        }
        continue;
      }
      await idle();
      const body = {mode: 'athlete', target_id: st.intake.athlete_id, pipeline_id: p.id, module_id: m.id, params: {}};
      const v = await post('/v3/jobs/validate', body);
      const auto = recent.find(j => j.athlete_id === st.intake.athlete_id && j.pipeline_id === p.id && j.module_id === m.id && !(st.intake.runs[p.id] || []).some(r => r.id === j.id));
      if (!v.eligible && auto) {
        (st.intake.runs[p.id] ||= []).push({kind: 'v3', id: auto.id, module: m.name, status: auto.status, pid: p.id, who: athleteName()});
        started.push(`${m.name} (started when the testing session was saved${auto.status === 'completed' ? ', report ready' : ''})`); continue;
      }
      if (!v.eligible) { notRun.push(`${m.name}: ${[...(v.reasons || []), ...(v.blocked || []).flatMap(b => b.reasons || [])].join(' ') || 'not enough data yet.'}`); continue; }
      const r = await post('/v3/jobs', body);
      (st.intake.runs[p.id] ||= []).push({kind: 'v3', id: r.id, module: m.name, status: r.status || 'queued', pid: p.id, who: athleteName()});
      started.push(r.reused ? `${m.name} (already processed when the testing session was saved)` : m.name);
    }
    if (started.length || notRun.length) say('bot', [started.length ? `${p.id}: analysing ${started.join(', ')}. It keeps running while we move on.` : '', ...notRun.map(x => `Not analysed yet, ${x}`)].filter(Boolean).join('\n'));
    saveIntake(); renderRail(); watchIntake();
  }

  // ---- one session (shelf) of one part: a form asked field by field, or an upload
  async function session(p, m, role, label) {
    const ef = m.adapter?.entry_form;
    for (;;) {
      const ok = ef ? await formSession(p, m, role, label) : await uploadSession(p, m, role, label);
      if (ok !== 'retry') return ok ? 1 : 0;
    }
  }
  async function uploadSession(p, m, role, label) {
    const ad = m.adapter || {}, fixtures = ad.fixtures || [];
    const accept = m.id === 'hrv' ? HRV_ACCEPT : ad.accept;
    const kinds = (m.inputs || []).filter(i => i.status === 'supported').map(i => `${i.label} (${i.formats})`).join('; ');
    const ans = await ask({text: `${m.name}, ${label.toLowerCase()}: ${UPLOAD_ASK[m.id] || `please upload the ${m.name} data`}.${kinds ? `\nAccepted: ${kinds}.` : ''}`,
      upload: {accept, multiple: true, label: 'Add the file(s)'},
      chips: [...(fixtures.length ? [{label: 'Use a labelled synthetic test file', value: 'fixture'}] : []), {label: 'Skip this session', value: null}]});
    if (ans === null) return false;
    let fixtureId = null;
    if (ans === 'fixture') fixtureId = await ask({text: 'Which synthetic test file? Reports made from it are marked SYNTHETIC.', chips: fixtures.map(f => ({label: f.label, value: f.id}))});
    let shelf = null;
    try {
      shelf = await post('/v3/shelves', {athlete_id: st.intake.athlete_id, pipeline_id: p.id, module_id: m.id, role, protocol: protocolFor(m.id)});
      let r;
      if (fixtureId) r = await post(`/v3/shelves/${shelf.id}/fixture`, {fixture_id: fixtureId});
      else { const fd = new FormData(); ans.forEach(f => fd.append('uploads', f)); r = await api(`/v3/shelves/${shelf.id}/files`, {method: 'POST', body: fd}); }
      while (r.shelf.missing.length) {
        const more = await ask({text: `Stored, but this shelf still needs: ${r.shelf.missing.join('; ')}. Add the missing file(s).`, upload: {accept, multiple: true, label: 'Add the missing file(s)'}, chips: [{label: 'Leave it for now', value: null}]});
        if (more === null) break;
        const fd = new FormData(); more.forEach(f => fd.append('uploads', f));
        r = await api(`/v3/shelves/${shelf.id}/files`, {method: 'POST', body: fd});
      }
      say('bot', `Saved ${label.toLowerCase()} (${r.shelf.status}).`);
      await loadDirectory();
      return true;
    } catch (e) {
      if (e instanceof Cancelled) throw e;
      if (shelf) await api('/v3/shelves/' + shelf.id, {method: 'DELETE'}).catch(() => null);
      return retryOrSkip(e.message);
    }
  }
  async function retryOrSkip(msg) {
    const again = await ask({text: `That was not saved: ${msg}`, chips: [{label: 'Try again', value: true, primary: true}, {label: 'Skip this session', value: false}]});
    return again ? 'retry' : false;
  }

  // The entry form is rendered off screen in the entry dialog and filled from the answers, field by field.
  const fieldLabel = el => {
    const lab = el.closest('label'); if (!lab) return el.placeholder || el.id.replace('ent-', '');
    const c = lab.cloneNode(true); c.querySelectorAll('small, select, input, ul, button').forEach(x => x.remove());
    return c.textContent.replace(/\s+/g, ' ').trim();
  };
  const fieldHelp = el => [...(el.closest('label')?.querySelectorAll('small.secondary-text') || [])].map(s => s.textContent.trim()).filter(Boolean).join(' ');
  const setVal = (el, v) => { el.value = v; el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); };
  function usableField(el) {
    if (el.disabled || el.type === 'hidden' || el.type === 'search' && !el.closest('[data-place]')) return false;
    if (el.closest('[hidden]') || el.closest('#ent-foods') || el.closest('#ent-rows')) return false;
    return true;
  }
  async function formSession(p, m, role, label) {
    const part = m.adapter.entry_form, body = $('atlas-entry-body');
    st.entryAthlete = st.intake.athlete_id;
    body.innerHTML = entryForm(part, m); wireEntry(part, m);
    $('atlas-entry-status').textContent = ''; $('atlas-entry-status').className = 'import-status';
    say('bot', `${m.name}, ${label.toLowerCase()}.`);
    const seen = new Set(); let moreAsked = false, flightAsked = false, wxAsked = false;
    for (;;) {
      const el = [...body.querySelectorAll('input, select')].find(x => !seen.has(x) && usableField(x));
      if (!el) break;
      const moreBox = el.closest('.atlas-entry-more');
      if (moreBox && !moreAsked && presetFile && moreBox.querySelector('input[type=file]')) moreAsked = true;   // the athlete's file goes there
      if (moreBox && !moreAsked) {
        moreAsked = true;
        const yes = await ask({text: 'Do you want to add the optional details too?', chips: [{label: 'Yes', value: true}, {label: 'No, save it', value: false, primary: true}]});
        if (!yes) { moreBox.querySelectorAll('input, select').forEach(x => seen.add(x)); continue; }
      }
      if (part === 'conditions' && el.id === 'ent-temp' && !wxAsked) {
        wxAsked = true;
        if (await sourceWeather()) { ['temp', 'rh', 'wind', 'rain', 'cloud'].forEach(k => seen.add($('ent-' + k))); continue; }
      }
      if (part === 'conditions' && el.id === 'ent-jl' && !flightAsked) {
        flightAsked = true;
        const flew = await ask({text: 'Did the athlete fly before this day?', chips: [{label: 'Yes', value: true}, {label: 'No', value: false}]});
        if (flew) { $('ent-add-flight').click(); say('bot', 'Then I need the start and end city with the local departure and arrival times. Atlas works out the flight time, the time zones crossed and the expected jet lag from them.'); continue; }
      }
      seen.add(el);
      await askField(el, part);
    }
    if (part === 'intake') await askFoods();
    const status = $('atlas-entry-status');
    if (part === 'checkin') await sendCheckin(st.intake.athlete_id, role);
    else if (FILE_ONLY[part]) await saveFileEntry(st.intake.athlete_id, m, part, role);
    else await saveEntry(st.intake.athlete_id, m, part, role);
    if (status.className.includes('error')) return retryOrSkip(status.textContent);
    say('bot', role === 'testing' ? 'Saved the testing session. It is being compared with the baselines now.' : `Saved ${label.toLowerCase()}.`);
    return true;
  }
  async function askField(el, part) {
    const askF = q => ask({field: el.id, ...q});      // tags the question with the field it fills
    const lab = fieldLabel(el), help = fieldHelp(el), optional = !el.required && !el.closest('#ent-flight');   // a flight the coach said yes to needs all four answers
    const skip = optional ? [{label: 'Skip', value: null}] : [];
    const text = `${lab}${optional && !/optional/i.test(lab) ? ' (optional)' : ''}?${help ? `\n${help}` : ''}`;
    if (el.tagName === 'SELECT') {
      if (presetVals && presetVals[el.id] != null && [...el.options].some(o => o.value === presetVals[el.id])) setVal(el, presetVals[el.id]);
      const opts = [...el.options].filter(o => o.value !== '');
      const v = await askF({text, chips: opts.map(o => ({label: o.textContent.trim(), value: o.value, primary: o.selected && el.value !== ''})).concat(el.querySelector('option[value=""]') ? skip : [])});
      if (v !== null) setVal(el, v);
      return;
    }
    if (el.type === 'file') {
      if (presetFile) {
        const f = presetFile; presetFile = null;
        say('bot', `${lab}: using ${f.name} from the athlete's folder.`);
        const dt = new DataTransfer(); dt.items.add(f); el.files = dt.files; el.dispatchEvent(new Event('change', {bubbles: true}));
        return;
      }
      const v = await askF({text, upload: {accept: el.accept, multiple: false, label: 'Add the file'}, chips: skip});
      if (v) { const dt = new DataTransfer(); dt.items.add(v[0]); el.files = dt.files; el.dispatchEvent(new Event('change', {bubbles: true})); }
      return;
    }
    if (el.closest('[data-place]')) return askPlace(el, text, optional, askF);
    if (presetDate && el.type === 'date') { setVal(el, presetDate); presetDate = null; }
    if (presetVals && presetVals[el.id] != null && el.tagName !== 'SELECT') setVal(el, String(presetVals[el.id]));
    const def = el.value ? [{label: el.type === 'date' && el.value === today() ? `Today (${el.value})` : `Use ${el.value}`, value: el.value, primary: true}] : [];
    const v = await askF({text, input: ['number', 'date', 'time', 'datetime-local', 'email'].includes(el.type) ? el.type : 'text', min: el.min === '' ? undefined : +el.min, max: el.max === '' ? undefined : +el.max,
      placeholder: el.placeholder || lab, chips: def.concat(skip)});
    setVal(el, v === null ? '' : String(v));
  }
  async function askPlace(el, text, optional, ask) {
    const box = el.closest('[data-place]');
    for (;;) {
      const chips = (box.dataset.pid ? [{label: `Use ${box.dataset.label}`, value: '__keep', primary: true}] : []).concat(optional ? [{label: 'Skip', value: null}] : []);
      const q = await ask({text: `${text}\nType the city name.`, input: 'text', placeholder: 'e.g. Denver', chips});
      if (q === '__keep') return;
      if (q === null) { delete box.dataset.pid; delete box.dataset.label; el.value = ''; return; }
      const res = await api('/v3/places?limit=8&q=' + encodeURIComponent(q));
      if (!res.places.length) { say('bot', `No city matches "${q}" (cities with 15,000+ people). Try another spelling or a nearby city.`); continue; }
      const pick = await ask({text: 'Which one?', chips: res.places.map(x => ({label: `${x.label}${x.elevation_m != null ? ` (${x.elevation_m} m)` : ''}`, value: x})).concat({label: 'None of these', value: null})});
      if (!pick) continue;
      box.dataset.pid = pick.geonameid; box.dataset.label = pick.label; el.value = pick.label;
      return;
    }
  }
  async function sourceWeather() {
    const b = document.querySelector('[data-place="place"]');
    const how = await ask({text: `Now the weather conditions${b?.dataset.pid ? ` in ${b.dataset.label.split(',')[0]} on ${$('ent-date').value} at ${$('ent-sesstime').value || '12:00'}` : ''}. Shall I find them (the nearest weather station's record for a past session, the forecast for an upcoming one), or will you type the temperature, humidity, wind, rain and cloud cover?`,
      chips: [...(b?.dataset.pid ? [{label: 'Find the weather', value: 'source', primary: true}] : []), {label: 'I will type them', value: 'type'}]});
    if (how !== 'source') return false;
    $('ent-getwx').click();
    const out = $('ent-wx-status');
    for (let i = 0; i < 40 && /Finding the weather|Past sessions:/.test(out.textContent); i++) await new Promise(r => setTimeout(r, 500));
    if (!st.wx) { say('bot', `I could not source it (${out.textContent}). Please type the values.`); return false; }
    say('bot', out.textContent);
    return true;
  }
  async function askFoods() {
    let n = 0;
    say('bot', 'Now the foods and drinks eaten that day, one at a time. Include oils, sauces and drinks.');
    for (;;) {
      const q = await ask({text: n ? 'Next food or drink? Type part of its name, or press Done.' : 'What was the first food or drink? Type part of its name, for example "oats" or "chicken breast roasted".',
        input: 'text', placeholder: 'Food name', chips: n ? [{label: 'Done', value: null, primary: true}] : []});
      if (q === null) break;
      const res = await api('/v3/foods?limit=8&q=' + encodeURIComponent(q));
      if (!res.foods.length) { say('bot', `No food matches "${q}". Try fewer or different words.`); continue; }
      const f = await ask({text: 'Which one is it?', chips: res.foods.map(x => ({label: `${x.name} (${x.per_100g.energy_kcal ?? '?'} kcal per 100 g)`, value: x})).concat({label: 'None of these', value: null})});
      if (!f) continue;
      const g = await ask({text: `How many grams of ${f.name}?`, input: 'number', min: 0.1, max: 5000, placeholder: 'grams'});
      let row = [...document.querySelectorAll('#ent-foods [data-food-row]')].find(r => !r.dataset.fdc && !r.querySelector('[data-k=name]').value);
      if (!row) { $('ent-add-food').click(); row = $('ent-foods').lastElementChild; }
      row.dataset.fdc = f.fdc_id; row.dataset.per = JSON.stringify(f.per_100g);
      row.querySelector('[data-k=name]').value = f.name; row.querySelector('[data-k=grams]').value = g; n++;
    }
  }
  async function checkinPart(p, m, n) {
    const fake = {...m};
    const ok = await formSession(p, fake, 'baseline', 'Baseline check-in 1');
    let sent = ok === true ? 1 : 0;
    for (let i = 2; i <= n && sent; i++) { $('atlas-entry-status').className = 'import-status'; await sendCheckin(st.intake.athlete_id, 'baseline'); if (!$('atlas-entry-status').className.includes('error')) sent++; }
    say('bot', `${sent} baseline check-in(s) created. The athlete answers each one by email; when 2 are answered, send the testing check-in from the P06 page (an answered testing check-in is compared automatically).`);
    st.intake.done[p.id] = 'sent';
  }

  // ---- P02 EEG keeps its own /api/v2 endpoints (the Neuro-Buddy workspace); teams and athletes are shared.
  async function eegScript(p) {
    const via = await viaApps(p, p.modules.find(x => x.id === 'eeg'));
    if (via === 'skip') { st.intake.done.P02 = 'skipped'; return; }
    if (via === 'done') return continueEEG();
    const n = await ask({text: `${p.id} ${p.name}. How many baseline EEG recordings will you add for ${athleteName()}? At least 2; then one testing recording.`,
      input: 'number', min: 2, max: 20, step: 1, integer: true, placeholder: 'Number of baseline recordings', chips: [2, 3, 4].map(k => ({label: String(k), value: k})).concat({label: 'Skip P02', value: null})});
    if (n === null) { st.intake.done.P02 = 'skipped'; return; }
    const slot = (role, i, label) => `<div class="intake-slot" data-slot="${role}-${i}"><span class="intake-slot-name">${esc(label)}</span>
      <label class="intake-plus" title="Add the files of this recording"><input type="file" multiple data-eeg-role="${role}" accept=".edf,.bdf,.set,.fdt,.vhdr,.eeg,.vmrk,.fif"><span class="intake-plus-btn" aria-hidden="true">+</span></label><span class="intake-slot-state">empty</span></div>`;
    const widget = `<div class="intake-slots">${Array.from({length: n}, (_, i) => slot('baseline', i + 1, `Baseline ${i + 1}`)).join('')}${slot('testing', 1, 'Testing')}</div>
      <p class="helper">One recording per slot: an .edf, .bdf or .fif file, or a .set with its .fdt, or a .vhdr with its .eeg and .vmrk. Files are saved in the P02 EEG library as soon as you add them.</p>`;
    const go = await ask({text: `Here are ${n} baseline slots and the testing slot. Press + on each slot and add that recording's files.`, widget,
      chips: [{label: 'Continue', value: true, primary: true}, {label: 'Skip P02', value: false}],
      onRender: box => box.querySelectorAll('[data-eeg-role]').forEach(inp => inp.addEventListener('change', () => safe(async () => {
        const row = inp.closest('.intake-slot'), state = row.querySelector('.intake-slot-state');
        const fd = new FormData(); fd.append('classification', inp.dataset.eegRole); [...inp.files].forEach(f => fd.append('uploads', f));
        state.textContent = 'uploading…'; state.className = 'intake-slot-state';
        try { const r = await api(`/v2/athletes/${st.intake.athlete_id}/recordings`, {method: 'POST', body: fd}); state.textContent = `✓ ${r.source_name}`; state.className = 'intake-slot-state ok'; row.querySelector('.intake-plus').hidden = true; }
        catch (e) { state.textContent = e.message; state.className = 'intake-slot-state error'; inp.value = ''; }
      })))});
    if (!go) { st.intake.done.P02 = 'skipped'; return; }
    await continueEEG();
  }
  async function continueEEG() {
    const lib = await api('/v2/library');
    const recs = lib.teams.flatMap(t => t.athletes).find(x => x.id === st.intake.athlete_id)?.recordings || [];
    if (!recs.length) { st.intake.done.P02 = 'nothing added'; say('bot', 'P02: no EEG recordings, nothing was run.'); return; }
    try {
      const r = await post('/v2/jobs', {mode: 'athlete', target_id: st.intake.athlete_id});
      (st.intake.runs.P02 ||= []).push({kind: 'v2', id: r.id, module: 'EEG', status: r.status || 'queued', pid: 'P02', who: athleteName()});
      st.intake.done.P02 = 'added';
      say('bot', 'P02: EEG comparison started. It keeps running while we move on.');
      watchIntake();
    } catch (e) { st.intake.done.P02 = 'not run'; say('bot', `P02: recordings saved, but the comparison was not run. ${e.message}`); }
  }

  // "Saved so far" for the current pipeline: the same directory markup and buttons as the pipeline page.
  function renderIntakePanel() {
    const p = st.pipeline, a = st.directory.teams.flatMap(t => t.athletes).find(x => x.id === st.intake.athlete_id);
    if (!a || !intakeParts(p).length) { $('intake-panel').innerHTML = ''; return; }
    const n = a.shelves.length, open = st.intakeSavedOpen ? 'open' : '';
    $('intake-panel').innerHTML = `<details class="intake-saved" ${open}><summary>Saved so far in ${esc(p.id)}: ${n} session(s). Open to check, add or delete.</summary><div class="tree intake-tree">${athleteHTML(a, p.id, '__intake')}</div></details>`;
    $('intake-panel').querySelector('details').addEventListener('toggle', e => { st.intakeSavedOpen = e.target.open; });
  }
  $('intake-panel').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.intakeAi) { safe(intakeAI); return; }
    if (b.dataset.intakeNew) { newFromAthlete(); return; }
    if (b.dataset.intakeAnother) { say('coach', 'Start another athlete'); switchConvo(`team:${st.intake.team_id}`, freshConvo({id: st.intake.team_id, name: st.intake.team_name}, null)); return; }
    if (st.intake.pid) treeClick(e);
  });

  // Background status of every run started from the intake (survives moving between steps).
  function watchIntake() {
    clearTimeout(st.intakeTimer);
    const all = Object.values(st.intake?.runs || {}).flat();
    const live = all.filter((r, i) => INTAKE_ACTIVE.includes(r.status) && all.findIndex(x => x.id === r.id && INTAKE_ACTIVE.includes(x.status)) === i);
    if (!live.length) return;
    st.intakeTimer = setTimeout(() => safe(async () => {
      for (const r of live) {
        const j = await api((r.kind === 'v2' ? '/v2/jobs/' : '/v3/jobs/') + r.id).catch(() => null);
        if (!j || j.status === r.status) continue;
        all.filter(x => x.id === r.id).forEach(x => { x.status = j.status; });   // one line per run, even if listed twice
        if (!INTAKE_ACTIVE.includes(j.status)) {
          const pid = r.pid || Object.keys(st.intake.runs).find(k => st.intake.runs[k].includes(r));
          const who = r.who && r.who !== athleteName() ? `${r.who}, ` : '';          // the team conversation names the athlete
          const msg = j.status === 'completed' ? `${who}${pid} ${r.module}: report ready.` : `${who}${pid} ${r.module}: ${j.status}. ${j.error || ''}`.trim();
          if (st.ask) { const a = st.ask; st.intake.log.splice(st.intake.log.length - 1, 0, {who: 'bot', text: msg, at: Date.now()}); saveIntake(); renderIntakeLog(); } else say('bot', msg);
        }
      }
      saveIntake(); renderRail();
      if (st.intake.step === 'done') await intakeDone(false);
      watchIntake();
    }), 2500);
  }
  async function intakeDone(announce) {
    $('intake-actions').innerHTML = analyzeBtn();
    const runs = Object.entries(st.intake.runs).flatMap(([pid, rs]) => rs.map(r => ({pid, ...r}))).filter((r, i, all) => all.findIndex(x => x.id === r.id) === i);
    const busy = runs.filter(r => INTAKE_ACTIVE.includes(r.status)).length;
    if (announce) say('bot', `That was every pipeline for ${athleteName()}. ${runs.length ? `${runs.length} analysis run(s) started${busy ? `, ${busy} still running` : ''}.` : 'Nothing was analysed.'} Every result is in Reports and on each pipeline page. When the runs finish, the AI report across all pipelines is made automatically.`);
    $('intake-panel').innerHTML = `<table class="atlas-input-table"><thead><tr><th>Pipeline</th><th>Part</th><th>Status</th></tr></thead><tbody>${runs.map(r => `<tr><td>${esc(r.pid)}</td><td>${esc(r.module)}</td><td>${badge(r.status)}</td></tr>`).join('') || '<tr><td colspan="3">No runs.</td></tr>'}</tbody></table>
      <div class="actions"><button type="button" class="secondary-button" data-intake-ai="1" title="The AI report is made by itself after an import; this makes a new one now" ${busy || !runs.some(r => r.status === 'completed') ? 'disabled' : ''}>Make the AI report again</button><a class="secondary-button" href="#ai">Open the Advanced Analysis Buddy</a><a class="secondary-button" href="#reports">Open Reports</a><button type="button" class="secondary-button" data-intake-new="1">New from the athlete</button><button type="button" class="secondary-button" data-intake-another="1">Start another athlete</button></div>
      ${busy ? '<p class="helper">The analysis is running by itself; the AI report follows automatically when every run has finished.</p>' : ''}<div id="intake-ai-status"></div>`;
    renderRail();
  }
  async function intakeAI() {
    const r = await post('/v3/ai/jobs', {items: [{kind: 'athlete', id: st.intake.athlete_id}], date_range_days: null});
    say('bot', 'AI report started. It reads every pipeline report of this athlete and usually takes a few minutes.');
    $('intake-ai-status').innerHTML = '<p class="helper">AI report running…</p>';
    for (;;) {
      await new Promise(res => setTimeout(res, 3000));
      const j = await api('/v3/ai/jobs/' + r.id);
      if (['queued', 'running'].includes(j.status)) continue;
      const kid = (j.result?.children || [])[0];
      say('bot', kid?.report_id ? 'AI report ready. Open it in the Advanced Analysis Buddy, next to the coach chat.' : `AI report ${j.status}. ${j.error || kid?.error || ''}`.trim());
      $('intake-ai-status').innerHTML = kid?.report_id ? '<a class="primary-button" href="#ai">Open the Advanced Analysis Buddy</a>' : '';
      break;
    }
  }

  // ---- entry (owner 2026-12-09): "Enter as coach" opens this app; "Enter as athlete" joins a team with the coach's
  // team ID (or opens the athlete's own Atlas again). No login (owner decision): the choice is kept for this tab only,
  // and an athlete's own Atlas links are kept on their device so they can come back.
  const ROLE = 'atlas.role', MINE = 'atlas.athlete.mine';
  const mine = () => { try { return JSON.parse(localStorage.getItem(MINE) || '[]'); } catch { return []; } };
  function showEntry(panel) {
    $('entry').hidden = false;
    $('entry-choose').hidden = panel !== 'choose'; $('entry-athlete').hidden = panel !== 'athlete'; $('entry-buddies').hidden = panel !== 'buddies';
    if (panel === 'buddies') setTimeout(() => document.querySelector('#entry-buddies [data-buddy].active, #entry-buddies [data-buddy]')?.focus(), 50);
    if (panel === 'athlete') {
      const m = mine();
      $('entry-mine').innerHTML = m.length ? `<h2>Your Atlas</h2><p>Open the Atlas you joined on this device:</p><div class="entry-mine">${m.map(x =>
        `<a class="primary-button" href="${esc(x.link)}">${esc(x.name)} · ${esc(x.team)}</a>`).join('')}</div>` : '';
      $('entry-join').querySelector('h2').textContent = m.length ? 'Join another team' : 'Join a team';
      setTimeout(() => (m.length ? null : $('entry-code'))?.focus(), 50);
    }
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-entry]'); if (!b) return;
    const v = b.dataset.entry;
    if (v === 'coach' || v === 'buddies') return showEntry('buddies');     // owner 2026-12-15 07:30Z: Enter as coach leads to the buddy buttons
    if (v === 'athlete') return showEntry('athlete');
    if (v === 'back') return showEntry('choose');
    if (v === 'switch') { sessionStorage.removeItem(ROLE); showEntry('choose'); }
  });
  $('entry-join')?.addEventListener('submit', e => {
    e.preventDefault();
    const status = $('entry-status');
    safe(async () => {
      status.textContent = 'Joining…'; status.className = 'helper';
      try {
        const r = await post('/v3/join', {code: $('entry-code').value, name: $('entry-name').value.trim(), email: $('entry-email').value.trim() || null, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'});
        const link = '/drop/' + r.link.split('/drop/')[1];          // same site, whatever address the server reports
        localStorage.setItem(MINE, JSON.stringify([{name: r.name, team: r.team, link}, ...mine()].slice(0, 10)));
        status.textContent = `You joined ${r.team}. Opening your Atlas…`;
        location.href = link;
      } catch (err) { status.textContent = err.message; status.className = 'helper error-text'; }
    });
  });
  {
    const qs = new URLSearchParams(location.search), q = qs.get('join');
    if (q) { $('entry-code').value = q; showEntry('athlete'); }
    else if (qs.get('as') === 'athlete') showEntry('athlete');          // the athlete side, linked in the coach's emails
    else if (sessionStorage.getItem(ROLE) !== 'coach') showEntry('choose');
  }

  // ------------------------------------------------------------------ report window (owner 2026-12-13)
  // Each pipeline page (and the EEG workspace) lists the runs that made reports. "Open reports" opens one large window
  // with the longitudinal report, then each baseline file report, then the testing file report. Only one report is
  // loaded at a time, in a single frame that fills the window, so long reports scroll at full speed.
  const RW = {list: [], i: 0, names: {}, more: {}};
  const ROLE_NAME = {comparison: 'Comparison with baselines', descriptive: 'Single file', single: 'Single file'};
  const TEST_NAME = {sleep: 'Sleep', oddball: 'Oddball', motor: 'Motor imagery', unspecified: 'Unspecified'};   // EEG Test Type
  const dateOf = r => (r.measurement_date || r.created_at || '').slice(0, 10);
  function runOf(root, all) {      // the run's own report first, then baselines (oldest first), then the testing file
    const kids = all.map((r, k) => [r, k]).filter(([r]) => r.parent_id === root.report_id && !r.reference);
    kids.sort(([a, i], [b, j]) => (a.group_role === 'testing') - (b.group_role === 'testing') || (a.created_at || '').localeCompare(b.created_at || '') || i - j);
    return [root, ...kids.map(([r]) => r)];
  }
  function rwLabel(r, list) {
    if (r.brain) return '3D brain';
    if (!r.parent_id) return r.group_role === 'longitudinal' ? 'Longitudinal report' : 'Report';
    if (r.group_role === 'baseline') return `Baseline ${list.filter(x => x.group_role === 'baseline').indexOf(r) + 1}`;
    return r.group_role === 'testing' ? 'Testing' : 'File report';
  }
  async function renderReportsPanel(host, pid, onlyModule, currentModule) {
    if (!host) return;
    if (!st.pipelines.length) await loadPipelines();
    const data = await api(`/v3/reports?include_files=true&pipeline_id=${encodeURIComponent(pid)}`);
    RW.names = Object.fromEntries(data.athletes.map(a => [a.id, a.name]));
    RW.all = data.reports;
    const tops = data.reports.filter(r => !r.parent_id && r.role !== 'ai' && (!onlyModule || r.module_id === onlyModule))
      .sort((a, b) => (a.module_id !== currentModule) - (b.module_id !== currentModule) || (b.created_at || '').localeCompare(a.created_at || ''));
    const kids = {};
    for (const r of data.reports) if (r.parent_id) kids[r.parent_id] = (kids[r.parent_id] || 0) + 1;
    const fresh = Date.now() - 15 * 60 * 1000;
    const LIMIT = 8, open = RW.more[host.id], shown = open ? tops : tops.slice(0, LIMIT);
    host.hidden = false;
    host.innerHTML = `<div class="rw-panel-head"><div><div class="eyebrow">HTML REPORTS · ${esc(pid)} ${esc(pipelineName(pid).toUpperCase())}${onlyModule ? ' · ' + esc(moduleName(pid, onlyModule).toUpperCase()) : ''}</div>
        <h2>${tops.length ? `${tops.length} report run${tops.length === 1 ? '' : 's'} ready to open` : 'No reports yet'}</h2></div>
        <div class="actions">${pid === 'P02' && onlyModule === 'eeg' ? '<a class="primary-button small-btn" href="#brain">Open the 3D brain</a>' : ''}<button type="button" class="secondary-button small-btn" data-rw-refresh>Refresh</button></div></div>
      ${pid === 'P02' && onlyModule === 'eeg' ? '<p class="rw-brain-note">3D brain overview: Open reports on a comparison opens that run\'s own rotatable 3D brain first, then its reports. The 3D Brain tab shows one brain per EEG test side by side.</p>' : ''}
      ${tops.length ? `<p class="helper">Open reports shows the longitudinal report with every baseline and testing file report of that run in one window.</p>
      <div class="rw-rows">${shown.map(r => {
        const n = 1 + (kids[r.report_id] || 0), nb = data.reports.filter(c => c.parent_id === r.report_id && c.group_role === 'baseline').length;
        const what = (r.submodule ? `${TEST_NAME[r.submodule] || r.submodule} · ` : '')
          + (r.group_role === 'longitudinal' ? `testing vs ${nb} baseline${nb === 1 ? '' : 's'}` : (ROLE_NAME[r.role] || r.role));
        return `<div class="rw-row${(Date.parse(r.created_at) || 0) > fresh ? ' rw-new' : ''}"><div class="rw-row-text"><strong>${esc(RW.names[r.athlete_id] || r.athlete_name || 'Athlete')}</strong>
          <small>${onlyModule ? '' : esc(moduleName(r.pipeline_id, r.module_id)) + ' · '}${esc(what)} · ${esc(dateOf(r))}${r.source === 'synthetic_fixture' || /SYNTHETIC/.test(r.title || '') ? ' · SYNTHETIC' : ''}${r.reference ? ' · shown from ' + esc(r.reference_of?.pipeline_id || 'another pipeline') : ''}</small></div>
          ${(Date.parse(r.created_at) || 0) > fresh ? '<span class="status ready">New</span>' : ''}
          ${r.pipeline_id === 'P02' && r.module_id === 'eeg' && r.role === 'comparison' ? `<button type="button" class="secondary-button small-btn" data-rw-brain="${esc(r.athlete_id)}">3D brain</button>` : ''}
          <button type="button" class="primary-button small-btn" data-rw-open="${esc(r.report_id)}">Open reports (${n})</button></div>`; }).join('')}</div>
      ${tops.length > LIMIT ? `<button type="button" class="link-button" data-rw-more="${esc(host.id)}">${open ? 'Show fewer' : `Show all ${tops.length}`}</button>` : ''}`
      : `<p class="helper">Run this pipeline below: each run's longitudinal report, with its baseline and testing reports, opens from here.</p>`}`;
    host.dataset.pid = pid; host.dataset.only = onlyModule || ''; host.dataset.current = currentModule || '';
  }
  async function eegReports() {      // the EEG workspace (app.js): Dataset Library and Analysis
    for (const id of ['eeg-reports-library', 'eeg-reports-analysis']) {
      const h = $(id); if (h && !h.closest('.view').hidden) await renderReportsPanel(h, 'P02', 'eeg', 'eeg');
    }
  }
  document.addEventListener('click', e => {
    const o = e.target.closest('.rw-panel [data-rw-open]'); if (o) { safe(() => openReportWindow(o.dataset.rwOpen)); return; }
    const br = e.target.closest('.rw-panel [data-rw-brain]');     // this athlete's brains (brain3d.js reads the same key)
    if (br) { try { localStorage.setItem('atlas.brain3d', JSON.stringify({athlete: br.dataset.rwBrain})); } catch {} location.hash = '#brain'; return; }
    const m = e.target.closest('.rw-panel [data-rw-more]');
    const f = e.target.closest('.rw-panel [data-rw-refresh]');
    if (!(m || f)) return;
    const host = (m || f).closest('.rw-panel');
    if (m) RW.more[host.id] = !RW.more[host.id];
    safe(() => renderReportsPanel(host, host.dataset.pid, host.dataset.only || null, host.dataset.current || null));
  });
  async function openReportWindow(id, all) {
    all = all || RW.all;
    if (!all?.some(r => r.report_id === id)) all = (await api(`/v3/reports?include_files=true&pipeline_id=${encodeURIComponent((await api('/v3/reports/' + encodeURIComponent(id))).pipeline_id)}`)).reports;
    if (!st.pipelines.length) await loadPipelines();
    const hit = all.find(r => r.report_id === id); if (!hit) throw new Error('Report not found.');
    const root = (hit.parent_id && all.find(r => r.report_id === hit.parent_id)) || hit;
    RW.list = runOf(root, all);
    // Owner 2026-12-13: "the 3D brain should be in the neurobuddy report": an EEG comparison opens on its 3D brain.
    const brain = root.pipeline_id === 'P02' && root.module_id === 'eeg' && root.role === 'comparison' && window.AtlasBrain3D
      ? {brain: true, report_id: root.report_id, title: `3D brain: ${root.title}`, created_at: root.created_at} : null;
    if (brain) RW.list.unshift(brain);
    $('rw-eyebrow').textContent = `${root.pipeline_id} ${pipelineName(root.pipeline_id)} / ${moduleName(root.pipeline_id, root.module_id)}`.toUpperCase();
    $('rw-title').textContent = `${RW.names[root.athlete_id] || root.athlete_name || ''}${RW.names[root.athlete_id] || root.athlete_name ? ' · ' : ''}${root.title}`;
    const sec = (name, items) => items.length ? `<div class="rw-sec">${esc(name)}</div>${items.map(r => { const k = RW.list.indexOf(r);
      return `<button type="button" class="rw-item" data-rw-go="${k}"><strong>${esc(rwLabel(r, RW.list))}</strong><small>${esc(dateOf(r))}${r.quality ? ' · quality ' + esc(r.quality) : ''}</small></button>`; }).join('')}` : '';
    $('rw-nav').innerHTML = sec('This run', brain ? [brain, root] : [root]) + sec('Baselines', RW.list.filter(r => r.group_role === 'baseline'))
      + sec('Testing', RW.list.filter(r => !r.brain && r.parent_id && r.group_role !== 'baseline'));
    $('rw-nav').hidden = RW.list.length < 2;
    if (!$('report-window').open) $('report-window').showModal();
    showRW(brain && hit === root ? 0 : Math.max(0, RW.list.indexOf(hit)));
    ($('rw-nav').hidden ? $('rw-close') : $('rw-nav').querySelector('.rw-item.active'))?.focus();   // arrows work at once
  }
  function showRW(i) {
    if (i < 0 || i >= RW.list.length) return;
    RW.i = i; const r = RW.list[i];
    $('rw-brain').hidden = !r.brain; $('rw-frame').hidden = !!r.brain; $('rw-newtab').hidden = !!r.brain;
    if (r.brain) {                            // the run's 3D brain (brain3d.js), in place of a report frame
      $('rw-loading').hidden = true; $('rw-frame').src = 'about:blank';
      safe(() => window.AtlasBrain3D.renderReport($('rw-brain'), r.report_id));
    } else {
      window.AtlasBrain3D?.closeReport(); $('rw-brain').innerHTML = '';
      $('rw-loading').hidden = false;
      $('rw-frame').title = r.title;
      $('rw-frame').src = r.html_url;         // one report at a time: the previous one is unloaded
      $('rw-newtab').href = r.html_url;
    }
    $('rw-meta').textContent = `${rwLabel(r, RW.list)} · ${i + 1} of ${RW.list.length}${r.brain ? '' : ' · ' + r.title}${r.measurement_date ? ' · measured ' + r.measurement_date : ''}`;
    $('rw-prev').disabled = i === 0; $('rw-next').disabled = i === RW.list.length - 1;
    $('rw-nav').querySelectorAll('[data-rw-go]').forEach(b => { const on = Number(b.dataset.rwGo) === i; b.classList.toggle('active', on); b.setAttribute('aria-current', on ? 'true' : 'false'); if (on) b.scrollIntoView({block: 'nearest'}); });
  }
  $('rw-frame').addEventListener('load', () => { $('rw-loading').hidden = true; });
  $('rw-nav').addEventListener('click', e => { const b = e.target.closest('[data-rw-go]'); if (b) showRW(Number(b.dataset.rwGo)); });
  $('rw-prev').addEventListener('click', () => showRW(RW.i - 1));
  $('rw-next').addEventListener('click', () => showRW(RW.i + 1));
  $('rw-close').addEventListener('click', () => $('report-window').close());
  $('report-window').addEventListener('close', () => { $('rw-frame').src = 'about:blank'; window.AtlasBrain3D?.closeReport(); $('rw-brain').innerHTML = ''; document.body.classList.remove('rw-open'); });
  document.addEventListener('keydown', e => {
    if (!$('report-window').open || e.target.closest?.('input, select, textarea, canvas')) return;
    if (e.key === 'ArrowLeft') { e.preventDefault(); showRW(RW.i - 1); }
    if (e.key === 'ArrowRight') { e.preventDefault(); showRW(RW.i + 1); }
  });
  new MutationObserver(() => document.body.classList.toggle('rw-open', $('report-window').open)).observe($('report-window'), {attributes: true, attributeFilter: ['open']});

  // ---- Exercise videos and the workouts they belong to (owner 2026-12-26). The server pairs by its rules; a person settles the rest.
  const pr = {aid: null, list: [], heart: {}};
  const prBody = $('pr-body'), prDialog = $('atlas-pairs-dialog');
  const prStatus = (m, type = '') => { const el = $('pr-status'); if (el) { el.textContent = m; el.className = 'import-status' + (type ? ' ' + type : ''); } };
  const prUrl = rest => `/v3/connectors/athletes/${encodeURIComponent(pr.aid)}/pairs${rest}`;
  const PR_STATE = {matched: ['Matched', 'ready'], confirmed: ['Confirmed by you', 'ready'], pending: ['Please check', 'warn'], ambiguous: ['Choose the workout', 'warn'],
    unmatched: ['No workout yet', ''], rejected: ['Kept without a workout', ''], not_shared: ['Waiting for sharing', '']};
  const PR_SPORT = {strength: 'weight training', other_timed: 'other sport'};
  const prWorkout = w => [w.synthetic ? 'SYNTHETIC' : '', w.label || w.title || 'Workout without a title', PR_SPORT[w.sport] || w.sport || '', w.local_date + (w.start_local ? ' ' + w.start_local.slice(11, 16) : ''),
    w.length_s ? `${Math.max(1, Math.round(w.length_s / 60))} min` : ''].filter(Boolean).join(' · ');
  const prMissing = w => w.label_status === 'incomplete' ? `The label on this workout has no ${esc((w.missing || []).map(k => ({trial: 'trial number', category: 'Sprint, Endurance or Lift', purpose: 'Training or Competition'})[k] || k).join(' and no '))}.`
    : w.label_status ? '' : 'This workout has no label like “Training - Trial 1 - Sprint” in its title or notes.';
  const prWhen = v => v.recorded_utc ? `filmed ${esc(v.day)}` : v.day_from === 'name' ? `${esc(v.day)}, from the file name` : `filming time not in the file, arrived ${esc(v.day)}`;

  function prHeart(h) {
    const L = h.line, W = 1000, HH = 120, end = Math.max(h.length_ms, L.t_ms[L.t_ms.length - 1], 1), lo = h.workout.low - 5, hi = h.workout.high + 5;
    const x = t => (Math.min(end, Math.max(0, t)) / end * W).toFixed(1), y = v => ((hi - v) / (hi - lo) * HH).toFixed(1);
    let d = '', last = null; const step = L.t_ms.length > 1 ? L.t_ms.slice(1).map((t, i) => t - L.t_ms[i]).sort((a, b) => a - b)[Math.floor((L.t_ms.length - 1) / 2)] : 1000;
    L.t_ms.forEach((t, i) => { const gap = last === null || t - last > Math.max(10000, 3 * step); d += `${gap ? 'M' : 'L'}${x(t)} ${y(L.high[i])}` + (L.low[i] !== L.high[i] ? `L${x(t)} ${y(L.low[i])}` : ''); last = t; });
    const c = h.clip, e = h.exercise, band = c ? `<rect class="pr-clip" x="${x(c.from_ms)}" y="0" width="${Math.max(3, x(c.to_ms) - x(c.from_ms))}" height="${HH}"/>` : '', mark = e ? `<path class="pr-start" d="M${x(e.from_ms)} 0V${HH}"/>` : '';
    const by = !c ? '' : c.by === 'person' ? ' Lined up on the moment you gave.' : c.by === 'movement' ? ` Lined up on the start of the exercise, to within about ${Math.round(c.u_ms / 1000)} seconds.` : ' Placed by the clocks of the phone and the watch, so it can be off by a minute or two.';
    const during = (e && e.samples ? `<p><strong>During the exercise: ${e.mean} per minute on average, ${e.low} to ${e.high}.</strong></p>` : '')
      + (c && c.samples ? `<p>${e ? 'While filming' : '<strong>While filming'}: ${c.mean} per minute on average, ${c.low} to ${c.high}.${e ? '' : '</strong>'}${by}</p>` : '');
    return `<div class="pr-heart">${during}<p class="helper">Whole workout: ${h.workout.mean} on average, ${h.workout.low} to ${h.workout.high}, ${h.workout.samples} samples.${h.why ? ' ' + esc(h.why) : ''} Heart rate follows the effort with a delay, so a short sprint peaks after it ends.</p>
      <svg viewBox="0 0 ${W} ${HH}" preserveAspectRatio="none" role="img" aria-label="Heart rate during the workout${c ? ', with the filmed part marked' : ''}${e ? ' and a line where the exercise starts' : ''}">${band}${mark}<path d="${d}"/></svg>
      <div class="pr-axis"><span>0:00</span><span>${hi - 5} high, ${lo + 5} low, per minute</span><span>${clock(end)}</span></div></div>`;
  }
  // ---- what went into the pipelines by itself (owner 2026-12-27), with a way to take it out again or change its role
  const fi = {aid: null}, fiBody = $('fi-body'), fiDialog = $('atlas-filing-dialog');
  const fiStatus = (text, kind = '') => { $('fi-status').textContent = text; $('fi-status').className = 'import-status' + (kind ? ' ' + kind : ''); };
  const fiTry = fn => fn().catch(e => { fiStatus(e.message, 'error'); console.error(e); });
  const fiRole = r => r === 'testing' ? 'test' : 'baseline';
  function renderFilings(d) {
    const btn = (what, x, word, role = '') => `<button type="button" class="secondary-button small-btn" data-fi="${what}" data-id="${esc(x.id)}" data-role="${role}">${word}</button>`;
    const row = (x, tail) => `<li class="fi-row"><div><strong>${esc(x.name)}</strong><br><span class="helper">${esc([x.part, x.day, x.source && `from ${x.source}`].filter(Boolean).join(' · '))}</span></div>${tail}</li>`;
    const list = (title, xs, tail) => xs.length ? `<h3>${title} (${xs.length})</h3><ul class="fi-list">${xs.map(x => row(x, tail(x))).join('')}</ul>` : '';
    const video = x => /Match exercise videos/.test(x.why);
    fiBody.innerHTML = (d.held ? `<p class="helper">${esc(d.held)}</p>` : `<p class="helper">${d.on ? 'What the athlete adds goes in by itself about two minutes later. New tests are analysed right after.' : 'Filing by itself is switched off on this server. Use Import.'}</p>`)
      + list('Waiting for you', d.waiting.filter(x => x.person), x => `<div class="actions"><span>${esc(x.why)}</span>${video(x) ? '<button type="button" class="primary-button small-btn" data-fi="pairs">Match exercise videos</button>' : ''}</div>`)
      + list('Not in the pipelines', d.out, x => `<div class="actions"><span>${esc(x.note || '')}</span>${btn('file', x, 'File as baseline', 'baseline')}${btn('file', x, 'File as test', 'testing')}</div>`)
      + list('Going in soon', d.waiting.filter(x => !x.person), x => `<div class="actions"><span>${esc(x.why)}</span></div>`)
      + (d.collecting.length ? `<h3>Not enough of the same yet</h3><ul class="fi-list">${d.collecting.map(x => `<li class="fi-row"><div><strong>${esc(x.name)}</strong><br><span class="helper">${esc(x.part)}</span></div><span>${x.have} of ${x.need}. The last one becomes the test.</span></li>`).join('')}</ul>` : '')
      + ((d.left || []).length ? `<h3>Left out</h3><ul class="fi-list">${d.left.map(x => `<li class="fi-row"><div><strong>${esc(x.name)}</strong><br><span class="helper">${esc(x.part)}</span></div><span>${x.n} session${x.n === 1 ? '' : 's'}: ${x.few ? 'too few baselines are left to compare with. File one above again, or press Import.' : 'older than the last test, or a second one on the same day. You can add them with Connector on the page of the pipeline.'}</span></li>`).join('')}</ul>` : '')
      + (list('In the pipelines', d.filed, x => `<div class="actions"><span>${x.role === 'testing' ? 'Test' : 'Baseline'}${x.by_person ? ', filed by you' : ''}.${x.note ? ' ' + esc(x.note) : ''}</span>${btn('file', x, `Make it a ${fiRole(x.role === 'testing' ? 'baseline' : 'testing')}`, x.role === 'testing' ? 'baseline' : 'testing')}${btn('undo', x, 'Take it out')}</div>`)
        || '<p class="helper">Nothing is in the pipelines from the athlete yet.</p>')
      + (d.filed.length ? '<p class="helper">Taking something out keeps the reports already made from it. Delete those in Reports if they are wrong.</p>' : '');
  }
  const fiUrl = tail => `/v3/connectors/athletes/${fi.aid}/filings${tail}`;
  async function openFilings(aid) {
    fi.aid = aid; fiBody.innerHTML = ''; fiStatus('Loading…');
    if (!fiDialog.open) fiDialog.showModal();
    renderFilings(await api(fiUrl(''))); fiStatus('');
  }
  $('fi-close')?.addEventListener('click', () => fiDialog.close());
  fiBody?.addEventListener('click', e => {
    const b = e.target.closest('[data-fi]');
    if (!b) return;
    if (b.dataset.fi === 'pairs') { fiDialog.close(); prTry(() => openPairs(fi.aid)); return; }
    b.disabled = true;
    fiTry(async () => {
      try {
        renderFilings(await post(fiUrl(`/${encodeURIComponent(b.dataset.id)}`), {action: b.dataset.fi, role: b.dataset.role || null}));
        fiStatus(b.dataset.fi === 'undo' ? 'Taken out. It will not go in again by itself.' : `Filed as a ${fiRole(b.dataset.role)}.`, 'success'); $('fi-close').focus();
      } finally { b.disabled = false; }
    });
  });
  const prSec = s => clock(Math.round(s * 10) * 100);
  function prStart(v) {
    const s = v.start, id = esc(v.id);
    if (!s) return '';
    const V = s.video, W = s.watch, run = v.workout.sport === 'running', seen = x => x && x.start_s !== null;
    const both = seen(V) && seen(W) ? `Running starts <strong>${prSec(V.start_s)}</strong> into the video and <strong>${prSec(W.start_s)}</strong> into the watch recording.`
      : !seen(V) ? '' : run ? `Running starts <strong>${prSec(V.start_s)}</strong> into the video.` : `About ${V.count} repeated movements begin <strong>${prSec(V.start_s)}</strong> into the video. Check that this is the lift.`;
    const gap = g => Math.abs(g) < 500 ? 'The watch and the video were started together.' : `The watch was started ${prSec(Math.abs(g) / 1000)} ${g < 0 ? 'after' : 'before'} the video.`;
    const why = s.reasons.map(esc).join(' ');
    const say = {waiting: 'Looking for the start of the exercise in the video. This takes a minute or more.', failed: why, none: why || 'The start of the exercise was not found.',
      video_only: `${both} ${why} Mark one moment that both have, such as the press of the start button.`, aligned: `${both} ${gap(s.gap_ms)} This is right to within about ${Math.round(s.u_ms / 1000)} seconds.`,
      check: `${both} ${why} <strong>Is this right?</strong> Until you say so, it is not used.`,
      person: s.person ? `You ${s.person.how === 'confirmed' ? 'confirmed' : 'marked'} ${prSec(s.person.video_s)} in the video as ${prSec(s.person.watch_s)} on the watch. ${gap(s.gap_ms)}` : ''}[s.state] || '';
    const at = s.person ? [s.person.video_s, s.person.watch_s] : [seen(V) ? V.start_s : '', seen(W) ? W.start_s : ''];
    const button = (what, word, main) => `<button type="button" class="${main ? 'primary' : 'secondary'}-button small-btn" data-pr="${what}" data-id="${id}">${word}</button>`;
    return `<div class="pr-begin" data-start="${esc(s.state)}"><p>${say}</p>
      ${s.state === 'check' ? `<div class="actions">${button('start-use', 'Yes, line up on this', true)}</div>` : ''}
      <details class="pr-change"><summary>${s.state === 'person' ? 'Change the marked moment' : 'Mark the moment yourself'}</summary>
        <p class="helper">Take one moment that both recordings have. If the video shows the start button of the watch being pressed, enter 0 for the watch.</p>
        ${v.file ? `<div class="pr-video" data-video="${id}">${button('video', 'Show the video')}</div>` : ''}
        <div class="pr-pick"><label class="field"><span>Seconds into the video</span><input type="number" min="0" step="0.1" inputmode="decimal" data-at="video" value="${at[0]}"></label>
          <label class="field"><span>Seconds into the watch recording</span><input type="number" min="0" step="0.1" inputmode="decimal" data-at="watch" value="${at[1]}"></label>${button('start-set', 'Save this moment', true)}</div>
        <div class="actions">${s.person ? button('start-reset', 'Undo my mark') : ''}${s.state === 'waiting' ? button('start-look', 'Refresh') : button('start-again', 'Read the video again')}</div></details></div>`;
  }
  function prRow(v) {
    const [word, tone] = PR_STATE[v.status] || [v.status, ''], w = v.workout, ask = ['pending', 'ambiguous'].includes(v.status), id = esc(v.id);
    const others = v.options.filter(o => !w || o.id !== w.id), r = v.rhythm;
    const heart = !w ? '' : v.heart_rate === 'ready' ? (pr.heart[v.id] ? prHeart(pr.heart[v.id]) : `<button type="button" class="secondary-button small-btn" data-pr="heart" data-id="${id}">Show heart rate</button>`)
      : `<p class="helper">${v.heart_rate === 'not_shared' ? 'The athlete has not shared their heart rate with you. They can do that on their page, under My wearable data.' : 'This workout has no heart rate sample by sample here yet.'}</p>`;
    const part = v.part.name ? `<p class="helper">Filed under ${esc(v.part.key.split('/')[0])} ${esc(v.part.name)}. ${v.part.imported ? 'It is in the pipeline and is analysed by itself. Then the digital twin can show it.' : 'It goes in by itself. After its analysis the digital twin can show the movement.'}</p>` : '';
    const choose = `<div class="actions">${w && ask ? `<button type="button" class="primary-button small-btn" data-pr="confirm" data-id="${id}" data-w="${esc(w.id)}">Yes, this workout</button>` : ''}
      ${w && v.status !== 'confirmed' ? `<button type="button" class="secondary-button small-btn" data-pr="not_this" data-id="${id}" data-w="${esc(w.id)}">Not this workout</button>` : ''}
      ${v.status === 'confirmed' || v.status === 'rejected' ? `<button type="button" class="secondary-button small-btn" data-pr="reopen" data-id="${id}">Undo my choice</button>` : `<button type="button" class="secondary-button small-btn" data-pr="no_workout" data-id="${id}">Keep without a workout</button>`}</div>
      ${others.length && v.status !== 'rejected' ? `<div class="pr-pick"><label class="field"><span>${w ? 'Or another workout' : 'Workout'}</span><select data-pick="${id}">${others.map(o => `<option value="${esc(o.id)}">${esc(prWorkout(o))}</option>`).join('')}</select></label><button type="button" class="${w ? 'secondary' : 'primary'}-button small-btn" data-pr="pick" data-id="${id}">Use this workout</button></div>` : ''}`;
    if (v.status === 'not_shared') return `<section class="pr-row" data-row="${id}"><div class="atlas-connect-head"><strong>${esc(v.filename)}</strong> <span class="status">${word}</span></div><p class="helper">${prWhen(v)}</p>${part}</section>`;
    return `<section class="pr-row" data-row="${id}"><div class="atlas-connect-head"><strong>${esc(v.filename)}</strong> <span class="status ${tone}">${word}</span></div>
      <p class="helper">${prWhen(v)}${v.duration_s ? `, ${Math.round(v.duration_s)} s long` : ''}</p>
      ${w ? `<p>${esc(prWorkout(w))}</p>${prMissing(w) ? `<p class="helper">${prMissing(w)}</p>` : ''}` : ''}
      ${v.status !== 'rejected' && v.status !== 'confirmed' && v.reasons.length ? `<p class="helper">${v.reasons.map(esc).join(' ')}</p>` : ''}
      ${r ? `<p class="helper">Step rhythm: ${r.video_spm} per minute in the video, ${r.watch_spm} on the watch. ${r.agrees ? 'They agree.' : `They differ by more than ${r.limit_spm}, so check this pair.`}</p>` : ''}
      ${v.status === 'matched' ? `<details class="pr-change"><summary>Change this match</summary>${choose}</details>` : choose}
      ${prStart(v)}${heart}${part}</section>`;
  }
  function renderPairs(d) {
    pr.list = d.videos;
    const order = v => ['ambiguous', 'pending'].includes(v.status) ? 0 : v.status === 'unmatched' ? 1 : 2;
    prBody.innerHTML = d.videos.length && d.not_shared.includes('performance') ? '<p class="helper">The athlete has not shared their training data with you, so the workouts are not shown. They can do that on their page, under My wearable data.</p>' + d.videos.map(prRow).join('')
      : d.videos.length ? `<p class="helper">${d.to_answer ? `${d.to_answer} ${d.to_answer === 1 ? 'video needs' : 'videos need'} your answer.` : 'Nothing needs your answer.'} A video is matched by itself only when its own filming time or its label settles it.</p>`
      + [...d.videos].sort((a, b) => order(a) - order(b)).map(prRow).join('')
      : '<p class="helper">No exercise video has arrived yet. The athlete connects Dropbox on their page and saves the original video in the Atlas folder.</p>';
  }
  const prTry = fn => fn().catch(e => { prStatus(e.message, 'error'); console.error(e); });
  async function openPairs(aid) {
    Object.assign(pr, {aid, heart: {}}); prBody.innerHTML = ''; prStatus('Looking for videos and workouts…');
    if (!prDialog.open) prDialog.showModal();
    renderPairs(await api(prUrl(''))); prStatus('');
  }
  $('atlas-connect-body')?.addEventListener('click', e => { if (e.target.closest('[data-pr-open]')) { const aid = cx.aid; $('atlas-connect-dialog').close(); prTry(() => openPairs(aid)); } });
  $('pr-close')?.addEventListener('click', () => prDialog.close());
  prBody?.addEventListener('click', e => {
    const b = e.target.closest('[data-pr]');
    if (!b) return;
    const {pr: what, id} = b.dataset;
    b.disabled = true;
    prTry(async () => {
      try {
        if (what === 'video') {
          const box = b.parentElement, film = document.createElement('video');
          Object.assign(film, {controls: true, playsInline: true, preload: 'metadata', src: '/api/v3' + pr.list.find(x => x.id === id).file});
          const use = Object.assign(document.createElement('button'), {type: 'button', className: 'secondary-button small-btn', textContent: 'Use the moment shown'});
          use.addEventListener('click', () => { film.pause(); box.closest('.pr-begin').querySelector('[data-at="video"]').value = Math.round(film.currentTime * 10) / 10; });
          film.addEventListener('error', () => { box.textContent = 'This browser cannot play this video (iPhone videos often need Safari). Open it on your computer and enter the seconds.'; });
          box.replaceChildren(film, use);
          return;
        }
        if (what.startsWith('start-')) {
          const box = b.closest('.pr-begin'), num = k => { const x = box.querySelector(`[data-at="${k}"]`).value; return x === '' ? null : Number(x); }, act = what.slice(6);
          const d = act === 'look' ? await api(prUrl('')) : await post(prUrl(`/${encodeURIComponent(id)}/start`), {action: act, video_s: act === 'set' ? num('video') : null, watch_s: act === 'set' ? num('watch') : null});
          if (pr.heart[id]) pr.heart[id] = await api(prUrl(`/${encodeURIComponent(id)}/heart-rate`));
          renderPairs(d); prStatus(act === 'look' ? '' : act === 'again' ? 'Reading the video again.' : 'Saved.', act === 'look' ? '' : 'success');
          prBody.querySelector(`[data-row="${CSS.escape(id)}"] button`)?.focus();
          return;
        }
        if (what === 'heart') pr.heart[id] = await api(prUrl(`/${encodeURIComponent(id)}/heart-rate`));
        const d = what === 'heart' ? await api(prUrl('')) : await post(prUrl(`/${encodeURIComponent(id)}`),
          {action: what === 'pick' ? 'confirm' : what, session_id: what === 'pick' ? prBody.querySelector(`[data-pick="${CSS.escape(id)}"]`).value : b.dataset.w || null});
        if (what !== 'heart') delete pr.heart[id];
        renderPairs(d); prStatus(what === 'heart' ? '' : 'Saved.', what === 'heart' ? '' : 'success');
        prBody.querySelector(`[data-row="${CSS.escape(id)}"] button`)?.focus();
      } finally { b.disabled = false; }
    });
  });

  // ---- One training session on one clock (person's request 2026-12-26): what the watch recorded, what was calculated, what the
  // video estimates and the weather, with the video itself. The server finds the value of a moment; nothing is filled in here.
  const ses = {aid: null, list: [], t: null, at: 0, from: 0, to: 1, vid: null, moment: null, ask: 0, timer: 0, poll: 0};
  const KIND = {device: 'Recorded by the device', calculated: 'Calculated', video: 'Estimated from video, rough', context: 'Weather nearby'};
  const FLAG = {no_sample: 'nothing recorded here', outside_recording: 'not recorded at this time', out_of_range: 'impossible value', sync_uncertain: 'video time is uncertain', clock_not_checked: 'other device, clock not compared'};
  const ORDER = ['speed', 'altitude', 'heart_rate', 'power', 'cadence'];
  const sesBody = $('ses-body'), sesDialog = $('atlas-session-dialog');
  const sStatus = (m, type = '') => { const el = $('ses-status'); if (el) { el.textContent = m; el.className = 'import-status' + (type ? ' ' + type : ''); } };
  const sesUrl = rest => `/v3/connectors/athletes/${encodeURIComponent(ses.aid)}/${rest}`;
  const clock = ms => { const s = Math.max(0, Math.round(ms / 1000)), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0'); };
  const paceOf = v => v > 0.3 ? `${Math.floor(1000 / v / 60)}:${String(Math.round(1000 / v % 60) % 60).padStart(2, '0')} /km` : 'standing';
  const sesVideo = () => ses.t.videos.find(v => v.id === ses.vid) || null;
  const videoSpan = v => v?.sync ? [v.sync.a_ms, v.sync.a_ms + v.sync.b * v.duration_s * 1000] : null;
  const shown = (v, unit) => `${Math.abs(v) >= 100 ? Math.round(v) : Math.round(v * 10) / 10} ${unit === '1/min' ? 'per min' : unit}`;

  async function openSessions(aid) {
    Object.assign(ses, {aid, t: null, vid: null, moment: null});
    sesBody.innerHTML = ''; sStatus('Loading the sessions…');
    if (!sesDialog.open) sesDialog.showModal();
    ses.list = (await api(sesUrl('sessions'))).sessions;
    if (!ses.list.length) { sStatus('No session with sample by sample data is shared yet.'); return; }
    await loadSession(ses.list[0].id);
  }
  async function loadSession(sid, keep) {
    clearTimeout(ses.poll);
    const t = await api(sesUrl(`sessions/${encodeURIComponent(sid)}/timeline`));
    ses.t = t;
    if (!t.videos.some(v => v.id === ses.vid)) ses.vid = t.videos[0]?.id || null;
    if (!keep) { ses.from = 0; ses.to = Math.max(1, ses.t.session.duration_s * 1000 || Math.max(1, ...t.streams.flatMap(s => s.t_ms || s.envelope.t_ms).slice(-1))); ses.at = videoSpan(sesVideo())?.[0] ?? 0; }
    sStatus(''); renderSession(); setMoment(ses.at);
    if (t.videos.some(v => ['waiting', 'running'].includes(v.pose_status))) {
      sStatus('The video is being measured. This can take a few minutes.');
      ses.poll = setTimeout(() => sesDialog.open && safe(() => loadSession(sid, true)), 4000);
    }
  }

  function sesChart(s) {
    const env = s.envelope, t = env ? env.t_ms : s.t_ms, W = 1000, HH = 56, span = ses.to - ses.from;
    const lo = env ? env.low : s.values, hi = env ? env.high : s.values;
    const inside = t.map((x, i) => i).filter(i => t[i] >= ses.from - (s.step_ms || 0) && t[i] <= ses.to + (s.step_ms || 0));
    if (!inside.length) return '';
    let a = Math.min(...inside.map(i => lo[i])), b = Math.max(...inside.map(i => hi[i]));
    const low = a, high = b;
    const least = Math.max(1e-6, 0.1 * Math.abs((a + b) / 2));        // tiny changes stay looking tiny
    if (b - a < least) { const m = (a + b) / 2; a = m - least / 2; b = m + least / 2; }
    const x = i => ((t[i] - ses.from) / span * W).toFixed(1), y = v => (HH - 4 - (v - a) / (b - a) * (HH - 8)).toFixed(1);
    const step = env ? (t[1] - t[0]) * 1.5 : (s.step_ms || 1000) * 1.5;
    let d = '';
    if (env) for (const i of inside) d += `M${x(i)} ${y(lo[i])}V${(+y(hi[i]) - 0.5).toFixed(1)}`;
    else if (s.kind === 'context') for (const i of inside) d += `M${((t[i] - ses.from - 1800000) / span * W).toFixed(1)} ${y(lo[i])}h${(3600000 / span * W).toFixed(1)}`;
    else { let last = null; for (const i of inside) { d += (last === null || t[i] - last > step ? 'M' : 'L') + x(i) + ' ' + y(lo[i]); if (last === null || t[i] - last > step) d += 'h.1'; last = t[i]; } }
    const pace = s.metric === 'speed' && /run|walk|hik/i.test(ses.t.session.label || '');
    const say = v => pace ? paceOf(v) : shown(v, s.unit);
    const name = (pace ? 'Pace' : s.label[0].toUpperCase() + s.label.slice(1)) + (s.kind === 'context' ? ` (${s.context_kind})` : '');
    return `<div class="ses-row" data-kind="${s.kind}"><div class="ses-name" title="${esc(s.source)}. ${esc(s.method)}"><strong>${esc(name)}</strong><span>${KIND[s.kind]}</span></div>
      <div class="ses-plot"><svg viewBox="0 0 ${W} ${HH}" preserveAspectRatio="none" role="img" aria-label="${esc(name)}, ${esc(KIND[s.kind])}, from ${esc(say(low))} to ${esc(say(high))}"><path d="${d}"/></svg></div>
      <div class="ses-ends"><span>${esc(say(high))}</span><span>${high === low ? '' : esc(say(low))}</span></div></div>`;
  }
  function sesBands() {
    const span = ses.to - ses.from, pct = v => Math.max(0, Math.min(100, (v - ses.from) / span * 100));
    const bar = (a, b, cls, text, title) => b < ses.from || a > ses.to ? '' : `<i class="${cls}" style="left:${pct(a)}%;width:${Math.max(0.3, pct(b) - pct(a))}%" title="${esc(title)}">${pct(b) - pct(a) > 6 ? esc(text) : ''}</i>`;
    const laps = ses.t.marks.filter(m => m.kind === 'lap').map(m => bar(m.start_ms, m.end_ms, 'lap', `Lap ${m.number}`, `Lap ${m.number}, ${clock(m.start_ms)} to ${clock(m.end_ms)}`)).join('');
    const stops = ses.t.marks.filter(m => m.kind === 'pause').map(m => bar(m.start_ms, m.end_ms, 'pause', 'Pause', `Paused ${clock(m.start_ms)} to ${clock(m.end_ms)}`)).join('');
    const hills = ses.t.segments.segments.map(g => bar(g.start_ms, g.end_ms, g.kind, g.kind, `${g.kind}, ${g.grade_pct} %`)).join('');
    const v = sesVideo(), sp = videoSpan(v), film = sp ? bar(sp[0], sp[1], 'film', 'Video', `Video, ${clock(sp[0])} to ${clock(sp[1])}`) : '';
    const row = (name, html) => html ? `<div class="ses-row ses-band"><div class="ses-name"><strong>${name}</strong></div><div class="ses-plot">${html}</div><div></div></div>` : '';
    return row('Laps and pauses', laps + stops) + row('Slope', hills) + row('Video', film);
  }
  function sesRoute() {
    const r = ses.t.route;
    if (r.state !== 'shown') return `<p class="helper">${r.state === 'not_shared' ? 'The athlete does not share the route. Distance, pace and climbs still show below.' : 'This recording has no positions.'}</p>`;
    const x0 = Math.min(...r.x_m), x1 = Math.max(...r.x_m), y0 = Math.min(...r.y_m), y1 = Math.max(...r.y_m), size = Math.max(x1 - x0, y1 - y0, 1), p = size * 0.06;
    ses.map = {x0: x0 - p, y1: y1 + p, r: size * 0.022};
    const pts = r.x_m.map((x, i) => `${(x - ses.map.x0).toFixed(1)},${(ses.map.y1 - r.y_m[i]).toFixed(1)}`).join(' ');
    return `<svg class="ses-map" viewBox="0 0 ${(x1 - x0 + 2 * p).toFixed(1)} ${Math.max(y1 - y0 + 2 * p, size * 0.2).toFixed(1)}" role="img" aria-label="Shape of the route, ${Math.round(x1 - x0)} m wide">
      <polyline points="${pts}"/><circle id="ses-here" r="${ses.map.r}" cx="0" cy="0"/></svg><p class="helper">Shape only, north is up. No map is loaded, so no map service learns the place.</p>`;
  }
  function sesVideoHTML() {
    const a = ses.t.video_access, v = sesVideo(), t = ses.t;
    if (!a.store && !t.videos.length) return '<p class="helper">The athlete has not agreed to videos. They can do that on their own page, under My wearable data.</p>';
    if (!a.show) return '<p class="helper">The athlete does not show their videos to a coach.</p>';
    const add = a.store ? `<details class="atlas-connect-planned"${v ? '' : ' open'}><summary>Add a video of this session</summary><div class="ses-add"><label class="field">Camera<select id="ses-view"><option value="side">From the side</option><option value="front">From the front</option><option value="back">From behind</option><option value="other">Other</option></select></label>
      <label class="field">Camera note<input id="ses-note" maxlength="300" placeholder="height, distance, treadmill or track"></label><label class="secondary-button small-btn"><input type="file" id="ses-file" accept="video/mp4,video/quicktime,video/webm" hidden>Choose the video</label></div>
      <p class="helper">${a.real_data ? '' : 'This server takes SYNTHETIC videos only, until login and permissions are ready. '}Fixed camera from the side, whole body in the picture, 60 pictures per second or more. Deleted after ${a.keep_days} days.</p></details>` : '';
    if (!v) return add;
    const y = v.sync, p = v.pose, c = v.cadence_check, laps = t.marks.filter(m => m.kind === 'lap');
    const sync = !y ? '<b>Not on the session clock yet.</b> Stop the video at a moment you also know on the watch, and mark it.'
      : y.status === 'aligned' ? `<b>On the session clock</b>, to about ${(y.u_ms / 1000).toFixed(1)} s.` : `<b>Time is uncertain.</b> ${esc(y.notes.join(' '))}`;
    const drift = y && y.method === 'events' ? (y.drift_ppm === null ? ' One moment is marked, so a drift between the clocks cannot be seen.' : ' ' + esc(y.notes.join(' '))) : '';
    const vals = p?.values ? Object.entries(p.values).map(([k, x]) => `<tr><td>${esc(x.label.replace(' (video 2D)', ''))}</td><td>${x.value} ${esc(x.unit)}</td></tr>`) : [];
    const steady = p?.values ? Object.values(p.values).filter(x => x.trust === 'timing').length : 0;
    const pose = v.pose_status === 'done' ? `<p class="helper">${p.frames} pictures read, a body found in ${p.frames_with_pose_pct} %, every needed point visible in ${p.core_visible_pct} %. ${esc(p.claim)}</p>${p.notes.map(n => `<p class="helper">${esc(n)}</p>`).join('')}
        ${vals.length ? `<table class="atlas-connect-items"><tbody>${vals.slice(0, steady).join('')}</tbody></table><details class="atlas-connect-planned"><summary>Rough estimates (${vals.length - steady})</summary><p class="helper">On a drawn test runner with known values, these were clearly off, and left and right were mixed up at times. Do not base a decision on them.</p><table class="atlas-connect-items"><tbody>${vals.slice(steady).join('')}</tbody></table></details>` : ''}` : v.pose_status === 'failed' ? `<p class="atlas-connect-err">${esc(p?.error || 'The video could not be measured.')}</p>` : '';
    const check = c ? `<p>${c.result === 'not_comparable' ? `Cadence, watch and video: not compared. ${esc(c.why)}` : `<b>Cadence:</b> watch ${c.watch_spm}, video ${c.video_spm} steps/min. Difference ${c.difference_spm}, ${c.result === 'within_limit' ? 'within' : 'outside'} the pilot limit of ${c.limit_spm}.`}</p>` : '';
    return `${t.videos.length > 1 ? `<label class="field">Video<select id="ses-vid">${t.videos.map((x, i) => `<option value="${esc(x.id)}"${x.id === v.id ? ' selected' : ''}>Video ${i + 1}, ${esc(x.view)}, ${Math.round(x.duration_s)} s</option>`).join('')}</select></label>` : ''}
      <div class="ses-video"><video id="ses-player" src="/api${sesUrl(`videos/${encodeURIComponent(v.id)}/file`)}" controls muted playsinline preload="auto"></video><canvas id="ses-overlay" width="${v.width}" height="${v.height}"></canvas></div>
      <p class="helper">${Math.round(v.fps * 100) / 100} pictures per second, ${esc(v.view)} view${v.note ? `, ${esc(v.note)}` : ''}.</p><p>${sync}${drift}</p>
      <div class="ses-sync"><label class="field">This picture is<select id="ses-ev">${laps.map(m => `<option value="lap:${m.number}">the button press that ended lap ${m.number} (${clock(m.end_ms)})</option>`).join('')}<option value="time">a time of the session</option></select></label>
        <label class="field" id="ses-ev-time-box"${laps.length ? ' hidden' : ''}>Time, min:s<input id="ses-ev-time" placeholder="12:05" inputmode="numeric"></label>
        <button type="button" class="secondary-button small-btn" data-ses="mark">Mark this moment</button>${y?.events?.length ? '<button type="button" class="secondary-button small-btn" data-ses="again">Mark it and forget the earlier ones</button>' : ''}</div>
      ${y?.events?.length ? `<p class="helper">Marked: ${y.events.map((e, i) => `${e.video_s.toFixed(2)} s in the video is ${clock(e.session_ms)}${Math.abs(y.residuals_ms[i]) > 1 ? ` (off by ${(y.residuals_ms[i] / 1000).toFixed(2)} s)` : ''}`).join('; ')}.</p>` : ''}
      ${check}${pose}<p>${['waiting', 'running'].includes(v.pose_status) ? 'Measuring…' : `<button type="button" class="secondary-button small-btn" data-ses="pose">${v.pose_status === 'done' ? 'Measure again from here' : 'Measure 20 s from here'}</button>`}
        <button type="button" class="secondary-button small-btn" data-ses="delete">Delete this video</button></p>${add}`;
  }
  function renderSession() {
    const t = ses.t, s = t.session, order = x => { const i = ORDER.indexOf(x.metric); return ['device', 'calculated', 'video', 'context'].indexOf(x.kind) * 100 + (x.kind === 'calculated' ? -100 : 0) + (i < 0 ? 50 : i); };
    const v = sesVideo(), sp = videoSpan(v), full = s.duration_s * 1000, c = t.context;
    const charts = t.streams.filter(x => x.metric !== 'activity.distance').sort((a, b) => order(a) - order(b)).map(sesChart).join('');
    const segs = t.segments.segments, cell = (x, unit = '') => x === null || x === undefined ? '' : `${x}${unit}`;
    $('ses-title').textContent = `${s.label || 'Session'}, ${s.local_date}`;
    sesBody.innerHTML = `${s.synthetic ? '<p class="banner atlas-connect-demo">SYNTHETIC session: made up for testing, no real athlete.</p>' : ''}
      <div class="ses-head"><label class="field">Session<select id="ses-pick">${ses.list.map(x => `<option value="${esc(x.id)}"${x.id === s.id ? ' selected' : ''}>${esc(x.local_date)} ${esc(x.label || '')}, ${clock((x.duration_s || 0) * 1000)}${x.device ? ', ' + esc(x.device) : ''}</option>`).join('')}</select></label>
        <p class="helper">${esc(t.athlete)}. ${s.start_utc ? `Starts ${esc(s.start_utc.slice(0, 19).replace('T', ' '))} UTC` : 'The file does not give a UTC time'}${s.utc_offset_min === null ? ', time zone not stated in the file' : `, local time is UTC${s.utc_offset_min < 0 ? '-' : '+'}${Math.abs(s.utc_offset_min) / 60}`}.${t.not_shared.length ? ` Not shared: ${esc(t.not_shared.join(', '))}.` : ''}</p></div>
      <div class="ses-top"><section><h3>Video</h3>${sesVideoHTML()}</section><section><h3 id="ses-now">This moment</h3><div id="ses-values" aria-live="off"></div><h3>Route</h3>${sesRoute()}</section></div>
      <div class="ses-scrub"><input type="range" id="ses-range" min="${ses.from}" max="${ses.to}" step="any" value="${ses.at}" aria-label="Moment of the session"><div class="ses-zoom"><button type="button" class="secondary-button small-btn" data-ses="all"${ses.from === 0 && ses.to >= full ? ' disabled' : ''}>Whole session</button>${sp ? '<button type="button" class="secondary-button small-btn" data-ses="film">Only the video part</button>' : ''}</div></div>
      <div class="ses-charts" id="ses-charts">${sesBands()}${charts}<div class="ses-cursor" id="ses-cursor" hidden></div></div>
      <div class="ses-axis"><span>${clock(ses.from)}</span><span>${clock((ses.from + ses.to) / 2)}</span><span>${clock(ses.to)}</span></div>
      ${segs.length ? `<details class="atlas-connect-planned" open><summary>Uphill, flat and downhill (calculated)</summary><div class="atlas-wear-table"><table class="atlas-connect-items ses-table"><thead><tr><th>Part</th><th>From</th><th>Length</th><th>Slope</th><th>Pace</th><th>Heart rate</th><th>Power</th><th>Steps per min</th></tr></thead><tbody>${segs.map(g => `<tr><td>${g.kind}</td><td>${clock(g.start_ms)}</td><td>${Math.round(g.distance_m)} m</td><td>${g.grade_pct} %</td><td>${g.pace_s_per_km ? paceOf(1000 / g.pace_s_per_km) : ''}</td><td>${cell(g.mean_heart_rate)}</td><td>${cell(g.mean_power, ' W')}</td><td>${cell(g.mean_cadence_spm)}</td></tr>`).join('')}</tbody></table></div>
        <p class="helper">${esc(t.segments.method)}.${t.segments.left_out_m ? ` ${Math.round(t.segments.left_out_m)} m left out: samples are missing there, or the piece at the end is too short.` : ''} The numbers stand side by side. They do not say that one causes the other.</p></details>` : ''}
      <details class="atlas-connect-planned"${c ? ' open' : ''}><summary>Weather</summary>${c ? `<p class="helper">${esc(c.place)}: ${esc(c.place_from)}. ${c.rows.map(r => `${esc(r.kind)}: ${esc(r.source)}`).filter((x, i, l) => l.indexOf(x) === i).join('. ')}.</p>${c.notes.map(n => `<p class="helper">${esc(n)}</p>`).join('')}` : ''}<button type="button" class="secondary-button small-btn" data-ses="weather">${c ? 'Look it up again' : 'Look up the weather of these hours'}</button></details>
      <p><a class="secondary-button small-btn" href="/api${sesUrl(`sessions/${encodeURIComponent(s.id)}/samples.csv`)}" download>All values as a table (CSV)</a></p>`;
    const p = $('ses-player');
    if (p) {
      p.addEventListener('loadedmetadata', () => seekVideo());
      p.addEventListener('timeupdate', () => { const x = sesVideo()?.sync; if (x && !p.paused) setMoment(x.a_ms + x.b * p.currentTime * 1000, true); });
      p.addEventListener('error', () => sStatus('This browser cannot play this video. Videos straight from an iPhone are often HEVC: save it as H.264 (MP4) and add it again. Measuring it can still work.', 'error'));
      p.addEventListener('play', () => drawPose(null));
      p.addEventListener('pause', () => { const x = sesVideo()?.sync; if (x) setMoment(x.a_ms + x.b * p.currentTime * 1000, true); });
      p.addEventListener('seeked', () => { const x = sesVideo()?.sync; if (x && p.paused && Math.abs(x.a_ms + x.b * p.currentTime * 1000 - ses.at) > 1000 / sesVideo().fps) setMoment(x.a_ms + x.b * p.currentTime * 1000, true); });
    }
  }
  function seekVideo() {
    const p = $('ses-player'), v = sesVideo();
    if (!p || !v?.sync || !p.paused) return;
    const s = (ses.at - v.sync.a_ms) / v.sync.b / 1000;
    if (s >= 0 && s <= v.duration_s && Math.abs(p.currentTime - s) > 0.5 / v.fps) p.currentTime = s;
  }
  function setMoment(ms, fromVideo) {
    if (!ses.t) return;
    ses.at = Math.max(0, Math.min(ses.t.session.duration_s * 1000 || ses.to, ms));
    const r = $('ses-range'), cur = $('ses-cursor'), x = (ses.at - ses.from) / (ses.to - ses.from);
    if (r) { r.value = ses.at; r.setAttribute('aria-valuetext', clock(ses.at)); }
    if (cur) { cur.hidden = x < 0 || x > 1; cur.style.setProperty('--x', x); }
    $('ses-now').textContent = `This moment: ${clock(ses.at)}`;
    const route = ses.t.route, dot = $('ses-here');
    if (dot && route.state === 'shown') { let i = route.t_ms.findIndex(t => t >= ses.at); if (i < 0) i = route.t_ms.length - 1; dot.setAttribute('cx', route.x_m[i] - ses.map.x0); dot.setAttribute('cy', ses.map.y1 - route.y_m[i]); }
    if (!fromVideo) seekVideo();
    if (!ses.timer) ses.timer = setTimeout(() => { ses.timer = 0; loadMoment().catch(e => sStatus(e.message, 'error')); }, fromVideo ? 250 : 90);
  }
  async function loadMoment() {
    if (!ses.t || !sesDialog.open) return;
    const n = ++ses.ask, m = await api(sesUrl(`sessions/${encodeURIComponent(ses.t.session.id)}/moment?t_ms=${ses.at}`));
    if (n !== ses.ask) return;
    const runs = /run|walk|hik/i.test(ses.t.session.label || '');
    $('ses-values').innerHTML = Object.entries(KIND).map(([k, name]) => {
      const rows = m.values.filter(v => v.kind === k);
      return rows.length ? `<div class="ses-group" data-kind="${k}"><h4>${name}</h4><dl>${rows.map(v => `<div><dt>${esc(v.metric === 'speed' && runs ? 'pace' : v.label)}${v.context_kind ? ` (${esc(v.context_kind)})` : ''}</dt><dd>${v.value === null ? '<span class="helper">no value</span>' : esc(v.metric === 'speed' && runs ? paceOf(v.value) : shown(v.value, v.unit))}${v.quality_flag === 'ok' ? '' : `<small>${esc(FLAG[v.quality_flag] || v.quality_flag)}</small>`}</dd></div>`).join('')}</dl></div>` : '';
    }).join('');
    const f = m.videos.find(v => v.video_id === ses.vid);
    drawPose($('ses-player')?.paused ? f : null);
  }
  const BONES = [['left_shoulder', 'right_shoulder'], ['left_hip', 'right_hip'], ...['left', 'right'].flatMap(s => [[`${s}_shoulder`, `${s}_hip`], [`${s}_shoulder`, `${s}_elbow`], [`${s}_elbow`, `${s}_wrist`], [`${s}_hip`, `${s}_knee`], [`${s}_knee`, `${s}_ankle`], [`${s}_ankle`, `${s}_heel`], [`${s}_heel`, `${s}_foot_index`]])];
  function drawPose(f) {
    const c = $('ses-overlay');
    if (!c) return;
    const g = c.getContext('2d'), L = f?.frame?.landmarks, w = c.width, h = c.height;
    g.clearRect(0, 0, w, h);
    if (!L) return;
    const ok = n => L[n] && L[n][2] >= 0.5;              // the same limit the measurement uses
    g.strokeStyle = '#00a888'; g.fillStyle = '#ffffff'; g.lineWidth = Math.max(2, w / 300);
    for (const [a, b] of BONES) if (ok(a) && ok(b)) { g.beginPath(); g.moveTo(L[a][0] * w, L[a][1] * h); g.lineTo(L[b][0] * w, L[b][1] * h); g.stroke(); }
    for (const n of Object.keys(L)) if (ok(n)) { g.beginPath(); g.arc(L[n][0] * w, L[n][1] * h, Math.max(2.5, w / 260), 0, 7); g.fill(); }
  }
  async function markMoment(alone) {
    const p = $('ses-player'), v = sesVideo(), how = $('ses-ev').value, e = {video_s: Math.round(p.currentTime * 1000) / 1000};
    if (how === 'time') {
      const parts = $('ses-ev-time').value.trim().split(':').map(Number);
      if (!parts.length || parts.length > 3 || parts.some(x => !(x >= 0))) throw new Error('Type the time as min:s, for example 12:05.');
      e.session_ms = parts.reduce((a, b) => a * 60 + b, 0) * 1000;
    } else e.lap = +how.split(':')[1];
    const old = alone ? [] : (v.sync?.events || []).map(x => ({video_s: x.video_s, session_ms: x.session_ms, uncertainty_ms: x.u_ms}));
    const y = await post(sesUrl(`videos/${encodeURIComponent(v.id)}/sync`), {events: [...old, e]});
    ses.at = y.a_ms + y.b * e.video_s * 1000;
    await loadSession(ses.t.session.id, true);
    sStatus(y.status === 'aligned' ? 'The video is on the session clock.' : 'Marked, but the time is uncertain.', y.status === 'aligned' ? 'success' : '');
  }
  const sesTry = fn => fn().catch(e => { sStatus(e.message, 'error'); console.error(e); });
  $('atlas-connect-body')?.addEventListener('click', e => { if (e.target.closest('[data-ses-open]')) { const aid = cx.aid; $('atlas-connect-dialog').close(); sesTry(() => openSessions(aid)); } });
  $('ses-close')?.addEventListener('click', () => sesDialog.close());
  sesDialog?.addEventListener('close', () => { clearTimeout(ses.poll); $('ses-player')?.pause(); sesBody.innerHTML = ''; ses.t = null; });
  sesBody?.addEventListener('click', e => {
    const what = e.target.closest('[data-ses]')?.dataset.ses, v = ses.t && sesVideo(), sid = ses.t?.session.id;
    const zoom = (a, b) => { ses.from = a; ses.to = b; const w = $('ses-player')?.currentTime; renderSession(); if (w) $('ses-player').currentTime = w; setMoment(Math.min(b, Math.max(a, ses.at))); };
    if (what === 'all') zoom(0, ses.t.session.duration_s * 1000);
    if (what === 'film') { const [a, b] = videoSpan(v); zoom(Math.max(0, a), b); }
    if (what === 'mark' || what === 'again') sesTry(() => markMoment(what === 'again'));
    if (what === 'pose') sesTry(async () => { const at = $('ses-player').currentTime; await post(sesUrl(`videos/${encodeURIComponent(v.id)}/pose`), {start_s: at > v.duration_s - 5 ? Math.max(0, v.duration_s - 20) : at}); await loadSession(sid, true); });
    if (what === 'delete' && e.target.dataset.sure !== '1') { e.target.dataset.sure = '1'; e.target.textContent = 'Press again to delete for good'; return; }
    if (what === 'delete') sesTry(async () => { await api(sesUrl(`videos/${encodeURIComponent(v.id)}`), {method: 'DELETE'}); await loadSession(sid, true); });
    if (what === 'weather') sesTry(async () => { sStatus('Looking up the weather…'); await post(sesUrl(`sessions/${encodeURIComponent(sid)}/weather`), {}); await loadSession(sid, true); });
  });
  sesBody?.addEventListener('input', e => { if (e.target.id === 'ses-range') setMoment(+e.target.value); });
  sesBody?.addEventListener('change', e => {
    if (e.target.id === 'ses-pick') sesTry(() => loadSession(e.target.value));
    if (e.target.id === 'ses-vid') { ses.vid = e.target.value; renderSession(); setMoment(ses.at); }
    if (e.target.id === 'ses-ev') $('ses-ev-time-box').hidden = e.target.value !== 'time';
    if (e.target.id === 'ses-file' && e.target.files[0]) sesTry(async () => {
      const f = e.target.files[0], d = new FormData(); d.append('upload', f); d.append('view', $('ses-view').value); d.append('note', $('ses-note').value);
      sStatus(`Storing ${f.name}…`); const r = await api(sesUrl(`sessions/${encodeURIComponent(ses.t.session.id)}/videos`), {method: 'POST', body: d});
      ses.vid = r.id; await loadSession(ses.t.session.id, true); sStatus(r.new ? 'The video is stored, encrypted.' : 'This video was already here.', 'success');
    });
  });
  const sesDrag = e => { const box = e.target.closest('.ses-plot'); if (!box || !(e.buttons & 1) && e.type !== 'pointerdown') return; const r = box.getBoundingClientRect(); setMoment(ses.from + Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * (ses.to - ses.from)); };
  sesBody?.addEventListener('pointerdown', sesDrag); sesBody?.addEventListener('pointermove', sesDrag);

  window.Atlas = {showEEG, eegReports, openReportWindow};
  // Start on the Atlas unless an EEG workspace hash was requested (app.js handles those).
  const start = location.hash.slice(1);
  if (!EEG_TABS.includes(start)) safe(async () => { await loadPipelines(); route(); });
  else showEEG();
})();
