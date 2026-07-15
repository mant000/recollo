from __future__ import annotations

import csv
from io import StringIO
from pathlib import Path

from app.modules.parsing.chunking import MAX_TABLE_ROWS_PER_CHUNK
from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.parsers.text import read_text_file
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult


class CsvParser(BaseParser):
    name = "csv"
    version = "1"
    supported_extensions = {"csv", "tsv"}

    def parse(self, context: ParserContext) -> ParserResult:
        text, encoding = read_text_file(context.path)
        if not text.strip():
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="skipped",
                text_extractable=False,
                warnings=[ParseWarning(code="empty_table", message="The table file is empty.")],
            )

        delimiter = "\t" if context.extension == "tsv" else ","
        reader = csv.reader(StringIO(text), delimiter=delimiter)
        rows = list(reader)
        if not rows:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="skipped",
                text_extractable=False,
                warnings=[ParseWarning(code="empty_table", message="The table file is empty.")],
            )

        chunks: list[ParserChunk] = []
        max_columns = max((len(row) for row in rows), default=0)
        header = rows[0] if rows else []
        for start in range(0, len(rows), MAX_TABLE_ROWS_PER_CHUNK):
            block = rows[start : start + MAX_TABLE_ROWS_PER_CHUNK]
            content = "\n".join(delimiter.join(cell for cell in row) for row in block)
            chunks.append(
                ParserChunk(
                    chunk_type="table",
                    title_path=Path(context.file_name).stem,
                    content=content,
                    line_start=start + 1,
                    line_end=start + len(block),
                    row_start=start + 1,
                    row_end=start + len(block),
                    column_start=1 if max_columns else None,
                    column_end=max_columns or None,
                    metadata={"header": header, "encoding": encoding, "delimiter": delimiter},
                )
            )

        return ParserResult(
            parser_name=self.name,
            parser_version=self.version,
            parse_status="succeeded",
            text_extractable=True,
            title=Path(context.file_name).stem,
            full_text=text,
            row_count=len(rows),
            column_count=max_columns,
            chunks=chunks,
        )

