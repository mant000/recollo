from __future__ import annotations

import ast
import json
import re
from typing import Any


class ModelObjectParseError(ValueError):
    pass


def parse_model_object(content: str) -> dict[str, Any]:
    text = strip_code_fence(content.strip())
    candidates = []
    braced = extract_braced_object(text)
    if braced:
        candidates.append(braced)
    candidates.append(text)

    for candidate in candidates:
        data = try_parse_object(candidate)
        if isinstance(data, dict):
            return data

    line_data = parse_colon_field_block(text)
    if line_data:
        return line_data
    raise ModelObjectParseError("Model output must contain a structured object.")


def strip_code_fence(text: str) -> str:
    if not text.startswith("```"):
        return text
    match = re.search(r"```(?:json|javascript|js|text)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else text


def extract_braced_object(text: str) -> str:
    start = text.find("{")
    if start < 0:
        return ""
    depth = 0
    quote = ""
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {"'", '"'}:
            quote = char
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return text[start:]


def try_parse_object(text: str) -> Any:
    stripped = text.strip()
    if not stripped:
        return None
    for candidate in (stripped, normalize_json_like_object(stripped)):
        try:
            return json.loads(candidate)
        except Exception:
            pass
        try:
            value = ast.literal_eval(candidate)
        except Exception:
            continue
        if isinstance(value, dict):
            return value
    return None


def normalize_json_like_object(text: str) -> str:
    normalized = text.strip()
    normalized = normalized.replace("：", ":")
    normalized = re.sub(r"(?P<prefix>[\{\[,]\s*|\n\s*)(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*:", r'\g<prefix>"\g<key>":', normalized)
    normalized = re.sub(r",\s*([}\]])", r"\1", normalized)
    normalized = re.sub(r"\bTrue\b", "true", normalized)
    normalized = re.sub(r"\bFalse\b", "false", normalized)
    normalized = re.sub(r"\bNone\b", "null", normalized)
    return normalized


def parse_colon_field_block(text: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    current_key = ""
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_key, current_lines
        if not current_key:
            return
        raw = "\n".join(current_lines).strip()
        result[current_key] = parse_scalar_or_collection(raw)
        current_key = ""
        current_lines = []

    for line in text.splitlines():
        match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*[:：]\s*(.*)$", line)
        if match:
            flush()
            current_key = match.group(1)
            current_lines = [match.group(2)]
        elif current_key:
            current_lines.append(line)
    flush()
    return result


def parse_scalar_or_collection(value: str) -> Any:
    text = value.strip().rstrip(",")
    if not text:
        return ""
    parsed = try_parse_object(text)
    if parsed is not None:
        return parsed
    if text.startswith("[") and text.endswith("]"):
        normalized = normalize_json_like_object(text)
        try:
            value = json.loads(normalized)
            if isinstance(value, list):
                return value
        except Exception:
            pass
        try:
            value = ast.literal_eval(text)
            if isinstance(value, list):
                return value
        except Exception:
            pass
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return float(text) if "." in text else int(text)
    if text.lower() in {"true", "false"}:
        return text.lower() == "true"
    if text.lower() in {"null", "none"}:
        return None
    return text.strip('"').strip("'")
