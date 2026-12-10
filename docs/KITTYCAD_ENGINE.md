# KittyCAD-native engine — Gen3D Studio v1.2.0

How the KittyCAD / Zoo engine fits into Gen3D Studio, what is hosted vs
local, and what the local KCL fallback can and cannot do.

> **Status note (2026-12-09):** `gen3d-cloud/` (sibling-owned: `kcl.py`,
> `kittycad_client.py`, templates, cloud API) was **absent when this work
> started and landed while it was being verified** — this document was
> corrected against the real files once they appeared
> (`gen3d-cloud/kcl.py`, `gen3d-cloud/kittycad_client.py`,
> `gen3d-cloud/kcl_templates/templates/` — 8 templates, verified by
> `backend/tests/test_kcl.py`). The template catalogue and KCL subset
> below are the real sibling implementation, not the brief's sketch.
> `ZooClient.configured()` in the sibling client is an **instance**
> method — call `ZooClient().configured()`, not `ZooClient.configured()`.

## Repo map (upstream KittyCAD / Zoo)

| Repo | What it is |
|---|---|
| `KittyCAD/modeling-app` | The Zoo Modeling App — desktop CAD app built on KCL (the KittyCAD Language). KCL is the source of truth for a model: code in, geometry out. |
| `KittyCAD/kittycad.rs` | Official Rust SDK for the Zoo API (`kittycad` crate on crates.io / docs.rs). Generated from the Zoo OpenAPI spec; `client.ml()`, `client.file()`, `client.modeling()`, `client.executor()`, `client.unit()`. |
| `KittyCAD/kittycad.py` | Official Python SDK (`kittycad` on PyPI). Same API surface as the Rust SDK, for Python clients. |
| `KittyCAD/kittycad.ts` | Official TypeScript SDK for the Zoo API. |
| `KittyCAD/kittycad.go` | Official Go SDK for the Zoo API. |
| `KittyCAD/mcp` (`zoo-mcp`) | MCP server (`zoo_mcp` on PyPI, `uvx zoo-mcp` / `python -m zoo_mcp`). **42 tools** (zoo-mcp 0.33.0), including `execute_kcl`, `exec_kcl_project`, `evaluate_kcl`, `mock_execute_kcl`, `lint_and_fix_kcl`, `format_kcl`, `convert_cad_file`, mass / volume / surface-area / centre-of-mass / bounding-box, `snapshot`, modelling sessions (`start_modeling_session`, `get_modeling_sessions`, `stop_modeling_session`), `import_cad_file`, KCL docs/sample lookup, org datasets. Stdio by default; optional Streamable HTTP on `127.0.0.1:8000`. Auth: `ZOO_API_TOKEN` (also accepts `KITTYCAD_API_TOKEN` / `ZOO_TOKEN`) or a one-time `zoo-mcp auth login`. |
| `KittyCAD/viewer` | Zoo's CAD viewer components (used to render models / snapshots in the browser). |
| `kcl-lib` crates | The KCL language implementation as Rust crates (parser, executor, stdlib) — what makes KCL runnable outside the hosted engine. The `zoo` CLI / `kcl` Python bindings build on these. |
| `kittycad-modeling-cmds` | The modeling-command definitions shared by the engine and the app (the operations KCL compiles down to). |

Upstream docs: https://zoo.dev/docs — API base is `https://api.zoo.dev`.
SDKs are MIT-licensed. The Zoo CLI (`zoo`, Homebrew tap `kittycad/kittycad`)
mirrors the API: `zoo file convert`, `zoo kcl export`, `zoo ml kcl copilot`.

## Zoo hosted API table

Base URL `https://api.zoo.dev`, Bearer token `ZOO_API_TOKEN`. All of these
are **hosted** — they need network + a token + (for most) a paid/credit
allowance. None of them runs inside `docker compose` on your machine.

| Endpoint | Method | What it does |
|---|---|---|
| `/ai/text-to-cad/{output_format}` | POST | Generate a CAD model from a text prompt. Async: returns an operation `id`; poll `/async/operations/{id}`. Query `kcl=true` asks for the KCL source as well. **Source of truth is a STEP file** — you always get STEP contents when you list generated models, plus the requested format. If the prompt hits the cache it returns immediately. |
| `/user/text-to-cad/{id}` | GET | Get one generated text-to-CAD model (STEP + requested format + KCL if requested). |
| `/async/operations/{id}` | GET | Poll status of any async operation (`Completed` / `Failed` / in progress). |
| `/ml/kcl/completions` | POST | Generate KCL code completions (beta). Prompt + context in, KCL out. |
| `/file/conversion/{src_format}/{output_format}` | POST | Convert an uploaded CAD file between formats (STEP, STL, glTF, OBJ, FBX, PLY, …). Converted files come back base64-encoded; over ~25 MB it runs async — poll `get_async_operation`. Billed per use. |
| File analysis (`/file/mass`, `/file/volume`, `/file/density`, `/file/surface-area`, `/file/center-of-mass`, `/file/bounding-box`) | POST | Compute mass, volume, density, surface area, centre of mass, bounding box for an uploaded file. |
| `/ml/text-to-cad/multi-file/iteration` | POST | Iterate on a CAD model with a prompt (the newer replacement for the older iteration endpoint). Async, poll `/async/operations/{id}`. |
| `/ws/ml/copilot` | WebSocket | Zookeeper copilot session (interactive KCL generation / iteration). |

In this repo the hosted surface is wrapped by `gen3d-cloud/kittycad_client.py`
(`ZooClient`: `configured()`, `text_to_cad(prompt, output_format)`,
`get_text_to_cad(id)`, `poll_text_to_cad(id, timeout_s)`, `kcl_completions`,
`file_conversion`, `get_async_operation`) and re-exported thinly by
`backend/kittycad_client.py` (stub `ZooClient` with `configured() == False`
while `gen3d-cloud/` is absent).

## Execution paths (in order)

The engine tries paths in this order and labels provenance honestly at each
step. A fallback mesh is **never** presented as a hosted / diffusion result.

| # | Path | What runs | Provenance label |
|---|---|---|---|
| 1 | `kcl_local` | KCL executed locally via the Zoo CLI (`zoo kcl export`) or kcl-lib / `kcl` Python bindings. Needs the CLI or bindings installed; no token, no network. | `kcl_local` |
| 2 | `kcl_zoo_hosted` | KCL executed / generated by the Zoo hosted API (`text_to_cad` with `kcl=true`, `kcl_completions`, `execute_kcl` via zoo-mcp). Needs `ZOO_API_TOKEN`. | `kcl_zoo_hosted` |
| 3 | `kcl_fallback` | The local fallback interpreter in `gen3d-cloud/kcl.py` (`execute_kcl_fallback`): parses the small KCL subset below and builds a mesh with the backend GLB writer. No token, no GPU, always available once `gen3d-cloud/` lands. | `kcl_fallback` |
| 4 | `diffusion` | TRELLIS / Hunyuan3D-class self-hosted worker (`GEN3D_WORKER=trellis|hunyuan`, `--profile gpu`). Needs a GPU worker. | `trellis_worker` / `hunyuan_worker` (or `procedural_fallback` + `worker_error` if the worker is unreachable) |
| 5 | `procedural` | Parametric procedural mesh (torus knot / primitives) in `backend/glb.py`. Always available, no key, no GPU. This is the default `engine` for `POST /v1/generate`. | `procedural` |

Backend wiring (`backend/app.py` v1.2.0): `POST /v1/generate` accepts
`engine: "kcl" | "diffusion" | "procedural"` (default `"procedural"`, so
existing callers are unchanged) and optional `draft_job_id`. With
`engine="kcl"` it calls `prompt_to_kcl(prompt, tier)` then
`execute_kcl_fallback(kcl, tier)`, sets `provenance.engine = "kcl"`,
`provenance.kcl_template`, `provenance.kcl_provenance`, returns the KCL
source as `kcl` in the response, and serves it again at
`GET /v1/kcl/{job_id}`. Without `gen3d-cloud/` the KCL path returns
HTTP 503 (`gen3d-cloud not available`) instead of silently falling back —
a caller that asked for KCL should know it did not get KCL.

Provenance values seen in the wild: `procedural`, `kcl_fallback`,
`kcl_local`, `kcl_zoo_hosted`, `trellis_worker`, `hunyuan_worker`,
`procedural_fallback`. The LLM enrichment source (`deepseek` / `nim` /
`local`) is recorded separately under `provenance.enrichment`.

## KCL subset spec (what the fallback parser supports)

This is the exact subset `gen3d-cloud/kcl.py` documents in
`KCL_SUBSET_SPEC` and implements in `_parse_kcl` / `execute_kcl_fallback`
— verified against the real file. Anything outside it must go through
`kcl_local` or `kcl_zoo_hosted`, not the fallback.

- **Header:** `// template: <name>` and `// params: k=v, ...` comments.
  `// params:` also supplies the template defaults for `render_template`.
- **Settings:** `@settings(defaultLengthUnit = mm)` (mm assumed; other
  units rejected).
- **Sketch plane:** `startSketchOn('XY' | 'XZ' | 'YZ')`. Only one sketch
  per source is supported; XY is the normal case.
- **Rectangle profile:** `startProfileAt([x, y])` followed by `line([dx, dy])`
  calls forming a closed rectangle, then `close()`. Width/height are the
  absolute extents of the line chain.
- **Circle profile:** `circle({ center: [x, y], radius: r })` (also as a
  sketch call `|> circle({...})`). Builds a real cylinder.
- **Holes:** `hole(circle({ center: [...], radius: r }))` — **recorded in
  the report (`holes_recorded_not_cut`) but NOT cut geometrically by the
  fallback.** A template that needs a real hole must run on `kcl_local` /
  `kcl_zoo_hosted`.
- **Extrusion:** `extrude(length = N)` in mm; N becomes the mesh depth.
- **Template specials (read from the `// template:` header):**
  `gear_blank` → cylinder + `teeth` count recorded in the report (tooth
  cutting is not in the fallback); `vase_lathe` → stacked-cylinder
  approximation (base/body/neck radii 0.9r / 1.0r / 0.55r, heights
  0.15h / 0.6h / 0.25h).
- **Units:** millimetres in, metres out (GLB positions divided by 1000).
- **Cylinder tessellation by tier:** draft 32, standard 64, hd 96 segments.
- **Subtract / union and the rest:** `subtract`, `union`, `fillet`,
  `chamfer`, `arc`, `shell`, `revolve`, `loft`, patterns, variables and
  imports are in the lint allowed-call list, but the fallback parser
  **ignores geometry it cannot build and notes that in the report**.
  If no profile parses at all, a 1 m box primitive is built and the
  report says so.
- **Lint:** `lint_kcl(source) -> list[str]` returns `[]` for clean source
  (tries the `zoo`/`kcl` binary linter first if one is installed, else
  the Python subset check: balanced brackets, no forbidden tokens
  like `import`/`fetch`/`exec`, calls inside the allowed list, a sketch
  and an `extrude()` present). Every template in the catalogue must lint
  clean (enforced by `backend/tests/test_kcl.py`).

## Template catalogue (8 templates)

Verified against `gen3d-cloud/kcl_templates/templates/` (8 `.kcl` files,
each with a `// template:` header and `// params:` defaults).
`backend/tests/test_kcl.py` enforces at least 8 files, each linting clean,
and that the fallback produces a valid GLB.

| Template | Params (defaults) | What it makes |
|---|---|---|
| `arch` | `width=120, height=80, thickness=12` | Rectangular archway blank (rectangle profile, extruded). The opening is cut by a later stage; the fallback builds the blank. |
| `bracket` | `width=60, height=40, thickness=8, hole_radius=4, hole_x=30, hole_y=20` | Flat mounting bracket plate with a mounting hole (hole recorded, not cut, in the fallback). Also the default template when no keyword matches. |
| `crate` | `width=200, height=150, thickness=10` | Storage crate blank (rectangle profile, extruded). |
| `drone_body` | `width=180, height=120, thickness=14, hole_radius=8, hole_x=90, hole_y=60` | Drone body plate with a centre mounting hole (recorded, not cut). |
| `gear_blank` | `radius=30, thickness=10, teeth=12, bore_radius=6` | Gear blank: cylinder with centre bore; `teeth` recorded in the report, tooth cutting is a later (non-fallback) stage. |
| `plate_with_holes` | `width=100, height=60, thickness=6, hole_radius=5, hole_x=25, hole_y=15` | Rectangular plate with a through-hole (recorded, not cut). |
| `sword_blade` | `width=40, height=300, thickness=5` | Long flat blade blank (rectangle profile, extruded thin). |
| `vase_lathe` | `radius=25, height=80, wall=4` | Vase approximated by the fallback as stacked cylinders (base/body/neck); a real lathe/revolve is outside the fallback subset. |

`prompt_to_kcl(prompt, tier) -> {kcl, template, provenance, llm_provider, tier}`
picks a template from the prompt by keyword (bracket/mount, plate/panel,
gear/cog, vase/pot, sword/blade, arch/doorway, crate/box, drone/quadcopter;
default `bracket`), optionally re-picks from DeepSeek-first enrichment
tags, scales the template's main dimension if the prompt mentions a size
in mm, and renders it with `render_template(name, params)`. `provenance`
is the string `"kcl_fallback"` (not a dict). `list_templates()` lists the
catalogue; `render_template(name, params) -> str` returns KCL source for
one template (unknown template → `ValueError`).

## Self-hosting guide

Everything is in `deploy/` — see `deploy/README.md` for the full guide.

```bash
./deploy/install.sh          # CPU-only stack; creates deploy/.env if missing, waits for /healthz + /health
docker compose -f deploy/docker-compose.yml up -d                    # same, without the script
docker compose -f deploy/docker-compose.yml --profile gpu up -d     # + diffusion GPU worker
docker compose -f deploy/docker-compose.yml --profile mcp up -d     # + Zoo MCP server
```

Services / ports: cloud API `:8080` (`GET /healthz`), backend `:8000`
(`GET /health`), Redis `:6379`, MinIO `:9000` (S3) / `:9001` (console,
bucket `gen3d-assets` created by `minio-init`), kcl-worker (same image as
api; placeholder loop until `gen3d-cloud/kcl_worker.py` lands), gpu-worker
(profile `gpu`, `python -m diffusion_worker`, NVIDIA GPU reserved),
zoo-mcp (profile `mcp`, `pip install zoo_mcp && python -m zoo_mcp`).
Named volumes: `redis-data`, `minio-data`, `gen3d-data`.

## Token setup

| Token | Where to get it | Where it goes | What breaks without it |
|---|---|---|---|
| Zoo token | https://zoo.dev — account → API tokens | `ZOO_API_TOKEN` in `deploy/.env` (also repo secret if CI needs it) | Hosted text-to-cad, KCL completions, zoo-mcp — engine falls back to local KCL / procedural |
| DeepSeek secret | https://platform.deepseek.com/api_keys | `DEEPSEEK_API_KEY` in `deploy/.env`; GitHub repo secret titled `deepseek` for CI | Prompt enrichment falls back to NIM, then local |
| NIM key (fallback) | https://build.nvidia.com/settings | `NVIDIA_API_KEY` in `deploy/.env`; GitHub repo secret `NVIDIANIM` for CI | NIM enrichment unavailable; local enrichment still works |

No key value is ever committed. The Android app never holds a key and
never calls Zoo or NVIDIA directly — everything goes through the backend /
cloud API. Rotate a leaked DeepSeek key at platform.deepseek.com, a NIM
key at build.nvidia.com, a Zoo token in your Zoo account settings.

**NIM fallback note:** the hosted Edify 3D NIM preview was discontinued
2025-06-06. NIM in this project is LLM prompt enrichment (and optionally
image models) only — never text-to-3D. True diffusion-to-3D runs in the
optional self-hosted GPU worker.

## LIMITATIONS

- **The Zoo engine is hosted, not self-hosted.** Text-to-cad, KCL
  completions, hosted KCL execution and file conversion run on Zoo's
  infrastructure at `api.zoo.dev`. Self-hosting covers the API wrapper,
  the queue, the store and the fallback interpreter — not the Zoo engine
  itself. Without a token and network, hosted paths are unavailable.
- **KCL execution locally requires the Zoo CLI or kcl-lib.** The fallback
  interpreter is a small subset (rectangle/circle, extrude, hole,
  subtract/union stubs) — it is not a KCL engine. Full KCL needs
  `zoo kcl export` / the `kcl` Python bindings / kcl-lib installed.
- **Text-to-cad returns KCL code, not always a file — outputs may be
  absent.** The async operation can complete with a STEP file but no
  requested format, or with KCL only when `kcl=true` was asked; a cache
  hit returns immediately while a miss waits on polling. Callers must
  handle a completed operation with missing outputs instead of assuming
  a file is present. The backend KCL path returns 502 if the fallback
  produces no/invalid GLB, and 503 if `gen3d-cloud/` is absent.
- **Diffusion still needs a GPU worker.** TRELLIS / Hunyuan3D-class
  generation does not run on CPU in this stack. Without `--profile gpu`
  and a real NVIDIA GPU, HD/diffusion tiers fall back to procedural /
  KCL geometry and provenance says so.
- **Fallback booleans and holes are not real geometry.** `subtract` /
  `union` are ignored by the fallback parser (noted in the report), and
  `hole()` is recorded but **not cut** — `holes_recorded_not_cut` in the
  report. A template needing a real boolean or a real hole must run on
  `kcl_local` / `kcl_zoo_hosted`.
- **Template catalogue verified, not assumed.** The 8-template table
  above was corrected against the real `gen3d-cloud/kcl_templates/`
  files on 2026-12-09 after the sibling landed mid-build; the brief's
  sketch (`gen3d-cloud/kcl/templates/`, box/cylinder/sphere/…) did not
  match the real layout.
