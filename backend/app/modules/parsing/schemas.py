from pydantic import BaseModel
from pydantic import ConfigDict


class ParseWarning(BaseModel):
    code: str
    message: str
    details: dict | None = None


class ParserChunk(BaseModel):
    chunk_type: str
    content: str
    title_path: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    line_start: int | None = None
    line_end: int | None = None
    sheet_name: str | None = None
    row_start: int | None = None
    row_end: int | None = None
    column_start: int | None = None
    column_end: int | None = None
    slide_no: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    quality: str = "normal"
    metadata: dict | None = None


class ParserResult(BaseModel):
    parser_name: str
    parser_version: str = "1"
    parse_status: str
    text_extractable: bool
    language: str = "unknown"
    title: str | None = None
    outline: list[dict] | None = None
    full_text: str = ""
    page_count: int | None = None
    sheet_count: int | None = None
    slide_count: int | None = None
    row_count: int | None = None
    column_count: int | None = None
    warnings: list[ParseWarning] = []
    chunks: list[ParserChunk] = []
    error_message: str | None = None


class FileDocumentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    file_id: str
    parser_name: str
    parser_version: str
    parse_status: str
    language: str
    title: str | None
    outline: list[dict] | None
    extracted_text_preview: str | None
    page_count: int | None
    sheet_count: int | None
    slide_count: int | None
    row_count: int | None
    column_count: int | None
    chunk_count: int
    token_count_estimate: int
    parse_warnings: list[dict] | None
    error_message: str | None


class ChunkResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    file_id: str
    file_document_id: str
    chunk_index: int
    chunk_type: str
    title_path: str | None
    content: str
    normalized_content: str
    search_text: str
    page_start: int | None
    page_end: int | None
    line_start: int | None
    line_end: int | None
    sheet_name: str | None
    row_start: int | None
    row_end: int | None
    column_start: int | None
    column_end: int | None
    slide_no: int | None
    char_start: int | None
    char_end: int | None
    token_count_estimate: int
    quality: str
    metadata: dict | None
    ui_anchor: dict | None


class FileContentResponse(BaseModel):
    document: FileDocumentSummary | None
    text: str
    chunks_preview: list[ChunkResponse]


class ChunkListResponse(BaseModel):
    items: list[ChunkResponse]
    total: int
