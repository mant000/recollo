from pathlib import Path
from unittest.mock import Mock

from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.parsers.csv_parser import CsvParser
from app.modules.parsing.parsers.docx import DocxParser
from app.modules.parsing.parsers.image import ImageParser
from app.modules.parsing.parsers.json_yaml import JsonYamlParser
from app.modules.parsing.parsers.pdf import PdfParser
from app.modules.parsing.parsers.pptx import PptxParser
from app.modules.parsing.parsers.text import TextParser
from app.modules.parsing.parsers.video import VideoParser
from app.modules.parsing.parsers.xlsx import XlsxParser


def context(path: Path) -> ParserContext:
    return ParserContext(path=path, file_name=path.name, extension=path.suffix.lower().lstrip("."))


def test_text_markdown_code_csv_json_yaml_parsers_keep_locations(tmp_path: Path) -> None:
    md = tmp_path / "notes.md"
    md.write_text("# Project\n\nA first paragraph.\n\n## Detail\n\nSecond paragraph.", encoding="utf-8")
    md_result = TextParser().parse(context(md))
    assert md_result.text_extractable is True
    assert md_result.outline and md_result.outline[0]["title"] == "Project"
    assert md_result.chunks[0].line_start == 3
    assert md_result.chunks[1].title_path == "Project > Detail"

    code = tmp_path / "app.py"
    code.write_text("def hello():\n    return 'recollo'\n", encoding="utf-8")
    code_result = TextParser().parse(context(code))
    assert code_result.chunks[0].chunk_type == "code"
    assert code_result.chunks[0].line_start == 1
    assert code_result.chunks[0].metadata["language"] == "py"

    csv_file = tmp_path / "table.csv"
    csv_file.write_text("name,value\nalpha,1\nbeta,2\n", encoding="utf-8")
    csv_result = CsvParser().parse(context(csv_file))
    assert csv_result.text_extractable is True
    assert csv_result.chunks[0].row_start == 1
    assert csv_result.chunks[0].column_end == 2

    json_file = tmp_path / "config.json"
    json_file.write_text('{"service": {"name": "recollo", "enabled": true}}', encoding="utf-8")
    json_result = JsonYamlParser().parse(context(json_file))
    assert json_result.text_extractable is True
    assert any(chunk.title_path == "service.name" for chunk in json_result.chunks)

    yaml_file = tmp_path / "config.yaml"
    yaml_file.write_text("service:\n  name: recollo\n", encoding="utf-8")
    yaml_result = JsonYamlParser().parse(context(yaml_file))
    assert yaml_result.text_extractable is True
    assert yaml_result.chunks[0].line_start == 2


def test_docx_xlsx_pptx_and_scanned_pdf_behaviour(tmp_path: Path) -> None:
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation
    from pypdf import PdfWriter

    docx_path = tmp_path / "brief.docx"
    doc = Document()
    doc.add_heading("Brief", level=1)
    doc.add_paragraph("Docx evidence paragraph.")
    doc.save(docx_path)
    docx_result = DocxParser().parse(context(docx_path))
    assert docx_result.text_extractable is True
    assert docx_result.title == "Brief"
    assert docx_result.chunks[0].title_path == "Brief"

    xlsx_path = tmp_path / "book.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["name", "value"])
    sheet.append(["alpha", 1])
    workbook.save(xlsx_path)
    xlsx_result = XlsxParser().parse(context(xlsx_path))
    assert xlsx_result.text_extractable is True
    assert xlsx_result.chunks[0].sheet_name == "Data"
    assert xlsx_result.chunks[0].row_start == 1

    pptx_path = tmp_path / "deck.pptx"
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "Slide Title"
    presentation.save(pptx_path)
    pptx_result = PptxParser().parse(context(pptx_path))
    assert pptx_result.text_extractable is True
    assert pptx_result.chunks[0].slide_no == 1

    pdf_path = tmp_path / "scanned.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    with pdf_path.open("wb") as target:
        writer.write(target)
    pdf_result = PdfParser().parse(context(pdf_path))
    assert pdf_result.text_extractable is False
    assert pdf_result.parse_status == "skipped"
    assert pdf_result.warnings[0].code == "scanned_or_empty_pdf"


def test_image_parser_converts_ocr_to_text_chunks(tmp_path: Path) -> None:
    image_path = tmp_path / "scan.png"
    image_path.write_bytes(
        bytes.fromhex(
            "89504E470D0A1A0A"
            "0000000D49484452"
            "00000001"
            "00000001"
            "0802000000907753DE"
            "0000000A49444154789C6300010000050001"
            "0D0A2DB40000000049454E44AE426082"
        )
    )

    reader = Mock(return_value={"text": "Invoice 001", "provider": "vision", "model": "vision-test"})
    result = ImageParser().parse(context(image_path), db=Mock(), settings=Mock(), vision_reader=reader)

    assert result.text_extractable is True
    assert result.full_text == "Invoice 001"
    assert result.chunks[0].chunk_type == "image_ocr"


def test_video_parser_returns_transcript_as_text_chunk(tmp_path: Path) -> None:
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"fake-mp4")
    probe = {
        "format": {"duration": "12.5"},
        "streams": [{"codec_type": "video", "width": 1280, "height": 720}],
    }
    transcript = {
        "source": "embedded_subtitle",
        "lines": ["[00:00:00] Hello world", "[00:00:04] Next line"],
        "text": "[00:00:00] Hello world\n[00:00:04] Next line",
    }

    result = VideoParser().parse(
        context(video_path),
        probe_reader=lambda _: probe,
        transcript_reader=lambda **_: transcript,
    )

    assert result.text_extractable is True
    assert result.full_text == transcript["text"]
    assert len(result.chunks) == 1
    assert result.chunks[0].chunk_type == "video_subtitle"

