from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field


class SearchRequest(BaseModel):
    query: str
    filters: dict = Field(default_factory=dict)
    limit: int = Field(default=20, ge=1, le=100)
    rerank: bool = True
    use_folder_scope: bool = True
    use_document_intelligence: bool = True
    include_trace: bool = True


class SearchResponse(BaseModel):
    attention_hints: list[dict] = Field(default_factory=list)
    source_markers: list[dict] = Field(default_factory=list)
    results: list[dict] = Field(default_factory=list)
    retrieved_folders: list[dict] = Field(default_factory=list)
    retrieved_files: list[dict] = Field(default_factory=list)
    trace_id: str | None = None
    token_usage: dict | None = None
    insufficient_evidence: bool = False
    conflicting_sources: list[dict] = Field(default_factory=list)


class RetrievalTraceSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str | None
    user_id: str | None
    api_token_id: str | None
    mcp_token_id: str | None
    query: str
    normalized_query: str
    mode: str
    filters: dict | None
    query_understanding: dict | None
    folder_scope_refs: list | None
    document_intelligence_refs: list | None
    attention_hints: list | None
    folder_scope_scores: list | None
    document_index_scores: list | None
    evidence_annotations: list | None
    relationship_hints: list | None
    initial_candidates: list | None
    scoring_details: dict | list | None
    rerank_model: str | None
    rerank_result: dict | list | None
    included_documents: list | None
    included_folders: list | None
    highlighted_chunks: list | None
    source_markers: list | None
    filtered_files: list | None
    filtered_chunks: list | None
    conflicting_sources: list | None
    insufficient_evidence: bool
    allow_model_supplement: bool
    model_supplement_used: bool
    assembly_mode: str | None
    context_budget: dict | None
    token_usage_id: str | None
    created_at: datetime


class RetrievalTraceResponse(BaseModel):
    trace: RetrievalTraceSummary
