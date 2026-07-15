from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict

from app.modules.tasks.schemas import TaskSummary


class FileUserSummary(BaseModel):
    id: str
    email: str
    display_name: str


class FileSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    logical_file_id: str
    version_no: int
    original_name: str
    source_type: str
    source_path: str
    display_path: str
    folder_id: str | None = None
    folder_path: str | None = None
    extension: str
    size_bytes: int
    mime_type: str | None
    content_hash: str
    modified_at: datetime | None
    uploaded_at: datetime
    uploaded_by: FileUserSummary | None
    file_status: str
    convert_status: str
    index_status: str
    intelligence_status: str = "not_started"
    is_authoritative: bool
    text_extractable: bool
    ui_anchor: dict | None = None
    created_at: datetime
    updated_at: datetime


class FileDetail(FileSummary):
    failure_reason: str | None
    metadata: dict | None


class FileListResponse(BaseModel):
    items: list[FileSummary]
    total: int


class FileUploadResponse(BaseModel):
    files: list[FileSummary]
    tasks: list[TaskSummary]


class FileDeleteResponse(BaseModel):
    deleted: bool
