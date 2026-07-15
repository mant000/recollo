from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel
from pydantic import ConfigDict


class TokenUsageSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str | None
    user_id: str | None
    api_token_id: str | None
    mcp_token_id: str | None
    provider: str
    model: str
    mode: str
    prompt_tokens: int
    context_tokens: int
    completion_tokens: int
    total_tokens: int
    token_is_estimated: bool
    latency_ms: int
    estimated_cost: Decimal | None
    included_folder_ids: list | None
    included_file_ids: list | None
    included_chunk_ids: list | None
    filtered_files: list | None
    filtered_chunks: list | None
    success: bool
    error_code: str | None
    error_message: str | None
    created_at: datetime


class TokenUsageListResponse(BaseModel):
    items: list[TokenUsageSummary]
    total: int
    summary: dict
