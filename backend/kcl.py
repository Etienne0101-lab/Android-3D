"""Thin wrapper over gen3d-cloud/kcl.py (sibling-owned).

Re-exports list_templates, render_template, lint_kcl,
execute_kcl_fallback and prompt_to_kcl. If gen3d-cloud/ is not present
yet, list_templates() returns [] and the other functions raise
RuntimeError("gen3d-cloud not available") — the backend degrades instead
of failing to import. No key handling lives here.

Implementation note: the sibling file is loaded by explicit path with
importlib (module name ``gen3d_cloud_kcl``), NOT with ``from kcl import
...`` — a plain import would resolve to this very file (same module
name ``kcl``) and always fall through to the stub.
"""
import importlib.util
import sys
from pathlib import Path

_CLOUD_KCL = Path(__file__).resolve().parents[1] / "gen3d-cloud" / "kcl.py"


def _load_by_path(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    # gen3d-cloud/kcl.py inserts gen3d-cloud/ at sys.path[0] when it
    # executes. Restore sys.path afterwards so later plain `import kcl` /
    # `import kittycad_client` still resolve to THESE backend wrappers
    # (same API, plus AVAILABLE) instead of the sibling files directly.
    saved_path = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = saved_path
    return module


try:
    if not _CLOUD_KCL.is_file():
        raise ImportError("gen3d-cloud/kcl.py not present")
    _cloud = _load_by_path("gen3d_cloud_kcl", _CLOUD_KCL)
    TEMPLATES_DIR = _cloud.TEMPLATES_DIR
    list_templates = _cloud.list_templates
    render_template = _cloud.render_template
    lint_kcl = _cloud.lint_kcl
    execute_kcl_fallback = _cloud.execute_kcl_fallback
    prompt_to_kcl = _cloud.prompt_to_kcl
    AVAILABLE = True
except Exception:
    AVAILABLE = False
    TEMPLATES_DIR = None

    def list_templates():
        return []

    def _unavailable(*args, **kwargs):
        raise RuntimeError("gen3d-cloud not available")

    render_template = _unavailable
    lint_kcl = _unavailable
    execute_kcl_fallback = _unavailable
    prompt_to_kcl = _unavailable


__all__ = [
    "TEMPLATES_DIR",
    "AVAILABLE",
    "list_templates",
    "render_template",
    "lint_kcl",
    "execute_kcl_fallback",
    "prompt_to_kcl",
]
