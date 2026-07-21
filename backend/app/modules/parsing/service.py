from __future__ import annotations

import time
from pathlib import Path
from uuid import uuid4

from sqlalchemy import delete
from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.files.models import File
from app.modules.parsing.chunking import build_search_text
from app.modules.parsing.chunking import estimate_tokens
from app.modules.parsing.chunking import normalize_text
from app.modules.parsing.chunking import preview_text
from app.modules.parsing.models import Chunk
from app.modules.parsing.models import FileDocument
from app.modules.parsing.parsers.base import ParserContext
from app.modules.parsing.registry import get_parser_for_extension
from app.modules.parsing.schemas import ParseWarning
from app.modules.parsing.schemas import ParserResult
from app.modules.system.storage import get_extracted_dir
from app.modules.system.storage import resolve_storage_key


class ParsingServiceError(ValueError):
    pass


def parse_file(db: Session, *, file: File, settings: Settings) -> FileDocument:
    path = resolve_storage_key(settings, file.storage_key)
    if not path.exists() or not path.is_file():
        result = ParserResult(
            parser_name="storage",
            parse_status="failed",
            text_extractable=False,
            error_message="Stored file is missing.",
            warnings=[ParseWarning(code="missing_original", message="Stored original file is missing.")],
        )
        return persist_parser_result(db, file=file, result=result, settings=settings)

    parser = get_parser_for_extension(file.extension)
    if not parser:
        result = ParserResult(
            parser_name="unsupported",
            parse_status="skipped",
            text_extractable=False,
            title=Path(file.original_name).stem,
            warnings=[
                ParseWarning(
                    code="unsupported_extension",
                    message="This file type is not in the Sprint 3 MVP parser set.",
                    details={"extension": file.extension},
                )
            ],
        )
    else:
        context = ParserContext(
            path=path,
            file_name=file.original_name,
            extension=file.extension,
            mime_type=file.mime_type,
        )
        if parser.name in {"image", "video"}:
            result = parser.parse(context, db=db, settings=settings)
        else:
            result = parser.parse(context)

    return persist_parser_result(db, file=file, result=result, settings=settings)


def persist_parser_result(db: Session, *, file: File, result: ParserResult, settings: Settings) -> FileDocument:
    existing = db.scalar(select(FileDocument).where(FileDocument.file_id == file.id))
    if existing:
        db.delete(existing)
        db.flush()
    else:
        db.execute(delete(Chunk).where(Chunk.file_id == file.id))

    extracted_text_path = write_extracted_text(file, result.full_text, settings=settings)
    warnings = [warning.model_dump() for warning in result.warnings]
    document = FileDocument(
        file_id=file.id,
        parser_name=result.parser_name,
        parser_version=result.parser_version,
        parse_status=result.parse_status,
        language=result.language,
        title=result.title,
        outline=result.outline,
        extracted_text_path=extracted_text_path,
        extracted_text_preview=preview_text(result.full_text),
        page_count=result.page_count,
        sheet_count=result.sheet_count,
        slide_count=result.slide_count,
        row_count=result.row_count,
        column_count=result.column_count,
        chunk_count=len(result.chunks),
        token_count_estimate=estimate_tokens(result.full_text),
        parse_warnings=warnings or None,
        error_message=result.error_message,
    )
    db.add(document)
    db.flush()

    total_tokens = 0
    chunk_batch_size = max(int(settings.parse_chunk_insert_batch_size or 1), 1)
    pending_chunks: list[Chunk] = []
    for index, parser_chunk in enumerate(result.chunks):
        normalized = normalize_text(parser_chunk.content)
        location_text = location_search_text(parser_chunk)
        search_text = build_search_text(
            file.original_name,
            file.display_path,
            parser_chunk.title_path,
            location_text,
            parser_chunk.content,
        )
        token_count = estimate_tokens(parser_chunk.content)
        total_tokens += token_count
        pending_chunks.append(
            Chunk(
                file_id=file.id,
                file_document_id=document.id,
                chunk_index=index,
                chunk_type=parser_chunk.chunk_type,
                title_path=parser_chunk.title_path,
                content=parser_chunk.content,
                normalized_content=normalized,
                search_text=search_text,
                page_start=parser_chunk.page_start,
                page_end=parser_chunk.page_end,
                line_start=parser_chunk.line_start,
                line_end=parser_chunk.line_end,
                sheet_name=parser_chunk.sheet_name,
                row_start=parser_chunk.row_start,
                row_end=parser_chunk.row_end,
                column_start=parser_chunk.column_start,
                column_end=parser_chunk.column_end,
                slide_no=parser_chunk.slide_no,
                char_start=parser_chunk.char_start,
                char_end=parser_chunk.char_end,
                token_count_estimate=token_count,
                quality=parser_chunk.quality,
                metadata_=parser_chunk.metadata,
                ui_anchor=chunk_ui_anchor(file=file, chunk_index=index, parser_chunk=parser_chunk),
            )
        )
        if len(pending_chunks) >= chunk_batch_size:
            db.add_all(pending_chunks)
            db.flush()
            pending_chunks.clear()

    if pending_chunks:
        db.add_all(pending_chunks)
        db.flush()

    document.chunk_count = len(result.chunks)
    document.token_count_estimate = total_tokens or estimate_tokens(result.full_text)
    file.text_extractable = result.text_extractable
    file.failure_reason = result.error_message
    if result.parse_status == "failed":
        file.file_status = "failed"
        file.convert_status = "failed"
    else:
        file.file_status = "ready"
        file.convert_status = "succeeded" if result.parse_status == "succeeded" else "skipped"
    file.index_status = "skipped"
    file.metadata_ = {
        **(file.metadata_ or {}),
        "parser_name": result.parser_name,
        "parser_status": result.parse_status,
        "parser_warnings": warnings,
        "evidence_chunk_policy": "deterministic_format_aware_no_embedding",
    }
    db.flush()
    return document


def write_extracted_text(file: File, full_text: str, *, settings: Settings) -> str | None:
    if not full_text.strip():
        return None
    relative = f"extracted/{file.id}/{file.version_no}/document.txt"
    target = get_extracted_dir(settings) / file.id / str(file.version_no) / "document.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(full_text, encoding="utf-8")
        for attempt in range(3):
            try:
                temporary.replace(target)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)
    return relative


def read_extracted_text(settings: Settings, document: FileDocument | None) -> str:
    if not document or not document.extracted_text_path:
        return ""
    path = resolve_storage_key(settings, document.extracted_text_path)
    if not path.exists() or not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def location_search_text(parser_chunk) -> str:
    parts: list[str] = []
    if parser_chunk.page_start:
        parts.append(f"page:{parser_chunk.page_start}")
    if parser_chunk.line_start:
        if parser_chunk.line_end and parser_chunk.line_end != parser_chunk.line_start:
            parts.append(f"lines:{parser_chunk.line_start}-{parser_chunk.line_end}")
        else:
            parts.append(f"line:{parser_chunk.line_start}")
    if parser_chunk.sheet_name:
        parts.append(f"sheet:{parser_chunk.sheet_name}")
    if parser_chunk.row_start:
        parts.append(f"rows:{parser_chunk.row_start}-{parser_chunk.row_end or parser_chunk.row_start}")
    if parser_chunk.slide_no:
        parts.append(f"slide:{parser_chunk.slide_no}")
    return " ".join(parts)


def chunk_ui_anchor(*, file: File, chunk_index: int, parser_chunk) -> dict:
    colors = ["sky", "emerald", "amber", "violet", "rose", "cyan"]
    return {
        "kind": "locator_chunk",
        "file_id": file.id,
        "folder_id": file.folder_node_id,
        "block_id": f"chunk-{file.id}-{chunk_index}",
        "chunk_index": chunk_index,
        "color": colors[chunk_index % len(colors)],
        "locator": {
            "page_start": parser_chunk.page_start,
            "page_end": parser_chunk.page_end,
            "line_start": parser_chunk.line_start,
            "line_end": parser_chunk.line_end,
            "sheet_name": parser_chunk.sheet_name,
            "row_start": parser_chunk.row_start,
            "row_end": parser_chunk.row_end,
            "column_start": parser_chunk.column_start,
            "column_end": parser_chunk.column_end,
            "slide_no": parser_chunk.slide_no,
            "char_start": parser_chunk.char_start,
            "char_end": parser_chunk.char_end,
        },
    }


def get_document_for_file(db: Session, *, file_id: str) -> FileDocument | None:
    return db.scalar(select(FileDocument).where(FileDocument.file_id == file_id))


def list_chunks_for_file(db: Session, *, file_id: str, page: int, page_size: int) -> tuple[list[Chunk], int]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    filters = [Chunk.file_id == file_id]
    total = db.scalar(select(func.count()).select_from(Chunk).where(*filters))
    chunks = db.scalars(
        select(Chunk)
        .where(*filters)
        .order_by(Chunk.chunk_index.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(chunks), int(total or 0)
