export const SUPPORTED_UPLOAD_ACCEPT =
  ".pdf,.pptx,.docx,.xlsx,.csv,.tsv,.txt,.md,.markdown,.json,.yaml,.yml,.py,.js,.ts,.tsx,.jsx,.java,.go,.rs,.c,.h,.cpp,.hpp,.cs,.php,.rb,.swift,.kt,.kts,.sql,.sh,.ps1,.bat,.cmd,.html,.css,.scss,.xml,.toml,.ini,.png,.jpg,.jpeg,.gif,.webp,.bmp,.svg,.mp4,.m4v,.mov,.webm,.mkv,.avi";

export type FileUserSummary = {
  id: string;
  email: string;
  display_name: string;
};

export type HostedFile = {
  id: string;
  logical_file_id: string;
  version_no: number;
  original_name: string;
  source_type: string;
  source_path: string;
  display_path: string;
  folder_id: string | null;
  folder_path: string | null;
  extension: string;
  size_bytes: number;
  mime_type: string | null;
  content_hash: string;
  modified_at: string | null;
  uploaded_at: string;
  uploaded_by: FileUserSummary | null;
  file_status: string;
  convert_status: string;
  index_status: string;
  intelligence_status: string;
  is_authoritative: boolean;
  text_extractable: boolean;
  ui_anchor: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
};

export type ParseTask = {
  id: string;
  task_type: string;
  status: string;
  priority: number;
  file_id: string | null;
  user_id: string | null;
  payload: Record<string, unknown> | null;
  result: Record<string, unknown> | null;
  progress: number;
  error_code: string | null;
  error_message: string | null;
  retry_count: number;
  max_retries: number;
  locked_by: string | null;
  locked_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
  updated_at: string;
};

export type FileDocumentSummary = {
  id: string;
  file_id: string;
  parser_name: string;
  parser_version: string;
  parse_status: string;
  language: string;
  title: string | null;
  outline: Array<Record<string, unknown>> | null;
  extracted_text_preview: string | null;
  page_count: number | null;
  sheet_count: number | null;
  slide_count: number | null;
  row_count: number | null;
  column_count: number | null;
  chunk_count: number;
  token_count_estimate: number;
  parse_warnings: Array<Record<string, unknown>> | null;
  error_message: string | null;
};

export type EvidenceChunk = {
  id: string;
  file_id: string;
  file_document_id: string;
  chunk_index: number;
  chunk_type: string;
  title_path: string | null;
  content: string;
  normalized_content: string;
  search_text: string;
  page_start: number | null;
  page_end: number | null;
  line_start: number | null;
  line_end: number | null;
  sheet_name: string | null;
  row_start: number | null;
  row_end: number | null;
  column_start: number | null;
  column_end: number | null;
  slide_no: number | null;
  char_start: number | null;
  char_end: number | null;
  token_count_estimate: number;
  quality: string;
  metadata: Record<string, unknown> | null;
  ui_anchor: Record<string, unknown> | null;
};

export type FileContentResult = {
  document: FileDocumentSummary | null;
  text: string;
  chunks_preview: EvidenceChunk[];
};

export type FileListResult = {
  items: HostedFile[];
  total: number;
};

export type ChunkListResult = {
  items: EvidenceChunk[];
  total: number;
};

export type FileUploadResult = {
  files: HostedFile[];
  tasks: ParseTask[];
};
