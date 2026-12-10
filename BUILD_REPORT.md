# Build report — Gen3D Studio v1.0.0

## What was built
- Android app (Kotlin + Compose, OpenGL ES viewport, Room, Retrofit, real Kotlin GLB writer, UE exporter, unit test)
- FastAPI backend (generate / upload / jobs / SSE / GLB download / UE manifest, NIM client, pipeline, UE profile, pure-python GLB writer)
- Web demo (Three.js, Generate/Editor/Export/Library, real JS GLB + UE manifest download)
- UE companion plugin skeleton + Python bulk importer
- CI: android.yml (APK + unit tests + backend pytest) and pages.yml (web demo)

## Verification
- `python -m py_compile` on backend files: passed
- Backend pytest: **9 passed locally 2026-12-09** in a venv — 4 original tests (health, GLB contract, generate end-to-end, upload rejection) + 5 DeepSeek tests (no-key local fallback, mocked DeepSeek JSON parse, 401 fallback, NIM fallback, DeepSeek-beats-NIM priority). CI reruns it on push.
- DeepSeek update (v1.1.0, 9 Dec 2026): `backend/deepseek_client.py` (api.deepseek.com/v1, deepseek-chat default, key from DEEPSEEK_API_KEY / DEEPSEEK), `backend/llm_client.py` router (DeepSeek → NIM → local, LLM_PROVIDER pin), `POST /v1/llm/enrich`, `/health` now reports llm_provider + deepseek_configured. Workflow passes `DEEPSEEK_API_KEY: ${{ secrets.deepseek }}`. No real key in repo; tests use fake keys with mocked HTTP.
- GLB contract checked in tests: magic `glTF`, version 2, JSON parses, accessor min/max present.
- Android: `./gradlew assembleDebug` is CI-verified (no Android SDK in this VM, so not run locally). Kotlin files were reviewed, not compiled locally.

## What is real vs optional
- Real, no key: procedural generation, import upgrade, repair, LOD, GLB export, UE manifest, editor, library.
- Real, with key: NIM prompt enrichment via `https://integrate.api.nvidia.com/v1/chat/completions`.
- Optional, env-gated: NIM image model (`NIM_IMAGE_MODEL`), TRELLIS / Hunyuan3D self-hosted worker (`GEN3D_WORKER`).
- Not claimed: hosted Edify 3D NIM — discontinued 2025-06-06. No procedural mesh is labelled diffusion.

## NVIDIANIM secret
No key value is in this repo. Set repo secret `NVIDIANIM` in GitHub Settings → Secrets and variables → Actions. Workflow passes it only as `NVIDIA_API_KEY: ${{ secrets.NVIDIANIM }}` to the backend job. Android never holds it.

## Known limitations
- FBX binary and USD export are backend-produced; the on-device path writes GLB natively and packages the Datasmith manifest + textures.
- On-device ML (SAM segmentation, depth) is an interface in v1.0 — models are operator-supplied; image conditioning in the demo uses the backend path.
- HD diffusion needs a self-hosted GPU worker; without it HD tier is procedural at HD tri/texture budgets.

---

# Addendum — v2.0.0: Gen3D Cloud deploy stack + KittyCAD-native engine (2026-12-09)

## What was built

- **Deploy stack (`deploy/`)**: `docker-compose.yml` (api, backend, redis,
  minio, minio-init, kcl-worker, gpu-worker `--profile gpu`, zoo-mcp
  `--profile mcp`; healthchecks on every long-running service; named
  volumes `redis-data` / `minio-data` / `gen3d-data`), `.env.example`
  (all 14 vars, empty/placeholder, no real keys), `install.sh` (idempotent,
  executable, creates `.env` only if missing, pulls, `up -d --build`,
  waits 120 s for `/healthz` :8080 and `/health` :8000), `README.md`
  (profiles, service/port/env tables, MinIO/S3 store, troubleshooting).
- **Backend integration**: `backend/kcl.py` + `backend/kittycad_client.py`
  (thin wrappers over `gen3d-cloud/`, graceful stubs while it is absent),
  `backend/app.py` v1.2.0 (`POST /v1/generate` accepts
  `engine: "kcl"|"diffusion"|"procedural"` default `"procedural"` and
  `draft_job_id`; `engine="kcl"` → `prompt_to_kcl` + `execute_kcl_fallback`,
  provenance `engine="kcl"` + `kcl_template` + `kcl_provenance`, response
  carries `kcl`, plus `GET /v1/kcl/{job_id}`), `backend/tests/test_kcl.py`
  (5 tests), `backend/requirements.txt` (+ `pytest==8.3.4` under a test
  comment).
- **Android first-run hook**: `app/.../data/DeployStatus.kt`
  (`HttpURLConnection` only, 5 s timeouts, `GET /health`, notes the cloud
  `/healthz` URL) wired in `MainActivity.kt` via `LaunchedEffect` — one
  status line under the header. No other UI behaviour changed.
- **Docs**: `docs/KITTYCAD_ENGINE.md` (repo map, Zoo API table, execution
  paths + provenance labels, KCL subset spec, 8-template catalogue,
  self-hosting guide, token setup, LIMITATIONS in bold), `README.md`
  (Gen3D Cloud section + deploy quickstart + KittyCAD note).

## What is real vs optional (v2.0.0)

- Real, no key: procedural generation (unchanged default), KCL engine via
  the local fallback interpreter (`engine="kcl"`, live-verified end to
  end: `crate` template, GLB download 200, `GET /v1/kcl` returns the same
  source). Deploy stack files are real; `docker compose up` was **not**
  run — no Docker in this VM (see Verification).
- Real, with key: DeepSeek enrichment (unchanged), Zoo hosted text-to-cad /
  KCL completions via `gen3d-cloud/kittycad_client.py` (needs
  `ZOO_API_TOKEN`; `ZooClient().configured()` is False with no token).
- Optional, env/profile-gated: diffusion GPU worker (`--profile gpu`),
  Zoo MCP server (`--profile mcp`), MinIO/S3 store.
- Not present yet (sibling scope, verified 2026-12-09):
  `gen3d-cloud/kcl_worker.py` and a `diffusion_worker` module do not exist,
  so kcl-worker runs a placeholder loop (imports `kcl`, reports ready,
  idles) and the gpu profile will crash-loop until `diffusion_worker`
  lands. No file under `gen3d-cloud/` was created or edited by this work.

## Sibling landed mid-build — contract divergences found and fixed

`gen3d-cloud/` was absent when this work started and appeared while it
was being verified. Reading (not editing) the real files changed four
things from the brief's sketch:

1. **Templates live at `gen3d-cloud/kcl_templates/templates/`** (not
   `gen3d-cloud/kcl/templates/`), 8 real templates: `arch`, `bracket`,
   `crate`, `drone_body`, `gear_blank`, `plate_with_holes`,
   `sword_blade`, `vase_lathe`. `test_kcl.py` now uses the sibling's
   `TEMPLATES_DIR` instead of a hardcoded path. The doc catalogue and
   KCL subset spec were corrected to the real `KCL_SUBSET_SPEC`
   (notably: `hole()` is **recorded, not cut**, by the fallback;
   `subtract`/`union` are ignored, not stubs that cut; default template
   is `bracket`; `prompt_to_kcl` provenance is the string
   `"kcl_fallback"`).
2. **Cloud Dockerfile builds from the repo root** (`COPY gen3d-cloud/ …`,
   `COPY backend/*.py …`) and the app listens on **container port 8000**,
   not 8080. Compose was fixed: `api` build context `..`,
   dockerfile `gen3d-cloud/Dockerfile`, ports `8080:8000`, healthcheck
   `http://localhost:8000/healthz` (host `:8080` unchanged).
3. **Self-import trap in the wrappers**: `backend/kcl.py` doing
   `from kcl import …` resolves to itself and always falls to the stub.
   Both wrappers now load the sibling file by explicit path with
   `importlib.util.spec_from_file_location`, and `backend/kcl.py`
   restores `sys.path` after loading (the sibling inserts
   `gen3d-cloud/` at `sys.path[0]`, which would otherwise shadow the
   backend wrappers for later imports).
4. **`ZooClient.configured()` is an instance method** in the sibling
   client — call `ZooClient().configured()`, not `ZooClient.configured()`.
   The stub keeps a staticmethod so it answers both ways while
   `gen3d-cloud/` is absent.

## CI fixes (local files only)

1. **Backend job** (`.github/workflows/android.yml`): `pip install -r
   backend/requirements.txt pytest` (kept alongside the new pytest line
   in `backend/requirements.txt`).
2. **Android job**: replaced `android-actions/setup-android@v3` (failed
   with "Failed to find package 'tools'" / sdkmanager exit 1) with
   `actions/setup-java@v4` (temurin 17) + an explicit SDK install step
   (official cmdline-tools zip `commandlinetools-linux-11076708_latest.zip`,
   `ANDROID_HOME=$HOME/Android/sdk`, `sdkmanager "platform-tools"
   "platforms;android-34" "build-tools;34.0.0"`, licences accepted) +
   `gradle/actions/setup-gradle@v3`. `./gradlew assembleDebug
   testDebugUnitTest` step and APK artifact upload kept. YAML parses.
3. **`pages.yml`**: the LOCAL file parses cleanly with python yaml
   (verified 2026-12-09, jobs: `deploy`). No fix was needed locally.
   **The remote pages.yml must still be replaced with the local file via
   the browser** (this subagent cannot use the browser) — see "Still
   needs the browser" below.

## Verification (2026-12-09, this VM)

- `python -m py_compile` on all new/changed Python (incl. sibling
  `kcl.py` / `kittycad_client.py`, read-only): **passed**.
- Backend pytest (fresh venv, `pip install -r backend/requirements.txt`):
  **13 passed, 1 skipped** — the 9 original tests + 4 KCL tests
  (templates exist + lint clean, `list_templates` = 8, fallback mesh
  `tri_count > 0` + valid GLB magic, `/v1/generate engine=kcl` end to
  end incl. `GET /v1/kcl` + GLB download). The 1 skip is the
  gen3d-cloud-absent 503 test, correctly skipped now the cloud is present.
  Before the sibling landed the same suite was **10 passed, 4 skipped**.
- Live `TestClient` check: `/health` reports version `1.2.0`;
  `engine=kcl` → 200, `provenance.engine=kcl`, template `crate`,
  `tri_count` 4, GLB download 200; default generate still `procedural`;
  `GET /v1/kcl/<procedural-id>` → 404; `engine=kcl` without cloud → 503
  (verified before the sibling landed).
- `gen3d-cloud` tests (sibling-owned, run read-only, NOT fixed here):
  **10 passed, 4 failed** in 106 s — `test_hd_after_accepted_draft_is_not_409`,
  `test_hd_with_unaccepted_draft_is_409`,
  `test_sse_stream_ends_with_done`,
  `test_kcl_endpoint_returns_source`. Spot-check of the last one: the
  cloud job stays `state: "queued"`, `progress: 0.0` after the 15 s wait
  — the sibling's async worker does not run jobs in this test env. The
  other three failures are plausibly the same root cause (all depend on
  jobs finishing). This is sibling scope; nothing under `gen3d-cloud/`
  was touched.
- `python -c yaml.safe_load` on both workflow files + on
  `deploy/docker-compose.yml`: **all parse**. `bash -n deploy/install.sh`:
  **passed**. No real key values in any new/changed file (grep for
  `sk-…` / `nvapi-…` patterns: clean).
- Docker is **not installed in this VM**, so `docker compose config` /
  `up` and `install.sh` end-to-end were not run; compose validity rests
  on the YAML parse + the sibling Dockerfile inspection above.
- Android: **CI-verified only** (no Android SDK in this VM).
  `DeployStatus.kt` / `MainActivity.kt` were reviewed, not compiled.
  `DeployStatus` uses only `java.net.HttpURLConnection` + coroutines
  (already a dependency via lifecycle-runtime-compose).

## Still needs the browser

- **Remote `pages.yml` replacement**: replace the remote
  `.github/workflows/pages.yml` with the local file via the browser
  (exact remote state unverified from here), then **re-run CI** and
  confirm the Android job (new SDK install step) and backend job
  (13 tests) go green — the SDK step is unproven until CI runs it.
- **Docker run**: `docker compose -f deploy/docker-compose.yml up -d`
  / `./deploy/install.sh` on a host with Docker, to confirm the api
  image builds from the repo root and both healthchecks pass.

## What the user must supply

- **Zoo token (optional)**: `ZOO_API_TOKEN` for hosted text-to-cad /
  KCL completions / `--profile mcp`. Without it the KCL engine still
  works via the local fallback interpreter and procedural paths.
- **DeepSeek: already set** (repo secret `deepseek`; nothing new needed).
- **MinIO root password**: change `MINIO_ROOT_PASSWORD` from the
  placeholder before any non-local deploy.
- No GPU is needed for the default stack; `--profile gpu` additionally
  needs an NVIDIA GPU, the nvidia runtime, and the still-missing
  `diffusion_worker` module.

## Coordinator verification (2026-12-10, after both workers finished)
- Independent re-run in a fresh venv: backend pytest **13 passed, 1 skipped**; gen3d-cloud pytest **14 passed** (1.8s). The 4 gen3d-cloud failures noted in the v2.0.0 addendum above (jobs stuck at `queued`) are resolved — worker 1 fixed the root cause (endpoints must be `async def`; sync `def` endpoints run in a threadpool with no event loop, so the dispatcher never started).
- `python -m py_compile` on all new/changed Python: passed. YAML parse: android.yml, pages.yml, deploy/docker-compose.yml all parse. `bash -n deploy/install.sh`: passed. Grep for real key patterns (`sk-…`/`nvapi-…`): clean.
- KCL fallback smoke check (independent): 8 templates listed, bracket lint clean, fallback GLB valid (magic `glTF`, version 2, JSON parses).
- **Coordinator fix, backend/glb.py:** `box_primitive()` originally emitted only the -Z/+Z faces (4 tris) while `repair_report` claimed manifold=True. Fixed to a closed 24-vertex / 12-triangle box; bracket fallback now reports 12 tris. Both test suites re-run after the fix and still pass (13+1 backend, 14 cloud).
- `__pycache__` directories removed before handoff; tree is 84 files, 460K.
- Still unproven (needs a Docker host / CI run): `docker compose up` end-to-end, install.sh end-to-end, the new Android SDK install step in CI, and the remote pages.yml replacement via the browser.
