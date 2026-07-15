from datetime import datetime
from uuid import uuid4

from sqlalchemy import BigInteger
from sqlalchemy import Boolean
from sqlalchemy import DateTime
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import JSON
from sqlalchemy import String
from sqlalchemy import Text
from sqlalchemy import func
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column
from sqlalchemy.orm import relationship

from app.db.base import Base


class DataSource(Base):
    __tablename__ = "data_sources"
    __table_args__ = (
        Index("ix_data_sources_name", "name"),
        Index("ix_data_sources_source_type", "source_type"),
        Index("ix_data_sources_status", "status"),
        Index("ix_data_sources_created_by", "created_by"),
        Index("ix_data_sources_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    root_path: Mapped[str | None] = mapped_column(Text)
    display_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")
    allowed_extensions: Mapped[list[str] | None] = mapped_column(JSON)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    files: Mapped[list["File"]] = relationship(back_populates="data_source")
    folder_nodes: Mapped[list["FolderNode"]] = relationship(back_populates="data_source")


class File(Base):
    __tablename__ = "files"
    __table_args__ = (
        Index("ix_files_logical_file_id", "logical_file_id"),
        Index("ix_files_previous_file_id", "previous_file_id"),
        Index("ix_files_data_source_id", "data_source_id"),
        Index("ix_files_folder_node_id", "folder_node_id"),
        Index("ix_files_source_type", "source_type"),
        Index("ix_files_original_name", "original_name"),
        Index("ix_files_storage_key", "storage_key", unique=True),
        Index("ix_files_extension", "extension"),
        Index("ix_files_size_bytes", "size_bytes"),
        Index("ix_files_content_hash", "content_hash"),
        Index("ix_files_uploaded_at", "uploaded_at"),
        Index("ix_files_uploaded_by", "uploaded_by"),
        Index("ix_files_is_current", "is_current"),
        Index("ix_files_is_authoritative", "is_authoritative"),
        Index("ix_files_file_status", "file_status"),
        Index("ix_files_convert_status", "convert_status"),
        Index("ix_files_index_status", "index_status"),
        Index("ix_files_deleted_at", "deleted_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    logical_file_id: Mapped[str] = mapped_column(String(36), nullable=False, default=lambda: str(uuid4()))
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    previous_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id", ondelete="SET NULL"))
    data_source_id: Mapped[str] = mapped_column(ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False)
    folder_node_id: Mapped[str | None] = mapped_column(ForeignKey("folder_nodes.id", ondelete="SET NULL"))
    source_type: Mapped[str] = mapped_column(String(30), nullable=False, default="uploaded")
    original_name: Mapped[str] = mapped_column(String(500), nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    display_path: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(200))
    extension: Mapped[str] = mapped_column(String(30), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_authoritative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    text_extractable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    file_status: Mapped[str] = mapped_column(String(30), nullable=False, default="stored")
    convert_status: Mapped[str] = mapped_column(String(30), nullable=False, default="skipped")
    index_status: Mapped[str] = mapped_column(String(30), nullable=False, default="skipped")
    failure_reason: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON)
    ui_anchor: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    data_source: Mapped[DataSource] = relationship(back_populates="files")
    folder_node: Mapped["FolderNode | None"] = relationship(back_populates="files")
    document: Mapped["FileDocument | None"] = relationship(back_populates="file", cascade="all, delete-orphan")
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="file", cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(back_populates="file")
