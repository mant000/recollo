from datetime import datetime
from uuid import uuid4

from sqlalchemy import Boolean
from sqlalchemy import DateTime
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import JSON
from sqlalchemy import String
from sqlalchemy import Text
from sqlalchemy import func
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from app.db.base import Base


class RetrievalTrace(Base):
    __tablename__ = "retrieval_traces"
    __table_args__ = (
        Index("ix_retrieval_traces_task_id", "task_id"),
        Index("ix_retrieval_traces_user_id", "user_id"),
        Index("ix_retrieval_traces_api_token_id", "api_token_id"),
        Index("ix_retrieval_traces_mcp_token_id", "mcp_token_id"),
        Index("ix_retrieval_traces_query", "query"),
        Index("ix_retrieval_traces_normalized_query", "normalized_query"),
        Index("ix_retrieval_traces_mode", "mode"),
        Index("ix_retrieval_traces_insufficient_evidence", "insufficient_evidence"),
        Index("ix_retrieval_traces_model_supplement_used", "model_supplement_used"),
        Index("ix_retrieval_traces_assembly_mode", "assembly_mode"),
        Index("ix_retrieval_traces_token_usage_id", "token_usage_id"),
        Index("ix_retrieval_traces_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    api_token_id: Mapped[str | None] = mapped_column(String(36))
    mcp_token_id: Mapped[str | None] = mapped_column(String(36))
    query: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_query: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(30), nullable=False, default="search")
    filters: Mapped[dict | None] = mapped_column(JSON)
    query_understanding: Mapped[dict | None] = mapped_column(JSON)
    folder_scope_refs: Mapped[list | None] = mapped_column(JSON)
    document_intelligence_refs: Mapped[list | None] = mapped_column(JSON)
    attention_hints: Mapped[list | None] = mapped_column(JSON)
    folder_scope_scores: Mapped[list | None] = mapped_column(JSON)
    document_index_scores: Mapped[list | None] = mapped_column(JSON)
    evidence_annotations: Mapped[list | None] = mapped_column(JSON)
    relationship_hints: Mapped[list | None] = mapped_column(JSON)
    initial_candidates: Mapped[list | None] = mapped_column(JSON)
    scoring_details: Mapped[dict | list | None] = mapped_column(JSON)
    rerank_model: Mapped[str | None] = mapped_column(String(100))
    rerank_result: Mapped[dict | list | None] = mapped_column(JSON)
    included_documents: Mapped[list | None] = mapped_column(JSON)
    included_folders: Mapped[list | None] = mapped_column(JSON)
    highlighted_chunks: Mapped[list | None] = mapped_column(JSON)
    source_markers: Mapped[list | None] = mapped_column(JSON)
    filtered_files: Mapped[list | None] = mapped_column(JSON)
    filtered_chunks: Mapped[list | None] = mapped_column(JSON)
    conflicting_sources: Mapped[list | None] = mapped_column(JSON)
    insufficient_evidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_model_supplement: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    model_supplement_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    assembly_mode: Mapped[str | None] = mapped_column(String(30))
    context_budget: Mapped[dict | None] = mapped_column(JSON)
    token_usage_id: Mapped[str | None] = mapped_column(ForeignKey("token_usage.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
