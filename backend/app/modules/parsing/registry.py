from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.csv_parser import CsvParser
from app.modules.parsing.parsers.docx import DocxParser
from app.modules.parsing.parsers.image import ImageParser
from app.modules.parsing.parsers.json_yaml import JsonYamlParser
from app.modules.parsing.parsers.pdf import PdfParser
from app.modules.parsing.parsers.pptx import PptxParser
from app.modules.parsing.parsers.text import TextParser
from app.modules.parsing.parsers.video import VideoParser
from app.modules.parsing.parsers.xlsx import XlsxParser


PARSERS: list[BaseParser] = [
    TextParser(),
    CsvParser(),
    ImageParser(),
    JsonYamlParser(),
    DocxParser(),
    PdfParser(),
    XlsxParser(),
    PptxParser(),
    VideoParser(),
]


def get_parser_for_extension(extension: str) -> BaseParser | None:
    normalized = extension.lower().lstrip(".")
    for parser in PARSERS:
        if normalized in parser.supported_extensions:
            return parser
    return None

