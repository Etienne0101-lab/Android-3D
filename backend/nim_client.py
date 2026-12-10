"""NVIDIA NIM client — hosted endpoints only, key from environment.

Base: https://integrate.api.nvidia.com/v1
Auth: Authorization: Bearer <NVIDIA_API_KEY>  (key starts nvapi-)

What NIM is actually used for here:
- Chat completions: prompt enrichment -> structured scene tags.
- Image generation: ONLY if NIM_IMAGE_MODEL is set to a model the operator
  has verified on build.nvidia.com. Otherwise disabled.

What NIM is NOT used for: there is no live hosted text-to-3D NIM.
Edify 3D NIM preview ended 2025-06-06. Do not add an Edify endpoint here.
"""
import os
import httpx

BASE_URL = os.environ.get("NIM_BASE_URL", "https://integrate.api.nvidia.com/v1").rstrip("/")
LLM_MODEL = os.environ.get("NIM_LLM_MODEL", "nvidia/llama-3.1-70b-instruct")


def api_key() -> str | None:
    return os.environ.get("NVIDIA_API_KEY") or os.environ.get("NVIDIANIM") or None


def configured() -> bool:
    return bool(api_key())


def enrich_prompt(prompt: str) -> dict:
    """Return structured tags. Falls back to a local enricher when no key.

    Never raises for a missing key — generation must work offline.
    """
    local = _local_enrich(prompt)
    key = api_key()
    if not key:
        return {**local, "source": "local", "nim_used": False}
    try:
        with httpx.Client(timeout=20.0) as client:
            r = client.post(
                f"{BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": LLM_MODEL,
                    "messages": [
                        {"role": "system", "content": (
                            "You enrich 3D-generation prompts. Reply with JSON only: "
                            '{"style": str, "tags": [str], "symmetry": bool, '
                            '"poly_budget": str, "notes": str}')},
                        {"role": "user", "content": prompt},
                    ],
                    "max_tokens": 512, "temperature": 0.3,
                },
            )
            if r.status_code in (401, 403):
                return {**local, "source": "local", "nim_used": False, "nim_error": "unauthorized"}
            if r.status_code == 429:
                return {**local, "source": "local", "nim_used": False, "nim_error": "rate_limited"}
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
            import json as _json
            try:
                parsed = _json.loads(text[text.find("{"):text.rfind("}") + 1])
            except Exception:
                parsed = {}
            out = {**local, **{k: v for k, v in parsed.items() if v}}
            out.update({"source": "nim", "nim_used": True, "model": LLM_MODEL})
            return out
    except Exception as e:  # network / model errors must not kill generation
        return {**local, "source": "local", "nim_used": False, "nim_error": str(e)[:200]}


def _local_enrich(prompt: str) -> dict:
    p = prompt.lower()
    style = "sci-fi" if any(w in p for w in ("space", "sci-fi", "robot", "knight", "drone")) else \
        "fantasy" if any(w in p for w in ("sword", "medieval", "stone", "arch")) else "realistic"
    return {
        "style": style,
        "tags": [w for w in prompt.split() if len(w) > 2][:8],
        "symmetry": "symmetr" in p or "arch" in p,
        "poly_budget": "high",
        "notes": "Local enrichment (no NIM key configured).",
        "original_prompt": prompt,
    }
