// The athlete's page in Chromium with a SYNTHETIC Muse 2 behind navigator.bluetooth. Used by test_muse_live.py.
const {chromium} = require('playwright');
const url = process.argv[2];

const headband = () => {
  const SPEED = 40, real = performance.now.bind(performance), t0 = real();
  performance.now = () => t0 + (real() - t0) * SPEED;                // the page's clock runs as fast as the headband
  const id = n => `273e00${n}-4c4d-454d-96be-f03bac821358`;
  const EEG = ['03', '04', '05', '06', '07'], AMP = [100, 50, 25, 75, 0];
  window.sim = {lose: new Set(), sent: 0, seq: 65000, commands: []};  // 65,535 is passed after 25 s
  const chars = {};
  const make = n => chars[n] = {uuid: id(n), oncharacteristicvaluechanged: null, startNotifications: async () => null,
    writeValue: async b => { sim.commands.push(new TextDecoder().decode(b.slice(1, -1))); if (sim.commands.at(-1) === 'd') dev.start(); }};
  ['01', ...EEG, '09', '0a', '0b', '0f', '10', '11'].forEach(make);
  const tell = (n, view) => chars[n].oncharacteristicvaluechanged?.({target: {value: view}});
  const eeg = (ch, k) => {
    const b = new Uint8Array(20), v = new DataView(b.buffer);
    v.setUint16(0, sim.seq & 0xffff);
    for (let i = 0; i < 12; i++) {
      const x = Math.round(AMP[ch] * Math.sin(2 * Math.PI * 10 * (k * 12 + i) / 256) / 0.48828125) + 2048, o = 2 + Math.floor(i * 1.5);
      if (i % 2) { b[o] |= x >> 8; b[o + 1] = x & 255; } else { b[o] = x >> 4; b[o + 1] = (x & 15) << 4; }
    }
    return v;
  };
  const acc = () => { const v = new DataView(new ArrayBuffer(20)); for (let i = 0; i < 3; i++) v.setInt16(2 + i * 6 + 4, 16384); return v; };
  const dev = new EventTarget();
  Object.assign(dev, {name: 'Muse-SYNTHETIC', start() {
    const from = performance.now(); let k = 0; clearInterval(this.timer);
    this.timer = setInterval(() => {
      for (const due = (performance.now() - from) / 1000 * 256 / 12; k < due; k++, sim.seq++) {
        // the channels arrive in any order, as over the air
        for (const ch of k % 2 ? [0, 1, 2, 3, 4] : [3, 1, 4, 0, 2]) if (!sim.lose.has(sim.seq) && !(ch === 2 && sim.lose.has(-sim.seq))) tell(EEG[ch], eeg(ch, k));
        tell('0a', acc());
      }
    }, 5);
  }, away() { clearInterval(this.timer); this.gatt.connected = false; this.dispatchEvent(new Event('gattserverdisconnected')); }});
  dev.gatt = {connected: false, connect: async () => { dev.gatt.connected = true; return dev.gatt; }, disconnect: () => dev.away(),
    getPrimaryService: async () => ({getCharacteristics: async () => Object.values(chars),
      getCharacteristic: async u => Object.values(chars).find(c => c.uuid === u) || Promise.reject(new Error('no ' + u))})};
  sim.dev = dev;
  Object.defineProperty(navigator, 'bluetooth', {configurable: true, value: {requestDevice: async () => dev}});
};

(async () => {
  const browser = await chromium.launch(), out = {errors: []};
  try {
    const plain = await browser.newPage();
    await plain.addInitScript(() => Object.defineProperty(navigator, 'bluetooth', {configurable: true, value: undefined}));
    await plain.goto(url + '/muse');
    await plain.waitForFunction(() => document.getElementById('muse-status').textContent);
    out.unsupported = await plain.textContent('#muse-status');

    const context = await browser.newContext(), page = await context.newPage();
    page.on('pageerror', e => out.errors.push(String(e)));
    page.on('console', m => { if (m.type() === 'error' && !/ERR_FAILED|Failed to load/.test(m.text())) out.errors.push(m.text()); });
    let dropped = false;
    await page.route(/\/muse\/[0-9a-f-]{36}\/1$/, async r => {       // the Atlas got piece 1, its answer is lost once
      if (dropped) return r.continue();
      dropped = true; await r.fetch(); await r.abort();
    });
    await page.addInitScript(headband);
    await page.goto(url);
    await page.click('text=Record with Muse');
    const seconds = n => page.waitForFunction(n => { const [m, s] = document.getElementById('muse-time').textContent.split(':'); return m * 60 + +s >= n; }, n);
    const ended = async () => { await page.waitForFunction(() => /Done\.|Nothing was|could not/.test(document.getElementById('muse-status').textContent)); return page.textContent('#muse-status'); };
    const record = async () => { await page.click('#muse-record'); await page.waitForSelector('#muse-stop:visible'); };
    await page.click('#muse-connect');
    await page.waitForSelector('#muse-record:visible');
    await page.evaluate(() => { for (const d of [420, 421]) sim.lose.add(sim.seq + d); sim.lose.add(-(sim.seq + 500)); });
    await record();
    await seconds(75);
    if (process.argv[3]) await page.screenshot({path: process.argv[3]});
    await page.click('#muse-stop');
    out.first = await ended();

    await record();
    await seconds(45);
    await page.evaluate(() => sim.dev.away());
    out.second = await ended();

    await page.click('#muse-connect');
    await page.waitForSelector('#muse-record:visible');
    await record();
    await seconds(60);
    await page.close();                                              // the tab is gone, nobody pressed Stop
  } catch (e) {
    for (const c of browser.contexts()) for (const p of c.pages()) console.error(await p.textContent('#muse-status').catch(() => ''), out);
    throw e;
  } finally { await browser.close(); }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
