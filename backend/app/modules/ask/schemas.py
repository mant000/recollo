from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field


class AskRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    question: str
    filters: dict = Field(default_factory=dict)
    folder_id: str | None = None
    open_file_ids: list[str] = Field(default_factory=list)
    budget_mode: str = "global_reasoning"
    strict_knowledge: bool = True
    allow_model_supplement: bool = True
    return_sources: bool = True
    return_attention_hints: bool = True
    return_retrieved_files: bool = True
    task_prompt: str | None = None
    async_: bool = Field(default=False, alias="async")


class AnswerSections(BaseModel):
    knowledge_based: str
    model_supplement: str | None = None


class AskResponse(BaseModel):
    task_id: str | None = None
    answer: str
    status: str
    answer_sections: AnswerSections
    model_status: dict
    assembled_context_summary: dict
    attention_hints: list[dict] = Field(default_factory=list)
    sources: list[dict] = Field(default_factory=list)
    source_markers: list[dict] = Field(default_factory=list)
    token_usage: dict | None = None
    insufficient_evidence: bool
    model_supplement_used: bool = False
    conflicting_sources: list[dict] = Field(default_factory=list)
    direct_evidence: list[dict] = Field(default_factory=list)
    derived_evidence: list[dict] = Field(default_factory=list)
    derivation_traces: list[dict] = Field(default_factory=list)
    trace_id: str | None = None
    context_assembly_id: str | None = None
    evidence_verification: dict | None = None


AskPlaceholderResponse = AskResponse
