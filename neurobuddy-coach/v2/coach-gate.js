// Coach-device gate (security plan item 1, off unless ATLAS_COACH_GATE=device). When the server refuses an API call
// because this browser is not set up as a coach device, say so once instead of showing broken screens.
(() => {
  const real = window.fetch.bind(window);
  let shown = false;
  window.fetch = async (...args) => {
    const r = await real(...args);
    if (r.status === 401 && r.headers.get('X-Atlas-Gate') === 'coach-device' && !shown) {
      shown = true;
      const b = document.createElement('div');
      b.setAttribute('role', 'alert');
      b.className = 'coach-gate-banner';
      b.textContent = 'This browser is not set up as a coach device, so team data stays hidden. Ask the owner for a device link. Athletes: use the link your coach sent you.';
      document.body.prepend(b);
    }
    return r;
  };
})();
