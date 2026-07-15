from dataclasses import dataclass
from pathlib import Path

from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserResult


@dataclass(frozen=True)
class ParserContext:
    path: Path
    file_name: str
    extension: str
    mime_type: str | None = None


class BaseParser:
    name = "base"
    version = "1"
    supported_extensions: set[str] = set()

    def parse(self, context: ParserContext) -> ParserResult:
        raise NotImplementedError


def dependency_missing_result(parser_name: str, dependency: str) -> ParserResult:
    return ParserResult(
        parser_name=parser_name,
        parse_status="skipped",
        text_extractable=False,
        warnings=[
            ParseWarning(
                code="dependency_missing",
                message=f"{dependency} is required to parse this file type.",
                details={"dependency": dependency},
            )
        ],
    )

