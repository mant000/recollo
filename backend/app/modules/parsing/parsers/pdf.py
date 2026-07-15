from __future__ import annotations

from pathlib import Path

from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.parsers.base import dependency_missing_result
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult


class PdfParser(BaseParser):
    name = "pdf"
    version = "1"
    supported_extensions = {"pdf"}

    def parse(self, context: ParserContext) -> ParserResult:
        try:
            from pypdf import PdfReader
        except ImportError:
            return dependency_missing_result(self.name, "pypdf")

        try:
            reader = PdfReader(str(context.path))
            chunks: list[ParserChunk] = []
            full_text_parts: list[str] = []
            for page_index, page in enumerate(reader.pages, start=1):
                page_text = (page.extract_text() or "").strip()
                if not page_text:
                    continue
                full_text_parts.append(page_text)
                chunks.append(
                    ParserChunk(
                        chunk_type="page",
                        title_path=Path(context.file_name).stem,
                        content=page_text,
                        page_start=page_index,
                        page_end=page_index,
                        quality="normal",
                    )
                )
        except Exception as exc:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="failed",
                text_extractable=False,
                error_message=str(exc),
                warnings=[ParseWarning(code="parse_error", message="PDF could not be parsed.")],
            )

        page_count = len(reader.pages)
        if not chunks:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="skipped",
                text_extractable=False,
                title=Path(context.file_name).stem,
                page_count=page_count,
                warnings=[
                    ParseWarning(
                        code="scanned_or_empty_pdf",
                        message="PDF has no extractable text; OCR is outside Sprint 3 scope.",
                    )
                ],
            )

        return ParserResult(
            parser_name=self.name,
            parser_version=self.version,
            parse_status="succeeded",
            text_extractable=True,
            title=Path(context.file_name).stem,
            full_text="\n\n".join(full_text_parts),
            page_count=page_count,
            chunks=chunks,
        )

