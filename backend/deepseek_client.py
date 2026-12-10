"""DeepSeek API client — the primary LLM provider for Gen3D Studio.

Official docs: https://api-docs.deepseek.com/
- Base URL: https://api.deepseek.com/v1  (OpenAI-compatible; the /v1 here
  is for OpenAI compatibility, not a model version)
- Endpoint: POST /v1/chat/completions
- Auth: Authorization: Bearer <DEEPSEEK_API_KEY>  (key starts sk-)
- Models: deepseek-chat (default, non-thinking, DeepSeek-V3.2),
  deepseek-reasoner (thinking mode, slower / different cost profile)

Key source — never hardcoded, never logged, never committed:
- env DEEPSEEK_API_KEY (preferred), or env DEEPSEEK (the GitHub repo
  secret is titled "deepseek"; CI passes it as
  DEEPSEEK_API_KEY: ${{ secrets.deepseek }})
- The Android app never holds this key and never calls DeepSeek directly;
  all calls go through this backend.

DeepSeek is an LLM, not a 3D-diffusion service. It is used here for
prompt enrichment / structured scene tags and prompt expansion — the
same job NIM did. Geometry still comes from the procedural path or the
optional self-hosted TRELLIS/Hunyuan worker, and provenance says so.
"""
import json
import os

import httpx

BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"

SYSTEM_PROMPT = (
    "You enrich 3D-generation prompts. Reply with JSON only: "
    '{"style": str, "tags": [str], "symmetry": bool, '
    '"poly_budget": str, "notes": str, '
    '"expanded_prompt": str, "negative_prompt": str}'
)


def api_key() -> str | None:
    return os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("DEEPSEEK") or None


def configured() -> bool:
    return bool(api_key())


def model() -> str:
    return os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL)


def enrich_prompt(prompt: str) -> dict:
    """Enrich a prompt via DeepSeek. Falls back to local on any failure.

    Never raises for a missing key or a failed call — generation must
    work offline, labelled as local.
    """
    local = _local_enrich(prompt)
    key = api_key()
    if not key:
        return {**local, "source": "local", "deepseek_used": False}
    try:
        with httpx.Client(timeout=25.0) as client:
            r = client.post(
                f"{BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": model(),
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    "max_tokens": 512,
                    "temperature": 0.3,
                },
            )
            if r.status_code in (401, 403):
                return {**local, "source": "local", "deepseek_used": False,
                        "deepseek_error": "unauthorized"}
            if r.status_code == 429:
                return {**local, "source": "local", "deepseek_used": False,
                        "deepseek_error": "rate_limited"}
            r.raise_for_status()
            data = r.json()
            text = data["choices"][0]["message"]["content"] or ""
            try:
                parsed = json.loads(text[text.find("{"): text.rfind("}") + 1])
            except Exception:
                parsed = {}
            out = {**local, **{k: v for k, v in parsed.items() if v}}
            out.update({"source": "deepseek", "deepseek_used": True,
                        "model": model()})
            return out
    except Exception as e:  # network / model errors must not kill generation
        return {**local, "source": "local", "deepseek_used": False,
                "deepseek_error": str(e)[:200]}


def _local_enrich(prompt: str) -> dict:
    p = prompt.lower()
    style = "sci-fi" if any(w in p for w in ("space", "sci-fi", "robot", "knight", "drone")) else \
        "fantasy" if any(w in p for w in ("sword", "medieval", "stone", "arch")) else "realistic"
    return {
        "style": style,
        "tags": [w for w in prompt.split() if len(w) > 2][:8],
        "symmetry": "symmetr" in p or "arch" in p,
        "poly_budget": "high",
        "notes": "Local enrichment (no DeepSeek key configured).",
        "expanded_prompt": prompt,
        "negative_prompt": "blurry, low-poly, broken geometry, floating parts",
        "original_prompt": prompt,
    }
