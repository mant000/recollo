from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field


SUPPORTED_PROVIDERS = {"openai_compatible", "doubao", "ollama"}
SUPPORTED_API_PROTOCOLS = {"chat_completions", "responses"}


class ModelConfigCreate(BaseModel):
    provider: str
    name: str
    base_url: str
    api_key: str | None = None
    model_name: str
    api_protocol: str = "chat_completions"
    context_window_tokens: int | None = Field(default=None, ge=1024)
    max_input_tokens_per_request: int | None = Field(default=None, ge=1024)
    max_output_tokens: int | None = Field(default=None, ge=1)
    temperature: float | None = Field(default=None, ge=0, le=2)
    price_config: dict | None = None
    is_active: bool = False
    is_local: bool | None = None


class ModelConfigUpdate(BaseModel):
    name: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    model_name: str | None = None
    api_protocol: str | None = None
    context_window_tokens: int | None = Field(default=None, ge=1024)
    max_input_tokens_per_request: int | None = Field(default=None, ge=1024)
    max_output_tokens: int | None = Field(default=None, ge=1)
    temperature: float | None = Field(default=None, ge=0, le=2)
    price_config: dict | None = None
    is_active: bool | None = None
    is_local: bool | None = None


class ModelConfigSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    provider: str
    name: str
    base_url: str
    model_name: str
    api_protocol: str
    context_window_tokens: int | None
    max_input_tokens_per_request: int | None
    max_output_tokens: int | None
    temperature: float | None
    is_active: bool
    is_local: bool
    price_config: dict | None
    last_test_status: str
    last_test_at: datetime | None
    last_error: str | None
    has_api_key: bool
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class ModelConfigListResponse(BaseModel):
    active_config: ModelConfigSummary | None
    configs: list[ModelConfigSummary]


class ModelConfigResponse(BaseModel):
    config: ModelConfigSummary


class ModelConfigDeleteResponse(BaseModel):
    deleted: bool
    id: str


class ModelConnectionTestResponse(BaseModel):
    status: str
    task_id: str
    token_usage_id: str | None = None
    latency_ms: int | None = None
    error: str | None = None


class ModelStatusResponse(BaseModel):
    provider: str | None = None
    model: str | None = None
    available: bool
    latency_ms: int | None = None
    last_error: str | None = None
    last_test_at: datetime | None = None
    config_id: str | None = None
    context_window_tokens: int | None = None
    max_input_tokens_per_request: int | None = None
    max_output_tokens: int | None = None


class ModelChatOptions(BaseModel):
    mode: str = "model_connection_test"
    messages: list[dict[str, str]]
    max_tokens: int = Field(default=64, ge=1, le=4096)
    timeout_seconds: float = Field(default=30000.0, gt=0, le=30000)
