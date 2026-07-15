from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from app.modules.tasks.schemas import TaskSummary
from app.modules.tokens.schemas import TokenUsageSummary


class DocumentIntelligenceCardSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    file_id: str
    file_document_id: str
    folder_scope_block_id: str | None
    model_config_id: str | None
    task_id: str | None
    status: str
    summary: str | None
    document_type: str | None
    topics: list | dict | None
    entities: list | dict | None
    time_range: dict | None
    possible_questions: list | None
    high_value_sections: list | None
    relationship_hints: list | dict | None
    authority_hint: str | None
    confidence: Decimal | None
    prompt_version: int | None
    token_usage_id: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class FileIntelligenceResponse(BaseModel):
    card: DocumentIntelligenceCardSummary | None
    task: TaskSummary | None = None
    token_usage: TokenUsageSummary | None = None


class RebuildIntelligenceResponse(BaseModel):
    task: TaskSummary


class BulkRebuildIntelligenceRequest(BaseModel):
    folder_id: str | None = None
    include_failed: bool = True
    include_missing: bool = True
    limit: int = Field(default=200, ge=1, le=1000)


class BulkRebuildIntelligenceResponse(BaseModel):
    tasks: list[TaskSummary]
    total: int


class ModelAttentionAnchor(BaseModel):
    chunk_id: str | None = None
    chunk_index: int | None = None
    label: str | None = None
    reason: str | None = None
    anchor_type: str | None = None
    importance: float | None = Field(default=None, ge=0, le=1)
