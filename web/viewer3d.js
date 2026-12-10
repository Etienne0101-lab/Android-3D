import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

// ---------------------------------------------------------------------------
// Gen3D Studio web 2.1.0 — viewer + real client-side geometry/export helpers.
// No keys, no network calls, no fake data in this module. Everything exported
// here is computed from the mesh actually in the viewer.
// ---------------------------------------------------------------------------

// --- Deterministic seeding -------------------------------------------------
export function hashString(str) {
  // FNV-1a 32-bit. Deterministic across runs/browsers for the same text.
  let h = 0x811c9dc5;
  const s = String(str == null ? '' : str);
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193); }
  return h >>> 0;
}
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
export async function sha256Hex(buffer) {
  if (globalThis.crypto && crypto.subtle && crypto.subtle.digest) {
    const digest = await crypto.subtle.digest('SHA-256', buffer);
    return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
  }
  // Fallback only when WebCrypto is unavailable (non-secure context): NOT a
  // SHA-256, labelled as such by the caller via the returned prefix.
  return 'fnv1a-' + hashString(String(buffer.byteLength)).toString(16);
}

// Segment counts per tier for the procedural stand-in mesh. These are the
// *procedural* counts; the backend tiers (Draft 8k / Standard 180k / HD 1.2M)
// describe server generation, not this stand-in. The HUD always shows the
// real tri count of the mesh in the viewer.
export const TIER_SEGMENTS = {
  draft: { tubular: 96, radial: 16 },
  standard: { tubular: 220, radial: 44 },
  hd: { tubular: 480, radial: 80 },
};

// Seeded torus-knot parameters derived from prompt text (+ optional image
// hash). Same seed text + tier => same parameters, every time.
export function seededTorusKnotParams(seedText, tier) {
  const seed = hashString(seedText);
  const rnd = mulberry32(seed);
  const p = 2 + Math.floor(rnd() * 3); // 2..4
  let q = 3 + Math.floor(rnd() * 5);   // 3..7
  if (q % p === 0) q += 1;
  const radius = 0.55 + rnd() * 0.35;  // 0.55..0.90
  const tube = 0.18 + rnd() * 0.16;    // 0.18..0.34
  const base = TIER_SEGMENTS[tier] || TIER_SEGMENTS.standard;
  return { seed, seedText: String(seedText || ''), tier: tier || 'standard', p, q, radius, tube, tubularSegments: base.tubular, radialSegments: base.radial };
}
export function createSeededTorusKnotGeometry(params) {
  return new THREE.TorusKnotGeometry(params.radius, params.tube, params.tubularSegments, params.radialSegments, params.p, params.q);
}
export function lodSegments(params, lod) {
  const f = lod === 0 ? 1 : lod === 1 ? 0.5 : lod === 2 ? 0.25 : lod === 3 ? 0.125 : 0.0625;
  return {
    tubularSegments: Math.max(12, Math.round(params.tubularSegments * f)),
    radialSegments: Math.max(6, Math.round(params.radialSegments * f)),
  };
}
// Build LOD 0..4 geometries for real, count their tris, dispose them.
// Returns [{lod, tubularSegments, radialSegments, triCount}].
export function buildLodTriCounts(params) {
  const out = [];
  for (let lod = 0; lod <= 4; lod++) {
    const seg = lodSegments(params, lod);
    const geo = new THREE.TorusKnotGeometry(params.radius, params.tube, seg.tubularSegments, seg.radialSegments, params.p, params.q);
    out.push({ lod, tubularSegments: seg.tubularSegments, radialSegments: seg.radialSegments, triCount: geo.index ? geo.index.count / 3 : Math.floor(geo.attributes.position.count / 3) });
    geo.dispose();
  }
  return out;
}

// --- Repair ----------------------------------------------------------------
// Scan the index for degenerate triangles (repeated vertex or ~zero area),
// drop them, recompute normals. Returns what actually happened.
export function repairGeometry(geometry) {
  const triBefore = geometry.index ? geometry.index.count / 3 : Math.floor(geometry.attributes.position.count / 3);
  let removed = 0;
  if (geometry.index) {
    const idx = geometry.index.array;
    const pos = geometry.attributes.position.array;
    const kept = [];
    for (let t = 0; t + 2 < idx.length; t += 3) {
      const i0 = idx[t], i1 = idx[t + 1], i2 = idx[t + 2];
      let degenerate = (i0 === i1 || i1 === i2 || i0 === i2);
      if (!degenerate) {
        const ax = pos[i1 * 3] - pos[i0 * 3], ay = pos[i1 * 3 + 1] - pos[i0 * 3 + 1], az = pos[i1 * 3 + 2] - pos[i0 * 3 + 2];
        const bx = pos[i2 * 3] - pos[i0 * 3], by = pos[i2 * 3 + 1] - pos[i0 * 3 + 1], bz = pos[i2 * 3 + 2] - pos[i0 * 3 + 2];
        const cx = ay * bz - az * by, cy = az * bx - ax * bz, cz = ax * by - ay * bx;
        if (cx * cx + cy * cy + cz * cz < 1e-12) degenerate = true;
      }
      if (degenerate) removed++; else kept.push(i0, i1, i2);
    }
    if (removed > 0) geometry.setIndex(kept);
  }
  geometry.computeVertexNormals();
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  const triAfter = geometry.index ? geometry.index.count / 3 : Math.floor(geometry.attributes.position.count / 3);
  return { degenerateRemoved: removed, triCountBefore: triBefore, triCountAfter: triAfter };
}

// Repair report computed from the actual geometry — never hardcoded.
export function computeRepairReportForGeometry(geometry) {
  if (!geometry || !geometry.attributes || !geometry.attributes.position) return null;
  const pos = geometry.attributes.position;
  const vertexCount = pos.count;
  const indexed = !!geometry.index;
  const triCount = indexed ? geometry.index.count / 3 : Math.floor(vertexCount / 3);
  let degenerateTris = 0;
  if (indexed) {
    const idx = geometry.index.array;
    for (let t = 0; t + 2 < idx.length; t += 3) {
      if (idx[t] === idx[t + 1] || idx[t + 1] === idx[t + 2] || idx[t] === idx[t + 2]) degenerateTris++;
    }
  } else {
    const a = pos.array;
    for (let t = 0; t + 2 < vertexCount; t += 3) {
      const same01 = a[t * 3] === a[(t + 1) * 3] && a[t * 3 + 1] === a[(t + 1) * 3 + 1] && a[t * 3 + 2] === a[(t + 1) * 3 + 2];
      const same12 = a[(t + 1) * 3] === a[(t + 2) * 3] && a[(t + 1) * 3 + 1] === a[(t + 2) * 3 + 1] && a[(t + 1) * 3 + 2] === a[(t + 2) * 3 + 2];
      if (same01 || same12) degenerateTris++;
    }
  }
  geometry.computeBoundingBox();
  const bb = geometry.boundingBox;
  return {
    vertexCount, triCount, degenerateTris, indexed,
    hasNormals: !!geometry.attributes.normal,
    hasUVs: !!geometry.attributes.uv,
    boundsMin: bb ? [bb.min.x, bb.min.y, bb.min.z] : null,
    boundsMax: bb ? [bb.max.x, bb.max.y, bb.max.z] : null,
    // Honest scope: a client-side check cannot prove manifoldness.
    manifold: 'not verified — client-side check covers degenerate tris, indexing, normals and UVs only',
  };
}
export function formatRepairReport(r) {
  if (!r) return 'No mesh loaded yet — generate or import a model to compute a repair report.';
  return `Repair report (computed from current mesh): vertices ${r.vertexCount.toLocaleString()} · tris ${r.triCount.toLocaleString()} · degenerate tris ${r.degenerateTris} · indexed: ${r.indexed ? 'yes' : 'no'} · normals: ${r.hasNormals ? 'yes' : 'no'} · UVs: ${r.hasUVs ? 'yes' : 'no'} · manifold: not verified client-side.`;
}

// --- Mesh data + writers ---------------------------------------------------
// Merge every mesh under root into one indexed BufferGeometry in root-local
// space (the viewer's +Y display offset is excluded, so exports match the
// geometry, centred at the origin). Returns a fresh BufferGeometry.
export function mergedGeometryFromRoot(root) {
  if (!root) return null;
  if (root.isMesh && root.geometry) return root.geometry.clone();
  root.updateWorldMatrix(true, true);
  const inv = root.matrixWorld.clone().invert();
  const parts = [];
  root.traverse(o => {
    if (!o.isMesh || !o.geometry) return;
    const g = o.geometry.clone();
    g.applyMatrix4(inv.clone().multiply(o.matrixWorld));
    parts.push(g);
  });
  if (parts.length === 0) return null;
  if (parts.length === 1) return parts[0];
  let vTotal = 0, iTotal = 0;
  parts.forEach(g => {
    vTotal += g.attributes.position.count;
    iTotal += g.index ? g.index.count : g.attributes.position.count;
  });
  const positions = new Float32Array(vTotal * 3);
  const normals = new Float32Array(vTotal * 3);
  const uvs = new Float32Array(vTotal * 2);
  const indices = new Uint32Array(iTotal);
  let vOff = 0, iOff = 0;
  parts.forEach(g => {
    const n = g.attributes.position.count;
    positions.set(g.attributes.position.array, vOff * 3);
    if (g.attributes.normal) normals.set(g.attributes.normal.array, vOff * 3);
    if (g.attributes.uv) uvs.set(g.attributes.uv.array, vOff * 2);
    if (g.index) {
      const src = g.index.array;
      for (let i = 0; i < src.length; i++) indices[iOff + i] = src[i] + vOff;
    } else {
      for (let i = 0; i < n; i++) indices[iOff + i] = vOff + i;
    }
    vOff += n; iOff += g.index ? g.index.count : n;
    g.dispose();
  });
  const merged = new THREE.BufferGeometry();
  merged.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  merged.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
  merged.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
  merged.setIndex(new THREE.BufferAttribute(indices, 1));
  return merged;
}

export function createViewer(el) {
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setSize(el.clientWidth, 300); renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  el.appendChild(renderer.domElement);
  const scene = new THREE.Scene(); scene.background = new THREE.Color(0x18181b);
  const camera = new THREE.PerspectiveCamera(42, el.clientWidth / 300, 0.1, 100);
  camera.position.set(3, 2.4, 4);
  const controls = new OrbitControls(camera, renderer.domElement); controls.target.set(0, 1, 0);
  scene.add(new THREE.AmbientLight(0xffffff, 0.3));
  const l1 = new THREE.PointLight(0xffffff, 40); l1.position.set(3, 4, 2); scene.add(l1);
  const l2 = new THREE.PointLight(0x88aaff, 15); l2.position.set(-3, 2, -2); scene.add(l2);
  scene.add(new THREE.GridHelper(10, 20, 0x5b6b8c, 0x3a3f4b));
  // Emissive colour is white so the emissive-intensity slider is visible;
  // intensity defaults to 0, so there is no glow until the user raises it.
  const mat = new THREE.MeshStandardMaterial({ color: 0x4a86c8, metalness: 0.65, roughness: 0.3, emissive: 0xffffff, emissiveIntensity: 0 });
  let root = null;         // current Mesh or Group in the scene
  let seedParams = null;   // seeded params for the current procedural mesh
  let seedText = 'Gen3D default';
  let seedTier = 'standard';
  let currentName = 'knight';
  let provenance = { geometry: 'procedural', source: 'standalone', seedText };

  function removeRoot() {
    if (!root) return;
    scene.remove(root);
    root.traverse(o => { if (o.isMesh && o.geometry) o.geometry.dispose(); });
    root = null;
  }
  function triCountOf(geometry) {
    if (!geometry) return 0;
    return geometry.index ? geometry.index.count / 3 : Math.floor(geometry.attributes.position.count / 3);
  }
  function setGeometry(lod) {
    if (!seedParams) seedParams = seededTorusKnotParams(seedText, seedTier);
    const seg = lodSegments(seedParams, lod);
    const geo = new THREE.TorusKnotGeometry(seedParams.radius, seedParams.tube, seg.tubularSegments, seg.radialSegments, seedParams.p, seedParams.q);
    return setMeshFromGeometry(geo, currentName, provenance);
  }
  function setMeshFromGeometry(geometry, name, prov) {
    removeRoot();
    const mesh = new THREE.Mesh(geometry, mat);
    mesh.position.y = 1; mesh.castShadow = true;
    mesh.name = name || currentName;
    scene.add(mesh); root = mesh;
    if (name) currentName = name;
    if (prov) provenance = prov;
    return triCountOf(geometry);
  }
  // Load an imported / backend object. Node transforms are baked into the
  // geometries, the result is fit to ~2 units and centred at the origin
  // (geometry space), and every mesh shares the editor material so the
  // Editor sliders always affect the viewed mesh.
  function setMeshFromObject(obj, name, prov) {
    removeRoot();
    obj.updateMatrixWorld(true);
    const geos = [];
    obj.traverse(o => {
      if (!o.isMesh || !o.geometry) return;
      const g = o.geometry.clone();
      g.applyMatrix4(o.matrixWorld);
      o.geometry = g; o.position.set(0, 0, 0); o.rotation.set(0, 0, 0); o.scale.set(1, 1, 1);
      o.material = mat; o.castShadow = true;
      geos.push(g);
    });
    if (geos.length) {
      const box = new THREE.Box3();
      geos.forEach(g => { g.computeBoundingBox(); box.union(g.boundingBox); });
      const size = new THREE.Vector3(); box.getSize(size);
      const centre = new THREE.Vector3(); box.getCenter(centre);
      const maxDim = Math.max(size.x, size.y, size.z) || 1;
      const s = 2 / maxDim;
      const m = new THREE.Matrix4().makeTranslation(-centre.x, -centre.y, -centre.z)
        .premultiply(new THREE.Matrix4().makeScale(s, s, s));
      geos.forEach(g => g.applyMatrix4(m));
    }
    obj.position.y = 1;
    scene.add(obj); root = obj;
    if (name) currentName = name;
    if (prov) provenance = prov;
    const merged = getCurrentGeometry();
    const tris = triCountOf(merged);
    if (merged) merged.dispose();
    return tris;
  }
  function getCurrentGeometry() { return mergedGeometryFromRoot(root); }
  function getCurrentMeshData() {
    const geo = getCurrentGeometry();
    if (!geo) return { positions: new Float32Array(0), normals: new Float32Array(0), uvs: new Float32Array(0), indices: new Uint32Array(0), vertexCount: 0, triCount: 0 };
    const pos = geo.attributes.position, nor = geo.attributes.normal, uv = geo.attributes.uv;
    const data = {
      positions: new Float32Array(pos.array),
      normals: nor ? new Float32Array(nor.array) : new Float32Array(pos.count * 3),
      uvs: uv ? new Float32Array(uv.array) : new Float32Array(pos.count * 2),
      indices: geo.index ? new Uint32Array(geo.index.array) : Uint32Array.from({ length: pos.count }, (_, i) => i),
      vertexCount: pos.count,
      triCount: geo.index ? geo.index.count / 3 : Math.floor(pos.count / 3),
    };
    geo.dispose();
    return data;
  }
  function computeRepairReport() {
    const geo = getCurrentGeometry();
    if (!geo) return null;
    const r = computeRepairReportForGeometry(geo);
    geo.dispose();
    return r;
  }
  function getTriCount() {
    const geo = getCurrentGeometry();
    if (!geo) return 0;
    const n = triCountOf(geo);
    geo.dispose();
    return n;
  }

  setGeometry(0);
  (function loop() { requestAnimationFrame(loop); controls.update(); renderer.render(scene, camera); })();

  return {
    mat,
    setGeometry,
    setMeshFromGeometry,
    setMeshFromObject,
    getCurrentGeometry,
    getCurrentMeshData,
    computeRepairReport,
    getTriCount,
    getRootObject: () => root,
    getCurrentName: () => currentName,
    setCurrentName: (n) => { currentName = n; },
    getProvenance: () => ({ ...provenance }),
    setProvenance: (p) => { provenance = { ...p }; },
    getSeedParams: () => (seedParams ? { ...seedParams } : null),
    setSeed: (text, tier) => { seedText = String(text || 'Gen3D default'); seedTier = tier || 'standard'; seedParams = seededTorusKnotParams(seedText, seedTier); },
    setWireframe: (w) => { mat.wireframe = w; },
    getMaterialState: () => ({ color: '#' + mat.color.getHexString(), metallic: mat.metalness, roughness: mat.roughness, emissive: mat.emissiveIntensity }),
  };
}

// --- GLB (kept, now material-aware and robust to non-indexed / UV-less geo) -
export function exportGLB(geometry, name, material) {
  let geo = geometry.index ? geometry : geometry.toNonIndexed();
  if (!geo.attributes.normal) geo.computeVertexNormals();
  if (!geo.index) {
    const seq = new Uint32Array(geo.attributes.position.count);
    for (let i = 0; i < seq.length; i++) seq[i] = i;
    geo.setIndex(new THREE.BufferAttribute(seq, 1));
  }
  const pos = geo.attributes.position, nor = geo.attributes.normal, uv = geo.attributes.uv;
  const p = new Float32Array(pos.array), n = new Float32Array(nor.array);
  const u = uv ? new Float32Array(uv.array) : new Float32Array(pos.count * 2);
  const ii = new Uint32Array(geo.index.array);
  const bin = new Uint8Array(p.byteLength + n.byteLength + u.byteLength + ii.byteLength);
  bin.set(new Uint8Array(p.buffer), 0); bin.set(new Uint8Array(n.buffer), p.byteLength);
  bin.set(new Uint8Array(u.buffer), p.byteLength + n.byteLength); bin.set(new Uint8Array(ii.buffer), p.byteLength + n.byteLength + u.byteLength);
  let mn = [Infinity, Infinity, Infinity], mx = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < p.length; i += 3) {
    for (let k = 0; k < 3; k++) { if (p[i + k] < mn[k]) mn[k] = p[i + k]; if (p[i + k] > mx[k]) mx[k] = p[i + k]; }
  }
  const m = material || { color: '#4a86c8', metallic: 0.65, roughness: 0.3, emissive: 0 };
  const hex = (m.color || '#4a86c8').replace('#', '');
  const r = parseInt(hex.slice(0, 2), 16) / 255, g = parseInt(hex.slice(2, 4), 16) / 255, b = parseInt(hex.slice(4, 6), 16) / 255;
  const gltf = { asset: { version: '2.0', generator: 'Gen3D Studio web 2.1.0' }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0, name }], meshes: [{ name, primitives: [{ attributes: { POSITION: 0, NORMAL: 1, TEXCOORD_0: 2 }, indices: 3, mode: 4, material: 0 }] }], materials: [{ name: 'M_' + name, pbrMetallicRoughness: { baseColorFactor: [r, g, b, 1], metallicFactor: m.metallic != null ? m.metallic : 0.65, roughnessFactor: m.roughness != null ? m.roughness : 0.3 } }], accessors: [{ bufferView: 0, componentType: 5126, count: pos.count, type: 'VEC3', min: mn, max: mx }, { bufferView: 1, componentType: 5126, count: pos.count, type: 'VEC3' }, { bufferView: 2, componentType: 5126, count: pos.count, type: 'VEC2' }, { bufferView: 3, componentType: 5125, count: ii.length, type: 'SCALAR' }], bufferViews: [{ buffer: 0, byteOffset: 0, byteLength: p.byteLength }, { buffer: 0, byteOffset: p.byteLength, byteLength: n.byteLength }, { buffer: 0, byteOffset: p.byteLength + n.byteLength, byteLength: u.byteLength }, { buffer: 0, byteOffset: p.byteLength + n.byteLength + u.byteLength, byteLength: ii.byteLength }], buffers: [{ byteLength: bin.byteLength }] };
  const jb = new TextEncoder().encode(JSON.stringify(gltf));
  const jbP = new Uint8Array(Math.ceil(jb.length / 4) * 4); jbP.set(jb); jbP.fill(0x20, jb.length);
  const bbP = new Uint8Array(Math.ceil(bin.length / 4) * 4); bbP.set(bin);
  const total = 12 + 8 + jbP.length + 8 + bbP.length;
  const out = new Uint8Array(total); const dv = new DataView(out.buffer);
  dv.setUint32(0, 0x46546c67, true); dv.setUint32(4, 2, true); dv.setUint32(8, total, true);
  dv.setUint32(12, jbP.length, true); dv.setUint32(16, 0x4e4f534a, true); out.set(jbP, 20);
  dv.setUint32(20 + jbP.length, bbP.length, true); dv.setUint32(24 + jbP.length, 0x004e4942, true); out.set(bbP, 28 + jbP.length);
  return out;
}
export function download(name, data, type = 'application/octet-stream') {
  const url = URL.createObjectURL(new Blob([data], { type }));
  const a = document.createElement('a'); a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

// --- Client-side text writers (same mesh data for every format) -------------
export function writeOBJ(data, name) {
  const lines = [`# Gen3D Studio web 2.1.0 — OBJ export of ${name}`, `# vertices ${data.vertexCount} · triangles ${data.triCount}`];
  for (let i = 0; i < data.positions.length; i += 3) lines.push(`v ${data.positions[i]} ${data.positions[i + 1]} ${data.positions[i + 2]}`);
  const hasUV = data.uvs.length >= data.vertexCount * 2;
  const hasN = data.normals.length >= data.vertexCount * 3;
  for (let i = 0; i < data.uvs.length; i += 2) lines.push(`vt ${data.uvs[i]} ${data.uvs[i + 1]}`);
  for (let i = 0; i < data.normals.length; i += 3) lines.push(`vn ${data.normals[i]} ${data.normals[i + 1]} ${data.normals[i + 2]}`);
  lines.push(`g ${name}`, `usemtl M_${name}`);
  for (let t = 0; t + 2 < data.indices.length; t += 3) {
    const f = [0, 1, 2].map(k => {
      const v = data.indices[t + k] + 1;
      return hasUV && hasN ? `${v}/${v}/${v}` : hasUV ? `${v}/${v}` : hasN ? `${v}//${v}` : `${v}`;
    });
    lines.push(`f ${f.join(' ')}`);
  }
  return lines.join('\n') + '\n';
}
export function writeSTL(data, name) {
  const lines = [`solid ${name}`];
  const p = data.positions;
  for (let t = 0; t + 2 < data.indices.length; t += 3) {
    const ia = data.indices[t] * 3, ib = data.indices[t + 1] * 3, ic = data.indices[t + 2] * 3;
    const ax = p[ib] - p[ia], ay = p[ib + 1] - p[ia + 1], az = p[ib + 2] - p[ia + 2];
    const bx = p[ic] - p[ia], by = p[ic + 1] - p[ia + 1], bz = p[ic + 2] - p[ia + 2];
    let nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx;
    const len = Math.hypot(nx, ny, nz) || 1; nx /= len; ny /= len; nz /= len;
    lines.push(`  facet normal ${nx} ${ny} ${nz}`, '    outer loop');
    for (const idx of [ia, ib, ic]) lines.push(`      vertex ${p[idx]} ${p[idx + 1]} ${p[idx + 2]}`);
    lines.push('    endloop', '  endfacet');
  }
  lines.push(`endsolid ${name}`);
  return lines.join('\n') + '\n';
}
// Honest ASCII FBX 7.x writer (vertices / polygons / normals / UVs / material).
// This is a real, loadable ASCII FBX produced from the mesh data — it is NOT
// Autodesk SDK output and does not claim to be.
export function writeFBX(data, name, material) {
  const m = material || { color: '#4a86c8', metallic: 0.65, roughness: 0.3 };
  const hex = (m.color || '#4a86c8').replace('#', '');
  const cr = parseInt(hex.slice(0, 2), 16) / 255, cg = parseInt(hex.slice(2, 4), 16) / 255, cb = parseInt(hex.slice(4, 6), 16) / 255;
  const verts = [];
  for (let i = 0; i < data.positions.length; i++) verts.push(data.positions[i].toFixed(6));
  const poly = [];
  for (let t = 0; t + 2 < data.indices.length; t += 3) {
    poly.push(data.indices[t], data.indices[t + 1], -data.indices[t + 2] - 1); // FBX: last index negated
  }
  const norms = [];
  for (let i = 0; i < data.normals.length; i++) norms.push(data.normals[i].toFixed(6));
  const uvs = [];
  for (let i = 0; i < data.uvs.length; i++) uvs.push(data.uvs[i].toFixed(6));
  const uvIndex = [];
  for (let t = 0; t + 2 < data.indices.length; t += 3) uvIndex.push(data.indices[t], data.indices[t + 1], data.indices[t + 2]);
  return [
    '; FBX 7.5.0 project file',
    '; Generated by Gen3D Studio web 2.1.0 — ASCII FBX writer (not Autodesk SDK output).',
    '; Mesh: ' + name + ' · vertices ' + data.vertexCount + ' · triangles ' + data.triCount,
    'FBXHeaderExtension:  {',
    '\tFBXHeaderVersion: 1003',
    '\tFBXVersion: 7500',
    '\tCreator: "Gen3D Studio web 2.1.0"',
    '}',
    'GlobalSettings:  {',
    '\tVersion: 1000',
    '\tProperties70:  {',
    '\t\tP: "UpAxis", "int", "Integer", "", 2',
    '\t\tP: "UpAxisSign", "int", "Integer", "", 1',
    '\t\tP: "FrontAxis", "int", "Integer", "", 1',
    '\t\tP: "CoordAxis", "int", "Integer", "", 0',
    '\t\tP: "CoordAxisSign", "int", "Integer", "", 1',
    '\t\tP: "UnitScaleFactor", "double", "Number", "", 100',
    '\t}',
    '}',
    'Objects:  {',
    '\tGeometry: 1000000, "Geometry::' + name + '", "Mesh" {',
    '\t\tVertices: *' + verts.length + ' {',
    '\t\t\ta: ' + verts.join(','),
    '\t\t}',
    '\t\tPolygonVertexIndex: *' + poly.length + ' {',
    '\t\t\ta: ' + poly.join(','),
    '\t\t}',
    '\t\tLayerElementNormal: 0 {',
    '\t\t\tVersion: 102',
    '\t\t\tName: ""',
    '\t\t\tMappingInformationType: "ByPolygonVertex"',
    '\t\t\tReferenceInformationType: "Direct"',
    '\t\t\tNormals: *' + norms.length + ' {',
    '\t\t\t\ta: ' + norms.join(','),
    '\t\t\t}',
    '\t\t}',
    '\t\tLayerElementUV: 0 {',
    '\t\t\tVersion: 102',
    '\t\t\tName: "map1"',
    '\t\t\tMappingInformationType: "ByPolygonVertex"',
    '\t\t\tReferenceInformationType: "IndexToDirect"',
    '\t\t\tUV: *' + uvs.length + ' {',
    '\t\t\t\ta: ' + uvs.join(','),
    '\t\t\t}',
    '\t\t\tUVIndex: *' + uvIndex.length + ' {',
    '\t\t\t\ta: ' + uvIndex.join(','),
    '\t\t\t}',
    '\t\t}',
    '\t\tLayer: 0 {',
    '\t\t\tVersion: 100',
    '\t\t\tLayerElement:  {',
    '\t\t\t\tType: "LayerElementNormal"',
    '\t\t\t\tTypedIndex: 0',
    '\t\t\t}',
    '\t\t\tLayerElement:  {',
    '\t\t\t\tType: "LayerElementUV"',
    '\t\t\t\tTypedIndex: 0',
    '\t\t\t}',
    '\t\t\tLayerElement:  {',
    '\t\t\t\tType: "LayerElementMaterial"',
    '\t\t\t\tTypedIndex: 0',
    '\t\t\t}',
    '\t\t}',
    '\t}',
    '\tMaterial: 1000001, "Material::M_' + name + '", "" {',
    '\t\tVersion: 102',
    '\t\tShadingModel: "phong"',
    '\t\tMultiLayer: 0',
    '\t\tProperties70:  {',
    '\t\t\tP: "DiffuseColor", "ColorRGB", "Color", "",' + cr.toFixed(4) + ',' + cg.toFixed(4) + ',' + cb.toFixed(4),
    '\t\t\tP: "Metallic", "Number", "", "A",' + (m.metallic != null ? m.metallic : 0.65),
    '\t\t\tP: "Roughness", "Number", "", "A",' + (m.roughness != null ? m.roughness : 0.3),
    '\t\t}',
    '\t}',
    '\tModel: 1000002, "Model::' + name + '", "Mesh" {',
    '\t\tVersion: 232',
    '\t}',
    '}',
    'Connections:  {',
    '\tC: "OO", 1000002, 0',
    '\tC: "OO", 1000000, 1000002',
    '\tC: "OO", 1000001, 1000002',
    '}',
    '',
  ].join('\n');
}
// Honest USDA writer (Mesh prim with points / faceVertexIndices / normals /
// UVs). This is a real USDA text file from the mesh data — it is NOT output
// of the Pixar USD SDK and does not claim to be.
export function writeUSDA(data, name, material) {
  const m = material || { color: '#4a86c8', metallic: 0.65, roughness: 0.3 };
  const pts = [];
  for (let i = 0; i < data.positions.length; i += 3) pts.push(`(${data.positions[i].toFixed(6)}, ${data.positions[i + 1].toFixed(6)}, ${data.positions[i + 2].toFixed(6)})`);
  const counts = new Array(data.triCount).fill(3).join(', ');
  const idx = Array.from(data.indices, v => String(v)).join(', ');
  const norms = [];
  for (let i = 0; i < data.normals.length; i += 3) norms.push(`(${data.normals[i].toFixed(6)}, ${data.normals[i + 1].toFixed(6)}, ${data.normals[i + 2].toFixed(6)})`);
  const st = [];
  for (let i = 0; i < data.uvs.length; i += 2) st.push(`(${data.uvs[i].toFixed(6)}, ${data.uvs[i + 1].toFixed(6)})`);
  const hex = (m.color || '#4a86c8').replace('#', '');
  const cr = (parseInt(hex.slice(0, 2), 16) / 255).toFixed(4), cg = (parseInt(hex.slice(2, 4), 16) / 255).toFixed(4), cb = (parseInt(hex.slice(4, 6), 16) / 255).toFixed(4);
  return [
    '#usda 1.0',
    '# Generated by Gen3D Studio web 2.1.0 — USDA text writer (not Pixar USD SDK output).',
    '# Mesh: ' + name + ' · vertices ' + data.vertexCount + ' · triangles ' + data.triCount,
    '# Units are centimetres (100 cm = 1 m), Z-up, matching the UE manifest.',
    'def Xform "' + name + '"',
    '{',
    '    def Mesh "' + name + '_mesh"',
    '    {',
    '        int[] faceVertexCounts = [' + counts + ']',
    '        int[] faceVertexIndices = [' + idx + ']',
    '        point3f[] points = [' + pts.join(', ') + ']',
    '        normal3f[] normals = [' + norms.join(', ') + ']',
    '        texCoord2f[] primvars:st = [' + st.join(', ') + ']',
    '        uniform token subdivisionScheme = "none"',
    '    }',
    '    def Material "M_' + name + '"',
    '    {',
    '        color3f inputs:diffuseColor = (' + cr + ', ' + cg + ', ' + cb + ')',
    '        float inputs:metallic = ' + (m.metallic != null ? m.metallic : 0.65),
    '        float inputs:roughness = ' + (m.roughness != null ? m.roughness : 0.3),
    '    }',
    '}',
    '',
  ].join('\n');
}
