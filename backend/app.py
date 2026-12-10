"""Gen3D Studio backend — FastAPI. No key is required to run it."""
import base64
import hashlib
import json
import os
from fastapi import FastAPI, Form, HTTPException, Query, UploadFile, File
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from pipeline import Job, STAGES
from deepseek_client import configured as deepseek_configured
from llm_client import provider_name
from nim_client import configured as nim_configured
from exporters import (hex_to_rgb, load_mesh, mesh_to_fbx, mesh_to_obj,
                       mesh_to_stl, mesh_to_usda)
from ue import ue_name
import kcl as kcl_mod

app = FastAPI(title="Gen3D Studio backend", version="1.3.0")
JOBS: dict[str, Job] = {}
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_IMAGE_BYTES = 50 * 1024 * 1024
EXPORT_FORMATS = ("glb", "obj", "stl", "fbx", "usd")


class GenerateRequest(BaseModel):
    prompt: str = "armored space knight, worn cerulean plating, cinematic detail"
    tier: str = "standard"
    input_kind: str = "text"
    engine: str = "procedural"
    draft_job_id: str | None = None


@app.get("/health")
def health():
    return {"ok": True, "llm_provider": provider_name(),
            "deepseek_configured": deepseek_configured(),
            "nim_configured": nim_configured(),
            "worker": os.environ.get("GEN3D_WORKER", "none"), "version": "1.3.0"}


@app.post("/v1/llm/enrich")
def llm_enrich(req: GenerateRequest):
    """Direct DeepSeek/NIM enrichment check — returns the structured tags
    for a prompt without starting a generation job."""
    from llm_client import enrich_prompt
    return {"provider": provider_name(), "enrichment": enrich_prompt(req.prompt)}


@app.post("/v1/generate")
def generate(req: GenerateRequest):
    if (req.engine or "procedural").lower() == "kcl":
        return _generate_kcl(req)
    job = Job(req.prompt, req.tier, req.input_kind)
    job.kcl = None  # procedural / diffusion jobs carry no KCL source
    if req.draft_job_id:
        job.provenance["draft_job_id"] = req.draft_job_id
    JOBS[job.id] = job
    job.run()  # synchronous in v1.0; async worker queue is the documented next step
    return {"id": job.id, "status": job.status, "progress": job.progress,
            "stage": STAGES[job.stage], "provenance": job.provenance,
            "repair_report": job.report}


def _generate_kcl(req: GenerateRequest):
    """KCL engine path: prompt -> KCL (gen3d-cloud/kcl.py) -> GLB via the
    local KCL fallback interpreter. Provenance engine is "kcl" and the KCL
    source is returned in the response and via GET /v1/kcl/{job_id}."""
    if not kcl_mod.AVAILABLE:
        raise HTTPException(503, "gen3d-cloud not available: KCL engine requires gen3d-cloud/kcl.py")
    job = Job(req.prompt, req.tier, req.input_kind)
    job.kcl = None
    if req.draft_job_id:
        job.provenance["draft_job_id"] = req.draft_job_id
    JOBS[job.id] = job
    job.status = "running"
    try:
        mapped = kcl_mod.prompt_to_kcl(req.prompt, req.tier)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    kcl_source = mapped.get("kcl") if isinstance(mapped, dict) else None
    if not kcl_source:
        raise HTTPException(502, "KCL engine returned no KCL source")
    template = mapped.get("template") if isinstance(mapped, dict) else None
    kcl_provenance = mapped.get("provenance") if isinstance(mapped, dict) else None
    try:
        result = kcl_mod.execute_kcl_fallback(kcl_source, req.tier)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    glb_val = result.get("glb") if isinstance(result, dict) else None
    if isinstance(glb_val, (bytes, bytearray)):
        glb_bytes = bytes(glb_val)
    elif isinstance(glb_val, str):
        try:
            glb_bytes = base64.b64decode(glb_val)
        except Exception:
            glb_bytes = glb_val.encode()
    else:
        raise HTTPException(502, "KCL fallback returned no GLB")
    if glb_bytes[:4] != b"glTF":
        raise HTTPException(502, "KCL fallback returned an invalid GLB")
    job.glb = glb_bytes
    job.kcl = kcl_source
    report = dict(result.get("report") or {})
    if "tri_count" not in report and result.get("tri_count") is not None:
        report["tri_count"] = result["tri_count"]
    job.report = report
    job.provenance.update({
        "engine": "kcl",
        "geometry": "kcl_fallback",
        "kcl_template": template,
        "kcl_provenance": kcl_provenance,
    })
    job.stage = len(STAGES) - 1
    job.progress = 100.0
    job.status = "done"
    return {"id": job.id, "status": job.status, "progress": job.progress,
            "stage": STAGES[job.stage], "provenance": job.provenance,
            "repair_report": job.report, "kcl": kcl_source}


@app.get("/v1/kcl/{job_id}")
def get_kcl(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    kcl_source = getattr(job, "kcl", None)
    if not kcl_source:
        raise HTTPException(404, "No KCL source for this job")
    return {"kcl": kcl_source, "id": job.id,
            "template": job.provenance.get("kcl_template")}


@app.post("/v1/generate-image")
async def generate_image(image: UploadFile = File(...),
                         prompt: str = Form("image-conditioned model"),
                         tier: str = Form("standard")):
    """Image-conditioned generation. The image bytes are hashed and stored
    in provenance; geometry is procedural, deterministically varied by the
    image hash, and labelled procedural (image-seeded)."""
    data = await image.read()
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "Image too large (50 MB max)")
    name = (image.filename or "image").lower()
    if not name.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")):
        raise HTTPException(400, "Unsupported image type (png/jpg/webp/gif/bmp)")
    sha = hashlib.sha256(data).hexdigest()
    job = Job(prompt, tier, "image")
    JOBS[job.id] = job
    job.run_image(data, sha)
    return {"id": job.id, "status": job.status, "progress": job.progress,
            "stage": STAGES[job.stage], "provenance": job.provenance,
            "repair_report": job.report}


@app.post("/v1/upload")
async def upload(file: UploadFile = File(...)):
    """Actually use the file: parse it into a real mesh, store the
    converted GLB on the job, and report the real tri count. Unsupported
    or unparseable input is an honest 400 — never a procedural substitute."""
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large (200 MB max)")
    name = file.filename or "upload"
    if not name.lower().endswith((".obj", ".fbx", ".glb", ".gltf", ".stl", ".ply", ".usd", ".usdz")):
        raise HTTPException(400, "Unsupported file type")
    try:
        pos, normal, uv, indices = load_mesh(data, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    job = Job(f"imported {name}", "standard", "file")
    job.filename = name
    job.asset_name = (name.rsplit(".", 1)[0].rsplit("/", 1)[-1].rsplit("\\", 1)[-1] or "asset")[:32]
    job.asset_name = "".join(c if c.isalnum() or c == "_" else "_" for c in job.asset_name.replace(" ", "_"))
    JOBS[job.id] = job
    job.set_mesh(pos, normal, uv, indices, "imported")
    job.provenance.update({"input": "file", "filename": name,
                           "bytes": len(data), "tri_count": job.report["tri_count"]})
    job.stage = len(STAGES) - 1
    job.progress = 100.0
    job.status = "done"
    return {"id": job.id, "status": job.status, "filename": name,
            "bytes": len(data), "tri_count": job.report["tri_count"],
            "provenance": job.provenance, "repair_report": job.report}


@app.get("/v1/jobs")
def list_jobs():
    return {"jobs": [
        {"id": j.id, "prompt": j.prompt, "tier": j.tier, "status": j.status,
         "tri_count": j.report.get("tri_count", 0), "provenance": j.provenance}
        for j in JOBS.values()]}


@app.delete("/v1/jobs/{job_id}")
def delete_job(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(404, "Job not found")
    del JOBS[job_id]
    return {"deleted": job_id}


@app.get("/v1/jobs/{job_id}")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return {"id": job.id, "status": job.status, "progress": job.progress,
            "stage": STAGES[job.stage], "provenance": job.provenance,
            "repair_report": job.report}


@app.get("/v1/jobs/{job_id}/events")
def job_events(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    def gen():
        for i, s in enumerate(STAGES):
            yield f"data: {json.dumps({'stage': s, 'progress': (i + 1) * 100 / len(STAGES)})}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/v1/jobs/{job_id}/export")
def export_job(job_id: str, format: str = Query("glb"),
               lod: int = Query(0, ge=0, le=4),
               metallic: float = Query(0.65, ge=0.0, le=1.0),
               roughness: float = Query(0.3, ge=0.0, le=1.0),
               emissive: float = Query(0.0, ge=0.0, le=2.0),
               color: str = Query("#4a86c8")):
    """Real export of the job's stored mesh at the requested LOD with the
    requested material. Formats: glb, obj, stl, fbx (ASCII FBX 7.7),
    usd (ASCII USDA, served as .usda)."""
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    fmt = (format or "glb").lower()
    if fmt not in EXPORT_FORMATS:
        raise HTTPException(400, f"Unsupported export format: {fmt} "
                                 f"(supported: {', '.join(EXPORT_FORMATS)})")
    mesh = job.lod_mesh(lod)
    if mesh is None:
        raise HTTPException(404, "Mesh not ready")
    pos, normal, uv, indices = mesh
    base_color = hex_to_rgb(color)
    asset = ue_name(job.asset_name, "SM")
    if fmt == "glb":
        data = job.glb_with_material(base_color, metallic, roughness, emissive, lod=lod)
        return Response(content=data, media_type="model/gltf-binary",
                        headers={"Content-Disposition": f'attachment; filename="{asset}.glb"'})
    if fmt == "obj":
        data = mesh_to_obj(pos, normal, uv, indices)
        return Response(content=data, media_type="text/plain",
                        headers={"Content-Disposition": f'attachment; filename="{asset}.obj"'})
    if fmt == "stl":
        data = mesh_to_stl(pos, normal, indices)
        return Response(content=data, media_type="model/stl",
                        headers={"Content-Disposition": f'attachment; filename="{asset}.stl"'})
    if fmt == "fbx":
        data = mesh_to_fbx(pos, normal, uv, indices, job.asset_name,
                           base_color, metallic, roughness)
        return Response(content=data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{asset}.fbx"'})
    data = mesh_to_usda(pos, normal, uv, indices, job.asset_name)
    return Response(content=data, media_type="text/plain",
                    headers={"Content-Disposition": f'attachment; filename="{asset}.usda"'})


@app.get("/v1/jobs/{job_id}/download.glb")
def download_glb(job_id: str):
    job = JOBS.get(job_id)
    if not job or job.glb is None:
        raise HTTPException(404, "GLB not ready")
    return Response(content=job.glb, media_type="model/gltf-binary",
                    headers={"Content-Disposition": f'attachment; filename="{job_id}.glb"'})


@app.get("/v1/jobs/{job_id}/ue-manifest")
def ue_manifest(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job.ue_package()
