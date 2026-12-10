# Gen3D Cloud — gen3d-cloud/

Cloud generation service for Gen3D Studio (v2.0.0). Jobs flow through a
tiered orchestrator with a conditioning-hash cache, draft-first HD
gating, a preemptible GPU pool, and honest provenance labels.

## Architecture

```
POST /v1/generate ──> Orchestrator.submit(Conditioning)
                        ├─ cache hit? ──> DONE, 0 GPU
                        ├─ tier == hd? ──> needs accepted draft (else 409)
                        └─ priority queue (hd > standard > draft)
                             └─ GpuPool (tier slots + borrowing + draft preemption)
                                  stages: conditioning → multiview → geometry
                                          → post → uploading → done
                                  every stage checks job.cancelled
```

| Module | Role |
|---|---|
| `app.py` | FastAPI 2.0.0: generate / jobs / cancel / accept-draft / SSE stream / KCL source / healthz |
| `orchestrator.py` | Conditioning (SHA256 cache key), Job/JobState, GpuPool, draft-first gate, metrics |
| `adapters.py` | DraftAdapter, ProductionAdapter (TRELLIS/Hunyuan-class, env-gated), KclAdapter |
| `kcl.py` | KCL templates, lint, fallback interpreter (real GLB via backend/glb.py) |
| `kcl_templates/templates/` | 8 bundled `.kcl` templates (bracket, plate, gear, vase, sword, arch, crate, drone) |
| `kittycad_client.py` | Zoo API client (api.zoo.dev), Bearer ZOO_API_TOKEN, optional |
| `geometry.py` | CPU post pipeline: LOD 0–4, repair, PBR slots, ASTC/BC notes, UE manifest |
| `store.py` | ObjectStore: LocalStore (default) / S3Store (env-gated, boto3 optional) |
| `backend_path.py` | Reuses `../backend/` modules (glb, ue, llm_client, deepseek_client, nim_client) |

No API key value is ever embedded, logged, or returned. The GLB writer
is reused from `backend/glb.py` — it is not duplicated here.

## KittyCAD / Zoo repo map

- Zoo API docs: https://zoo.dev/docs/api
- KittyCAD API (Zoo): https://github.com/KittyCAD/kittycad.py
- KCL language + docs: https://github.com/KittyCAD/kcl
- kcl-lib crates (Rust): https://crates.io/crates/kcl-lib
- Zoo CLI (`zoo kcl export` wraps the websocket engine): https://github.com/KittyCAD/cli
- Modeling-app (Zoo Design Studio): https://github.com/KittyCAD/modeling-app
- Zoo API base: `https://api.zoo.dev`, Bearer `ZOO_API_TOKEN`

### Open / self-hosted vs hosted

| Path | Open? | Runs where | Provenance |
|---|---|---|---|
| KCL templates + fallback interpreter (`kcl.py`) | Yes — local code | This service (CPU) | `kcl_fallback` |
| KCL via local `zoo`/`kcl` binary (lint path) | Yes — binary | This host | `kcl_local` |
| Zoo text-to-CAD (`POST /ai/text-to-cad/{format}`) | No — hosted/proprietary | api.zoo.dev | `kcl_zoo_hosted` |
| TRELLIS / Hunyuan worker (`GEN3D_WORKER`) | Depends on worker | Worker host | `trellis` / `hunyuan` (only when the worker reports it) |
| No worker configured | — | — | `procedural` (simulated timing only) |

The Zoo geometry engine is hosted/proprietary, not self-hostable.
Fallback output is never presented as Zoo-engine output.

## Setup

```bash
python3 -m venv /tmp/gen3dcloud-venv
/tmp/gen3dcloud-venv/bin/pip install -r gen3d-cloud/requirements.txt
```

### Zoo token (optional)

```bash
export ZOO_API_TOKEN="..."   # from https://zoo.dev — never commit it
```

Without it, `ZooClient.configured()` is False, the KCL path uses local
templates (`kcl_fallback`), and `/healthz` reports `zoo_configured: false`.
All Zoo methods raise `RuntimeError("ZOO_API_TOKEN not configured")`.

### DeepSeek (optional, prompt enrichment only)

```bash
export DEEPSEEK_API_KEY="sk-..."   # DeepSeek-first router (backend/llm_client.py)
```

DeepSeek enriches prompts into tags for template selection. It never
generates geometry, and the KCL provenance stays `kcl_fallback` even
when DeepSeek helped pick the template (`llm_provider` is recorded).

### Storage

```bash
export STORE_BACKEND=local        # default; files under ./data (GEN3D_DATA_DIR)
export STORE_BACKEND=s3           # needs S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY, S3_SECRET_KEY (+ boto3)
```

## Draft-first flow

1. `POST /v1/generate {"tier": "draft", "prompt": "steel gear", "engine": "kcl"}` → job id.
2. Poll `GET /v1/jobs/{id}` (or stream `GET /v1/jobs/{id}/stream`, ends with `done`).
3. `POST /v1/jobs/{id}/accept-draft`.
4. `POST /v1/generate {"tier": "hd", "prompt": "steel gear", "engine": "kcl", "draft_job_id": "<id>"}`.

HD without an accepted, completed draft returns **409**
`{"detail": ..., "draft_job_id": ...}`.

## Cache behaviour

`Conditioning.cache_key()` is the SHA256 of the sorted-JSON conditioning
(prompt, image_key, style_tags, symmetry, poly_budget, seed, tier,
engine). Submitting identical conditioning returns a DONE job with
`cache_hit: true` and 0 GPU seconds — no GPU slot is taken and no
geometry is rebuilt.

## Run locally

```bash
cd android-3d
uvicorn app:app --host 0.0.0.0 --port 8000 --app-dir gen3d-cloud
# health:  curl localhost:8000/healthz
```

Docker (from the repo root, so `../backend` is available to COPY):

```bash
docker build -f gen3d-cloud/Dockerfile -t gen3d-cloud .
docker run -p 8000:8000 -e ZOO_API_TOKEN="$ZOO_API_TOKEN" gen3d-cloud
```

## Tests

```bash
python -m pytest gen3d-cloud/tests -q   # no network, no keys
```

## Honest limitations

- The fallback KCL interpreter supports only the subset in
  `kcl.KCL_SUBSET_SPEC` (rectangle/circle profile + extrude; holes are
  recorded, not cut; vase is stacked cylinders; gear teeth are counted,
  not cut). Anything richer needs the Zoo engine or a real worker.
- `geometry.py` records the per-tier marching-cubes resolution target
  (draft 128 / standard 320 / hd 512) but the meshes built here come
  from primitives / the KCL fallback — no marching-cubes run is faked.
- The diffusion path without `GEN3D_WORKER` simulates timing only and
  returns procedural geometry labelled `procedural`.
- File-analysis endpoint paths in `kittycad_client.py` follow the Zoo
  docs' `/file/<kind>` shape; re-verify against the live docs if Zoo
  renames them.
