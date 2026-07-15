from datetime import datetime
from uuid import uuid4

from sqlalchemy import Boolean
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


class TokenUsage(Base):
    __tablename__ = "token_usage"
    __table_args__ = (
        Index("ix_token_usage_task_id", "task_id"),
        Index("ix_token_usage_user_id", "user_id"),
        Index("ix_token_usage_api_token_id", "api_token_id"),
        Index("ix_token_usage_mcp_token_id", "mcp_token_id"),
        Index("ix_token_usage_provider", "provider"),
        Index("ix_token_usage_model", "model"),
        Index("ix_token_usage_mode", "mode"),
        Index("ix_token_usage_total_tokens", "total_tokens"),
        Index("ix_token_usage_latency_ms", "latency_ms"),
        Index("ix_token_usage_success", "success"),
        Index("ix_token_usage_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    api_token_id: Mapped[str | None] = mapped_column(String(36))
    mcp_token_id: Mapped[str | None] = mapped_column(String(36))
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    mode: Mapped[str] = mapped_column(String(30), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    context_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    token_is_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost: Mapped[float | None] = mapped_column(Numeric(12, 6))
    included_folder_ids: Mapped[list | None] = mapped_column(JSON)
    included_file_ids: Mapped[list | None] = mapped_column(JSON)
    included_chunk_ids: Mapped[list | None] = mapped_column(JSON)
    filtered_files: Mapped[list | None] = mapped_column(JSON)
    filtered_chunks: Mapped[list | None] = mapped_column(JSON)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
