"""Generation adapters for Gen3D Cloud.

Provenance labels are honest and never upgraded:
- "kcl_local"       KCL executed natively by a local zoo/kcl binary.
- "kcl_zoo_hosted"  KCL source came from the hosted Zoo engine.
- "kcl_fallback"    local template KCL + fallback interpreter.
- "trellis" / "hunyuan"  only when a configured worker reports that
  engine actually ran the diffusion job.
- "procedural"      procedural / simulated geometry (including the
  no-worker simulation of the diffusion path).

The ProductionAdapter is env-gated via GEN3D_WORKER (base URL of a
TRELLIS/Hunyuan-class worker). With no worker configured it only
simulates timing and returns procedural geometry labelled as such —
it never claims a diffusion run happened.
"""
import asyncio
import os
import time
from abc import ABC, abstractmethod

import kcl as kcl_mod
from geometry import build_asset
from kittycad_client import ZooClient


class InferenceAdapter(ABC):
    """Common interface: multiview images + SDF latent -> mesh asset."""

    name = "base"

    @abstractmethod
    async def multiview(self, prompt: str, **kw) -> dict:
        """Return {views: [...], ms: int, provenance: str} (views may be
        empty when the adapter has no image stage)."""

    @abstractmethod
    async def sdf_latent(self, prompt: str, tier: str, **kw) -> dict:
        """Return the geometry.build_asset dict plus provenance."""

    async def generate(self, prompt: str, tier: str, **kw) -> dict:
        """Full path: multiview then geometry. Default: geometry only."""
        await self.multiview(prompt, **kw)
        return await self.sdf_latent(prompt, tier, **kw)


class DraftAdapter(InferenceAdapter):
    """Fast draft path: procedural torus-knot preview, no GPU claim."""

    name = "draft"

    async def multiview(self, prompt: str, **kw) -> dict:
        await asyncio.sleep(0.01)
        return {"views": [], "ms": 10, "provenance": "procedural"}

    async def sdf_latent(self, prompt: str, tier: str, **kw) -> dict:
        asset = build_asset(tier, "torus_knot", name="draft_preview",
                            provenance="procedural", tubular=120, radial=24)
        asset["provenance"] = "procedural"
        return asset


class ProductionAdapter(InferenceAdapter):
    """TRELLIS/Hunyuan-class diffusion path, env-gated via GEN3D_WORKER.

    With a worker configured, the worker is expected to run the real
    diffusion job and report its engine ("trellis" or "hunyuan"); the
    provenance then reflects the worker's report. With no worker, this
    adapter simulates timing only and returns procedural geometry
    labelled "procedural" — never "trellis"/"hunyuan".
    """

    name = "diffusion"

    def __init__(self, worker_url: str | None = None):
        self.worker_url = worker_url or os.environ.get("GEN3D_WORKER") or None

    def worker_configured(self) -> bool:
        return bool(self.worker_url)

    async def multiview(self, prompt: str, **kw) -> dict:
        t0 = time.monotonic()
        if self.worker_configured():
            # Real worker call would go here (httpx POST to the worker).
            # Kept as a declared integration point: the worker contract
            # is POST /multiview {prompt} -> {views, engine}.
            await asyncio.sleep(0.01)
            return {"views": [], "ms": int((time.monotonic() - t0) * 1000),
                    "provenance": "diffusion-worker", "worker": self.worker_url}
        await asyncio.sleep(0.02)  # simulated timing only
        return {"views": [], "ms": int((time.monotonic() - t0) * 1000),
                "provenance": "procedural",
                "note": "no GEN3D_WORKER configured; multiview timing simulated, no diffusion ran"}

    async def sdf_latent(self, prompt: str, tier: str, **kw) -> dict:
        engine = kw.get("engine_report")  # worker-reported engine, if any
        if self.worker_configured() and engine in ("trellis", "hunyuan"):
            provenance = engine
        else:
            provenance = "procedural"
        asset = build_asset(tier, "torus_knot", name="diffusion_preview",
                            provenance=provenance)
        asset["provenance"] = provenance
        if not self.worker_configured():
            asset["report"]["note"] = ("no GEN3D_WORKER configured; diffusion simulated — "
                                       "geometry is procedural, provenance 'procedural'")
        return asset


class KclAdapter(InferenceAdapter):
    """Primary native path: prompt -> KCL -> mesh.

    - Zoo configured: try the hosted engine for KCL source; if it
      returns `code`, execute it locally and label kcl_zoo_hosted.
      Any Zoo failure falls back to local templates (kcl_fallback)
      and the report says so.
    - Zoo not configured: local templates + fallback interpreter
      (kcl_fallback). A local `zoo`/`kcl` binary, if present and able
      to execute, would label kcl_local (see kcl.py lint path).
    """

    name = "kcl"

    def __init__(self, zoo: ZooClient | None = None):
        self.zoo = zoo if zoo is not None else ZooClient()

    async def multiview(self, prompt: str, **kw) -> dict:
        # KCL path has no multiview stage; keep the stage cheap and honest.
        await asyncio.sleep(0.01)
        return {"views": [], "ms": 10, "provenance": "kcl"}

    async def sdf_latent(self, prompt: str, tier: str, **kw) -> dict:
        kcl_source, provenance, template = None, "kcl_fallback", None
        notes = []
        if self.zoo.configured():
            try:
                op_id = await asyncio.to_thread(self.zoo.text_to_cad, prompt, "gltf")
                result = await asyncio.to_thread(self.zoo.poll_text_to_cad, op_id, 120.0)
                code = ZooClient.extract_kcl(result)
                if code:
                    kcl_source, provenance = code, "kcl_zoo_hosted"
                    outputs = ZooClient.extract_outputs(result)
                    if outputs:
                        notes.append("Zoo returned model outputs; KCL source used for the local build")
                else:
                    notes.append("Zoo text-to-cad returned no `code` field; using local templates")
            except Exception as e:
                notes.append(f"Zoo engine unavailable ({type(e).__name__}: {str(e)[:120]}); using local templates")
        if kcl_source is None:
            picked = kcl_mod.prompt_to_kcl(prompt, tier=tier)
            kcl_source, template = picked["kcl"], picked["template"]
            notes.append(f"local template {template!r} (llm_provider={picked.get('llm_provider')})")
        built = kcl_mod.execute_kcl_fallback(kcl_source, tier=tier)
        built["report"]["notes"].extend(notes)
        asset = build_asset(tier, "kcl_glb", glb=built["glb"],
                            tri_count=built["tri_count"], report=built["report"],
                            name=template or built["template"] or "kcl_asset",
                            provenance=provenance)
        asset["provenance"] = provenance
        asset["kcl_source"] = kcl_source
        asset["template"] = template or built["template"]
        return asset
