from __future__ import annotations

import base64
from hashlib import sha256


PREFIX = "v1:"


def _key_stream(secret: str, length: int) -> bytes:
    blocks: list[bytes] = []
    counter = 0
    while sum(len(block) for block in blocks) < length:
        blocks.append(sha256(f"{secret}:{counter}".encode("utf-8")).digest())
        counter += 1
    return b"".join(blocks)[:length]


def protect_secret(value: str | None, *, secret: str) -> str | None:
    if value is None:
        return None
    raw = value.encode("utf-8")
    stream = _key_stream(secret, len(raw))
    protected = bytes(item ^ stream[index] for index, item in enumerate(raw))
    return PREFIX + base64.urlsafe_b64encode(protected).decode("ascii")


def reveal_secret(value: str | None, *, secret: str) -> str | None:
    if not value:
        return None
    if not value.startswith(PREFIX):
        return value
    protected = base64.urlsafe_b64decode(value[len(PREFIX) :].encode("ascii"))
    stream = _key_stream(secret, len(protected))
    raw = bytes(item ^ stream[index] for index, item in enumerate(protected))
    return raw.decode("utf-8")
