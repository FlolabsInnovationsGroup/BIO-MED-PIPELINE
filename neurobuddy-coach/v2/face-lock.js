// Face scan lock for the athlete's Atlas (owner 2026-12-10). Runs in the athlete's browser: face-api (MIT) turns a
// camera frame into 128 numbers; only those numbers go to the server, which compares them with the athlete's own
// face template. No picture leaves this device. See backend/atlas/connectors/face_lock.py for the limits.
import * as faceapi from '/v2/vendor/face-api/face-api.esm.js';

const $ = id => document.getElementById(id);
const root = $('face'), base = root?.dataset.base, mode = root?.dataset.mode;
const MODELS = '/v2/vendor/face-api/model';
const SCANS = mode === 'enrol' ? 3 : 1;
let ready = null, stream = null, busy = false;

const say = (text, kind = '') => { const s = $('face-status'); s.textContent = text; s.className = 'status' + (kind ? ' ' + kind : ''); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

function load() {
  ready ||= (async () => {
    say('Loading the face scan (about 8 MB the first time)…');
    await faceapi.tf.ready();
    await Promise.all([faceapi.nets.tinyFaceDetector.loadFromUri(MODELS), faceapi.nets.faceLandmark68Net.loadFromUri(MODELS),
      faceapi.nets.faceRecognitionNet.loadFromUri(MODELS)]);
  })();
  return ready;
}
async function camera() {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('This browser cannot use the camera. Open your link in Safari or Chrome.');
  try { stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: 'user', width: {ideal: 640}, height: {ideal: 480}}, audio: false}); }
  catch (e) { throw new Error(e.name === 'NotAllowedError' ? 'The camera is blocked. Allow the camera for this site in your browser settings, then try again.' : 'No camera was found on this device.'); }
  const v = $('face-video'); v.srcObject = stream; await v.play().catch(() => null);
  for (let i = 0; i < 50 && !v.videoWidth; i++) await sleep(100);
  return v;
}
function stop() { stream?.getTracks().forEach(t => t.stop()); stream = null; }

// one face, clearly seen; several faces or none: ask again
async function scanOnce(v) {
  const opts = new faceapi.TinyFaceDetectorOptions({inputSize: 320, scoreThreshold: 0.5});
  for (let i = 0; i < 40; i++) {
    const all = await faceapi.detectAllFaces(v, opts);
    if (all.length > 1) { say('More than one face is in view. Only you should be in the picture.', 'err'); await sleep(400); continue; }
    if (all.length === 1 && all[0].score >= 0.6) {
      const d = await faceapi.detectSingleFace(v, opts).withFaceLandmarks().withFaceDescriptor();
      if (d) return Array.from(d.descriptor);
    } else say('Looking for your face… face the camera in good light.');
    await sleep(250);
  }
  throw new Error('No face was found. Face the camera in good light, without sunglasses or a mask, and try again.');
}
async function send(path, body) {
  const r = await fetch(base + path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), credentials: 'same-origin'});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : 'The scan could not be checked. Try again.');
  return j;
}
async function run() {
  if (busy) return;
  if (mode === 'enrol' && !$('face-consent')?.checked) return say('Tick the box to agree first.', 'err');
  busy = true; $('face-go').disabled = true;
  try {
    await load();
    const v = await camera();
    const descriptors = [];
    for (let k = 0; k < SCANS; k++) {
      say(SCANS > 1 ? `Scan ${k + 1} of ${SCANS}: hold still and look at the camera…` : 'Scanning… look at the camera.');
      descriptors.push(await scanOnce(v));
      if (k < SCANS - 1) await sleep(500);
    }
    stop();
    say('Checking…');
    if (mode === 'enrol') await send('/face/enrol', {descriptors, consent: true});
    else await send('/face/' + mode, {descriptors});
    say(mode === 'logout' ? 'Logged out. You need your face scan to open your Atlas again.' : 'Done. Opening your Atlas…', 'ok');
    await sleep(700);
    location.replace(base);
  } catch (e) { stop(); say(e.message, 'err'); }
  finally { busy = false; $('face-go').disabled = false; $('face-go').textContent = mode === 'enrol' ? 'Start the face scan again' : 'Scan again'; }
}
$('face-go')?.addEventListener('click', run);
$('face-out')?.addEventListener('click', () => { $('face-panel').hidden = false; $('face-out').disabled = true; $('face-panel').scrollIntoView({behavior: 'smooth'}); run(); });
$('face-forget')?.addEventListener('click', async () => {
  if (!confirm('Delete your face scan? You will be logged out, and the next time you open your Atlas you set up a new face scan.')) return;
  try { await send('/face/forget', {}); location.replace(base); } catch (e) { say(e.message, 'err'); }
});
