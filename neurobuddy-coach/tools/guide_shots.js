// Screenshots for the Guide chat (backend/atlas/ui_modes.PLACES) -> v2/guide/<place>.jpg.
// Run against a local server with SYNTHETIC data only (for example tests' seed): node tools/guide_shots.js http://127.0.0.1:8799
// Each shot is the window with the place outlined, as the coach sees it.
const { chromium } = require('playwright');
const fs = require('fs'), path = require('path');
const BASE = process.argv[2] || 'http://127.0.0.1:8799';
const OUT = path.join(__dirname, '..', 'v2', 'guide');
(async () => {
  const places = (await (await fetch(BASE + '/api/v3/ui-guide/chat')).json()).places;
  fs.mkdirSync(OUT, { recursive: true });
  const b = await chromium.launch();
  const page = await b.newPage({ viewport: { width: 1280, height: 800 } });
  await page.goto(BASE + '/'); await page.waitForTimeout(1200);
  await page.evaluate(() => { localStorage.clear(); }); await page.goto(BASE + '/'); await page.waitForTimeout(1200);
  const mark = async sel => page.evaluate(s => {
    document.querySelectorAll('.guide-mark').forEach(e => e.classList.remove('guide-mark'));
    const el = document.querySelector(s); if (!el) return false;
    el.scrollIntoView({ block: 'center' }); el.classList.add('guide-mark'); return true;
  }, sel);
  await page.addStyleTag({ content: '.guide-mark{outline:4px solid #f2b35b!important;outline-offset:3px;border-radius:10px}' });
  const prep = {
    connector_import: async () => { await page.locator('#intake-rail .convo-ath').first().click(); await page.waitForTimeout(2500); },
    report_preview: async () => { await page.locator('#reports-tree [data-report]').first().click(); await page.waitForTimeout(1500); },
    stats_chat: async () => { await page.click('#rc-tab'); await page.waitForTimeout(800); },
    ai_modes: async () => { await page.click('#am-tab'); await page.waitForTimeout(800); },
    guide: async () => { await page.click('#ug-tab'); await page.waitForTimeout(800); },
  };
  const close = { stats_chat: '#rc-close', ai_modes: '#am-close', guide: '#ug-close' };
  for (const [id, p] of Object.entries(places)) {
    if (id === 'entry') {
      await page.click('[data-entry="switch"]').catch(() => {}); await page.waitForTimeout(600);
    } else {
      if (await page.locator('[data-entry="coach"]').isVisible()) { await page.click('[data-entry="coach"]'); await page.waitForTimeout(600); }
      await page.goto(BASE + '/#' + p.hash); await page.waitForTimeout(2500);
    }
    if (prep[id]) await prep[id]();
    const ok = await mark(p.sel);
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(OUT, id + '.jpg'), type: 'jpeg', quality: 72 });
    console.log(id, ok ? 'ok' : 'NOT FOUND ' + p.sel);
    if (close[id]) await page.click(close[id]).catch(() => {});
  }
  await b.close();
})();
