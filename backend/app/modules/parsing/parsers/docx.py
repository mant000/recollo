from __future__ import annotations

from pathlib import Path

from app.modules.parsing.chunking import chunk_paragraphs
from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.parsers.base import dependency_missing_result
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult


class DocxParser(BaseParser):
    name = "docx"
    version = "1"
    supported_extensions = {"docx"}

    def parse(self, context: ParserContext) -> ParserResult:
        try:
            from docx import Document
        except ImportError:
            return dependency_missing_result(self.name, "python-docx")

        try:
            document = Document(str(context.path))
        except Exception as exc:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="failed",
                text_extractable=False,
                error_message=str(exc),
                warnings=[ParseWarning(code="parse_error", message="DOCX could not be parsed.")],
            )

        outline: list[dict] = []
        heading_stack: list[tuple[int, str]] = []
        title: str | None = None
        paragraphs: list[tuple[int | None, int | None, str, str | None]] = []
        position = 0

        for paragraph in document.paragraphs:
            position += 1
            text = paragraph.text.strip()
            if not text:
                continue
            style_name = paragraph.style.name if paragraph.style else ""
            if style_name.startswith("Heading"):
                level = heading_level(style_name)
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, text))
                outline.append({"level": level, "title": text, "position": position})
                if title is None:
                    title = text
                continue
            title_path = " > ".join(label for _, label in heading_stack) if heading_stack else None
            paragraphs.append((None, None, text, title_path))

        chunks = chunk_paragraphs(paragraphs, chunk_type="paragraph")
        table_chunks: list[ParserChunk] = []
        for table_index, table in enumerate(document.tables, start=1):
            rows: list[str] = []
            for row in table.rows:
                rows.append("\t".join(cell.text.strip() for cell in row.cells))
            content = "\n".join(row for row in rows if row.strip()).strip()
            if content:
                table_chunks.append(
                    ParserChunk(
                        chunk_type="table",
                        title_path=f"Table {table_index}",
                        content=content,
                        row_start=1,
                        row_end=len(rows),
                        metadata={"table_index": table_index},
                    )
                )

        chunks.extend(table_chunks)
        full_text = "\n\n".join(chunk.content for chunk in chunks)
        if not chunks:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="skipped",
                text_extractable=False,
                title=title or Path(context.file_name).stem,
                warnings=[ParseWarning(code="empty_docx", message="DOCX contains no extractable text.")],
            )

        return ParserResult(
            parser_name=self.name,
            parser_version=self.version,
            parse_status="succeeded",
            text_extractable=True,
            title=title or Path(context.file_name).stem,
            outline=outline,
            full_text=full_text,
            row_count=len(chunks),
            chunks=chunks,
        )


def heading_level(style_name: str) -> int:
    digits = "".join(char for char in style_name if char.isdigit())
    if not digits:
        return 1
    return max(1, min(6, int(digits)))

