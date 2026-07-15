from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import JSON
from sqlalchemy import String
from sqlalchemy import Text
from sqlalchemy import UniqueConstraint
from sqlalchemy import func
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column
from sqlalchemy.orm import relationship

from app.db.base import Base


class FileDocument(Base):
    __tablename__ = "file_documents"
    __table_args__ = (
        Index("ix_file_documents_file_id", "file_id", unique=True),
        Index("ix_file_documents_parser_name", "parser_name"),
        Index("ix_file_documents_parse_status", "parse_status"),
        Index("ix_file_documents_language", "language"),
        Index("ix_file_documents_title", "title"),
        Index("ix_file_documents_page_count", "page_count"),
        Index("ix_file_documents_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    file_id: Mapped[str] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"), nullable=False)
    parser_name: Mapped[str] = mapped_column(String(100), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(50), nullable=False)
    parse_status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    language: Mapped[str] = mapped_column(String(30), nullable=False, default="unknown")
    title: Mapped[str | None] = mapped_column(Text)
    outline: Mapped[list[dict] | None] = mapped_column(JSON)
    extracted_text_path: Mapped[str | None] = mapped_column(Text)
    extracted_text_preview: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column(Integer)
    sheet_count: Mapped[int | None] = mapped_column(Integer)
    slide_count: Mapped[int | None] = mapped_column(Integer)
    row_count: Mapped[int | None] = mapped_column(Integer)
    column_count: Mapped[int | None] = mapped_column(Integer)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    token_count_estimate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parse_warnings: Mapped[list[dict] | None] = mapped_column(JSON)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    file: Mapped["File"] = relationship(back_populates="document")
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="file_document", cascade="all, delete-orphan")


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("file_document_id", "chunk_index", name="uq_chunks_document_index"),
        Index("ix_chunks_file_id", "file_id"),
        Index("ix_chunks_file_document_id", "file_document_id"),
        Index("ix_chunks_chunk_type", "chunk_type"),
        Index("ix_chunks_title_path", "title_path"),
        Index("ix_chunks_content", "content"),
        Index("ix_chunks_normalized_content", "normalized_content"),
        Index("ix_chunks_search_text", "search_text"),
        Index("ix_chunks_page_start", "page_start"),
        Index("ix_chunks_line_start", "line_start"),
        Index("ix_chunks_sheet_name", "sheet_name"),
        Index("ix_chunks_row_start", "row_start"),
        Index("ix_chunks_slide_no", "slide_no"),
        Index("ix_chunks_token_count_estimate", "token_count_estimate"),
        Index("ix_chunks_quality", "quality"),
        Index("ix_chunks_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    file_id: Mapped[str] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"), nullable=False)
    file_document_id: Mapped[str] = mapped_column(ForeignKey("file_documents.id", ondelete="CASCADE"), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title_path: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_content: Mapped[str] = mapped_column(Text, nullable=False)
    search_text: Mapped[str] = mapped_column(Text, nullable=False)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    line_start: Mapped[int | None] = mapped_column(Integer)
    line_end: Mapped[int | None] = mapped_column(Integer)
    sheet_name: Mapped[str | None] = mapped_column(String(200))
    row_start: Mapped[int | None] = mapped_column(Integer)
    row_end: Mapped[int | None] = mapped_column(Integer)
    column_start: Mapped[int | None] = mapped_column(Integer)
    column_end: Mapped[int | None] = mapped_column(Integer)
    slide_no: Mapped[int | None] = mapped_column(Integer)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    token_count_estimate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality: Mapped[str] = mapped_column(String(30), nullable=False, default="normal")
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON)
    ui_anchor: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    file_document: Mapped[FileDocument] = relationship(back_populates="chunks")
    file: Mapped["File"] = relationship(back_populates="chunks")
