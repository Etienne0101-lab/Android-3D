"""Thin wrapper over gen3d-cloud/kittycad_client.py (sibling-owned).

Re-exports ZooClient. If gen3d-cloud/ is not present yet, defines a stub
ZooClient whose configured() is False and whose methods raise
RuntimeError("gen3d-cloud not available") — the backend degrades instead
of failing to import. No key handling lives here; the cloud client owns
its own credentials (ZOO_API_TOKEN).

Implementation note: the sibling file is loaded by explicit path with
importlib (module name ``gen3d_cloud_kittycad_client``), NOT with
``from kittycad_client import ...`` — a plain import would resolve to
this very file (same module name ``kittycad_client``) and always fall
through to the stub.

NOTE: the sibling's ZooClient.configured() is an INSTANCE method —
call ZooClient().configured(), not ZooClient.configured(). The stub
below keeps a staticmethod so the stub answers both ways while
gen3d-cloud/ is absent.
"""
import importlib.util
import sys
from pathlib import Path

_CLOUD_CLIENT = Path(__file__).resolve().parents[1] / "gen3d-cloud" / "kittycad_client.py"


def _load_by_path(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


try:
    if not _CLOUD_CLIENT.is_file():
        raise ImportError("gen3d-cloud/kittycad_client.py not present")
    _cloud = _load_by_path("gen3d_cloud_kittycad_client", _CLOUD_CLIENT)
    ZooClient = _cloud.ZooClient
    AVAILABLE = True
except Exception:
    AVAILABLE = False

    class ZooClient:  # type: ignore[no-redef]
        """Stub used only while gen3d-cloud/ is absent. Never claims to work."""

        def __init__(self, *args, **kwargs):
            pass

        @staticmethod
        def configured() -> bool:
            return False

        def _unavailable(self, *args, **kwargs):
            raise RuntimeError("gen3d-cloud not available")

        text_to_cad = _unavailable
        get_text_to_cad = _unavailable
        poll_text_to_cad = _unavailable
        kcl_completions = _unavailable
        file_conversion = _unavailable
        get_async_operation = _unavailable


__all__ = ["ZooClient", "AVAILABLE"]
