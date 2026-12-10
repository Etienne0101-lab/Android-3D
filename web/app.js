import { createViewer, exportGLB, download } from './viewer3d.js';

const TIERS = [
  { id: "draft", label: "Draft", tris: "8k", latency: "10-30 s", onDevice: true },
  { id: "standard", label: "Standard", tris: "180k", latency: "1-3 min", onDevice: false },
  { id: "hd", label: "HD", tris: "1.2M", latency: "3-8 min", onDevice: false },
];
const STAGES = ["Prompt enrichment", "Multi-view synthesis", "Geometry extraction", "Remesh + repair", "PBR texture bake", "LOD generation"];
const LIBRARY = [
  { name: "sci-fi drone", tris: "184k", tier: "Standard", date: "Dec 9" },
  { name: "mossy stone arch", tris: "1.1M", tier: "HD", date: "Dec 8" },
  { name: "crate_wood_01", tris: "2.4k", tier: "Import", date: "Dec 7" },
  { name: "medieval sword", tris: "96k", tier: "Standard", date: "Dec 6" },
];

const viewer = createViewer(document.getElementById("viewport"));
let tier = "standard", lod = 0, wireframe = false, fmt = "GLB", meshTris = 2400000;
let currentGeometry = null;

// Tabs
document.querySelectorAll("nav button").forEach(b => b.onclick = () => {
  document.querySelectorAll("nav button").forEach(x => x.classList.remove("active"));
  document.querySelectorAll(".panel").forEach(x => x.classList.remove("active"));
  b.classList.add("active"); document.getElementById(b.dataset.tab).classList.add("active");
});
// Tiers
const tiersEl = document.getElementById("tiers");
TIERS.forEach(t => {
  const b = document.createElement("button"); b.className = "tier" + (t.id === tier ? " active" : "");
  b.innerHTML = `<b>${t.label}</b> — ${t.tris} tris · ${t.latency} ${t.onDevice ? "· On-device" : ""}`;
  b.onclick = () => { tier = t.id; tiersEl.querySelectorAll(".tier").forEach(x => x.classList.remove("active")); b.classList.add("active"); };
  tiersEl.appendChild(b);
});
// Generate (procedural, labelled)
document.getElementById("genBtn").onclick = () => {
  const prog = document.getElementById("progress"); prog.hidden = false;
  let p = 0; const iv = setInterval(() => {
    p += 4 + Math.random() * 4;
    document.getElementById("barFill").style.width = Math.min(p, 100) + "%";
    document.getElementById("stageText").textContent = `${STAGES[Math.min(5, Math.floor(p / 17))]}… ${Math.round(Math.min(p, 100))}% (procedural demo)`;
    if (p >= 100) { clearInterval(iv); meshTris = viewer.setGeometry(lod); document.getElementById("tris").textContent = meshTris.toLocaleString() + " tris"; document.querySelector('[data-tab="editor"]').click(); }
  }, 140);
};
// Editor
const bind = (id, vid, fn) => document.getElementById(id).addEventListener("input", e => { document.getElementById(vid).textContent = (+e.target.value).toFixed(2); fn(+e.target.value); });
bind("metallic", "metallicV", v => viewer.mat.metalness = v);
bind("roughness", "roughnessV", v => viewer.mat.roughness = v);
bind("emissive", "emissiveV", v => viewer.mat.emissiveIntensity = v);
document.getElementById("color").addEventListener("input", e => viewer.mat.color.set(e.target.value));
document.getElementById("wireBtn").onclick = e => { wireframe = !wireframe; viewer.setWireframe(wireframe); e.target.textContent = `Wireframe: ${wireframe ? "on" : "off"}`; };
document.querySelectorAll("#lodBtns button").forEach(b => b.onclick = () => {
  lod = +b.dataset.lod; document.querySelectorAll("#lodBtns button").forEach(x => x.classList.remove("active")); b.classList.add("active");
  meshTris = viewer.setGeometry(lod); document.getElementById("tris").textContent = meshTris.toLocaleString() + " tris";
});
// Export
document.querySelectorAll("#fmts button").forEach(b => b.onclick = () => { fmt = b.dataset.fmt; document.querySelectorAll("#fmts button").forEach(x => x.classList.remove("active")); b.classList.add("active"); document.getElementById("exportBtn").textContent = `Export ${fmt} (UE5 preset)`; });
document.getElementById("exportBtn").onclick = () => {
  // Rebuild the current geometry for export (same params as viewer):
  const seg = [220, 90, 36][lod], rad = [44, 18, 8][lod];
  import('three').then(THREE => {
    const geo = new THREE.TorusKnotGeometry(0.7, 0.26, seg, rad);
    const glb = exportGLB(geo, "knight");
    download("SM_knight.glb", glb, "model/gltf-binary");
    const manifest = { generator: "Gen3D Studio web 1.0.0", asset: "SM_knight", static_mesh: "SM_knight", material: "M_knight", scale_cm: 100, axis: "Z-up", origin: "floor, pivot centred", tier, tri_count: meshTris, lods: [0, 1, 2, 3, 4].map(i => ({ lod: i, distance_cm: [0, 1500, 3000, 6000, 12000][i] })), collision: { enabled: document.getElementById("collision").checked, presets: ["UCX_knight", "USP_knight"] }, orm_packing: document.getElementById("orm").checked, provenance: { geometry: "procedural", source: "web-demo" } };
    download("SM_knight_UE_manifest.json", new TextEncoder().encode(JSON.stringify(manifest, null, 2)), "application/json");
    document.getElementById("exportBtn").textContent = `✓ ${fmt}_SM_knight.zip ready`;
  });
};
// Library + file input
document.getElementById("libraryList").innerHTML = LIBRARY.map(a => `<div class="lib"><div><b>${a.name}</b><br><small>${a.tris} tris · ${a.date}</small></div><span>${a.tier}</span></div>`).join("");
document.getElementById("fileBtn").onclick = () => document.getElementById("fileInput").click();
document.getElementById("fileInput").addEventListener("change", e => { if (e.target.files[0]) alert(`Import queued: ${e.target.files[0].name} — validation + repair runs in the backend import path (OBJ/FBX/GLB/STL/PLY).`); });
document.getElementById("imgBtn").onclick = () => alert("Image input: on-device segmentation isolates the subject, then the backend conditions generation on it. Use 📁 File in this demo to queue an upload.");
document.getElementById("tris").textContent = meshTris.toLocaleString() + " tris";
