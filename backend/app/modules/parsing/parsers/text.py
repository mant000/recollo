from __future__ import annotations

from pathlib import Path

from app.modules.parsing.chunking import MAX_CODE_LINES_PER_CHUNK
from app.modules.parsing.chunking import chunk_paragraphs
from app.modules.parsing.chunking import chunk_text_by_lines
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult
from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext


CODE_EXTENSIONS = {
    "py",
    "js",
    "ts",
    "tsx",
    "jsx",
    "java",
    "go",
    "rs",
    "c",
    "h",
    "cpp",
    "hpp",
    "cs",
    "php",
    "rb",
    "swift",
    "kt",
    "kts",
    "sql",
    "sh",
    "ps1",
    "bat",
    "cmd",
    "html",
    "css",
    "scss",
    "xml",
    "toml",
    "ini",
}


class TextParser(BaseParser):
    name = "text"
    version = "1"
    supported_extensions = {"txt", "md", "markdown", *CODE_EXTENSIONS}

    def parse(self, context: ParserContext) -> ParserResult:
        text, encoding = read_text_file(context.path)
        if not text.strip():
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="skipped",
                text_extractable=False,
                full_text="",
                warnings=[
                    ParseWarning(
                        code="empty_text",
                        message="The file does not contain extractable text.",
                    )
                ],
            )

        if context.extension in {"md", "markdown"}:
            chunks, outline, title = parse_markdown(text)
            parser_name = "markdown"
        elif context.extension in CODE_EXTENSIONS:
            chunks = chunk_text_by_lines(
                text.splitlines(),
                chunk_type="code",
                max_lines=MAX_CODE_LINES_PER_CHUNK,
                metadata={"language": context.extension, "encoding": encoding},
            )
            outline = None
            title = Path(context.file_name).stem
            parser_name = "code"
        else:
            chunks = parse_plain_text(text)
            outline = None
            title = Path(context.file_name).stem
            parser_name = self.name

        for chunk in chunks:
            chunk.metadata = {**(chunk.metadata or {}), "encoding": encoding}

        return ParserResult(
            parser_name=parser_name,
            parser_version=self.version,
            parse_status="succeeded",
            text_extractable=True,
            title=title,
            outline=outline,
            full_text=text,
            row_count=len(text.splitlines()),
            chunks=chunks,
        )


def read_text_file(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def parse_plain_text(text: str) -> list[ParserChunk]:
    paragraphs: list[tuple[int | None, int | None, str, str | None]] = []
    current: list[str] = []
    start_line: int | None = None
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line.strip():
            if start_line is None:
                start_line = line_no
            current.append(line)
            continue
        if current:
            paragraphs.append((start_line, line_no - 1, "\n".join(current), None))
            current = []
            start_line = None
    if current:
        paragraphs.append((start_line, start_line + len(current) - 1 if start_line else None, "\n".join(current), None))
    return chunk_paragraphs(paragraphs, chunk_type="paragraph")


def parse_markdown(text: str) -> tuple[list[ParserChunk], list[dict], str | None]:
    lines = text.splitlines()
    outline: list[dict] = []
    heading_stack: list[tuple[int, str]] = []
    title: str | None = None
    paragraphs: list[tuple[int | None, int | None, str, str | None]] = []
    current: list[str] = []
    start_line: int | None = None

    def current_title_path() -> str | None:
        if not heading_stack:
            return None
        return " > ".join(label for _, label in heading_stack)

    def flush(end_line: int) -> None:
        nonlocal current, start_line
        if current:
            paragraphs.append((start_line, end_line, "\n".join(current), current_title_path()))
            current = []
            start_line = None

    for line_no, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("#"):
            marker, _, label = stripped.partition(" ")
            if marker and set(marker) == {"#"} and 1 <= len(marker) <= 6 and label.strip():
                flush(line_no - 1)
                level = len(marker)
                heading = label.strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, heading))
                outline.append({"level": level, "title": heading, "line": line_no})
                if title is None:
                    title = heading
                continue

        if stripped:
            if start_line is None:
                start_line = line_no
            current.append(line)
        else:
            flush(line_no - 1)
    flush(len(lines))

    chunks = chunk_paragraphs(paragraphs, chunk_type="paragraph")
    return chunks, outline, title

