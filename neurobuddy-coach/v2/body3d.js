/* 3D Body tab (#body, owner 2026-12-14): each athlete's own copy of the body, inside a team -> athlete folder tree, with
   every pipeline's results drawn on the tissues and organs they measure, read through one statistical layer at a time,
   session by session, and the athlete's EEG played through the recording on the brain.

   The body is the same model Biomedical Buddy shows: Human Atlas (github.com/ashemag/human-atlas, MIT License,
   Copyright (c) 2026 ashemag; full text v2/vendor/HUMAN_ATLAS_LICENSE), built from BodyParts3D 4.0 (CC BY 4.0, DBCLS).
   The BodyView class below is a plain-JavaScript port of Human Atlas's app/scene.tsx (lighting, environment, platform,
   per-system materials, per-part state texture, picking), with the colours of Biomedical Buddy's dark theme and a
   per-part results colour added. Nothing is calculated here: which tissue a result lights, its z, change, trend,
   symmetry, coverage, the cross-pipeline links and the EEG windows all come from the server
   (backend/atlas/body_map.py, human_atlas.py, brain_timeline.py). */
import {
  WebGLRenderer, Scene, PerspectiveCamera, Color, HemisphereLight, DirectionalLight, BufferGeometry, BufferAttribute,
  Mesh, MeshStandardMaterial, MeshBasicMaterial, Box3, Vector3, Vector2, Raycaster, DoubleSide, SRGBColorSpace,
  ACESFilmicToneMapping, PMREMGenerator, CircleGeometry, CylinderGeometry, RingGeometry, DataTexture, FloatType,
  RGBAFormat, OrbitControls, RoomEnvironment, mergeGeometries,
} from './vendor/three-atlas.min.js';
import {SYSTEMS, DEFAULT_VISIBLE, explanation} from './vendor/human-atlas-systems.js';

const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const num = v => v === null || v === undefined || Number.isNaN(v) ? '–' : (typeof v === 'number' ? Number(v.toPrecision(4)).toString() : String(v));
const round = v => v === null || v === undefined ? v : Math.round(v * 100) / 100;
const STORE = 'atlas.body3d.v2';   // v2 (owner 04:48Z): start everyone on the full solid body, muscles shown
const SVGNS = 'http://www.w3.org/2000/svg';
const MODEL = '/api/v3/body3d/model/';

// ------------------------------------------------------------------ colours (one scale for every layer: blue below, red above)
const LOW = new Color(0x2140f0), HIGH = new Color(0xe5322b), MID = new Color(0xe9e5dd);
const TEAL = 0x2fbfa8, AMBER = 0xe0a84c, PALE_AMBER = 0xf0cd85, GREY = 0x8d96a6;
function diverge(v, sat) {                              // 0 = pale, |v| >= sat = full blue (below) or red (above)
  if (v === null || v === undefined || !Number.isFinite(v)) return new Color(GREY);
  const t = Math.min(1, Math.abs(v) / sat);
  return new Color().lerpColors(MID, v < 0 ? LOW : HIGH, 0.15 + 0.85 * t);
}
const hex = c => '#' + new Color(c).getHexString();
const NO_DATA = 'No result (the tissue keeps its own colour)';

const LAYERS = {
  z: {name: 'Personal range (z)', legend: [['#2140f0', 'Below, at or beyond −3 SD (flagged, glows)'], ['#a9b4ee', 'Below, inside the range'],
      ['#e9e5dd', 'At the baseline'], ['#f0a9a5', 'Above, inside the range'], ['#e5322b', 'Above, at or beyond +3 SD (flagged, glows)'],
      [hex(AMBER), 'Measured, no baseline comparison'], ['#a85b50', NO_DATA]],
    note: 'Each tissue takes the result furthest from the athlete\'s own baselines (the pipeline\'s own z and ±3 SD flag).'},
  flags: {name: 'Flags only', legend: [['#2140f0', 'Below the personal range (≤ −3 SD)'], ['#e5322b', 'Above the personal range (≥ +3 SD)'], ['#a85b50', 'Not flagged']],
    note: 'Only results at or beyond the pipeline\'s ±3 SD flag light up. A flag may be related to training, recovery, illness or measurement conditions; it is not a diagnosis.'},
  change: {name: 'Change since last', legend: [['#2140f0', 'Fell by 3 or more baseline SDs'], ['#e9e5dd', 'No change'], ['#e5322b', 'Rose by 3 or more baseline SDs'], [hex(GREY), 'Only one test session so far']],
    note: 'z of this session minus z of the previous one: the change in units of the athlete\'s baseline SD.'},
  trend: {name: 'Trend', legend: [['#e5322b', 'Rising across sessions (strong at ≥ 1 SD a month)'], ['#2140f0', 'Falling across sessions'], [hex(TEAL), 'Steady (no clear trend)'], [hex(GREY), 'Fewer than 5 test sessions']],
    note: 'Kendall\'s tau of the value against the date over every test session up to this date (p < 0.05). Shading = OLS slope in baseline SDs per 30 days.'},
  asym: {name: 'Left / right', legend: [['#2140f0', 'This side below its own range'], ['#e5322b', 'This side above its own range'], ['#a85b50', 'No left/right measure']],
    note: 'Measures taken on both sides (EMG, Nordic, hop and Y-balance tests). Each side is coloured by its own z; the panel gives the symmetry index 100·(L−R)/mean.'},
  coverage: {name: 'Coverage & quality', legend: [[hex(TEAL), '2 or more baselines behind every result'], [hex(AMBER), 'Fewer than 2 baselines, or a limited-quality session'], [hex(PALE_AMBER), 'Recordings without a baseline comparison yet'], ['#a85b50', NO_DATA]],
    note: 'How much the colours on the other layers can be trusted: the baselines behind each tissue and the quality of its sessions.'},
  organs: {name: 'Organs from blood markers', legend: [['#2140f0', 'A linked blood marker at or beyond −3 SD (glows)'], ['#a9b4ee', 'Below, inside the range'],
      ['#e9e5dd', 'At the baseline'], ['#f0a9a5', 'Above, inside the range'], ['#e5322b', 'A linked blood marker at or beyond +3 SD (glows)'], ['#a85b50', 'No blood marker linked']],
    note: 'Blood markers are measured in the blood. Here each one colours the organs that make, store, clear or control it (for example CRP: the liver; ferritin: liver, spleen and marrow; cortisol: adrenals, hypothalamus and pituitary), by the marker furthest from the athlete\'s own baselines. A change may be related to that organ, but also to training, hydration, diet, illness or the lab: it is not a diagnosis.'},
};
// strip off the outer layers (owner 2026-12-14 03:59Z): these systems are hidden even where they carry a result
const PEELS = {
  full: {name: 'Full body', off: []},
  skin: {name: 'Skin off', off: ['integumentary']},
  muscles: {name: 'Muscles off', off: ['integumentary', 'muscular']},
  organs: {name: 'Organs only', off: ['integumentary', 'muscular', 'skeletal', 'connective']},
};
const PRESETS = {
  all: {name: 'Everything', systems: DEFAULT_VISIBLE},
  organs: {name: 'Organs and brain', systems: ['nervous', 'cardiac', 'respiratory', 'digestive', 'urinary', 'endocrine', 'lymphatic', 'sensory', 'reproductive', 'skeletal']},
  muscles: {name: 'Muscles', systems: ['muscular', 'skeletal', 'connective']},
  bones: {name: 'Skeleton', systems: ['skeletal', 'connective']},
};

// ------------------------------------------------------------------ 3D view (port of Human Atlas app/scene.tsx, MIT)
const pow2 = n => 2 ** Math.ceil(Math.log2(Math.max(1, n)));
class BodyView {
  constructor(host, overlay, onPick, onMove) {
    this.host = host; this.overlay = overlay; this.onPick = onPick; this.onMove = onMove;
    const r = this.renderer = new WebGLRenderer({antialias: true, alpha: false, powerPreference: 'high-performance', preserveDrawingBuffer: true});
    r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    r.setClearColor('#061224');                    // Biomedical Buddy's dark theme (Human Atlas: #f2f3f3)
    r.outputColorSpace = SRGBColorSpace; r.toneMapping = ACESFilmicToneMapping; r.toneMappingExposure = 1.12;
    r.domElement.setAttribute('aria-label', 'Interactive body of the athlete. Drag to orbit, scroll to zoom, click a tissue or organ to see what the recordings show there.');
    host.insertBefore(r.domElement, overlay);
    const scene = this.scene = new Scene();
    const cam = this.camera = new PerspectiveCamera(34, 1, 0.005, 100);
    this.controls = new OrbitControls(cam, r.domElement);
    Object.assign(this.controls, {enableDamping: true, dampingFactor: 0.085, minDistance: 0.07, maxDistance: 40, maxPolarAngle: Math.PI * 0.96, screenSpacePanning: true});
    this.controls.addEventListener('change', () => { this.dirty = true; this.onMove?.(); });
    const pmrem = new PMREMGenerator(r), room = new RoomEnvironment();
    scene.environment = pmrem.fromScene(room, 0.04).texture; pmrem.dispose();
    scene.add(new HemisphereLight(0xdff6ff, 0x0b1d35, 1.05));
    const key = new DirectionalLight(0xfffaf4, 2.3); key.position.set(-2, 4, 3); scene.add(key);
    const rim = new DirectionalLight(0xe9f0ff, 1.8); rim.position.set(2, 2, -3); scene.add(rim);
    const ground = new Mesh(new CircleGeometry(30, 96), new MeshStandardMaterial({color: 0x081a30, roughness: 1}));
    ground.rotation.x = -Math.PI / 2; ground.position.y = -0.019; scene.add(ground);
    const platform = new Mesh(new CylinderGeometry(0.68, 0.7, 0.028, 100), new MeshStandardMaterial({color: 0x0e2744, metalness: 0.3, roughness: 0.55}));
    platform.position.y = -0.016; scene.add(platform);
    for (const [a, b, colour, opacity] of [[0.63, 0.632, 0x2ee6d6, 0.55], [0.55, 0.551, 0x5ee7ff, 0.22]]) {
      const ring = new Mesh(new RingGeometry(a, b, 128), new MeshBasicMaterial({color: colour, transparent: true, opacity, side: DoubleSide}));
      ring.rotation.x = -Math.PI / 2; ring.position.y = 0.001; scene.add(ring);
    }
    this.pulse = {value: 0.5};
    this.ray = new Raycaster(); this.ptr = new Vector2(); this.down = null; this.dirty = true;
    const el = r.domElement;
    el.addEventListener('pointerdown', e => { this.down = [e.clientX, e.clientY]; });
    el.addEventListener('pointerup', e => { if (this.down && Math.hypot(e.clientX - this.down[0], e.clientY - this.down[1]) <= 5) this.pick(e); this.down = null; });
    el.addEventListener('pointermove', e => this.hover(e));
    el.addEventListener('pointerleave', () => { if (this.tip) this.tip.hidden = true; });
    this.tip = document.createElement('div'); this.tip.className = 'bd-hover'; this.tip.hidden = true; host.appendChild(this.tip);
    new ResizeObserver(() => { this.resize(); this.onMove?.(); }).observe(host);
    this.resize(); this.fit();
    this.onScreen = true;                       // draw only while the tab is on screen
    new IntersectionObserver(es => { this.onScreen = es[es.length - 1].isIntersecting; }).observe(host);
    const loop = t => {
      requestAnimationFrame(loop);
      if (!this.onScreen) return;
      this.controls.update();
      if (this.glowing) { this.pulse.value = 0.35 + 0.3 * Math.sin(t / 260); this.dirty = true; }
      if (this.dirty) { r.render(scene, cam); this.dirty = false; }
    };
    requestAnimationFrame(loop);
  }
  resize() {
    const w = this.host.clientWidth || 700, h = this.host.clientHeight || 640;
    this.renderer.setSize(w, h, false); this.renderer.domElement.style.width = w + 'px'; this.renderer.domElement.style.height = h + 'px';
    this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
    this.overlay.setAttribute('width', w); this.overlay.setAttribute('height', h); this.overlay.setAttribute('viewBox', `0 0 ${w} ${h}`);
    this.dirty = true;
  }
  fit(view = 'three-quarter') {                 // Human Atlas's camera: 34° from the front right, looking at the chest
    const d = 3.1 / Math.min(1, this.camera.aspect * 1.35);
    const dir = view === 'front' ? new Vector3(0, 0.02, 1) : view === 'back' ? new Vector3(0, 0.02, -1) : view === 'side' ? new Vector3(1, 0.02, 0) : new Vector3(0.35, 0.06, 1).normalize();
    this.controls.target.set(0, 0.88, 0);
    this.camera.position.copy(this.controls.target).addScaledVector(dir, d);
    this.controls.update(); this.dirty = true;
  }
  focusOn(parts) {                              // turn the camera to a tissue, keeping the zoom
    const box = this.boxOf(parts); if (!box) return;
    const c = box.getCenter(new Vector3()), off = this.camera.position.clone().sub(this.controls.target);
    const size = box.getSize(new Vector3()).length();
    off.setLength(Math.min(off.length(), Math.max(0.6, size * 4)));
    this.controls.target.copy(c); this.camera.position.copy(c).add(off); this.controls.update(); this.dirty = true;
  }
  async load(atlas, onProgress) {
    this.atlas = atlas;
    const n = atlas.parts.length, width = this.width = pow2(n);
    this.state = new Float32Array(width * 4);             // xyz: offset (unused here, Human Atlas explodes with it), w: 1 solid, 0.5 see-through, 0 hidden
    this.stateTex = new DataTexture(this.state, width, 1, RGBAFormat, FloatType); this.stateTex.needsUpdate = true;
    this.colour = new Uint8Array(width * 4);              // rgb: results colour, a: how much of it (0 = the tissue's own colour)
    this.colourTex = new DataTexture(this.colour, width, 1); this.colourTex.needsUpdate = true;
    this.sel = new Uint8Array(width * 4);                 // r: selected, g: flagged (glows)
    this.selTex = new DataTexture(this.sel, width, 1); this.selTex.needsUpdate = true;
    this.bounds = atlas.parts.map(p => new Box3(new Vector3().fromArray(p.bounds[0]), new Vector3().fromArray(p.bounds[1])));
    this.centres = this.bounds.map(b => b.getCenter(new Vector3()));
    this.pickers = []; this.sysIndex = new Map(SYSTEMS.map((s, i) => [s.id, i]));
    const mats = new Map();
    for (const s of SYSTEMS) mats.set(s.id, [this.material(s, false), this.material(s, true)]);
    let loaded = 0;
    const loadChunk = async ci => {
      const chunk = atlas.chunks[ci];
      const res = await fetch(MODEL + `body-${ci}.bin.gz`);     // sent with Content-Encoding: gzip, so the browser unpacks it
      if (!res.ok) throw new Error(`The 3D body could not be loaded (part ${ci + 1} of ${atlas.chunks.length}).`);
      const buf = await res.arrayBuffer();
      if (buf.byteLength !== chunk.bytes) throw new Error('The 3D body arrived incomplete. Reload to try again.');
      const groups = new Map();
      atlas.parts.forEach((p, i) => {
        if (p.chunk !== ci) return;
        const g = new BufferGeometry();
        g.setAttribute('position', new BufferAttribute(new Float32Array(buf, p.positions, p.vertexCount * 3), 3));
        g.setAttribute('normal', new BufferAttribute(new Int16Array(buf, p.normals, p.vertexCount * 3), 3, true));
        g.setIndex(new BufferAttribute(new Uint32Array(buf, p.indices, p.indexCount), 1));
        g.boundingBox = this.bounds[i].clone(); g.computeBoundingSphere();
        const pick = new Mesh(g); pick.matrixAutoUpdate = false; this.pickers[i] = pick;
        g.setAttribute('partIndex', new BufferAttribute(new Float32Array(p.vertexCount).fill(i), 1));
        const list = groups.get(p.system) || []; list.push(g); groups.set(p.system, list);
      });
      groups.forEach((gs, system) => {
        const geometry = mergeGeometries(gs, false);
        if (!geometry) throw new Error('Could not assemble the 3D body.');
        const [solid, ghost] = mats.get(system) || mats.get('connective');
        for (const m of [solid, ghost]) { const mesh = new Mesh(geometry, m); mesh.frustumCulled = false; mesh.renderOrder = m.transparent ? 2 : 1; this.scene.add(mesh); }
      });
      loaded += 1; onProgress?.(Math.round(loaded / atlas.chunks.length * 100)); this.dirty = true;
    };
    let cursor = 0;
    await Promise.all(Array.from({length: 3}, async () => { while (cursor < atlas.chunks.length) await loadChunk(cursor++); }));
    this.ready = true;
  }
  // One material per system, as in Human Atlas (skin see-through at 0.1). `ghost` draws the see-through copy of tissues
  // that have no result while "See-through" is on; the per-part results colour, selection and flag glow are mixed in.
  material(sys, ghost) {
    const skin = sys.id === 'integumentary';
    const m = new MeshStandardMaterial({color: sys.color, metalness: 0.08, roughness: 0.53, side: DoubleSide,
      transparent: skin || ghost, opacity: skin ? 0.1 : ghost ? 0.09 : 1, depthWrite: !(skin || ghost)});
    m.onBeforeCompile = shader => {
      Object.assign(shader.uniforms, {partState: {value: this.stateTex}, partColour: {value: this.colourTex},
        selectionState: {value: this.selTex}, stateWidth: {value: this.width}, pulse: this.pulse});
      shader.vertexShader = 'attribute float partIndex; uniform sampler2D partState; uniform sampler2D partColour; uniform sampler2D selectionState; uniform float stateWidth; varying float partVisible; varying float partSelected; varying float partGlow; varying vec4 partTint;\n' + shader.vertexShader;
      shader.vertexShader = shader.vertexShader.replace('#include <begin_vertex>', '#include <begin_vertex>\nvec2 stateUv = vec2((partIndex + 0.5) / stateWidth, 0.5); vec4 state = texture2D(partState, stateUv); transformed += state.xyz; partVisible = state.w; vec4 sel = texture2D(selectionState, stateUv); partSelected = sel.r; partGlow = sel.g; partTint = texture2D(partColour, stateUv);');
      shader.fragmentShader = 'uniform float pulse; varying float partVisible; varying float partSelected; varying float partGlow; varying vec4 partTint;\n' + shader.fragmentShader;
      const keep = skin ? 'if (partVisible < 0.25) discard;' : ghost ? 'if (partVisible < 0.25 || partVisible > 0.75) discard;' : 'if (partVisible < 0.75) discard;';
      shader.fragmentShader = shader.fragmentShader.replace('#include <clipping_planes_fragment>', '#include <clipping_planes_fragment>\n' + keep);
      shader.fragmentShader = shader.fragmentShader.replace('#include <color_fragment>',
        '#include <color_fragment>\ndiffuseColor.rgb = mix(diffuseColor.rgb, partTint.rgb, partTint.a);' +
        (skin ? '\ndiffuseColor.a = min(0.55, diffuseColor.a * (1.0 + 3.0 * partTint.a));' : '') +
        '\ndiffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.42, 0.85, 0.78), partSelected * 0.6);');
      shader.fragmentShader = shader.fragmentShader.replace('#include <emissivemap_fragment>',
        '#include <emissivemap_fragment>\ntotalEmissiveRadiance += partTint.rgb * partGlow * pulse;');
    };
    return m;
  }
  // parts: index -> {colour: Color|null, glow, solid}; visible: Set of systems; seeThrough: tissues without a result are ghosts
  apply(parts, visible, seeThrough, selected, stripped = new Set()) {
    if (!this.atlas) return;
    let glowing = false;
    this.atlas.parts.forEach((p, i) => {
      const s = parts.get(i), on = !stripped.has(p.system) && (visible.has(p.system) || selected.has(i) || (s && s.colour));
      const solid = !seeThrough || p.system === 'integumentary' || (s && s.colour) || selected.has(i);
      this.state[i * 4 + 3] = on ? (solid ? 1 : 0.5) : 0;
      const c = s?.colour;
      this.colour.set(c ? [c.r * 255, c.g * 255, c.b * 255, 235] : [0, 0, 0, 0], i * 4);
      this.sel[i * 4] = selected.has(i) ? 255 : 0;
      this.sel[i * 4 + 1] = s?.glow ? 255 : 0; glowing ||= !!s?.glow;
    });
    this.glowing = glowing;
    this.stateTex.needsUpdate = this.colourTex.needsUpdate = this.selTex.needsUpdate = true;
    this.dirty = true;
  }
  boxOf(parts) {
    const b = new Box3(); for (const i of parts || []) if (this.bounds?.[i]) b.union(this.bounds[i]);
    return b.isEmpty() ? null : b;
  }
  screen(parts) {                                // a tissue's centre on screen, for the links and labels overlay
    const box = this.boxOf(parts); if (!box) return null;
    const v = box.getCenter(new Vector3()).project(this.camera);
    if (v.z > 1) return null;
    return [(v.x + 1) / 2 * this.host.clientWidth, (1 - v.y) / 2 * this.host.clientHeight];
  }
  hit(e) {                                       // solid tissue first, then see-through tissue, then the skin
    if (!this.ready) return -1;
    const rect = this.renderer.domElement.getBoundingClientRect();
    this.ptr.set(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
    this.ray.setFromCamera(this.ptr, this.camera);
    const best = {1: [Infinity, -1], 0.5: [Infinity, -1], skin: [Infinity, -1]}, p = new Vector3();
    this.pickers.forEach((mesh, i) => {
      const w = this.state[i * 4 + 3]; if (!mesh || w < 0.25) return;
      if (!this.ray.ray.intersectBox(this.bounds[i], p)) return;
      const h = this.ray.intersectObject(mesh, false)[0]; if (!h) return;
      const k = this.atlas.parts[i].system === 'integumentary' ? 'skin' : w > 0.75 ? 1 : 0.5;
      if (h.distance < best[k][0]) best[k] = [h.distance, i];
    });
    return best[1][1] >= 0 ? best[1][1] : best[0.5][1] >= 0 ? best[0.5][1] : best.skin[1];
  }
  pick(e) { const i = this.hit(e); if (i >= 0) this.onPick?.(i); }
  hover(e) {
    if (e.buttons || !this.ready || e.pointerType === 'touch') { this.tip.hidden = true; return; }
    clearTimeout(this.hoverTimer);
    this.hoverTimer = setTimeout(() => {
      const i = this.hit(e), rect = this.host.getBoundingClientRect();
      this.tip.hidden = i < 0; this.renderer.domElement.style.cursor = i < 0 ? 'grab' : 'pointer';
      if (i < 0) return;
      this.tip.textContent = this.label?.(i) || this.atlas.parts[i].name;
      this.tip.style.left = `${Math.min(e.clientX - rect.left + 14, rect.width - 260)}px`; this.tip.style.top = `${e.clientY - rect.top + 16}px`;
    }, 60);
  }
}

// ------------------------------------------------------------------ state
const st = {dir: null, athlete: null, data: null, frame: 0, layer: 'z', selected: null, selPart: null, view: null, playing: null,
  opened: false, systems: new Set(DEFAULT_VISIBLE), seeThrough: false, off: new Set(), peel: 'full',
  eeg: {on: false, id: null, tl: {}, band: {}, stage: {}, frame: {}, timer: null, poll: null}};
async function api(path) {
  const res = await fetch('/api' + path, {cache: 'no-store'});
  const body = await res.json().catch(() => null);
  if (!res.ok) { const d = body?.detail; throw new Error(typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`); }
  return body;
}
function notify(msg) { const el = $('global-banner'); if (!el) return; el.textContent = msg; el.className = 'banner error'; el.hidden = false; }
async function safe(fn) { try { await fn(); } catch (e) { notify(e.message); console.error(e); } }
const remember = () => { try { localStorage.setItem(STORE, JSON.stringify({athlete: st.athlete, layer: st.layer, seeThrough: st.seeThrough, systems: [...st.systems], off: [...st.off], peel: st.peel})); } catch {} };
const recall = () => { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } };

async function open() {
  if (!st.opened) {
    st.opened = true;
    const r = recall();
    if (r.layer && LAYERS[r.layer]) st.layer = r.layer;
    if (typeof r.seeThrough === 'boolean') st.seeThrough = r.seeThrough;
    if (Array.isArray(r.systems)) st.systems = new Set(r.systems.filter(s => SYSTEMS.some(x => x.id === s)));
    if (Array.isArray(r.off)) st.off = new Set(r.off.filter(x => typeof x === 'string'));
    if (PEELS[r.peel]) st.peel = r.peel;
    wire(); systemChips();
  }
  await safe(loadDirectory);
}

// ------------------------------------------------------------------ team -> athlete folders
async function loadDirectory() {
  st.dir = await api('/v3/directory');
  const teams = st.dir.teams || [];
  if (!teams.some(t => (t.athletes || []).length)) {
    $('bd-empty').hidden = false; $('bd-main').hidden = true;
    $('bd-empty').innerHTML = '<p>No athletes yet. Add a team and an athlete in Input, then run any pipeline comparison: its results appear on that athlete\'s body here.</p>';
    return;
  }
  $('bd-empty').hidden = true; $('bd-main').hidden = false;
  const cur = st.athlete;
  $('bd-tree').innerHTML = teams.map(t => `<details class="folder team-folder" open data-team="${esc(t.id)}">
      <summary><span>▱ ${esc(t.name)} <small class="small-count">${(t.athletes || []).length} athlete(s)</small></span></summary>
      <div class="folder-inner">${(t.athletes || []).map(a => `<details class="folder athlete-folder bd-athlete${a.id === cur ? ' bd-current' : ''}" data-athlete="${esc(a.id)}" ${a.id === cur ? 'open' : ''}>
          <summary><span>♙ ${esc(a.name)}</span><small class="small-count" data-acount="${esc(a.id)}"></small></summary>
          <div class="folder-inner"><button type="button" class="secondary-button small-btn bd-open" data-open="${esc(a.id)}">🧍 ${esc(a.name)}'s 3D body</button>
            <div class="bd-asum" data-asum="${esc(a.id)}"><p class="helper">Click to open this athlete's body.</p></div></div></details>`).join('') || '<p class="helper">No athletes yet.</p>'}</div></details>`).join('');
  if (cur && st.data) summary();
  ensureAnatomy().catch(() => {});              // fetch the model in the background so the window opens quickly
}

// ------------------------------------------------------------------ the athlete's body opens in a window
async function openWindow(id, region) {
  const dlg = $('bd-window');
  if (!dlg.open) { if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', ''); }
  if (id !== st.athlete || !st.data) await openAthlete(id);
  else { st.view?.resize(); paint(); }
  if (!st.fitted && st.view) { st.view.resize(); st.view.fit(); st.fitted = true; }   // first sized while the window was shut
  if (region) goRegion(region);
}
function closeWindow() {
  stopEeg();
  if (st.playing) { clearInterval(st.playing); st.playing = null; $('bd-play').textContent = '▶ Play'; }
}
function goRegion(key) { st.selPart = null; st.selected = key; st.view?.focusOn(st.data?.region_parts?.[key]); paint(); }

function ensureAnatomy() {                      // once, even when the tab is opened twice while loading
  st.anatomy = st.anatomy || loadAnatomy().catch(e => { st.anatomy = null; throw e; });
  return st.anatomy;
}
async function loadAnatomy() {
  const msg = $('bd-msg');
  for (let i = 0; i < 400; i++) {
    const s = await api('/v3/body3d/model');
    if (s.ready) break;
    if (s.error) throw new Error(s.error);
    msg.textContent = `Preparing the 3D body (one-time ${s.download_mb} MB download of the anatomy model, ${s.progress}% so far)…`;
    await new Promise(r => setTimeout(r, 2500));
  }
  const atlas = await api('/v3/body3d/model/atlas.json');
  st.view = new BodyView($('bd-stage'), $('bd-overlay'), i => pickPart(i), () => overlay());
  st.view.label = i => { const p = atlas.parts[i], k = st.partRegion?.[i]; return k && st.data?.regions[k] ? `${p.name} · ${st.data.regions[k].label}` : p.name; };
  await st.view.load(atlas, pct => { msg.textContent = `Loading the 3D body… ${pct}%`; });
  msg.hidden = true;
}

async function openAthlete(id) {
  stopEeg();
  st.athlete = id; remember();
  document.querySelectorAll('.bd-athlete').forEach(d => { const me = d.dataset.athlete === id; d.classList.toggle('bd-current', me); if (me) d.open = true; });
  const a = (st.dir?.teams || []).flatMap(t => (t.athletes || []).map(x => ({...x, team: t.name}))).find(x => x.id === id);
  $('bd-who').textContent = a ? `${a.name}'s 3D body` : '3D body';
  $('bd-who-team').textContent = a ? `Team ${a.team}` : '';
  try { await ensureAnatomy(); } catch (e) {
    $('bd-msg').hidden = false;
    $('bd-msg').textContent = /webgl/i.test(e.message) || !window.WebGLRenderingContext ? 'WebGL is off in this browser, so the 3D body cannot be drawn.' : e.message;
    throw e;
  }
  await loadData();
}
async function loadData(keep) {                 // keep: a pipeline switched on/off, so stay on the same view
  const id = st.athlete;
  stopEeg();
  const q = st.off.size ? `?off=${encodeURIComponent([...st.off].sort().join(','))}` : '';
  const data = await api(`/v3/body3d/athletes/${encodeURIComponent(id)}${q}`);
  if (id !== st.athlete) return;
  st.data = data;
  st.partRegion = {};
  for (const [k, parts] of Object.entries(st.data.region_parts || {})) for (const i of parts) st.partRegion[i] = k;
  $('bd-notice').textContent = st.data.not_diagnostic + (st.data.synthetic ? ' This athlete has SYNTHETIC demo data.' : '');
  $('bd-attrib').textContent = st.data.attribution + ' Viewer code ported from Human Atlas (MIT); look matched to Biomedical Buddy.';
  const n = st.data.frames.length;
  $('bd-slider').max = Math.max(0, n - 1); $('bd-slider').value = st.frame = Math.max(0, n - 1);
  $('bd-slider').disabled = $('bd-play').disabled = n < 2;
  if (!keep) { st.selected = null; st.selPart = null; }
  pipeChips();
  eegBar();
  paint();
  summary();
  if (keep && (st.selected || st.selPart !== null)) return;
  $('bd-region').innerHTML = n ? '<h3 id="bd-title">Click a tissue or organ</h3><p class="helper">Drag to rotate, right-drag to move, scroll to zoom. Click any structure to see what the recordings show there. Coloured tissues carry results; every other tissue keeps its own colour. Use "Strip off" to look under the skin and muscles, or "See-through" to fade tissues without results.</p>'
    : (st.off.size && (st.data.pipelines || []).some(p => p.comparisons)
      ? '<h3 id="bd-title">No results shown</h3><p class="helper">The pipelines with results are switched off above. Switch one on to draw its readings on the body.</p>'
      : '<h3 id="bd-title">No comparisons yet</h3><p class="helper">This athlete has no pipeline comparison yet. Add at least 2 baselines and a testing file in any pipeline and run it: the results appear on this body.</p>');
}
function pipeChips() {                          // which pipelines' readings are drawn (owner 2026-12-14 03:53Z)
  const list = st.data.pipelines || [];
  $('bd-pipes').innerHTML = list.length
    ? `<span class="eyebrow">PIPELINES SHOWN</span>${list.map(p => `<label class="bd-pipe${p.on ? '' : ' off'}" title="${esc(p.name)}: ${p.comparisons} comparison(s), ${p.reports} report(s)"><input type="checkbox" data-pipe="${esc(p.id)}" ${p.on ? 'checked' : ''}>${esc(p.id)} ${esc(p.name)} <small>${p.comparisons}</small></label>`).join('')}
       <button type="button" class="secondary-button small-btn" data-pipes="all">All</button><button type="button" class="secondary-button small-btn" data-pipes="none">None</button>`
    : '';
}
function summary() {                            // the athlete's folder: what their body shows on the newest date
  const id = st.athlete, d = st.data, last = d.frames[d.frames.length - 1];
  const flagged = last ? Object.entries(last.regions).filter(([, r]) => r.z?.status === 'outside') : [];
  const pipes = new Set(Object.values(d.metrics).map(m => m.pipeline_id));
  const c = document.querySelector(`[data-acount="${CSS.escape(id)}"]`);
  if (c) c.textContent = last ? `${flagged.length} flagged` : 'no results';
  const el = document.querySelector(`[data-asum="${CSS.escape(id)}"]`); if (!el) return;
  el.innerHTML = last ? `<p class="helper">${Object.keys(d.metrics).length} results from ${pipes.size} pipeline(s) (${esc([...pipes].sort().join(', '))}) over ${d.frames.length} session date(s), ${esc(d.dates[0])} to ${esc(last.date)}${d.eeg?.length ? ` · ${d.eeg.length} EEG recording(s) to play` : ''}${d.synthetic ? ' · SYNTHETIC' : ''}.</p>
      ${flagged.length ? `<div class="eyebrow">FLAGGED ON ${esc(last.date)}</div><ul class="bd-flaglist">${flagged.map(([k, r]) => `<li><button type="button" class="bd-link" data-part="${esc(k)}">${esc(d.regions[k]?.label || k)}</button> <small>z ${num(round(r.z.z))}</small></li>`).join('')}</ul>` : '<p class="helper">Nothing flagged on the newest date.</p>'}`
    : '<p class="helper">No pipeline comparison yet.</p>';
}

// ------------------------------------------------------------------ layers
const fr = () => st.data?.frames[st.frame];
function look(key) {
  const f = fr();
  if (st.layer === 'organs') {
    const o = f?.organs?.[key]?.z;
    if (!o) return {};
    if (o.z === null || o.z === undefined) return {colour: new Color(AMBER)};
    return {colour: diverge(o.z, 3), glow: o.status === 'outside'};
  }
  const r = f?.regions[key];
  if (!r) {
    if (st.layer === 'coverage' && f?.single_parts?.includes(key)) return {colour: new Color(PALE_AMBER)};
    return {};
  }
  const z = r.z || {};
  switch (st.layer) {
    case 'z':
      if (z.status === 'descriptive' || z.z === null || z.z === undefined) return {colour: new Color(AMBER)};
      return {colour: diverge(z.z, 3), glow: z.status === 'outside'};
    case 'flags':
      return z.status === 'outside' ? {colour: diverge(z.z, 3), glow: true} : {};
    case 'change':
      return r.change ? {colour: diverge(r.change.value, 3)} : {colour: new Color(GREY)};
    case 'trend':
      if (!r.trend) return {colour: new Color(GREY)};
      if (r.trend.direction === 'steady') return {colour: new Color(TEAL)};
      return {colour: diverge((r.trend.direction === 'rising' ? 1 : -1) * Math.max(0.6, Math.abs(r.trend.slope_sd_30d || 0)), 1)};
    case 'asym': {
      if (!r.asym || !/_(l|r)$/.test(key)) return {};
      const row = f.rows[key.endsWith('_l') ? r.asym.left : r.asym.right];
      return row ? {colour: diverge(row.z, 3), glow: row.status === 'outside'} : {};
    }
    case 'coverage': {
      const c = r.coverage || {};
      return {colour: new Color(c.limited || c.min_baselines < 2 ? AMBER : TEAL)};
    }
  }
  return {};
}
function weight(r) {            // how strongly a region stands out on the current layer (for the list and the labels)
  switch (st.layer) {
    case 'z': return r.z?.status === 'outside' ? 100 + Math.abs(r.z.z || 0) : Math.abs(r.z?.z || 0);
    case 'flags': return r.z?.status === 'outside' ? Math.abs(r.z.z || 0) : -1;
    case 'change': return r.change ? Math.abs(r.change.value) : -1;
    case 'trend': return r.trend && r.trend.direction !== 'steady' ? 1 + Math.abs(r.trend.slope_sd_30d || 0) : -1;
    case 'asym': return r.asym ? Math.abs(r.asym.si_pct) : -1;
    case 'coverage': return r.coverage && (r.coverage.limited || r.coverage.min_baselines < 2) ? 1 : -1;
    case 'organs': return r.z ? (r.z.status === 'outside' ? 100 : 0) + Math.abs(r.z.z || 0) : -1;
  }
  return -1;
}
function driver(r) {            // the metric behind a region's colour on the current layer, and a short reading
  switch (st.layer) {
    case 'z': case 'flags': return r.z && [r.z.metric, `z ${num(round(r.z.z))}`];
    case 'change': return r.change && [r.change.metric, `${r.change.value > 0 ? '+' : ''}${num(round(r.change.value))} SD since last`];
    case 'trend': return r.trend && [r.trend.metric, r.trend.direction === 'steady' ? 'steady' : `${r.trend.direction}, ${num(round(r.trend.slope_sd_30d))} SD / 30 d`];
    case 'asym': return r.asym && [r.asym.left, `SI ${num(round(r.asym.si_pct))}%`];
    case 'coverage': return r.coverage && [r.metrics[0], r.coverage.limited ? 'limited quality' : `${r.coverage.min_baselines} baselines`];
    case 'organs': return r.z && [r.z.metric, `blood marker z ${num(round(r.z.z))}, may be related`];
  }
  return null;
}
function standouts() {          // regions grouped by the metric that colours them (both hands, the whole brain, …)
  const f = fr(); if (!f) return [];
  const groups = new Map();
  for (const [key, r] of Object.entries(st.layer === 'organs' ? f.organs || {} : f.regions)) {
    if (eegOn() && st.data.regions[key]?.group === 'brain') continue;
    const w = weight(r); if (w < 0 || (st.layer === 'z' && w < 1.5)) continue;
    const d = driver(r); if (!d) continue;
    const g = groups.get(d[0]) || {metric: d[0], text: d[1], parts: [], w};
    g.parts.push(key); g.w = Math.max(g.w, w); groups.set(d[0], g);
  }
  return [...groups.values()].sort((a, b) => b.w - a.w);
}

function paint() {
  if (!st.view || !st.data) return;
  document.querySelectorAll('[data-layer]').forEach(b => b.classList.toggle('active', b.dataset.layer === st.layer));
  const brainNow = eegOn() ? lightTime() : null;
  const parts = new Map();
  for (const [key, idx] of Object.entries(st.data.region_parts || {})) {
    let s;
    if (brainNow && st.data.regions[key]?.group === 'brain') {
      const b = brainNow[key];
      s = b ? {colour: diverge(b.z, 3), glow: b.status === 'outside'} : {};
    } else s = look(key);
    if (s.colour) for (const i of idx) parts.set(i, s);
  }
  const selected = new Set(st.selPart !== null ? [st.selPart] : (st.selected ? st.data.region_parts[st.selected] || [] : []));
  st.view.apply(parts, st.systems, st.seeThrough, selected, new Set(PEELS[st.peel].off));
  document.querySelectorAll('[data-peel]').forEach(b => b.classList.toggle('active', b.dataset.peel === st.peel));
  const f = fr(), L = LAYERS[st.layer];
  const n = st.data.frames.length;
  $('bd-date').textContent = f ? f.date : 'No sessions yet';
  $('bd-date-note').textContent = f ? `Session date ${st.frame + 1} of ${n} · ${Object.keys(f.rows).length} results from ${new Set(Object.keys(f.rows).map(k => k.split('/')[0])).size} pipeline(s)${st.data.synthetic ? ' · SYNTHETIC' : ''}` : '';
  $('bd-legend').innerHTML = `<div class="eyebrow">${esc(L.name.toUpperCase())}</div><p class="helper">${esc(L.note)}</p>` +
    L.legend.map(([c, t]) => `<span><i style="background:${c}"></i>${esc(t)}</span>`).join('') +
    (brainNow ? `<p class="helper"><strong>Brain:</strong> EEG through the recording (${esc(eegLabel())}), z of each window against every baseline window, flagged at ±3 SD. ${esc(E.tl[E.id].note || '')}</p>` : '') +
    (st.data.eeg_hidden ? `<p class="helper">EEG on the body: each electrode's usual band for the test (relative power). The other ${st.data.eeg_hidden} EEG statistics are in the EEG report and the 3D Brain tab.</p>` : '') +
    (st.data.unplaced?.length ? `<p class="helper">${st.data.unplaced.length} result(s) are not placed on the body (no tissue fits them).</p>` : '');
  const items = standouts();
  $('bd-lit').innerHTML = items.map(g => {
    const m = st.data.metrics[g.metric];
    return `<li><button type="button" class="bd-link" data-part="${esc(g.parts[0])}"><strong>${esc(partNames(g.parts))}</strong>
      <small>${esc(m?.pipeline_id)} · ${esc(m?.label)} · ${esc(g.text)}</small></button></li>`;
  }).join('') || '<li class="helper">Nothing stands out on this layer for this date.</li>';
  const links = $('bd-links').checked && st.layer !== 'organs' ? (f?.links || []) : [];   // organ layer: no cross-pipeline lines
  $('bd-linklist').innerHTML = (f?.links || []).map(l => `<li><strong>${esc(partName(l.a))} ↔ ${esc(partName(l.b))}</strong><small>${esc(l.pipelines.join(' + '))}: ${esc(l.metrics.map(k => st.data.metrics[k]?.label).filter(Boolean).join(', '))}</small></li>`).join('')
    || `<li class="helper">No results from different pipelines flagged within ${st.data.link_days} days of each other.</li>`;
  st.links = links; st.pins = $('bd-pins').checked ? items.slice(0, 6) : [];
  overlay();
  if (st.selPart !== null) showPart(st.selPart, true); else if (st.selected) showRegion(st.selected);
  storyPanel(brainNow);
  document.dispatchEvent(new CustomEvent('atlas-body3d', {detail: {what: 'paint'}}));   // ANAT-004 panels (v2/anat.js) listen
}

// ------------------------------------------------- what happens in the body over time (owner 2026-12-14 06:45Z)
const storyAI = new Map();
const storyId = () => [st.athlete, [...st.off].sort().join(',')].join('|');
function brainSentence(now) {             // during brain playback: what the EEG shows at this moment, in words
  const outs = Object.entries(now).filter(([, b]) => b.status === 'outside');
  if (!outs.length) return `At ${esc(eegLabel())}, every brain area is inside the range of the baseline recordings.`;
  const side = d => outs.filter(([, b]) => (b.z > 0) === d).map(([k]) => partName(k).toLowerCase());
  const up = side(true), down = side(false), band = E.band[E.id];
  return `At ${esc(eegLabel())}: ` + [down.length ? `${esc(band)} activity picked up over the ${esc(down.join(', '))} is far below the baseline recordings` : '',
    up.length ? `${esc(band)} activity over the ${esc(up.join(', '))} is far above them` : ''].filter(Boolean).join('; ') +
    '. This may be related to the task, drowsiness, movement or the electrode contact.';
}
function storyEvents(s) {
  const told = s.events;                                 // every result of the date, however many (owner 07:23Z)
  const by = new Map(); for (const e of told) { if (!by.has(e.where)) by.set(e.where, []); by.get(e.where).push(e); }
  return [...by].map(([where, list]) => `<div class="bd-st-part"><button type="button" class="bd-link" data-part="${esc(list[0].parts[0])}"><strong>${esc(where)}</strong></button>
      <ul>${list.map(e => `<li class="bd-st-${esc(e.kind)}">${esc(e.text)} <small>${esc(e.pipeline)}</small></li>`).join('')}</ul></div>`).join('') +
    (s.flagged_together.length ? `<p class="helper"><strong>Flagged together (may be related to):</strong> ${s.flagged_together.map(l => `${esc(l.a)} and ${esc(l.b)}`).join('; ')}.</p>` : '');
}
function storyAIHtml(c) {
  if (!c) return '';
  if (c.state === 'loading') return '<p class="helper bd-ai-note"><span class="bd-ai-spin"></span>Claude is writing the story of the body over these sessions…</p>';
  if (c.error) return `<p class="bd-ai-err">Claude could not explain this right now: ${esc(c.error)}</p>`;
  const a = c.data?.explanation; if (!a) return '';
  const warn = c.data.number_check?.length ? `<p class="bd-ai-err">Some numbers in this text (${c.data.number_check.map(esc).join(', ')}) are not in the results; trust the timeline.</p>` : '';
  return `<div class="bd-ai"><div class="eyebrow">IN PLAIN ENGLISH (CLAUDE)</div><p class="bd-ai-head">${esc(a.headline)}</p>
    ${a.over_time.length ? `<h4>Session by session</h4><ul>${a.over_time.map(x => `<li><button type="button" class="link-button" data-story-date="${esc(x.date)}">${esc(x.date)}</button>: ${esc(x.what_happened)}</li>`).join('')}</ul>` : ''}
    ${a.body_parts_to_watch.length ? `<h4>Body parts to watch</h4><ul>${a.body_parts_to_watch.map(x => `<li><strong>${esc(x.body_part)}</strong>: ${esc(x.what_changed)}</li>`).join('')}</ul>` : ''}
    <h4>What it may mean</h4><p>${esc(a.what_it_may_mean)}</p><h4>What to check next</h4><p>${esc(a.what_to_check_next)}</p>${warn}
    <p class="helper bd-ai-foot">Explained by Claude${c.data.model ? ` (${esc(c.data.model)})` : ''} from the timeline above. Exploratory, not a diagnosis.</p></div>`;
}
function storyPanel(brainNow) {
  const box = $('bd-story'); if (!box) return;
  const story = st.data?.story || [];
  const key = [storyId(), st.frame, brainNow ? eegLabel() : '', storyAI.get(storyId())?.state || '', !!storyAI.get(storyId())?.data].join('|');
  if (box.dataset.key === key) return;            // the panel only changes with the date, the brain moment or Claude
  const scrolled = box.dataset.frame !== String(st.frame);
  box.dataset.key = key; box.dataset.frame = String(st.frame);
  if (!story.length) { box.innerHTML = '<div class="eyebrow">WHAT HAPPENS IN THE BODY OVER TIME</div><p class="helper">No test sessions yet.</p>'; return; }
  const cur = Math.min(st.frame, story.length - 1);
  const ai = storyAI.get(storyId());
  box.innerHTML = `<div class="bd-st-head"><div><div class="eyebrow">WHAT HAPPENS IN THE BODY OVER TIME</div>
      <p class="helper">Each session date, what changed in each part of the body against the athlete's own usual range and the session before. Follows the date slider and Play; click a date to jump to it. Flags are the pipelines' own ±3 SD; "may be related to", never a diagnosis.</p></div>
      <button type="button" class="secondary-button small-btn" id="bd-story-ai"${ai?.state === 'loading' ? ' disabled' : ''}>${ai?.data ? 'Retell with Claude' : 'Explain in plain English (Claude)'}</button></div>
    ${brainNow ? `<p class="bd-st-brain"><strong>Brain through the recording.</strong> ${brainSentence(brainNow)}</p>` : ''}
    ${storyAIHtml(ai)}
    <ol class="bd-st-list">${story.map((s, i) => `<li class="${i === cur ? 'bd-st-now' : ''}${i > cur ? ' bd-st-later' : ''}" data-st="${i}">
      <button type="button" class="bd-st-date" data-frame="${i}"><strong>${esc(s.date)}</strong>${i === cur ? ' <span class="bd-st-tag">shown on the body</span>' : ''}</button>
      <p>${esc(s.summary)}</p>${storyEvents(s)}</li>`).join('')}</ol>`;
  box.querySelectorAll('[data-frame]').forEach(b => b.addEventListener('click', () => goFrame(Number(b.dataset.frame))));
  box.querySelectorAll('[data-story-date]').forEach(b => b.addEventListener('click', () => {
    const i = (st.data.frames || []).findIndex(f => f.date === b.dataset.storyDate); if (i >= 0) goFrame(i);
  }));
  box.querySelectorAll('[data-part]').forEach(b => b.addEventListener('click', () => goRegion(b.dataset.part)));
  $('bd-story-ai').addEventListener('click', explainStory);
  if (scrolled) { const li = box.querySelector('.bd-st-now'), list = box.querySelector('.bd-st-list'); if (li && list) list.scrollTop = li.offsetTop - list.offsetTop - 8; }
}
function goFrame(i) {
  if (st.playing) { clearInterval(st.playing); st.playing = null; $('bd-play').textContent = '▶ Play'; }
  st.frame = i; $('bd-slider').value = i; paint();
}
async function explainStory() {
  const id = storyId(), c = {state: 'loading'}; storyAI.set(id, c); paint();
  try {
    const q = st.off.size ? `?off=${encodeURIComponent([...st.off].sort().join(','))}` : '';
    const res = await fetch(`/api/v3/body3d/athletes/${encodeURIComponent(st.athlete)}/story/explain${q}`, {method: 'POST', cache: 'no-store'});
    const body = await res.json().catch(() => null);
    if (!res.ok) { const d = body?.detail; throw new Error(typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`); }
    c.data = body;
  } catch (e) { c.error = e.message; }
  c.state = 'done'; paint();
}
const partName = k => st.data.regions[k]?.label || k;
function partNames(parts) {
  const brain = parts.filter(p => st.data.regions[p]?.group === 'brain');
  if (parts.length === 2 && parts[0].replace(/_l$/, '') === parts[1].replace(/_r$/, '')) return partName(parts[0]).replace(/^Left /, 'Both: ');
  return parts.map(partName).join(', ');
}
const regionScreen = k => st.view.screen(st.data.region_parts?.[k]);
function overlay() {
  const svg = $('bd-overlay'); if (!svg || !st.view || !st.data) return;
  svg.replaceChildren();
  for (const l of st.links || []) {
    const a = regionScreen(l.a), b = regionScreen(l.b); if (!a || !b) continue;
    const line = document.createElementNS(SVGNS, 'line');
    Object.entries({x1: a[0], y1: a[1], x2: b[0], y2: b[1], class: 'bd-ov-link'}).forEach(([k, v]) => line.setAttribute(k, v));
    svg.appendChild(line);
    for (const p of [a, b]) { const c = document.createElementNS(SVGNS, 'circle'); c.setAttribute('cx', p[0]); c.setAttribute('cy', p[1]); c.setAttribute('r', 4); c.setAttribute('class', 'bd-ov-dot'); svg.appendChild(c); }
  }
  // labels in two columns at the edges, in the order of their tissues from top to bottom, never on top of each other
  const W = st.view.host.clientWidth, H = st.view.host.clientHeight;
  const pins = (st.pins || []).map(g => ({g, p: regionScreen(g.parts[0])})).filter(x => x.p);
  for (const side of [-1, 1]) {
    const col = pins.filter(x => (x.p[0] >= W / 2 ? 1 : -1) === side).sort((a, b) => a.p[1] - b.p[1]);
    let y = 18;
    for (const {g, p} of col) {
      y = Math.min(H - 24, Math.max(y, p[1] - 8));
      const x = side > 0 ? W - 12 : 12;
      const line = document.createElementNS(SVGNS, 'polyline');
      line.setAttribute('points', `${p[0]},${p[1]} ${x + (side > 0 ? -150 : 150)},${y} ${x},${y}`);
      line.setAttribute('class', 'bd-ov-pin'); line.dataset.metric = g.metric; line.dataset.part = g.parts[0];
      const m = st.data.metrics[g.metric];
      const t1 = document.createElementNS(SVGNS, 'text'), t2 = document.createElementNS(SVGNS, 'text');
      for (const [t, dy, txt, cls] of [[t1, -4, partNames(g.parts), 'bd-ov-text bd-ov-strong'], [t2, 10, `${m?.label || ''} · ${g.text}`, 'bd-ov-text']]) {
        t.setAttribute('x', x); t.setAttribute('y', y + dy); t.setAttribute('text-anchor', side > 0 ? 'end' : 'start'); t.setAttribute('class', cls);
        t.textContent = txt.length > 44 ? txt.slice(0, 43) + '…' : txt;
      }
      svg.append(line, t1, t2);
      y += 34;
    }
  }
  window.AtlasAnat?.overlay?.(svg, regionScreen);   // ANAT-004 evidence marks on the body (v2/anat.js), off unless switched on
}

// ------------------------------------------------------------------ clicking a tissue or organ
const FLAG_TEXT = {above_personal_range: 'Above the personal range (≥ +3 SD). May be related to training, recovery or measurement conditions.',
  below_personal_range: 'Below the personal range (≤ −3 SD). May be related to training, recovery or measurement conditions.'};
function flagText(s) {
  if (FLAG_TEXT[s.flag]) return FLAG_TEXT[s.flag];
  if (String(s.flag || '').startsWith('within')) return 'Within the personal range.';
  return 'Measured; not compared with baselines (descriptive).';
}
function spark(series, upto) {
  const pts = series.filter(s => s.date <= upto && s.value !== null);
  if (!pts.length) return '';
  const W = 210, H = 46, pad = 4;
  const ys = pts.flatMap(s => [s.value, s.baseline_low, s.baseline_high]).filter(v => v !== null && v !== undefined);
  let lo = Math.min(...ys), hi = Math.max(...ys); if (hi === lo) { hi += 1; lo -= 1; }
  const X = i => pts.length === 1 ? W / 2 : pad + i * (W - 2 * pad) / (pts.length - 1), Y = v => H - pad - (v - lo) / (hi - lo) * (H - 2 * pad);
  const last = pts[pts.length - 1];
  const band = last.baseline_low !== null && last.baseline_high !== null ? `<rect x="0" width="${W}" y="${Y(last.baseline_high)}" height="${Math.max(1, Y(last.baseline_low) - Y(last.baseline_high))}" class="bd-sp-band"/>` : '';
  const path = pts.map((s, i) => `${i ? 'L' : 'M'}${X(i).toFixed(1)},${Y(s.value).toFixed(1)}`).join('');
  const dots = pts.map((s, i) => `<circle cx="${X(i).toFixed(1)}" cy="${Y(s.value).toFixed(1)}" r="2.6" class="bd-sp-${esc(s.status)}"><title>${esc(s.date)}: ${num(s.value)}</title></circle>`).join('');
  return `<svg class="bd-spark" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Values over the test sessions with the personal range">${band}<path d="${path}" class="bd-sp-line"/>${dots}</svg>`;
}
function pickPart(i) {
  st.selPart = i; st.selected = st.partRegion[i] || null;
  paint();
}
function showPart(i) {
  const p = st.view.atlas.parts[i], sys = SYSTEMS.find(s => s.id === p.system);
  const head = `<h3 id="bd-title">${esc(p.name)}</h3><p class="bd-sys"><i style="background:${esc(sys?.color)}"></i>${esc(sys?.name || p.system)} · ${esc(p.conceptId)}</p>
    <p class="helper bd-expl">${esc(explanation(p.name, p.system))}</p>`;
  const key = st.partRegion[i];
  if (!key) {
    $('bd-region').innerHTML = head + '<p class="bd-none">No recording in the Atlas measures this structure, so the pipelines say nothing about it. Coloured tissues are the ones with results.</p>';
    return;
  }
  $('bd-region').innerHTML = head + siteBox(key) + `<div class="eyebrow">WHAT THE RECORDINGS SHOW: ${esc(partName(key).toUpperCase())}</div>` + regionBody(key);
  loadSite(key);
}
function showRegion(key) {
  $('bd-region').innerHTML = `<h3 id="bd-title">${esc(partName(key))}</h3>` + siteBox(key) + regionBody(key);
  loadSite(key);
}

// ------------------------------------------------- what is happening here (plain words + Claude)
const siteCache = new Map();
const siteId = key => [st.athlete, key, fr()?.date || '', [...st.off].sort().join(',')].join('|');
function sitePath(key, tail = '') {
  const q = new URLSearchParams(); const d = fr()?.date; if (d) q.set('date', d); if (st.off.size) q.set('off', [...st.off].sort().join(','));
  return `/v3/body3d/athletes/${encodeURIComponent(st.athlete)}/site/${encodeURIComponent(key)}${tail}?${q}`;
}
function siteBox(key) {
  return `<section class="bd-ai" id="bd-ai" data-id="${esc(siteId(key))}" aria-live="polite">${siteHtml(siteCache.get(siteId(key)))}</section>`;
}
function siteHtml(c) {
  const top = '<div class="eyebrow">WHAT IS HAPPENING HERE</div>';
  if (!c) return top + (st.playing ? '<p class="helper">Pause the playback and click this part again for a plain-English explanation.</p>' : '<p class="helper">Reading the results for this part of the body…</p>');
  if (c.error && !c.site) return top + `<p class="bd-ai-err">${esc(c.error)}</p>`;
  let h = top + `<p class="bd-ai-plain">${esc(c.site.description)}</p>`;
  if (!c.site.has_data) return h;
  if (!c.site.ai_ready) return h + '<p class="helper bd-ai-note">The Claude explanation is off on this server (it needs an Anthropic API key in the server settings).</p>';
  if (c.ai === 'loading') return h + '<p class="helper bd-ai-note"><span class="bd-ai-spin"></span>Claude is writing a plain-English explanation of this part of the body…</p>';
  if (c.error) return h + `<p class="bd-ai-err">Claude could not explain this right now: ${esc(c.error)} <button type="button" class="link-button" data-ai-retry>Try again</button></p>`;
  const a = c.ai?.explanation; if (!a) return h;
  const list = (a.what_the_recordings_show || []).map(x => `<li>${esc(x)}</li>`).join('');
  h = top + `<p class="bd-ai-head">${esc(a.headline)}</p>
    <h4>What it is</h4><p>${esc(a.what_it_is)}</p>
    ${list ? `<h4>What the recordings show</h4><ul>${list}</ul>` : ''}
    <h4>What it may mean</h4><p>${esc(a.what_it_may_mean)}</p>
    <h4>What to check next</h4><p>${esc(a.what_to_check_next)}</p>`;
  const warn = [];
  if (c.ai.number_check?.length) warn.push(`Some numbers in this text (${c.ai.number_check.map(esc).join(', ')}) are not in the results; trust the table below.`);
  if (c.ai.wording_check?.length) warn.push('Some wording was flagged by the Atlas wording check; read it with care.');
  return h + (warn.length ? `<p class="bd-ai-err">${warn.join(' ')}</p>` : '') +
    `<p class="helper bd-ai-foot">Explained by Claude${c.ai.model ? ` (${esc(c.ai.model)})` : ''} from the Atlas results below. Exploratory, not a diagnosis. ${esc(c.site.description)}</p>`;
}
function drawSite(id) {
  const box = $('bd-ai'); if (!box || box.dataset.id !== id) return;
  box.innerHTML = siteHtml(siteCache.get(id));
  box.querySelector('[data-ai-retry]')?.addEventListener('click', () => { const c = siteCache.get(id); if (c) { c.error = null; explainSite(c, id); } });
}
async function explainSite(c, id) {
  c.ai = 'loading'; drawSite(id);
  try {
    const res = await fetch('/api' + sitePath(c.key, '/explain'), {method: 'POST', cache: 'no-store'});
    const body = await res.json().catch(() => null);
    if (!res.ok) { const d = body?.detail; throw new Error(typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`); }
    c.ai = body;
  } catch (e) { c.ai = null; c.error = e.message; }
  drawSite(id);
}
async function loadSite(key) {
  if (!st.athlete || st.playing) return;
  const id = siteId(key);
  if (siteCache.has(id)) return;
  const c = {key, site: null, ai: null, error: null}; siteCache.set(id, c);
  try { c.site = await api(sitePath(key)); } catch (e) { c.error = e.message; drawSite(id); return; }
  drawSite(id);
  if (c.site.has_data && c.site.ai_ready) explainSite(c, id);
}
function regionBody(key) {
  const f = fr(); const r = f?.regions[key];
  let eegRows = '';
  if (eegOn() && st.data.regions[key]?.group === 'brain') {
    const b = lightTime()[key];
    eegRows = `<div class="bd-eegrows"><strong>EEG at ${esc(eegLabel())}</strong>${b ? `<table class="img-table"><tbody>${b.rows.map(x => `<tr class="img-row-${esc(x.status)}"><td>${esc(x.label)}<small>${esc(x.why)}</small></td><td>${num(round(x.value))}</td><td>z ${num(round(x.z))}<small>${x.status === 'outside' ? 'Beyond ±3 SD of the baseline windows. May be related to the task, drowsiness or artefact.' : 'Within ±3 SD of the baseline windows.'}</small></td></tr>`).join('')}</tbody></table>` : '<p class="helper">No electrode over this area in this recording.</p>'}</div>`;
  }
  const o = f?.organs?.[key];
  if (o) eegRows += `<div class="bd-organrows"><div class="eyebrow">BLOOD MARKERS THAT MAY BE RELATED TO THIS ORGAN</div><table class="img-table"><tbody>${o.markers.map(x => {
      const m = st.data.metrics[x.metric] || {};
      return `<tr class="img-row-${esc(x.status)}"><td><strong>${esc(m.label)}</strong><small>${esc(m.pipeline_id)} · ${esc(m.module_id)} · measured in the blood</small><small>${esc(x.why)}</small></td>
        <td>z ${num(round(x.z))}<small>${x.status === 'outside' ? 'Beyond ±3 SD of the athlete\'s own baselines. May be related to this organ, or to training, hydration, diet, illness or the lab.' : x.status === 'descriptive' ? 'No baseline comparison yet.' : 'Within ±3 SD of the athlete\'s own baselines.'}</small></td></tr>`;
    }).join('')}</tbody></table></div>`;
  if (!r) return eegRows + (o ? '' : `<p class="helper">No session result is drawn here${f ? ' up to ' + esc(f.date) : ''}.</p>`);
  const whys = [...new Set(r.metrics.map(k => st.data.metrics[k]?.why).filter(Boolean))].map(w => `<p class="helper bd-why">${esc(st.data.why[w] || '')}</p>`).join('') +
    r.metrics.filter(k => Object.keys(st.data.metrics[k]?.organs || {}).length).map(k => `<p class="helper bd-why"><strong>${esc(st.data.metrics[k].label)}</strong> may be related to: ${esc(partNames(Object.keys(st.data.metrics[k].organs)))}. Switch to the "Organs from blood markers" layer to see them.</p>`).join('');
  const asym = r.asym ? `<p class="bd-asym">Left / right: <strong>${esc(r.asym.label)}</strong> symmetry index ${num(round(r.asym.si_pct))}% (${r.asym.si_pct > 0 ? 'left higher' : 'right higher'}).</p>` : '';
  const rows = r.metrics.map(k => {
    const m = st.data.metrics[k], row = f.rows[k];
    const pts = m.series.filter(s => s.date <= f.date), s = pts[pts.length - 1];
    const tr = row.trend || {};
    return `<tr class="img-row-${esc(s.status)}"><td><strong>${esc(m.label)}</strong><small>${esc(m.pipeline_id)} · ${esc(m.module_id)} · ${esc(s.date)}${row.age_days ? ` (${row.age_days} d before this date)` : ''}${s.synthetic ? ' · SYNTHETIC' : ''}</small>${spark(m.series, f.date)}</td>
      <td>${num(s.value)} ${esc(m.unit || '')}<small>baseline ${num(s.baseline)} (${num(s.baseline_low)} to ${num(s.baseline_high)}), n = ${esc(s.baseline_n ?? '–')}</small></td>
      <td>z ${num(round(s.z))}<small>${esc(flagText(s))}</small><small>Change: ${row.change_sd === null ? 'first session' : (row.change_sd > 0 ? '+' : '') + num(round(row.change_sd)) + ' SD'} · Trend: ${esc(tr.text || '–')}${tr.p !== undefined ? ` (tau ${num(tr.tau)}, p ${num(tr.p)})` : ''}</small>
      <small><a href="/api/v3/reports/${encodeURIComponent(s.report_id)}/html" target="_blank" rel="noopener">Open report ↗</a></small></td></tr>`;
  }).join('');
  return `${eegRows}${asym}<table class="img-table"><thead><tr><th>Result (${esc(f.date)})</th><th>Value and baseline</th><th>Statistics</th></tr></thead><tbody>${rows}</tbody></table>${whys}`;
}

// ------------------------------------------------------------------ brain activity through an EEG recording
const USUAL_BAND = {sleep: 'delta', motor: 'beta', oddball: 'alpha', unspecified: 'alpha'};
const RANK = {outside: 3, within: 2, descriptive: 1, none: 0};
const STAGE_NAME = {W: 'Awake', N1: 'N1 (light)', N2: 'N2', N3: 'N3 (deep)', REM: 'REM'};
const clock = s => `${Math.floor(s / 3600) ? Math.floor(s / 3600) + ':' : ''}${String(Math.floor(s / 60) % 60).padStart(Math.floor(s / 3600) ? 2 : 1, '0')}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
const E = st.eeg;
const eegRec = () => st.data?.eeg?.find(x => x.report_id === E.id);
const eegOn = () => E.on && !!E.tl[E.id];
function framesOf() {
  const tl = E.tl[E.id]; if (!tl) return [];
  const sg = E.stage[E.id] || '';
  return tl.starts.map((_, k) => k).filter(k => !sg || tl.stages?.[k] === sg);
}
function eegLabel() {
  const tl = E.tl[E.id], k = E.frame[E.id] ?? 0; if (!tl) return '';
  return `${clock(tl.starts[k])} to ${clock(tl.starts[k] + tl.window_s)} of ${clock(tl.duration_s)}, ${E.band[E.id]} band${tl.stages?.[k] ? `, ${STAGE_NAME[tl.stages[k]] || tl.stages[k]}` : ''}`;
}
function lightTime() {          // one window: each electrode's z against the baseline windows, worst per brain region
  const tl = E.tl[E.id], band = E.band[E.id], k = E.frame[E.id] ?? 0, out = {};
  if (!tl) return out;
  tl.channels.forEach((c, j) => {
    const z = tl.z[band]?.[k]?.[j];
    if (z === null || z === undefined) return;
    const row = {label: `${c.name}: ${band} (relative power, %)`, value: tl.value[band][k][j], z,
      status: Math.abs(z) >= tl.z_outside ? 'outside' : 'within', why: `Electrode ${c.name}, ${clock(tl.starts[k])} to ${clock(tl.starts[k] + tl.window_s)}.`};
    for (const p of c.parts) {
      const s = out[p] ||= {status: 'none', z: null, rows: []};
      s.rows.push(row);
      if (RANK[row.status] > RANK[s.status] || (RANK[row.status] === RANK[s.status] && Math.abs(z) > Math.abs(s.z || 0))) { s.status = row.status; s.z = z; }
    }
  });
  return out;
}
function eegBar() {
  const list = st.data.eeg || [];
  $('bd-eeg').hidden = false;
  if (!list.length) {
    E.id = null;
    if (st.off.has('P02') && (st.data.pipelines || []).some(p => p.id === 'P02')) {
      $('bd-eeg').innerHTML = '<span class="eyebrow">BRAIN THROUGH THE RECORDING</span><span class="helper">P02 (EEG) is switched off above, so the brain is not played through the recording.</span>';
      return;
    }
    $('bd-eeg').innerHTML = '<span class="eyebrow">BRAIN THROUGH THE RECORDING</span><span class="helper">No EEG comparison for this athlete yet. Add 2 or more P02 EEG baselines and a testing recording and run it: the brain then plays through the recording here.</span>';
    return;
  }
  if (!list.some(x => x.report_id === E.id)) E.id = list[0].report_id;
  $('bd-eeg').innerHTML = `<span class="eyebrow">BRAIN THROUGH THE RECORDING</span>
    <label>EEG <select id="bd-eeg-rec">${list.map(x => `<option value="${esc(x.report_id)}" ${x.report_id === E.id ? 'selected' : ''}>${esc(x.title)} · ${esc(x.date)}</option>`).join('')}</select></label>
    <span id="bd-eeg-ctl"><button type="button" class="secondary-button small-btn" id="bd-eeg-load">▶ Play the brain through this recording</button></span>`;
}
async function loadTimeline(start) {
  const id = E.id, ctl = $('bd-eeg-ctl'); if (!id || !ctl) return;
  clearTimeout(E.poll);
  if (!E.tl[id]) {
    const r = await api(`/v3/brain3d/timeline/${encodeURIComponent(id)}`);
    if (id !== E.id) return;
    if (r.status === 'unavailable') { ctl.innerHTML = `<span class="helper">${esc(r.reason || 'This recording cannot be played window by window.')}</span>`; return; }
    if (r.status !== 'ready') {
      ctl.innerHTML = `<span class="helper">Working out the brain activity window by window from the original files${eegRec()?.test === 'sleep' ? ' (a full night takes a minute or two)' : ''}…</span>`;
      E.poll = setTimeout(() => safe(() => loadTimeline(start)), 4000); return;
    }
    E.tl[id] = r;
    const usual = USUAL_BAND[eegRec()?.test] || eegRec()?.band;
    E.band[id] ||= r.bands.includes(usual) ? usual : r.bands[0];
    E.frame[id] = 0;
  }
  E.on = true;
  const tl = E.tl[id];
  const stages = tl.stages ? [...new Set(tl.stages.filter(Boolean))] : [];
  ctl.innerHTML = `<label>Band <select id="bd-eeg-band">${tl.bands.map(x => `<option value="${x}" ${x === E.band[id] ? 'selected' : ''}>${x}${x === USUAL_BAND[eegRec()?.test] ? ' (usual for this test)' : ''}</option>`).join('')}</select></label>
    ${stages.length ? `<label>Sleep stage <select id="bd-eeg-stage"><option value="">Whole night</option>${['W', 'N1', 'N2', 'N3', 'REM'].filter(x => stages.includes(x)).map(x => `<option value="${x}" ${E.stage[id] === x ? 'selected' : ''}>${STAGE_NAME[x]}</option>`).join('')}</select></label>` : ''}
    <button type="button" class="secondary-button small-btn" id="bd-eeg-play">${E.timer ? '❚❚ Pause' : '▶ Play'}</button>
    <input type="range" min="0" value="0" id="bd-eeg-slider" aria-label="Time in the EEG recording"><span class="helper" id="bd-eeg-label"></span>
    <button type="button" class="secondary-button small-btn" id="bd-eeg-off" title="Colour the brain by the session results again">Session results</button>`;
  syncEeg();
  if (start) toggleEeg();
}
function syncEeg() {
  const fs = framesOf(), sl = $('bd-eeg-slider'); if (!sl) return;
  if (!fs.includes(E.frame[E.id])) E.frame[E.id] = fs[0] ?? 0;
  sl.max = Math.max(0, fs.length - 1); sl.value = Math.max(0, fs.indexOf(E.frame[E.id]));
  $('bd-eeg-label').textContent = fs.length ? `${eegLabel()} · step ${fs.indexOf(E.frame[E.id]) + 1} of ${fs.length}` : 'No windows of this stage.';
  $('bd-eeg-label').title = E.tl[E.id].note || '';
  paint();
}
function toggleEeg() {
  if (E.timer) { clearInterval(E.timer); E.timer = null; const b = $('bd-eeg-play'); if (b) b.textContent = '▶ Play'; return; }
  const fs = framesOf(); if (!fs.length) return;
  if (fs.indexOf(E.frame[E.id]) >= fs.length - 1) E.frame[E.id] = fs[0];
  $('bd-eeg-play').textContent = '❚❚ Pause';
  E.timer = setInterval(() => {
    const f2 = framesOf(), at = f2.indexOf(E.frame[E.id]);
    if (at >= f2.length - 1) { toggleEeg(); return; }
    E.frame[E.id] = f2[at + 1]; syncEeg();
  }, 450);
}
function stopEeg() {
  if (E.timer) { clearInterval(E.timer); E.timer = null; }
  clearTimeout(E.poll); E.on = false;
}

// ------------------------------------------------------------------ systems shown
function systemChips() {
  $('bd-systems').innerHTML = `<span class="bd-presets">${Object.entries(PRESETS).map(([k, p]) => `<button type="button" class="secondary-button small-btn" data-preset="${k}">${esc(p.name)}</button>`).join('')}</span>` +
    SYSTEMS.map(s => `<label class="bd-chip" title="${esc(s.description)}"><input type="checkbox" data-system="${s.id}" ${st.systems.has(s.id) ? 'checked' : ''}><i style="background:${s.color}"></i>${esc(s.name)}</label>`).join('');
  $('bd-see').checked = st.seeThrough;
  sysCount();
}
const sysCount = () => { $('bd-syscount').textContent = `${st.systems.size} of ${SYSTEMS.length}`; };

// ------------------------------------------------------------------ controls
function wire() {
  document.querySelectorAll('[data-layer]').forEach(b => b.addEventListener('click', () => {
    st.layer = b.dataset.layer;
    remember(); paint();
  }));
  document.querySelectorAll('[data-peel]').forEach(b => b.addEventListener('click', () => { st.peel = b.dataset.peel; remember(); paint(); }));
  for (const id of ['bd-links', 'bd-pins']) $(id).addEventListener('change', paint);
  $('bd-see').addEventListener('change', () => { st.seeThrough = $('bd-see').checked; remember(); paint(); });
  $('bd-reset').addEventListener('click', () => { st.selPart = null; st.selected = null; st.view?.fit(); paint(); });
  $('bd-close').addEventListener('click', () => $('bd-window').close());
  $('bd-window').addEventListener('close', closeWindow);
  $('bd-window').addEventListener('click', e => { if (e.target === $('bd-window')) $('bd-window').close(); });   // click on the backdrop
  $('bd-pipes').addEventListener('change', e => {
    const id = e.target.dataset.pipe; if (!id) return;
    if (e.target.checked) st.off.delete(id); else st.off.add(id);
    remember(); safe(() => loadData(true));
  });
  $('bd-pipes').addEventListener('click', e => {
    const b = e.target.closest('[data-pipes]'); if (!b) return;
    st.off = b.dataset.pipes === 'all' ? new Set() : new Set((st.data?.pipelines || []).map(p => p.id));
    remember(); safe(() => loadData(true));
  });
  $('bd-systems').addEventListener('change', e => {
    const s = e.target.dataset.system; if (!s) return;
    if (e.target.checked) st.systems.add(s); else st.systems.delete(s);
    sysCount(); remember(); paint();
  });
  $('bd-systems').addEventListener('click', e => {
    const p = e.target.closest('[data-preset]'); if (!p) return;
    st.systems = new Set(PRESETS[p.dataset.preset].systems);
    document.querySelectorAll('[data-system]').forEach(c => { c.checked = st.systems.has(c.dataset.system); });
    sysCount(); remember(); paint();
  });
  $('bd-slider').addEventListener('input', () => { st.frame = Number($('bd-slider').value); paint(); });
  $('bd-play').addEventListener('click', () => {
    if (st.playing) { clearInterval(st.playing); st.playing = null; $('bd-play').textContent = '▶ Play'; return; }
    if (st.frame >= st.data.frames.length - 1) st.frame = 0;
    $('bd-play').textContent = '❚❚ Pause';
    const step = () => {
      $('bd-slider').value = st.frame; paint();
      if (st.frame >= st.data.frames.length - 1) { clearInterval(st.playing); st.playing = null; $('bd-play').textContent = '▶ Play'; return; }
      st.frame += 1;
    };
    step(); st.playing = setInterval(step, 1400);
  });
  $('bd-lit').addEventListener('click', e => { const b = e.target.closest('[data-part]'); if (b) goRegion(b.dataset.part); });
  $('bd-tree').addEventListener('click', e => {           // clicking an athlete opens their body in the window
    const part = e.target.closest('[data-part]'), open = e.target.closest('[data-open]');
    const sum = e.target.closest('.bd-athlete > summary');
    const folder = (part || open || sum)?.closest('.bd-athlete'); if (!folder) return;
    if (sum) { e.preventDefault(); folder.open = true; }
    safe(() => openWindow(folder.dataset.athlete, part?.dataset.part));
  });
  $('bd-eeg').addEventListener('change', e => {
    if (e.target.id === 'bd-eeg-rec') { stopEeg(); E.id = e.target.value; eegBar(); paint(); }
    else if (e.target.id === 'bd-eeg-band') { E.band[E.id] = e.target.value; syncEeg(); }
    else if (e.target.id === 'bd-eeg-stage') { E.stage[E.id] = e.target.value; syncEeg(); }
  });
  $('bd-eeg').addEventListener('input', e => {
    if (e.target.id !== 'bd-eeg-slider') return;
    E.frame[E.id] = framesOf()[Number(e.target.value)] ?? 0; syncEeg();
  });
  $('bd-eeg').addEventListener('click', e => {
    const id = e.target.closest('button')?.id;
    if (id === 'bd-eeg-load') safe(() => loadTimeline(true));
    else if (id === 'bd-eeg-play') toggleEeg();
    else if (id === 'bd-eeg-off') { stopEeg(); eegBar(); paint(); }
  });
}

window.AtlasBody3D = {open, openWindow, LAYERS, state: st};
if (location.hash === '#body') open();
