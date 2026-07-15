from __future__ import annotations

from pathlib import Path

from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.parsers.base import dependency_missing_result
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult


class PptxParser(BaseParser):
    name = "pptx"
    version = "1"
    supported_extensions = {"pptx"}

    def parse(self, context: ParserContext) -> ParserResult:
        try:
            from pptx import Presentation
        except ImportError:
            return dependency_missing_result(self.name, "python-pptx")

        try:
            presentation = Presentation(str(context.path))
        except Exception as exc:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="failed",
                text_extractable=False,
                error_message=str(exc),
                warnings=[ParseWarning(code="parse_error", message="PPTX could not be parsed.")],
            )

        chunks: list[ParserChunk] = []
        full_text_parts: list[str] = []
        for slide_no, slide in enumerate(presentation.slides, start=1):
            texts: list[str] = []
            for shape in slide.shapes:
                text = getattr(shape, "text", "")
                if text and text.strip():
                    texts.append(text.strip())
            content = "\n".join(texts).strip()
            if not content:
                continue
            title = texts[0].splitlines()[0][:120] if texts else f"Slide {slide_no}"
            full_text_parts.append(f"Slide {slide_no}\n{content}")
            chunks.append(
                ParserChunk(
                    chunk_type="slide",
                    title_path=title,
                    content=content,
                    slide_no=slide_no,
                    metadata={"slide_no": slide_no},
                )
            )

        if not chunks:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="skipped",
                text_extractable=False,
                title=Path(context.file_name).stem,
                slide_count=len(presentation.slides),
                warnings=[ParseWarning(code="empty_presentation", message="Presentation contains no extractable text.")],
            )

        return ParserResult(
            parser_name=self.name,
            parser_version=self.version,
            parse_status="succeeded",
            text_extractable=True,
            title=Path(context.file_name).stem,
            full_text="\n\n".join(full_text_parts),
            slide_count=len(presentation.slides),
            chunks=chunks,
        )

