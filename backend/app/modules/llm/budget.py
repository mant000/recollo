from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings


CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")


@dataclass(frozen=True)
class PromptBudget:
    model_context_window: int
    max_output_tokens: int
    available_prompt_tokens: int
    requested_context_tokens: int | None
    safety_margin_tokens: int


def estimate_text_tokens(text: str | None) -> int:
    if not text:
        return 0
    cjk_count = len(CJK_RE.findall(text))
    non_cjk_count = max(len(text) - cjk_count, 0)
    non_cjk_tokens = max(non_cjk_count // 4, 1) if non_cjk_count else 0
    return max(cjk_count + non_cjk_tokens, 1)


def estimate_json_tokens(value: Any) -> int:
    import json

    return estimate_text_tokens(json.dumps(value, ensure_ascii=False))


def estimate_message_tokens(messages: list[dict[str, str]]) -> int:
    total = 0
    for message in messages:
        total += 4
        total += estimate_text_tokens(message.get("role"))
        total += estimate_text_tokens(message.get("content"))
    return total + 2


def get_model_context_window(config: Any | None, settings: Settings) -> int:
    configured = getattr(config, "context_window_tokens", None) if config else None
    if configured:
        return max(int(configured), 1024)
    price_config = getattr(config, "price_config", None) if config else None
    if isinstance(price_config, dict):
        for key in ("context_window_tokens", "context_window", "max_context_tokens"):
            value = price_config.get(key)
            if value:
                return max(int(value), 1024)
    return max(int(settings.default_model_context_window_tokens), 1024)


def get_model_max_output_tokens(config: Any | None, settings: Settings, *, context_window: int | None = None) -> int:
    window = context_window or get_model_context_window(config, settings)
    configured = getattr(config, "max_output_tokens", None) if config else None
    if configured:
        return max(min(int(configured), window // 2), 1)
    price_config = getattr(config, "price_config", None) if config else None
    if isinstance(price_config, dict):
        value = price_config.get("max_output_tokens")
        if value:
            return max(min(int(value), window // 2), 1)
    return max(min(int(settings.max_output_tokens), window // 2), 1)


def get_model_max_input_tokens(config: Any | None, settings: Settings, *, fallback: int | None = None) -> int | None:
    configured = getattr(config, "max_input_tokens_per_request", None) if config else None
    if configured:
        return max(int(configured), 1024)
    price_config = getattr(config, "price_config", None) if config else None
    if isinstance(price_config, dict):
        for key in ("max_input_tokens_per_request", "max_message_tokens", "max_input_tokens"):
            value = price_config.get(key)
            if value:
                return max(int(value), 1024)
    if fallback is None:
        return None
    return max(int(fallback), 1024)


def build_prompt_budget(
    *,
    config: Any | None,
    settings: Settings,
    requested_context_tokens: int | None = None,
    requested_output_tokens: int | None = None,
) -> PromptBudget:
    context_window = (
        get_model_context_window(config, settings)
        if config
        else max(int(settings.default_model_context_window_tokens), int(requested_context_tokens or settings.max_context_tokens), 1024)
    )
    max_output = requested_output_tokens or get_model_max_output_tokens(config, settings, context_window=context_window)
    max_output = max(min(int(max_output), context_window // 2), 1)
    safety_margin = max(min(context_window // 20, 4096), 512)
    hard_prompt_limit = max(context_window - max_output - safety_margin, 1)
    if requested_context_tokens:
        available_prompt = min(int(requested_context_tokens), hard_prompt_limit)
    else:
        available_prompt = hard_prompt_limit
    return PromptBudget(
        model_context_window=context_window,
        max_output_tokens=max_output,
        available_prompt_tokens=max(available_prompt, 1),
        requested_context_tokens=requested_context_tokens,
        safety_margin_tokens=safety_margin,
    )


def is_context_limit_error(message: str) -> bool:
    lower = message.lower()
    return any(
        token in lower
        for token in (
            "max message tokens",
            "maximum context length",
            "context length",
            "context window",
            "too many tokens",
            "exceed",
        )
    )
