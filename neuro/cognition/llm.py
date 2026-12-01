"""neuro.cognition.llm — минимальный клиент GLM (Z.ai) для планирования.

OpenAI-совместимый chat completions через urllib (только stdlib).
Ключ: переменная окружения ZAI_API_KEY или файл data/llm_key.txt.
Ключ НИКОГДА не попадает в события, логи и тексты ошибок.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError

from neuro.paths import project_root

DEFAULT_BASE_URL = "https://api.z.ai/api/paas/v4"
DEFAULT_MODEL = "glm-4.6"
DEFAULT_TIMEOUT = 90


class LLMAPIError(RuntimeError):
    """Ключ/сеть/ответ API — чистая ошибка без секретов."""


def _read_key_file(path: Path) -> dict:
    """Файл ключа: строка 1 — ключ; строка 2 — base_url (опц.);
    строка 3 — model (опц.). Два типа ключей Z.ai — два адреса:
    обычный API -> api.z.ai/api/paas/v4,
    Coding Plan -> api.z.ai/api/coding/paas/v4."""
    config: dict = {}
    lines = [line.strip() for line in
             path.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.strip().startswith("#")]
    if lines:
        config["key"] = lines[0]
    if len(lines) > 1:
        config["base_url"] = lines[1]
    if len(lines) > 2:
        config["model"] = lines[2]
    return config


def _load_config(explicit: dict, key_file: Path | None) -> dict:
    """Приоритет: явные аргументы > env > файл ключа > умолчания."""
    config = {
        "key": explicit.get("key") or os.environ.get("ZAI_API_KEY"),
        "base_url": explicit.get("base_url")
        or os.environ.get("ZAI_BASE_URL"),
        "model": explicit.get("model") or os.environ.get("ZAI_MODEL"),
    }
    if key_file and key_file.exists():
        from_file = _read_key_file(key_file)
        for slot in ("key", "base_url", "model"):
            if not config.get(slot) and from_file.get(slot):
                config[slot] = from_file[slot]
    if not config.get("key"):
        raise LLMAPIError(
            "LLM key not found: set ZAI_API_KEY env var "
            "or create data/llm_key.txt: line 1 = key, "
            "line 2 = base_url, line 3 = model")
    return config


def _http_post(url: str, headers: dict, payload: dict, timeout: int):
    """Транспорт по умолчанию: urllib POST -> (status, body_text)."""
    data = json.dumps(payload).encode("utf-8")
    req = urlrequest.Request(url, data=data, headers=headers, method="POST")
    try:
        with urlrequest.urlopen(req, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except (URLError, OSError, TimeoutError) as exc:
        raise LLMAPIError(f"LLM API connection failed: {exc}") from exc


class GLMClient:
    """Клиент chat completions. transport инъецируется в тестах:
    callable(url, headers, payload, timeout) -> (status, body_text)."""

    def __init__(self, key: str | None = None, base_url: str | None = None,
                 model: str | None = None, transport=None,
                 key_file: Path | None = None,
                 timeout: int = DEFAULT_TIMEOUT) -> None:
        config = _load_config(
            {"key": key, "base_url": base_url, "model": model}, key_file)
        self.key = config["key"]
        self.base_url = (config.get("base_url")
                         or DEFAULT_BASE_URL).rstrip("/")
        self.model = config.get("model") or DEFAULT_MODEL
        self.timeout = timeout
        self._transport = transport or _http_post

    def chat(self, messages: list[dict],
             *, temperature: float = 0.2,
             max_tokens: int | None = None) -> str:
        """max_tokens — предел ответа вместе с размышлениями: без него
        разговорная модель, ушедшая в круг <think>, генерирует до
        таймаута (живой прогон 2026-12-01: 1701 токен размышлений за две
        минуты на просьбе, к которой у неё не было готового ответа)."""
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.key}",
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        status, body = self._transport(url, headers, payload, self.timeout)
        if status != 200:
            raise LLMAPIError(f"LLM API returned {status}: {body[:200]}")
        try:
            content = json.loads(body)["choices"][0]["message"]["content"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise LLMAPIError(
                f"LLM API returned unexpected payload: {exc}") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMAPIError("LLM API returned empty content")
        return content
