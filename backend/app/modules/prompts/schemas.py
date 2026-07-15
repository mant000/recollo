from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field


class PromptConfigCreate(BaseModel):
    prompt_type: str
    name: str
    content: str
    variables_schema: dict | None = None
    is_active: bool = False


class PromptConfigUpdate(BaseModel):
    name: str | None = None
    content: str | None = None
    variables_schema: dict | None = None
    is_active: bool | None = None


class PromptConfigSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    prompt_type: str
    name: str
    version: int
    content: str
    variables_schema: dict | None
    is_default: bool
    is_active: bool
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class PromptConfigListResponse(BaseModel):
    items: list[PromptConfigSummary]


class PromptConfigResponse(BaseModel):
    prompt_config: PromptConfigSummary


class PromptTestRequest(BaseModel):
    variables: dict = Field(default_factory=dict)
    sample_input: str | None = None


class PromptTestResponse(BaseModel):
    rendered_prompt: str
    test_result: dict | None = None
