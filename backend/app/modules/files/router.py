from pathlib import Path

from fastapi import APIRouter
from fastapi import BackgroundTasks
from fastapi import Depends
from fastapi import File as UploadFileField
from fastapi import Form
from fastapi import HTTPException
from fastapi import Query
from fastapi import Request
from fastapi import UploadFile
from fastapi import status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.config import get_settings
from app.db.session import get_db
from app.modules.audit.service import write_audit_log
from app.modules.auth.dependencies import get_current_user
from app.modules.document_intelligence.service import get_card_for_file
from app.modules.files.models import File
from app.modules.files.schemas import FileDeleteResponse
from app.modules.files.schemas import FileDetail
from app.modules.files.schemas import FileListResponse
from app.modules.files.schemas import FileSummary
from app.modules.files.schemas import FileUploadResponse
from app.modules.files.schemas import FileUserSummary
from app.modules.files.service import FileServiceError
from app.modules.files.service import create_files_from_uploads
from app.modules.files.service import delete_file
from app.modules.files.service import get_download_path
from app.modules.files.service import get_file_for_user
from app.modules.files.service import list_files
from app.modules.folder_scope.service import ensure_file_folder
from app.modules.folder_scope.service import refresh_scope_for_ancestors
from app.modules.parsing.models import Chunk
from app.modules.parsing.models import FileDocument
from app.modules.parsing.schemas import ChunkListResponse
from app.modules.parsing.schemas import ChunkResponse
from app.modules.parsing.schemas import FileContentResponse
from app.modules.parsing.schemas import FileDocumentSummary
from app.modules.parsing.service import get_document_for_file
from app.modules.parsing.service import list_chunks_for_file
from app.modules.parsing.service import read_extracted_text
from app.modules.tasks.schemas import TaskSummary
from app.modules.tasks.service import create_parse_task
from app.modules.tasks.service import create_folder_scope_update_task
from app.modules.tasks.service import ensure_parse_task
from app.modules.tasks.service import run_task_by_id
from app.modules.users.models import User

router = APIRouter()


def user_summary(db: Session, user_id: str | None) -> FileUserSummary | None:
    if not user_id:
        return None
    user = db.get(User, user_id)
    if not user:
        return None
    return FileUserSummary(id=user.id, email=user.email, display_name=user.display_name)


def serialize_file(db: Session, file: File) -> FileSummary:
    folder_path = file.folder_node.display_path if file.folder_node else None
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
        folder_path=folder_path,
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


def serialize_file_detail(db: Session, file: File) -> FileDetail:
    summary = serialize_file(db, file)
    return FileDetail(
        **summary.model_dump(),
        failure_reason=file.failure_reason,
        metadata=file.metadata_,
    )


def serialize_document(document: FileDocument | None) -> FileDocumentSummary | None:
    if not document:
        return None
    return FileDocumentSummary(
        id=document.id,
        file_id=document.file_id,
        parser_name=document.parser_name,
        parser_version=document.parser_version,
        parse_status=document.parse_status,
        language=document.language,
        title=document.title,
        outline=document.outline,
        extracted_text_preview=document.extracted_text_preview,
        page_count=document.page_count,
        sheet_count=document.sheet_count,
        slide_count=document.slide_count,
        row_count=document.row_count,
        column_count=document.column_count,
        chunk_count=document.chunk_count,
        token_count_estimate=document.token_count_estimate,
        parse_warnings=document.parse_warnings,
        error_message=document.error_message,
    )


def serialize_chunk(chunk: Chunk) -> ChunkResponse:
    return ChunkResponse(
        id=chunk.id,
        file_id=chunk.file_id,
        file_document_id=chunk.file_document_id,
        chunk_index=chunk.chunk_index,
        chunk_type=chunk.chunk_type,
        title_path=chunk.title_path,
        content=chunk.content,
        normalized_content=chunk.normalized_content,
        search_text=chunk.search_text,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        line_start=chunk.line_start,
        line_end=chunk.line_end,
        sheet_name=chunk.sheet_name,
        row_start=chunk.row_start,
        row_end=chunk.row_end,
        column_start=chunk.column_start,
        column_end=chunk.column_end,
        slide_no=chunk.slide_no,
        char_start=chunk.char_start,
        char_end=chunk.char_end,
        token_count_estimate=chunk.token_count_estimate,
        quality=chunk.quality,
        metadata=chunk.metadata_,
        ui_anchor=chunk.ui_anchor,
    )


@router.post("/upload", response_model=FileUploadResponse)
def upload_files(
    request: Request,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = UploadFileField(...),
    relative_paths: list[str] | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> FileUploadResponse:
    try:
        created = create_files_from_uploads(
            db,
            uploads=files,
            user=current_user,
            settings=settings,
            relative_paths=relative_paths,
        )
        folder_ids: set[str] = set()
        for file in created:
            folder = ensure_file_folder(db, file=file)
            if folder:
                folder_ids.add(folder.id)
        parse_tasks = [create_parse_task(db, file=file, user=current_user) for file in created]
        for file in created:
            if file.folder_node:
                refresh_scope_for_ancestors(db, folder=file.folder_node)
        folder_tasks = [
            create_folder_scope_update_task(db, folder_node_id=folder_id, user=current_user, recursive=False)
            for folder_id in sorted(folder_ids)
        ]
        tasks = [*parse_tasks, *folder_tasks]
        for file in created:
            write_audit_log(
                db,
                action="file.upload",
                actor=current_user,
                target_type="file",
                target_id=file.id,
                request=request,
                metadata={"original_name": file.original_name, "size_bytes": file.size_bytes},
            )
        db.commit()
        task_bind = db.get_bind()
        for task in tasks:
            background_tasks.add_task(
                run_task_by_id,
                task.id,
                settings=settings,
                worker_id="api-upload",
                bind=task_bind,
                handoff_document_intelligence=True,
            )
    except FileServiceError as exc:
        db.rollback()
        write_audit_log(
            db,
            action="file.upload",
            actor=current_user,
            target_type="file",
            success=False,
            error_message=str(exc),
            request=request,
            metadata={"file_count": len(files)},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        write_audit_log(
            db,
            action="file.upload",
            actor=current_user,
            target_type="file",
            success=False,
            error_message="Upload failed.",
            request=request,
            metadata={"file_count": len(files)},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Upload failed.") from exc
    return FileUploadResponse(
        files=[serialize_file(db, file) for file in created],
        tasks=[TaskSummary.model_validate(task) for task in tasks],
    )


@router.post("/{file_id}/process", response_model=dict)
def process_file(
    file_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, TaskSummary]:
    file = get_file_for_user(db, file_id=file_id, user=current_user)
    if not file:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    if not file.folder_node_id:
        ensure_file_folder(db, file=file)
    task = ensure_parse_task(db, file=file, user=current_user)
    db.commit()
    if task.status == "queued":
        background_tasks.add_task(
            run_task_by_id,
            task.id,
            settings=settings,
            worker_id="api-process",
            bind=db.get_bind(),
            handoff_document_intelligence=True,
        )
    return {"task": TaskSummary.model_validate(task)}


@router.get("", response_model=FileListResponse)
def get_files(
    q: str | None = None,
    status_: str | None = Query(default=None, alias="status"),
    extension: str | None = None,
    folder_id: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    sort: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileListResponse:
    items, total = list_files(
        db,
        user=current_user,
        page=page,
        page_size=page_size,
        q=q,
        status=status_,
        extension=extension,
        folder_id=folder_id,
        sort=sort,
    )
    return FileListResponse(items=[serialize_file(db, item) for item in items], total=total)


@router.get("/{file_id}", response_model=dict)
def get_file_detail(
    file_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, FileDetail]:
    file = get_file_for_user(db, file_id=file_id, user=current_user)
    if not file:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    return {"file": serialize_file_detail(db, file)}


@router.get("/{file_id}/download")
def download_file(
    file_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    file = get_file_for_user(db, file_id=file_id, user=current_user)
    if not file:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    try:
        path = get_download_path(settings, file)
        write_audit_log(
            db,
            action="file.download",
            actor=current_user,
            target_type="file",
            target_id=file.id,
            request=request,
            metadata={"original_name": file.original_name},
        )
        db.commit()
    except FileServiceError as exc:
        db.rollback()
        write_audit_log(
            db,
            action="file.download",
            actor=current_user,
            target_type="file",
            target_id=file.id,
            success=False,
            error_message=str(exc),
            request=request,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return FileResponse(
        path=Path(path),
        media_type=file.mime_type or "application/octet-stream",
        filename=file.original_name,
    )


@router.get("/{file_id}/content", response_model=FileContentResponse)
def get_file_content(
    file_id: str,
    format_: str = Query(default="json", alias="format", pattern="^(json|text)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> FileContentResponse:
    file = get_file_for_user(db, file_id=file_id, user=current_user)
    if not file:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    document = get_document_for_file(db, file_id=file.id)
    chunks, _ = list_chunks_for_file(db, file_id=file.id, page=1, page_size=10)
    text = read_extracted_text(settings, document)
    if format_ == "text" and not text:
        text = document.extracted_text_preview if document and document.extracted_text_preview else ""
    return FileContentResponse(
        document=serialize_document(document),
        text=text,
        chunks_preview=[serialize_chunk(chunk) for chunk in chunks],
    )


@router.get("/{file_id}/chunks", response_model=ChunkListResponse)
def get_file_chunks(
    file_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChunkListResponse:
    file = get_file_for_user(db, file_id=file_id, user=current_user)
    if not file:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    chunks, total = list_chunks_for_file(db, file_id=file.id, page=page, page_size=page_size)
    return ChunkListResponse(items=[serialize_chunk(chunk) for chunk in chunks], total=total)


@router.delete("/{file_id}", response_model=FileDeleteResponse)
def delete_file_route(
    file_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> FileDeleteResponse:
    file = get_file_for_user(db, file_id=file_id, user=current_user)
    if not file:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    try:
        delete_file(db, file=file, settings=settings)
        write_audit_log(
            db,
            action="file.delete",
            actor=current_user,
            target_type="file",
            target_id=file.id,
            request=request,
            metadata={"original_name": file.original_name},
        )
        db.commit()
    except FileServiceError as exc:
        db.rollback()
        write_audit_log(
            db,
            action="file.delete",
            actor=current_user,
            target_type="file",
            target_id=file.id,
            success=False,
            error_message=str(exc),
            request=request,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return FileDeleteResponse(deleted=True)
