"""Gen3D Cloud tests — no network, no keys.

Run: python -m pytest gen3d-cloud/tests -q  (from the repo root)
"""
import asyncio
import json
import os
import struct
import sys
from pathlib import Path

# Test data goes to /tmp, never into the repo's data dir.
os.environ.setdefault("GEN3D_DATA_DIR", "/tmp/gen3dcloud-test-data")

CLOUD_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = CLOUD_DIR.parent / "backend"
sys.path.insert(0, str(CLOUD_DIR))
sys.path.insert(0, str(BACKEND_DIR))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import kcl  # noqa: E402
import llm_client  # noqa: E402
from orchestrator import Conditioning, JobState, Orchestrator  # noqa: E402
from store import LocalStore  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    """Fresh app client per test with an isolated store dir."""
    import app as app_module
    app_module._orchestrator = None
    os.environ["GEN3D_DATA_DIR"] = str(tmp_path / "data")
    # Rebuild the orchestrator lazily on first request with the tmp store.
    import store as store_module
    orig_get_store = store_module.get_store
    app_module.get_store = lambda: LocalStore(tmp_path / "data")
    from app import app
    with TestClient(app) as c:
        yield c
    app_module.get_store = orig_get_store
    app_module._orchestrator = None


def _wait_done(c: TestClient, job_id: str, timeout_s: float = 15.0) -> dict:
    import time
    deadline = time.monotonic() + timeout_s
    last = {}
    while time.monotonic() < deadline:
        r = c.get(f"/v1/jobs/{job_id}")
        assert r.status_code == 200, r.text
        last = r.json()
        if last["state"] in ("done", "failed", "cancelled"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish in {timeout_s}s; last={last}")


# -- conditioning / cache -------------------------------------------------

def test_cache_key_determinism():
    a = Conditioning(prompt="gear", tier="draft", engine="kcl", seed=1)
    b = Conditioning(prompt="gear", tier="draft", engine="kcl", seed=1)
    c = Conditioning(prompt="gear", tier="draft", engine="kcl", seed=2)
    assert a.cache_key() == b.cache_key()
    assert a.cache_key() != c.cache_key()
    assert len(a.cache_key()) == 64  # sha256 hex


def test_cache_hit_returns_done_with_zero_gpu(tmp_path):
    async def _run():
        orch = Orchestrator(store=LocalStore(tmp_path / "data"))
        cond = Conditioning(prompt="bracket", tier="draft", engine="kcl", seed=7)
        j1 = orch.submit(cond)
        j1 = await orch.wait(j1.id, timeout_s=15.0)
        assert j1 is not None and j1.state == JobState.DONE, j1.to_dict() if j1 else None
        j2 = orch.submit(cond)
        assert j2.state == JobState.DONE
        assert j2.cache_hit is True
        assert j2.metrics["gpu_s"] == 0
        assert j2.metrics["wall_s"] == 0.0
        return j1, j2

    j1, j2 = asyncio.run(_run())
    assert j2.tri_count == j1.tri_count
    assert j2.tri_count > 0


# -- draft-first HD gating ------------------------------------------------

def test_hd_without_draft_is_409(client):
    r = client.post("/v1/generate", json={"tier": "hd", "prompt": "gear", "engine": "kcl"})
    assert r.status_code == 409, r.text
    body = r.json()
    assert "detail" in body
    assert "draft_job_id" in body


def test_hd_after_accepted_draft_is_not_409(client):
    r = client.post("/v1/generate", json={"tier": "draft", "prompt": "gear", "engine": "kcl"})
    assert r.status_code == 202, r.text
    draft_id = r.json()["id"]
    draft = _wait_done(client, draft_id)
    assert draft["state"] == "done", draft
    r = client.post(f"/v1/jobs/{draft_id}/accept-draft")
    assert r.status_code == 200, r.text
    assert r.json()["draft_accepted"] is True
    r = client.post("/v1/generate", json={
        "tier": "hd", "prompt": "gear", "engine": "kcl", "draft_job_id": draft_id})
    assert r.status_code == 202, r.text
    assert r.json()["state"] in ("queued", "conditioning", "multiview", "geometry", "post", "uploading", "done")


def test_hd_with_unaccepted_draft_is_409(client):
    r = client.post("/v1/generate", json={"tier": "draft", "prompt": "gear", "engine": "kcl"})
    draft_id = r.json()["id"]
    _wait_done(client, draft_id)
    r = client.post("/v1/generate", json={
        "tier": "hd", "prompt": "gear", "engine": "kcl", "draft_job_id": draft_id})
    assert r.status_code == 409, r.text


# -- cancel ----------------------------------------------------------------

def test_cancel(client):
    r = client.post("/v1/generate", json={"tier": "standard", "prompt": "vase", "engine": "kcl"})
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    r = client.post(f"/v1/jobs/{job_id}/cancel")
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "cancelled"


# -- KCL templates + fallback GLB ------------------------------------------

def test_kcl_templates_render_and_lint():
    names = kcl.list_templates()
    for expected in ("bracket", "plate_with_holes", "gear_blank", "vase_lathe",
                     "sword_blade", "arch", "crate", "drone_body"):
        assert expected in names, names
    src = kcl.render_template("bracket", {"width": 80})
    assert "80" in src
    assert kcl.lint_kcl(src) == []
    assert kcl.lint_kcl("import os\nstartSketchOn('XY')") != []
    assert kcl.lint_kcl("startSketchOn('XY'") != []  # unbalanced paren


def test_kcl_fallback_produces_valid_glb():
    for name in ("bracket", "gear_blank", "vase_lathe", "plate_with_holes"):
        src = kcl.render_template(name, {})
        out = kcl.execute_kcl_fallback(src, tier="standard")
        assert out["provenance"] == "kcl_fallback"
        assert out["tri_count"] > 0
        glb = out["glb"]
        assert glb[:4] == b"glTF"
        magic, version, _length = struct.unpack("<III", glb[:12])
        assert version == 2
        json_len = struct.unpack("<I", glb[12:16])[0]
        doc = json.loads(glb[20:20 + json_len])
        assert doc["asset"]["version"] == "2.0"
        assert doc["accessors"][0]["min"] and doc["accessors"][0]["max"]


def test_prompt_to_kcl_never_claims_zoo():
    out = kcl.prompt_to_kcl("a steel gear for a robot", tier="draft")
    assert out["provenance"] == "kcl_fallback"
    assert out["template"] == "gear_blank"
    assert "circle" in out["kcl"] or "extrude" in out["kcl"]


# -- SSE + health ------------------------------------------------------------

def test_sse_stream_ends_with_done(client):
    r = client.post("/v1/generate", json={"tier": "draft", "prompt": "crate", "engine": "kcl"})
    job_id = r.json()["id"]
    with client.stream("GET", f"/v1/jobs/{job_id}/stream") as resp:
        assert resp.status_code == 200, resp.text
        text = resp.read().decode()
    assert '"event": "done"' in text
    assert '"state": "done"' in text


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["llm_provider"] in ("deepseek", "nim", "local")
    assert body["zoo_configured"] is False  # no ZOO_API_TOKEN in tests
    assert body["store_backend"] in ("local", "s3")
    assert "kcl" in body["kcl_engine"]


def test_kcl_endpoint_returns_source(client):
    r = client.post("/v1/generate", json={"tier": "draft", "prompt": "bracket", "engine": "kcl"})
    job_id = r.json()["id"]
    job = _wait_done(client, job_id)
    assert job["state"] == "done", job
    assert job["provenance"] == "kcl_fallback"
    r = client.get(f"/v1/kcl/{job_id}")
    assert r.status_code == 200, r.text
    assert "extrude" in r.json()["kcl"]


# -- provider router still DeepSeek-first -----------------------------------

def test_provider_router_deepseek_first(monkeypatch):
    for var in ("LLM_PROVIDER", "DEEPSEEK_API_KEY", "DEEPSEEK",
                "NVIDIA_API_KEY", "NVIDIANIM"):
        monkeypatch.delenv(var, raising=False)
    assert llm_client.provider_name() == "local"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-fake-key")
    assert llm_client.provider_name() == "deepseek"
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test-fake")
    assert llm_client.provider_name() == "nim"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-fake-key")
    assert llm_client.provider_name() == "deepseek"  # deepseek wins over nim


def test_zoo_client_unconfigured_raises_clearly():
    from kittycad_client import ZooClient
    import os as _os
    _os.environ.pop("ZOO_API_TOKEN", None)
    zc = ZooClient(api_token=None)
    assert zc.configured() is False
    with pytest.raises(RuntimeError, match="ZOO_API_TOKEN not configured"):
        zc.text_to_cad("a gear")
