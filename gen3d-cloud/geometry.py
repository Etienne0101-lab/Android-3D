"""CPU post pipeline for Gen3D Cloud.

Reuses backend/glb.py (write_glb, torus_knot, box_primitive,
decimate_grid, repair_report) and backend/ue.py (ue_manifest) — no
duplicated GLB writer here.

Honesty note: MARCHING_CUBES_RESOLUTION is the resolution the pipeline
*targets* per tier and is recorded in the report. The mesh actually
built in this service comes from primitives / an SDF-latent payload
supplied by an adapter (torus_knot / box / cylinder as applicable).
No marching-cubes run is faked: the report labels the mesh source.
"""
import sys
from pathlib import Path

import numpy as np

# Reuse backend modules (see backend_path.py for the layout note).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import backend_path  # noqa: F401
except Exception:
    pass
from glb import box_primitive, decimate_grid, repair_report, torus_knot, write_glb  # noqa: E402
from ue import manifest as ue_manifest_fn  # noqa: E402

MARCHING_CUBES_RESOLUTION = {"draft": 128, "standard": 320, "hd": 512}
LOD_RATIOS = [1.0, 0.5, 0.25, 0.125, 0.0625]
PBR_BAKE_SLOTS = ["base_color", "normal", "orm_packed", "emissive"]
TEXTURE_PACK_NOTES = {
    "astc": "ASTC 4x4 for mobile/Android targets; sRGB base color, linear ORM.",
    "bc": "BC7 base color + BC5 normal for desktop/UE targets.",
}


def _cylinder_mesh(radius_m: float, height_m: float, segments: int):
    from kcl import _cylinder_mesh as build_cylinder  # local import: kcl never imports geometry
    return build_cylinder(radius_m, height_m, segments)


def ue_manifest(asset_name: str, tier: str, tri_count: int, provenance: dict) -> dict:
    """Wrapper returning the UE manifest dict (backend/ue.py)."""
    return ue_manifest_fn(asset_name, tier, tri_count, provenance)


def build_asset(tier: str, mesh_kind: str, **kw) -> dict:
    """Build a GLB asset + LOD chain + UE manifest.

    mesh_kind: "box" | "torus_knot" | "cylinder" | "kcl_glb".
    For "kcl_glb" pass glb=bytes (already built by kcl.py); the post
    pipeline then only wraps it with report/manifest metadata.
    Returns {glb, tri_count, lod_tris, report, manifest}.
    """
    tier = tier if tier in MARCHING_CUBES_RESOLUTION else "standard"
    provenance = {"engine": kw.get("provenance", "procedural"),
                  "mesh_kind": mesh_kind,
                  "marching_cubes_resolution": MARCHING_CUBES_RESOLUTION[tier]}
    if mesh_kind == "kcl_glb" and kw.get("glb"):
        glb = kw["glb"]
        tri_count = int(kw.get("tri_count", 0))
        report = dict(kw.get("report", {}))
        report.update({
            "marching_cubes_resolution": MARCHING_CUBES_RESOLUTION[tier],
            "mesh_source": "kcl_fallback_parser",
            "lod_chain": "not recomputed for prebuilt KCL GLB; LODs derive from the source mesh on re-export",
            "pbr_bake_slots": PBR_BAKE_SLOTS,
            "texture_pack": TEXTURE_PACK_NOTES,
        })
        return {
            "glb": glb, "tri_count": tri_count, "lod_tris": [tri_count],
            "report": report,
            "manifest": ue_manifest(kw.get("name", "kcl_asset"), tier, tri_count, provenance),
        }
    if mesh_kind == "torus_knot":
        pos, nor, uv, idx = torus_knot(
            tubular=int(kw.get("tubular", 220)), radial=int(kw.get("radial", 44)))
    elif mesh_kind == "cylinder":
        pos, nor, uv, idx = _cylinder_mesh(
            float(kw.get("radius", 0.05)), float(kw.get("height", 0.1)),
            int(kw.get("segments", 64)))
    else:  # "box" and anything unknown -> box primitive
        size = float(kw.get("size", 1.0))
        pos, nor, uv, idx = box_primitive(size=size)
        mesh_kind = "box"
    rep = repair_report(pos, idx)
    lod_tris = []
    for ratio in LOD_RATIOS:
        _, _, _, lidx = decimate_grid(pos, nor, uv, idx, target_ratio=ratio)
        lod_tris.append(int(len(lidx) // 3))
    glb = write_glb(pos, nor, uv, idx, name=kw.get("name", "asset"))
    report = {
        **rep,
        "mesh_source": f"primitive:{mesh_kind}",
        "marching_cubes_resolution": MARCHING_CUBES_RESOLUTION[tier],
        "marching_cubes_note": "Resolution is the pipeline target for SDF-latent/diffusion meshes; "
                               "this mesh was built from a primitive, not by a marching-cubes run.",
        "lod_tris": lod_tris,
        "pbr_bake_slots": PBR_BAKE_SLOTS,
        "texture_pack": TEXTURE_PACK_NOTES,
    }
    return {
        "glb": glb,
        "tri_count": int(rep["tri_count"]),
        "lod_tris": lod_tris,
        "report": report,
        "manifest": ue_manifest(kw.get("name", "asset"), tier, int(rep["tri_count"]), provenance),
    }
