// Muse headband straight into the athlete's Atlas (owner 2026-12-31). Served only with ATLAS_MUSE_DIRECT=1. Runs in the athlete's
// browser: web-muse (MIT) talks to the headband over Web Bluetooth; the raw numbers go to this site only, in pieces of 5 seconds.
// Putting them together and checking them is the server's work: backend/atlas/connectors/muse_live.py.
import {Muse} from '/v2/vendor/web-muse/MuseDevice.js';

const $ = id => document.getElementById(id);
const base = $('muse').dataset.base;
const UV = 0.48828125, PER_PACKET = 12, FS = 256, PIECE = 107;       // 107 packets = 5 s
const sleep = ms => new Promise(r => setTimeout(r, ms));
const say = (text, kind = '') => { $('muse-status').textContent = text; $('muse-status').className = 'status' + (kind ? ' ' + kind : ''); };
const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

let muse = null, last = null, heard = new Set(), rec = null, busy = false;

class Headband extends Muse {
  accelerometerData(event) {
    if (!rec || rec.t0 === null || rec.over) return;
    const [x, y, z] = this.eventAccelerometerData(event);
    rec.acc.push([Math.round(performance.now() - rec.t0), ...x.map((v, i) => Math.round(1000 * Math.hypot(v, y[i], z[i])))]);
  }
}

// The headband counts packets in 16 bits, the same number on every channel. Here it goes on counting past 65,535.
function place(seq) {
  if (last === null) { last = seq; return seq; }
  let step = (seq - last) & 0xffff;
  if (step >= 0x8000) step -= 0x10000;
  const at = last + step;
  if (at > last) last = at;
  return at;
}

function packet({channel, seq, samples, receivedAt}) {
  if (channel > 3) return;                                            // AUX: no electrode on it
  const at = place(seq);
  heard.add(channel);
  if (!rec || rec.over) return;
  if (rec.base === null) rec.base = at + 1;                           // start with a packet that is whole on all 4 channels
  const n = at - rec.base;
  if (n < 0) return;
  if (rec.t0 === null) rec.t0 = receivedAt;
  rec.eeg.push([n, channel, ...samples.map(v => Math.round(v / UV))]);
  rec.got++;
  if (n >= rec.last[0]) rec.last = [n, Math.round(receivedAt - rec.t0)];
  if (n - rec.from >= PIECE) cut();
  draw();
}

function cut() {
  if (!rec.eeg.length) return;
  rec.queue.push({n: rec.pieces++, body: JSON.stringify({eeg: rec.eeg, acc: rec.acc, last: rec.last})});
  rec.eeg = []; rec.acc = []; rec.from = rec.last[0] + 1;
  send(rec);
}

function draw() {
  const now = performance.now();
  if (now - rec.drawn < 500) return;
  rec.drawn = now;
  const due = rec.last[0] * 4, lost = due ? Math.max(0, 1 - rec.got / due) : 0;
  $('muse-time').textContent = clock(rec.last[0] * PER_PACKET / FS);
  $('muse-loss').textContent = (lost > 0.005 ? `${(lost * 100).toFixed(1)}% of the signal was lost on the way. Sit closer to this device. ` : '')
    + (rec.queue.length > 2 ? 'No internet right now. The recording goes on and is sent when it is back.' : '');
}

async function post(path, body) {
  const r = await fetch(base + path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body, credentials: 'same-origin'});
  const doc = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(typeof doc.detail === 'string' ? doc.detail : 'The Atlas could not take the recording.'),
    {final: r.status < 500 && r.status !== 429 && r.status !== 408});
  return doc;
}
// Waits through a lost connection or a server restart; stops only when the Atlas says no.
async function surely(path, body) {
  for (let wait = 1000; ; wait = Math.min(wait * 2, 15000)) {
    try { return await post(path, body); } catch (e) { if (e.final) throw e; }
    await sleep(wait);
  }
}

function send(r) {
  r.sending ||= (async () => {
    try {
      while (r.queue.length) {
        const answer = await surely(`/${r.id}/${r.queue[0].n}`, r.queue[0].body);
        r.queue.shift();
        if (answer.ended) { r.ended = answer.ended; r.queue = []; break; }
      }
    } catch (e) { r.failed = e; r.queue = []; }
    finally { r.sending = null; }
    if ((r.failed || r.ended) && !r.over) stop('stop');
  })();
  return r.sending;
}

function buttons() {
  $('muse-connect').hidden = !!muse;
  $('muse-record').hidden = !muse || !!rec;
  $('muse-stop').hidden = !rec;
  $('muse-time').hidden = !rec;
  for (const id of ['muse-connect', 'muse-record', 'muse-stop']) $(id).disabled = busy;
}

async function connect() {
  busy = true; buttons(); say('Choose your Muse in the list…');
  const m = new Headband();
  last = null; heard = new Set();
  m.onEEG(packet);
  m.onDisconnect(() => {
    if (muse !== m) return;
    muse = null;
    if (rec && !rec.over) stop('bluetooth'); else if (!rec) { say('The headband is disconnected.'); buttons(); }
  });
  try {
    await m.connect();
    if (m.isAthena) { m.disconnect(); throw new Error('The Muse S Athena does not work here yet. Nothing was recorded.'); }
    for (let i = 0; i < 50 && heard.size < 4; i++) await sleep(100);
    if (heard.size < 4) { m.disconnect(); throw new Error('The headband is connected but sends no EEG. Switch it off and on, then try again.'); }
    muse = m;
    say('Connected. Sit still, then press Record.', 'ok');
  } catch (e) {
    say(e.name === 'NotFoundError' ? 'No headband was chosen. Switch your Muse on and try again.'
      : ['NetworkError', 'NotSupportedError', 'SecurityError', 'InvalidStateError'].includes(e.name)
        ? 'The connection did not work. Close the Muse app, switch the headband off and on, and try again.' : e.message, 'err');
  }
  busy = false; buttons();
}

async function record() {
  busy = true; buttons(); $('muse-loss').textContent = '';
  try {
    const {id} = await post('/start', '{}');
    if (!muse) throw new Error('The headband is disconnected. Connect it again.');
    rec = {id, base: null, t0: null, eeg: [], acc: [], last: [0, 0], from: 0, pieces: 0, queue: [], got: 0, drawn: 0, over: false, sending: null};
    $('muse-time').textContent = '0:00';
    navigator.wakeLock?.request('screen').then(w => { if (rec) rec.awake = w; else w.release(); }).catch(() => null);
    say('Recording…', 'ok');
  } catch (e) { say(e.message === 'Failed to fetch' ? 'No internet. Try again when it is back.' : e.message, 'err'); }
  busy = false; buttons();
}

async function stop(reason) {
  const r = rec;
  if (!r || r.over) return;
  r.over = true; busy = true; buttons();
  r.awake?.release().catch(() => null);
  const why = reason === 'bluetooth' ? 'The headband disconnected, so the recording stopped. ' : '';
  say(why + 'Sending the rest. Keep this page open…');
  cut();
  while (r.queue.length || r.sending) await (r.sending || send(r));
  try {
    if (r.failed) throw r.failed;
    const d = r.ended || await surely(`/${r.id}/finish`, JSON.stringify({reason}));
    if (!d.ok) throw new Error(`${d.error} Nothing was added to your Atlas.`);
    say(`${why}Done. ${clock(d.seconds)} of EEG is in your Atlas (${d.where}).`
      + (d.lost ? ` ${(100 * d.lost / d.packets).toFixed(1)}% was lost on the way, so the longest complete part is used.` : ''), 'ok');
  } catch (e) { say(why + e.message, 'err'); }
  rec = null; busy = false; $('muse-loss').textContent = ''; buttons();
}

if (!navigator.bluetooth) {
  say('This browser cannot connect to a headband. Open this page in Chrome or Edge on a computer or an Android phone. '
    + 'It does not work on an iPhone or iPad, or in Safari or Firefox.', 'err');
} else {
  buttons();
  $('muse-connect').onclick = connect;
  $('muse-record').onclick = record;
  $('muse-stop').onclick = () => stop('stop');
  addEventListener('beforeunload', e => { if (rec) e.preventDefault(); });
  addEventListener('pagehide', () => {                                // closing anyway: the last seconds, as far as the browser lets them go
    if (!rec) return;
    if (rec.eeg.length) rec.queue.push({n: rec.pieces++, body: JSON.stringify({eeg: rec.eeg, acc: rec.acc, last: rec.last})});
    rec.eeg = []; rec.acc = [];
    for (const q of rec.queue) fetch(`${base}/${rec.id}/${q.n}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: q.body, keepalive: true}).catch(() => null);
  });
}
