/* Scheduling Buddy (owner 2026-12-15 06:13Z).
   The Team Input and Bio-Med Center's teams and athletes, each athlete with one editable calendar. Claude writes the recommended schedule
   from the athlete's newest AI report (automatically, the first time the athlete is opened); the coach then drags, resizes,
   edits, adds or deletes sessions, or asks the side chat (steering prompts or their own words) to change it.
   Several athletes can be shown together; the selected athlete is the one the chat and "Create" act on.
   API: /api/v3/schedules (backend/atlas/schedule.py). Dates are the coach's local calendar dates (YYYY-MM-DD). */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const HH = 48;                       // pixels per hour in the day and week views
  const SNAP = 15;                     // minutes
  const STORE = 'atlas.schedule';
  const CAT_COLOR = {strength: '#f6a35b', endurance: '#5bb8f6', speed_power: '#f27a7a', skill: '#b59cff', injury_prevention: '#f5d75b',
    mobility: '#7fe0c4', recovery: '#6fdc8c', rest: '#9aa6c0', testing: '#ff8fd1', competition: '#ff6b6b', nutrition: '#c4e36b',
    well_being: '#8fd3ff', travel: '#d0b48a'};
  const ATH_COLOR = ['#8b88ff', '#45dac5', '#ffb86b', '#ff7ab6', '#7ad7ff', '#c9f27a', '#ffd36b', '#b892ff', '#ff8f6b', '#6bffb8', '#e0a3ff', '#a3c4ff'];
  const DAY = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const MONTH = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

  const saved = (() => { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } })();
  const S = {data: null, sched: {}, cats: {}, full: null, sel: saved.sel || null, visible: new Set(saved.visible || []),
    view: saved.view || 'week', cursor: new Date(), mini: null, ai: null, autoTried: new Set(), timer: null, busy: false};
  const remember = () => { try { localStorage.setItem(STORE, JSON.stringify({sel: S.sel, visible: [...S.visible], view: S.view})); } catch {} };

  async function api(path, options = {}) {
    const res = await fetch('/api' + path, {cache: 'no-store', ...options});
    const body = await res.json().catch(() => null);
    if (!res.ok) { const d = body?.detail; throw new Error(typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`); }
    return body;
  }
  const send = (path, method, obj) => api(path, {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(obj || {})});
  function fail(e) { console.error(e); setStatus(`<span class="error-text">${esc(e.message)}</span>`); }
  const safe = fn => Promise.resolve().then(fn).catch(fail);

  // ---- dates (local) -------------------------------------------------------------------------------------------------
  const pad = n => String(n).padStart(2, '0');
  const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const parse = s => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
  const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const weekStart = d => { const x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); return addDays(x, -((x.getDay() + 6) % 7)); };
  const mins = t => Number(t.slice(0, 2)) * 60 + Number(t.slice(3, 5));
  const hm = m => { m = Math.max(0, Math.min(m, 23 * 60 + 59)); return `${pad(Math.floor(m / 60))}:${pad(m % 60)}`; };
  const today = () => iso(new Date());
  const allDay = e => e.start === '00:00' && mins(e.end) >= 23 * 60 + 30;
  const short = d => `${MONTH[d.getMonth()].slice(0, 3)} ${d.getDate()}`;

  // ---- data ----------------------------------------------------------------------------------------------------------
  const athletes = () => S.data?.athletes || [];
  const athlete = id => athletes().find(a => a.id === id);
  const color = id => ATH_COLOR[Math.max(0, athletes().findIndex(a => a.id === id)) % ATH_COLOR.length];
  const events = id => S.sched[id]?.events || [];
  const hasAI = id => !!(S.full && S.full.athlete_id === id ? S.full.newest_ai_report : S.aiReports?.[id]);

  async function open(pick) {
    if (pick && pick !== S.sel) { S.sel = pick; S.visible.add(pick); remember(); }
    await safe(load);
  }
  async function load() {
    const [data, list, status] = await Promise.all([api('/v3/reports'), api('/v3/schedules'), api('/v3/ai/status')]);
    S.data = data; S.sched = list.schedules || {}; S.cats = list.categories || {}; S.aiReports = list.ai_reports || {}; S.ai = status;
    $('sch-ai').textContent = status.configured ? `AI backend: ${status.provider}` : 'AI backend: not configured';
    $('sch-ai').className = status.configured ? 'header-chip' : 'not-connected';
    const ids = new Set(athletes().map(a => a.id));
    S.visible = new Set([...S.visible].filter(id => ids.has(id)));
    if (S.sel && !ids.has(S.sel)) S.sel = null;
    if (!S.sel && athletes().length) S.sel = (athletes().find(a => S.sched[a.id]) || athletes().find(a => S.aiReports[a.id]) || athletes()[0]).id;
    if (S.sel && !S.visible.size) S.visible.add(S.sel);
    remember();
    renderAll();
    if (S.sel) await loadSel(true);
  }
  async function loadSel(auto) {
    const id = S.sel; if (!id) return;
    let f = await api('/v3/schedules/' + encodeURIComponent(id));
    if (id !== S.sel) return;
    // "Automatically leads as a dynamic schedule": the first time an athlete with an AI report is opened, Claude writes it.
    if (auto && f.status === 'none' && f.newest_ai_report && S.ai?.configured && !S.autoTried.has(id)) {
      S.autoTried.add(id);
      f = await send(`/v3/schedules/${encodeURIComponent(id)}/generate`, 'POST', {start: today(), weeks: 4});
    }
    take(f);
    clearTimeout(S.timer);
    if (f.status === 'thinking') S.timer = setTimeout(() => safe(() => loadSel(false)), 3000);
  }
  function take(f) {
    const was = S.full?.status;
    S.full = f;
    S.sched[f.athlete_id] = {status: f.status, title: f.title, events: f.events, summary: f.summary, updated_at: f.updated_at, newer_ai_report: f.newer_ai_report, report_id: f.report_id};
    if (f.newest_ai_report) S.aiReports[f.athlete_id] = f.newest_ai_report.id;
    // Jump to the first session when a freshly written schedule starts outside the view.
    if (was === 'thinking' && f.status === 'ready' && f.events.length && !inView(f.events[0].date) && !f.events.some(e => inView(e.date))) S.cursor = parse(f.events[0].date);
    renderAll();
  }
  async function save(aid, list, note) {
    const f = await send('/v3/schedules/' + encodeURIComponent(aid), 'PUT', {events: list});
    if (aid === S.sel) take(f); else { S.sched[aid] = {...S.sched[aid], status: f.status, events: f.events, summary: f.summary}; renderAll(); }
    if (note) flash(note);
  }
  let flashTimer;
  function flash(t) { S.flash = t; clearTimeout(flashTimer); flashTimer = setTimeout(() => { S.flash = null; renderStatus(); }, 3500); renderStatus(); }

  // ---- render --------------------------------------------------------------------------------------------------------
  function renderAll() { renderTree(); renderLegend(); renderMini(); renderStatus(); renderCal(); renderChat(); $('sch-undo').disabled = !(S.full && S.full.athlete_id === S.sel && S.full.undo); }
  function setStatus(html) { $('sch-status').innerHTML = html; }

  function athleteInfo(a) {
    const s = S.sched[a.id];
    if (s?.status === 'thinking') return 'Claude is working on this schedule…';
    if (s?.events?.length) return `${s.events.length} session(s) · ${short(parse(s.events[0].date))} – ${short(parse(s.events[s.events.length - 1].date))}${s.newer_ai_report ? ' · newer AI report' : ''}`;
    if (S.aiReports?.[a.id]) return S.ai?.configured ? 'Written automatically when you open it' : 'AI backend not configured';
    return 'No AI report yet';
  }
  function renderTree() {
    const teams = S.data?.teams || [];
    const html = teams.map(t => {
      const aths = athletes().filter(a => a.team_id === t.id);
      if (!aths.length) return '';
      const on = aths.filter(a => S.visible.has(a.id)).length;
      return `<details class="sch-team" open><summary><input type="checkbox" data-sch-team="${esc(t.id)}" aria-label="Show every athlete of ${esc(t.name)}" ${on === aths.length ? 'checked' : ''}>▱ ${esc(t.name)}<small>${aths.length}</small></summary>
        <div class="sch-team-inner">${aths.map(a => `<div class="sch-ath${a.id === S.sel ? ' current' : ''}" style="--c:${color(a.id)}">
          <input type="checkbox" data-sch-show="${esc(a.id)}" aria-label="Show ${esc(a.name)} on the calendar" ${S.visible.has(a.id) ? 'checked' : ''}>
          <button type="button" data-sch-pick="${esc(a.id)}"><strong>♙ ${esc(a.name)}</strong><small>${esc(athleteInfo(a))}</small></button></div>`).join('')}</div></details>`;
    }).join('');
    $('sch-tree').innerHTML = html || '<p class="helper">No teams yet. Add a team and athletes in the Team Input and Bio-Med Center (Input).</p>';
    for (const box of $('sch-tree').querySelectorAll('[data-sch-team]')) {
      const aths = athletes().filter(a => a.team_id === box.dataset.schTeam), on = aths.filter(a => S.visible.has(a.id)).length;
      box.indeterminate = on > 0 && on < aths.length;
    }
  }
  function renderLegend() {
    $('sch-legend').innerHTML = Object.entries(S.cats).map(([k, v]) => `<span style="--c:${CAT_COLOR[k] || '#999'}"><i></i>${esc(v)}</span>`).join('');
  }
  function range() {
    if (S.view === 'day') { const d = new Date(S.cursor.getFullYear(), S.cursor.getMonth(), S.cursor.getDate()); return [d, d]; }
    if (S.view === 'month') { const f = new Date(S.cursor.getFullYear(), S.cursor.getMonth(), 1); const s = weekStart(f); return [s, addDays(s, 41)]; }
    if (S.view === 'agenda') { const s = weekStart(S.cursor); return [s, addDays(s, 3650)]; }
    const s = weekStart(S.cursor); return [s, addDays(s, 6)];
  }
  function inView(dateStr) { const [a, b] = range(); return dateStr >= iso(a) && dateStr <= iso(b); }
  function renderMini() {
    const m = S.mini || new Date(S.cursor.getFullYear(), S.cursor.getMonth(), 1);
    const s = weekStart(m), [ra, rb] = range(), marks = new Set(shown().map(e => e.date)), t = today();
    let cells = DAY.map(d => `<span>${d[0]}</span>`).join('');
    for (let i = 0; i < 42; i++) {
      const d = addDays(s, i), k = iso(d);
      const cls = [d.getMonth() !== m.getMonth() ? 'out' : '', k === t ? 'today' : '', S.view !== 'agenda' && d >= ra && d <= rb ? 'inrange' : '', marks.has(k) ? 'has' : ''].join(' ');
      cells += `<button type="button" class="${cls}" data-sch-go="${k}" aria-label="${k}">${d.getDate()}</button>`;
    }
    $('sch-mini').innerHTML = `<div class="sch-mini-head"><button type="button" data-sch-mini="-1" aria-label="Previous month">‹</button>${MONTH[m.getMonth()]} ${m.getFullYear()}<button type="button" data-sch-mini="1" aria-label="Next month">›</button></div><div class="sch-mini-grid">${cells}</div>`;
  }
  function renderStatus() {
    const a = athlete(S.sel), f = S.full && S.full.athlete_id === S.sel ? S.full : null;
    const bits = [];
    if (S.flash) bits.push(`<span class="ok-text">${esc(S.flash)}</span>`);
    if (!a) { setStatus(athletes().length ? 'Click an athlete on the left to open their schedule.' : ''); return; }
    if (!f) bits.push('<span class="ai-thinking">Loading…</span>');
    else if (f.status === 'thinking') bits.push(`<p class="ai-thinking">Claude is ${f.events.length ? 'changing' : 'writing'} ${esc(a.name)}'s schedule from their AI report (usually one to three minutes)…</p>`);
    else {
      if (f.status === 'failed') bits.push(`<span class="error-text">${esc(f.error || 'Claude could not finish.')}</span>`);
      if (f.events.length) bits.push(`<strong>${esc(f.title || a.name + "'s schedule")}</strong><span>${f.events.length} session(s)${f.report_id ? ' · from the AI report of ' + esc((f.newest_ai_report && f.newest_ai_report.id === f.report_id ? f.newest_ai_report.created_at : f.updated_at || '').slice(0, 10)) : ''}</span>`);
      if (f.newer_ai_report) bits.push(`<span class="warning-text">A newer AI report is ready for ${esc(a.name)}.</span><button type="button" class="primary-button small-btn" data-sch-gen="1">Rewrite from the new AI report</button><small class="helper">The current schedule stays one Undo away.</small>`);
      else if (!f.events.length && f.newest_ai_report) bits.push(S.ai?.configured ? `<span>No schedule yet.</span><button type="button" class="primary-button small-btn" data-sch-gen="1">Write the recommended schedule</button>` : '<span>Configure the AI backend to write the schedule, or add sessions by hand.</span>');
      else if (!f.events.length) bits.push(`<span>No AI report for ${esc(a.name)} yet: the Advanced Analysis Buddy writes one automatically once their pipeline reports are in. Add sessions by hand now, or</span>${S.ai?.configured ? '<button type="button" class="secondary-button small-btn" data-sch-gen="1">write a general schedule (not from their data)</button>' : ''}`);
      else if (f.newest_ai_report && S.ai?.configured) bits.push('<button type="button" class="secondary-button small-btn" data-sch-gen="1" title="Claude writes the whole schedule again from the newest AI report">Rewrite from the AI report</button>');
    }
    setStatus(bits.join(' '));
  }
  function shown() {
    const out = [];
    for (const id of S.visible) for (const e of events(id)) out.push({...e, aid: id});
    return out;
  }
  const multi = () => S.visible.size > 1;
  function evStyle(e) { return `--c:${CAT_COLOR[e.category] || '#b59cff'};--a:${color(e.aid)}`; }
  function evTitle(e) { const a = athlete(e.aid); return `${e.title} · ${e.start}–${e.end}${a ? ' · ' + a.name : ''}\n${S.cats[e.category] || ''}${e.intensity ? ' · ' + e.intensity : ''}${e.details ? '\n' + e.details : ''}${e.why ? '\nWhy: ' + e.why : ''}`; }
  function shortName(id) {      // the fewest first words that tell the shown athletes apart ("Athlete 01", "Sam")
    const words = n => n.replace(/\(.*?\)/g, '').trim().split(/\s+/);
    const me = words(athlete(id)?.name || ''), others = [...S.visible].filter(x => x !== id).map(x => words(athlete(x)?.name || ''));
    for (let k = 1; k <= me.length; k++) { const p = me.slice(0, k).join(' '); if (!others.some(o => o.slice(0, k).join(' ') === p)) return p; }
    return me.join(' ');
  }
  function who(e) { return multi() && athlete(e.aid) ? `<span class="who">${esc(shortName(e.aid))} · </span>` : ''; }

  function renderCal() {
    const [a, b] = range();
    const t = new Date();
    if (S.view === 'day') $('sch-range').textContent = `${a.toLocaleDateString(undefined, {weekday: 'long'})}, ${short(a)}, ${a.getFullYear()}`;
    else if (S.view === 'month') $('sch-range').textContent = `${MONTH[S.cursor.getMonth()]} ${S.cursor.getFullYear()}`;
    else if (S.view === 'agenda') $('sch-range').textContent = `From ${short(a)}, ${a.getFullYear()}`;
    else $('sch-range').textContent = a.getMonth() === b.getMonth() ? `${MONTH[a.getMonth()]} ${a.getDate()} – ${b.getDate()}, ${b.getFullYear()}` : `${short(a)} – ${short(b)}, ${b.getFullYear()}`;
    document.querySelectorAll('[data-sch-view]').forEach(x => x.classList.toggle('active', x.dataset.schView === S.view));
    const all = shown();
    if (S.view === 'month') return renderMonth(a, all);
    if (S.view === 'agenda') return renderAgenda(a, all);
    const days = S.view === 'day' ? 1 : 7, cols = [];
    for (let i = 0; i < days; i++) cols.push(addDays(a, i));
    const keep = $('sch-cal').querySelector('.sch-scroll')?.scrollTop;
    let head = '<div></div>', alld = '<div class="sch-allday-label">all day</div>', grid = '<div class="sch-hours">';
    for (let h = 1; h < 24; h++) grid += `<span style="top:${h * HH}px">${pad(h)}:00</span>`;
    grid += '</div>';
    for (const d of cols) {
      const k = iso(d), isT = k === iso(t);
      head += `<div class="sch-dayhead${isT ? ' today' : ''}"><button type="button" data-sch-day="${k}"><small>${DAY[(d.getDay() + 6) % 7].toUpperCase()}</small><b>${d.getDate()}</b></button></div>`;
      const evs = all.filter(e => e.date === k);
      alld += `<div class="sch-allday" data-sch-date="${k}">${evs.filter(allDay).map(e => `<div class="sch-ev mini" style="${evStyle(e)}" data-sch-ev="${esc(e.id)}" data-aid="${esc(e.aid)}" title="${esc(evTitle(e))}">${who(e)}${esc(e.title)}</div>`).join('')}</div>`;
      grid += `<div class="sch-col${isT ? ' today' : ''}" data-sch-date="${k}" style="height:${24 * HH}px">${layout(evs.filter(e => !allDay(e))).map(({e, lane, lanes}) => {
        const top = mins(e.start) / 60 * HH, h = Math.max(18, (mins(e.end) - mins(e.start)) / 60 * HH - 2);
        return `<div class="sch-ev" style="${evStyle(e)};top:${top}px;height:${h}px;left:calc(${lane / lanes * 100}% + 2px);width:calc(${100 / lanes}% - 4px);right:auto" data-sch-ev="${esc(e.id)}" data-aid="${esc(e.aid)}" title="${esc(evTitle(e))}" tabindex="0">
          <strong>${who(e)}${esc(e.title)}</strong><small>${e.start}–${e.end}${e.intensity ? ' · ' + esc(e.intensity) : ''}</small>${h > 56 && e.details ? `<small>${esc(e.details)}</small>` : ''}<span class="grip" data-grip="1"></span></div>`;
      }).join('')}${isT ? `<div class="sch-now" style="top:${(t.getHours() * 60 + t.getMinutes()) / 60 * HH}px"></div>` : ''}</div>`;
    }
    $('sch-cal').innerHTML = `<div class="sch-week" style="--days:${days}">${head}${alld}</div><div class="sch-scroll"><div class="sch-grid" style="--days:${days};--hh:${HH}px">${grid}</div></div>`;
    const sc = $('sch-cal').querySelector('.sch-scroll');
    sc.scrollTop = keep ?? 6 * HH;
  }
  function layout(evs) {        // side-by-side lanes for overlapping sessions
    const sorted = evs.slice().sort((x, y) => mins(x.start) - mins(y.start) || mins(y.end) - mins(x.end));
    const out = []; let cluster = [], lanesEnd = [], clusterEnd = -1;
    const flush = () => { const n = lanesEnd.length || 1; for (const c of cluster) c.lanes = n; out.push(...cluster); cluster = []; lanesEnd = []; };
    for (const e of sorted) {
      const s = mins(e.start), en = Math.max(mins(e.end), s + 20);
      if (s >= clusterEnd && cluster.length) flush();
      let lane = lanesEnd.findIndex(x => x <= s);
      if (lane < 0) { lane = lanesEnd.length; lanesEnd.push(en); } else lanesEnd[lane] = en;
      cluster.push({e, lane}); clusterEnd = Math.max(clusterEnd, en);
    }
    flush();
    return out;
  }
  function renderMonth(s, all) {
    const m = S.cursor.getMonth(), t = today();
    let html = DAY.map(d => `<div class="sch-month-head">${d.toUpperCase()}</div>`).join('');
    for (let i = 0; i < 42; i++) {
      const d = addDays(s, i), k = iso(d);
      const evs = all.filter(e => e.date === k).sort((x, y) => x.start.localeCompare(y.start));
      html += `<div class="sch-cell${d.getMonth() !== m ? ' out' : ''}${k === t ? ' today' : ''}" data-sch-date="${k}"><button type="button" class="d" data-sch-day="${k}">${d.getDate()}</button>
        ${evs.map(e => `<div class="sch-ev mini" draggable="true" style="${evStyle(e)}" data-sch-ev="${esc(e.id)}" data-aid="${esc(e.aid)}" title="${esc(evTitle(e))}">${allDay(e) ? '' : e.start + ' '}${who(e)}${esc(e.title)}</div>`).join('')}</div>`;
    }
    $('sch-cal').innerHTML = `<div class="sch-month">${html}</div>`;
  }
  function renderAgenda(s, all) {
    const from = iso(s), t = today();
    const days = [...new Set(all.filter(e => e.date >= from).map(e => e.date))].sort();
    $('sch-cal').innerHTML = days.length ? `<div class="sch-agenda">${days.map(k => { const d = parse(k);
      return `<div class="sch-ag-day${k === t ? ' today' : ''}"><div><b>${d.getDate()}</b><small>${DAY[(d.getDay() + 6) % 7]}, ${MONTH[d.getMonth()].slice(0, 3)} ${d.getFullYear()}</small></div><div>${all.filter(e => e.date === k).sort((x, y) => x.start.localeCompare(y.start)).map(e =>
        `<button type="button" class="sch-ag-ev" style="${evStyle(e)}" data-sch-ev="${esc(e.id)}" data-aid="${esc(e.aid)}"><i></i><time>${allDay(e) ? 'All day' : e.start + ' – ' + e.end}</time><span><strong>${who(e)}${esc(e.title)}</strong>${e.intensity ? ` <small class="helper">· ${esc(e.intensity)}</small>` : ''}<p>${esc(e.details)}</p>${e.why ? `<p><em>Why:</em> ${esc(e.why)}</p>` : ''}</span></button>`).join('')}</div></div>`; }).join('')}</div>`
      : '<div class="sch-empty">No sessions from this week on.</div>';
  }

  // ---- chat ----------------------------------------------------------------------------------------------------------
  function md(text) {        // small, safe Markdown: paragraphs, bullets, **bold**, ### headings
    const inline = s => esc(s).replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    let out = '', list = false;
    for (const raw of String(text || '').split('\n')) {
      const line = raw.trim();
      const b = line.match(/^[-*•]\s+(.*)$/) || line.match(/^\d+[.)]\s+(.*)$/);
      if (b) { if (!list) { out += '<ul>'; list = true; } out += `<li>${inline(b[1])}</li>`; continue; }
      if (list) { out += '</ul>'; list = false; }
      if (!line) continue;
      const h = line.match(/^#{1,4}\s+(.*)$/);
      out += h ? `<p><strong>${inline(h[1])}</strong></p>` : `<p>${inline(line)}</p>`;
    }
    return out + (list ? '</ul>' : '');
  }
  function renderChat() {
    const a = athlete(S.sel), f = S.full && S.full.athlete_id === S.sel ? S.full : null;
    $('sch-chat-who').textContent = a ? `Changing ${a.name}'s schedule${multi() ? ' (the highlighted athlete on the left)' : ''}.` : 'Click an athlete on the left.';
    const turns = f?.turns || [];
    const lastA = turns.map(t => t.role).lastIndexOf('assistant');
    const log = $('sch-chat-log');
    log.innerHTML = turns.map((t, i) => t.role === 'user' ? `<div class="ai-msg user">${esc(t.text)}</div>`
      : `<div class="ai-msg assistant">${md(t.reply)}${t.changes ? changeChip(t.changes) : ''}${i === lastA && t.options?.length ? `<div class="ai-chat-options">${t.options.map(o => `<button type="button" data-sch-ask="${esc(o.prompt)}" title="${esc(o.prompt)}">${esc(o.label)}</button>`).join('')}</div>` : ''}</div>`).join('')
      + (f?.status === 'thinking' ? '<p class="ai-thinking">Claude is working on the schedule…</p>' : '')
      + (!turns.length && a ? `<p class="helper">${f?.events?.length ? 'Ask for any change to the schedule, or pick a steering prompt below.' : 'The first message here is Claude\'s summary of the schedule it writes.'}</p>` : '');
    log.scrollTop = log.scrollHeight;
    $('sch-steer').innerHTML = (f?.steer || []).map(o => `<button type="button" data-sch-ask="${esc(o.prompt)}" title="${esc(o.prompt)}">${esc(o.label)}</button>`).join('');
    const busy = !f || f.status === 'thinking' || !S.ai?.configured || S.busy;
    $('sch-chat-send').disabled = busy; $('sch-steer').querySelectorAll('button').forEach(b => { b.disabled = busy; });
    $('sch-chat-input').placeholder = S.ai?.configured ? 'Ask for any change, for example: move Thursday\'s intervals to Friday and add mobility after' : 'Configure the AI backend to use the schedule chat';
  }
  function changeChip(c) {
    if (c.generated) return `<span class="sch-change">${c.added} sessions written</span>`;
    const parts = [c.added && `${c.added} added`, c.updated && `${c.updated} changed`, c.deleted && `${c.deleted} removed`, c.skipped && `${c.skipped} skipped`].filter(Boolean);
    return `<span class="sch-change${parts.length ? '' : ' none'}">${parts.length ? parts.join(' · ') : 'No change'}</span>`;
  }
  async function ask(text) {
    text = String(text || '').trim();
    if (!text || !S.sel) return;
    S.busy = true; renderChat();
    try {
      const f = await send(`/v3/schedules/${encodeURIComponent(S.sel)}/chat`, 'POST', {message: text, today: today()});
      $('sch-chat-input').value = '';
      take(f);
      clearTimeout(S.timer); S.timer = setTimeout(() => safe(() => loadSel(false)), 2500);
    } finally { S.busy = false; renderChat(); }
  }

  // ---- event dialog --------------------------------------------------------------------------------------------------
  let editing = null;      // {aid, id|null}
  function openEditor(aid, ev, defaults) {
    if (!aid) { setStatus('Click an athlete on the left first, then add sessions to their schedule.'); return; }
    editing = {aid, id: ev?.id || null};
    const e = ev || {title: '', date: defaults.date, start: defaults.start || '09:00', end: defaults.end || hm(mins(defaults.start || '09:00') + 60), category: 'strength', intensity: '', details: '', why: ''};
    $('sch-ev-title').textContent = ev ? 'Edit session' : 'New session';
    $('sch-ev-cat').innerHTML = Object.entries(S.cats).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('');
    const choices = athletes().filter(a => S.visible.has(a.id) || a.id === aid);
    $('sch-ev-who').innerHTML = choices.map(a => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join('');
    $('sch-ev-who').value = aid; $('sch-ev-who').disabled = !!ev;
    $('sch-ev-who-wrap').hidden = !ev && choices.length < 2 ? true : false;
    $('sch-ev-name').value = e.title; $('sch-ev-date').value = e.date; $('sch-ev-start').value = e.start; $('sch-ev-end').value = e.end;
    $('sch-ev-cat').value = e.category; $('sch-ev-int').value = e.intensity || ''; $('sch-ev-details').value = e.details || ''; $('sch-ev-why').value = e.why || '';
    $('sch-ev-source').textContent = ev ? (ev.source === 'ai' ? 'Written by Claude from the athlete\'s data. Your edit makes it yours.' : 'Added or edited by the coach.') : '';
    $('sch-ev-delete').hidden = !ev;
    $('sch-event').showModal();
    setTimeout(() => $('sch-ev-name').focus(), 30);
  }
  async function saveEditor() {
    const aid = editing.id ? editing.aid : $('sch-ev-who').value;
    let start = $('sch-ev-start').value, end = $('sch-ev-end').value;
    if (!start) start = '09:00';
    if (!end || end <= start) end = hm(mins(start) + 60);
    const ev = {id: editing.id || '', date: $('sch-ev-date').value, start, end, title: $('sch-ev-name').value.trim() || S.cats[$('sch-ev-cat').value],
      category: $('sch-ev-cat').value, intensity: $('sch-ev-int').value.trim(), details: $('sch-ev-details').value.trim(), why: $('sch-ev-why').value.trim(), source: 'coach'};
    const list = events(aid).filter(e => e.id !== editing.id).concat(ev);
    $('sch-event').close();
    await save(aid, list, editing.id ? 'Session saved.' : 'Session added.');
    if (!inView(ev.date)) { S.cursor = parse(ev.date); renderAll(); }
  }
  $('sch-ev-form').addEventListener('submit', e => { e.preventDefault(); safe(saveEditor); });
  $('sch-ev-cancel').addEventListener('click', () => $('sch-event').close());
  $('sch-ev-x').addEventListener('click', () => $('sch-event').close());
  $('sch-ev-delete').addEventListener('click', () => safe(async () => {
    const {aid, id} = editing; $('sch-event').close();
    await save(aid, events(aid).filter(e => e.id !== id), 'Session deleted. Undo brings it back.');
  }));

  // ---- pointer: click, drag to move, drag the bottom edge to resize ---------------------------------------------------
  let drag = null;
  function colAt(x) {
    for (const c of $('sch-cal').querySelectorAll('.sch-col')) { const r = c.getBoundingClientRect(); if (x >= r.left && x < r.right) return c; }
    return null;
  }
  $('sch-cal').addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    const el = e.target.closest('.sch-ev:not(.mini)');
    if (el) {
      const ev = events(el.dataset.aid).find(x => x.id === el.dataset.schEv); if (!ev) return;
      drag = {el, ev, aid: el.dataset.aid, x0: e.clientX, y0: e.clientY, moved: false, resize: !!e.target.dataset.grip,
        top0: parseFloat(el.style.top), h0: parseFloat(el.style.height), col0: el.closest('.sch-col')};
      el.setPointerCapture(e.pointerId);
      e.preventDefault();
      return;
    }
    const col = e.target.closest('.sch-col');
    if (col && e.target === col) {
      const y = e.clientY - col.getBoundingClientRect().top;
      const m = Math.floor(y / HH * 60 / 30) * 30;
      openEditor(S.sel, null, {date: col.dataset.schDate, start: hm(m), end: hm(m + 60)});
    }
  });
  $('sch-cal').addEventListener('pointermove', e => {
    if (!drag) return;
    const dx = e.clientX - drag.x0, dy = e.clientY - drag.y0;
    if (!drag.moved && Math.hypot(dx, dy) < 5) return;
    drag.moved = true; drag.el.classList.add('dragging');
    const step = HH * SNAP / 60;
    if (drag.resize) {
      drag.el.style.height = Math.max(step, Math.round((drag.h0 + dy) / step) * step) + 'px';
      return;
    }
    const col = colAt(e.clientX) || drag.col0;
    if (drag.el.parentElement !== col) { col.appendChild(drag.el); drag.el.style.left = '2px'; drag.el.style.width = 'calc(100% - 4px)'; }
    const top = Math.min(24 * HH - drag.h0, Math.max(0, Math.round((drag.top0 + dy) / step) * step));
    drag.el.style.top = top + 'px';
    drag.el.querySelector('small').textContent = `${hm(top / HH * 60)}–${hm(top / HH * 60 + (mins(drag.ev.end) - mins(drag.ev.start)))}`;
  });
  $('sch-cal').addEventListener('pointerup', () => {
    const d = drag; drag = null; if (!d) return;
    if (!d.moved) { openEditor(d.aid, d.ev); return; }
    const len = mins(d.ev.end) - mins(d.ev.start);
    let upd;
    if (d.resize) upd = {...d.ev, end: hm(mins(d.ev.start) + Math.round(parseFloat(d.el.style.height) / HH * 60 / SNAP) * SNAP)};
    else { const s = Math.round(parseFloat(d.el.style.top) / HH * 60 / SNAP) * SNAP; upd = {...d.ev, date: d.el.closest('.sch-col').dataset.schDate, start: hm(s), end: hm(s + len)}; }
    upd.source = 'coach'; delete upd.aid;
    safe(() => save(d.aid, events(d.aid).map(x => x.id === upd.id ? upd : x), d.resize ? `${upd.title}: now ${upd.start}–${upd.end}.` : `${upd.title} moved to ${upd.date} ${upd.start}.`));
  });
  $('sch-cal').addEventListener('pointercancel', () => { drag = null; renderCal(); });
  // month view: drag a session to another day
  $('sch-cal').addEventListener('dragstart', e => { const el = e.target.closest('.sch-ev.mini'); if (el) e.dataTransfer.setData('text/plain', JSON.stringify({id: el.dataset.schEv, aid: el.dataset.aid})); });
  $('sch-cal').addEventListener('dragover', e => { const c = e.target.closest('.sch-cell'); if (c) { e.preventDefault(); c.classList.add('over'); } });
  $('sch-cal').addEventListener('dragleave', e => { e.target.closest?.('.sch-cell')?.classList.remove('over'); });
  $('sch-cal').addEventListener('drop', e => {
    const c = e.target.closest('.sch-cell'); if (!c) return; e.preventDefault(); c.classList.remove('over');
    let p; try { p = JSON.parse(e.dataTransfer.getData('text/plain')); } catch { return; }
    const ev = events(p.aid).find(x => x.id === p.id); if (!ev || ev.date === c.dataset.schDate) return;
    safe(() => save(p.aid, events(p.aid).map(x => x.id === ev.id ? {...ev, date: c.dataset.schDate, source: 'coach'} : x), `${ev.title} moved to ${c.dataset.schDate}.`));
  });
  $('sch-cal').addEventListener('click', e => {
    const day = e.target.closest('[data-sch-day]');
    if (day) { S.cursor = parse(day.dataset.schDay); S.view = 'day'; remember(); renderAll(); return; }
    const mini = e.target.closest('.sch-ev.mini, .sch-ag-ev');
    if (mini) { const ev = events(mini.dataset.aid).find(x => x.id === mini.dataset.schEv); if (ev) openEditor(mini.dataset.aid, ev); return; }
    const cell = e.target.closest('.sch-cell, .sch-allday');
    if (cell && (e.target === cell)) openEditor(S.sel, null, {date: cell.dataset.schDate, start: cell.classList.contains('sch-allday') ? '00:00' : '09:00', end: cell.classList.contains('sch-allday') ? '23:59' : '10:00'});
  });
  $('sch-cal').addEventListener('keydown', e => {
    const el = e.target.closest?.('.sch-ev'); if (!el || e.key !== 'Enter') return;
    const ev = events(el.dataset.aid).find(x => x.id === el.dataset.schEv); if (ev) openEditor(el.dataset.aid, ev);
  });

  // ---- other controls ------------------------------------------------------------------------------------------------
  function move(n) {
    if (S.view === 'day') S.cursor = addDays(S.cursor, n);
    else if (S.view === 'month') S.cursor = new Date(S.cursor.getFullYear(), S.cursor.getMonth() + n, 1);
    else S.cursor = addDays(S.cursor, 7 * n);
    S.mini = null; renderAll();
  }
  $('sch-prev').addEventListener('click', () => move(-1));
  $('sch-next').addEventListener('click', () => move(1));
  $('sch-today').addEventListener('click', () => { S.cursor = new Date(); S.mini = null; renderAll(); });
  document.querySelectorAll('[data-sch-view]').forEach(b => b.addEventListener('click', () => { S.view = b.dataset.schView; remember(); renderAll(); }));
  $('sch-create').addEventListener('click', () => { const d = S.view === 'day' ? iso(S.cursor) : (inView(today()) ? today() : iso(range()[0])); openEditor(S.sel, null, {date: d, start: '09:00', end: '10:00'}); });
  $('sch-undo').addEventListener('click', () => safe(async () => { take(await send(`/v3/schedules/${encodeURIComponent(S.sel)}/undo`, 'POST')); flash('Undone.'); }));
  $('sch-mini').addEventListener('click', e => {
    const m = e.target.closest('[data-sch-mini]');
    if (m) { const cur = S.mini || new Date(S.cursor.getFullYear(), S.cursor.getMonth(), 1); S.mini = new Date(cur.getFullYear(), cur.getMonth() + Number(m.dataset.schMini), 1); renderMini(); return; }
    const g = e.target.closest('[data-sch-go]');
    if (g) { S.cursor = parse(g.dataset.schGo); S.mini = null; renderAll(); }
  });
  $('sch-tree').addEventListener('change', e => {
    const one = e.target.dataset.schShow, team = e.target.dataset.schTeam;
    if (one) { e.target.checked ? S.visible.add(one) : S.visible.delete(one); }
    if (team) for (const a of athletes().filter(x => x.team_id === team)) e.target.checked ? S.visible.add(a.id) : S.visible.delete(a.id);
    remember(); renderAll();
  });
  $('sch-tree').addEventListener('click', e => {
    if (e.target.matches('input')) { e.stopPropagation(); return; }
    const p = e.target.closest('[data-sch-pick]'); if (!p) return;
    S.sel = p.dataset.schPick; S.visible.add(S.sel); S.full = null; remember(); renderAll();
    safe(() => loadSel(true));
  });
  $('sch-status').addEventListener('click', e => {
    if (!e.target.closest('[data-sch-gen]')) return;
    const f = S.full; if (f?.events?.length && !confirm('Claude writes the whole schedule again from the AI report. Your current schedule stays one Undo away. Go ahead?')) return;
    safe(async () => { take(await send(`/v3/schedules/${encodeURIComponent(S.sel)}/generate`, 'POST', {start: today(), weeks: 4})); clearTimeout(S.timer); S.timer = setTimeout(() => safe(() => loadSel(false)), 3000); });
  });
  $('sch-chat-form').addEventListener('submit', e => { e.preventDefault(); safe(() => ask($('sch-chat-input').value)); });
  $('sch-chat-input').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('sch-chat-form').requestSubmit(); } });
  document.addEventListener('click', e => { const b = e.target.closest('#view-schedule [data-sch-ask]'); if (b && !b.disabled) safe(() => ask(b.dataset.schAsk)); });
  $('sch-chat-clear').addEventListener('click', () => safe(async () => { if (S.sel) take(await api(`/v3/schedules/${encodeURIComponent(S.sel)}/chat`, {method: 'DELETE'})); }));
  document.addEventListener('keydown', e => {
    if ($('view-schedule').hidden || $('sch-event').open || e.target.closest?.('input, textarea, select, dialog') || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    if (k === 't') $('sch-today').click();
    else if (k === 'd' || k === 'w' || k === 'm' || k === 'a') { S.view = {d: 'day', w: 'week', m: 'month', a: 'agenda'}[k]; remember(); renderAll(); }
    else if (k === 'j' || k === 'n') move(1);
    else if (k === 'k' || k === 'p') move(-1);
    else if (k === 'c') $('sch-create').click();
    else return;
    e.preventDefault();
  });

  window.AtlasSchedule = {open};
})();
