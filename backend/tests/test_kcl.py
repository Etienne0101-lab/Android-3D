"""KCL engine tests — Gen3D Studio v1.2.0.

The KCL templates / interpreter live in gen3d-cloud/ (sibling-owned).
If gen3d-cloud/ is not built yet, every test here SKIPS gracefully —
the suite must not fail on the sibling's absence. When gen3d-cloud/ is
present, the tests check the template catalogue, lint, the fallback
mesh, and the backend /v1/generate engine=kcl path end to end.
"""
import json
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import kcl as kcl_mod
from fastapi.testclient import TestClient
from app import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
CLOUD_DIR = BACKEND_DIR.parent / "gen3d-cloud"
# Template dir comes from the sibling contract (gen3d-cloud/kcl.py
# TEMPLATES_DIR == gen3d-cloud/kcl_templates/templates/). Never hardcode
# a templates path here: the sibling owns that layout.
TEMPLATES_DIR = getattr(kcl_mod, "TEMPLATES_DIR", None)

client = TestClient(app)


def _templates():
    if not TEMPLATES_DIR or not Path(TEMPLATES_DIR).is_dir():
        return []
    return sorted(Path(TEMPLATES_DIR).glob("*.kcl"))


def test_kcl_templates_exist_and_lint():
    templates = _templates()
    if not kcl_mod.AVAILABLE or len(templates) < 8:
        pytest.skip("gen3d-cloud/kcl templates not built yet (<8 .kcl files)")
    assert len(templates) >= 8
    for tpl in templates:
        errors = kcl_mod.lint_kcl(tpl.read_text())
        assert errors == [], f"{tpl.name} failed lint: {errors}"


def test_kcl_list_templates():
    names = kcl_mod.list_templates()
    if not kcl_mod.AVAILABLE:
        assert names == []
        pytest.skip("gen3d-cloud not available; stub list_templates() == []")
    assert len(names) >= 8


def test_kcl_fallback_mesh():
    if not kcl_mod.AVAILABLE:
        pytest.skip("gen3d-cloud not available")
    mapped = kcl_mod.prompt_to_kcl("a small box", "draft")
    assert isinstance(mapped, dict) and mapped.get("kcl")
    result = kcl_mod.execute_kcl_fallback(mapped["kcl"], "draft")
    assert result.get("tri_count", 0) > 0
    glb = result.get("glb")
    assert isinstance(glb, (bytes, bytearray)) and bytes(glb)[:4] == b"glTF"
    version, total = struct.unpack("<II", bytes(glb)[4:12])
    assert version == 2 and total == len(glb)
    jlen = struct.unpack("<I", bytes(glb)[12:16])[0]
    doc = json.loads(bytes(glb)[20:20 + jlen])
    assert doc["asset"]["version"] == "2.0"


def test_generate_kcl_engine_end_to_end():
    if not kcl_mod.AVAILABLE:
        pytest.skip("gen3d-cloud not available")
    r = client.post("/v1/generate", json={
        "prompt": "a small box", "tier": "draft", "engine": "kcl"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "done"
    assert body.get("kcl"), "response must include the KCL source"
    assert body["provenance"]["engine"] == "kcl"
    assert body["provenance"].get("kcl_template")
    assert body["provenance"].get("kcl_provenance")
    assert body["repair_report"]["tri_count"] > 0
    gid = body["id"]
    kcl_r = client.get(f"/v1/kcl/{gid}")
    assert kcl_r.status_code == 200
    assert kcl_r.json()["kcl"] == body["kcl"]
    glb = client.get(f"/v1/jobs/{gid}/download.glb")
    assert glb.status_code == 200 and glb.content[:4] == b"glTF"


def test_generate_kcl_without_cloud_returns_503():
    if kcl_mod.AVAILABLE:
        pytest.skip("gen3d-cloud is present; the 503 stub path does not apply")
    r = client.post("/v1/generate", json={
        "prompt": "a small box", "tier": "draft", "engine": "kcl"})
    assert r.status_code == 503
