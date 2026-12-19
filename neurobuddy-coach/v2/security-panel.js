// Security panel (security plan 2026-12-13, items 1-3; 2026-12-19). One place for the coach to see what protection is
// switched on, set up or remove coach devices (the coach-device lock, no login and no password: owner decision) and
// see or start the encrypted backups. Plain DOM; every value from the server goes in with textContent.
(() => {
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'class') n.className = v; else if (k.startsWith('on')) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v);
    }
    for (const c of kids) if (c != null) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return n;
  };
  const api = async (path, opts = {}) => {
    const r = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
    let body = null;
    try { body = await r.json(); } catch { body = null; }
    if (!r.ok) throw new Error((body && body.detail) || `HTTP ${r.status}`);
    return body;
  };
  const when = (iso) => (iso ? new Date(iso).toLocaleString() : 'never');
  const row = (label, value, ok) => el('div', { class: 'sec-row' },
    el('span', { class: 'sec-dot ' + (ok ? 'sec-ok' : 'sec-warn'), 'aria-hidden': 'true' }),
    el('span', { class: 'sec-label' }, label), el('span', { class: 'sec-value' }, value));

  let dlg = null;

  async function render() {
    const body = dlg.querySelector('.sec-body');
    body.replaceChildren(el('p', {}, 'Checking…'));
    let s, b, d;
    try {
      [s, b, d] = await Promise.all([api('/api/v3/security/status'), api('/api/v3/backups/status'), api('/api/v3/coach-devices')]);
    } catch (e) {
      body.replaceChildren(el('p', { role: 'alert' }, 'Could not read the security settings: ' + e.message));
      return;
    }
    const gateOn = s.coach_gate === 'device';
    const status = el('section', {}, el('h3', {}, 'What is switched on'),
      row('Coach-device lock', gateOn ? 'On: only set-up coach browsers see team data'
        : 'Off: anyone with the address can use the coach screens and API. Set ATLAS_COACH_GATE=device on the server.', gateOn),
      row('Data key', s.data_key_off_volume ? `Kept off the data volume (${s.data_key})`
        : 'Stored on the data volume beside the data. Set ATLAS_MASTER_KEY on the server.', s.data_key_off_volume),
      row('Database file', s.database_encrypted ? 'Encrypted (SQLCipher)' : 'Not encrypted', s.database_encrypted),
      row('Names sent to the AI', s.ai_pseudonyms ? 'Replaced by codes' : 'Sent as typed', s.ai_pseudonyms),
      row('Backups', b.configured
        ? `Every ${b.every_hours || '—'} h, keeping ${b.keep}. Last good: ${when(b.last_ok)}` + (b.last_error ? `. Last error: ${b.last_error}` : '')
        : 'Not set up: ' + (b.problem || ''), b.configured && !b.last_error));
    const backupMsg = el('p', { class: 'helper', role: 'status', 'aria-live': 'polite' });
    const backupBtn = el('button', { type: 'button', class: 'secondary-button small-btn', onclick: async () => {
      backupBtn.disabled = true;
      try { await api('/api/v3/backups/run', { method: 'POST' }); backupMsg.textContent = 'Backup started. It runs in the background; reopen this panel to see the result.'; }
      catch (e) { backupMsg.textContent = e.message; }
      finally { backupBtn.disabled = false; }
    } }, 'Back up now');
    if (!b.configured) backupBtn.disabled = true;

    const list = el('ul', { class: 'sec-devices' });
    for (const dv of d.devices || []) {
      const revoke = el('button', { type: 'button', class: 'secondary-button small-btn', onclick: async () => {
        if (!confirmInline(revoke)) return;
        try { await api('/api/v3/coach-devices/' + encodeURIComponent(dv.id), { method: 'DELETE' }); render(); }
        catch (e) { revoke.textContent = e.message; }
      } }, 'Remove');
      list.append(el('li', {}, el('strong', {}, dv.label), ` · set up ${when(dv.created_at)} · last used ${when(dv.last_seen_at)}`,
        dv.revoked_at ? el('em', {}, ` · removed ${when(dv.revoked_at)}`) : revoke));
    }
    if (!list.children.length) list.append(el('li', {}, 'No coach devices set up yet.'));
    const label = el('input', { type: 'text', maxlength: '60', placeholder: 'e.g. Head coach laptop', 'aria-label': 'Device name' });
    const out = el('p', { class: 'helper', role: 'status', 'aria-live': 'polite' });
    const make = el('button', { type: 'button', class: 'primary-button small-btn', onclick: async () => {
      const name = label.value.trim();
      if (!name) { out.textContent = 'Give the device a name first.'; return; }
      make.disabled = true;
      try {
        const r = await api('/api/v3/coach-devices/links', { method: 'POST', body: JSON.stringify({ label: name }) });
        const link = el('input', { type: 'text', readonly: '', value: r.link, class: 'sec-link', 'aria-label': 'Device link' });
        out.replaceChildren('Open this link once on the coach\'s computer, within 24 hours. Send it privately: anyone who opens it first becomes a coach device. ', link);
        link.select();
      } catch (e) { out.textContent = e.message; }
      finally { make.disabled = false; }
    } }, 'Make a device link');
    const devices = el('section', {}, el('h3', {}, 'Coach devices'),
      el('p', { class: 'helper' }, gateOn ? 'Only these browsers can open the coach screens.'
        : 'Set these up before switching the lock on, so the coaches are not locked out.'),
      list, el('div', { class: 'sec-make' }, label, make), out);
    body.replaceChildren(status, el('div', { class: 'actions' }, backupBtn), backupMsg, devices);
  }

  function confirmInline(btn) {
    if (btn.dataset.armed) return true;
    btn.dataset.armed = '1';
    btn.textContent = 'Click again to remove';
    setTimeout(() => { delete btn.dataset.armed; btn.textContent = 'Remove'; }, 4000);
    return false;
  }

  function open() {
    if (!dlg) {
      dlg = el('dialog', { class: 'sec-dialog', 'aria-labelledby': 'sec-title' },
        el('div', { class: 'sec-head' }, el('h2', { id: 'sec-title' }, 'Security'),
          el('button', { type: 'button', class: 'secondary-button small-btn', onclick: () => dlg.close() }, 'Close')),
        el('div', { class: 'sec-body' }));
      document.body.append(dlg);
    }
    dlg.showModal();
    render();
  }

  window.atlasSecurityPanel = { open };
  document.addEventListener('DOMContentLoaded', () => {
    const anchor = document.querySelector('.entry-switch');
    if (!anchor) return;
    const btn = el('button', { type: 'button', class: 'secondary-button small-btn sec-open', title: 'Coach devices, data key and backups', onclick: open }, 'Security');
    anchor.after(btn);
  });
})();
