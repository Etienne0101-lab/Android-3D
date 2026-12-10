# Android 3D Generative Model Studio — Gen3D Studio

An Android app + backend + web demo that generates HD 3D models from text prompts, images, and uploaded files, edits them interactively, and exports Unreal Engine-ready assets.

**Repo:** `Etienne0101-lab/Android-3D`
**Status:** v2.1.0 — web demo and Android app are functional, not mockups. Generate / import / edit / export / library all do their stated action. See `BUILD_REPORT.md` for what is real vs optional.

## What works now, honestly

| Path | Status |
|---|---|
| Text → enriched prompt → procedural / parametric mesh → GLB | Works offline, no key. Provenance: `procedural` |
| Image → image-conditioned procedural mesh (hash-seeded) → GLB | Works via `POST /v1/generate-image`; provenance records the image SHA-256 and `procedural (image-seeded)` |
| File import (GLB/GLTF/OBJ/STL/PLY) → real parsed mesh → GLB | Works via `POST /v1/upload`; the uploaded bytes are parsed (trimesh), tri count comes from the real mesh, FBX/USD uploads are honestly rejected (no importer) |
| Export GLB/OBJ/STL/FBX/USD at chosen LOD + material | Works via `GET /v1/jobs/{id}/export`; FBX is ASCII FBX 7.7, USD is ASCII USDA (`.usda`), both written from the real mesh |
| Jobs list / delete | `GET /v1/jobs`, `DELETE /v1/jobs/{id}` |
| **DeepSeek prompt enrichment (primary LLM)** | Works when `DEEPSEEK_API_KEY` is set (repo secret `deepseek`). Provenance: `deepseek` |
| NVIDIA NIM prompt enrichment (fallback LLM) | Works when `NVIDIA_API_KEY` is set. Provenance: `nim` |
| NIM image generation for multi-view conditioning | Configurable only — set `NIM_IMAGE_MODEL`, otherwise disabled |
| Self-hosted TRELLIS / Hunyuan3D-class diffusion → mesh | Optional Docker worker, env-gated, documented in `backend/workers/` |
| Android editor: material, LOD, wireframe, orbit, undo/redo, colour picker | Works in app (real OpenGL ES 3.0 renderer in `mesh/Renderer.kt`, GLB parser in `mesh/GlbParser.kt`) |
| Android library | Real Room database; assets saved on every generation/import, with Load / Rename / Delete |
| UE export: GLB + manifest, LOD0–LOD4, UCX collision, ORM option, SM_/T_/M_ naming | Works, files are actually written and shared via FileProvider; see `docs/UE_EXPORT.md` |
| Web demo (`web/`) | Works statically on GitHub Pages (standalone procedural mode) and against a configured backend; library persists in IndexedDB, exports are real per-format files |

### Web demo — standalone vs backend

The web demo at `web/` works with **no backend**: enter a prompt and Generate builds a real procedural mesh in the browser, deterministically seeded from the prompt hash (labelled procedural), and Image/File pickers import real files with Three.js loaders. Set a backend URL in the Generate panel (saved in `localStorage`, empty = standalone) and Test connection (`GET /health`): with a backend configured, Generate calls `POST /v1/generate` (or `/v1/generate-image` with an image), File calls `POST /v1/upload`, and Export calls `GET /v1/jobs/{id}/export` for the chosen format/LOD/material. The library is stored in IndexedDB (empty on first run) with Load / Rename / Delete.

### Android app — what is real

The app renders with a real OpenGL ES 3.0 renderer (`mesh/Renderer.kt`: VBOs, two-light shading, wireframe as GL_LINES, touch-drag orbit + pinch zoom, LOD buffer swaps) and parses GLB files it downloads (`mesh/GlbParser.kt`). Generate calls the backend, polls the job, downloads the GLB, saves the asset to Room, and passes the real mesh to the editor. Image/File use the system pickers (`ActivityResultContracts.GetContent`); offline, image seeds a local procedural mesh and GLB/OBJ files are parsed locally. The editor has a colour picker (swatches + hex), live sliders, and a real Undo/Redo history stack. Export writes real files (GLB/OBJ/STL locally, FBX/USD locally as ASCII writers or via the backend export endpoint when reachable) and shares them through the system share sheet (FileProvider).

### Generative backend — DeepSeek first, NIM fallback

The primary LLM is **DeepSeek**: `https://api.deepseek.com/v1/chat/completions`, model `deepseek-chat` by default (`deepseek-reasoner` via `DEEPSEEK_MODEL`), `Authorization: Bearer <DEEPSEEK_API_KEY>`. It enriches prompts into structured scene tags + an expanded prompt and negative prompt. Check it live with `GET /health` (`llm_provider`, `deepseek_configured`) or `POST /v1/llm/enrich`.

Provider order in `backend/llm_client.py`: DeepSeek → NVIDIA NIM → local offline enricher. Pin one with `LLM_PROVIDER=deepseek|nim|local`; empty means auto-detect, DeepSeek first. Provenance records which provider actually ran.

### Important correction about NVIDIA NIM

The hosted NVIDIA NIM base is `https://integrate.api.nvidia.com/v1` with `Authorization: Bearer nvapi-...`.
The **Edify 3D NIM microservice preview was discontinued 2025-06-06** — there is no live hosted NVIDIA text-to-3D NIM to call today. This project does **not** claim otherwise. NIM is used for what it actually offers: LLM prompt enrichment and (optionally) image models. True diffusion-to-3D runs in the optional self-hosted worker. A procedural mesh is never presented as diffusion-generated. DeepSeek is likewise an LLM, not a 3D-diffusion service — it enriches prompts, it does not generate meshes.

## Quickstart

### Web demo (fastest check)
Open `web/index.html` via GitHub Pages, or locally:
```bash
cd web && python3 -m http.server 8000
# http://localhost:8000
```

### Backend
```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill NVIDIA_API_KEY only if you have one; app works without it
uvicorn app:app --host 0.0.0.0 --port 8000
# POST /v1/generate {"prompt":"armored space knight","tier":"standard"}
# GET  /v1/jobs/{id}  — SSE progress: enrichment → multiview → geometry → remesh → bake → lod
```

### Android
Open in Android Studio (JDK 17, AGP 8.5, minSdk 26, targetSdk 34).
Set backend URL in `app/build.gradle.kts` (`BACKEND_URL`, default `http://10.0.2.2:8000` for emulator) or in-app Settings.
```bash
gradle assembleDebug   # CI also builds this with Gradle 8.7; there is no ./gradlew wrapper in the repo
gradle testDebugUnitTest
```
The app never holds an API key and never calls NVIDIA directly.

## Gen3D Cloud — KittyCAD-native engine + deploy quickstart

v1.2.0 adds a KittyCAD-native generation path alongside the procedural /
diffusion paths. Full engine doc: `docs/KITTYCAD_ENGINE.md`.

- **KCL engine:** `POST /v1/generate {"prompt": "...", "engine": "kcl"}` —
  prompt → KCL (`gen3d-cloud/kcl.py`: `prompt_to_kcl`) → GLB via the local
  KCL fallback interpreter (`execute_kcl_fallback`), provenance
  `engine: "kcl"`, KCL source returned as `kcl` and at `GET /v1/kcl/{job_id}`.
  Default `engine` is still `"procedural"`, so existing callers are unchanged.
  Without `gen3d-cloud/` the KCL path returns HTTP 503 instead of silently
  falling back.
- **KittyCAD note:** the Zoo engine itself is **hosted** (`api.zoo.dev`),
  not self-hosted — text-to-cad returns KCL code and/or a STEP file (outputs
  may be absent; poll `/async/operations/{id}`), and full local KCL execution
  needs the Zoo CLI / kcl-lib. The local fallback interpreter supports only
  a small KCL subset (rectangle/circle profiles, extrude, hole;
  subtract/union are stubs). Diffusion still needs a GPU worker.
- **Deploy:** the whole stack (cloud API `:8080`, backend `:8000`, Redis,
  MinIO `:9000`/`:9001`) is in `deploy/` — see `deploy/README.md`.
  ```bash
  ./deploy/install.sh                                              # CPU-only stack, idempotent
  docker compose -f deploy/docker-compose.yml up -d                 # same, without the script
  docker compose -f deploy/docker-compose.yml --profile gpu up -d  # + diffusion GPU worker (needs NVIDIA GPU)
  docker compose -f deploy/docker-compose.yml --profile mcp up -d  # + Zoo MCP server (needs ZOO_API_TOKEN)
  ```
  Plain `up` works with no GPU and no Zoo token. Set `DEEPSEEK_API_KEY` /
  `ZOO_API_TOKEN` in `deploy/.env` (created from `deploy/.env.example` on
  first run, never overwritten) and re-run install.sh. The Android app
  shows the backend status on first run (`DeployStatus`, `GET /health`).

## Secrets — how to wire them

No key value is in this repo, ever. The backend reads keys from the environment only; the Android app never holds one.

**DeepSeek (primary) — secret titled `deepseek`**
1. Get a key at https://platform.deepseek.com/api_keys (starts `sk-`).
2. GitHub repo → Settings → Secrets and variables → Actions → New repository secret → Name `deepseek`, value = your key.
3. `.github/workflows/android.yml` passes it only as an env var to the backend test job: `DEEPSEEK_API_KEY: ${{ secrets.deepseek }}`. It is never echoed, logged, or committed.
4. For local / server deploys, set `DEEPSEEK_API_KEY` in the environment or a local `.env` (gitignored). The backend also accepts `DEEPSEEK` as an env-var alias.

**NVIDIANIM (fallback)**
1. Get a key at https://build.nvidia.com/settings (starts `nvapi-`).
2. Same repo-secrets flow, name `NVIDIANIM`.
3. Workflow passes it as `NVIDIA_API_KEY: ${{ secrets.NVIDIANIM }}`.

Rotate / revoke a DeepSeek key at platform.deepseek.com, a NIM key at build.nvidia.com, if either is ever exposed.

## UE-first export defaults

- Scale: 1 unit = 1 cm on export, Z-up, origin at floor, pivot centred
- Naming: `SM_<name>`, `T_<name>_BaseColor`, `M_<name>`
- LODs: LOD0–LOD4 with screen-size thresholds in the manifest
- Collision: `UCX_<name>` box / sphere / convex presets
- Textures: 1K Draft / 2K Standard / 4K HD, ORM packing optional
- Manifest: `<name>_UE_manifest.json` — import rules for `ue-plugin/Content/Python/gen3d_import.py`

Full guide: `docs/UE_EXPORT.md`. Architecture: `docs/ARCHITECTURE.md`. API: `docs/API.md`.

## Layout

```
app/          Android (Kotlin + Compose, OpenGL ES viewport, Room, GLB writer)
backend/      FastAPI generation service + NIM client + UE export + GLB writer
gen3d-cloud/  KittyCAD-native cloud service (KCL templates/interpreter, Zoo client) — sibling-owned
deploy/       Docker Compose stack (cloud API, backend, Redis, MinIO) + install.sh
web/          Static Three.js demo (same Generate/Editor/Export/Library tabs)
ue-plugin/    Unreal .uplugin skeleton + Python bulk importer
.github/      android.yml (APK + tests), pages.yml (web demo)
docs/         Architecture, UE export, API, Security, KittyCAD engine
```

## Tiers

| Tier | Tris | Textures | Latency target |
|---|---|---|---|
| Draft | ~8k | 1K | 10–30 s |
| Standard | ~180k | 2K | 1–3 min |
| HD | up to ~1.2M | 4K | 3–8 min (needs GPU worker for diffusion; procedural HD is fast) |

All performance figures are targets, not measured results, until a device ABBA test validates them.
