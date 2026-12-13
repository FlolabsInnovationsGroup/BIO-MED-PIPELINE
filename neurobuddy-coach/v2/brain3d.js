/* 3D brain in the Neuro-Buddy EEG workspace (#brain, owner 2026-12-13): one rotatable brain per EEG test, under Sleep
   or Wakefulness, lit from the athlete's latest EEG comparison of that test, as a whole or window by window over the
   recording. It began in an Imaging tab that the owner removed the same day, with its scans and flat body map.
   Nothing is calculated here: colours and numbers come from the server (anatomy.py, brain_timeline.py). */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const num = v => v === null || v === undefined || Number.isNaN(v) ? '–' : (typeof v === 'number' ? Number(v.toPrecision(4)).toString() : String(v));
  const STORE = 'atlas.brain3d';
  const st = {dir: null, athlete: null, map: null};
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
  function notify(msg, type = 'normal') { const el = $('global-banner'); el.textContent = msg; el.className = 'banner' + (type === 'error' ? ' error' : type === 'success' ? ' success' : ''); el.hidden = false; }
  async function safe(fn) { try { await fn(); } catch (e) { notify(e.message, 'error'); console.error(e); } }
  const remember = () => { try { localStorage.setItem(STORE, JSON.stringify({athlete: st.athlete})); } catch {} };
  const recall = () => { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } };

  // ------------------------------------------------------------------ load and pick an athlete
  async function load(athleteId) {
    st.dir = await api('/v3/directory?pipeline_id=P02');
    const teams = st.dir.teams.filter(t => t.athletes.length);
    if (!teams.length) {
      $('img-empty').hidden = false;
      $('img-empty').innerHTML = '<p>No athletes yet. Add a team and athletes in the Dataset Library, then compare their EEG recordings: each test gets its own brain here.</p>';
      $('img-team').innerHTML = $('img-athlete').innerHTML = '';
      msg3d('No athletes yet.');
      return;
    }
    $('img-empty').hidden = true;
    const want = athleteId || recall().athlete || st.athlete;   // recall: also set by "3D brain" on an EEG run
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
    if (st.athlete !== id) { T.picked = {}; T.stat = {}; T.mode = {}; T.tl = {}; T.frame = {}; T.band = {}; T.stage = {}; T.auto = true; }
    st.athlete = id; remember();
    st.map = await api(`/v3/brain3d/athletes/${id}`);
    $('img-notice').textContent = st.map.not_diagnostic;
    await render3d();
  }

  // ------------------------------------------------------------------ 3D brain (reference model), one per EEG test
  // Owner 2026-12-13: Sleep and Wakefulness settings; one brain per test the athlete has (sleep; oddball, motor
  // imagery, unspecified), each labelled with its test. Colours are the EEG reports' own flags (anatomy.py).
  const T = {views: {}, state: 'sleep', picked: {}, stat: {}, poll: null, auto: true,
             mode: {}, tl: {}, frame: {}, band: {}, stage: {}, timer: {}, tpoll: {}};
  const USUAL_BAND = {sleep: 'delta', motor: 'beta', oddball: 'alpha', unspecified: 'alpha'};
  const RANK = {outside: 3, within: 2, descriptive: 1, none: 0};
  function waitFor3d() {
    return window.AtlasAnatomy3D ? Promise.resolve() : new Promise(res => window.addEventListener('atlas-anatomy3d-ready', res, {once: true}));
  }
  // Cards: the 3D Brain tab uses numbers 0..n-1; the report window uses WIN. CARDS maps a card number to its brain.
  const WIN = 900, CARDS = {};
  function clear3d(win = false) {
    for (const k of Object.keys(T.views)) {
      if ((Number(k) >= WIN) !== win) continue;
      const b = CARDS[k];
      if (b) { clearInterval(T.timer[b.report_id]); delete T.timer[b.report_id]; clearTimeout(T.tpoll[b.report_id]); delete T.tpoll[b.report_id]; }
      try { T.views[k].dispose(); } catch (e) { /* already gone */ }
      delete T.views[k]; delete CARDS[k];
    }
  }
  function msg3d(text) { clear3d(); $('img-3d-brains').innerHTML = `<p class="helper" id="img-3d-msg">${esc(text)}</p>`; }
  function lightFor(brain, stat) {          // the worst flag per part, for one statistic or all ('' = largest change)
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
      const r = await api(`/v3/brain3d/timeline/${encodeURIComponent(b.report_id)}`);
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
  const brainsFor = state => st.map.anatomy.states[state].brains;
  function cardHtml(b, i) {
    return `<article class="img-3d-card" data-i="${i}">
        <header><h3>${esc(b.label)}</h3><span class="helper">${esc([b.date, b.title].filter(Boolean).join(' · '))}</span>
          ${b.stats?.length ? `<label class="img-3d-stat">EEG statistic <select data-stat="${i}"><option value="" ${statOf(b) === '' ? 'selected' : ''}>Largest change of any statistic</option>${b.stats.map(s => `<option value="${esc(s)}" ${statOf(b) === s ? 'selected' : ''}>${esc(s)}${s === b.default_stat ? ' (usual for this test)' : ''}</option>`).join('')}</select></label>` : ''}</header>
        ${b.kind === 'eeg' && !b.message ? `<div class="img-3d-time" data-time="${i}"><div class="img-3d-modes" role="tablist"><button type="button" class="secondary-button small-btn ${modeOf(b) === 'whole' ? 'active' : ''}" data-tmode="whole" data-i="${i}">Whole recording</button><button type="button" class="secondary-button small-btn ${modeOf(b) === 'time' ? 'active' : ''}" data-tmode="time" data-i="${i}">Over time</button></div><div class="img-3d-tctl" data-tctl="${i}"></div></div>` : ''}
        <div class="img-3d-grid"><div class="img-3d-stage" data-stage="${i}"></div><aside class="img-3d-info" data-info="${i}" aria-live="polite"></aside></div></article>`;
  }
  async function mountCard(host, i, b, seeThrough) {      // false: this browser has no WebGL
    CARDS[i] = b;
    let view;
    try { view = new window.AtlasAnatomy3D.AnatomyView(host.querySelector(`[data-stage="${i}"]`), (scene, key) => { T.picked[b.report_id] = key; paintCard(i, b); }); }
    catch (e) { return false; }
    T.views[i] = view;
    await view.show('brain', lightFor(b, statOf(b)));
    view.setSeeThrough(seeThrough);
    paintCard(i, b);
    if (b.kind === 'eeg' && modeOf(b) === 'time') safe(() => loadTimeline(i, b));
    return true;
  }
  async function render3d() {
    if (!st.map) return;
    clearTimeout(T.poll);
    const a = st.map.anatomy;
    if (T.auto) T.state = a.states.sleep.brains.length || !a.states.wake.brains.length ? 'sleep' : 'wake';   // a state with data
    document.querySelectorAll('[data-3d]').forEach(b => {
      const n = a.states[b.dataset['3d']].brains.length;
      b.classList.toggle('active', b.dataset['3d'] === T.state);
      b.textContent = `${a.states[b.dataset['3d']].name}${n ? ` (${n})` : ''}`;
    });
    $('img-3d-note').textContent = a.note;
    const state = await api('/v3/brain3d/anatomy');
    if (!state.ready) {
      msg3d(state.error || `Preparing the 3D brain on the server: a one-time ${state.download_mb} MB download of BodyParts3D. This takes a minute or two.`);
      if (!state.error) T.poll = setTimeout(() => safe(render3d), 5000);
      return;
    }
    const list = brainsFor(T.state);
    clear3d();
    const host = $('img-3d-brains');
    const extra = T.state === 'sleep' ? a.states.sleep.extra.map(x => `<details class="img-3d-extra"><summary>${esc(x.title)}: ${x.rows.length} whole-night EEG value(s)</summary><p class="helper">${esc(x.note)}</p>${lightRows(x.rows)}</details>`).join('') : '';
    if (!list.length) { host.innerHTML = `<p class="helper" id="img-3d-msg">${esc(a.states[T.state].empty)}</p>${extra}`; return; }
    host.innerHTML = list.map((b, i) => cardHtml(b, i)).join('') + extra;
    await waitFor3d();
    for (const [i, b] of list.entries()) {
      if (!await mountCard(host, i, b, $('img-3d-see').checked)) { msg3d('This browser cannot show 3D (WebGL is off). The EEG reports show the same results by channel.'); return; }
    }
    const attrib = T.views[0]?.data?.meta?.attribution;
    $('img-3d-attrib').textContent = `Opens seen from above like a scalp map: front at the top, the athlete's left on the left. Drag to rotate, scroll to zoom, click a part to see what lit it up. ${attrib || ''}`;
  }
  function paintCard(i, b) {
    const view = T.views[i]; if (!view) return;
    const timeMode = b.kind === 'eeg' && modeOf(b) === 'time' && T.tl[b.report_id];
    const lit = timeMode ? lightTime(b) : lightFor(b, statOf(b));
    view.paint(lit);
    const key = T.picked[b.report_id];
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
    if (!(m || p)) return;
    const i = Number((m || p).dataset.i ?? p.dataset.tplay), b = CARDS[i]; if (!b) return;
    if (p) { togglePlay(i, b); return; }
    T.mode[b.report_id] = m.dataset.tmode;
    document.querySelectorAll(`[data-tmode][data-i="${i}"]`).forEach(x => x.classList.toggle('active', x === m));
    if (m.dataset.tmode === 'time') safe(() => loadTimeline(i, b));
    else { clearInterval(T.timer[b.report_id]); delete T.timer[b.report_id]; document.querySelector(`[data-tctl="${i}"]`).innerHTML = ''; paintCard(i, b); }
  });
  document.addEventListener('input', e => {
    const sl = e.target.closest?.('[data-tslider]'); if (!sl || !CARDS[sl.dataset.tslider]) return;
    const i = Number(sl.dataset.tslider), b = CARDS[i];
    T.frame[b.report_id] = framesOf(b)[Number(sl.value)] ?? 0; syncSlider(i, b);
  });
  document.addEventListener('change', e => {
    const bd = e.target.closest?.('[data-tband]'), sg = e.target.closest?.('[data-tstage]');
    if (bd || sg) {
      const i = Number((bd || sg).dataset.tband ?? sg.dataset.tstage), b = CARDS[i];
      if (bd) T.band[b.report_id] = bd.value; else T.stage[b.report_id] = sg.value;
      syncSlider(i, b); return;
    }
    const sel = e.target.closest?.('[data-stat]'); if (!sel || !CARDS[sel.dataset.stat]) return;
    const i = Number(sel.dataset.stat), b = CARDS[i];
    T.stat[b.report_id] = sel.value; paintCard(i, b);
  });
  $('img-3d-see').addEventListener('change', () => Object.entries(T.views).forEach(([k, v]) => { if (Number(k) < WIN) v.setSeeThrough($('img-3d-see').checked); }));

  // ------------------------------------------------------------------ one EEG run's brain inside the report window
  // Owner 2026-12-13: "the 3D brain should be in the neurobuddy report". The report window (atlas.js) asks for the
  // brain of one P02 EEG comparison; it is drawn here with the same card as the 3D Brain tab.
  let winToken = 0;                      // a newer open (or Next / close) cancels an older one still loading
  async function renderReport(host, reportId) {
    clear3d(true); const mine = ++winToken, gone = () => mine !== winToken;
    host.innerHTML = '<p class="helper">Loading the 3D brain…</p>';
    const [b, state] = await Promise.all([api(`/v3/brain3d/reports/${encodeURIComponent(reportId)}`), api('/v3/brain3d/anatomy')]);
    if (gone()) return;
    if (!state.ready) {
      host.innerHTML = `<p class="helper">${esc(state.error || `Preparing the 3D brain on the server (one-time ${state.download_mb} MB download). Try again in a minute or two.`)}</p>`;
      return;
    }
    host.innerHTML = `<div class="eyebrow">3D BRAIN · ${esc(b.state === 'sleep' ? 'SLEEP' : 'WAKEFULNESS')} · REFERENCE MODEL · RESEARCH USE ONLY</div>
      <div class="img-legend"><span><i style="background:#ff4a3b"></i>Outside personal range, above</span><span><i style="background:#2140f0"></i>Outside personal range, below</span><span><i style="background:#2f8f80"></i>Within personal range</span><span><i style="background:#d2a24c"></i>No baseline yet</span><span><i style="background:#c9a9a4"></i>No data (anatomy colour)</span></div>
      <p class="img-3d-note">${esc(b.note || '')}</p>${cardHtml(b, WIN)}
      <p class="helper" data-win-attrib>Opens seen from above like a scalp map: front at the top, the athlete's left on the left. Drag to rotate, scroll to zoom, click a part to see what lit it up.</p>`;
    await waitFor3d();
    if (gone()) return;
    let ok;
    try { ok = await mountCard(host, WIN, b, false); } catch (e) { if (gone()) return; throw e; }   // closed mid-load
    if (gone()) { clear3d(true); return; }
    if (!ok) {
      host.querySelector(`[data-i="${WIN}"] .img-3d-grid`).innerHTML = '<p class="helper">This browser cannot show 3D (WebGL is off). The EEG report shows the same results by channel.</p>';
      return;
    }
    const attrib = T.views[WIN]?.data?.meta?.attribution;
    if (attrib) host.querySelector('[data-win-attrib]').textContent += ' ' + attrib;
  }

  window.AtlasBrain3D = {load: id => load(id), renderReport, closeReport: () => { winToken++; clear3d(true); }};
})();
