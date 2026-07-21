from __future__ import annotations

from collections.abc import Callable
from collections.abc import Sequence
import re
import struct
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.llm import service as llm_service
from app.modules.llm.adapters import LLMProviderError
from app.modules.parsing.parsers.base import BaseParser
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserChunk
from app.modules.parsing.schemas import ParserResult


class ImageParser(BaseParser):
    name = "image"
    version = "2"
    supported_extensions = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "svg"}

    def parse(
        self,
        context: ParserContext,
        *,
        db: Session | None = None,
        settings: Settings | None = None,
        vision_reader: Callable[..., dict[str, Any] | None] | None = None,
    ) -> ParserResult:
        try:
            image_format, width, height = detect_image_info(context.path, context.extension)
        except Exception as exc:
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="failed",
                text_extractable=False,
                title=Path(context.file_name).stem,
                error_message=str(exc),
            )

        title = Path(context.file_name).stem
        summary = f"{Path(context.file_name).name} ({image_format}, {width}x{height})"
        warnings: list[ParseWarning] = []
        ocr_payload: dict[str, Any] | None = None
        if db and settings:
            reader = vision_reader or extract_text_with_vision_model
            try:
                ocr_payload = reader(context=context, db=db, settings=settings, image_format=image_format)
            except LLMProviderError as exc:
                warnings.append(ParseWarning(code=exc.code, message=exc.message))
            except Exception as exc:
                warnings.append(ParseWarning(code="image_ocr_failed", message=str(exc)))

        if ocr_payload and ocr_payload.get("text"):
            full_text = str(ocr_payload["text"]).strip()
            metadata = {
                "image_format": image_format,
                "width": width,
                "height": height,
                "mime_type": context.mime_type,
                "ocr_provider": ocr_payload.get("provider"),
                "ocr_model": ocr_payload.get("model"),
            }
            return ParserResult(
                parser_name=self.name,
                parser_version=self.version,
                parse_status="succeeded",
                text_extractable=True,
                title=title,
                full_text=full_text,
                warnings=warnings,
                chunks=[
                    ParserChunk(
                        chunk_type="image_ocr",
                        title_path=title,
                        content=full_text,
                        quality="normal",
                        metadata=metadata,
                    )
                ],
            )

        return ParserResult(
            parser_name=self.name,
            parser_version=self.version,
            parse_status="succeeded",
            text_extractable=False,
            title=title,
            full_text=summary,
            warnings=warnings,
            chunks=[
                ParserChunk(
                    chunk_type="image",
                    title_path=title,
                    content=summary,
                    quality="normal",
                    metadata={
                        "image_format": image_format,
                        "width": width,
                        "height": height,
                        "mime_type": context.mime_type,
                    },
                )
            ],
        )


def extract_text_with_vision_model(
    *,
    context: ParserContext,
    db: Session,
    settings: Settings,
    image_format: str,
) -> dict[str, Any] | None:
    config = llm_service.get_active_model_config(db)
    if not config:
        return None
    image_bytes = context.path.read_bytes()
    if not image_bytes:
        return None
    mime_type = context.mime_type or default_image_mime_type(context.extension, image_format)
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You perform OCR and visual document reading for uploaded files. "
                "Return only the extracted text in reading order. "
                "If the image contains readable content, add one short Chinese summary at the end beginning with 'Summary:'."
            ),
        },
        {
            "role": "user",
            "content": (
                "Read this image carefully. Extract all visible text faithfully in reading order. "
                "Preserve useful structure with line breaks for receipts, tables, forms, slides, screenshots, and scanned pages. "
                "If no text is visible, briefly describe the image in Chinese."
            ),
            "image_bytes": image_bytes,
            "image_mime_type": mime_type,
        },
    ]
    result = llm_service.call_chat_completion(
        config=config,
        messages=messages,
        settings=settings,
        max_tokens=min(settings.document_intelligence_max_output_tokens, 1200),
    )
    text = normalize_ocr_text(result.content)
    if not text:
        return None
    return {
        "text": text,
        "provider": config.provider,
        "model": config.model_name,
    }


def normalize_ocr_text(text: str) -> str:
    normalized_lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    collapsed: list[str] = []
    previous_blank = False
    for line in normalized_lines:
        blank = not line.strip()
        if blank and previous_blank:
            continue
        collapsed.append(line)
        previous_blank = blank
    return "\n".join(collapsed).strip()


def default_image_mime_type(extension: str, image_format: str) -> str:
    normalized = extension.lower().lstrip(".")
    candidates: Sequence[str] = (normalized, image_format.lower())
    for candidate in candidates:
        if candidate in {"jpg", "jpeg"}:
            return "image/jpeg"
        if candidate == "png":
            return "image/png"
        if candidate == "gif":
            return "image/gif"
        if candidate == "webp":
            return "image/webp"
        if candidate == "bmp":
            return "image/bmp"
        if candidate == "svg":
            return "image/svg+xml"
    return "application/octet-stream"


def detect_image_info(path: Path, extension: str) -> tuple[str, int, int]:
    normalized = extension.lower().lstrip(".")
    if normalized == "png":
        return read_png_info(path)
    if normalized in {"jpg", "jpeg"}:
        return read_jpeg_info(path)
    if normalized == "gif":
        return read_gif_info(path)
    if normalized == "bmp":
        return read_bmp_info(path)
    if normalized == "webp":
        return read_webp_info(path)
    if normalized == "svg":
        return read_svg_info(path)
    raise ValueError(f"Unsupported image extension: {extension}")


def read_png_info(path: Path) -> tuple[str, int, int]:
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) < 24 or header[0:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise ValueError("PNG file is invalid.")
    width, height = struct.unpack(">II", header[16:24])
    return "png", width, height


def read_jpeg_info(path: Path) -> tuple[str, int, int]:
    with path.open("rb") as handle:
        if handle.read(2) != b"\xff\xd8":
            raise ValueError("JPEG file is invalid.")
        while True:
            marker_prefix = handle.read(1)
            if not marker_prefix:
                raise ValueError("JPEG dimensions were not found.")
            if marker_prefix != b"\xff":
                continue
            marker = handle.read(1)
            while marker == b"\xff":
                marker = handle.read(1)
            if marker in {b"\xd8", b"\xd9"}:
                continue
            length_bytes = handle.read(2)
            if len(length_bytes) != 2:
                raise ValueError("JPEG file is truncated.")
            segment_length = struct.unpack(">H", length_bytes)[0]
            if marker in {
                b"\xc0",
                b"\xc1",
                b"\xc2",
                b"\xc3",
                b"\xc5",
                b"\xc6",
                b"\xc7",
                b"\xc9",
                b"\xca",
                b"\xcb",
                b"\xcd",
                b"\xce",
                b"\xcf",
            }:
                segment = handle.read(segment_length - 2)
                if len(segment) < 5:
                    raise ValueError("JPEG file is truncated.")
                height = struct.unpack(">H", segment[1:3])[0]
                width = struct.unpack(">H", segment[3:5])[0]
                return "jpeg", width, height
            handle.seek(segment_length - 2, 1)


def read_gif_info(path: Path) -> tuple[str, int, int]:
    with path.open("rb") as handle:
        header = handle.read(10)
    if len(header) < 10 or header[0:6] not in {b"GIF87a", b"GIF89a"}:
        raise ValueError("GIF file is invalid.")
    width, height = struct.unpack("<HH", header[6:10])
    return "gif", width, height


def read_bmp_info(path: Path) -> tuple[str, int, int]:
    with path.open("rb") as handle:
        header = handle.read(26)
    if len(header) < 26 or header[0:2] != b"BM":
        raise ValueError("BMP file is invalid.")
    width = struct.unpack("<i", header[18:22])[0]
    height = abs(struct.unpack("<i", header[22:26])[0])
    return "bmp", width, height


def read_webp_info(path: Path) -> tuple[str, int, int]:
    with path.open("rb") as handle:
        data = handle.read()
    if len(data) < 30 or data[0:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("WebP file is invalid.")
    chunk_type = data[12:16]
    if chunk_type == b"VP8X" and len(data) >= 30:
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return "webp", width, height
    if chunk_type == b"VP8 " and len(data) >= 30:
        start = data.find(b"\x9d\x01\x2a", 20)
        if start == -1 or start + 7 > len(data):
            raise ValueError("WebP dimensions were not found.")
        width = struct.unpack("<H", data[start + 3 : start + 5])[0] & 0x3FFF
        height = struct.unpack("<H", data[start + 5 : start + 7])[0] & 0x3FFF
        return "webp", width, height
    if chunk_type == b"VP8L" and len(data) >= 25:
        bits = struct.unpack("<I", data[21:25])[0]
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return "webp", width, height
    raise ValueError("WebP dimensions were not found.")


def read_svg_info(path: Path) -> tuple[str, int, int]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    width = extract_svg_dimension(text, "width")
    height = extract_svg_dimension(text, "height")
    if width is None or height is None:
        view_box = re.search(r'viewBox\s*=\s*["\']([^"\']+)["\']', text, re.IGNORECASE)
        if not view_box:
            raise ValueError("SVG dimensions were not found.")
        parts = [part for part in re.split(r"[,\s]+", view_box.group(1).strip()) if part]
        if len(parts) != 4:
            raise ValueError("SVG dimensions were not found.")
        width = int(float(parts[2]))
        height = int(float(parts[3]))
    return "svg", width, height


def extract_svg_dimension(text: str, attribute: str) -> int | None:
    match = re.search(rf'{attribute}\s*=\s*["\']([^"\']+)["\']', text, re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).strip()
    number = re.match(r"^(\d+(?:\.\d+)?)", value)
    if not number:
        return None
    return int(float(number.group(1)))
