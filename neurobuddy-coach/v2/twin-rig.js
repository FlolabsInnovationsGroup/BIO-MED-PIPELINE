/* Digital twin rig (owner 2026-12-21 21:11Z): how the CURRENT 3D Analysis Buddy body (Human Atlas, BodyParts3D 4.0)
   is cut into moving segments, and where each segment sits in one frame. Plain functions, no three.js and no page, so
   the same file runs in the browser (v2/twin.js) and in node for checks.

   Nothing here measures the athlete. The angles come from the server (backend/atlas/twin.py, known-answer tested);
   this file only turns the reference body's parts to those angles:
   - every limb and skull bone moves whole with one segment, chosen by name (the server's bone rules); other bones
     (spine, ribs, pelvis) follow the vertex rule below, where they almost all fall on the trunk;
   - every other vertex (skin, muscle, vessels, nerves, organs) follows the nearest segment's capsule, measured in
     capsule radii, and is blended 50/50..100/0 with the next one only where a parent and child segment meet (hip,
     knee, ankle, shoulder, elbow, neck), so joints bend instead of tearing;
   - all turns are about the left-right axis (one side camera sees only the sagittal plane). */

export const DEG = Math.PI / 180;
const LIMBS = new Set(['thigh', 'shank', 'foot', 'upperarm', 'forearm']);
const BLEND = 0.45;           // capsule-radius difference under which two touching segments share a vertex

export function order(rig) {  // parents before children
  const out = [], seen = new Set(), segs = rig.segments;
  const visit = s => { if (seen.has(s)) return; const p = segs[s].parent; if (p) visit(p); seen.add(s); out.push(s); };
  Object.keys(segs).forEach(visit);
  return out;
}

// whole words only: 'tibia' is a bone, 'tibialis anterior' is a muscle (the model files some muscles and the
// iliotibial tract under the skeletal system, so the name decides, not the system)
const wordRe = new Map();
export function boneKind(rig, name) {
  const low = name.toLowerCase();
  for (const [kind, words] of rig.bone_rules) {
    if (words.some(w => { if (!wordRe.has(w)) wordRe.set(w, new RegExp(`\\b${w}\\b`)); return wordRe.get(w).test(low); })) return kind;
  }
  return null;
}

// distance from p to the capsule of segment g, in that capsule's radii (torso: flatter front-to-back, 0.12 m deep)
function score(g, x, y, z) {
  const [a, b] = g.capsule;
  const ax = b[0] - a[0], ay = b[1] - a[1], az = b[2] - a[2];
  const L2 = ax * ax + ay * ay + az * az;
  let t = ((x - a[0]) * ax + (y - a[1]) * ay + (z - a[2]) * az) / L2;
  t = t < 0 ? 0 : t > 1 ? 1 : t;
  const dx = x - (a[0] + t * ax), dy = y - (a[1] + t * ay), dz = z - (a[2] + t * az);
  if (g.kind === 'torso') return Math.sqrt((dx / g.radius) ** 2 + (dy / g.radius) ** 2 + (dz / 0.12) ** 2);
  return Math.sqrt(dx * dx + dy * dy + dz * dz) / g.radius;
}
function allowed(g, x) {      // a left limb never takes a vertex right of the midline (left = +x), and the other way round
  if (!g.side) return true;
  return g.side === 'l' ? x > -0.005 : x < 0.005;
}
function touching(rig, a, b) { const s = rig.segments; return s[a].parent === b || s[b].parent === a; }

export function nearest(rig, names, x, y, z) {
  let i1 = -1, i2 = -1, s1 = Infinity, s2 = Infinity;
  for (let i = 0; i < names.length; i++) {
    const g = rig.segments[names[i]];
    if (!allowed(g, x)) continue;
    const s = score(g, x, y, z);
    if (s < s1) { i2 = i1; s2 = s1; i1 = i; s1 = s; } else if (s < s2) { i2 = i; s2 = s; }
  }
  return [i1, s1, i2, s2];
}

/* One part's vertices -> segA, segB (indices into names), segW (0..255, weight of segA).
   part: {name, system, bounds}; pos: Float32Array of xyz. */
export function assignPart(rig, names, part, pos, segA, segB, segW, offset) {
  const n = pos.length / 3;
  const kind = part.system === 'skeletal' ? boneKind(rig, part.name) : null;
  if (kind) {                                       // a named bone moves whole
    const c = part.bounds[0].map((v, k) => (v + part.bounds[1][k]) / 2);
    const low = part.name.toLowerCase();
    const side = /\bleft\b/.test(low) ? 'l' : /\bright\b/.test(low) ? 'r' : (c[0] >= 0 ? 'l' : 'r');
    const i = names.indexOf(LIMBS.has(kind) ? `${kind}_${side}` : kind);
    segA.fill(i, offset, offset + n); segB.fill(i, offset, offset + n); segW.fill(255, offset, offset + n);
    return;
  }
  for (let v = 0; v < n; v++) {
    const x = pos[v * 3], y = pos[v * 3 + 1], z = pos[v * 3 + 2];
    const [i1, s1, i2, s2] = nearest(rig, names, x, y, z);
    segA[offset + v] = i1;
    if (i2 >= 0 && s2 - s1 < BLEND && touching(rig, names[i1], names[i2])) {
      segB[offset + v] = i2;
      segW[offset + v] = Math.round(255 * (0.5 + 0.5 * (s2 - s1) / BLEND));
    } else { segB[offset + v] = i1; segW[offset + v] = 255; }
  }
}

const rotX = (v, a) => { const c = Math.cos(a), s = Math.sin(a); return [v[0], v[1] * c - v[2] * s, v[1] * s + v[2] * c]; };
const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];

/* Angles of one frame ({segment: degrees or null}) -> per segment {alpha (radians about x), world pivot}.
   An untracked segment (null) keeps its resting pose relative to its parent. Video angles are measured from straight
   down (limbs) or straight up (torso, head), forward positive; the body faces +z, so a forward swing of a down-pointing
   segment is a negative turn about x and of an up-pointing one a positive turn. */
export function pose(rig, seq, angles) {
  const out = {};
  for (const s of seq) {
    const g = rig.segments[s], p = g.parent ? out[g.parent] : null;
    const a = angles?.[s];
    let alpha;
    if (a === null || a === undefined || !Number.isFinite(a)) alpha = p ? p.alpha : 0;
    else { const d = (a - g.rest_deg) * DEG; alpha = g.way === 'down' ? -d : d; }
    const world = p ? add(rotX(sub(g.pivot, rig.segments[g.parent].pivot), p.alpha), p.world) : g.pivot.slice();
    out[s] = {alpha, world};
  }
  return out;
}
export function place(rig, g, P, point) {          // where a rest-pose point of segment g ends up
  return add(rotX(sub(point, rig.segments[g].pivot), P[g].alpha), P[g].world);
}
/* The hand's turn (display assumption from the server, never measured): the forearm twists about the line elbow ->
   wrist, nothing at the elbow, the full turn from the wrist on, like the radius crossing over the ulna. Turning the
   palm in goes thumb forward first, so left and right turn opposite ways. The vertex shader in twin.js does the same. */
export function twistAngle(g, pronationDeg) {
  return g.twist_end ? (g.side === 'r' ? -1 : 1) * (pronationDeg || 0) * DEG : 0;
}
export function twist(g, angle, p) {
  if (!angle || !g.twist_end) return p;
  const d = sub(g.twist_end, g.pivot), v = sub(p, g.pivot), dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const L = Math.sqrt(dot(d, d)), k = d.map(c => c / L), along = dot(v, k);
  const a = angle * Math.min(1, Math.max(0, along / L)), c = Math.cos(a), s = Math.sin(a);
  const x = [k[1] * v[2] - k[2] * v[1], k[2] * v[0] - k[0] * v[2], k[0] * v[1] - k[1] * v[0]];
  return add(v.map((q, i) => q * c + x[i] * s + k[i] * along * (1 - c)), g.pivot);
}
// The camera stands on the side the video was filmed from, so the body faces the same way as the athlete beside it:
// facing right = seen from their right (-x), facing left = seen from their left (+x).
export function cameraSide(facing) { return facing === 'right' ? -1 : 1; }
export function lowestFoot(rig, P) {               // lowest of heel, toe and ankle on both feet
  let low = Infinity;
  for (const side of ['l', 'r']) {
    const f = `foot_${side}`; if (!P[f]) continue;
    for (const pt of [...rig.segments[f].capsule, rig.segments[f].pivot]) low = Math.min(low, place(rig, f, P, pt)[1]);
  }
  return low;
}

/* Root height per sport: 'ground' keeps the lower foot on the floor every frame (lifting), 'bounce' sets the feet on
   the floor on average and adds the tracked rise and fall of the pelvis (running), 'seated' and 'prone' hold the
   pelvis still (cycling at standing hip height; swimming lowered to 0.4 m so the face-down body floats near the floor). */
export function rootOffsets(rig, seq, motion) {
  const f = motion.frames, n = f.t.length, restLow = lowestFoot(rig, pose(rig, seq, {}));
  const leg = rig.segments.thigh_l.pivot[1] - rig.segments.foot_l.pivot[1];
  const lock = new Float32Array(n);
  for (let i = 0; i < n; i++) lock[i] = restLow - lowestFoot(rig, pose(rig, seq, frameAngles(f, i)));
  const out = new Float32Array(n);
  if (motion.placement === 'ground') return lock;
  if (motion.placement === 'prone') return out.fill(0.4 - rig.segments.torso.pivot[1]);
  if (motion.placement === 'bounce') {
    const sorted = Array.from(lock).sort((a, b) => a - b), base = sorted[Math.floor(n / 2)] || 0;
    for (let i = 0; i < n; i++) out[i] = base + (f.lift?.[i] ?? 0) * leg;
  }
  return out;
}
export function frameAngles(f, i) {
  const o = {}; for (const [k, v] of Object.entries(f.angles)) o[k] = v[i]; return o;
}
// angles between two frames; a jump of more than 180° is taken the short way round (swimming arms)
export function lerpAngles(f, i, u) {
  const o = {}, j = Math.min(i + 1, f.t.length - 1);
  for (const [k, v] of Object.entries(f.angles)) {
    const a = v[i], b = v[j];
    if (a === null || b === null) { o[k] = u < 0.5 ? a : b; continue; }
    let d = b - a; if (d > 180) d -= 360; if (d < -180) d += 360;
    o[k] = a + d * u;
  }
  return o;
}
export function frameAt(t, ts) {                    // last frame at or before t, and how far towards the next
  let lo = 0, hi = ts.length - 1;
  if (t <= ts[0]) return [0, 0];
  if (t >= ts[hi]) return [hi, 0];
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (ts[m] <= t) lo = m; else hi = m; }
  return [lo, (t - ts[lo]) / (ts[lo + 1] - ts[lo] || 1)];
}
