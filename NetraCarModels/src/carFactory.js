// NetraInno HyperDrive - procedural car body generator.
//
// Every car is built from a small set of numbers (see models.js): overall
// dimensions, a side-profile for the lower body, a side-profile for the
// greenhouse (cabin glass + roof), and a handful of styling flags. Nothing is
// modelled by hand, so each design is original and can be tweaked freely.
//
// Coordinate system: +X = forward, +Y = up, +Z = car's left. Units are metres.
// Normalised station t runs 0 (front bumper) .. 1 (rear bumper).

import * as THREE from 'three';

const PI = Math.PI;
const sgn = (v) => (v < 0 ? -1 : 1);
const spow = (v, p) => sgn(v) * Math.pow(Math.abs(v), p);
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const lerp = (a, b, k) => a + (b - a) * k;

// Monotone cubic (Fritsch-Carlson) interpolation through [t, value] points.
function monotone(points) {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const n = xs.length;
  const d = [];
  const m = new Array(n).fill(0);
  for (let i = 0; i < n - 1; i++) d.push((ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]));
  m[0] = d[0];
  m[n - 1] = d[n - 2];
  for (let i = 1; i < n - 1; i++) m[i] = d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (d[i] === 0) { m[i] = 0; m[i + 1] = 0; continue; }
    const a = m[i] / d[i];
    const b = m[i + 1] / d[i];
    const s = a * a + b * b;
    if (s > 9) {
      const k = 3 / Math.sqrt(s);
      m[i] = k * a * d[i];
      m[i + 1] = k * b * d[i];
    }
  }
  return (x) => {
    if (x <= xs[0]) return ys[0];
    if (x >= xs[n - 1]) return ys[n - 1];
    let i = 0;
    while (x > xs[i + 1]) i++;
    const h = xs[i + 1] - xs[i];
    const u = (x - xs[i]) / h;
    const h00 = 2 * u ** 3 - 3 * u ** 2 + 1;
    const h10 = u ** 3 - 2 * u ** 2 + u;
    const h01 = -2 * u ** 3 + 3 * u ** 2;
    const h11 = u ** 3 - u ** 2;
    return h00 * ys[i] + h10 * h * m[i] + h01 * ys[i + 1] + h11 * h * m[i + 1];
  };
}

// Builds an indexed grid surface from a point function f(i, j) -> Vector3.
function gridGeometry(nu, nv, f, { wrapV = false } = {}) {
  const pos = [];
  const uv = [];
  const cols = wrapV ? nv : nv + 1;
  for (let i = 0; i <= nu; i++) {
    for (let j = 0; j < cols; j++) {
      const p = f(i / nu, j / nv);
      pos.push(p.x, p.y, p.z);
      uv.push(i / nu, j / nv);
    }
  }
  const idx = [];
  for (let i = 0; i < nu; i++) {
    for (let j = 0; j < nv; j++) {
      const j1 = wrapV ? (j + 1) % nv : j + 1;
      const a = i * cols + j;
      const b = (i + 1) * cols + j;
      const c = (i + 1) * cols + j1;
      const d = i * cols + j1;
      idx.push(a, d, b, b, d, c); // outward-facing for (u along -X, v counter-clockwise)
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  g.setIndex(idx);
  g.computeVertexNormals();
  return g;
}

export function createMaterials(spec, paintHex) {
  const paint = new THREE.MeshPhysicalMaterial({
    name: 'Paint',
    color: new THREE.Color(paintHex ?? spec.paint),
    metalness: 0.55,
    roughness: 0.32,
    clearcoat: 1,
    clearcoatRoughness: 0.06,
  });
  return {
    paint,
    glass: new THREE.MeshPhysicalMaterial({ name: 'Glass', color: 0x0a0e13, metalness: 0.1, roughness: 0.04, clearcoat: 1 }),
    gloss: new THREE.MeshPhysicalMaterial({ name: 'GlossBlack', color: 0x0c0c0e, metalness: 0.3, roughness: 0.18, clearcoat: 1 }),
    trim: new THREE.MeshStandardMaterial({ name: 'MatteTrim', color: 0x18191b, metalness: 0.1, roughness: 0.75 }),
    chrome: new THREE.MeshStandardMaterial({ name: 'Chrome', color: 0xe6e8ec, metalness: 1, roughness: 0.12 }),
    rubber: new THREE.MeshStandardMaterial({ name: 'Tyre', color: 0x141414, metalness: 0, roughness: 0.92 }),
    rim: new THREE.MeshStandardMaterial({ name: 'Rim', color: new THREE.Color(spec.rimColor ?? 0xb9bec6), metalness: 0.9, roughness: 0.28 }),
    rimDark: new THREE.MeshStandardMaterial({ name: 'RimInner', color: 0x26282c, metalness: 0.6, roughness: 0.5 }),
    disc: new THREE.MeshStandardMaterial({ name: 'BrakeDisc', color: 0x6d6f73, metalness: 0.9, roughness: 0.45 }),
    caliper: new THREE.MeshStandardMaterial({ name: 'Caliper', color: new THREE.Color(spec.caliper ?? 0x2c2e33), metalness: 0.3, roughness: 0.4 }),
    headlamp: new THREE.MeshStandardMaterial({ name: 'NetraEyeLED', color: 0xffffff, emissive: 0xcfe9ff, emissiveIntensity: 2.2 }),
    accent: new THREE.MeshStandardMaterial({ name: 'AccentLED', color: 0xffffff, emissive: new THREE.Color(spec.accentLight ?? 0x5fd0ff), emissiveIntensity: 1.6 }),
    taillamp: new THREE.MeshStandardMaterial({ name: 'TailLED', color: 0x550000, emissive: 0xff1626, emissiveIntensity: 2.0 }),
  };
}

// ---------------------------------------------------------------------------
// Body description: turns a model spec into queryable profile functions.
// ---------------------------------------------------------------------------
function describeBody(spec) {
  const L = spec.length;
  const hw = spec.width / 2;
  const xOf = (t) => L / 2 - t * L;
  const tOf = (x) => (L / 2 - x) / L;
  const xF = L / 2 - spec.frontOverhang;
  const xR = xF - spec.wheelbase;
  const wheelR = spec.wheelRadius;
  const archR = wheelR * (spec.archScale ?? 1.13);

  const lowerTop = monotone(spec.lowerTop);
  const roofTop = monotone(spec.roof);
  const tCowl = spec.roof[0][0];
  const tRear = spec.roof[spec.roof.length - 1][0];
  const n = spec.boxiness ?? 4.5; // lower body superellipse exponent
  const ng = spec.glassRound ?? 2.6;
  const tumble = spec.tumblehome ?? 0.78;
  const ef = spec.noseRound ?? 0.045;
  const er = spec.tailRound ?? 0.035;

  const pf = spec.planFront ?? 0.1; // plan-view narrowing at nose
  const pr = spec.planRear ?? 0.06;
  const halfW = (t) => {
    let k = 1;
    if (t < 0.22) k -= pf * Math.pow(1 - t / 0.22, 2);
    if (t > 0.8) k -= pr * Math.pow((t - 0.8) / 0.2, 2);
    return hw * k;
  };

  const endScale = (t) => {
    if (t < ef) { const u = 1 - t / ef; return Math.sqrt(Math.max(0, 1 - u * u)); }
    if (t > 1 - er) { const u = 1 - (1 - t) / er; return Math.sqrt(Math.max(0, 1 - u * u)); }
    return 1;
  };

  // Fender bulge: raises the outer edges of the body around each axle.
  const fenderRise = spec.fenderRise ?? 0;
  const fender = (t) => {
    if (!fenderRise) return 0;
    const x = xOf(t);
    const s = wheelR * 1.5;
    return fenderRise * (Math.exp(-(((x - xF) / s) ** 2)) + Math.exp(-(((x - xR) / s) ** 2)));
  };

  const clearance = spec.clearance;
  const baseBottom = monotone([
    [0, clearance + (spec.approachRise ?? 0.12)],
    [0.12, clearance],
    [0.88, clearance],
    [1, clearance + (spec.departRise ?? 0.14)],
  ]);
  // Height of the wheel-arch opening at station t (0 where there is no arch).
  const archY = (t) => {
    const x = xOf(t);
    let y = 0;
    for (const xa of [xF, xR]) {
      const dx = x - xa;
      if (Math.abs(dx) < archR) y = Math.max(y, wheelR + Math.sqrt(archR * archR - dx * dx));
    }
    return y ? Math.min(y, lowerTop(t) + fender(t) - 0.08) : 0;
  };
  const bottom = baseBottom;

  const section = (t) => {
    const bot = bottom(t);
    const top = lowerTop(t);
    const e = endScale(t);
    return { bot, top, e, cy: (bot + top) / 2, hh: ((top - bot) / 2) * e, w: halfW(t) * e };
  };

  // Lower body point for station t and angle a (0 = +Z side, PI/2 = top).
  const lowerPoint = (t, a, out = new THREE.Vector3()) => {
    const s = section(t);
    const z = s.w * spow(Math.cos(a), 2 / n);
    let y = s.cy + s.hh * spow(Math.sin(a), 2 / n);
    if (Math.sin(a) > 0 && s.w > 0) y += fender(t) * s.e * Math.pow(Math.abs(z) / s.w, 3) * Math.pow(Math.sin(a), 0.6);
    // Wheel arches: flatten everything below the arch line into the wheel-well roof.
    const ay = archY(t);
    if (ay && y < ay) y = ay;
    return out.set(xOf(t), y, z);
  };

  // Lower body half-width at a given height (ignores fender bulge).
  const halfWidthAtY = (t, y) => {
    const s = section(t);
    if (s.hh <= 0) return 0;
    const k = Math.abs((y - s.cy) / s.hh);
    if (k >= 1) return 0;
    return s.w * Math.pow(1 - Math.pow(k, n), 1 / n);
  };

  const glassBase = (t) => lowerTop(t) - 0.035;
  const greenhousePoint = (t, a, scale = 1, out = new THREE.Vector3()) => {
    const base = glassBase(t);
    const roof = Math.max(base, roofTop(t));
    const wb = halfWidthAtY(t, base) * 0.985;
    const u = Math.pow(Math.abs(Math.sin(a)), 2 / ng);
    const y = base + (roof - base) * u * scale + (scale - 1) * 0.5;
    const w = wb * (1 - (1 - tumble) * u) * scale;
    return out.set(xOf(t), y, w * spow(Math.cos(a), 2 / ng));
  };

  // X coordinate of the front (end = 'front') or rear surface at lateral z / height y.
  const endX = (end, z, y) => {
    const steps = 400;
    for (let i = 0; i <= steps; i++) {
      const tt = end === 'front' ? (i / steps) * 0.3 : 1 - (i / steps) * 0.3;
      if (halfWidthAtY(tt, y) >= Math.abs(z)) return xOf(tt);
    }
    return xOf(end === 'front' ? 0.3 : 0.7);
  };

  return {
    spec, L, hw, xOf, tOf, xF, xR, wheelR, archR, lowerTop, roofTop, tCowl, tRear,
    halfW, section, lowerPoint, archY, baseBottom, halfWidthAtY, greenhousePoint, glassBase, endX, fender, bottom,
  };
}

// ---------------------------------------------------------------------------
// Part builders
// ---------------------------------------------------------------------------
function mesh(geo, mat, name) {
  const m = new THREE.Mesh(geo, mat);
  m.name = name;
  m.castShadow = true;
  m.receiveShadow = true;
  return m;
}

function lowerBody(B, mat, { t0 = 0, t1 = 1, a0 = 0, a1 = 2 * PI, scale = 1, nu = 220, nv = 64, name = 'Body' } = {}) {
  const full = a0 === 0 && a1 === 2 * PI;
  const tmp = new THREE.Vector3();
  const geo = gridGeometry(nu, nv, (u, v) => {
    const t = lerp(t0, t1, u);
    const p = B.lowerPoint(t, lerp(a0, a1, v), tmp).clone();
    if (scale !== 1) {
      const s = B.section(t);
      p.z *= scale;
      p.y = s.cy + (p.y - s.cy) * scale;
    }
    return p;
  }, { wrapV: full });
  return mesh(geo, mat, name);
}

// Narrow inner tub that closes the wheel wells behind the tyres.
function wheelWellCore(B, mat, tyreWidth) {
  const geo = gridGeometry(160, 32, (u, v) => {
    const t = lerp(0.03, 0.97, u);
    const a = v * 2 * PI;
    const s = B.section(t);
    const top = Math.min(s.top - 0.06, Math.max(B.archY(t), s.cy) + 0.02);
    const bot = s.bot + 0.02;
    const cy = (bot + top) / 2;
    const hh = (top - bot) / 2;
    const w = Math.max(0.2, B.halfW(t) - tyreWidth - 0.05);
    return new THREE.Vector3(B.xOf(t), cy + hh * spow(Math.sin(a), 0.4), w * spow(Math.cos(a), 0.4));
  }, { wrapV: true });
  return mesh(geo, mat, 'WheelWells');
}

function greenhouse(B, mat, { t0, t1, a0 = 0, a1 = PI, scale = 1, nu = 120, nv = 48, name = 'Greenhouse' } = {}) {
  t0 = t0 ?? B.tCowl;
  t1 = t1 ?? B.tRear;
  const geo = gridGeometry(nu, nv, (u, v) => B.greenhousePoint(lerp(t0, t1, u), lerp(a0, a1, v), scale));
  return mesh(geo, mat, name);
}

// Usable half-width across the nose / tail at height y (keeps details on the end face).
function endHalfWidth(B, end, y) {
  return B.halfWidthAtY(end === 'front' ? 0.1 : 0.92, y) * 0.94;
}

// A patch that hugs the nose or tail between lateral +-zw and heights y0..y1.
function endPatch(B, end, mat, { zw, y0, y1, off = 0.006, name }) {
  const sign = end === 'front' ? 1 : -1;
  const geo = gridGeometry(24, 8, (u, v) => {
    const y = lerp(y0, y1, v);
    const zm = Math.min(zw, endHalfWidth(B, end, y));
    const z = lerp(-zm, zm, u);
    return new THREE.Vector3(B.endX(end, z, y) + sign * off, y, z);
  });
  if (end === 'rear') geo.index.array.reverse();
  geo.computeVertexNormals();
  return mesh(geo, mat, name);
}

// Light strip that follows the nose / tail surface. z0/z1 are fractions (-1..1)
// of the usable end-face width at that height.
function endStrip(B, end, mat, { y, z0, z1, radius = 0.012, off = 0.004, name }) {
  const sign = end === 'front' ? 1 : -1;
  const zm = endHalfWidth(B, end, y);
  const pts = [];
  for (let i = 0; i <= 24; i++) {
    const z = lerp(z0, z1, i / 24) * zm;
    pts.push(new THREE.Vector3(B.endX(end, z, y) + sign * off, y, z));
  }
  const curve = new THREE.CatmullRomCurve3(pts);
  return mesh(new THREE.TubeGeometry(curve, 48, radius, 10, false), mat, name);
}

function emblem(materials, scale = 1) {
  // Netra "eye" emblem: an almond ring with a pupil.
  const g = new THREE.Group();
  g.name = 'NetraEmblem';
  const ring = mesh(new THREE.TorusGeometry(0.045, 0.006, 8, 40), materials.chrome, 'EmblemRing');
  ring.scale.set(1, 0.5, 1);
  const pupil = mesh(new THREE.SphereGeometry(0.016, 16, 12), materials.accent, 'EmblemPupil');
  pupil.scale.set(1, 1, 0.5);
  g.add(ring, pupil);
  g.rotation.y = PI / 2;
  g.scale.setScalar(scale);
  return g;
}

function wheel(B, materials, side, axle) {
  const spec = B.spec;
  const R = B.wheelR;
  const tw = spec.tyreWidth;
  const rimR = R * (spec.rimRatio ?? 0.68);
  const g = new THREE.Group();
  g.name = `Wheel_${axle}_${side > 0 ? 'L' : 'R'}`;

  // Tyre: lathe of a rounded rectangle, axis along Z.
  const prof = [];
  const steps = 10;
  const rr = Math.min(tw * 0.3, (R - rimR) * 0.45);
  prof.push(new THREE.Vector2(rimR, -tw / 2));
  for (let i = 0; i <= steps; i++) {
    const a = -PI / 2 + (i / steps) * (PI / 2);
    prof.push(new THREE.Vector2(R - rr + rr * Math.cos(a), -tw / 2 + rr + rr * Math.sin(a)));
  }
  for (let i = 0; i <= steps; i++) {
    const a = (i / steps) * (PI / 2);
    prof.push(new THREE.Vector2(R - rr + rr * Math.cos(a), tw / 2 - rr + rr * Math.sin(a)));
  }
  prof.push(new THREE.Vector2(rimR, tw / 2));
  const tyreGeo = new THREE.LatheGeometry(prof, 64);
  tyreGeo.rotateX(PI / 2);
  g.add(mesh(tyreGeo, materials.rubber, 'Tyre'));

  // Barrel + face
  const barrel = new THREE.CylinderGeometry(rimR, rimR, tw * 0.92, 48, 1, true);
  barrel.rotateX(PI / 2);
  g.add(mesh(barrel, materials.rimDark, 'RimBarrel'));
  const faceZ = tw * 0.42;
  const lip = mesh(new THREE.TorusGeometry(rimR * 0.98, 0.012, 8, 56), materials.rim, 'RimLip');
  lip.position.z = faceZ;
  g.add(lip);
  const back = new THREE.CircleGeometry(rimR * 0.97, 48);
  const backM = mesh(back, materials.rimDark, 'RimBack');
  backM.position.z = faceZ - 0.06;
  g.add(backM);

  // Brake disc and caliper
  const disc = new THREE.CylinderGeometry(rimR * 0.78, rimR * 0.78, 0.028, 40);
  disc.rotateX(PI / 2);
  const discM = mesh(disc, materials.disc, 'BrakeDisc');
  discM.position.z = faceZ - 0.09;
  g.add(discM);
  const cal = mesh(new THREE.BoxGeometry(0.12, rimR * 0.42, 0.06), materials.caliper, 'Caliper');
  cal.position.set(axle === 'F' ? -rimR * 0.55 : rimR * 0.55, rimR * 0.35, faceZ - 0.07);
  g.add(cal);

  const style = spec.rimStyle ?? 'spoke5';
  const hub = mesh(new THREE.CylinderGeometry(rimR * 0.16, rimR * 0.18, 0.05, 24).rotateX(PI / 2), materials.rim, 'Hub');
  hub.position.z = faceZ - 0.01;
  g.add(hub);
  const cap = emblem(materials, 0.55);
  cap.rotation.y = 0;
  cap.position.z = faceZ + 0.018;
  g.add(cap);

  if (style === 'aero') {
    const disk = new THREE.CylinderGeometry(rimR * 0.96, rimR * 0.96, 0.02, 48);
    disk.rotateX(PI / 2);
    const dm = mesh(disk, materials.rim, 'AeroCover');
    dm.position.z = faceZ - 0.012;
    g.add(dm);
    for (let i = 0; i < 6; i++) {
      const slot = mesh(new THREE.BoxGeometry(rimR * 0.5, 0.018, 0.024), materials.gloss, 'AeroSlot');
      const a = (i / 6) * 2 * PI;
      slot.position.set(Math.cos(a) * rimR * 0.62, Math.sin(a) * rimR * 0.62, faceZ);
      slot.rotation.z = a + 0.5;
      g.add(slot);
    }
  } else {
    const count = { spoke5: 5, spoke10: 10, turbine: 14, offroad: 6, twin: 6 }[style] ?? 5;
    const width = { spoke5: 0.065, spoke10: 0.03, turbine: 0.022, offroad: 0.08, twin: 0.024 }[style] ?? 0.05;
    const len = rimR * 0.82;
    for (let i = 0; i < count; i++) {
      const a = (i / count) * 2 * PI;
      const arms = style === 'twin' ? [-0.09, 0.09] : [0];
      for (const da of arms) {
        const sp = mesh(new THREE.BoxGeometry(len, width, 0.035), materials.rim, 'Spoke');
        const aa = a + da;
        sp.position.set(Math.cos(aa) * (len / 2 + rimR * 0.12), Math.sin(aa) * (len / 2 + rimR * 0.12), faceZ - 0.012);
        sp.rotation.z = aa + (style === 'turbine' ? 0.35 : 0);
        g.add(sp);
      }
    }
    if (style === 'offroad') {
      const ring = mesh(new THREE.TorusGeometry(rimR * 0.9, 0.02, 8, 48), materials.rim, 'BeadlockRing');
      ring.position.z = faceZ;
      g.add(ring);
    }
  }

  if (side < 0) g.rotation.y = PI; // face outward on the right side
  const x = axle === 'F' ? B.xF : B.xR;
  const sectionY = R;
  const z = side * (B.halfW(B.tOf(x)) - tw / 2 + (spec.wheelPoke ?? 0.0));
  g.position.set(x, sectionY, z);
  return g;
}

function mirror(B, materials, side) {
  const spec = B.spec;
  const t = B.tCowl + (spec.mirrorOffset ?? 0.035);
  const base = B.glassBase(t);
  const zg = B.halfWidthAtY(t, base) * 0.96;
  const g = new THREE.Group();
  g.name = `Mirror_${side > 0 ? 'L' : 'R'}`;
  const head = mesh(new THREE.SphereGeometry(1, 24, 16), materials[spec.mirrorMat ?? 'paint'], 'MirrorHead');
  head.scale.set(0.07, 0.065, 0.12);
  head.position.set(0, 0.1, side * 0.16);
  const glass = mesh(new THREE.CircleGeometry(1, 24), materials.glass, 'MirrorGlass');
  glass.scale.set(0.055, 0.05, 1);
  glass.rotation.y = -PI / 2;
  glass.position.set(-0.072, 0.1, side * 0.16);
  const arm = mesh(new THREE.BoxGeometry(0.06, 0.03, 0.14), materials.trim, 'MirrorArm');
  arm.position.set(0.0, 0.06, side * 0.08);
  g.add(head, glass, arm);
  g.position.set(B.xOf(t), base, side * zg);
  return g;
}

function doorHandles(B, materials, tList) {
  const out = [];
  const y = B.spec.handleY ?? (B.glassBase(0.5) - 0.09);
  for (const t of tList) {
    for (const side of [1, -1]) {
      const z = B.halfWidthAtY(t, y);
      const h = mesh(new THREE.CapsuleGeometry(0.011, 0.13, 4, 8), materials[B.spec.handleMat ?? 'chrome'], 'DoorHandle');
      h.rotation.z = PI / 2;
      h.position.set(B.xOf(t), y, side * (z + 0.002));
      out.push(h);
    }
  }
  return out;
}

function sideLine(B, mat, { t0, t1, y, radius = 0.006, name = 'SideLine' }) {
  const parts = [];
  for (const side of [1, -1]) {
    const pts = [];
    for (let i = 0; i <= 40; i++) {
      const t = lerp(t0, t1, i / 40);
      const yy = typeof y === 'function' ? y(t) : y;
      if (B.halfWidthAtY(t, yy) < B.halfW(t) * 0.6) continue;
      pts.push(new THREE.Vector3(B.xOf(t), yy, side * (B.halfWidthAtY(t, yy) + 0.002)));
    }
    if (pts.length < 2) continue;
    parts.push(mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 80, radius, 6, false), mat, name));
  }
  return parts;
}

// ---------------------------------------------------------------------------
// Main entry
// ---------------------------------------------------------------------------
export function buildCar(spec, { paint } = {}) {
  const B = describeBody(spec);
  const M = createMaterials(spec, paint);
  const car = new THREE.Group();
  car.name = `NetraInno_HyperDrive_${spec.name}`;
  car.userData = { brand: 'NetraInno HyperDrive', model: spec.name, segment: spec.segment };

  // --- Body shell
  car.add(lowerBody(B, M.paint, { name: 'BodyShell' }));
  car.add(wheelWellCore(B, M.trim, spec.tyreWidth));
  if (spec.cladding) {
    // Matte protective cladding along the bottom (SUVs, pickups, crossovers)
    car.add(lowerBody(B, M.trim, { a0: PI * 1.0, a1: PI * 2.0, scale: 1.006, nv: 40, name: 'Cladding' }));
  } else {
    car.add(lowerBody(B, M.gloss, { a0: PI * 1.3, a1: PI * 1.7, scale: 1.004, nv: 16, name: 'SideSkirt' }));
  }

  // --- Greenhouse: glass + roof + pillars
  car.add(greenhouse(B, M.glass, { name: 'Glass' }));
  const tWsTop = spec.windshieldTop;
  const tRoofEnd = spec.roofEnd;
  const roofMat = M[spec.roofMat ?? 'paint'];
  const ra = spec.roofSpan ?? 0.3; // roof panel angular half-gap
  car.add(greenhouse(B, roofMat, { t0: tWsTop, t1: tRoofEnd, a0: PI * ra, a1: PI * (1 - ra), scale: 1.012, name: 'Roof' }));
  const pillarMat = M[spec.pillarMat ?? spec.roofMat ?? 'paint'];
  for (const [a0, a1] of [[ra - 0.05, ra + 0.01], [1 - ra - 0.01, 1 - ra + 0.05]]) {
    car.add(greenhouse(B, pillarMat, { t0: B.tCowl + 0.004, t1: tWsTop + 0.01, a0: PI * a0, a1: PI * a1, scale: 1.01, nu: 60, nv: 6, name: 'APillar' }));
  }
  for (const tb of spec.bPillars ?? []) {
    for (const [a0, a1] of [[0, ra + 0.01], [1 - ra - 0.01, 1]]) {
      car.add(greenhouse(B, M.gloss, { t0: tb - 0.007, t1: tb + 0.007, a0: PI * a0, a1: PI * a1, scale: 1.01, nu: 4, nv: 20, name: 'BPillar' }));
    }
  }
  if (spec.cPillar) {
    const [c0, c1] = spec.cPillar;
    for (const [a0, a1] of [[0, ra + 0.01], [1 - ra - 0.01, 1]]) {
      car.add(greenhouse(B, pillarMat, { t0: c0, t1: c1, a0: PI * a0, a1: PI * a1, scale: 1.01, nu: 40, nv: 20, name: 'CPillar' }));
    }
  }

  // --- Wheels
  for (const axle of ['F', 'R']) for (const side of [1, -1]) car.add(wheel(B, M, side, axle));
  if (spec.archTrim) {
    for (const x of [B.xF, B.xR]) {
      for (const side of [1, -1]) {
        const tor = mesh(new THREE.TorusGeometry(B.archR + 0.02, 0.035, 8, 40, PI), M.trim, 'ArchFlare');
        const t = B.tOf(x);
        tor.position.set(x, B.wheelR, side * (B.halfW(t) - 0.02));
        tor.scale.z = 1.6;
        car.add(tor);
      }
    }
  }

  // --- Front end
  const L = spec.lights;
  const lampSpan = L.frontSpan;
  car.add(endStrip(B, 'front', M.headlamp, { y: L.frontY, z0: -lampSpan, z1: lampSpan, radius: L.barRadius ?? 0.011, name: 'NetraEyeLightBar' }));
  for (const side of [1, -1]) {
    // Eye-shaped main lamps at the ends of the light bar
    const z0 = side * lampSpan * 0.72;
    const z1 = side * lampSpan;
    car.add(endStrip(B, 'front', M.headlamp, { y: L.frontY - 0.015, z0, z1, radius: L.eyeRadius ?? 0.036, off: 0.0, name: 'HeadlampEye' }));
    car.add(endStrip(B, 'front', M.gloss, { y: L.frontY - 0.015, z0: z0 * 0.98, z1: z1 * 1.02, radius: (L.eyeRadius ?? 0.036) * 1.35, off: -0.012, name: 'HeadlampHousing' }));
  }
  const G = spec.grille;
  car.add(endPatch(B, 'front', G.closed ? M.gloss : M.trim, { zw: G.width * B.hw, y0: G.y0, y1: G.y1, name: 'Grille' }));
  if (!G.closed) {
    const slats = G.slats ?? 4;
    for (let i = 1; i < slats; i++) {
      const y = lerp(G.y0, G.y1, i / slats);
      car.add(endStrip(B, 'front', M[G.slatMat ?? 'chrome'], { y, z0: -Math.min(0.96, G.width * B.hw * 0.96 / endHalfWidth(B, 'front', y)), z1: Math.min(0.96, G.width * B.hw * 0.96 / endHalfWidth(B, 'front', y)), radius: 0.006, off: 0.012, name: 'GrilleSlat' }));
    }
  } else {
    car.add(endStrip(B, 'front', M.accent, { y: (G.y0 + G.y1) / 2, z0: -G.width * 0.5, z1: G.width * 0.5, radius: 0.005, off: 0.012, name: 'EVPulseLine' }));
  }
  if (spec.intake) {
    const I = spec.intake;
    car.add(endPatch(B, 'front', M.trim, { zw: I.width * B.hw, y0: I.y0, y1: I.y1, name: 'LowerIntake' }));
  }
  const ebY = G.badgeY ?? (G.y1 + 0.03);
  const em = emblem(M, 1.1);
  em.position.set(B.endX('front', 0, ebY) + 0.012, ebY, 0);
  car.add(em);

  // --- Rear end
  const rearSpan = L.rearSpan;
  car.add(endStrip(B, 'rear', M.taillamp, { y: L.rearY, z0: -rearSpan, z1: rearSpan, radius: L.tailRadius ?? 0.018, name: 'TailLightBar' }));
  for (const side of [1, -1]) {
    car.add(endStrip(B, 'rear', M.taillamp, { y: L.rearY - 0.03, z0: side * rearSpan * 0.75, z1: side * rearSpan, radius: 0.032, off: 0.0, name: 'TailLampEye' }));
  }
  const yd = B.baseBottom(0.96) + 0.06;
  car.add(endPatch(B, 'rear', M.trim, { zw: B.hw * 0.6, y0: yd, y1: yd + 0.12, name: 'RearDiffuser' }));
  const plateY = spec.plateY ?? L.rearY - 0.2;
  car.add(endPatch(B, 'rear', M.gloss, { zw: 0.26, y0: plateY - 0.06, y1: plateY + 0.06, off: 0.01, name: 'PlateRecess' }));
  const rem = emblem(M, 0.9);
  rem.rotation.y = -PI / 2;
  rem.position.set(B.endX('rear', 0, L.rearY + 0.07) - 0.012, L.rearY + 0.07, 0);
  car.add(rem);

  // --- Side details
  for (const side of [1, -1]) car.add(mirror(B, M, side));
  doorHandles(B, M, spec.handles ?? []).forEach((h) => car.add(h));
  if (spec.characterLine) {
    sideLine(B, M[spec.characterLine.mat ?? 'chrome'], spec.characterLine).forEach((p) => car.add(p));
  }

  // --- Segment-specific add-ons
  if (spec.roofRails) {
    for (const side of [1, -1]) {
      const pts = [];
      for (let i = 0; i <= 30; i++) {
        const t = lerp(tWsTop + 0.03, tRoofEnd - 0.02, i / 30);
        const p = B.greenhousePoint(t, side > 0 ? PI * 0.33 : PI * 0.67, 1.012);
        p.y += 0.05;
        pts.push(p);
      }
      car.add(mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 60, 0.018, 8, false), M.chrome, 'RoofRail'));
      for (const k of [0, 1]) {
        const leg = mesh(new THREE.BoxGeometry(0.08, 0.06, 0.03), M.trim, 'RoofRailFoot');
        leg.position.copy(pts[k ? pts.length - 1 : 0]).add(new THREE.Vector3(0, -0.025, 0));
        car.add(leg);
      }
    }
  }
  if (spec.wing) {
    const W = spec.wing;
    const x = B.xOf(W.t);
    const y = B.lowerTop(W.t) + W.height;
    const shape = new THREE.Shape();
    shape.moveTo(0, 0);
    shape.bezierCurveTo(0.06, 0.04, 0.22, 0.035, 0.32, 0.0);
    shape.bezierCurveTo(0.22, -0.012, 0.06, -0.015, 0, 0);
    const wingGeo = new THREE.ExtrudeGeometry(shape, { depth: W.span * B.hw * 2, bevelEnabled: false, curveSegments: 16 });
    wingGeo.translate(-0.16, 0, -W.span * B.hw);
    const wm = mesh(wingGeo, M.gloss, 'RearWing');
    wm.rotation.z = 0.08;
    wm.position.set(x, y, 0);
    car.add(wm);
    for (const side of [1, -1]) {
      const st = mesh(new THREE.BoxGeometry(0.1, W.height, 0.02), M.gloss, 'WingStrut');
      st.position.set(x, B.lowerTop(W.t) + W.height / 2, side * W.span * B.hw * 0.55);
      car.add(st);
      const ep = mesh(new THREE.BoxGeometry(0.36, 0.12, 0.012), M.gloss, 'WingEndplate');
      ep.position.set(x, y + 0.01, side * W.span * B.hw);
      car.add(ep);
    }
  }
  if (spec.bedCover) {
    const [t0, t1] = spec.bedCover;
    const y = B.lowerTop((t0 + t1) / 2);
    const xa = B.xOf(t0), xb = B.xOf(t1);
    const w = B.halfWidthAtY((t0 + t1) / 2, y - 0.03) * 2 * 0.94;
    const cover = mesh(new THREE.BoxGeometry(xa - xb, 0.03, w), M.trim, 'TonneauCover');
    cover.position.set((xa + xb) / 2, y + 0.005, 0);
    car.add(cover);
    const bar = mesh(new THREE.BoxGeometry(0.06, 0.2, w * 1.02), M.gloss, 'SportBar');
    bar.position.set(xa - 0.06, y + 0.1, 0);
    car.add(bar);
  }
  if (spec.hoodScoop) {
    const S = spec.hoodScoop;
    const scoop = mesh(new THREE.BoxGeometry(S.len, 0.05, S.width), M.gloss, 'HoodVent');
    const t = S.t;
    scoop.position.set(B.xOf(t), B.lowerTop(t) + 0.01, 0);
    scoop.rotation.z = -0.08;
    car.add(scoop);
  }
  if (spec.splitter) {
    const y = spec.clearance + 0.02;
    car.add(endStrip(B, 'front', M.gloss, { y, z0: -0.95, z1: 0.95, radius: 0.02, off: 0.02, name: 'FrontSplitter' }));
  }

  // Sit on the ground: wheels touch y = 0 by construction.
  return car;
}

export function disposeCar(car) {
  car.traverse((o) => {
    if (o.isMesh) {
      o.geometry.dispose();
      const mats = Array.isArray(o.material) ? o.material : [o.material];
      mats.forEach((m) => m.dispose());
    }
  });
}
