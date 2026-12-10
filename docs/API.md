# Backend API — v2.1.0 (backend version 1.3.0)

- `GET /health` — ok, llm_provider (`deepseek` | `nim` | `local`), deepseek_configured, nim_configured, worker
- `POST /v1/llm/enrich {"prompt"}` — DeepSeek/NIM enrichment only, no generation job
- `POST /v1/generate {"prompt","tier","input_kind","engine","draft_job_id"}` — runs the 6 stages, returns job + provenance + repair report. `engine: "kcl"` runs the KCL path.
- `POST /v1/generate-image` (multipart: `image` file + `prompt` + `tier` form fields) — image-conditioned generation. The image SHA-256 and byte size are stored in provenance; geometry is procedural, deterministically varied by the image hash, labelled `procedural (image-seeded)`. Images: png/jpg/webp/gif/bmp, 50 MB max. Example:
  ```bash
  curl -F image=@photo.png -F prompt="red chair" -F tier=draft http://localhost:8000/v1/generate-image
  ```
- `POST /v1/upload` (multipart `file`) — GLB/GLTF/OBJ/STL/PLY are actually parsed (trimesh; GLB magic validated) and the converted GLB is stored on the job with the real tri count in provenance and the repair report. 200 MB max. FBX/USD are rejected with HTTP 400 (no FBX/USD importer on this backend) instead of returning a procedural substitute. Unsupported types: 400; oversize: 413.
- `GET /v1/jobs` — list all jobs (id, prompt, tier, status, tri_count, provenance), in creation order
- `GET /v1/jobs/{id}` — status/progress/stage
- `DELETE /v1/jobs/{id}` — removes the job; 404 if missing
- `GET /v1/jobs/{id}/events` — SSE progress (replays the stage list for a finished job)
- `GET /v1/jobs/{id}/download.glb` — the job's stored GLB (LOD0, default material)
- `GET /v1/jobs/{id}/export?format=glb|obj|stl|fbx|usd&lod=0..4&metallic=0..1&roughness=0..1&emissive=0..2&color=#RRGGBB` — real export of the job's stored mesh at the requested LOD with the requested material. GLB re-encodes the PBR material; OBJ is text; STL is binary; FBX is ASCII FBX 7.7 (vertices/polygons/normals/UVs/material); USD is ASCII USDA served as `.usda`. Filenames are `SM_<asset>.<ext>`. Unknown format: 400; LOD out of range: 422. Example:
  ```bash
  curl "http://localhost:8000/v1/jobs/<id>/export?format=fbx&lod=2&metallic=0.1&color=%23ff0000" -o SM_asset.fbx
  ```
- `GET /v1/jobs/{id}/ue-manifest` — UE manifest JSON (real tri count, LOD chain, provenance)
- `GET /v1/kcl/{job_id}` — KCL source for a KCL-engine job
