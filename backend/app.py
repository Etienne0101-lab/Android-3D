"""Gen3D Studio backend — FastAPI. No key is required to run it."""
import base64
import json
import os
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from pipeline import Job, STAGES
from deepseek_client import configured as deepseek_configured
from llm_client import provider_name
from nim_client import configured as nim_configured
import kcl as kcl_mod

app = FastAPI(title="Gen3D Studio backend", version="1.2.0")
JOBS: dict[str, Job] = {}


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
            "worker": os.environ.get("GEN3D_WORKER", "none"), "version": "1.2.0"}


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


@app.post("/v1/upload")
async def upload(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > 200 * 1024 * 1024:
        raise HTTPException(413, "File too large (200 MB max)")
    name = file.filename or "upload"
    if not name.lower().endswith((".obj", ".fbx", ".glb", ".gltf", ".stl", ".ply", ".usd", ".usdz")):
        raise HTTPException(400, "Unsupported file type")
    job = Job(f"imported {name}", "standard", "file")
    JOBS[job.id] = job
    job.run()
    return {"id": job.id, "status": job.status, "filename": name, "bytes": len(data)}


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
    return job.ue_package("knight" if "knight" in job.prompt.lower() else "asset")
