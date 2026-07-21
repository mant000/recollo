from fastapi import APIRouter
from fastapi import BackgroundTasks
from fastapi import Depends
from fastapi import HTTPException
from fastapi import status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.config import get_settings
from app.db.session import get_db
from app.modules.auth.dependencies import require_admin
from app.modules.document_intelligence.models import DocumentIntelligenceCard
from app.modules.document_intelligence.schemas import BulkRebuildIntelligenceRequest
from app.modules.document_intelligence.schemas import BulkRebuildIntelligenceResponse
from app.modules.document_intelligence.schemas import DocumentIntelligenceCardSummary
from app.modules.document_intelligence.schemas import FileIntelligenceResponse
from app.modules.document_intelligence.schemas import RebuildIntelligenceResponse
from app.modules.document_intelligence.service import DocumentIntelligenceError
from app.modules.document_intelligence.service import create_bulk_document_intelligence_tasks
from app.modules.document_intelligence.service import create_document_intelligence_task
from app.modules.document_intelligence.service import get_card_for_file
from app.modules.document_intelligence.service import get_latest_intelligence_task_for_file
from app.modules.files.models import File
from app.modules.tasks.schemas import TaskSummary
from app.modules.tasks.service import run_task_by_id
from app.modules.tokens.models import TokenUsage
from app.modules.tokens.schemas import TokenUsageSummary
from app.modules.users.models import User

router = APIRouter()


@router.post("/intelligence/rebuild", response_model=BulkRebuildIntelligenceResponse)
def rebuild_workspace_intelligence(
    body: BulkRebuildIntelligenceRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    settings: Settings = Depends(get_settings),
) -> BulkRebuildIntelligenceResponse:
    try:
        tasks = create_bulk_document_intelligence_tasks(
            db,
            user=current_user,
            folder_id=body.folder_id,
            include_failed=body.include_failed,
            include_missing=body.include_missing,
            limit=body.limit,
        )
        db.commit()
    except DocumentIntelligenceError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    task_bind = db.get_bind()
    for task in tasks:
        background_tasks.add_task(
            run_task_by_id,
            task.id,
            settings=settings,
            worker_id="api-document-intelligence-bulk",
            bind=task_bind,
            handoff_document_intelligence=True,
        )
    return BulkRebuildIntelligenceResponse(tasks=[TaskSummary.model_validate(task) for task in tasks], total=len(tasks))


@router.get("/{file_id}/intelligence", response_model=FileIntelligenceResponse)
def get_file_intelligence(
    file_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> FileIntelligenceResponse:
    file = db.get(File, file_id)
    if not file or file.deleted_at is not None or file.file_status == "deleted":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    card = get_card_for_file(db, file_id=file.id)
    task = get_latest_intelligence_task_for_file(db, file_id=file.id)
    usage = db.get(TokenUsage, card.token_usage_id) if card and card.token_usage_id else None
    return FileIntelligenceResponse(
        card=DocumentIntelligenceCardSummary.model_validate(card) if card else None,
        task=TaskSummary.model_validate(task) if task else None,
        token_usage=TokenUsageSummary.model_validate(usage) if usage else None,
    )


@router.post("/{file_id}/intelligence/rebuild", response_model=RebuildIntelligenceResponse)
def rebuild_file_intelligence(
    file_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    settings: Settings = Depends(get_settings),
) -> RebuildIntelligenceResponse:
    file = db.get(File, file_id)
    if not file or file.deleted_at is not None or file.file_status == "deleted":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    try:
        task = create_document_intelligence_task(db, file=file, user=current_user, force=True)
        db.commit()
    except DocumentIntelligenceError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    background_tasks.add_task(
        run_task_by_id,
        task.id,
        settings=settings,
        worker_id="api-document-intelligence",
        bind=db.get_bind(),
        handoff_document_intelligence=True,
    )
    return RebuildIntelligenceResponse(task=TaskSummary.model_validate(task))
