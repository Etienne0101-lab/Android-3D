import json, struct, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app import app
from glb import torus_knot, write_glb, repair_report

client = TestClient(app)

def test_health():
    assert client.get("/health").status_code == 200

def test_glb_contract():
    pos, n, uv, idx = torus_knot(tubular=36, radial=8)
    data = write_glb(pos, n, uv, idx, name="test")
    assert data[:4] == b"glTF"
    version, total = struct.unpack("<II", data[4:12])
    assert version == 2 and total == len(data)
    jlen = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20:20 + jlen])
    assert doc["asset"]["version"] == "2.0"
    assert doc["accessors"][0]["min"] and doc["accessors"][0]["max"]

def test_generate_end_to_end():
    r = client.post("/v1/generate", json={"prompt": "armored space knight", "tier": "draft"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "done"
    assert body["provenance"]["geometry"] == "procedural"  # no worker, no key: honest label
    assert body["repair_report"]["tri_count"] > 0
    gid = body["id"]
    glb = client.get(f"/v1/jobs/{gid}/download.glb")
    assert glb.status_code == 200 and glb.content[:4] == b"glTF"
    man = client.get(f"/v1/jobs/{gid}/ue-manifest").json()
    assert man["static_mesh"].startswith("SM_")
    assert man["scale_cm"] == 100.0
    assert len(man["lods"]) == 5

def test_upload_rejects_bad_type():
    r = client.post("/v1/upload", files={"file": ("evil.exe", b"xx")})
    assert r.status_code == 400
