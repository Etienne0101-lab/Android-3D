"""Unreal Engine export profile — UE5 GameReady defaults.

Multi-genre: nothing here is genre-specific. Genre lives in the prompt/tags,
never in the export math.
"""
UE_SCALE_CM = 100.0  # 1 glTF unit (metre) -> 100 cm in UE
LOD_DISTANCES = {0: 0, 1: 1500, 2: 3000, 3: 6000, 4: 12000}  # cm, screen-size proxy
TRI_BUDGETS = {"draft": 8000, "standard": 180000, "hd": 1200000}
TEXTURE_SIZES = {"draft": 1024, "standard": 2048, "hd": 4096}


def ue_name(name: str, prefix: str) -> str:
    clean = "".join(c if c.isalnum() or c == "_" else "_" for c in name.strip().replace(" ", "_"))
    return f"{prefix}_{clean}" if not clean.startswith(prefix + "_") else clean


def manifest(asset_name: str, tier: str, tri_count: int, provenance: dict,
             lod_chain=True, collision=True, orm=True) -> dict:
    return {
        "generator": "Gen3D Studio 1.0.0",
        "asset": ue_name(asset_name, "SM"),
        "static_mesh": ue_name(asset_name, "SM"),
        "material": ue_name(asset_name, "M"),
        "textures": {
            "base_color": ue_name(asset_name + "_BaseColor", "T"),
            "normal": ue_name(asset_name + "_Normal", "T"),
            "orm_packed": ue_name(asset_name + "_ORM", "T") if orm else None,
        },
        "scale_cm": UE_SCALE_CM,
        "axis": "Z-up, right-handed on UE import (glTF Y-up converted by importer preset)",
        "origin": "floor, pivot centred",
        "tier": tier,
        "tri_count": tri_count,
        "tri_budget": TRI_BUDGETS.get(tier, 180000),
        "texture_size": TEXTURE_SIZES.get(tier, 2048),
        "nanite_note": "HD assets >500k tris: enable Nanite in UE or use LOD1+ for non-Nanite paths.",
        "lods": [
            {"lod": i, "distance_cm": d, "file": f"{ue_name(asset_name, 'SM')}_LOD{i}.glb"}
            for i, d in LOD_DISTANCES.items()
        ] if lod_chain else [],
        "collision": {
            "enabled": collision,
            "presets": [ue_name(asset_name, "UCX"), ue_name(asset_name, "USP")] if collision else [],
            "note": "UCX_ box / USP_ sphere are auto-assigned by the UE importer.",
        } if collision else {"enabled": False},
        "orm_packing": orm,
        "provenance": provenance,
    }
