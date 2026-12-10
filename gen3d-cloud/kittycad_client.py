"""Zoo (KittyCAD) API client — hosted engine, optional.

Base: https://api.zoo.dev — Bearer ZOO_API_TOKEN from the environment.
The token is NEVER logged and never appears in errors or reports.

All calls are optional: with no token, configured() is False and every
method raises RuntimeError("ZOO_API_TOKEN not configured") instead of
crashing at import. The Zoo geometry engine is hosted/proprietary, not
self-hostable — KCL it returns is source we can execute locally, but
its geometry must be labelled kcl_zoo_hosted, never kcl_local.

Endpoints used (per Zoo API docs):
- POST /ai/text-to-cad/{output_format}   async text-to-CAD; the
  response returns KCL source in a `code` field; `outputs` may be
  absent — callers must handle both.
- GET  /user/text-to-cad/{id}            poll a text-to-CAD operation.
- GET  /async/operations/{id}            generic async-operation poll.
- POST /ml/kcl/completions               KCL completions (beta).
- POST /file/conversion/{src}/{output}   file conversion (async).
- File analysis: /file/mass, /file/volume, /file/surface-area,
  /file/center-of-mass, /file/bounding-box (env-gated; see README).
"""
import base64
import os
import time

import httpx

BASE_URL = "https://api.zoo.dev"

_ANALYSIS_PATHS = {
    "mass": "/file/mass",
    "volume": "/file/volume",
    "surface-area": "/file/surface-area",
    "surface_area": "/file/surface-area",
    "centre-of-mass": "/file/center-of-mass",
    "center-of-mass": "/file/center-of-mass",
    "bounding-box": "/file/bounding-box",
    "bounding_box": "/file/bounding-box",
}

_NOT_CONFIGURED = "ZOO_API_TOKEN not configured"


class ZooClient:
    """Thin sync client for the Zoo API. No token -> configured() False."""

    def __init__(self, api_token: str | None = None, base_url: str = BASE_URL,
                 timeout_s: float = 60.0):
        self.api_token = api_token or os.environ.get("ZOO_API_TOKEN") or None
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.timeout_s = timeout_s

    def configured(self) -> bool:
        return bool(self.api_token)

    def _require(self):
        if not self.api_token:
            raise RuntimeError(_NOT_CONFIGURED)

    def _client(self) -> httpx.Client:
        self._require()
        return httpx.Client(
            base_url=self.base_url, timeout=self.timeout_s,
            headers={"Authorization": f"Bearer {self.api_token}"},
        )

    # -- text-to-CAD ---------------------------------------------------
    def text_to_cad(self, prompt: str, output_format: str = "gltf") -> str:
        """Start an async text-to-CAD job. Returns the operation id."""
        self._require()
        with self._client() as c:
            r = c.post(f"/ai/text-to-cad/{output_format}", json={"prompt": prompt})
            r.raise_for_status()
            data = r.json()
        op_id = data.get("id") or data.get("operation_id") or data.get("operationId")
        if not op_id:
            raise RuntimeError("Zoo text-to-cad response carried no operation id")
        return str(op_id)

    def get_text_to_cad(self, op_id: str) -> dict:
        """Poll a text-to-CAD operation. May contain `code` (KCL source)
        and/or `outputs` (base64 model files); either may be absent."""
        self._require()
        with self._client() as c:
            r = c.get(f"/user/text-to-cad/{op_id}")
            r.raise_for_status()
            return r.json()

    def get_async_operation(self, op_id: str) -> dict:
        self._require()
        with self._client() as c:
            r = c.get(f"/async/operations/{op_id}")
            r.raise_for_status()
            return r.json()

    def poll_text_to_cad(self, op_id: str, timeout_s: float = 300.0) -> dict:
        """Poll until the operation completes/fails or the timeout hits.

        Backoff: 2s, 4s, 8s ... capped at 30s between polls.
        Returns the final operation dict.
        """
        self._require()
        deadline = time.monotonic() + timeout_s
        delay = 2.0
        last: dict = {}
        while True:
            last = self.get_text_to_cad(op_id)
            status = str(last.get("status") or last.get("state") or "").lower()
            if status in ("completed", "complete", "done", "success"):
                return last
            if status in ("failed", "error", "cancelled", "canceled"):
                raise RuntimeError(f"Zoo text-to-cad {op_id} ended with status {status!r}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Zoo text-to-cad {op_id} did not finish within {timeout_s}s")
            time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
            delay = min(delay * 2, 30.0)

    @staticmethod
    def extract_kcl(result: dict) -> str | None:
        """KCL source from a text-to-CAD result, if the `code` field is present."""
        code = result.get("code")
        return code if isinstance(code, str) and code.strip() else None

    @staticmethod
    def extract_outputs(result: dict) -> dict:
        """Decode base64 `outputs` (if any) into {name: bytes}."""
        out = {}
        outputs = result.get("outputs") or result.get("output") or []
        if isinstance(outputs, dict):
            outputs = [outputs]
        for item in outputs:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("filename") or "output"
            data = item.get("data") or item.get("content")
            if isinstance(data, str):
                try:
                    out[name] = base64.b64decode(data)
                except Exception:
                    pass
        return out

    # -- KCL completions (beta) ----------------------------------------
    def kcl_completions(self, prompt: str, prefix: str = "") -> dict:
        self._require()
        with self._client() as c:
            r = c.post("/ml/kcl/completions", json={"prompt": prompt, "prefix": prefix})
            r.raise_for_status()
            return r.json()

    # -- file conversion (async) ---------------------------------------
    def file_conversion(self, src_format: str, output_format: str, data: bytes) -> str:
        """Start a file conversion. Returns the operation id."""
        self._require()
        with self._client() as c:
            r = c.post(
                f"/file/conversion/{src_format}/{output_format}",
                files={"file": ("input." + src_format, data)},
            )
            r.raise_for_status()
            resp = r.json()
        op_id = resp.get("id") or resp.get("operation_id") or resp.get("operationId")
        if not op_id:
            raise RuntimeError("Zoo file-conversion response carried no operation id")
        return str(op_id)

    def poll_file_conversion(self, op_id: str, timeout_s: float = 300.0) -> dict:
        deadline = time.monotonic() + timeout_s
        delay = 2.0
        last: dict = {}
        while True:
            last = self.get_async_operation(op_id)
            status = str(last.get("status") or last.get("state") or "").lower()
            if status in ("completed", "complete", "done", "success"):
                return last
            if status in ("failed", "error", "cancelled", "canceled"):
                raise RuntimeError(f"Zoo file conversion {op_id} ended with status {status!r}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Zoo file conversion {op_id} did not finish within {timeout_s}s")
            time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
            delay = min(delay * 2, 30.0)

    # -- file analysis (env-gated: needs a token) ----------------------
    def file_analysis(self, kind: str, data: bytes) -> dict:
        """Mass / volume / surface-area / centre-of-mass / bounding-box.

        `kind` is mapped to the documented Zoo endpoint path; unknown
        kinds raise ValueError. Requires ZOO_API_TOKEN.
        """
        path = _ANALYSIS_PATHS.get(kind)
        if path is None:
            raise ValueError(f"unknown file-analysis kind: {kind!r} "
                             f"(expected one of {sorted(_ANALYSIS_PATHS)})")
        self._require()
        with self._client() as c:
            r = c.post(path, files={"file": ("input", data)})
            r.raise_for_status()
            return r.json()
