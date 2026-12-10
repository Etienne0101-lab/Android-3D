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
