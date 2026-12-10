import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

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
  const mat = new THREE.MeshStandardMaterial({ color: 0x4a86c8, metalness: 0.65, roughness: 0.3 });
  let mesh = null;
  function setGeometry(lod) {
    if (mesh) { scene.remove(mesh); mesh.geometry.dispose(); }
    const seg = [220, 90, 36][lod] || 90, rad = [44, 18, 8][lod] || 18;
    mesh = new THREE.Mesh(new THREE.TorusKnotGeometry(0.7, 0.26, seg, rad), mat);
    mesh.position.y = 1; mesh.castShadow = true; scene.add(mesh);
    return [2400000, 480000, 36000][lod] || 480000;
  }
  setGeometry(0);
  (function loop() { requestAnimationFrame(loop); controls.update(); renderer.render(scene, camera); })();
  return { mat, setGeometry, setWireframe: (w) => { mat.wireframe = w; } };
}

// Small real GLB writer (positions/normals/uvs/indices, PBR material).
export function exportGLB(geometry, name) {
  const pos = geometry.attributes.position, nor = geometry.attributes.normal, uv = geometry.attributes.uv;
  const idx = geometry.index;
  const p = new Float32Array(pos.array), n = new Float32Array(nor.array);
  const u = uv ? new Float32Array(uv.array) : new Float32Array(pos.count * 2);
  const ii = new Uint32Array(idx.array);
  const bin = new Uint8Array(p.byteLength + n.byteLength + u.byteLength + ii.byteLength);
  bin.set(new Uint8Array(p.buffer), 0); bin.set(new Uint8Array(n.buffer), p.byteLength);
  bin.set(new Uint8Array(u.buffer), p.byteLength + n.byteLength); bin.set(new Uint8Array(ii.buffer), p.byteLength + n.byteLength + u.byteLength);
  const mn = [Math.min(...p.filter((_, i) => i % 3 === 0)), Math.min(...p.filter((_, i) => i % 3 === 1)), Math.min(...p.filter((_, i) => i % 3 === 2))];
  const mx = [Math.max(...p.filter((_, i) => i % 3 === 0)), Math.max(...p.filter((_, i) => i % 3 === 1)), Math.max(...p.filter((_, i) => i % 3 === 2))];
  const gltf = { asset: { version: "2.0", generator: "Gen3D Studio web 1.0.0" }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0, name }], meshes: [{ name, primitives: [{ attributes: { POSITION: 0, NORMAL: 1, TEXCOORD_0: 2 }, indices: 3, mode: 4, material: 0 }] }], materials: [{ name: "M_" + name, pbrMetallicRoughness: { baseColorFactor: [0.29, 0.53, 0.78, 1], metallicFactor: 0.65, roughnessFactor: 0.3 } }], accessors: [{ bufferView: 0, componentType: 5126, count: pos.count, type: "VEC3", min: mn, max: mx }, { bufferView: 1, componentType: 5126, count: pos.count, type: "VEC3" }, { bufferView: 2, componentType: 5126, count: pos.count, type: "VEC2" }, { bufferView: 3, componentType: 5125, count: ii.length, type: "SCALAR" }], bufferViews: [{ buffer: 0, byteOffset: 0, byteLength: p.byteLength }, { buffer: 0, byteOffset: p.byteLength, byteLength: n.byteLength }, { buffer: 0, byteOffset: p.byteLength + n.byteLength, byteLength: u.byteLength }, { buffer: 0, byteOffset: p.byteLength + n.byteLength + u.byteLength, byteLength: ii.byteLength }], buffers: [{ byteLength: bin.byteLength }] };
  const jb = new TextEncoder().encode(JSON.stringify(gltf));
  const jbP = new Uint8Array(Math.ceil(jb.length / 4) * 4); jbP.set(jb); jbP.fill(0x20, jb.length);
  const bbP = new Uint8Array(Math.ceil(bin.length / 4) * 4); bbP.set(bin);
  const total = 12 + 8 + jbP.length + 8 + bbP.length;
  const out = new Uint8Array(total); const dv = new DataView(out.buffer);
  dv.setUint32(0, 0x46546C67, true); dv.setUint32(4, 2, true); dv.setUint32(8, total, true);
  dv.setUint32(12, jbP.length, true); dv.setUint32(16, 0x4E4F534A, true); out.set(jbP, 20);
  dv.setUint32(20 + jbP.length, bbP.length, true); dv.setUint32(24 + jbP.length, 0x004E4942, true); out.set(bbP, 28 + jbP.length);
  return out;
}
export function download(name, data, type = "application/octet-stream") {
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([data], { type })); a.download = name; a.click();
}
