/* 3D brain in the Neuro-Buddy EEG workspace (owner 2026-12-13): rotatable brains (one per EEG test, under Sleep or Wakefulness)
   that light up from the athlete's pipeline results. Geometry: BodyParts3D 4.0 (CC BY 4.0), prepared by the Atlas server. Rendering:
   three.js (MIT, v2/vendor). This file only draws: which part lights up, its status and z come from the pipelines'
   own flags (anatomy.py; brain3d.js only picks the worst flag per part for the chosen statistic). */
import {
  WebGLRenderer, Scene, PerspectiveCamera, Color, HemisphereLight, DirectionalLight, BufferGeometry, BufferAttribute,
  Mesh, MeshStandardMaterial, Group, Box3, Vector3, Vector2, Raycaster, DoubleSide, SRGBColorSpace, OrbitControls,
} from './vendor/three-atlas.min.js';

const BASE = {   // resting colours (no data), anatomical but muted
  brain: 0xc9a9a4, brain_deep: 0x9fb4c8,
};
const STATUS_COLOUR = {within: 0x2f8f80, descriptive: 0xd2a24c, none: null};
const DEEP = /^(hippocampus|lateral_ventricle)/;

function zColour(z) {                               // same diverging scale as the flat maps: blue below, red above
  if (z === null || z === undefined || !Number.isFinite(z)) return new Color(0xd4605e);
  const p = Math.min(1, Math.abs(z) / 5);
  return z < 0 ? new Color(`rgb(${Math.round(45 - 12 * p)},${Math.round(115 - 55 * p)},${Math.round(175 + 65 * p)})`)
               : new Color(`rgb(${Math.round(150 + 105 * p)},${Math.round(80 - 40 * p)},${Math.round(75 - 40 * p)})`);
}
export function partColour(scene, key, light) {
  if (light && light.status === 'outside') return zColour(light.z);
  if (light && STATUS_COLOUR[light.status]) return new Color(STATUS_COLOUR[light.status]);
  return new Color(DEEP.test(key) ? BASE.brain_deep : BASE.brain);
}

const cache = {};
async function loadScene(name) {
  if (cache[name]) return cache[name];
  const meta = await fetch(`/api/v3/brain3d/anatomy/${name}`, {cache: 'no-store'}).then(async r => {
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'The 3D anatomy is not ready yet.');
    return r.json();
  });
  const buf = await fetch(`/api/v3/brain3d/anatomy/${name}/mesh`).then(r => { if (!r.ok) throw new Error('3D mesh download failed.'); return r.arrayBuffer(); });
  const pos = new Float32Array(buf, meta.offsets.positions, meta.vertices * 3);
  const idx = new Uint32Array(buf, meta.offsets.indices, meta.indices);
  cache[name] = {meta, pos, idx};
  return cache[name];
}

export class AnatomyView {
  constructor(host, onPick) {
    this.host = host; this.onPick = onPick;
    this.renderer = new WebGLRenderer({antialias: true, alpha: true, preserveDrawingBuffer: true});
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.outputColorSpace = SRGBColorSpace;
    host.appendChild(this.renderer.domElement);
    this.scene = new Scene();
    this.camera = new PerspectiveCamera(35, 1, 1, 10000);
    this.scene.add(new HemisphereLight(0xffffff, 0x334455, 1.6));
    const key = new DirectionalLight(0xffffff, 1.6); key.position.set(1, 1.2, 2); this.camera.add(key);
    const rim = new DirectionalLight(0xbcd0ff, 0.7); rim.position.set(-2, 0.5, -1); this.camera.add(rim);
    this.scene.add(this.camera);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true; this.controls.enablePan = false;
    this.group = null; this.meshes = []; this.name = null; this.seeThrough = false;
    this.ray = new Raycaster(); this.ptr = new Vector2(); this.down = null;
    const el = this.renderer.domElement;
    el.addEventListener('pointerdown', e => { this.down = [e.clientX, e.clientY]; });
    el.addEventListener('pointerup', e => {
      if (!this.down || Math.hypot(e.clientX - this.down[0], e.clientY - this.down[1]) > 4) return;
      this.pick(e);
    });
    new ResizeObserver(() => this.resize()).observe(host);
    this.resize();
    // Draw only while the brain is on screen: a hidden tab or a brain scrolled away costs nothing (owner: no lag).
    this.onScreen = true;
    this.io = new IntersectionObserver(es => { this.onScreen = es[es.length - 1].isIntersecting; });
    this.io.observe(host);
    const loop = () => { this.raf = requestAnimationFrame(loop); if (!this.onScreen) return; this.controls.update(); this.renderer.render(this.scene, this.camera); };
    loop();
  }
  dispose() {                                         // several brains per page: free each WebGL context
    cancelAnimationFrame(this.raf); this.io.disconnect(); this.controls.dispose();
    this.meshes.forEach(m => { m.geometry.dispose(); m.material.dispose(); });
    this.renderer.dispose(); this.renderer.forceContextLoss(); this.renderer.domElement.remove();
  }
  resize() {
    const w = this.host.clientWidth || 600, h = this.host.clientHeight || 460;
    this.renderer.setSize(w, h, false); this.renderer.domElement.style.width = w + 'px'; this.renderer.domElement.style.height = h + 'px';
    this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
  }
  async show(name, lighting) {
    const data = await loadScene(name);
    if (this.name !== name) {
      if (this.group) { this.scene.remove(this.group); this.meshes.forEach(m => { m.geometry.dispose(); m.material.dispose(); }); }
      this.group = new Group(); this.meshes = [];
      for (const p of data.meta.parts) {
        const g = new BufferGeometry();
        g.setAttribute('position', new BufferAttribute(data.pos.subarray(p.v0 * 3, (p.v0 + p.nv) * 3), 3));
        const local = data.idx.subarray(p.i0, p.i0 + p.ni);
        g.setIndex(new BufferAttribute(local, 1));                 // indices are local to each part
        g.computeVertexNormals();
        const mat = new MeshStandardMaterial({roughness: 0.62, metalness: 0.02, side: DoubleSide});
        const mesh = new Mesh(g, mat); mesh.userData = {key: p.key, label: p.label, v0: p.v0};
        this.group.add(mesh); this.meshes.push(mesh);
      }
      this.scene.add(this.group);
      const box = new Box3().setFromObject(this.group), size = box.getSize(new Vector3()), c = box.getCenter(new Vector3());
      const r = Math.max(size.x, size.y, size.z);
      this.controls.target.copy(c);
      const view = new Vector3(0, 1, -0.45);   // from above, nose at the top, left on the left: like a scalp EEG map
      this.camera.position.copy(c).add(view.normalize().multiplyScalar(r * 2.1));
      this.camera.near = r / 50; this.camera.far = r * 20; this.camera.updateProjectionMatrix();
      this.name = name; this.data = data;
    }
    this.paint(lighting);
  }
  paint(lighting) {
    this.lighting = lighting || {};
    for (const m of this.meshes) {
      const {key} = m.userData;
      m.material.color = partColour(this.name, key, this.lighting[key]);
      const deep = DEEP.test(key);
      const ghost = this.seeThrough && !deep && !['cerebellum', 'brainstem'].includes(key);
      m.material.transparent = ghost; m.material.opacity = ghost ? 0.18 : 1; m.material.depthWrite = !ghost;
      m.renderOrder = ghost ? 2 : 1;
      m.material.emissive = new Color(this.selected === key ? 0x332a10 : 0x000000);
      m.material.needsUpdate = true;
    }
  }
  setSeeThrough(on) { this.seeThrough = on; this.paint(this.lighting); }
  pick(e) {
    const rect = this.renderer.domElement.getBoundingClientRect();
    this.ptr.set(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
    this.ray.setFromCamera(this.ptr, this.camera);
    const hits = this.ray.intersectObjects(this.meshes.filter(m => m.material.opacity > 0.5 || !m.material.transparent), false);
    if (!hits.length) return;
    const hit = hits[0], m = hit.object;
    const {key, label} = m.userData;
    this.selected = key; this.paint(this.lighting);
    this.onPick?.(this.name, key, label);
  }
  partLabel(key) { return this.data?.meta.parts.find(p => p.key === key)?.label || key; }
  partKeys() { return this.data?.meta.parts.map(p => p.key) || []; }
}

window.AtlasAnatomy3D = {AnatomyView, partColour};
window.dispatchEvent(new Event('atlas-anatomy3d-ready'));
