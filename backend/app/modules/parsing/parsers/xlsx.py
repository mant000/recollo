from __future__ import annotations

from pathlib import Path

from app.modules.parsing.chunking import MAX_TABLE_ROWS_PER_CHUNK
from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.parsers.base import dependency_missing_result
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult


class XlsxParser(BaseParser):
    name = "xlsx"
    version = "1"
    supported_extensions = {"xlsx"}

    def parse(self, context: ParserContext) -> ParserResult:
        try:
            from openpyxl import load_workbook
        except ImportError:
            return dependency_missing_result(self.name, "openpyxl")

        try:
            workbook = load_workbook(str(context.path), read_only=True, data_only=True)
        except Exception as exc:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="failed",
                text_extractable=False,
                error_message=str(exc),
                warnings=[ParseWarning(code="parse_error", message="XLSX could not be parsed.")],
            )

        chunks: list[ParserChunk] = []
        full_text_parts: list[str] = []
        total_rows = 0
        max_columns = 0

        for sheet in workbook.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            total_rows += len(rows)
            max_columns = max(max_columns, sheet.max_column or 0)
            for start in range(0, len(rows), MAX_TABLE_ROWS_PER_CHUNK):
                block = rows[start : start + MAX_TABLE_ROWS_PER_CHUNK]
                rendered_rows = [render_row(row) for row in block]
                content = "\n".join(row for row in rendered_rows if row.strip()).strip()
                if not content:
                    continue
                full_text_parts.append(f"[{sheet.title}]\n{content}")
                chunks.append(
                    ParserChunk(
                        chunk_type="sheet",
                        title_path=sheet.title,
                        content=content,
                        sheet_name=sheet.title,
                        row_start=start + 1,
                        row_end=start + len(block),
                        column_start=1 if sheet.max_column else None,
                        column_end=sheet.max_column or None,
                        metadata={"sheet_index": workbook.sheetnames.index(sheet.title) + 1},
                    )
                )

        workbook.close()
        if not chunks:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="skipped",
                text_extractable=False,
                title=Path(context.file_name).stem,
                sheet_count=len(workbook.sheetnames),
                row_count=total_rows,
                column_count=max_columns,
                warnings=[ParseWarning(code="empty_workbook", message="Workbook contains no extractable cell values.")],
            )

        return ParserResult(
            parser_name=self.name,
            parser_version=self.version,
            parse_status="succeeded",
            text_extractable=True,
            title=Path(context.file_name).stem,
            full_text="\n\n".join(full_text_parts),
            sheet_count=len(workbook.sheetnames),
            row_count=total_rows,
            column_count=max_columns,
            chunks=chunks,
        )


def render_row(row: tuple[object, ...]) -> str:
    return "\t".join("" if value is None else str(value) for value in row)

