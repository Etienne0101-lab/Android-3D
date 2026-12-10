"""Gen3D Cloud API — FastAPI, version 2.0.0.

Endpoints:
- POST /v1/uploads/url        signed upload URL
- POST /v1/generate           submit a generation job (draft-first HD gate -> 409)
- POST /v1/jobs/{id}/cancel
- POST /v1/jobs/{id}/accept-draft
- GET  /v1/jobs/{id}
- GET  /v1/jobs/{id}/stream   SSE, ends with a `done` event
- GET  /v1/kcl/{job_id}       KCL source for the job
- GET  /healthz

Jobs run via the Orchestrator. The KCL path stores the KCL source on
the job. No API key value is ever accepted, logged, or returned here.
"""
import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
try:
    import backend_path  # noqa: F401
except Exception:
    pass

from orchestrator import (Conditioning, DraftRequiredError, JobState,  # noqa: E402
                          Orchestrator)
from store import get_store  # noqa: E402

try:
    import llm_client  # backend DeepSeek-first router
    _LLM_AVAILABLE = True
except Exception:
    llm_client = None  # type: ignore
    _LLM_AVAILABLE = False

try:
    from kittycad_client import ZooClient  # noqa: E402
    _ZOO_AVAILABLE = True
except Exception:
    ZooClient = None  # type: ignore
    _ZOO_AVAILABLE = False

app = FastAPI(title="Gen3D Cloud", version="2.0.0")
_orchestrator: Orchestrator | None = None


def get_orchestrator() -> Orchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = Orchestrator(store=get_store())
    return _orchestrator


def _llm_provider() -> str:
    if not _LLM_AVAILABLE or llm_client is None:
        return "local"
    try:
        return llm_client.provider_name()
    except Exception:
        return "local"


def _zoo_configured() -> bool:
    if not _ZOO_AVAILABLE or ZooClient is None:
        return False
    try:
        return ZooClient().configured()
    except Exception:
        return False


class GenerateRequest(BaseModel):
    tier: str = Field(default="draft", pattern="^(draft|standard|hd)$")
    prompt: str | None = None
    image_key: str | None = None
    style_tags: list = Field(default_factory=list)
    symmetry: bool = False
    poly_budget: str = "high"
    seed: int = 0
    draft_job_id: str | None = None
    engine: str = Field(default="kcl", pattern="^(kcl|diffusion|procedural)$")


class UploadUrlRequest(BaseModel):
    key: str | None = None
    content_type: str = "model/gltf-binary"
    expires_s: int = 3600


@app.get("/healthz")
async def healthz():
    return {
        "ok": True,
        "llm_provider": _llm_provider(),
        "zoo_configured": _zoo_configured(),
        "store_backend": os.environ.get("STORE_BACKEND", "local"),
        "kcl_engine": "kcl_fallback (+kcl_zoo_hosted when ZOO_API_TOKEN is set)",
    }


@app.post("/v1/uploads/url")
async def upload_url(req: UploadUrlRequest):
    store = get_store()
    key = req.key or f"upload-{uuid.uuid4().hex}.bin"
    return {"key": key, "url": store.signed_url(key, expires_s=req.expires_s),
            "expires_s": req.expires_s}


@app.post("/v1/generate")
async def generate(req: GenerateRequest):
    orch = get_orchestrator()
    cond = Conditioning(
        prompt=req.prompt or "",
        image_key=req.image_key,
        style_tags=tuple(req.style_tags or []),
        symmetry=req.symmetry,
        poly_budget=req.poly_budget,
        seed=req.seed,
        tier=req.tier,
        engine=req.engine,
    )
    try:
        job = orch.submit(cond, draft_job_id=req.draft_job_id)
    except DraftRequiredError as e:
        return JSONResponse(
            status_code=409,
            content={"detail": e.detail, "draft_job_id": e.draft_job_id},
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return JSONResponse(status_code=202, content=job.to_dict())


@app.post("/v1/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    orch = get_orchestrator()
    job = orch.cancel(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"unknown job: {job_id}")
    return job.to_dict()


@app.post("/v1/jobs/{job_id}/accept-draft")
async def accept_draft(job_id: str):
    orch = get_orchestrator()
    job = orch.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"unknown job: {job_id}")
    orch.accept_draft(job_id)
    return job.to_dict()


@app.get("/v1/jobs/{job_id}")
async def get_job(job_id: str):
    orch = get_orchestrator()
    job = orch.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"unknown job: {job_id}")
    return job.to_dict()


@app.get("/v1/kcl/{job_id}")
async def get_kcl(job_id: str):
    orch = get_orchestrator()
    job = orch.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"unknown job: {job_id}")
    if not job.kcl_source:
        raise HTTPException(status_code=404,
                            detail=f"job {job_id} has no KCL source (non-KCL engine or not started)")
    return {"job_id": job.id, "kcl": job.kcl_source,
            "template": job.template, "provenance": job.provenance}


@app.get("/v1/jobs/{job_id}/stream")
async def stream_job(job_id: str):
    orch = get_orchestrator()
    job = orch.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"unknown job: {job_id}")

    async def events():
        deadline = time.monotonic() + 60.0
        last = None
        while time.monotonic() < deadline:
            j = orch.get_job(job_id)
            if j is None:
                break
            state = j.state
            if state != last:
                yield f"data: {json.dumps({'event': 'state', 'state': state, 'progress': j.progress})}\n\n"
                last = state
            if state in (JobState.DONE, JobState.FAILED, JobState.CANCELLED):
                yield f"data: {json.dumps({'event': 'done', 'state': state, 'job': j.to_dict()})}\n\n"
                return
            await asyncio.sleep(0.05)
        j = orch.get_job(job_id)
        yield f"data: {json.dumps({'event': 'done', 'state': j.state if j else 'unknown'})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


@app.exception_handler(DraftRequiredError)
async def _draft_required_handler(request: Request, exc: DraftRequiredError):
    return JSONResponse(status_code=409,
                        content={"detail": exc.detail, "draft_job_id": exc.draft_job_id})
