from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import JSON
from sqlalchemy import Numeric
from sqlalchemy import String
from sqlalchemy import Text
from sqlalchemy import func
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from app.db.base import Base


class DocumentIntelligenceCard(Base):
    __tablename__ = "document_intelligence_cards"
    __table_args__ = (
        Index("ix_document_intelligence_cards_file_id", "file_id", unique=True),
        Index("ix_document_intelligence_cards_file_document_id", "file_document_id"),
        Index("ix_document_intelligence_cards_folder_scope_block_id", "folder_scope_block_id"),
        Index("ix_document_intelligence_cards_model_config_id", "model_config_id"),
        Index("ix_document_intelligence_cards_task_id", "task_id"),
        Index("ix_document_intelligence_cards_status", "status"),
        Index("ix_document_intelligence_cards_document_type", "document_type"),
        Index("ix_document_intelligence_cards_authority_hint", "authority_hint"),
        Index("ix_document_intelligence_cards_confidence", "confidence"),
        Index("ix_document_intelligence_cards_token_usage_id", "token_usage_id"),
        Index("ix_document_intelligence_cards_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    file_id: Mapped[str] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"), nullable=False)
    file_document_id: Mapped[str] = mapped_column(ForeignKey("file_documents.id", ondelete="CASCADE"), nullable=False)
    folder_scope_block_id: Mapped[str | None] = mapped_column(ForeignKey("folder_scope_blocks.id", ondelete="SET NULL"))
    model_config_id: Mapped[str | None] = mapped_column(ForeignKey("model_configs.id", ondelete="SET NULL"))
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    summary: Mapped[str | None] = mapped_column(Text)
    document_type: Mapped[str | None] = mapped_column(String(100))
    topics: Mapped[list | dict | None] = mapped_column(JSON)
    entities: Mapped[list | dict | None] = mapped_column(JSON)
    time_range: Mapped[dict | None] = mapped_column(JSON)
    possible_questions: Mapped[list | None] = mapped_column(JSON)
    high_value_sections: Mapped[list | None] = mapped_column(JSON)
    relationship_hints: Mapped[list | dict | None] = mapped_column(JSON)
    authority_hint: Mapped[str | None] = mapped_column(String(50))
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))
    prompt_version: Mapped[int | None] = mapped_column(Integer)
    token_usage_id: Mapped[str | None] = mapped_column(ForeignKey("token_usage.id", ondelete="SET NULL"))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class FolderDocumentIntelligenceCard(Base):
    __tablename__ = "folder_document_intelligence_cards"
    __table_args__ = (
        Index("ix_folder_document_intelligence_cards_folder_node_id", "folder_node_id", unique=True),
        Index("ix_folder_document_intelligence_cards_folder_scope_block_id", "folder_scope_block_id"),
        Index("ix_folder_document_intelligence_cards_status", "status"),
        Index("ix_folder_document_intelligence_cards_version_hash", "version_hash"),
        Index("ix_folder_document_intelligence_cards_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    folder_node_id: Mapped[str] = mapped_column(ForeignKey("folder_nodes.id", ondelete="CASCADE"), nullable=False)
    folder_scope_block_id: Mapped[str | None] = mapped_column(ForeignKey("folder_scope_blocks.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    card_markdown: Mapped[str | None] = mapped_column(Text)
    manifest: Mapped[dict | list | None] = mapped_column(JSON)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_file_ids: Mapped[list[str] | None] = mapped_column(JSON)
    source_card_ids: Mapped[list[str] | None] = mapped_column(JSON)
    version_hash: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
