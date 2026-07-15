from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.modules.parsing.chunking import estimate_tokens


class LLMProviderError(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class LLMCallResult:
    content: str
    provider: str
    model: str
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    token_is_estimated: bool
    raw_response: dict[str, Any] | None = None


class BaseAdapter:
    provider: str

    def chat(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int = 64,
        timeout_seconds: float = 30000.0,
    ) -> LLMCallResult:
        raise NotImplementedError


def _estimate_message_tokens(messages: list[dict[str, str]]) -> int:
    return sum(estimate_tokens(message.get("content", "")) for message in messages)


class OpenAICompatibleAdapter(BaseAdapter):
    provider = "openai_compatible"

    def chat(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int = 64,
        timeout_seconds: float = 30000.0,
    ) -> LLMCallResult:
        url = base_url.rstrip("/")
        if not url.endswith("/chat/completions"):
            url = f"{url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMProviderError("provider_timeout", "Model provider timed out.") from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError("provider_unreachable", str(exc)) from exc
        latency_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code >= 400:
            raise LLMProviderError(
                "provider_http_error",
                _error_message(response),
                status_code=response.status_code,
            )
        data = response.json()
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        content = str(message.get("content") or choice.get("text") or "")
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or 0)
        estimated = False
        if total_tokens <= 0:
            estimated = True
            prompt_tokens = _estimate_message_tokens(messages)
            completion_tokens = estimate_tokens(content)
            total_tokens = prompt_tokens + completion_tokens
        return LLMCallResult(
            content=content,
            provider=self.provider,
            model=model,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            token_is_estimated=estimated,
            raw_response=data,
        )


class DoubaoAdapter(OpenAICompatibleAdapter):
    provider = "doubao"

    def chat(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int = 64,
        timeout_seconds: float = 30000.0,
    ) -> LLMCallResult:
        normalized = base_url.rstrip("/")
        if normalized.endswith("/api"):
            normalized = f"{normalized}/v3"
        return super().chat(
            base_url=normalized,
            api_key=api_key,
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
        )


class OllamaAdapter(BaseAdapter):
    provider = "ollama"

    def chat(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int = 64,
        timeout_seconds: float = 30000.0,
    ) -> LLMCallResult:
        url = base_url.rstrip("/")
        if not url.endswith("/api/chat"):
            url = f"{url}/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"num_predict": max_tokens},
        }
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                response = client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMProviderError("provider_timeout", "Ollama provider timed out.") from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError("provider_unreachable", str(exc)) from exc
        latency_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code >= 400:
            raise LLMProviderError(
                "provider_http_error",
                _error_message(response),
                status_code=response.status_code,
            )
        data = response.json()
        message = data.get("message") or {}
        content = str(message.get("content") or data.get("response") or "")
        prompt_tokens = int(data.get("prompt_eval_count") or 0)
        completion_tokens = int(data.get("eval_count") or 0)
        estimated = False
        if prompt_tokens + completion_tokens <= 0:
            estimated = True
            prompt_tokens = _estimate_message_tokens(messages)
            completion_tokens = estimate_tokens(content)
        return LLMCallResult(
            content=content,
            provider=self.provider,
            model=model,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            token_is_estimated=estimated,
            raw_response=data,
        )


def get_adapter(provider: str) -> BaseAdapter:
    if provider == "openai_compatible":
        return OpenAICompatibleAdapter()
    if provider == "doubao":
        return DoubaoAdapter()
    if provider == "ollama":
        return OllamaAdapter()
    raise LLMProviderError("unsupported_provider", f"Unsupported provider: {provider}")


def _error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:500] or f"HTTP {response.status_code}"
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or error)
    return str(error or data)[:500]
