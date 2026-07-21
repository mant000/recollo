from datetime import datetime
from uuid import uuid4

from sqlalchemy import Boolean
from sqlalchemy import DateTime
from sqlalchemy import ForeignKey
from sqlalchemy import Float
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import JSON
from sqlalchemy import String
from sqlalchemy import Text
from sqlalchemy import func
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from app.db.base import Base


class ModelConfig(Base):
    __tablename__ = "model_configs"
    __table_args__ = (
        Index("ix_model_configs_provider", "provider"),
        Index("ix_model_configs_name", "name"),
        Index("ix_model_configs_model_name", "model_name"),
        Index("ix_model_configs_is_active", "is_active"),
        Index("ix_model_configs_is_local", "is_local"),
        Index("ix_model_configs_last_test_status", "last_test_status"),
        Index("ix_model_configs_created_by", "created_by"),
        Index("ix_model_configs_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_encrypted: Mapped[str | None] = mapped_column(Text)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    api_protocol: Mapped[str] = mapped_column(String(30), nullable=False, default="chat_completions")
    context_window_tokens: Mapped[int | None] = mapped_column(Integer)
    max_input_tokens_per_request: Mapped[int | None] = mapped_column(Integer)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer)
    temperature: Mapped[float | None] = mapped_column(Float)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_local: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    price_config: Mapped[dict | None] = mapped_column(JSON)
    last_test_status: Mapped[str] = mapped_column(String(30), nullable=False, default="unknown")
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
