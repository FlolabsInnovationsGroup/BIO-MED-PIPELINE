/* The athlete's own body from their CT scan (owner 2026-12-20 02:18Z: "the CT scans are used to make an athlete body and
   if not the original one is used"). Loaded by v2/anat.js only when ATLAS_ANAT004 is on and the athlete has a scan.

   Draws the TotalSegmentator outlines of the athlete's own organs, bones, muscles and vessels (GET
   /api/v3/body3d/athletes/{id}/scan/shapes, made by backend/atlas/ct_scan.py) in its own canvas laid over the 3D body
   stage. The reference body underneath is not changed; "Reference body" hides this view again. Coordinates are the
   scan's millimetres (NIfTI RAS: +x right, +y front, +z up), shown with the head up and the front facing the viewer.
   Research only, not a diagnosis. */
import {
  WebGLRenderer, Scene, PerspectiveCamera, Color, HemisphereLight, DirectionalLight, BufferGeometry, BufferAttribute,
  Mesh, MeshStandardMaterial, Box3, Vector3, Vector2, Raycaster, DoubleSide, OrbitControls,
} from './vendor/three-atlas.min.js';

const GROUP = [
  [/vertebra|rib_|sternum|femur|hip_|humerus|scapula|clavicula|sacrum|skull|costal|patella|tibia|fibula/, 0xe8dcc0, 'Bone'],
  [/gluteus|iliopsoas|autochthon|muscle/, 0xb5473c, 'Muscle'],
  [/aorta|vena|artery|vein|portal|trunk|atrial_appendage/, 0x4a7bd1, 'Vessel'],
  [/lung/, 0xd9a0a8, 'Lung'],
  [/./, 0xc98a6b, 'Organ'],
];
export const groupOf = label => GROUP.find(([rx]) => rx.test(label));

export class ScanView {
  constructor(host, onPick) {
    this.host = host; this.onPick = onPick; this.meshes = [];
    this.renderer = new WebGLRenderer({antialias: true, alpha: true});
    this.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
    this.renderer.domElement.className = 'an-scan-canvas';
    host.append(this.renderer.domElement);
    this.scene = new Scene();
    this.scene.background = new Color(0x061224);
    this.scene.add(new HemisphereLight(0xffffff, 0x223344, 1.6));
    const sun = new DirectionalLight(0xffffff, 1.6); sun.position.set(300, 600, 900); this.scene.add(sun);
    this.camera = new PerspectiveCamera(35, 1, 1, 20000);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.addEventListener('change', () => this.render());
    this.ray = new Raycaster();
    this.renderer.domElement.addEventListener('click', e => this.pick(e));
    this.ro = new ResizeObserver(() => this.resize()); this.ro.observe(host);
  }
  load(doc) {
    for (const m of this.meshes) { this.scene.remove(m); m.geometry.dispose(); m.material.dispose(); }
    this.meshes = [];
    for (const [label, s] of Object.entries(doc.shapes || {})) {
      const v = s.v, p = new Float32Array(v.length);
      for (let i = 0; i < v.length; i += 3) { p[i] = -v[i]; p[i + 1] = v[i + 2]; p[i + 2] = v[i + 1]; }   // RAS -> screen
      const g = new BufferGeometry();
      g.setAttribute('position', new BufferAttribute(p, 3));
      g.setIndex(s.f); g.computeVertexNormals();
      const [, colour] = groupOf(label);
      const mat = new MeshStandardMaterial({color: colour, roughness: 0.6, metalness: 0.05, side: DoubleSide,
        transparent: !!s.touches_border, opacity: s.touches_border ? 0.35 : 1});
      const mesh = new Mesh(g, mat); mesh.userData = {label, region: s.body_region, cut: s.touches_border};
      this.scene.add(mesh); this.meshes.push(mesh);
    }
    this.fit();
  }
  fit() {
    const box = new Box3(); this.meshes.forEach(m => box.expandByObject(m));
    if (box.isEmpty()) return;
    const c = box.getCenter(new Vector3()), size = box.getSize(new Vector3()).length();
    this.controls.target.copy(c);
    this.camera.position.set(c.x, c.y, c.z + size * 1.4);
    this.camera.near = size / 100; this.camera.far = size * 20; this.camera.updateProjectionMatrix();
    this.controls.update(); this.resize();
  }
  highlight(region) {
    for (const m of this.meshes) m.material.emissive?.setHex(region && m.userData.region === region ? 0x334455 : 0x000000);
    this.render();
  }
  pick(e) {
    const r = this.renderer.domElement.getBoundingClientRect();
    this.ray.setFromCamera(new Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), this.camera);
    const hit = this.ray.intersectObjects(this.meshes)[0];
    if (hit) this.onPick?.(hit.object.userData);
  }
  resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight; if (!w || !h) return;
    this.renderer.setSize(w, h); this.camera.aspect = w / h; this.camera.updateProjectionMatrix(); this.render();
  }
  render() { this.renderer.render(this.scene, this.camera); }
  dispose() { this.ro.disconnect(); this.renderer.dispose(); this.renderer.domElement.remove(); }
}
