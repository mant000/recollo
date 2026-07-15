from fastapi import APIRouter
from fastapi import BackgroundTasks
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Query
from fastapi import status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.config import get_settings
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.document_intelligence.service import get_card_for_file
from app.modules.files.service import FileServiceError
from app.modules.files.models import File
from app.modules.files.schemas import FileSummary
from app.modules.files.schemas import FileUserSummary
from app.modules.folder_scope.models import FolderNode
from app.modules.folder_scope.models import FolderScopeBlock
from app.modules.folder_scope.schemas import FolderDeleteResponse
from app.modules.folder_scope.schemas import FolderDetailResponse
from app.modules.folder_scope.schemas import FolderNodeResponse
from app.modules.folder_scope.schemas import FolderRefreshRequest
from app.modules.folder_scope.schemas import FolderRefreshResponse
from app.modules.folder_scope.schemas import FolderScopeBlockResponse
from app.modules.folder_scope.schemas import FolderScopeResponse
from app.modules.folder_scope.schemas import FolderTreeResponse
from app.modules.folder_scope.service import direct_children_for_folder
from app.modules.folder_scope.service import direct_files_for_folder
from app.modules.folder_scope.service import delete_folder_contents
from app.modules.folder_scope.service import folder_anchor
from app.modules.folder_scope.service import FolderScopeError
from app.modules.folder_scope.service import list_accessible_tree
from app.modules.folder_scope.service import user_can_access_folder
from app.modules.tasks.service import create_folder_scope_update_task
from app.modules.tasks.service import run_task_by_id
from app.modules.users.models import User

router = APIRouter()


def serialize_folder(folder: FolderNode) -> FolderNodeResponse:
    metadata = folder.metadata_ or {}
    return FolderNodeResponse(
        id=folder.id,
        parent_id=folder.parent_id,
        data_source_id=folder.data_source_id,
        path=folder.path,
        name=folder.name,
        display_path=folder.display_path,
        depth=folder.depth,
        file_count=folder.file_count,
        descendant_file_count=folder.descendant_file_count,
        total_size_bytes=folder.total_size_bytes,
        latest_modified_at=folder.latest_modified_at,
        parse_status_summary=folder.parse_status_summary,
        index_status_summary=folder.index_status_summary,
        ui_anchor=metadata.get("ui_anchor") or folder_anchor(folder),
    )


def serialize_scope_block(block: FolderScopeBlock | None) -> FolderScopeBlockResponse | None:
    if not block:
        return None
    return FolderScopeBlockResponse(
        id=block.id,
        folder_node_id=block.folder_node_id,
        data_source_id=block.data_source_id,
        scope_path=block.scope_path,
        scope_name=block.scope_name,
        direct_file_ids=block.direct_file_ids,
        child_folder_ids=block.child_folder_ids,
        file_type_summary=block.file_type_summary,
        timeline_summary=block.timeline_summary,
        latest_modified_at=block.latest_modified_at,
        authority_summary=block.authority_summary,
        parse_index_summary=block.parse_index_summary,
        scope_text=block.scope_text,
        source_anchor=block.source_anchor,
        token_count_estimate=block.token_count_estimate,
        metadata=block.metadata_,
    )


def user_summary(db: Session, user_id: str | None) -> FileUserSummary | None:
    if not user_id:
        return None
    user = db.get(User, user_id)
    if not user:
        return None
    return FileUserSummary(id=user.id, email=user.email, display_name=user.display_name)


def serialize_file(db: Session, file: File) -> FileSummary:
    metadata = file.metadata_ or {}
    card = get_card_for_file(db, file_id=file.id)
    return FileSummary(
        id=file.id,
        logical_file_id=file.logical_file_id,
        version_no=file.version_no,
        original_name=file.original_name,
        source_type=file.source_type,
        source_path=file.source_path,
        display_path=file.display_path,
        folder_id=file.folder_node_id,
        folder_path=file.folder_node.display_path if file.folder_node else None,
        extension=file.extension,
        size_bytes=file.size_bytes,
        mime_type=file.mime_type,
        content_hash=file.content_hash,
        modified_at=file.modified_at,
        uploaded_at=file.uploaded_at,
        uploaded_by=user_summary(db, file.uploaded_by),
        file_status=file.file_status,
        convert_status=file.convert_status,
        index_status=file.index_status,
        intelligence_status=card.status if card else str(metadata.get("intelligence_status", "not_started")),
        is_authoritative=file.is_authoritative,
        text_extractable=file.text_extractable,
        ui_anchor=file.ui_anchor,
        created_at=file.created_at,
        updated_at=file.updated_at,
    )


def get_folder_for_user_or_404(db: Session, *, folder_id: str, user: User) -> FolderNode:
    folder = db.get(FolderNode, folder_id)
    if not folder or not user_can_access_folder(db, folder=folder, user=user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found.")
    return folder


@router.get("/tree", response_model=FolderTreeResponse)
def get_folder_tree(
    data_source_id: str | None = None,
    root_folder_id: str | None = None,
    max_depth: int | None = Query(default=None, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FolderTreeResponse:
    nodes, roots = list_accessible_tree(db, user=current_user)
    if data_source_id:
        nodes = [node for node in nodes if node.data_source_id == data_source_id]
    if root_folder_id:
        root = db.get(FolderNode, root_folder_id)
        if not root or root.id not in {node.id for node in nodes}:
            nodes = []
        else:
            nodes = [node for node in nodes if node.path == root.path or node.path.startswith(f"{root.path}/")]
            roots = [root.id]
    if max_depth is not None:
        nodes = [node for node in nodes if node.depth <= max_depth]
    allowed = {node.id for node in nodes}
    roots = [root for root in roots if root in allowed] or [
        node.id for node in nodes if not node.parent_id or node.parent_id not in allowed
    ]
    return FolderTreeResponse(nodes=[serialize_folder(node) for node in nodes], roots=roots)


@router.get("/{folder_id}", response_model=FolderDetailResponse)
def get_folder_detail(
    folder_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FolderDetailResponse:
    folder = get_folder_for_user_or_404(db, folder_id=folder_id, user=current_user)
    children = direct_children_for_folder(db, folder=folder, user=current_user)
    files = direct_files_for_folder(db, folder=folder, user=current_user)
    return FolderDetailResponse(
        folder=serialize_folder(folder),
        children=[serialize_folder(child) for child in children],
        files=[serialize_file(db, file) for file in files],
        scope_block=serialize_scope_block(folder.scope_block),
    )


@router.get("/{folder_id}/scope", response_model=FolderScopeResponse)
def get_folder_scope(
    folder_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FolderScopeResponse:
    folder = get_folder_for_user_or_404(db, folder_id=folder_id, user=current_user)
    return FolderScopeResponse(scope_block=serialize_scope_block(folder.scope_block))


@router.post("/{folder_id}/refresh-scope", response_model=FolderRefreshResponse)
def refresh_folder_scope(
    folder_id: str,
    body: FolderRefreshRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> FolderRefreshResponse:
    if current_user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    folder = get_folder_for_user_or_404(db, folder_id=folder_id, user=current_user)
    task = create_folder_scope_update_task(
        db,
        folder_node_id=folder.id,
        user=current_user,
        recursive=body.recursive,
    )
    db.commit()
    background_tasks.add_task(run_task_by_id, task.id, settings=settings, worker_id="api-folder-scope", bind=db.get_bind())
    return FolderRefreshResponse(task_id=task.id)


@router.delete("/{folder_id}", response_model=FolderDeleteResponse)
def delete_folder(
    folder_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> FolderDeleteResponse:
    folder = get_folder_for_user_or_404(db, folder_id=folder_id, user=current_user)
    try:
        result = delete_folder_contents(db, folder=folder, user=current_user, settings=settings)
        db.commit()
    except (FileServiceError, FolderScopeError) as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return FolderDeleteResponse(**result)
