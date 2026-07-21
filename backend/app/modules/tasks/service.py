from __future__ import annotations

from datetime import datetime
from datetime import timezone
from uuid import uuid4

from sqlalchemy import func
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db import models as _models  # noqa: F401
from app.db.session import SessionLocal
from app.modules.files.models import File
from app.modules.parsing.service import parse_file
from app.modules.tasks.models import Task
from app.modules.users.models import User

WORKER_TASK_TYPES = {"parse", "folder_scope_update", "model_connection_test", "document_intelligence", "context_assembly", "ask"}
MAX_CHAINED_TASK_DEPTH = 3


class TaskServiceError(ValueError):
    pass


class TaskAlreadyClaimed(TaskServiceError):
    pass


def create_parse_task(db: Session, *, file: File, user: User | None) -> Task:
    file.file_status = "pending_convert"
    file.convert_status = "pending"
    file.index_status = "skipped"
    task = Task(
        task_type="parse",
        status="queued",
        priority=100,
        file_id=file.id,
        user_id=user.id if user else file.uploaded_by,
        payload={"file_id": file.id, "extension": file.extension},
        result=None,
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    db.add(task)
    db.flush()
    return task


def create_folder_scope_update_task(
    db: Session,
    *,
    folder_node_id: str,
    user: User | None,
    file: File | None = None,
    recursive: bool = False,
) -> Task:
    task = Task(
        task_type="folder_scope_update",
        status="queued",
        priority=120,
        file_id=file.id if file else None,
        user_id=user.id if user else (file.uploaded_by if file else None),
        payload={"folder_node_id": folder_node_id, "recursive": recursive},
        result=None,
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    db.add(task)
    db.flush()
    return task


def get_latest_parse_task_for_file(db: Session, *, file_id: str) -> Task | None:
    return db.scalar(
        select(Task)
        .where(Task.file_id == file_id, Task.task_type == "parse")
        .order_by(Task.created_at.desc())
        .limit(1)
    )


def ensure_parse_task(db: Session, *, file: File, user: User | None) -> Task:
    task = get_latest_parse_task_for_file(db, file_id=file.id)
    if not task:
        return create_parse_task(db, file=file, user=user)
    if task.status in {"queued", "running"}:
        return task
    if task.status == "failed" and task.retry_count < task.max_retries:
        return retry_task(db, task=task)
    if task.status == "succeeded" and file.file_status == "ready":
        return task
    return create_parse_task(db, file=file, user=user)


def can_access_task(user: User, task: Task) -> bool:
    return user.role == "admin" or task.user_id == user.id


def get_task_for_user(db: Session, *, task_id: str, user: User) -> Task | None:
    task = db.get(Task, task_id)
    if not task or not can_access_task(user, task):
        return None
    return task


def list_tasks(
    db: Session,
    *,
    user: User,
    page: int = 1,
    page_size: int = 20,
    status: str | None = None,
    task_type: str | None = None,
    file_id: str | None = None,
) -> tuple[list[Task], int]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    filters = []
    if user.role != "admin":
        filters.append(Task.user_id == user.id)
    if status:
        filters.append(Task.status == status)
    if task_type:
        filters.append(Task.task_type == task_type)
    if file_id:
        filters.append(Task.file_id == file_id)

    total = db.scalar(select(func.count()).select_from(Task).where(*filters))
    items = db.scalars(
        select(Task)
        .where(*filters)
        .order_by(Task.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(items), int(total or 0)


def retry_task(db: Session, *, task: Task) -> Task:
    if task.status not in {"failed", "canceled"}:
        raise TaskServiceError("Only failed or canceled tasks can be retried.")
    if task.retry_count >= task.max_retries:
        raise TaskServiceError("Task retry limit has been reached.")
    if task.file and (task.file.deleted_at is not None or task.file.file_status == "deleted"):
        raise TaskServiceError("Deleted file tasks cannot be retried.")
    task.status = "queued"
    task.progress = 0
    task.error_code = None
    task.error_message = None
    task.result = None
    task.locked_by = None
    task.locked_at = None
    task.started_at = None
    task.finished_at = None
    task.retry_count += 1
    if task.file and task.task_type == "parse":
        task.file.file_status = "pending_convert"
        task.file.convert_status = "pending"
        task.file.failure_reason = None
    db.flush()
    return task


def cancel_file_tasks(db: Session, *, file: File, reason: str = "File was deleted before task completed.") -> list[Task]:
    tasks = list(
        db.scalars(
            select(Task).where(
                Task.file_id == file.id,
                Task.status.in_(["queued", "running"]),
            )
        ).all()
    )
    now = datetime.now(timezone.utc)
    for task in tasks:
        task.status = "canceled"
        task.progress = 100
        task.error_code = "file_deleted"
        task.error_message = reason
        task.result = {"status": "canceled", "reason": reason}
        task.locked_by = None
        task.locked_at = None
        task.finished_at = now
    db.flush()
    return tasks


def claim_next_task(db: Session, *, worker_id: str) -> Task | None:
    statement = (
        select(Task)
        .where(Task.status == "queued", Task.task_type.in_(sorted(WORKER_TASK_TYPES)))
        .order_by(Task.priority.asc(), Task.created_at.asc())
        .limit(1)
    )
    if supports_skip_locked(db):
        statement = statement.with_for_update(skip_locked=True)
    task = db.scalar(statement)
    if not task:
        return None
    now = datetime.now(timezone.utc)
    task.status = "running"
    task.progress = 5
    task.locked_by = worker_id
    task.locked_at = now
    task.started_at = now
    task.error_code = None
    task.error_message = None
    if task.file and task.task_type == "parse":
        task.file.file_status = "converting"
        task.file.convert_status = "running"
    db.flush()
    return task


def claim_task_for_run(db: Session, *, task: Task, worker_id: str) -> Task:
    statement = select(Task).where(Task.id == task.id).execution_options(populate_existing=True)
    if supports_skip_locked(db):
        statement = statement.with_for_update(skip_locked=True)
    task = db.scalar(statement)
    if not task:
        raise TaskAlreadyClaimed("Task is already being processed.")
    if task.status == "running":
        raise TaskAlreadyClaimed("Task is already being processed.")
    if task.status != "queued":
        raise TaskServiceError("Only queued tasks can be processed.")
    now = datetime.now(timezone.utc)
    task.status = "running"
    task.progress = 5
    task.locked_by = worker_id
    task.locked_at = now
    task.started_at = now
    task.error_code = None
    task.error_message = None
    if task.file and task.task_type == "parse":
        task.file.file_status = "converting"
        task.file.convert_status = "running"
    db.flush()
    return task


def run_task(db: Session, *, task: Task, settings: Settings) -> Task:
    if task.task_type not in WORKER_TASK_TYPES:
        raise TaskServiceError(f"Unsupported task type: {task.task_type}")
    if task.task_type == "ask":
        from app.modules.ask.schemas import AskRequest
        from app.modules.ask.service import fail_ask_task
        from app.modules.ask.service import run_ask_pipeline

        if not task.user_id:
            raise TaskServiceError("ask requires user_id.")
        user = db.get(User, task.user_id)
        if not user:
            raise TaskServiceError("Task user no longer exists.")
        try:
            request = AskRequest.model_validate(task.payload or {}).model_copy(update={"async_": False})
            run_ask_pipeline(db, request=request, user=user, settings=settings, task=task)
        except Exception as exc:
            if task.status != "failed":
                fail_ask_task(db, task=task, error=exc)
        return task
    if task.task_type == "model_connection_test":
        from app.modules.llm.service import run_model_connection_test

        run_model_connection_test(db, task=task, settings=settings)
        task.finished_at = datetime.now(timezone.utc)
        db.flush()
        return task
    if task.task_type == "document_intelligence":
        from app.modules.document_intelligence.service import run_document_intelligence_task
        from app.modules.document_intelligence.service import set_file_intelligence_status

        try:
            run_document_intelligence_task(db, task=task, settings=settings)
        except Exception as exc:
            task.status = "failed"
            task.progress = 100
            task.error_code = "document_intelligence_exception"
            task.error_message = str(exc)
            task.result = {"status": "failed", "reason": str(exc)}
            if task.file and task.file.deleted_at is None and task.file.file_status != "deleted":
                set_file_intelligence_status(task.file, "failed", error=str(exc))
        task.finished_at = datetime.now(timezone.utc)
        db.flush()
        return task
    if task.task_type == "context_assembly":
        from app.modules.context_assembly.schemas import ContextRequest
        from app.modules.context_assembly.service import assemble_context_package

        if not task.user_id:
            raise TaskServiceError("context_assembly requires user_id.")
        user = db.get(User, task.user_id)
        if not user:
            raise TaskServiceError("Task user no longer exists.")
        try:
            response = assemble_context_package(db, request=ContextRequest(**(task.payload or {})), user=user, settings=settings)
            task.status = "succeeded"
            task.progress = 100
            task.result = {
                "context_assembly_id": response.context_assembly_id,
                "trace_id": response.trace_id,
                "insufficient_evidence": response.insufficient_evidence,
                "assembly_mode": response.assembly_mode,
                "token_estimate": response.token_estimate,
            }
            task.error_code = None
            task.error_message = None
        except Exception as exc:
            task.status = "failed"
            task.progress = 100
            task.error_code = "context_assembly_failed"
            task.error_message = str(exc)
        task.finished_at = datetime.now(timezone.utc)
        db.flush()
        return task
    if task.task_type == "folder_scope_update":
        return run_folder_scope_update_task(db, task=task)
    if not task.file:
        raise TaskServiceError("Task file no longer exists.")

    return run_parse_task(db, task=task, settings=settings)


def run_parse_task(db: Session, *, task: Task, settings: Settings) -> Task:
    task_id = task.id
    file_id = task.file_id

    try:
        with db.begin_nested():
            document = parse_file(db, file=task.file, settings=settings)
            task.status = "succeeded" if document.parse_status != "failed" else "failed"
            task.progress = 100
            task.result = {
                "file_document_id": document.id,
                "parse_status": document.parse_status,
                "chunk_count": document.chunk_count,
                "text_extractable": task.file.text_extractable,
            }
            if task.file.folder_node_id:
                from app.modules.folder_scope.models import FolderNode
                from app.modules.folder_scope.service import refresh_scope_for_ancestors

                folder = db.get(FolderNode, task.file.folder_node_id)
                if folder:
                    refresh_scope_for_ancestors(db, folder=folder)
                task.result["folder_node_id"] = task.file.folder_node_id
            if document.parse_status != "failed":
                from app.modules.document_intelligence.service import create_document_intelligence_task

                intelligence_task = create_document_intelligence_task(db, file=task.file, user=None)
                task.result["document_intelligence_task_id"] = intelligence_task.id
            task.error_code = None if task.status == "succeeded" else "parse_failed"
            task.error_message = document.error_message
            task.finished_at = datetime.now(timezone.utc)
            db.flush()
    except Exception as exc:
        error_message = task_exception_message(exc)
        task = db.get(Task, task_id, populate_existing=True)
        if not task:
            raise TaskServiceError("Task no longer exists after parse failure.") from exc
        task.status = "failed"
        task.progress = 100
        task.error_code = "parse_exception"
        task.error_message = error_message
        task.result = {"status": "failed", "reason": error_message}
        task.finished_at = datetime.now(timezone.utc)
        if file_id:
            file = db.get(File, file_id, populate_existing=True)
            if file:
                file.file_status = "failed"
                file.convert_status = "failed"
                file.failure_reason = error_message
        db.flush()
    return task


def task_exception_message(exc: Exception, *, max_length: int = 4000) -> str:
    original = getattr(exc, "orig", None)
    message = str(original or exc).strip() or type(exc).__name__
    return message[:max_length]


def supports_skip_locked(db: Session) -> bool:
    dialect_name = getattr(getattr(db.get_bind(), "dialect", None), "name", "")
    return dialect_name not in {"", "sqlite"}


def run_folder_scope_update_task(db: Session, *, task: Task) -> Task:
    from app.modules.folder_scope.models import FolderNode
    from app.modules.folder_scope.service import refresh_folder_scope
    from app.modules.folder_scope.service import refresh_scope_for_ancestors

    payload = task.payload or {}
    folder_node_id = payload.get("folder_node_id")
    if not folder_node_id:
        task.status = "failed"
        task.progress = 100
        task.error_code = "folder_scope_update_failed"
        task.error_message = "folder_scope_update requires folder_node_id."
        task.finished_at = datetime.now(timezone.utc)
        db.flush()
        return task
    folder = db.get(FolderNode, folder_node_id)
    if not folder:
        task.status = "failed"
        task.progress = 100
        task.error_code = "folder_scope_update_failed"
        task.error_message = "Folder node no longer exists."
        task.finished_at = datetime.now(timezone.utc)
        db.flush()
        return task

    try:
        block = refresh_folder_scope(db, folder=folder, recursive=bool(payload.get("recursive")))
        if folder.parent_id:
            parent = db.get(FolderNode, folder.parent_id)
            if parent:
                refresh_scope_for_ancestors(db, folder=parent)
        task.status = "succeeded"
        task.progress = 100
        task.result = {
            "folder_node_id": folder.id,
            "folder_scope_block_id": block.id,
            "recursive": bool(payload.get("recursive")),
            "descendant_file_count": folder.descendant_file_count,
        }
        task.error_code = None
        task.error_message = None
    except Exception as exc:
        task.status = "failed"
        task.progress = 100
        task.error_code = "folder_scope_update_failed"
        task.error_message = str(exc)
    task.finished_at = datetime.now(timezone.utc)
    db.flush()
    return task


def run_next_task(db: Session, *, settings: Settings, worker_id: str) -> Task | None:
    task = claim_next_task(db, worker_id=worker_id)
    if not task:
        return None
    return run_task(db, task=task, settings=settings)


def next_chained_task_id(task: Task) -> str | None:
    if task.task_type != "parse" or task.status != "succeeded":
        return None
    result = task.result if isinstance(task.result, dict) else {}
    task_id = result.get("document_intelligence_task_id")
    return task_id if isinstance(task_id, str) and task_id else None


def run_task_by_id(
    task_id: str,
    *,
    settings: Settings,
    worker_id: str | None = None,
    bind=None,
    handoff_document_intelligence: bool = False,
) -> None:
    worker_name = worker_id or f"api-worker-{uuid4()}"
    session_factory = SessionLocal if bind is None else sessionmaker(autocommit=False, autoflush=False, bind=bind)
    next_task_id = task_id
    for _ in range(MAX_CHAINED_TASK_DEPTH):
        task_type: str | None = None
        handoff_task_id: str | None = None
        with session_factory() as db:
            task = db.get(Task, next_task_id)
            if not task or task.status == "succeeded":
                return
            task_type = task.task_type
            if handoff_document_intelligence and task.task_type == "document_intelligence":
                if task.status != "queued":
                    return
                handoff_task_id = task.id
            if task.status == "running":
                return
            if not handoff_task_id:
                try:
                    task = claim_task_for_run(db, task=task, worker_id=worker_name)
                    run_task(db, task=task, settings=settings)
                    chained_task_id = next_chained_task_id(task)
                    db.commit()
                except TaskAlreadyClaimed:
                    db.rollback()
                    return
                except Exception:
                    db.rollback()
                    raise
        if handoff_task_id:
            from app.modules.document_intelligence.runtime import submit_document_intelligence_task

            submit_document_intelligence_task(
                handoff_task_id,
                settings=settings,
                worker_id=worker_name,
                bind=bind,
            )
            return
        if not chained_task_id:
            return
        if handoff_document_intelligence and task_type == "parse":
            from app.modules.document_intelligence.runtime import submit_document_intelligence_task

            submit_document_intelligence_task(
                chained_task_id,
                settings=settings,
                worker_id=worker_name,
                bind=bind,
            )
            return
        next_task_id = chained_task_id
