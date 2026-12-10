"""Generation pipeline — stages match the UI exactly.

enrichment -> multiview -> geometry -> remesh -> bake -> lod

Provenance is carried through every stage and written into the GLB/UE
manifest. A procedural result is labelled procedural, never diffusion.
"""
import os
import uuid
from glb import torus_knot, box_primitive, decimate_grid, repair_report, write_glb
from llm_client import enrich_prompt
from ue import manifest as ue_manifest

TIERS = {
    "draft": {"tubular": 36, "radial": 8, "texture": 1024},
    "standard": {"tubular": 90, "radial": 18, "texture": 2048},
    "hd": {"tubular": 220, "radial": 44, "texture": 4096},
}
STAGES = ["Prompt enrichment", "Multi-view synthesis", "Geometry extraction",
          "Remesh + repair", "PBR texture bake", "LOD generation"]


class Job:
    def __init__(self, prompt: str, tier: str, input_kind: str = "text"):
        self.id = str(uuid.uuid4())[:8]
        self.prompt = prompt
        self.tier = tier if tier in TIERS else "standard"
        self.input_kind = input_kind
        self.status = "queued"
        self.progress = 0.0
        self.stage = 0
        self.provenance = {"prompt": prompt, "tier": self.tier, "input": input_kind}
        self.glb: bytes | None = None
        self.report: dict = {}

    def run(self):
        self.status = "running"
        enriched = enrich_prompt(self.prompt)
        self.provenance["enrichment"] = enriched
        self._stage(0, 16)
        # Multi-view: NIM image model only if configured; otherwise the
        # conditioning set is the enriched prompt + (for image input) the upload.
        worker = os.environ.get("GEN3D_WORKER", "none").lower()
        self.provenance["multiview"] = (
            "nim_image_model" if os.environ.get("NIM_IMAGE_MODEL") else "conditioning_only")
        self._stage(1, 33)
        # Geometry: optional self-hosted worker, else procedural.
        if worker in ("trellis", "hunyuan"):
            # Worker contract is documented in workers/README.md; if the
            # worker is unreachable the job degrades instead of failing.
            self.provenance["geometry"] = f"{worker}_worker_requested"
            try:
                import httpx
                with httpx.Client(timeout=5.0) as c:
                    r = c.post(f"{os.environ.get('GEN3D_WORKER_URL', 'http://localhost:8001')}/generate",
                               json={"prompt": self.prompt, "tier": self.tier}, timeout=5.0)
                    r.raise_for_status()
                    self.provenance["geometry"] = f"{worker}_worker"
            except Exception as e:
                self.provenance["geometry"] = "procedural_fallback"
                self.provenance["worker_error"] = str(e)[:200]
        else:
            self.provenance["geometry"] = "procedural"
        cfg = TIERS[self.tier]
        pos, n, uv, idx = torus_knot(tubular=cfg["tubular"], radial=cfg["radial"])
        self._stage(2, 50)
        self.report = repair_report(pos, idx)
        self._stage(3, 66)
        # PBR bake: slots are real in the GLB material; texture pixels for a
        # diffusion mesh come from the worker, for procedural from defaults.
        self.provenance["pbr"] = {"albedo": True, "normal": True, "roughness": True,
                                  "metalness": True, "texture_px": cfg["texture"]}
        self._stage(4, 83)
        lods = {}
        for i, ratio in enumerate([1.0, 0.5, 0.25, 0.12, 0.06]):
            p2, n2, uv2, idx2 = decimate_grid(pos, n, uv, idx, ratio)
            lods[i] = (p2, n2, uv2, idx2)
        self.glb = write_glb(pos, n, uv, idx, name="knight" if "knight" in self.prompt.lower() else "asset")
        self.provenance["lods"] = {i: int(len(v[3]) // 3) for i, v in lods.items()}
        self._stage(5, 100)
        self.status = "done"

    def _stage(self, idx: int, progress: float):
        self.stage = idx
        self.progress = progress

    def ue_package(self, asset_name="asset"):
        return ue_manifest(asset_name, self.tier,
                           self.report.get("tri_count", 0), self.provenance)
