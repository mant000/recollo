from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.parsers.base import dependency_missing_result
from app.modules.parsing.parsers.text import read_text_file
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult


class JsonYamlParser(BaseParser):
    name = "structured"
    version = "1"
    supported_extensions = {"json", "yaml", "yml"}

    def parse(self, context: ParserContext) -> ParserResult:
        text, encoding = read_text_file(context.path)
        if not text.strip():
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="skipped",
                text_extractable=False,
                warnings=[ParseWarning(code="empty_structured_file", message="The file is empty.")],
            )

        try:
            if context.extension == "json":
                parsed = json.loads(text)
                parser_name = "json"
            else:
                try:
                    import yaml
                except ImportError:
                    return dependency_missing_result("yaml", "PyYAML")
                parsed = yaml.safe_load(text)
                parser_name = "yaml"
        except Exception as exc:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="failed",
                text_extractable=False,
                error_message=str(exc),
                warnings=[ParseWarning(code="parse_error", message="Structured file could not be parsed.")],
            )

        chunks = structured_chunks(parsed, text, encoding=encoding)
        full_text = "\n".join(chunk.content for chunk in chunks) if chunks else text
        return ParserResult(
            parser_name=parser_name,
            parser_version=self.version,
            parse_status="succeeded" if chunks else "skipped",
            text_extractable=bool(chunks),
            title=Path(context.file_name).stem,
            full_text=full_text,
            row_count=len(text.splitlines()),
            chunks=chunks,
            warnings=[] if chunks else [ParseWarning(code="empty_structured_values", message="No scalar values were found.")],
        )


def structured_chunks(value: Any, original_text: str, *, encoding: str) -> list[ParserChunk]:
    chunks: list[ParserChunk] = []
    lines = original_text.splitlines()

    def find_line(label: str) -> int | None:
        needle = str(label).strip('"')
        for index, line in enumerate(lines, start=1):
            if needle and needle in line:
                return index
        return None

    def walk(node: Any, path: list[str]) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                walk(child, [*path, str(key)])
        elif isinstance(node, list):
            for index, child in enumerate(node):
                walk(child, [*path, f"[{index}]"])
        elif node is not None:
            title_path = ".".join(path) if path else "$"
            content = f"{title_path}: {node}"
            line_no = find_line(path[-1] if path else str(node))
            chunks.append(
                ParserChunk(
                    chunk_type="metadata",
                    title_path=title_path,
                    content=content,
                    line_start=line_no,
                    line_end=line_no,
                    quality="normal",
                    metadata={"path": path, "encoding": encoding},
                )
            )

    walk(value, [])
    return chunks

