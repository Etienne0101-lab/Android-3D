"""Gen3D Studio backend — FastAPI. No key is required to run it."""
import json
import os
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from pipeline import Job, STAGES
from deepseek_client import configured as deepseek_configured
from llm_client import provider_name
from nim_client import configured as nim_configured

app = FastAPI(title="Gen3D Studio backend", version="1.1.0")
JOBS: dict[str, Job] = {}


class GenerateRequest(BaseModel):
    prompt: str = "armored space knight, worn cerulean plating, cinematic detail"
    tier: str = "standard"
    input_kind: str = "text"


@app.get("/health")
def health():
    return {"ok": True, "llm_provider": provider_name(),
            "deepseek_configured": deepseek_configured(),
            "nim_configured": nim_configured(),
            "worker": os.environ.get("GEN3D_WORKER", "none"), "version": "1.1.0"}


@app.post("/v1/llm/enrich")
def llm_enrich(req: GenerateRequest):
    """Direct DeepSeek/NIM enrichment check — returns the structured tags
    for a prompt without starting a generation job."""
    from llm_client import enrich_prompt
    return {"provider": provider_name(), "enrichment": enrich_prompt(req.prompt)}


@app.post("/v1/generate")
def generate(req: GenerateRequest):
    job = Job(req.prompt, req.tier, req.input_kind)
    JOBS[job.id] = job
    job.run()  # synchronous in v1.0; async worker queue is the documented next step
    return {"id": job.id, "status": job.status, "progress": job.progress,
            "stage": STAGES[job.stage], "provenance": job.provenance,
            "repair_report": job.report}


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
