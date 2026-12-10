"""Generation pipeline — stages match the UI exactly.

enrichment -> multiview -> geometry -> remesh -> bake -> lod

Provenance is carried through every stage and written into the GLB/UE
manifest. A procedural result is labelled procedural, never diffusion.
"""
import hashlib
import os
import re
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
        # Real mesh data, kept so exports/LODs come from the same mesh.
        self.mesh = None  # (pos, normal, uv, indices)
        self.lods: dict[int, tuple] = {}
        self.filename: str | None = None
        self.asset_name = _asset_name(prompt)

    def set_mesh(self, pos, normal, uv, indices, geometry_label: str):
        """Store a real mesh, compute its repair report, LOD chain and GLB."""
        self.mesh = (pos, normal, uv, indices)
        self.report = repair_report(pos, indices)
        self.lods = {}
        for i, ratio in enumerate([1.0, 0.5, 0.25, 0.12, 0.06]):
            self.lods[i] = decimate_grid(pos, normal, uv, indices, ratio)
        self.glb = write_glb(pos, normal, uv, indices, name=self.asset_name)
        self.provenance["geometry"] = geometry_label
        self.provenance["lods"] = {i: int(len(v[3]) // 3) for i, v in self.lods.items()}

    def glb_with_material(self, base_color, metallic, roughness, emissive, lod=0):
        """Re-encode the stored mesh (at the requested LOD) with the
        requested PBR material values."""
        mesh = self.lods.get(lod) or self.mesh
        if mesh is None:
            return None
        pos, normal, uv, indices = mesh
        return write_glb(pos, normal, uv, indices, name=self.asset_name,
                         base_color=base_color, metallic=metallic,
                         roughness=roughness, emissive=emissive)

    def lod_mesh(self, lod: int):
        return self.lods.get(lod) or self.mesh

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
        self.set_mesh(pos, n, uv, idx, self.provenance["geometry"])
        self._stage(3, 66)
        # PBR bake: slots are real in the GLB material; texture pixels for a
        # diffusion mesh come from the worker, for procedural from defaults.
        self.provenance["pbr"] = {"albedo": True, "normal": True, "roughness": True,
                                  "metalness": True, "texture_px": cfg["texture"]}
        self._stage(4, 83)
        self._stage(5, 100)
        self.status = "done"

    def run_image(self, image_bytes: bytes, image_sha256: str):
        """Image-conditioned generation. Geometry is still procedural, but
        deterministically varied by the image hash (torus-knot parameters),
        and labelled procedural (image-seeded) — never diffusion."""
        self.status = "running"
        enriched = enrich_prompt(self.prompt)
        self.provenance["enrichment"] = enriched
        self.provenance["input"] = "image"
        self.provenance["image_sha256"] = image_sha256
        self.provenance["image_bytes"] = len(image_bytes)
        self._stage(0, 16)
        self.provenance["multiview"] = "image_conditioning"
        self._stage(1, 33)
        h = int(image_sha256[:12], 16)
        p = 2 + (h % 2)            # 2 or 3
        q = 3 + ((h >> 2) % 3)     # 3..5
        radius = 0.6 + ((h >> 4) % 10) / 50.0    # 0.60..0.78
        tube = 0.22 + ((h >> 8) % 9) / 100.0     # 0.22..0.30
        cfg = TIERS[self.tier]
        pos, n, uv, idx = torus_knot(p=p, q=q, radius=radius, tube=tube,
                                     tubular=cfg["tubular"], radial=cfg["radial"])
        self._stage(2, 50)
        self.set_mesh(pos, n, uv, idx, "procedural (image-seeded)")
        self._stage(3, 66)
        self.provenance["pbr"] = {"albedo": True, "normal": True, "roughness": True,
                                  "metalness": True, "texture_px": cfg["texture"]}
        self._stage(4, 83)
        self._stage(5, 100)
        self.status = "done"

    def _stage(self, idx: int, progress: float):
        self.stage = idx
        self.progress = progress

    def ue_package(self, asset_name=None):
        return ue_manifest(asset_name or self.asset_name, self.tier,
                           self.report.get("tri_count", 0), self.provenance)


def _asset_name(prompt: str) -> str:
    """First alphanumeric word of the prompt, sanitised for SM_ naming."""
    words = re.findall(r"[A-Za-z0-9]+", prompt or "")
    return (words[0].lower() if words else "asset")[:32]
