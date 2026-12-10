# Optional self-hosted 3D workers

There is no live hosted text-to-3D NIM. For true diffusion-to-3D, run one
of these on your own GPU and point the backend at it:

- `GEN3D_WORKER=trellis`, `GEN3D_WORKER_URL=http://localhost:8001`
  — TRELLIS-class image-to-3D (see TRELLIS project docs; needs CUDA GPU).
- `GEN3D_WORKER=hunyuan`, same URL contract
  — Hunyuan3D-class (see Hunyuan3D project docs; needs CUDA GPU).

Worker contract: `POST /generate {"prompt","tier"} -> 200` with a mesh
the backend can convert to GLB, or an error — the backend then falls back
to procedural generation and labels provenance accordingly. Never present
a fallback mesh as worker output.
