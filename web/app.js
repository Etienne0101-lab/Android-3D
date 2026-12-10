import {
  createViewer, exportGLB, download,
  seededTorusKnotParams, createSeededTorusKnotGeometry, buildLodTriCounts,
  repairGeometry, computeRepairReportForGeometry, formatRepairReport,
  writeFBX, writeUSDA, sha256Hex,
} from './viewer3d.js';

// Gen3D Studio web 2.1.0.
// Standalone mode (no backend URL): deterministic procedural generation,
// real file import, real client-side exports. Backend mode: the FastAPI
// backend does generation/import/export; this page only calls it and loads
// the real GLB it returns. No pop-up dialogs anywhere — status is shown in-page.
// No keys are embedded or requested here.

const VERSION = '2.1.0';
const BACKEND_KEY = 'gen3d-backend-url';
const TIERS = [
  { id: 'draft', label: 'Draft', tris: '8k', latency: '10-30 s', onDevice: true },
  { id: 'standard', label: 'Standard', tris: '180k', latency: '1-3 min', onDevice: false },
  { id: 'hd', label: 'HD', tris: '1.2M', latency: '3-8 min', onDevice: false },
];
// Tier tri counts above describe *backend* generation. The procedural
// stand-in built in standalone mode is far smaller; the HUD always shows
// the real tri count of the mesh in the viewer.
const STAGES = ['Prompt enrichment', 'Build geometry', 'Remesh + repair', 'PBR texture bake', 'LOD generation'];
const TERMINAL_OK = ['done', 'completed', 'succeeded', 'success'];
const TERMINAL_FAIL = ['failed', 'error', 'cancelled', 'canceled'];
const DB_NAME = 'gen3d-studio';
const DB_STORE = 'models';

const viewer = createViewer(document.getElementById('viewport'));
let tier = 'standard', lod = 0, wireframe = false, fmt = 'GLB';
let meshTris = viewer.getTriCount();
let currentName = 'knight';
let currentPrompt = document.getElementById('prompt').value;
let currentProvenance = { geometry: 'procedural', source: 'standalone', seedText: 'Gen3D default' };
let lodTriCounts = [];
let backendJobId = null;
let imageFile = null, imageSha256 = null, imageSeedText = null;
let generating = false;

// --- Small helpers ---------------------------------------------------------
const $ = id => document.getElementById(id);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const nextFrame = () => new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)));
function slugify(text) {
  const s = String(text || 'model').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40);
  return s || 'model';
}
function setStatus(el, text) { if (el) el.textContent = text; }
function setProgress(pct, label) {
  $('progress').hidden = false;
  $('barFill').style.width = Math.min(100, Math.max(0, pct)) + '%';
  $('stageText').textContent = label;
}
function hideProgress() { $('progress').hidden = true; }
function updateHud() {
  meshTris = viewer.getTriCount();
  $('tris').textContent = meshTris.toLocaleString() + ' tris';
}
function updateRepairReport() {
  $('repairReport').textContent = formatRepairReport(viewer.computeRepairReport());
}
function refreshMeshState() { updateHud(); updateRepairReport(); }
function assetName() { return slugify(currentName); }
function materialState() { return viewer.getMaterialState(); }

// --- Backend URL -----------------------------------------------------------
function backendBase() {
  const v = ($('backendUrl').value || '').trim();
  return v.replace(/\/+$/, '');
}
function isBackend() { return backendBase().length > 0; }
function loadBackendUrl() {
  try {
    const saved = localStorage.getItem(BACKEND_KEY) || '';
    $('backendUrl').value = saved;
    setStatus($('backendStatus'), saved
      ? `Backend configured: ${saved} — generation, image and file import use the server. Test the connection to confirm it is reachable.`
      : 'Standalone mode — no backend configured. Generation builds a deterministic procedural mesh in your browser; add a backend URL above to use server generation.');
  } catch (e) { setStatus($('backendStatus'), 'Standalone mode — localStorage is unavailable, so the backend URL cannot be saved.'); }
}
$('backendUrl').addEventListener('input', () => {
  try { localStorage.setItem(BACKEND_KEY, $('backendUrl').value.trim()); } catch (e) { /* storage unavailable; URL still works for this session */ }
  setStatus($('backendStatus'), isBackend()
    ? `Backend configured: ${backendBase()} — generation, image and file import use the server. Test the connection to confirm it is reachable.`
    : 'Standalone mode — no backend configured. Generation builds a deterministic procedural mesh in your browser.');
  backendJobId = null;
});
$('clearBackendBtn').onclick = () => {
  $('backendUrl').value = '';
  try { localStorage.removeItem(BACKEND_KEY); } catch (e) { /* ignore */ }
  backendJobId = null;
  setStatus($('backendStatus'), 'Standalone mode — no backend configured. Generation builds a deterministic procedural mesh in your browser.');
};
$('testBackendBtn').onclick = async () => {
  const base = backendBase();
  if (!base) { setStatus($('backendStatus'), 'Standalone mode — enter a backend URL first (empty means standalone).'); return; }
  setStatus($('backendStatus'), `Testing ${base}/health …`);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const res = await fetch(base + '/health', { signal: controller.signal });
    clearTimeout(timer);
    if (!res.ok) { setStatus($('backendStatus'), `Backend responded with HTTP ${res.status} on /health — not OK. Check the URL; standalone mode still works.`); return; }
    const data = await res.json().catch(() => ({}));
    setStatus($('backendStatus'), `Backend OK — ok: ${data.ok === true ? 'true' : String(data.ok)} · provider: ${data.llm_provider || data.provider || 'not reported'}.`);
  } catch (e) {
    clearTimeout(timer);
    setStatus($('backendStatus'), `Offline — could not reach ${base} (${e.name === 'AbortError' ? 'timed out after 8 s' : 'fetch failed; is the server running and reachable from this page?'}). Standalone mode still works.`);
  }
};

// --- Tabs ------------------------------------------------------------------
document.querySelectorAll('nav button').forEach(b => b.onclick = () => {
  document.querySelectorAll('nav button').forEach(x => x.classList.remove('active'));
  document.querySelectorAll('.panel').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); document.getElementById(b.dataset.tab).classList.add('active');
});
// --- Tiers -----------------------------------------------------------------
const tiersEl = $('tiers');
TIERS.forEach(t => {
  const b = document.createElement('button'); b.className = 'tier' + (t.id === tier ? ' active' : '');
  b.innerHTML = `<b>${t.label}</b> — ${t.tris} tris · ${t.latency} ${t.onDevice ? '· On-device' : ''}`;
  b.onclick = () => { tier = t.id; tiersEl.querySelectorAll('.tier').forEach(x => x.classList.remove('active')); b.classList.add('active'); };
  tiersEl.appendChild(b);
});

// --- Image input -----------------------------------------------------------
$('imgBtn').onclick = () => $('imageInput').click();
$('imageInput').addEventListener('change', async e => {
  const file = e.target.files && e.target.files[0];
  if (!file) return;
  imageFile = file;
  $('imagePreview').hidden = false;
  $('imageThumb').src = URL.createObjectURL(file);
  $('imageName').textContent = file.name + ` (${(file.size / 1024).toFixed(1)} KB)`;
  $('imageHash').textContent = 'Hashing image…';
  try {
    const buf = await file.arrayBuffer();
    imageSha256 = await sha256Hex(buf);
    imageSeedText = 'image:' + imageSha256;
    $('imageHash').textContent = 'SHA-256: ' + imageSha256.slice(0, 32) + '…';
    setStatus($('importStatus'), isBackend()
      ? `Image ${file.name} attached — it will be sent to /v1/generate-image when you press Generate.`
      : `Image ${file.name} attached — in standalone mode its SHA-256 seeds the procedural mesh (labelled as image-seeded).`);
  } catch (err) {
    imageSha256 = null; imageSeedText = null;
    $('imageHash').textContent = 'Could not hash this image: ' + err.message;
  }
});
$('clearImageBtn').onclick = () => {
  imageFile = null; imageSha256 = null; imageSeedText = null;
  $('imageInput').value = ''; $('imagePreview').hidden = true;
  $('imageThumb').removeAttribute('src');
  setStatus($('importStatus'), 'Image removed.');
};

// --- Backend job polling ---------------------------------------------------
async function pollJob(jobId) {
  const base = backendBase();
  const started = Date.now();
  while (Date.now() - started < 600000) { // 10 min cap
    const res = await fetch(`${base}/v1/jobs/${jobId}`);
    if (!res.ok) throw new Error(`Job status request failed: HTTP ${res.status}`);
    const job = await res.json();
    const status = String(job.status || '').toLowerCase();
    if (TERMINAL_OK.includes(status)) return job;
    if (TERMINAL_FAIL.includes(status)) throw new Error(`Backend job ${jobId} ended with status "${job.status}"${job.error ? ': ' + job.error : ''}.`);
    const pct = job.progress != null ? Math.round(job.progress) : null;
    setProgress(pct != null ? pct : 50, `Backend: ${job.status || 'working'}${pct != null ? ' — ' + pct + '%' : ' …'}`);
    await sleep(1500);
  }
  throw new Error(`Backend job ${jobId} did not finish within 10 minutes.`);
}
async function loadGlbIntoViewer(arrayBuffer, name, provenance) {
  const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js');
  const loader = new GLTFLoader();
  const gltf = await new Promise((resolve, reject) => loader.parse(arrayBuffer, '', resolve, reject));
  viewer.setMeshFromObject(gltf.scene, name, provenance);
  return gltf;
}

// --- Generate: standalone (real staged work, no timer) ----------------------
async function generateStandalone() {
  const prompt = $('prompt').value.trim() || 'untitled model';
  currentPrompt = prompt;
  const seedText = imageSeedText ? `${prompt}|${imageSeedText}` : prompt;
  const name = slugify(prompt);
  currentName = name;

  // Stage 1 — enrich: hash the prompt (+ image hash) and derive parameters.
  setProgress(5, STAGES[0] + '… hashing prompt' + (imageSha256 ? ' + image SHA-256' : '') + ' to derive mesh parameters');
  await nextFrame();
  const params = seededTorusKnotParams(seedText, tier);
  const prov = {
    geometry: 'procedural', source: 'standalone',
    seedText, seed: params.seed, tier,
    params: { p: params.p, q: params.q, radius: params.radius, tube: params.tube, tubularSegments: params.tubularSegments, radialSegments: params.radialSegments },
    imageSha256: imageSha256 || null,
    note: 'Procedural stand-in mesh generated in the browser (seeded torus-knot), not a server model.',
  };

  // Stage 2 — build geometry: actually construct it.
  setProgress(25, STAGES[1] + '… building seeded torus-knot (p=' + params.p + ', q=' + params.q + ')');
  await nextFrame();
  const geometry = createSeededTorusKnotGeometry(params);
  viewer.setSeed(seedText, tier);
  viewer.setMeshFromGeometry(geometry, name, prov);

  // Stage 3 — repair: actually scan + fix the geometry, then measure it.
  setProgress(50, STAGES[2] + '… scanning for degenerate triangles');
  await nextFrame();
  const repair = repairGeometry(geometry);
  const report = computeRepairReportForGeometry(geometry);

  // Stage 4 — bake: bounding data + material application (real work).
  setProgress(70, STAGES[3] + '… computing bounds and applying editor material');
  await nextFrame();
  geometry.computeBoundingBox(); geometry.computeBoundingSphere();
  const mat = materialState();

  // Stage 5 — LODs: actually build LOD 0..4 and count their tris.
  setProgress(88, STAGES[4] + '… building LOD 0–4 and counting triangles');
  await nextFrame();
  lodTriCounts = buildLodTriCounts(params);

  currentProvenance = prov;
  backendJobId = null;
  refreshMeshState();
  setProgress(100, 'Done — procedural mesh ready');
  setStatus($('genStatus'), `Procedural mesh (standalone): "${prompt}" → seed 0x${params.seed.toString(16)}, torus-knot p=${params.p} q=${params.q}, radius ${params.radius.toFixed(2)}, tube ${params.tube.toFixed(2)}, tier ${tier}. Real tri count ${meshTris.toLocaleString()} (HUD). Repair: ${repair.degenerateRemoved} degenerate tris removed.`);
  setStatus($('provenanceLine'), `Provenance: procedural · standalone · seed 0x${params.seed.toString(16)}${imageSha256 ? ' · image-seeded (SHA-256 ' + imageSha256.slice(0, 16) + '…)' : ''} · material metallic ${mat.metallic}, roughness ${mat.roughness}, colour ${mat.color}.`);
  await saveCurrentToLibrary({ auto: true });
  document.querySelector('[data-tab="editor"]').click();
}

// --- Generate: backend ------------------------------------------------------
async function generateBackend() {
  const base = backendBase();
  const prompt = $('prompt').value.trim() || 'untitled model';
  currentPrompt = prompt;
  const name = slugify(prompt);
  currentName = name;
  let job;
  setProgress(10, 'Sending prompt to backend…');
  if (imageFile) {
    const fd = new FormData();
    fd.append('image', imageFile, imageFile.name);
    fd.append('prompt', prompt);
    fd.append('tier', tier);
    const res = await fetch(base + '/v1/generate-image', { method: 'POST', body: fd });
    if (!res.ok) throw new Error(`POST /v1/generate-image failed: HTTP ${res.status}`);
    job = await res.json();
  } else {
    const res = await fetch(base + '/v1/generate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ prompt, tier }) });
    if (!res.ok) throw new Error(`POST /v1/generate failed: HTTP ${res.status}`);
    job = await res.json();
  }
  if (!job || !job.id) throw new Error('Backend did not return a job id.');
  backendJobId = job.id;
  setProgress(25, `Backend job ${job.id} — ${job.status || 'queued'}…`);
  const done = await pollJob(job.id);
  setProgress(85, 'Downloading generated GLB…');
  const dl = await fetch(`${base}/v1/jobs/${job.id}/download.glb`);
  if (!dl.ok) throw new Error(`GET /v1/jobs/${job.id}/download.glb failed: HTTP ${dl.status}`);
  const buf = await dl.arrayBuffer();
  const prov = {
    geometry: 'backend', source: 'backend', backendJobId: job.id, tier,
    provenance: done.provenance || job.provenance || null,
    repairReport: done.repair_report || job.repair_report || null,
    note: 'Model generated by the backend; GLB downloaded from the backend and loaded into the viewer.',
  };
  await loadGlbIntoViewer(buf, name, prov);
  currentProvenance = prov;
  // Real LOD chain for the manifest: recompute from the loaded mesh is not
  // possible client-side for a backend asset, so LODs come from the job if
  // the backend reported them; otherwise the chain is the single loaded mesh.
  lodTriCounts = Array.isArray(done.lods) ? done.lods : [{ lod: 0, triCount: viewer.getTriCount() }];
  refreshMeshState();
  setProgress(100, 'Done — backend model loaded');
  const rr = prov.repairReport;
  setStatus($('genStatus'), `Backend model loaded (job ${job.id}, tier ${tier}). Real tri count ${meshTris.toLocaleString()} (HUD).` + (rr ? ` Backend repair report: ${typeof rr === 'string' ? rr : JSON.stringify(rr)}.` : ' Backend returned no repair report; the report below is computed from the loaded mesh.'));
  setStatus($('provenanceLine'), `Provenance: backend · job ${job.id} · ${JSON.stringify(prov.provenance || { generator: 'backend', prompt, tier })}.`);
  await saveCurrentToLibrary({ auto: true, glbBytes: new Uint8Array(buf) });
  document.querySelector('[data-tab="editor"]').click();
}

$('genBtn').onclick = async () => {
  if (generating) return;
  generating = true;
  $('genBtn').disabled = true;
  hideProgress();
  try {
    if (isBackend()) await generateBackend();
    else await generateStandalone();
  } catch (e) {
    setStatus($('genStatus'), 'Generate failed: ' + e.message + (isBackend() ? ' The backend may be offline — clear the backend URL to use standalone mode.' : ''));
    setStatus($('provenanceLine'), '');
    hideProgress();
  } finally {
    generating = false;
    $('genBtn').disabled = false;
    setTimeout(hideProgress, 1500);
  }
};

// --- File import ------------------------------------------------------------
$('fileBtn').onclick = () => $('fileInput').click();
$('fileInput').addEventListener('change', async e => {
  const file = e.target.files && e.target.files[0];
  e.target.value = '';
  if (!file) return;
  const ext = (file.name.split('.').pop() || '').toLowerCase();
  const supported = ['obj', 'glb', 'gltf', 'stl', 'ply', 'fbx'];
  if (!supported.includes(ext)) {
    setStatus($('importStatus'), `Cannot import ${file.name}: .${ext} is not supported. Supported: .obj .glb .gltf .stl .ply .fbx.`);
    return;
  }
  setStatus($('importStatus'), `Importing ${file.name}…`);
  try {
    if (isBackend()) {
      await importViaBackend(file, ext);
    } else {
      await importStandalone(file, ext);
    }
  } catch (err) {
    setStatus($('importStatus'), `Import failed for ${file.name}: ${err.message}`);
  }
});
async function importViaBackend(file, ext) {
  const base = backendBase();
  const fd = new FormData();
  fd.append('file', file, file.name);
  const res = await fetch(base + '/v1/upload', { method: 'POST', body: fd });
  if (!res.ok) throw new Error(`POST /v1/upload failed: HTTP ${res.status}`);
  const job = await res.json();
  if (!job || !job.id) throw new Error('Backend did not return a job id for the upload.');
  backendJobId = job.id;
  const done = await pollJob(job.id);
  const dl = await fetch(`${base}/v1/jobs/${job.id}/download.glb`);
  if (!dl.ok) throw new Error(`GET /v1/jobs/${job.id}/download.glb failed: HTTP ${dl.status}`);
  const buf = await dl.arrayBuffer();
  const name = slugify(file.name.replace(/\.[^.]+$/, ''));
  currentName = name; currentPrompt = 'import: ' + file.name;
  currentProvenance = { geometry: 'backend-import', source: 'backend', backendJobId: job.id, importedFile: file.name, repairReport: done.repair_report || job.repair_report || null };
  await loadGlbIntoViewer(buf, name, currentProvenance);
  lodTriCounts = [{ lod: 0, triCount: viewer.getTriCount() }];
  refreshMeshState();
  const r = viewer.computeRepairReport();
  setStatus($('importStatus'), `Imported ${file.name} via backend (job ${job.id}): ${meshTris.toLocaleString()} tris, ${r ? r.vertexCount.toLocaleString() + ' vertices' : ''}, ${r ? r.degenerateTris + ' degenerate tris' : ''}, indexed: ${r && r.indexed ? 'yes' : 'no'}. Materials use the editor material.`);
  await saveCurrentToLibrary({ auto: true, glbBytes: new Uint8Array(buf) });
}
async function importStandalone(file, ext) {
  const buf = await file.arrayBuffer();
  const name = slugify(file.name.replace(/\.[^.]+$/, ''));
  let object = null;
  if (ext === 'glb' || ext === 'gltf') {
    const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js');
    const gltf = await new Promise((resolve, reject) => new GLTFLoader().parse(buf, '', resolve, reject));
    object = gltf.scene;
  } else if (ext === 'obj') {
    const { OBJLoader } = await import('three/addons/loaders/OBJLoader.js');
    object = new OBJLoader().parse(new TextDecoder().decode(buf));
  } else if (ext === 'stl') {
    const { STLLoader } = await import('three/addons/loaders/STLLoader.js');
    const { Mesh, Group } = await import('three');
    const geo = new STLLoader().parse(buf);
    const g = new Group(); g.add(new Mesh(geo, viewer.mat)); object = g;
  } else if (ext === 'ply') {
    const { PLYLoader } = await import('three/addons/loaders/PLYLoader.js');
    const { Mesh, Group } = await import('three');
    const geo = new PLYLoader().parse(buf);
    const g = new Group(); g.add(new Mesh(geo, viewer.mat)); object = g;
  } else if (ext === 'fbx') {
    const { FBXLoader } = await import('three/addons/loaders/FBXLoader.js');
    object = new FBXLoader().parse(buf, '');
  }
  if (!object) throw new Error('No loader produced a mesh for .' + ext);
  currentName = name; currentPrompt = 'import: ' + file.name;
  currentProvenance = { geometry: 'import', source: 'standalone', importedFile: file.name, format: ext, note: 'Imported file loaded locally; materials replaced with the editor material.' };
  viewer.setMeshFromObject(object, name, currentProvenance);
  backendJobId = null;
  lodTriCounts = [{ lod: 0, triCount: viewer.getTriCount() }];
  refreshMeshState();
  const r = viewer.computeRepairReport();
  setStatus($('importStatus'), `Imported ${file.name} (${ext.toUpperCase()}, ${(file.size / 1024).toFixed(1)} KB): ${meshTris.toLocaleString()} tris, ${r ? r.vertexCount.toLocaleString() + ' vertices' : ''}, ${r ? r.degenerateTris + ' degenerate tris' : ''}, indexed: ${r && r.indexed ? 'yes' : 'no'}, UVs: ${r && r.hasUVs ? 'yes' : 'no'}. Validation: ${r && r.degenerateTris === 0 ? 'passed (no degenerate tris found)' : 'passed with degenerate tris noted — see repair report'}. Materials use the editor material.`);
  await saveCurrentToLibrary({ auto: true });
}

// --- Editor: sliders + colour, with real Undo/Redo history ------------------
const historyStack = [];
let historyIndex = -1;
function snapshot() {
  return {
    metallic: +$('metallic').value, roughness: +$('roughness').value,
    emissive: +$('emissive').value, color: $('color').value,
    wireframe, lod,
  };
}
function applySnapshot(s) {
  $('metallic').value = s.metallic; $('metallicV').textContent = s.metallic.toFixed(2);
  $('roughness').value = s.roughness; $('roughnessV').textContent = s.roughness.toFixed(2);
  $('emissive').value = s.emissive; $('emissiveV').textContent = s.emissive.toFixed(2);
  $('color').value = s.color;
  viewer.mat.metalness = s.metallic; viewer.mat.roughness = s.roughness;
  viewer.mat.emissiveIntensity = s.emissive; viewer.mat.color.set(s.color);
  if (s.wireframe !== wireframe) { wireframe = s.wireframe; viewer.setWireframe(wireframe); $('wireBtn').textContent = `Wireframe: ${wireframe ? 'on' : 'off'}`; }
  if (s.lod !== lod) {
    lod = s.lod;
    document.querySelectorAll('#lodBtns button').forEach(x => x.classList.toggle('active', +x.dataset.lod === lod));
    // LOD rebuild only applies to procedural meshes; imported/backend meshes
    // keep their loaded geometry and the LOD buttons report that honestly.
    if (currentProvenance && currentProvenance.geometry === 'procedural') viewer.setGeometry(lod);
    refreshMeshState();
  }
  updateUndoRedo();
}
function pushHistory() {
  historyStack.length = historyIndex + 1;
  historyStack.push(snapshot());
  if (historyStack.length > 50) historyStack.shift();
  historyIndex = historyStack.length - 1;
  updateUndoRedo();
}
function updateUndoRedo() {
  $('undoBtn').disabled = historyIndex <= 0;
  $('redoBtn').disabled = historyIndex >= historyStack.length - 1;
}
$('undoBtn').onclick = () => { if (historyIndex > 0) { historyIndex--; applySnapshot(historyStack[historyIndex]); } };
$('redoBtn').onclick = () => { if (historyIndex < historyStack.length - 1) { historyIndex++; applySnapshot(historyStack[historyIndex]); } };
const bindSlider = (id, vid, fn) => {
  const el = $(id);
  el.addEventListener('input', e => { $(vid).textContent = (+e.target.value).toFixed(2); fn(+e.target.value); });
  el.addEventListener('change', () => pushHistory());
};
bindSlider('metallic', 'metallicV', v => { viewer.mat.metalness = v; });
bindSlider('roughness', 'roughnessV', v => { viewer.mat.roughness = v; });
bindSlider('emissive', 'emissiveV', v => { viewer.mat.emissiveIntensity = v; });
$('color').addEventListener('input', e => { viewer.mat.color.set(e.target.value); });
$('color').addEventListener('change', () => pushHistory());
$('wireBtn').onclick = e => {
  wireframe = !wireframe; viewer.setWireframe(wireframe);
  e.target.textContent = `Wireframe: ${wireframe ? 'on' : 'off'}`;
  pushHistory();
};
document.querySelectorAll('#lodBtns button').forEach(b => b.onclick = () => {
  lod = +b.dataset.lod;
  document.querySelectorAll('#lodBtns button').forEach(x => x.classList.remove('active')); b.classList.add('active');
  if (currentProvenance && currentProvenance.geometry === 'procedural') {
    viewer.setGeometry(lod);
    refreshMeshState();
  } else {
    setStatus($('repairReport'), formatRepairReport(viewer.computeRepairReport()) + ` LOD ${lod} selected, but this mesh was imported/generated by the backend, so no procedural LOD rebuild was applied — the loaded mesh is shown as-is.`);
  }
  pushHistory();
});
pushHistory(); // initial state

// --- Export -----------------------------------------------------------------
document.querySelectorAll('#fmts button').forEach(b => b.onclick = () => {
  fmt = b.dataset.fmt;
  document.querySelectorAll('#fmts button').forEach(x => x.classList.remove('active')); b.classList.add('active');
  $('exportBtn').textContent = `Export ${fmt} (UE5 preset)`;
});
function buildManifest() {
  const mat = materialState();
  const r = viewer.computeRepairReport();
  return {
    generator: 'Gen3D Studio web ' + VERSION,
    asset: 'SM_' + assetName(),
    static_mesh: 'SM_' + assetName(),
    material: 'M_' + assetName(),
    scale_cm: 100, axis: 'Z-up', origin: 'geometry centred at origin; viewer display offset is not baked into exports',
    tier,
    tri_count: meshTris,
    vertex_count: r ? r.vertexCount : null,
    lods: (lodTriCounts.length ? lodTriCounts : [{ lod: 0, triCount: meshTris }]).map(l => ({ lod: l.lod, tri_count: l.triCount, distance_cm: [0, 1500, 3000, 6000, 12000][l.lod] || 0 })),
    collision: { enabled: $('collision').checked, presets: ['UCX_' + assetName(), 'USP_' + assetName()] },
    orm_packing: $('orm').checked,
    lod_chain_export: $('lodExport').checked,
    material: { color: mat.color, metallic: mat.metallic, roughness: mat.roughness, emissive: mat.emissive, wireframe: wireframe, lod },
    provenance: currentProvenance,
    prompt: currentPrompt,
    repair_report: r,
  };
}
async function exportStandalone() {
  const name = assetName();
  const mat = materialState();
  const data = viewer.getCurrentMeshData();
  if (data.triCount === 0) throw new Error('Nothing to export — generate or import a model first.');
  const extMap = { GLB: 'glb', OBJ: 'obj', STL: 'stl', FBX: 'fbx', USD: 'usda' };
  const ext = extMap[fmt] || 'glb';
  if (fmt === 'GLB') {
    const { GLTFExporter } = await import('three/addons/exporters/GLTFExporter.js');
    const buf = await new Promise((resolve, reject) => {
      new GLTFExporter().parse(viewer.getRootObject(), resolve, reject, { binary: true });
    });
    download(`SM_${name}.glb`, new Uint8Array(buf), 'model/gltf-binary');
  } else if (fmt === 'OBJ') {
    const { OBJExporter } = await import('three/addons/exporters/OBJExporter.js');
    download(`SM_${name}.obj`, new TextEncoder().encode(new OBJExporter().parse(viewer.getRootObject())), 'text/plain');
  } else if (fmt === 'STL') {
    const { STLExporter } = await import('three/addons/exporters/STLExporter.js');
    const out = new STLExporter().parse(viewer.getRootObject(), { binary: false });
    download(`SM_${name}.stl`, new TextEncoder().encode(out), 'model/stl');
  } else if (fmt === 'FBX') {
    download(`SM_${name}.fbx`, new TextEncoder().encode(writeFBX(data, name, mat)), 'application/octet-stream');
  } else if (fmt === 'USD') {
    download(`SM_${name}.usda`, new TextEncoder().encode(writeUSDA(data, name, mat)), 'text/plain');
  }
  return ext;
}
$('exportBtn').onclick = async () => {
  const name = assetName();
  if (viewer.getTriCount() === 0) { setStatus($('exportStatus'), 'Nothing to export — generate or import a model first.'); return; }
  $('exportBtn').disabled = true;
  try {
    let usedBackend = false;
    if (isBackend() && backendJobId) {
      const base = backendBase();
      const mat = materialState();
      const q = new URLSearchParams({
        format: fmt.toLowerCase(), lod: String(lod),
        metallic: String(mat.metallic), roughness: String(mat.roughness),
        emissive: String(mat.emissive), color: mat.color.replace('#', ''),
      });
      const res = await fetch(`${base}/v1/jobs/${backendJobId}/export?${q.toString()}`);
      if (res.ok) {
        const blob = await res.blob();
        const ext = (res.headers.get('content-disposition') || '').match(/\.(\w+)["']?\s*$/)?.[1]
          || { GLB: 'glb', OBJ: 'obj', STL: 'stl', FBX: 'fbx', USD: 'usda' }[fmt];
        download(`SM_${name}.${ext}`, await blob.arrayBuffer(), blob.type || 'application/octet-stream');
        usedBackend = true;
        setStatus($('exportStatus'), `Exported SM_${name}.${ext} from the backend (job ${backendJobId}) with material metallic ${mat.metallic}, roughness ${mat.roughness}, emissive ${mat.emissive}, colour ${mat.color}, LOD ${lod}. Manifest downloaded separately below.`);
      } else {
        setStatus($('exportStatus'), `Backend export failed (HTTP ${res.status}) — falling back to a client-side ${fmt} export of the mesh currently in the viewer.`);
      }
    } else if (isBackend() && !backendJobId) {
      setStatus($('exportStatus'), 'Backend is configured but there is no backend job for this mesh (it was generated or imported in standalone mode), so this export is produced client-side from the mesh in the viewer.');
    }
    if (!usedBackend) {
      const ext = await exportStandalone();
      setStatus($('exportStatus'), `Exported SM_${name}.${ext} client-side from the current mesh (${meshTris.toLocaleString()} tris, material metallic ${materialState().metallic}, roughness ${materialState().roughness}, colour ${materialState().color}).${fmt === 'FBX' ? ' FBX is an ASCII 7.x file from the client-side writer, not Autodesk SDK output.' : ''}${fmt === 'USD' ? ' USD is a USDA text file from the client-side writer, not Pixar USD SDK output.' : ''} Manifest downloaded separately below.`);
    }
    const manifest = buildManifest();
    download(`SM_${name}_UE_manifest.json`, new TextEncoder().encode(JSON.stringify(manifest, null, 2)), 'application/json');
  } catch (e) {
    setStatus($('exportStatus'), 'Export failed: ' + e.message);
  } finally {
    $('exportBtn').disabled = false;
  }
};

// --- Library: real IndexedDB persistence (raw API, no library) --------------
function openDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => { req.result.createObjectStore(DB_STORE, { keyPath: 'id', autoIncrement: true }); };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
async function idbAdd(entry) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(DB_STORE, 'readwrite');
    const req = tx.objectStore(DB_STORE).add(entry);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
async function idbAll() {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const req = db.transaction(DB_STORE, 'readonly').objectStore(DB_STORE).getAll();
    req.onsuccess = () => resolve(req.result || []);
    req.onerror = () => reject(req.error);
  });
}
async function idbGet(id) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const req = db.transaction(DB_STORE, 'readonly').objectStore(DB_STORE).get(id);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
async function idbPut(entry) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(DB_STORE, 'readwrite');
    tx.objectStore(DB_STORE).put(entry);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
async function idbDelete(id) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(DB_STORE, 'readwrite');
    tx.objectStore(DB_STORE).delete(id);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
function currentGlbBytes() {
  const geo = viewer.getCurrentGeometry();
  if (!geo) return null;
  const bytes = exportGLB(geo, assetName(), materialState());
  geo.dispose();
  return bytes;
}
async function saveCurrentToLibrary(opts) {
  opts = opts || {};
  try {
    if (viewer.getTriCount() === 0) return null;
    const bytes = opts.glbBytes || currentGlbBytes();
    if (!bytes) return null;
    const entry = {
      name: currentName, prompt: currentPrompt, tier,
      triCount: viewer.getTriCount(),
      date: new Date().toISOString(),
      glb: bytes.buffer.slice ? bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) : bytes.buffer,
      provenance: currentProvenance,
      material: materialState(),
    };
    const id = await idbAdd(entry);
    await renderLibrary();
    if (!opts.auto) setStatus($('libraryStatus'), `Saved "${currentName}" to the library (${entry.triCount.toLocaleString()} tris).`);
    return id;
  } catch (e) {
    if (!opts.auto) setStatus($('libraryStatus'), 'Could not save to the library: ' + e.message);
    return null;
  }
}
async function renderLibrary() {
  const list = $('libraryList');
  list.innerHTML = '';
  let entries = [];
  try { entries = await idbAll(); } catch (e) {
    setStatus($('libraryStatus'), 'Library unavailable: IndexedDB error — ' + e.message);
    return;
  }
  entries.sort((a, b) => new Date(b.date) - new Date(a.date));
  if (entries.length === 0) {
    const p = document.createElement('p');
    p.className = 'note';
    p.textContent = 'Library is empty — generate or import a model, then save it here. Entries are stored in this browser (IndexedDB) and persist across visits.';
    list.appendChild(p);
    setStatus($('libraryStatus'), '');
    return;
  }
  entries.forEach(entry => {
    const row = document.createElement('div');
    row.className = 'lib';
    const info = document.createElement('div');
    const title = document.createElement('b'); title.textContent = entry.name;
    const sub = document.createElement('small');
    sub.textContent = `${Number(entry.triCount || 0).toLocaleString()} tris · ${entry.tier || ''} · ${new Date(entry.date).toLocaleDateString()}`;
    const promptLine = document.createElement('small');
    promptLine.textContent = entry.prompt || '';
    info.appendChild(title); info.appendChild(document.createElement('br')); info.appendChild(sub);
    if (entry.prompt) { info.appendChild(document.createElement('br')); info.appendChild(promptLine); }
    const actions = document.createElement('span');
    actions.className = 'libActions';
    const loadBtn = document.createElement('button'); loadBtn.textContent = 'Load';
    loadBtn.onclick = () => loadLibraryEntry(entry.id);
    const renameBtn = document.createElement('button'); renameBtn.textContent = 'Rename';
    renameBtn.onclick = () => startRename(row, entry, info);
    const delBtn = document.createElement('button'); delBtn.textContent = 'Delete';
    delBtn.onclick = async () => { await idbDelete(entry.id); setStatus($('libraryStatus'), `Deleted "${entry.name}" from the library.`); await renderLibrary(); };
    actions.appendChild(loadBtn); actions.appendChild(renameBtn); actions.appendChild(delBtn);
    row.appendChild(info); row.appendChild(actions);
    list.appendChild(row);
  });
}
function startRename(row, entry, info) {
  const input = document.createElement('input');
  input.type = 'text'; input.value = entry.name; input.className = 'renameInput';
  const save = document.createElement('button'); save.textContent = 'Save';
  save.onclick = async () => {
    const newName = input.value.trim() || entry.name;
    entry.name = newName;
    await idbPut(entry);
    setStatus($('libraryStatus'), `Renamed to "${newName}".`);
    await renderLibrary();
  };
  const cancel = document.createElement('button'); cancel.textContent = 'Cancel';
  cancel.onclick = () => renderLibrary();
  info.innerHTML = '';
  info.appendChild(input);
  row.querySelector('.libActions').replaceChildren(save, cancel);
  input.focus(); input.select();
}
async function loadLibraryEntry(id) {
  try {
    const entry = await idbGet(id);
    if (!entry || !entry.glb) { setStatus($('libraryStatus'), 'Could not load that entry — it has no stored model data.'); return; }
    const buf = entry.glb;
    const name = slugify(entry.name);
    currentName = name; currentPrompt = entry.prompt || entry.name; tier = entry.tier || tier;
    currentProvenance = { ...(entry.provenance || {}), source: 'library', libraryId: id, note: 'Loaded from the IndexedDB library; stored GLB holds merged geometry + editor material (textures are not preserved).' };
    await loadGlbIntoViewer(buf, name, currentProvenance);
    if (entry.material) {
      viewer.mat.metalness = entry.material.metallic; viewer.mat.roughness = entry.material.roughness;
      viewer.mat.emissiveIntensity = entry.material.emissive || 0; viewer.mat.color.set(entry.material.color || '#4a86c8');
      $('metallic').value = viewer.mat.metalness; $('metallicV').textContent = viewer.mat.metalness.toFixed(2);
      $('roughness').value = viewer.mat.roughness; $('roughnessV').textContent = viewer.mat.roughness.toFixed(2);
      $('emissive').value = viewer.mat.emissiveIntensity; $('emissiveV').textContent = viewer.mat.emissiveIntensity.toFixed(2);
      $('color').value = entry.material.color || '#4a86c8';
    }
    backendJobId = null;
    lodTriCounts = [{ lod: 0, triCount: viewer.getTriCount() }];
    refreshMeshState();
    setStatus($('libraryStatus'), `Loaded "${entry.name}" (${meshTris.toLocaleString()} tris) into the viewer.`);
    document.querySelector('[data-tab="editor"]').click();
  } catch (e) {
    setStatus($('libraryStatus'), 'Load failed: ' + e.message);
  }
}
$('saveLibraryBtn').onclick = () => saveCurrentToLibrary({ auto: false });
$('refreshLibraryBtn').onclick = () => renderLibrary();

// --- Init --------------------------------------------------------------------
loadBackendUrl();
refreshMeshState();
renderLibrary();
updateUndoRedo();
$('tris').textContent = meshTris.toLocaleString() + ' tris';
