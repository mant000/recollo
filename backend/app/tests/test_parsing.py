from pathlib import Path
from unittest.mock import Mock

from app.modules.llm import service as llm_service
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.parsers.csv_parser import CsvParser
from app.modules.parsing.parsers.docx import DocxParser
from app.modules.parsing.parsers.image import ImageParser
from app.modules.parsing.parsers.json_yaml import JsonYamlParser
from app.modules.parsing.parsers.pdf import PdfParser
from app.modules.parsing.parsers.pptx import PptxParser
from app.modules.parsing.parsers.text import TextParser
from app.modules.parsing.parsers.video import transcribe_video_audio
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


def test_image_parser_accepts_png_and_returns_metadata(tmp_path: Path) -> None:
    png_path = tmp_path / "badge.png"
    png_path.write_bytes(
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

    result = ImageParser().parse(context(png_path))
    assert result.parse_status == "succeeded"
    assert result.text_extractable is False
    assert result.chunks[0].metadata["image_format"] == "png"
    assert result.chunks[0].metadata["width"] == 1
    assert result.chunks[0].metadata["height"] == 1


def test_image_parser_uses_vision_ocr_when_available(tmp_path: Path) -> None:
    png_path = tmp_path / "scan.png"
    png_path.write_bytes(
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

    reader = Mock(return_value={"text": "Invoice 001\n\nSummary: 发票摘要", "provider": "ollama", "model": "qwen2.5vl:3b"})
    result = ImageParser().parse(context(png_path), db=Mock(), settings=Mock(), vision_reader=reader)

    assert result.parse_status == "succeeded"
    assert result.text_extractable is True
    assert result.full_text.startswith("Invoice 001")
    assert result.chunks[0].chunk_type == "image_ocr"
    assert result.chunks[0].metadata["ocr_provider"] == "ollama"
    assert result.chunks[0].metadata["ocr_model"] == "qwen2.5vl:3b"


def test_video_parser_extracts_subtitle_lines(tmp_path: Path) -> None:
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

    assert result.parse_status == "succeeded"
    assert result.text_extractable is True
    assert "Hello world" in result.full_text
    assert result.chunks[0].chunk_type == "video_subtitle"
    assert result.chunks[0].metadata["subtitle_source"] == "embedded_subtitle"


def test_video_parser_generates_summary_for_video_without_subtitles(tmp_path: Path) -> None:
    video_path = tmp_path / "empty.mp4"
    video_path.write_bytes(b"fake-mp4")

    probe = {
        "format": {"duration": "8"},
        "streams": [{"codec_type": "video", "width": 1920, "height": 1080}],
    }

    result = VideoParser().parse(
        context(video_path),
        probe_reader=lambda _: probe,
        transcript_reader=lambda **_: None,
    )

    assert result.parse_status == "succeeded"
    assert result.text_extractable is False
    assert result.warnings == []
    assert result.chunks[0].chunk_type == "video_summary"
    assert result.chunks[0].metadata["subtitle_source"] == "none"
    assert "video" in result.full_text


def test_video_parser_falls_back_to_audio_transcription(tmp_path: Path) -> None:
    video_path = tmp_path / "speech.mp4"
    video_path.write_bytes(b"fake-mp4")

    probe = {
        "format": {"duration": "18"},
        "streams": [{"codec_type": "video", "width": 1280, "height": 720}],
    }
    transcript_calls: list[str] = []

    def transcript_reader(**_kwargs):
        transcript_calls.append("called")
        return (
            {"source": "audio_whisper", "lines": ["hello from audio", "second line"], "text": "hello from audio\nsecond line"},
            [],
        )

    result = VideoParser().parse(
        context(video_path),
        probe_reader=lambda _: probe,
        transcript_reader=transcript_reader,
    )

    assert transcript_calls == ["called"]
    assert result.parse_status == "succeeded"
    assert result.text_extractable is True
    assert result.chunks[0].chunk_type == "video_transcript"
    assert result.chunks[0].metadata["subtitle_source"] == "audio_whisper"
    assert "hello from audio" in result.full_text


def test_video_parser_summarizes_audio_transcription_when_model_available(tmp_path: Path) -> None:
    video_path = tmp_path / "meeting.mp4"
    video_path.write_bytes(b"fake-mp4")

    probe = {
        "format": {"duration": "42"},
        "streams": [{"codec_type": "video", "width": 1280, "height": 720}],
    }

    transcript = {
        "source": "audio_whisper",
        "lines": ["Discuss release plan", "Agree to ship on Friday"],
        "text": "Discuss release plan\nAgree to ship on Friday",
    }

    class DummyResult:
        content = "The video is a short meeting about the release plan. The team agrees to ship on Friday."

    class DummyConfig:
        provider = "openai"
        model_name = "gpt-test"

    db = Mock()
    settings = Mock()

    original_get_active_model_config = llm_service.get_active_model_config
    original_call_chat_completion = llm_service.call_chat_completion
    try:
        llm_service.get_active_model_config = lambda _db: DummyConfig()
        llm_service.call_chat_completion = lambda **_kwargs: DummyResult()
        result = VideoParser().parse(
            context(video_path),
            db=db,
            settings=settings,
            probe_reader=lambda _: probe,
            transcript_reader=lambda **_: (transcript, []),
        )
    finally:
        llm_service.get_active_model_config = original_get_active_model_config
        llm_service.call_chat_completion = original_call_chat_completion

    assert result.parse_status == "succeeded"
    assert result.text_extractable is True
    assert result.chunks[0].chunk_type == "video_summary"
    assert result.chunks[1].chunk_type == "video_transcript"
    assert "Summary:" in result.full_text
    assert "Transcript:" in result.full_text


def test_video_parser_warns_when_audio_transcription_is_not_configured(tmp_path: Path) -> None:
    video_path = tmp_path / "cn-voice.mp4"
    video_path.write_bytes(b"fake-mp4")

    probe = {
        "format": {"duration": "15"},
        "streams": [{"codec_type": "video", "width": 1280, "height": 720}],
    }

    settings = Mock()
    settings.video_audio_whisper_model = ""
    settings.video_audio_whisper_language = "auto"
    settings.video_audio_whisper_device = "auto"
    settings.video_audio_whisper_compute_type = "default"

    result = VideoParser().parse(
        context(video_path),
        db=Mock(),
        settings=settings,
        probe_reader=lambda _: probe,
    )

    assert result.parse_status == "succeeded"
    assert result.text_extractable is False
    assert result.warnings[-1].code == "audio_transcription_not_configured"


def test_video_audio_transcription_uses_faster_whisper(tmp_path: Path) -> None:
    video_path = tmp_path / "voice.mp4"
    video_path.write_bytes(b"fake-mp4")

    class Segment:
        def __init__(self, text: str) -> None:
            self.text = text

    class Info:
        language = "zh"

    class DummyModel:
        def __init__(self, model_name: str, device: str, compute_type: str) -> None:
            assert model_name == "small"
            assert device == "cpu"
            assert compute_type == "int8"

        def transcribe(self, path: str, language: str | None, vad_filter: bool) -> tuple[list[Segment], Info]:
            assert path.endswith("voice.mp4")
            assert language == "zh"
            assert vad_filter is True
            return [Segment("你好"), Segment("这是测试")], Info()

    import sys
    import types

    original_module = sys.modules.get("faster_whisper")
    sys.modules["faster_whisper"] = types.SimpleNamespace(WhisperModel=DummyModel)
    try:
        result, warning = transcribe_video_audio(
            context=context(video_path),
            settings=type(
                "SettingsStub",
                (),
                {
                    "video_audio_whisper_model": "small",
                    "video_audio_whisper_language": "zh",
                    "video_audio_whisper_device": "cpu",
                    "video_audio_whisper_compute_type": "int8",
                },
            )(),
        )
    finally:
        if original_module is None:
            del sys.modules["faster_whisper"]
        else:
            sys.modules["faster_whisper"] = original_module

    assert warning is None
    assert result is not None
    assert result["source"] == "audio_whisper"
    assert result["text"] == "你好\n这是测试"

