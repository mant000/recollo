from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Query
from fastapi import status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.tasks.schemas import TaskListResponse
from app.modules.tasks.schemas import TaskRetryResponse
from app.modules.tasks.schemas import TaskSummary
from app.modules.tasks.service import TaskServiceError
from app.modules.tasks.service import get_task_for_user
from app.modules.tasks.service import list_tasks
from app.modules.tasks.service import retry_task
from app.modules.users.models import User

router = APIRouter()


@router.get("", response_model=TaskListResponse)
def get_tasks(
    status_: str | None = Query(default=None, alias="status"),
    task_type: str | None = None,
    file_id: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TaskListResponse:
    items, total = list_tasks(
        db,
        user=current_user,
        page=page,
        page_size=page_size,
        status=status_,
        task_type=task_type,
        file_id=file_id,
    )
    return TaskListResponse(items=[TaskSummary.model_validate(item) for item in items], total=total)


@router.get("/{task_id}", response_model=dict)
def get_task_detail(
    task_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, TaskSummary]:
    task = get_task_for_user(db, task_id=task_id, user=current_user)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    return {"task": TaskSummary.model_validate(task)}


@router.post("/{task_id}/retry", response_model=TaskRetryResponse)
def retry_task_route(
    task_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TaskRetryResponse:
    if current_user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role is required.")
    task = get_task_for_user(db, task_id=task_id, user=current_user)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    try:
        retry_task(db, task=task)
        db.commit()
    except TaskServiceError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return TaskRetryResponse(task_id=task.id)

