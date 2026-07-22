from __future__ import annotations

import base64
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
    response_id: str | None = None
    response_status: str | None = None
    raw_response: dict[str, Any] | None = None


class BaseAdapter:
    provider: str

    def chat(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int | None = 64,
        temperature: float | None = None,
        timeout_seconds: float = 30000.0,
    ) -> LLMCallResult:
        raise NotImplementedError

    def respond(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        input_items: list[dict[str, Any]],
        previous_response_id: str | None = None,
        max_tokens: int | None = 64,
        temperature: float | None = None,
        store: bool = True,
        timeout_seconds: float = 30000.0,
    ) -> LLMCallResult:
        raise LLMProviderError("unsupported_api_protocol", f"Provider {self.provider} does not support Responses API.")

def _extract_text_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if "text" in content:
            return _extract_text_content(content["text"])
        if "content" in content:
            return _extract_text_content(content["content"])
        return ""
    if isinstance(content, (list, tuple)):
        return "".join(_extract_text_content(part) for part in content)
    return ""


def _estimate_message_tokens(messages: list[dict[str, Any]]) -> int:
    return sum(estimate_tokens(_extract_text_content(message.get("content", ""))) for message in messages)


def _estimate_response_input_tokens(input_items: list[dict[str, Any]]) -> int:
    total = 0
    for item in input_items:
        total += estimate_tokens(_extract_text_content(item.get("content", "")))
    return total


class OpenAICompatibleAdapter(BaseAdapter):
    provider = "openai_compatible"

    def chat(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 64,
        temperature: float | None = None,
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
            "messages": [_openai_message(message) for message in messages],
            "max_tokens": max_tokens,
        }
        if temperature is not None:
            payload["temperature"] = temperature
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
        content = _extract_text_content(message.get("content") or choice.get("text") or "")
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
        messages: list[dict[str, Any]],
        max_tokens: int = 64,
        temperature: float | None = None,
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
            temperature=temperature,
            timeout_seconds=timeout_seconds,
        )

    def respond(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        input_items: list[dict[str, Any]],
        previous_response_id: str | None = None,
        max_tokens: int | None = 64,
        temperature: float | None = None,
        store: bool = True,
        timeout_seconds: float = 30000.0,
    ) -> LLMCallResult:
        normalized = base_url.rstrip("/")
        if normalized.endswith("/api"):
            normalized = f"{normalized}/v3"
        url = normalized if normalized.endswith("/responses") else f"{normalized}/responses"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: dict[str, Any] = {
            "model": model,
            "input": input_items,
            "store": store,
        }
        if max_tokens is not None:
            payload["max_output_tokens"] = max_tokens
        if previous_response_id:
            payload["previous_response_id"] = previous_response_id
        if temperature is not None:
            payload["temperature"] = temperature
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
        content = _response_output_text(data)
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or 0)
        estimated = False
        if total_tokens <= 0:
            estimated = True
            prompt_tokens = _estimate_response_input_tokens(input_items)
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
            response_id=str(data.get("id") or "") or None,
            response_status=str(data.get("status") or "") or None,
            raw_response=data,
        )


class OllamaAdapter(BaseAdapter):
    provider = "ollama"

    def chat(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 64,
        temperature: float | None = None,
        timeout_seconds: float = 30000.0,
    ) -> LLMCallResult:
        url = base_url.rstrip("/")
        if not url.endswith("/api/chat"):
            url = f"{url}/api/chat"
        payload = {
            "model": model,
            "messages": [_ollama_message(message) for message in messages],
            "stream": False,
            "options": {"num_predict": max_tokens},
        }
        if temperature is not None:
            payload["options"]["temperature"] = temperature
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
        content = _extract_text_content(message.get("content") or data.get("response") or "")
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


def _openai_message(message: dict[str, Any]) -> dict[str, Any]:
    text = _extract_text_content(message.get("content"))
    image_bytes = message.get("image_bytes")
    if not isinstance(image_bytes, (bytes, bytearray)):
        return {"role": message.get("role"), "content": text}
    return {
        "role": message.get("role"),
        "content": [
            {"type": "text", "text": text},
            {
                "type": "image_url",
                "image_url": {
                    "url": _image_data_url(bytes(image_bytes), message.get("image_mime_type")),
                },
            },
        ],
    }


def _ollama_message(message: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "role": message.get("role"),
        "content": _extract_text_content(message.get("content")),
    }
    image_bytes = message.get("image_bytes")
    if isinstance(image_bytes, (bytes, bytearray)):
        payload["images"] = [base64.b64encode(bytes(image_bytes)).decode("ascii")]
    return payload


def _image_data_url(image_bytes: bytes, mime_type: Any) -> str:
    normalized_mime = mime_type if isinstance(mime_type, str) and mime_type.startswith("image/") else "image/png"
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return f"data:{normalized_mime};base64,{encoded}"


def _error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:500] or f"HTTP {response.status_code}"
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or error)
    return str(error or data)[:500]


def _response_output_text(data: dict[str, Any]) -> str:
    direct = data.get("output_text")
    if isinstance(direct, str):
        return direct
    values: list[str] = []
    for item in data.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "output_text" and isinstance(part.get("text"), str):
                values.append(part["text"])
    return "".join(values)
