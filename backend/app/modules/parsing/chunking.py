from __future__ import annotations

import re
from collections.abc import Iterable

from app.modules.parsing.schemas import ParserChunk

MAX_CHUNK_CHARS = 3000
MAX_TABLE_ROWS_PER_CHUNK = 25
MAX_CODE_LINES_PER_CHUNK = 80


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def estimate_tokens(text: str) -> int:
    clean = text.strip()
    if not clean:
        return 0
    return max(1, len(clean) // 4)


def build_search_text(*parts: str | None) -> str:
    return "\n".join(part.strip() for part in parts if part and part.strip())


def preview_text(text: str, *, limit: int = 2000) -> str:
    clean = text.strip()
    if len(clean) <= limit:
        return clean
    return f"{clean[:limit].rstrip()}..."


def chunk_text_by_lines(
    lines: list[str],
    *,
    chunk_type: str,
    title_path: str | None = None,
    max_lines: int = 80,
    max_chars: int = MAX_CHUNK_CHARS,
    quality: str = "normal",
    metadata: dict | None = None,
) -> list[ParserChunk]:
    chunks: list[ParserChunk] = []
    current: list[tuple[int, str]] = []
    current_chars = 0

    def flush() -> None:
        nonlocal current, current_chars
        while current and not current[0][1].strip():
            current = current[1:]
        while current and not current[-1][1].strip():
            current = current[:-1]
        if not current:
            current_chars = 0
            return
        content = "\n".join(line for _, line in current).strip()
        if content:
            chunks.append(
                ParserChunk(
                    chunk_type=chunk_type,
                    title_path=title_path,
                    content=content,
                    line_start=current[0][0],
                    line_end=current[-1][0],
                    quality=quality,
                    metadata=metadata,
                )
            )
        current = []
        current_chars = 0

    for line_no, line in enumerate(lines, start=1):
        current.append((line_no, line))
        current_chars += len(line) + 1
        if len(current) >= max_lines or current_chars >= max_chars:
            flush()
        elif not line.strip() and current_chars >= max_chars // 2:
            flush()
    flush()
    return chunks


def chunk_paragraphs(
    paragraphs: Iterable[tuple[int | None, int | None, str, str | None]],
    *,
    chunk_type: str,
    quality: str = "normal",
) -> list[ParserChunk]:
    chunks: list[ParserChunk] = []
    for line_start, line_end, content, title_path in paragraphs:
        stripped = content.strip()
        if not stripped:
            continue
        if len(stripped) <= MAX_CHUNK_CHARS:
            chunks.append(
                ParserChunk(
                    chunk_type=chunk_type,
                    title_path=title_path,
                    content=stripped,
                    line_start=line_start,
                    line_end=line_end,
                    quality=quality,
                )
            )
            continue

        lines = stripped.splitlines()
        split_chunks = chunk_text_by_lines(
            lines,
            chunk_type=chunk_type,
            title_path=title_path,
            max_lines=50,
            max_chars=MAX_CHUNK_CHARS,
            quality=quality,
        )
        for split in split_chunks:
            if line_start and split.line_start:
                split.line_start = line_start + split.line_start - 1
            if line_start and split.line_end:
                split.line_end = line_start + split.line_end - 1
            chunks.append(split)
    return chunks

