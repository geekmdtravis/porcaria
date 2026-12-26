from __future__ import annotations

import json

import httpx
import pytest

from porcaria import paths, providers
from porcaria.config import load_config
from porcaria.llm.base import LLMProvider
from porcaria.llm.openrouter import OpenRouterError


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    providers.reset_cache()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    for name in ("OPENROUTER_API_KEY", "OPENROUTER_API_KEY_FILE", "PORCARIA_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    yield
    providers.reset_cache()


@pytest.fixture
def cfg(tmp_path):
    return load_config(user_file=tmp_path / "absent")


@pytest.fixture
def requests(monkeypatch):
    calls = []

    def handle(self, request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": " Corrected. "}, "finish_reason": "stop"}]},
        )

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    return calls


def test_request_and_rotation(cfg, tmp_path, requests, monkeypatch):
    path = tmp_path / "openrouter/api-key"
    assert paths.openrouter_key_file() == path
    path.parent.mkdir()
    path.write_text(" test-key\n")
    monkeypatch.setenv("OPENROUTER_API_KEY", "lower-priority")
    assert "openrouter" in providers.list_llm()
    llm = providers.get_llm(cfg, "openrouter")
    assert isinstance(llm, LLMProvider)
    assert llm.health()
    assert not requests
    assert llm.chat("system", "user", temperature=0.3, max_tokens=42) == "Corrected."
    req = requests.pop()
    assert req.method == "POST"
    assert str(req.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert req.headers["Authorization"] == "Bearer test-key"
    assert json.loads(req.content) == {
        "model": "deepseek/deepseek-v4.1-flash-1214",
        "messages": [{"role": "system", "content": "system"}, {"role": "user", "content": "user"}],
        "temperature": 0.3,
        "max_tokens": 42,
        "provider": {"sort": "latency", "zdr": True},
        "reasoning": {"enabled": False},
    }
    assert "test-key" not in cfg.model_dump_json()
    path.write_text("replacement")
    assert providers.get_llm(cfg, "openrouter") is llm
    llm.chat("s", "u", model="another/model")
    req = requests.pop()
    assert req.headers["Authorization"] == "Bearer replacement"
    assert json.loads(req.content)["model"] == "another/model"
    assert "max_tokens" not in json.loads(req.content)
    cfg.llm.openrouter.model = "configured/model"
    assert providers.get_llm(cfg, "openrouter") is not llm
    providers.reset_cache()
    assert llm._client.is_closed


def test_key_file_override_and_legacy_env(cfg, monkeypatch, requests, tmp_path):
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert paths.openrouter_key_file() == tmp_path / ".config/openrouter/api-key"
    cfg.llm.openrouter.api_key_env = "TEST_OPENROUTER_KEY"
    monkeypatch.setenv("TEST_OPENROUTER_KEY", "from-env")
    llm = providers.get_llm(cfg, "openrouter")
    llm.chat("s", "u")
    assert requests.pop().headers["Authorization"] == "Bearer from-env"
    path = tmp_path / "custom-key"
    monkeypatch.setenv("OPENROUTER_API_KEY_FILE", str(path))
    with pytest.raises(OpenRouterError, match="missing"):
        llm.chat("s", "u")
    assert not requests
    path.write_text("override\n")
    llm.chat("s", "u")
    assert requests.pop().headers["Authorization"] == "Bearer override"


@pytest.mark.parametrize("contents", [None, b"", b"  \n", b"malformed-key\nheader", b"\xff"])
def test_invalid_key_never_makes_request(cfg, contents, requests):
    path = paths.openrouter_key_file()
    if contents is not None:
        path.parent.mkdir()
        path.write_bytes(contents)
    llm = providers.get_llm(cfg, "openrouter")
    assert not llm.health()
    with pytest.raises(OpenRouterError, match="OpenRouter") as error:
        llm.chat("s", "u")
    assert "malformed-key" not in str(error.value)
    assert not requests


@pytest.mark.parametrize(
    "result",
    [
        httpx.Response(401, text="private"),
        httpx.Response(402, text="private"),
        httpx.Response(429, text="private"),
        httpx.Response(503, text="private"),
        httpx.Response(200, text="private"),
        httpx.Response(200, json={"error": {"message": "private"}}),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"message": {"content": None}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": " "}}]}),
        httpx.Response(
            200, json={"choices": [{"message": {"content": "private"}, "finish_reason": "length"}]}
        ),
        httpx.ReadTimeout("private"),
        httpx.ConnectError("private"),
    ],
)
def test_errors_never_echo_private_content(cfg, monkeypatch, result):
    def handle(self, request):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setenv("OPENROUTER_API_KEY", "private")
    llm = providers.get_llm(cfg, "openrouter")
    with pytest.raises(OpenRouterError, match="OpenRouter") as error:
        llm.chat("system", "private")
    assert "private" not in str(error.value)
