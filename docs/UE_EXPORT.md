# Unreal Engine export — UE5 GameReady

1. Export GLB (UE5 preset) from the app, backend, or web demo. You get `SM_<name>.glb` + `SM_<name>_UE_manifest.json`.
2. In UE: import the GLB (or FBX/USD from the backend exporter). Scale is 100 cm/unit, Z-up, origin at floor.
3. LODs 0–4 use the manifest distances (0 / 1500 / 3000 / 6000 / 12000 cm). HD >500k tris: enable Nanite or use LOD1+.
4. Materials: `M_<name>` from `T_<name>_BaseColor` / `_Normal` / `_ORM` (ORM packs occlusion/roughness/metallic when enabled).
5. Collision: `UCX_<name>` box and `USP_<name>` sphere are auto-assigned by the importer.
6. Bulk import: run `ue-plugin/Content/Python/gen3d_import.py` in the Editor Python console with the manifest beside the GLB.
7. Check the manifest `provenance` before shipping an asset — procedural vs worker vs imported must stay labelled.
