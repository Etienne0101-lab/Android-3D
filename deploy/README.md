# Gen3D Cloud deploy

Self-hosted deploy stack for the Gen3D Studio backend + the KittyCAD-native
Gen3D Cloud service (`gen3d-cloud/`). See `docs/KITTYCAD_ENGINE.md` for the
engine itself; this page is only about running it.

## What install.sh does

`./deploy/install.sh` (from the repo root) is idempotent and safe to re-run:

1. Checks `docker` and `docker compose` (V2 plugin) are available.
2. Creates `deploy/.env` from `deploy/.env.example` **if missing** — it never
   overwrites an existing `.env`, so your keys survive re-runs.
3. Pulls images (`pull --ignore-pull-failures`) and runs
   `docker compose -f deploy/docker-compose.yml up -d --build`.
4. Waits up to 120 s for `GET http://localhost:8080/healthz` (cloud API)
   and `GET http://localhost:8000/health` (backend).
5. Prints the service URLs and next steps. If a health check times out it
   exits non-zero and tells you how to read the logs.

After the first run, set `DEEPSEEK_API_KEY` and (optionally) `ZOO_API_TOKEN`
in `deploy/.env` and re-run the script — the stack restarts with the new
values.

## Compose profiles

| Command | What starts |
|---|---|
| `docker compose -f deploy/docker-compose.yml up -d` | CPU-only stack: api, backend, redis, minio, minio-init, kcl-worker |
| `... up -d --profile gpu` | + `gpu-worker` (diffusion worker, needs NVIDIA GPU + nvidia runtime) |
| `... up -d --profile mcp` | + `zoo-mcp` (Zoo MCP server, needs `ZOO_API_TOKEN`) |
| `... --profile gpu --profile mcp up -d` | both |

Plain `up` deliberately works with **no GPU and no Zoo token**: the GPU and
MCP services are profile-gated, and the engine degrades to the local KCL
fallback interpreter / procedural mesh when the hosted paths are unavailable.
`./deploy/install.sh` only ever starts the plain stack.

## Services

| Service | Image / build | Port | Healthcheck |
|---|---|---|---|
| `api` | build repo root, `gen3d-cloud/Dockerfile` | 8080 → container 8000 | `GET /healthz` (container :8000) |
| `backend` | build `../backend` (FastAPI) | 8000 | `GET /health` |
| `redis` | `redis:7-alpine` | 6379 | `redis-cli ping` |
| `minio` | `minio/minio` | 9000 (S3), 9001 (console) | `GET /minio/health/live` |
| `minio-init` | `minio/mc` (one-shot) | — | — (exits after creating the bucket) |
| `kcl-worker` | same image as `api` | — | liveness-only (`kill -0 1`) — placeholder until `gen3d-cloud/kcl_worker.py` lands, then run `python -m kcl_worker` |
| `gpu-worker` | same image as `api`, profile `gpu` | — | liveness-only; runs `python -m diffusion_worker`, GPU reserved via `deploy.resources` |
| `zoo-mcp` | `python:3.12-slim`, profile `mcp` | — | liveness-only (stdio MCP server, no HTTP endpoint); runs `pip install zoo_mcp && python -m zoo_mcp` |

Named volumes: `redis-data`, `minio-data`, `gen3d-data` (shared asset data
for api / backend / workers). All long-running services use
`restart: unless-stopped`; `minio-init` uses `restart: "no"`. `backend`
waits for `redis` and `api` healthy; `api` waits for `redis` and `minio`
healthy; `kcl-worker` waits for `api` healthy.

## Environment

All variables live in `deploy/.env` (see `deploy/.env.example` — every value
empty/placeholder, with comments; no real keys are committed).

| Variable | Meaning |
|---|---|
| `DEEPSEEK_API_KEY` | DeepSeek LLM key (primary prompt enrichment) |
| `ZOO_API_TOKEN` | Zoo / KittyCAD API token (hosted text-to-cad, KCL completions); also gates `zoo-mcp` |
| `NVIDIA_API_KEY` | NVIDIA NIM key (fallback LLM enrichment only) |
| `LLM_PROVIDER` | `deepseek` \| `nim` \| `local` \| empty (auto-detect, DeepSeek first) |
| `GEN3D_WORKER` | `trellis` \| `hunyuan` \| `none` (default `none`) |
| `GEN3D_WORKER_URL` | Diffusion worker URL (default `http://gpu-worker:8001` in compose) |
| `STORE_BACKEND` | `s3` (default, MinIO) \| `local` |
| `S3_ENDPOINT` | S3 endpoint (default `http://minio:9000` in compose) |
| `S3_BUCKET` | Asset bucket (default `gen3d-assets`) |
| `S3_ACCESS_KEY` / `S3_SECRET_KEY` | S3 credentials (MinIO uses the `MINIO_ROOT_*` values) |
| `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` | MinIO root credentials — **change before any non-local deploy** |
| `REDIS_URL` | Redis URL (default `redis://redis:6379/0`) |

## How the MinIO / S3 store works

- `minio` is a local S3-compatible store. `minio-init` (one-shot, runs
  after MinIO is healthy) creates the bucket named by `S3_BUCKET`
  (`gen3d-assets` by default) with `mc mb --ignore-existing`, so re-runs
  are safe.
- `STORE_BACKEND=s3` (default) makes the cloud API store generated assets
  (GLB, KCL) in that bucket at `S3_ENDPOINT`. `STORE_BACKEND=local` writes
  under the shared `gen3d-data` volume instead.
- Browse / manage objects at the MinIO console, http://localhost:9001,
  logging in with `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD`.
- Data persists in the named `minio-data` volume across restarts;
  `docker compose down -v` deletes it.

## Troubleshooting

- **No GPU**: normal — plain `up` never starts `gpu-worker`. Diffusion
  tiers fall back to procedural / KCL geometry and say so in provenance.
  Only use `--profile gpu` on a host with an NVIDIA GPU and the nvidia
  container runtime; without it the gpu-worker fails to start.
- **No Zoo token**: normal — leave `ZOO_API_TOKEN` empty. Hosted
  text-to-cad / KCL completions are unavailable; the engine uses the local
  KCL fallback interpreter. Do not start `--profile mcp` without a token.
- **Port in use** (8080 / 8000 / 6379 / 9000 / 9001): stop whatever holds the
  port, or edit the left-hand side of the `ports:` mapping in
  `docker-compose.yml` (e.g. `"8081:8080"`). Then re-run install.sh.
- **api build fails**: the `api` image builds from the **repo root**
  with `gen3d-cloud/Dockerfile` (that Dockerfile `COPY`s `gen3d-cloud/`
  and `backend/*.py`, so the build context must be the repo root, not
  `gen3d-cloud/` itself), and the app listens on container port 8000
  (host `:8080` maps to it). If `gen3d-cloud/` or its `Dockerfile` is
  missing, the build cannot succeed — the backend, redis and minio can
  still be started on their own, but the cloud API and kcl-worker need
  the sibling's files first.
- **gpu-worker crash-loops**: `--profile gpu` runs
  `python -m diffusion_worker`, which `gen3d-cloud/` does not provide yet
  (verified 2026-12-09). Until that module lands, do not start the gpu
  profile; diffusion tiers fall back to procedural / KCL geometry.
- **Health check timeouts**: `docker compose -f deploy/docker-compose.yml ps`
  then `docker compose -f deploy/docker-compose.yml logs api` (or `backend` /
  `minio`). The most common cause is a first-pull of large images; re-run
  install.sh once the pull has finished.
- **`.env` was edited but nothing changed**: re-run `./deploy/install.sh`
  (or `docker compose -f deploy/docker-compose.yml up -d`) to recreate the
  containers with the new values.
