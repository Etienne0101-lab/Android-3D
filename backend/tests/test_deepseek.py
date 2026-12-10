import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import deepseek_client
import llm_client


def _fake_response(content):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"choices": [{"message": {"content": content}}]}
    return r


def test_no_key_falls_back_to_local(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIANIM", raising=False)
    assert not deepseek_client.configured()
    assert llm_client.provider_name() == "local"
    out = llm_client.enrich_prompt("armored space knight")
    assert out["source"] == "local"
    assert out["style"] == "sci-fi"


def test_deepseek_enrich_parses_json(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-not-real")
    monkeypatch.delenv("DEEPSEEK", raising=False)
    assert llm_client.provider_name() == "deepseek"
    payload = ('{"style": "sci-fi", "tags": ["knight", "cerulean"], '
               '"symmetry": false, "poly_budget": "high", '
               '"expanded_prompt": "armored space knight, worn cerulean plating", '
               '"negative_prompt": "blurry"}')
    fake_client = MagicMock()
    fake_client.__enter__.return_value.post.return_value = _fake_response(payload)
    with patch("deepseek_client.httpx.Client", return_value=fake_client):
        out = deepseek_client.enrich_prompt("armored space knight")
    assert out["source"] == "deepseek"
    assert out["deepseek_used"] is True
    assert out["model"] == "deepseek-chat"
    assert "knight" in out["tags"]
    # The key itself must never appear in the output.
    assert "sk-test-not-real" not in str(out)


def test_deepseek_unauthorized_falls_back(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-not-real")
    r = MagicMock()
    r.status_code = 401
    fake_client = MagicMock()
    fake_client.__enter__.return_value.post.return_value = r
    with patch("deepseek_client.httpx.Client", return_value=fake_client):
        out = deepseek_client.enrich_prompt("test")
    assert out["source"] == "local"
    assert out["deepseek_error"] == "unauthorized"


def test_nim_is_fallback_when_no_deepseek(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test-not-real")
    assert llm_client.provider_name() == "nim"


def test_deepseek_beats_nim_when_both_set(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test-not-real")
    assert llm_client.provider_name() == "deepseek"
