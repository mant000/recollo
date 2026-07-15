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


class ContextAssembly(Base):
    __tablename__ = "context_assemblies"
    __table_args__ = (
        Index("ix_context_assemblies_task_id", "task_id"),
        Index("ix_context_assemblies_retrieval_trace_id", "retrieval_trace_id"),
        Index("ix_context_assemblies_user_id", "user_id"),
        Index("ix_context_assemblies_query", "query"),
        Index("ix_context_assemblies_insufficient_evidence", "insufficient_evidence"),
        Index("ix_context_assemblies_model_supplement_used", "model_supplement_used"),
        Index("ix_context_assemblies_assembly_mode", "assembly_mode"),
        Index("ix_context_assemblies_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    retrieval_trace_id: Mapped[str | None] = mapped_column(ForeignKey("retrieval_traces.id", ondelete="SET NULL"))
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    query: Mapped[str] = mapped_column(Text, nullable=False)
    attention_hints: Mapped[list | None] = mapped_column(JSON)
    included_folders: Mapped[list | None] = mapped_column(JSON)
    included_documents: Mapped[list | None] = mapped_column(JSON)
    evidence_annotations: Mapped[list | None] = mapped_column(JSON)
    sources: Mapped[list | None] = mapped_column(JSON)
    source_markers: Mapped[list | None] = mapped_column(JSON)
    token_budget: Mapped[dict | None] = mapped_column(JSON)
    token_estimate: Mapped[dict | None] = mapped_column(JSON)
    included_content_ref: Mapped[str | None] = mapped_column(Text)
    filtered_content: Mapped[list | None] = mapped_column(JSON)
    filter_reasons: Mapped[list | None] = mapped_column(JSON)
    conflicting_sources: Mapped[list | None] = mapped_column(JSON)
    insufficient_evidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_model_supplement: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    model_supplement_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    assembly_mode: Mapped[str] = mapped_column(String(30), nullable=False, default="global_reasoning")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

