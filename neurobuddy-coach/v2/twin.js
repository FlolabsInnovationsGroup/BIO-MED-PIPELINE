/* Digital twin in the 3D Analysis Buddy (owner 2026-12-21 21:11Z: "add it to the 3D model Buddy tab as a side menu that
   will lead to the digital twin", 21:21Z: "a different tab from the regular 3D model with the 3D model ... doing movement").
   Purely additive: this file asks GET /api/v3/twin/status and, when the server answers 404 (ATLAS_TWIN off, the
   default), does nothing at all, so the 3D Analysis Buddy stays exactly as it is.

   With the switch on it adds a side menu to the 3D Analysis Buddy, "3D body" (the existing view, untouched, the
   default) and "Digital twin": the SAME Human Atlas body (BodyParts3D 4.0, CC BY 4.0; viewer look from Human Atlas,
   MIT) moving through one P03 training or P11 competition recording. Owner choice B: a mirror now, prediction later,
   so the prediction box says "not available yet". Body settings: Regular Model (this body, default) and CT scan
   (the athlete's own bones moving is planned, not built: shown, disabled, with the reason).

   Owner 22:30Z: the athlete's video sits beside the body, in step with it (the video is the clock while playing; with
   no video, e.g. a pose file, the tracked pose is drawn instead), and a benchmark table shows how far each measure is
   from a published value or range, with its source (backend/atlas/twin_bench.py); "no single ideal" where research
   has none.

   Nothing is measured here. Segment angles, joint angles, ranges and limits come from the server (backend/atlas/twin.py,
   known-answer tested); v2/twin-rig.js only turns the body's parts to those angles. */
import {
  WebGLRenderer, Scene, PerspectiveCamera, HemisphereLight, DirectionalLight, BufferGeometry, BufferAttribute, Mesh,
  MeshStandardMaterial, MeshBasicMaterial, Vector3, DoubleSide, SRGBColorSpace, ACESFilmicToneMapping, PMREMGenerator,
  CircleGeometry, RingGeometry, CylinderGeometry, Group, OrbitControls, RoomEnvironment, mergeGeometries,
} from './vendor/three-atlas.min.js';
import {SYSTEMS, DEFAULT_VISIBLE} from './vendor/human-atlas-systems.js';
import * as R from './twin-rig.js';

const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const MODEL = '/api/v3/body3d/model/';
const STORE = 'atlas.twin.v1';
const LOOKS = {
  whole: {name: 'Whole body', systems: new Set([...DEFAULT_VISIBLE, 'integumentary'])},
  muscles: {name: 'Muscles and bones', systems: new Set(['muscular', 'skeletal', 'connective'])},
  skeleton: {name: 'Skeleton', systems: new Set(['skeletal', 'connective'])},
};
const T = {rig: null, names: [], seq: [], view: null, loading: null, athlete: null, recs: [], motion: null, offsets: null,
  t: 0, playing: false, speed: 1, look: 'whole', shelf: null};
window.AtlasTwin = T;

async function api(path) {
  const res = await fetch('/api' + path, {cache: 'no-store'});
  const body = await res.json().catch(() => null);
  if (!res.ok) { const d = body?.detail; const e = new Error(typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`); e.status = res.status; throw e; }
  return body;
}
const remember = () => { try { localStorage.setItem(STORE, JSON.stringify({athlete: T.athlete, look: T.look, speed: T.speed})); } catch {} };
const recall = () => { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } };

// ------------------------------------------------------------------ the moving body
const fl = v => v.toFixed(4);             // a number as GLSL wants it
class TwinView {
  constructor(host) {
    this.host = host;
    const r = this.renderer = new WebGLRenderer({antialias: true, powerPreference: 'high-performance'});
    r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    r.setClearColor(0x061224); r.outputColorSpace = SRGBColorSpace; r.toneMapping = ACESFilmicToneMapping; r.toneMappingExposure = 1.12;
    r.domElement.setAttribute('aria-label', 'The athlete\'s digital twin: the reference body moving through the recorded movement. Drag to orbit, scroll to zoom.');
    host.prepend(r.domElement);
    const scene = this.scene = new Scene();
    this.camera = new PerspectiveCamera(34, 1, 0.01, 100);
    this.controls = new OrbitControls(this.camera, r.domElement);
    Object.assign(this.controls, {enableDamping: true, dampingFactor: 0.085, minDistance: 0.3, maxDistance: 20, screenSpacePanning: true});
    const pmrem = new PMREMGenerator(r);
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture; pmrem.dispose();
    scene.add(new HemisphereLight(0xdff6ff, 0x0b1d35, 1.05));
    const key = new DirectionalLight(0xfffaf4, 2.3); key.position.set(-2, 4, 3); scene.add(key);
    const rim = new DirectionalLight(0xe9f0ff, 1.8); rim.position.set(2, 2, -3); scene.add(rim);
    const ground = new Mesh(new CircleGeometry(30, 96), new MeshStandardMaterial({color: 0x081a30, roughness: 1}));
    ground.rotation.x = -Math.PI / 2; ground.position.y = -0.003; scene.add(ground);
    const ring = new Mesh(new RingGeometry(0.9, 0.903, 128), new MeshBasicMaterial({color: 0x2ee6d6, transparent: true, opacity: 0.45, side: DoubleSide}));
    ring.rotation.x = -Math.PI / 2; scene.add(ring);
    new ResizeObserver(() => this.resize()).observe(host);
    this.onScreen = true;
    new IntersectionObserver(es => { this.onScreen = es[es.length - 1].isIntersecting; }).observe(host);
    this.props(); this.meshes = []; this.resize(); this.fit('three-quarter');
  }
  // a plain bar and a plain bench, to show the position only (sizes are not the athlete's)
  props() {
    const steel = new MeshStandardMaterial({color: 0xb8c4d2, metalness: 0.7, roughness: 0.35}), dark = new MeshStandardMaterial({color: 0x24405f, roughness: 0.8});
    const rod = (radius, length, mat) => { const m = new Mesh(new CylinderGeometry(radius, radius, length, 32), mat); m.rotation.z = Math.PI / 2; return m; };
    const box = (w, h, d, y, z) => { const m = new Mesh(new CylinderGeometry(Math.SQRT1_2, Math.SQRT1_2, 1, 4, 1).rotateY(Math.PI / 4).toNonIndexed(), dark); m.geometry.computeVertexNormals(); m.scale.set(w, h, d); m.position.set(0, y, z); return m; };
    this.bar = new Group(); this.bar.add(rod(0.014, 1.5, steel));
    for (const s of [-1, 1]) { const p = rod(0.11, 0.03, dark); p.position.x = s * 0.70; this.bar.add(p); }
    this.bench = new Group(); this.bench.add(box(0.28, 0.07, 1.15, 0, 0));
    this.legs = [-0.45, 0.45].map(z => box(0.24, 1, 0.05, 0, z)); this.bench.add(...this.legs);
    this.bar.visible = this.bench.visible = false; this.scene.add(this.bar, this.bench);
  }
  resize() {
    const w = this.host.clientWidth || 700, h = this.host.clientHeight || 600;
    this.renderer.setSize(w, h, false); this.renderer.domElement.style.width = w + 'px'; this.renderer.domElement.style.height = h + 'px';
    this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
  }
  fit(view, m) {      // the body travels towards +z; "side" and 3/4 look from the side the video was filmed from
    const s = R.cameraSide(m?.facing), prone = m?.placement === 'prone', high = m?.scene?.bar === 'hands' && m.placement === 'ground';
    const dir = view === 'front' ? new Vector3(0, 0.05, 1) : view === 'side' ? new Vector3(s, 0.05, 0) : new Vector3(0.9 * s, 0.18, 0.75).normalize();
    const target = prone ? new Vector3(0, 0.85, 0.3) : new Vector3(0, high ? 1.02 : 0.85, 0);     // room for a bar over the head
    this.controls.target.copy(target);
    this.camera.position.copy(target).addScaledVector(dir, (high ? 4.2 : 3.6) / Math.min(1, this.camera.aspect * 1.2));
    this.controls.update();
  }
  async load(atlas, rig, names, onProgress) {
    const n = names.length;
    this.uRot = {value: new Float32Array(n * 9)}; this.uPiv = {value: new Float32Array(n * 3)}; this.uWld = {value: new Float32Array(n * 3)};
    this.uGrip = {value: 0}; this.uTw = {value: new Float32Array(n)}; this.uEnd = {value: new Float32Array(n * 3)};
    names.forEach((s, i) => { const g = rig.segments[s]; this.uPiv.value.set(g.pivot, i * 3); this.uEnd.value.set(g.twist_end || g.pivot, i * 3); });
    const mats = new Map(SYSTEMS.map(s => [s.id, this.material(s, n, names)]));
    let loaded = 0, cursor = 0;
    const loadChunk = async ci => {
      const chunk = atlas.chunks[ci];
      const res = await fetch(MODEL + `body-${ci}.bin.gz`);
      if (!res.ok) throw new Error(`The 3D body could not be loaded (part ${ci + 1} of ${atlas.chunks.length}).`);
      const buf = await res.arrayBuffer();
      if (buf.byteLength !== chunk.bytes) throw new Error('The 3D body arrived incomplete. Reload to try again.');
      const groups = new Map();
      for (const p of atlas.parts) {
        if (p.chunk !== ci) continue;
        const pos = new Float32Array(buf, p.positions, p.vertexCount * 3);
        const segA = new Uint8Array(p.vertexCount), segB = new Uint8Array(p.vertexCount), segW = new Uint8Array(p.vertexCount);
        const index = new Uint32Array(buf, p.indices, p.indexCount), normals = new Int16Array(buf, p.normals, p.vertexCount * 3);
        R.assignPart(rig, names, p, pos, segA, segB, segW, 0, index);
        const g = new BufferGeometry();
        g.setAttribute('position', new BufferAttribute(pos, 3));
        g.setAttribute('normal', new BufferAttribute(normals, 3, true));
        g.setAttribute('segA', new BufferAttribute(segA, 1)); g.setAttribute('segB', new BufferAttribute(segB, 1));
        g.setAttribute('segW', new BufferAttribute(segW, 1, true));
        g.setIndex(new BufferAttribute(R.keepTriangles(rig, names, index, segA), 1));
        const list = groups.get(p.system) || []; list.push(g); groups.set(p.system, list);
      }
      groups.forEach((gs, system) => {
        const geometry = mergeGeometries(gs, false);
        if (!geometry) throw new Error('Could not assemble the 3D body.');
        const mesh = new Mesh(geometry, mats.get(system) || mats.get('connective'));
        mesh.frustumCulled = false; mesh.userData.system = system; mesh.renderOrder = system === 'integumentary' ? 2 : 1;
        this.scene.add(mesh); this.meshes.push(mesh);
      });
      loaded += 1; onProgress?.(Math.round(loaded / atlas.chunks.length * 100));
    };
    await Promise.all(Array.from({length: 3}, async () => { while (cursor < atlas.chunks.length) await loadChunk(cursor++); }));
  }
  // the Human Atlas look (one material per system, skin see-through), with the segment turn added in the vertex shader:
  // each vertex turns about its segment's pivot and is carried to where the parent chain put that pivot
  material(sys, n, names) {
    const skin = sys.id === 'integumentary';
    const m = new MeshStandardMaterial({color: sys.color, metalness: 0.08, roughness: 0.53, side: DoubleSide,
      transparent: skin, opacity: skin ? 0.12 : 1, depthWrite: !skin});
    m.onBeforeCompile = shader => {
      Object.assign(shader.uniforms, {uRot: this.uRot, uGrip: this.uGrip, uPiv: this.uPiv, uWld: this.uWld, uTw: this.uTw, uEnd: this.uEnd});
      shader.vertexShader = `attribute float segA; attribute float segB; attribute float segW;
uniform mat3 uRot[${n}]; uniform float uGrip; uniform vec3 uPiv[${n}]; uniform vec3 uWld[${n}]; uniform float uTw[${n}]; uniform vec3 uEnd[${n}];
vec3 twRx(vec3 v, float a) { float c = cos(a), s = sin(a); return vec3(v.x, v.y * c - v.z * s, v.y * s + v.z * c); }
bool twArm(int i) { return uGrip > 0.5 && (i == ${names.indexOf('forearm_l')} || i == ${names.indexOf('forearm_r')}); }
// fingers closed round the bar (R.FINGERS): bend at the middle joint, then at the knuckle; the thumb stays as it is
float twBend(vec3 p, float y, float width) { return smoothstep(0.0, width, y - p.y); }
bool twFinger(vec3 p) { return p.y < ${fl(R.FINGERS.knuckle[0])} && !(abs(p.x) > ${fl(R.FINGERS.thumb[0])} && p.y > ${fl(R.FINGERS.thumb[1])}); }
vec3 twFist(vec3 p) {
  if (!twFinger(p)) return p;
  vec3 a = vec3(0.0, ${R.FINGERS.middle.slice(0, 2).map(fl).join(', ')}), b = vec3(0.0, ${R.FINGERS.knuckle.slice(0, 2).map(fl).join(', ')});
  vec3 q = twRx(p - a, ${fl(R.FINGERS.middle[2])} * twBend(p, a.y, 0.012)) + a;
  return twRx(q - b, ${fl(R.FINGERS.knuckle[2])} * twBend(p, b.y, 0.015)) + b;
}
vec3 twFistN(vec3 v, vec3 p) {
  if (!twFinger(p)) return v;
  return twRx(v, ${fl(R.FINGERS.middle[2])} * twBend(p, ${fl(R.FINGERS.middle[0])}, 0.012) + ${fl(R.FINGERS.knuckle[2])} * twBend(p, ${fl(R.FINGERS.knuckle[0])}, 0.015));
}
// the hand's turn (R.twist): v is a point (minus the pivot) or a normal, p the point it belongs to
vec3 twHand(vec3 v, vec3 p, int i) {
  if (uTw[i] == 0.0) return v;
  vec3 d = uEnd[i] - uPiv[i]; float L = length(d); vec3 k = d / L;
  float a = uTw[i] * clamp(dot(p - uPiv[i], k) / L, 0.0, 1.0), c = cos(a), s = sin(a);
  return v * c + cross(k, v) * s + k * dot(k, v) * (1.0 - c);
}
` + shader.vertexShader;
      shader.vertexShader = shader.vertexShader.replace('#include <beginnormal_vertex>', `#include <beginnormal_vertex>
int twA = int(segA + 0.5); int twB = int(segB + 0.5);
vec3 twP = twArm(twA) ? twFist(position) : position;
if (twArm(twA)) objectNormal = twFistN(objectNormal, position);
objectNormal = normalize(mix(uRot[twB] * twHand(objectNormal, twP, twB), uRot[twA] * twHand(objectNormal, twP, twA), segW));`);
      shader.vertexShader = shader.vertexShader.replace('#include <begin_vertex>', `#include <begin_vertex>
transformed = mix(uRot[twB] * twHand(twP - uPiv[twB], twP, twB) + uWld[twB], uRot[twA] * twHand(twP - uPiv[twA], twP, twA) + uWld[twA], segW);`);
    };
    return m;
  }
  show(systems) { for (const m of this.meshes) m.visible = systems.has(m.userData.system); }
  // how the hands are turned: along the bar when there is one, else the server's assumption for this exercise
  hands(rig, names, P, hands, held) {
    const turns = {};
    names.forEach((s, i) => {
      const g = rig.segments[s];
      turns[s] = this.uTw.value[i] = held && g.twist_end ? R.gripAngle(g, P[s].R, hands?.grip !== 'underhand') : R.twistAngle(g, hands?.pronation_deg);
    });
    this.uGrip.value = held ? 1 : 0;
    return turns;
  }
  gear(rig, P, turns, scene, lift) {
    this.bar.visible = !!scene?.bar;
    if (scene?.bar === 'hands') { const [, y, z] = R.barCentre(rig, P, turns); this.bar.position.set(0, y + lift, z); }
    if (scene?.bar === 'back') { const [, y, z] = R.place(rig, 'torso', P, R.ON_BACK); this.bar.position.set(0, y + lift, z); }
    this.bench.visible = !!scene?.bench;
    if (scene?.bench) {
      const [, y, z] = R.place(rig, 'torso', P, R.LYING), top = y + lift;
      this.bench.position.set(0, top - 0.035, z);
      for (const l of this.legs) { const h = Math.max(0.05, top - 0.07); l.scale.y = h; l.position.y = -0.035 - h / 2; }
    }
  }
  set(P, names, lift) {
    names.forEach((s, i) => { this.uRot.value.set(P[s].R, i * 9); this.uWld.value.set([P[s].world[0], P[s].world[1] + lift, P[s].world[2]], i * 3); });
  }
  render() { this.controls.update(); this.renderer.render(this.scene, this.camera); }
}

// ------------------------------------------------------------------ page: side menu + twin view
function injectShell() {
  const view = $('view-body'); if (!view || $('tw-menu')) return;
  const menu = document.createElement('nav');
  menu.id = 'tw-menu'; menu.className = 'tw-menu'; menu.setAttribute('aria-label', '3D Analysis Buddy sections');
  menu.innerHTML = `<div class="eyebrow">3D ANALYSIS BUDDY</div>
    <button type="button" class="tw-tab active" data-tw="body" aria-pressed="true"><span>🧍</span><span><strong>3D body</strong><small>Every pipeline's results on the body</small></span></button>
    <button type="button" class="tw-tab" data-tw="twin" aria-pressed="false"><span>🏃</span><span><strong>Digital twin</strong><small>The body moving as recorded (P03 training, P11 competition)</small></span></button>`;
  view.querySelector('.page-header')?.after(menu);
  const main = document.createElement('section');
  main.id = 'tw-main'; main.className = 'tw-main'; main.setAttribute('aria-label', 'Digital twin');
  main.innerHTML = `<div class="tw-grid">
    <aside class="panel tw-list">
      <label class="eyebrow" for="tw-athlete">ATHLETE</label>
      <select id="tw-athlete" class="tw-select"></select>
      <div class="eyebrow tw-gap">RECORDINGS WITH MOVEMENT</div>
      <p class="helper tw-tight">P03 training form (running, lifting, cycling, swimming) and P11 competition videos or pose files, oldest first.</p>
      <div id="tw-recs" class="tw-recs"></div>
    </aside>
    <section class="panel tw-centre">
      <div class="tw-head"><div><h2 id="tw-title">Digital twin</h2><p class="helper tw-tight" id="tw-sub">Pick a recording to replay it on the body.</p></div><span class="tw-synth" id="tw-synth" hidden>SYNTHETIC</span></div>
      <div class="tw-pair">
        <div class="tw-video" id="tw-video" aria-label="The athlete's video, kept in step with the body">
          <video id="tw-vid" muted playsinline preload="auto" hidden></video>
          <canvas id="tw-pose" aria-hidden="true"></canvas>
          <p class="tw-vnote" id="tw-vnote">The athlete's video appears here, in step with the body.</p>
        </div>
        <div class="tw-stage" id="tw-stage"><p class="tw-msg" id="tw-msg">The body loads when the digital twin is opened.</p></div>
      </div>
      <p class="helper tw-tight tw-est" id="tw-est" aria-live="off" hidden></p>
      <div class="tw-transport">
        <button type="button" class="secondary-button small-btn" id="tw-play" disabled>▶ Play</button>
        <input type="range" id="tw-scrub" min="0" max="1" step="0.001" value="0" disabled aria-label="Time in the recording">
        <strong id="tw-time">0.00 s</strong>
        <label class="tw-speed">Speed <select id="tw-speed"><option value="0.25">¼×</option><option value="0.5">½×</option><option value="1">1×</option></select></label>
        <span class="tw-views" role="group" aria-label="Camera"><button type="button" class="secondary-button small-btn" data-twview="side">Side</button><button type="button" class="secondary-button small-btn" data-twview="front">Front</button><button type="button" class="secondary-button small-btn" data-twview="three-quarter">¾</button></span>
      </div>
      <section class="tw-bench" aria-labelledby="tw-bench-h"><div class="eyebrow" id="tw-bench-h">BENCHMARKS: HOW FAR FROM THE PUBLISHED VALUES</div>
        <div id="tw-bench"><p class="helper tw-tight">Shown when a recording is opened.</p></div></section>
      <p class="helper tw-attrib">Body: Human Atlas (BodyParts3D 4.0, CC BY 4.0, DBCLS; viewer look from Human Atlas, MIT), the same body as the 3D body view. The body is cut into 12 moving segments; bones move whole, soft tissue bends at the joints.</p>
    </section>
    <aside class="panel tw-side">
      <div><div class="eyebrow">BODY SETTING</div>
        <div class="tw-settings" role="radiogroup" aria-label="Body setting">
          <label><input type="radio" name="tw-setting" value="regular" checked> <span><strong>Regular Model</strong><small id="tw-regular-note">The 3D Analysis Buddy body.</small></span></label>
          <label class="tw-off"><input type="radio" name="tw-setting" value="ct" disabled> <span><strong>CT scan</strong><small id="tw-ct-note">The athlete's own bones, from their CT scan.</small></span></label>
        </div></div>
      <div><div class="eyebrow">LOOK</div><div class="tw-looks" role="group" aria-label="What to show">${Object.entries(LOOKS).map(([k, l]) => `<button type="button" class="secondary-button small-btn" data-twlook="${k}">${esc(l.name)}</button>`).join('')}</div></div>
      <div><div class="eyebrow">JOINT ANGLES (DEGREES, SIDE VIEW)</div><div id="tw-joints"><p class="helper tw-tight">Shown when a recording plays.</p></div></div>
      <div class="tw-predict"><div class="eyebrow">PREDICTION</div><p id="tw-predict">Not available yet.</p></div>
      <div><div class="eyebrow">WHAT THIS CAN AND CANNOT SHOW</div><ul class="tw-limits" id="tw-limits"></ul></div>
    </aside></div>`;
  $('bd-main').after(main);
  view.classList.add('tw-on');
  menu.addEventListener('click', e => { const b = e.target.closest('[data-tw]'); if (b) go(b.dataset.tw); });
  $('tw-athlete').addEventListener('change', e => safe(() => openAthlete(e.target.value)));
  $('tw-recs').addEventListener('click', e => { const b = e.target.closest('[data-shelf]'); if (b && !b.disabled) safe(() => openRecording(b.dataset.shelf)); });
  $('tw-play').addEventListener('click', () => setPlaying(!T.playing));
  $('tw-scrub').addEventListener('input', e => { setPlaying(false); T.t = Number(e.target.value); seekVideo(); draw(); });
  $('tw-speed').addEventListener('change', e => { T.speed = Number(e.target.value) || 1; $('tw-vid').playbackRate = T.speed; remember(); });
  $('tw-vid').addEventListener('loadedmetadata', () => { seekVideo(); T.shownFrame = -1; draw(); });
  $('tw-vid').addEventListener('seeked', () => { T.shownFrame = -1; draw(); });
  new ResizeObserver(() => { T.shownFrame = -1; draw(); }).observe($('tw-video'));
  main.addEventListener('click', e => {
    const v = e.target.closest('[data-twview]'); if (v && T.view) T.view.fit(v.dataset.twview, T.motion);
    const l = e.target.closest('[data-twlook]'); if (l) setLook(l.dataset.twlook);
  });
}
function go(which) {
  const view = $('view-body');
  view.classList.toggle('tw-twin', which === 'twin');
  document.querySelectorAll('#tw-menu [data-tw]').forEach(b => { const on = b.dataset.tw === which; b.classList.toggle('active', on); b.setAttribute('aria-pressed', on); });
  if (which !== 'twin') { setPlaying(false); return; }
  safe(openTwin);
}
function notify(msg) { const el = $('tw-msg'); if (el) { el.hidden = false; el.textContent = msg; } }
async function safe(fn) { try { await fn(); } catch (e) { notify(e.message); console.error(e); } }

async function openTwin() {
  const dir = await api('/v3/directory');
  const athletes = (dir.teams || []).flatMap(t => (t.athletes || []).map(a => ({...a, team: t.name})));
  const sel = $('tw-athlete');
  sel.innerHTML = athletes.length ? athletes.map(a => `<option value="${esc(a.id)}">${esc(a.name)} · ${esc(a.team)}</option>`).join('')
    : '<option value="">No athletes yet</option>';
  if (!athletes.length) { $('tw-recs').innerHTML = '<p class="helper">Add a team and an athlete in Input, then a P03 or P11 recording with a video or pose file.</p>'; return; }
  const want = window.AtlasBody3D?.state?.athlete || T.athlete || recall().athlete;
  const id = athletes.some(a => a.id === want) ? want : athletes[0].id;
  sel.value = id;
  ensureBody().catch(e => notify(/webgl/i.test(e.message) || !window.WebGLRenderingContext ? 'WebGL is off in this browser, so the body cannot be drawn.' : e.message));
  if (id !== T.athlete || !T.recs.length) await openAthlete(id);
}

async function openAthlete(id) {
  setPlaying(false);
  T.athlete = id; remember();
  const data = await api(`/v3/twin/athletes/${encodeURIComponent(id)}`);
  if (id !== T.athlete) return;
  T.recs = data.recordings || [];
  $('tw-regular-note').textContent = data.settings.regular.note;
  $('tw-ct-note').textContent = data.settings.ct_scan.note;
  $('tw-predict').textContent = data.prediction.note;
  $('tw-recs').innerHTML = T.recs.length ? T.recs.map(r => `<button type="button" class="tw-rec${r.shelf_id === T.shelf ? ' active' : ''}" data-shelf="${esc(r.shelf_id)}" ${r.ready ? '' : 'disabled'}>
      <strong>${esc(r.sport_label)} · ${esc(r.pipeline_id === 'P11' ? 'competition' : 'training')}</strong>
      <small>${esc(r.date || 'no date')} · ${esc(r.role)} · ${esc(r.protocol || '')}</small>
      <small>${esc(r.label || '')}${r.synthetic ? ' · <b class="tw-synth-small">SYNTHETIC</b>' : ''}</small>
      ${r.ready ? '' : `<small class="tw-why">${esc(r.why)}</small>`}</button>`).join('')
    : '<p class="helper">No P03 training-form or P11 competition recordings for this athlete yet. Add a side-view video or a pose file in Input.</p>';
}

function ensureBody() {
  T.loading = T.loading || loadBody().catch(e => { T.loading = null; throw e; });
  return T.loading;
}
async function loadBody() {
  const msg = $('tw-msg');
  T.rig = await api('/v3/twin/rig');
  T.names = Object.keys(T.rig.segments); T.seq = R.order(T.rig);
  for (let i = 0; i < 400; i++) {
    const s = await api('/v3/body3d/model');
    if (s.ready) break;
    if (s.error) throw new Error(s.error);
    msg.textContent = `Preparing the 3D body (one-time ${s.download_mb} MB download of the anatomy model, ${s.progress}% so far)…`;
    await new Promise(r => setTimeout(r, 2500));
  }
  const atlas = await api('/v3/body3d/model/atlas.json');
  T.view = new TwinView($('tw-stage'));
  await T.view.load(atlas, T.rig, T.names, pct => { msg.textContent = `Loading the 3D body… ${pct}%`; });
  msg.hidden = true;
  setLook(recall().look || T.look);
  T.speed = Number(recall().speed) || 1; $('tw-speed').value = String(T.speed);
  draw();
  let last = performance.now();
  const loop = now => {
    requestAnimationFrame(loop);
    const dt = Math.min(0.1, (now - last) / 1000); last = now;
    if (!T.view.onScreen || !$('view-body').classList.contains('tw-twin')) return;
    if (T.playing && T.motion) {
      const end = T.motion.frames.t.at(-1) || 0, vt = videoClock();
      if (vt !== null && !$('tw-vid').paused) T.t = vt; else T.t += dt * T.speed;
      if (T.t > end || T.t < 0) { T.t = 0; seekVideo(); }
      draw();
    }
    T.view.render();
  };
  requestAnimationFrame(loop);
}

function setLook(k) {
  T.look = LOOKS[k] ? k : 'whole'; remember();
  document.querySelectorAll('[data-twlook]').forEach(b => b.classList.toggle('active', b.dataset.twlook === T.look));
  T.view?.show(LOOKS[T.look].systems);
}
function setPlaying(on) {
  T.playing = !!on && !!T.motion;
  const b = $('tw-play'); if (b) b.textContent = T.playing ? '⏸ Pause' : '▶ Play';
  const vid = $('tw-vid');
  if (vid && T.useVideo) {
    if (T.playing) { seekVideo(); vid.playbackRate = T.speed; vid.play().catch(() => {}); } else vid.pause();
  }
}

async function openRecording(shelfId) {
  setPlaying(false);
  T.shelf = shelfId;
  document.querySelectorAll('.tw-rec').forEach(b => b.classList.toggle('active', b.dataset.shelf === shelfId));
  const m = await api(`/v3/twin/shelves/${encodeURIComponent(shelfId)}/motion`);
  if (T.shelf !== shelfId) return;
  await ensureBody();
  T.motion = m; T.t = 0;
  T.offsets = R.rootOffsets(T.rig, T.seq, m);
  const end = m.frames.t.at(-1) || 0;
  $('tw-scrub').max = String(end); $('tw-scrub').value = '0'; $('tw-scrub').disabled = $('tw-play').disabled = m.n_frames < 2;
  $('tw-title').textContent = `${m.sport_label} · ${m.pipeline_id === 'P11' ? 'competition' : 'training'} · ${m.date || ''}`;
  $('tw-sub').textContent = `${m.label || ''} · ${m.n_frames} frames, ${end.toFixed(1)} s (resampled to ${m.fps} per second from ${m.source_fps}) · athlete faces ${m.facing} in the video`;
  $('tw-synth').hidden = !m.synthetic;
  $('tw-limits').innerHTML = m.limits.map(x => `<li>${esc(x)}</li>`).join('');
  T.view.fit('three-quarter', m);
  showBench(m.benchmarks);
  setupVideo(m);
  T.shownFrame = -1; draw(); setPlaying(true);
}

// ------------------------------------------------------------------ the athlete's video (or the tracked pose) beside the body
const BONES = [['left_shoulder', 'right_shoulder'], ['left_hip', 'right_hip'], ['left_shoulder', 'left_hip'], ['right_shoulder', 'right_hip'],
  ...['left', 'right'].flatMap(s => [[`${s}_shoulder`, `${s}_elbow`], [`${s}_elbow`, `${s}_wrist`], [`${s}_hip`, `${s}_knee`],
    [`${s}_knee`, `${s}_ankle`], [`${s}_ankle`, `${s}_heel`], [`${s}_heel`, `${s}_foot_index`], [`${s}_ankle`, `${s}_foot_index`]]),
  ['left_ear', 'right_ear'], ['nose', 'left_ear'], ['nose', 'right_ear']];
function setupVideo(m) {
  const vid = $('tw-vid'), v = m.video || {};
  T.useVideo = !!v.available;
  $('tw-vnote').textContent = v.note || '';
  $('tw-vnote').hidden = !v.note;
  vid.hidden = !T.useVideo;
  if (T.useVideo) {
    if (vid.dataset.src !== v.url) { vid.src = v.url; vid.dataset.src = v.url; }
    vid.playbackRate = T.speed;
  } else { vid.removeAttribute('src'); vid.dataset.src = ''; vid.load(); }
  // with no video, fit the drawing to the whole clip's pose
  const xs = [], ys = [];
  for (const pts of Object.values(m.frames.points)) for (const p of pts) if (p) { xs.push(p[0]); ys.push(p[1]); }
  T.poseBox = xs.length ? [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] : null;
}
function videoClock() {                       // while playing with a video, the video is the clock
  const vid = $('tw-vid'), m = T.motion; if (!T.useVideo || !m || vid.readyState < 2) return null;
  return vid.currentTime - m.video_t0;
}
function seekVideo() {
  const vid = $('tw-vid'), m = T.motion; if (!T.useVideo || !m || vid.readyState < 1) return;
  const want = m.video_t0 + T.t;
  if (Math.abs(vid.currentTime - want) > 0.04) vid.currentTime = want;
}
function drawPose(k) {
  const c = $('tw-pose'), host = $('tw-video'), m = T.motion; if (!c || !m) return;
  const W = host.clientWidth, H = host.clientHeight, dpr = Math.min(window.devicePixelRatio || 1, 2);
  if (c.width !== W * dpr || c.height !== H * dpr) { c.width = W * dpr; c.height = H * dpr; c.style.width = W + 'px'; c.style.height = H + 'px'; }
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  const P = m.frames.points; let map;
  const vid = $('tw-vid');
  if (T.useVideo && m.video?.overlay && vid.videoWidth) {           // over the video: its contained box, in track pixels
    const s = Math.min(W / vid.videoWidth, H / vid.videoHeight), vw = vid.videoWidth * s, vh = vid.videoHeight * s;
    const k2 = vw / (m.coords.width || vid.videoWidth);
    map = p => [(W - vw) / 2 + p[0] * k2, (H - vh) / 2 + p[1] * k2];
  } else if (!T.useVideo && T.poseBox) {                              // on its own: fitted to the clip
    const [x0, y0, x1, y1] = T.poseBox, s = Math.min((W - 40) / Math.max(1, x1 - x0), (H - 40) / Math.max(1, y1 - y0));
    map = p => [W / 2 + (p[0] - (x0 + x1) / 2) * s, H / 2 + (p[1] - (y0 + y1) / 2) * s];
  } else return;
  g.lineWidth = 3; g.lineCap = 'round';
  for (const [a, b] of BONES) {
    const pa = P[a]?.[k], pb = P[b]?.[k]; if (!pa || !pb) continue;
    g.strokeStyle = a.startsWith('left') || b.startsWith('left') ? '#45dac5' : a.startsWith('right') || b.startsWith('right') ? '#ffb86b' : '#e8ecf5';
    const [x1, y1] = map(pa), [x2, y2] = map(pb); g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke();
  }
  g.fillStyle = '#ffffff';
  for (const pts of Object.values(P)) { const p = pts[k]; if (!p) continue; const [x, y] = map(p); g.beginPath(); g.arc(x, y, 3, 0, 7); g.fill(); }
}

// ------------------------------------------------------------------ benchmarks (numbers and sources from the server)
const fmt = v => v === null || v === undefined ? '–' : Number(v.toFixed(1)).toString();
function showBench(b) {
  if (!b || !b.rows?.length) { $('tw-bench').innerHTML = `<p class="helper tw-tight">${esc(b?.note || 'No benchmark for this recording.')}</p>`; return; }
  const anyRef = b.rows.some(r => r.reference);
  const src = Object.entries(b.sources || {});
  $('tw-bench').innerHTML = `<p class="helper tw-tight">${esc(b.note)}</p>
    <div class="table-scroll"><table class="img-table tw-table tw-bench-table"><thead><tr><th>Measure</th><th>This clip</th><th>Benchmark</th><th>How far</th>${anyRef ? '<th>Coach\'s reference footage</th>' : ''}</tr></thead><tbody>${
    b.rows.map(r => {
      const pos = !r.compared ? 'tw-na' : r.distance.value === 0 || (r.distance.z !== null && Math.abs(r.distance.z) <= 1) || (r.benchmark.kind === 'at_least' && r.distance.value >= 0) ? 'tw-in' : 'tw-out';
      const ref = r.reference ? `${fmt(r.reference.mean)}${r.reference.sd !== null ? ' ± ' + fmt(r.reference.sd) : ''} (${r.reference.n} clip${r.reference.n > 1 ? 's' : ''})<small>${esc(r.reference.text)}${r.reference.z !== null ? `, z ${r.reference.z > 0 ? '+' : ''}${fmt(r.reference.z)}` : ''}</small>` : '–';
      return `<tr><td>${esc(r.label)}<small>${esc(r.says)}${r.sources.length ? ' (' + r.sources.map(x => esc(b.sources?.[x]?.short || x)).join(', ') + ')' : ''}</small></td>
        <td>${r.value === null ? '<span class="tw-na">not measured</span>' : `${fmt(r.value)} ${esc(r.unit)}`}</td>
        <td>${esc(r.benchmark.text)}${r.benchmark.group ? `<small>${esc(r.benchmark.group)}</small>` : ''}</td>
        <td class="${pos}">${esc(r.distance.text)}</td>${anyRef ? `<td>${ref}</td>` : ''}</tr>`;
    }).join('')}</tbody></table></div>
    ${src.length ? `<details class="tw-sources"><summary>Sources (${src.length})</summary><ol>${src.map(([k, x]) => `<li><strong>${esc(x.short)}</strong>: ${esc(x.cite)}${x.url ? ` <a href="${esc(x.url)}" target="_blank" rel="noopener">link</a>` : ''}</li>`).join('')}</ol></details>` : ''}`;
}

function draw() {
  if (!T.view || !T.rig) return;
  const m = T.motion;
  if (!m) { T.view.set(R.pose(T.rig, T.seq, {}), T.names, 0); return; }
  const f = m.frames, [i, u] = R.frameAt(T.t, f.t);
  const P = R.pose(T.rig, T.seq, R.lerpAngles(f, i, u), R.lerpArms(f, i, u));
  const j = Math.min(i + 1, f.t.length - 1), lift = T.offsets[i] + (T.offsets[j] - T.offsets[i]) * u;
  const turns = T.view.hands(T.rig, T.names, P, m.hands, !!m.scene?.bar);
  T.view.set(P, T.names, lift);
  T.view.gear(T.rig, P, turns, m.scene, lift);
  $('tw-scrub').value = String(T.t); $('tw-time').textContent = `${T.t.toFixed(2)} s`;
  const k = u < 0.5 ? i : j;
  if (k === T.shownFrame && m === T.shownMotion) return;      // the table and pose change only when the frame does
  T.shownFrame = k; T.shownMotion = m;
  drawPose(k);
  const guess = Object.entries(f.estimated || {}).filter(([, v]) => v[k]).map(([name]) => name);
  $('tw-est').hidden = !f.estimated;
  $('tw-est').innerHTML = guess.length ? `<b>Estimated, not measured, at this moment:</b> ${esc(guess.join(', '))}.` : 'Both arms and both legs are followed by the camera at this moment.';
  $('tw-joints').innerHTML = `<table class="img-table tw-table"><thead><tr><th>Joint</th><th>Now</th><th>Range in clip</th></tr></thead><tbody>${
    Object.entries(m.joint_ranges).map(([key, r]) => {
      const v = f.joints[key][k];
      const now = r.side_on ? '<span class="tw-na">cannot be measured from the side</span>' : r.coverage === 0 ? '<span class="tw-na">not tracked</span>' : v === null ? '<span class="tw-na">lost this frame</span>' : v.toFixed(0);
      const range = r.min === null ? '–' : `${r.min.toFixed(0)} to ${r.max.toFixed(0)}`;
      return `<tr><td>${esc(r.label)}${r.assumed ? ' <small>(assumed, not measured)</small>' : ''}</td><td>${now}</td><td>${range}</td></tr>`;
    }).join('')}</tbody></table>`;
}

// ------------------------------------------------------------------ switch check: nothing happens unless the server says on
api('/v3/twin/status').then(s => {
  if (!s?.enabled) return;
  const start = () => { injectShell(); document.documentElement.classList.add('twin-on'); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
}).catch(() => {});
