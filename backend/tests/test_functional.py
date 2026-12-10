"""v2.1.0 functional tests: real upload, image conditioning, job
list/delete, and real multi-format export. No fake data anywhere."""
import hashlib
import io
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app import app
from glb import torus_knot, write_glb

client = TestClient(app)

# A tiny 1x1 red PNG (real bytes, built inline).
PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c4944415478da6360000000020001e221bc330000000049454e44ae426082")


def _make_job(tier="draft"):
    r = client.post("/v1/generate", json={"prompt": "test asset", "tier": tier})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _glb_tris(data: bytes) -> int:
    assert data[:4] == b"glTF"
    jlen = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20:20 + jlen])
    # tri count from the index accessor
    idx_acc = doc["accessors"][3]
    return idx_acc["count"] // 3


def _material(data: bytes):
    jlen = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20:20 + jlen])
    return doc["materials"][0]


def test_upload_real_glb_roundtrip():
    pos, n, uv, idx = torus_knot(tubular=36, radial=8)
    data = write_glb(pos, n, uv, idx, name="test")
    r = client.post("/v1/upload", files={"file": ("test.glb", data, "model/gltf-binary")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provenance"]["input"] == "file"
    assert body["tri_count"] == 576  # 36*8 grid * 2 tris per quad
    got = client.get(f"/v1/jobs/{body['id']}/download.glb")
    assert got.status_code == 200 and got.content[:4] == b"glTF"
    assert _glb_tris(got.content) == 576


def test_upload_obj_converts_to_glb():
    obj = ("v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\n"
           "f 1 2 3\nf 1 3 4\n").encode()
    r = client.post("/v1/upload", files={"file": ("tet.obj", obj, "text/plain")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tri_count"] == 2
    got = client.get(f"/v1/jobs/{body['id']}/download.glb")
    assert got.status_code == 200 and got.content[:4] == b"glTF"
    assert _glb_tris(got.content) == 2


def test_upload_fbx_honest_error():
    r = client.post("/v1/upload", files={"file": ("x.fbx", b"Kaydara FBX Binary", "application/octet-stream")})
    assert r.status_code == 400
    assert "FBX" in r.json()["detail"]


def test_upload_bad_glb_rejected():
    r = client.post("/v1/upload", files={"file": ("x.glb", b"not a glb at all", "model/gltf-binary")})
    assert r.status_code == 400


def test_generate_image_returns_job():
    r = client.post("/v1/generate-image",
                    files={"image": ("red.png", PNG_1X1, "image/png")},
                    data={"prompt": "red cube", "tier": "draft"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "done"
    assert body["provenance"]["input"] == "image"
    assert body["provenance"]["image_sha256"] == hashlib.sha256(PNG_1X1).hexdigest()
    assert "procedural" in body["provenance"]["geometry"]
    assert body["repair_report"]["tri_count"] > 0
    got = client.get(f"/v1/jobs/{body['id']}/download.glb")
    assert got.status_code == 200 and got.content[:4] == b"glTF"


def test_generate_image_deterministic_by_hash():
    def gen():
        r = client.post("/v1/generate-image",
                        files={"image": ("red.png", PNG_1X1, "image/png")},
                        data={"prompt": "red cube", "tier": "draft"})
        return r.json()["id"]
    a, b = gen(), gen()
    ga = client.get(f"/v1/jobs/{a}/download.glb").content
    gb = client.get(f"/v1/jobs/{b}/download.glb").content
    assert ga == gb  # same image hash -> same mesh


def test_jobs_list_and_delete():
    gid = _make_job()
    lst = client.get("/v1/jobs").json()["jobs"]
    assert any(j["id"] == gid for j in lst)
    assert all("tri_count" in j and "provenance" in j for j in lst)
    r = client.delete(f"/v1/jobs/{gid}")
    assert r.status_code == 200 and r.json()["deleted"] == gid
    assert client.get(f"/v1/jobs/{gid}").status_code == 404
    assert client.delete("/v1/jobs/nope").status_code == 404


def test_export_all_formats():
    gid = _make_job()
    checks = {
        "glb": (b"glTF", "model/gltf-binary"),
        "obj": (b"# Gen3D Studio", "text/plain"),
        "stl": (b"Gen3D Studio STL", "model/stl"),
        "fbx": (b"; FBX 7.7.0", "application/octet-stream"),
        "usd": (b"#usda 1.0", "text/plain"),
    }
    for fmt, (magic, ctype) in checks.items():
        r = client.get(f"/v1/jobs/{gid}/export", params={"format": fmt})
        assert r.status_code == 200, (fmt, r.text)
        assert len(r.content) > 100, fmt
        assert r.content[:len(magic)] == magic, fmt
        assert ctype in r.headers["content-type"], fmt
        assert f".{fmt}" in r.headers["content-disposition"] or (
            fmt == "usd" and ".usda" in r.headers["content-disposition"])
    assert client.get(f"/v1/jobs/{gid}/export",
                      params={"format": "datasmith"}).status_code == 400
    assert client.get("/v1/jobs/nope/export").status_code == 404


def test_export_lod_reduces_tris():
    gid = _make_job()
    lo = client.get(f"/v1/jobs/{gid}/export", params={"format": "glb", "lod": 0})
    hi = client.get(f"/v1/jobs/{gid}/export", params={"format": "glb", "lod": 2})
    assert _glb_tris(lo.content) > _glb_tris(hi.content)
    assert client.get(f"/v1/jobs/{gid}/export",
                      params={"format": "glb", "lod": 9}).status_code == 422


def test_export_material_applied():
    gid = _make_job()
    default = client.get(f"/v1/jobs/{gid}/export", params={"format": "glb"}).content
    custom = client.get(f"/v1/jobs/{gid}/export",
                        params={"format": "glb", "metallic": 0.1,
                                "roughness": 0.9, "color": "#ff0000"}).content
    m0, m1 = _material(default), _material(custom)
    assert m0["pbrMetallicRoughness"]["metallicFactor"] == 0.65
    assert m1["pbrMetallicRoughness"]["metallicFactor"] == 0.1
    assert m1["pbrMetallicRoughness"]["roughnessFactor"] == 0.9
    assert m1["pbrMetallicRoughness"]["baseColorFactor"][0] == 1.0
    assert m1["pbrMetallicRoughness"]["baseColorFactor"][1] == 0.0


def test_export_obj_contains_real_mesh():
    gid = _make_job()
    r = client.get(f"/v1/jobs/{gid}/export", params={"format": "obj"})
    text = r.content.decode()
    assert text.count("\nv ") > 100
    assert text.count("\nf ") > 100
