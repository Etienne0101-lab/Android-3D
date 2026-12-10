# Architecture

Presentation (Compose + OpenGL ES viewport) → App Core (MVVM, EditCommand log, undo/redo) → Domain (generation orchestrator, asset document, export profiles, job queue) → Native/mesh (GLB writer, repair, LOD) → On-device ML (segmentation/depth — interface, TFLite models are operator-supplied) → Cloud AI (FastAPI backend → NIM enrichment / image, optional TRELLIS/Hunyuan worker) → Persistence (Room + GLB cache).

Key decisions: the phone never holds a key; the backend owns all NIM calls; every asset carries provenance; export is UE-first but genre-agnostic.
