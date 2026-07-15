export type AskRequest = {
  question: string;
  filters?: Record<string, unknown>;
  folder_id?: string | null;
  open_file_ids?: string[];
  budget_mode?: "global_reasoning" | "balanced" | "efficient";
  strict_knowledge?: boolean;
  allow_model_supplement?: boolean;
  return_sources?: boolean;
  return_attention_hints?: boolean;
  return_retrieved_files?: boolean;
  task_prompt?: string | null;
  async?: boolean;
};

export type AnswerSections = {
  knowledge_based: string;
  model_supplement?: string | null;
};

export type SourceRef = {
  file_id: string;
  file_name: string;
  folder_id: string | null;
  folder_path: string | null;
  file_document_id?: string | null;
  chunk_id: string | null;
  chunk_index?: number | null;
  source_type: string;
  source_path: string;
  page?: number | null;
  page_start?: number | null;
  page_end?: number | null;
  line_start?: number | null;
  line_end?: number | null;
  sheet?: string | null;
  sheet_name?: string | null;
  row_start?: number | null;
  row_end?: number | null;
  slide?: number | null;
  slide_no?: number | null;
  excerpt: string;
  modified_at: string | null;
  is_authoritative: boolean;
  ui_anchor: Record<string, unknown> | null;
};

export type SourceMarker = {
  id: string;
  marker_type: "folder" | "file" | "chunk" | "page" | "sheet" | "slide" | "line" | string;
  folder_id: string | null;
  file_id: string | null;
  chunk_id: string | null;
  source_ref: SourceRef | null;
  severity: "normal" | "important" | "conflict" | "insufficient" | string;
  position: Record<string, unknown>;
  label: string;
};

export type AskResponse = {
  task_id: string | null;
  answer: string;
  status: string;
  answer_sections: AnswerSections;
  model_status: Record<string, unknown>;
  assembled_context_summary: Record<string, unknown>;
  attention_hints: Array<Record<string, unknown>>;
  sources: SourceRef[];
  source_markers: SourceMarker[];
  token_usage: Record<string, unknown> | null;
  insufficient_evidence: boolean;
  model_supplement_used: boolean;
  conflicting_sources: Array<Record<string, unknown>>;
  trace_id: string | null;
  context_assembly_id: string | null;
  evidence_verification: Record<string, unknown> | null;
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  createdAt: string;
};
