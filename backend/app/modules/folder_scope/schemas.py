from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict

from app.modules.files.schemas import FileSummary


class FolderNodeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    parent_id: str | None
    data_source_id: str
    path: str
    name: str
    display_path: str
    depth: int
    file_count: int
    descendant_file_count: int
    total_size_bytes: int
    latest_modified_at: datetime | None
    parse_status_summary: dict | None
    index_status_summary: dict | None
    ui_anchor: dict


class FolderScopeBlockResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    folder_node_id: str
    data_source_id: str
    scope_path: str
    scope_name: str
    direct_file_ids: list[str] | None
    child_folder_ids: list[str] | None
    file_type_summary: dict | None
    timeline_summary: dict | None
    latest_modified_at: datetime | None
    authority_summary: dict | None
    parse_index_summary: dict | None
    scope_text: str
    source_anchor: dict | None
    token_count_estimate: int
    metadata: dict | None


class FolderTreeResponse(BaseModel):
    nodes: list[FolderNodeResponse]
    roots: list[str]


class FolderDetailResponse(BaseModel):
    folder: FolderNodeResponse
    children: list[FolderNodeResponse]
    files: list[FileSummary]
    scope_block: FolderScopeBlockResponse | None


class FolderScopeResponse(BaseModel):
    scope_block: FolderScopeBlockResponse | None


class FolderRefreshResponse(BaseModel):
    task_id: str


class FolderRefreshRequest(BaseModel):
    recursive: bool = False


class FolderDeleteResponse(BaseModel):
    deleted_files: int
    deleted_folders: int
