"""OpenRouter chat completions. Resolve credentials only in the calling process."""

from __future__ import annotations

import os

import httpx

from porcaria import paths
from porcaria.config.schema import OpenRouterCfg


class OpenRouterError(RuntimeError):
    """Safe to include in an RPC error, daemon log or desktop notification."""


def _read_key(cfg: OpenRouterCfg) -> str:
    path = paths.openrouter_key_file()
    try:
        key = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        # An explicit file override must never silently select a different key.
        if os.environ.get("OPENROUTER_API_KEY_FILE"):
            raise OpenRouterError(f"OpenRouter key file missing: {path}") from None
        key = os.environ.get(cfg.api_key_env, "").strip()
        if not key:
            raise OpenRouterError(
                f"Put your OpenRouter key in {path} or set {cfg.api_key_env}"
            ) from None
    except (OSError, UnicodeError):
        raise OpenRouterError(f"Cannot read OpenRouter key file: {path}") from None
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise OpenRouterError("Expected a single nonempty OpenRouter key")
    return key


def key_configured(cfg: OpenRouterCfg) -> bool:
    """Local readiness only. Never contact a provider on the status timer."""
    try:
        _read_key(cfg)
    except OpenRouterError:
        return False
    return True


class OpenRouterClient:
    name = "openrouter"

    def __init__(self, cfg: OpenRouterCfg, *, timeout: float = 30.0) -> None:
        self._cfg = cfg
        self._client = httpx.Client(
            base_url=cfg.base_url,
            timeout=httpx.Timeout(timeout, connect=5.0),
            limits=httpx.Limits(keepalive_expiry=60.0),
        )

    def chat(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.0,
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        payload = {
            "model": model or self._cfg.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "provider": {"sort": "latency", "zdr": True},
            "reasoning": {"enabled": False},
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        # Read on each call so rotation works without restarting the daemon.
        key = _read_key(self._cfg)
        try:
            response = self._client.post(
                "/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            )
        except httpx.TimeoutException:
            raise OpenRouterError("OpenRouter request timed out") from None
        except httpx.HTTPError:
            raise OpenRouterError("Could not reach OpenRouter") from None

        # Upstream error bodies may contain prompts or credentials.
        if not response.is_success:
            hint = {
                401: "check the API key",
                402: "check the credit balance or API key limit",
                429: "rate limited",
            }.get(response.status_code, "request failed")
            raise OpenRouterError(f"OpenRouter HTTP {response.status_code}: {hint}")
        try:
            data = response.json()
            if data.get("error"):
                raise OpenRouterError("OpenRouter returned an error")
            choice = data["choices"][0]
            # Never execute partial commands or replace a transcript with truncated text.
            if choice.get("error") or choice.get("finish_reason") not in (None, "stop"):
                raise OpenRouterError("Incomplete OpenRouter response")
            content = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise OpenRouterError("Invalid OpenRouter response") from None
        if not isinstance(content, str) or not content.strip():
            raise OpenRouterError("Empty OpenRouter response")
        return content.strip()

    def health(self) -> bool:
        return key_configured(self._cfg)

    def close(self) -> None:
        self._client.close()
