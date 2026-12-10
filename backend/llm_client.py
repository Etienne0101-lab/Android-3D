"""LLM provider router for Gen3D Studio.

Priority (first configured provider wins; env LLM_PROVIDER can pin one):
  1. deepseek — DeepSeek API, https://api.deepseek.com/v1, model
     deepseek-chat by default. Key from DEEPSEEK_API_KEY / DEEPSEEK.
     This is the primary provider once the "deepseek" secret is set.
  2. nim — NVIDIA NIM, https://integrate.api.nvidia.com/v1.
     Key from NVIDIA_API_KEY / NVIDIANIM.
  3. local — offline enricher, always available, labelled as local.

Pinning: LLM_PROVIDER=deepseek | nim | local. An unknown value falls
through to auto-detection. A pinned provider that is not configured
falls back to the next configured provider rather than failing the job;
provenance records which provider actually ran.
"""
import os

import deepseek_client
import nim_client


def provider_name() -> str:
    pinned = os.environ.get("LLM_PROVIDER", "").strip().lower()
    if pinned in ("deepseek", "nim", "local"):
        if pinned == "deepseek" and deepseek_client.configured():
            return "deepseek"
        if pinned == "nim" and nim_client.configured():
            return "nim"
        if pinned == "local":
            return "local"
        # pinned provider not configured: fall through to auto-detect
    if deepseek_client.configured():
        return "deepseek"
    if nim_client.configured():
        return "nim"
    return "local"


def configured() -> bool:
    return provider_name() != "local"


def enrich_prompt(prompt: str) -> dict:
    name = provider_name()
    if name == "deepseek":
        return deepseek_client.enrich_prompt(prompt)
    if name == "nim":
        return nim_client.enrich_prompt(prompt)
    return deepseek_client._local_enrich(prompt) | {
        "source": "local", "deepseek_used": False, "nim_used": False}
