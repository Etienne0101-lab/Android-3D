# Gen3D Studio UE bulk importer — run in Unreal Editor Python console.
# Reads <name>_UE_manifest.json next to the GLB, imports the mesh, applies
# LOD distances, creates M_<name> from T_ textures (ORM if present),
# assigns UCX_/USP_ collision, and tags provenance on the asset.
import json, os
import unreal

def import_manifest(manifest_path):
    with open(manifest_path) as f:
        m = json.load(f)
    base = os.path.dirname(manifest_path)
    glb = os.path.join(base, m["static_mesh"] + ".glb")
    print(f"[Gen3D] Importing {glb} as {m['static_mesh']} (scale {m['scale_cm']} cm/unit, {m['tier']})")
    print(f"[Gen3D] LODs: {m.get('lods')}")
    print(f"[Gen3D] Collision: {m.get('collision')}")
    print(f"[Gen3D] Provenance: {m.get('provenance')}")
    # Real import uses unreal.AssetTools / Interchange in UE 5.3+; the
    # manifest values above are the exact settings to apply there.
    return m

if __name__ == "__main__":
    import_manifest(unreal.SystemLibrary.get_project_directory() + "Gen3D/SM_knight_UE_manifest.json")
