from pydantic import BaseModel
from pydantic import Field


class IntentRoute(BaseModel):
    intent: str
    should_use_knowledge_pipeline: bool
    confidence: float = Field(ge=0, le=1)
    reason: str
    budget_mode_override: str | None = None

