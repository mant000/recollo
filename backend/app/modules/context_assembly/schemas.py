from pydantic import BaseModel
from pydantic import Field


class ContextRequest(BaseModel):
    query: str
    filters: dict = Field(default_factory=dict)
    attention_hints: list[dict] = Field(default_factory=list)
    trace_id: str | None = None
    budget_mode: str = "global_reasoning"
    max_context_tokens: int | None = Field(default=None, ge=1)
    max_files: int | None = Field(default=None, ge=1)
    strict_knowledge: bool = True
    allow_model_supplement: bool = True
    include_trace: bool = True


class ContextAssemblyResponse(BaseModel):
    context_assembly_id: str
    query: str
    assembled_context: str
    context_text: str
    llm_context: str
    llm_context_summary: dict
    knowledge_scope: dict
    attention_hints: list[dict] = Field(default_factory=list)
    included_folders: list[dict] = Field(default_factory=list)
    included_documents: list[dict] = Field(default_factory=list)
    evidence_annotations: list[dict] = Field(default_factory=list)
    chunks: list[dict] = Field(default_factory=list)
    sources: list[dict] = Field(default_factory=list)
    source_markers: list[dict] = Field(default_factory=list)
    retrieved_files: list[dict] = Field(default_factory=list)
    filtered_content: list[dict] = Field(default_factory=list)
    filtered_files: list[dict] = Field(default_factory=list)
    filter_reasons: list[dict] = Field(default_factory=list)
    conflicting_sources: list[dict] = Field(default_factory=list)
    insufficient_evidence: bool
    token_estimate: dict
    token_budget: dict
    assembly_mode: str
    included_content_ref: str | None = None
    trace_id: str | None = None
    token_usage: dict | None = None
