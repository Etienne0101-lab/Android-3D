# Backend API

- `GET /health` — ok, llm_provider (`deepseek` | `nim` | `local`), deepseek_configured, nim_configured, worker
- `POST /v1/llm/enrich {"prompt"}` — DeepSeek/NIM enrichment only, no generation job
- `POST /v1/generate {"prompt","tier","input_kind"}` — runs the 6 stages, returns job + provenance + repair report
- `POST /v1/upload` (multipart file) — OBJ/FBX/GLB/STL/PLY/USD, 200 MB max
- `GET /v1/jobs/{id}` — status/progress/stage
- `GET /v1/jobs/{id}/events` — SSE progress
- `GET /v1/jobs/{id}/download.glb` — real GLB
- `GET /v1/jobs/{id}/ue-manifest` — UE manifest JSON
